"""Multi-Criteria Privacy-Preserving Store Recommender & Multi-Stop Trip Planner.

Resolves Drawback #4 of the base EPmNN paper:
- Replaces Euclidean-only 1-NN with Haversine geodesic + Road-Network distance,
  top-k ranking, radius-bounded range search, multi-criteria weighted scoring
  (proximity, rating, price tier, open status, wait time), and a Multi-Stop
  Category Tour Planner.
"""

from __future__ import annotations

import math
import time
from typing import Dict, List, Optional, Tuple

from kd_tree import DynamicKDTree, Store, haversine_km, road_network_km
from privacy import GeoPrivacyEngine


def compute_composite_score(
    distance_km: float,
    max_dist_km: float,
    store: Store,
    weights: Dict[str, float],
) -> float:
    """Score store in [0, 100] balancing proximity, rating, price, and wait time."""
    w_dist = weights.get("distance", 0.55)
    w_rate = weights.get("rating", 0.25)
    w_price = weights.get("price", 0.10)
    w_wait = weights.get("wait", 0.10)
    total_w = max(1e-6, w_dist + w_rate + w_price + w_wait)

    norm_dist = 1.0 - min(1.0, distance_km / max(0.5, max_dist_km))
    norm_rate = max(0.0, min(1.0, (store.rating - 1.0) / 4.0))
    norm_price = {1: 1.0, 2: 0.65, 3: 0.30}.get(store.price_tier, 0.5)
    norm_wait = 1.0 - min(1.0, store.wait_minutes / 25.0)
    # Only apply open-status bonus when multi-criteria preferences are active
    is_pure_distance = (w_rate == 0 and w_price == 0 and w_wait == 0)
    open_bonus = 1.0 if (is_pure_distance or store.is_open) else 0.45

    raw = (w_dist * norm_dist + w_rate * norm_rate + w_price * norm_price + w_wait * norm_wait) / total_w
    return round(raw * open_bonus * 100.0, 2)


class PrivacyPreservingStoreFinder:
    """Coordinates privacy perturbation, server-side Bitmask k-D search, and client exact re-ranking."""

    def __init__(self, tree: DynamicKDTree, privacy: GeoPrivacyEngine) -> None:
        self.tree = tree
        self.privacy = privacy

    def search(
        self,
        real_lat: float,
        real_lon: float,
        k: int = 5,
        required_labels: Optional[List[str]] = None,
        match_mode: str = "any",
        distance_metric: str = "road",  # "road" or "haversine"
        only_open: bool = False,
        min_rating: float = 0.0,
        max_radius_km: Optional[float] = None,
        privacy_enabled: bool = True,
        epsilon: float = 1.2,
        decoy_count: int = 3,
        weights: Optional[Dict[str, float]] = None,
    ) -> Dict[str, object]:
        t0 = time.perf_counter()
        weights = weights or {"distance": 0.55, "rating": 0.25, "price": 0.10, "wait": 0.10}
        required_labels = required_labels or []

        # Step 1 (Client): Perturb coordinates & build shuffled decoy batch
        if privacy_enabled:
            pq = self.privacy.perturb_location(
                real_lat,
                real_lon,
                epsilon_per_km=epsilon,
                decoy_count=decoy_count,
                cloak_radius_km=max(1.2, (max_radius_km or 4.0) * 0.4),
            )
            batch = pq.shuffled_batch
            real_slot = pq.real_batch_index
            # Triangle-inequality-aware candidate expansion to guarantee high exact recall
            # despite Planar Laplace DP noise before local client-side exact re-ranking
            candidate_k = max(k * 10, k + 45 + int(pq.noise_km * 55))
            server_radius = (max_radius_km + pq.noise_km + 1.5) if max_radius_km is not None else None
        else:
            pq = None
            batch = [{"slot": 0, "lat": real_lat, "lon": real_lon}]
            real_slot = 0
            candidate_k = k
            server_radius = max_radius_km

        # Step 2 (Server): Execute uniform Bitmask k-D Tree lookup for EVERY slot in batch
        t_srv0 = time.perf_counter()
        slot_responses: Dict[int, List[Tuple[float, Store]]] = {}
        real_metrics = {"visited": 0, "pruned_mask": 0, "pruned_attr": 0, "pruned_bbox": 0}
        for item in batch:
            cands, m = self.tree.query_knn_candidates(
                query_lat=item["lat"],
                query_lon=item["lon"],
                k=candidate_k,
                required_labels=required_labels,
                match_mode=match_mode,
                only_open=only_open,
                min_rating=min_rating,
                max_radius_km=server_radius,
            )
            slot_responses[item["slot"]] = cands
            if item["slot"] == real_slot:
                real_metrics = m

        # Step 2b (Triangle-Inequality Exact Recall Guarantee):
        # Verify whether furthest candidate from perturbed center covers (r_k_local + noise_km).
        # If not, widen uniformly across the batch using a quantized radius.
        raw_candidates = slot_responses[real_slot]
        if privacy_enabled and pq is not None and len(raw_candidates) >= candidate_k:
            local_dists = sorted(
                haversine_km(real_lat, real_lon, s.lat, s.lon) for _, s in raw_candidates
            )
            r_k_local = local_dists[min(k - 1, len(local_dists) - 1)]
            d_pert_max = raw_candidates[-1][0]
            required_pert_radius = r_k_local + pq.noise_km
            if d_pert_max < required_pert_radius:
                quantized_r = math.ceil(required_pert_radius * 2.0) / 2.0
                if server_radius is not None:
                    quantized_r = min(quantized_r, server_radius)
                expanded_k = max(candidate_k * 3, len(self.tree.index_by_id))
                for item in batch:
                    cands, m = self.tree.query_knn_candidates(
                        query_lat=item["lat"],
                        query_lon=item["lon"],
                        k=expanded_k,
                        required_labels=required_labels,
                        match_mode=match_mode,
                        only_open=only_open,
                        min_rating=min_rating,
                        max_radius_km=quantized_r,
                    )
                    slot_responses[item["slot"]] = cands
                    if item["slot"] == real_slot:
                        real_metrics = m
                raw_candidates = slot_responses[real_slot]

        server_ms = round((time.perf_counter() - t_srv0) * 1000.0, 4)

        # Step 3 (Client): Discard decoys locally, compute EXACT distances & composite scores
        scored: List[Dict[str, object]] = []
        dist_fn = road_network_km if distance_metric == "road" else haversine_km

        prelim: List[Tuple[float, float, Store]] = []
        for _, store in raw_candidates:
            exact_h = round(haversine_km(real_lat, real_lon, store.lat, store.lon), 4)
            exact_d = round(dist_fn(real_lat, real_lon, store.lat, store.lon), 4)
            if max_radius_km is not None and exact_h > max_radius_km:
                continue
            prelim.append((exact_d, exact_h, store))

        max_d_ref = max((x[0] for x in prelim), default=3.0)
        for exact_d, exact_h, store in prelim:
            score = compute_composite_score(exact_d, max_d_ref, store, weights)
            entry = store.to_dict()
            entry["exact_distance_km"] = exact_d
            entry["haversine_km"] = exact_h
            entry["composite_score"] = score
            scored.append(entry)

        # Rank primarily by composite score (or pure distance if weight=1.0)
        scored.sort(key=lambda s: (-float(s["composite_score"]), float(s["exact_distance_km"])))
        top_results = scored[:k]
        total_ms = round((time.perf_counter() - t0) * 1000.0, 4)

        # Build Server vs Client transparency payload
        server_view = {
            "received_batch": batch,
            "knows_real_location": not privacy_enabled,
            "knows_real_slot": not privacy_enabled,
            "required_labels": required_labels,
            "match_mode": match_mode,
            "candidate_k_per_slot": candidate_k,
        }
        client_view = {
            "real_location": {"lat": real_lat, "lon": real_lon},
            "perturbed_location": (
                {"lat": pq.perturbed_lat, "lon": pq.perturbed_lon} if pq else {"lat": real_lat, "lon": real_lon}
            ),
            "perturbation_noise_km": pq.noise_km if pq else 0.0,
            "epsilon": epsilon if privacy_enabled else None,
            "decoy_count": len(pq.decoy_points) if pq else 0,
            "candidates_evaluated_locally": len(raw_candidates),
            "privacy_budget": self.privacy.status(),
        }

        return {
            "results": top_results,
            "candidates": [s.to_dict() for _, s in raw_candidates],
            "tree_metrics": real_metrics,
            "timings_ms": {
                "server_kd_ms": server_ms,
                "total_end_to_end_ms": total_ms,
            },
            "server_view": server_view,
            "client_view": client_view,
        }

    def plan_multi_stop_trip(
        self,
        real_lat: float,
        real_lon: float,
        categories: List[str],
        distance_metric: str = "road",
        only_open: bool = True,
    ) -> Dict[str, object]:
        """Plan an optimal greedy multi-stop errand route covering all requested categories.

        Example: ['grocery', 'pharmacy', 'ev_charging'] -> selects nearest store sequence
        starting from user's location and chaining store-to-store.
        """
        t0 = time.perf_counter()
        if not categories:
            return {"stops": [], "total_distance_km": 0.0, "elapsed_ms": 0.0}

        dist_fn = road_network_km if distance_metric == "road" else haversine_km
        remaining = list(dict.fromkeys(categories))
        cur_lat, cur_lon = real_lat, real_lon
        stops: List[Dict[str, object]] = []
        visited_ids = set()
        total_dist = 0.0

        while remaining:
            best_store: Optional[Store] = None
            best_cat = remaining[0]
            best_leg_km = float("inf")

            # Query Bitmask k-D tree per remaining category from current waypoint
            for cat in remaining:
                cands, _ = self.tree.query_knn_candidates(
                    query_lat=cur_lat,
                    query_lon=cur_lon,
                    k=6,
                    required_labels=[cat],
                    match_mode="any",
                    only_open=only_open,
                )
                for _, st in cands:
                    if st.store_id in visited_ids:
                        continue
                    leg_km = dist_fn(cur_lat, cur_lon, st.lat, st.lon)
                    if leg_km < best_leg_km:
                        best_leg_km = leg_km
                        best_store = st
                        best_cat = cat

            if best_store is None:
                break

            visited_ids.add(best_store.store_id)
            # Check if this single store covers multiple needed categories (multi-label bonus!)
            covered_now = [c for c in remaining if c in best_store.labels]
            if not covered_now:
                covered_now = [best_cat]
            remaining = [c for c in remaining if c not in covered_now]

            total_dist = round(total_dist + best_leg_km, 4)
            stop_info = best_store.to_dict()
            stop_info["leg_distance_km"] = round(best_leg_km, 4)
            stop_info["cumulative_distance_km"] = total_dist
            stop_info["satisfied_categories"] = covered_now
            stops.append(stop_info)
            cur_lat, cur_lon = best_store.lat, best_store.lon

        # 2-Opt local search refinement over selected stops starting from (real_lat, real_lon)
        greedy_dist = total_dist
        if len(stops) >= 3:
            def _route_len(seq: List[Dict[str, object]]) -> float:
                d = dist_fn(real_lat, real_lon, float(seq[0]["lat"]), float(seq[0]["lon"]))
                for idx in range(len(seq) - 1):
                    d += dist_fn(
                        float(seq[idx]["lat"]),
                        float(seq[idx]["lon"]),
                        float(seq[idx + 1]["lat"]),
                        float(seq[idx + 1]["lon"]),
                    )
                return d

            improved = True
            best_len = _route_len(stops)
            while improved:
                improved = False
                for i in range(len(stops) - 1):
                    for j in range(i + 1, len(stops)):
                        candidate_seq = stops[:i] + list(reversed(stops[i : j + 1])) + stops[j + 1 :]
                        cand_len = _route_len(candidate_seq)
                        if cand_len + 1e-6 < best_len:
                            stops = candidate_seq
                            best_len = cand_len
                            improved = True
                            break
                    if improved:
                        break

        # Recompute leg and cumulative distances cleanly after 2-Opt
        cum = 0.0
        p_lat, p_lon = real_lat, real_lon
        for st in stops:
            leg = round(dist_fn(p_lat, p_lon, float(st["lat"]), float(st["lon"])), 4)
            cum = round(cum + leg, 4)
            st["leg_distance_km"] = leg
            st["cumulative_distance_km"] = cum
            p_lat, p_lon = float(st["lat"]), float(st["lon"])

        requested_count = len(list(dict.fromkeys(categories)))
        stops_saved = max(0, requested_count - len(remaining) - len(stops))

        return {
            "stops": stops,
            "uncovered_categories": remaining,
            "greedy_distance_km": greedy_dist,
            "total_distance_km": round(cum, 4),
            "stops_saved_via_multilabel": stops_saved,
            "two_opt_applied": len(stops) >= 3,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 4),
        }
