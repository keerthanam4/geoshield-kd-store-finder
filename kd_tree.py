"""Dynamic Bitmask-Augmented k-D Tree for Multi-Label Location-Based Store Finding.

Resolves two core drawbacks of the base EPmNN (Vo2d-tree) paper:
1. Static Voronoi reconstruction overhead -> Incremental insert, soft-delete tombstones,
   and localized subtree rebalancing when imbalance exceeds threshold.
2. Combinatorial multi-label overlapping tables -> O(1) 64-bit bitwise label & status
   bitmasks per node for instant subtree pruning without overlapping tables.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


# Canonical label catalog (bit indices 0..11)
LABEL_CATALOG: Dict[str, int] = {
    "grocery": 0,
    "pharmacy": 1,
    "cafe": 2,
    "electronics": 3,
    "bakery": 4,
    "ev_charging": 5,
    "24_7": 6,
    "wheelchair_accessible": 7,
    "parking": 8,
    "pet_friendly": 9,
    "organic": 10,
    "drive_thru": 11,
}


def labels_to_mask(labels: List[str]) -> int:
    """Convert a list of category/attribute labels into a compact integer bitmask."""
    mask = 0
    for lbl in labels:
        bit = LABEL_CATALOG.get(lbl)
        if bit is not None:
            mask |= 1 << bit
    return mask


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute geodesic distance in kilometers between two WGS84 coordinates."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


def road_network_km(lat1: float, lon1: float, lat2: float, lon2: float, detour_factor: float = 1.28) -> float:
    """Approximate urban road-network distance using L1/L2 blend with street-grid alignment."""
    # Convert delta lat/lon to km around midpoint
    mid_lat = math.radians((lat1 + lat2) * 0.5)
    km_lat = abs(lat2 - lat1) * 111.32
    km_lon = abs(lon2 - lon1) * 111.32 * max(0.1, math.cos(mid_lat))
    euclid_km = math.hypot(km_lat, km_lon)
    manhattan_km = km_lat + km_lon
    # Blend Manhattan street grid and geodesic path scaled by urban detour
    return round(0.55 * euclid_km * detour_factor + 0.45 * manhattan_km, 4)


@dataclass
class Store:
    """Represents a physical store / POI in the spatial index."""

    store_id: str
    name: str
    lat: float
    lon: float
    labels: List[str]
    rating: float = 4.2
    price_tier: int = 2  # 1 ($), 2 ($$), 3 ($$$)
    is_open: bool = True
    wait_minutes: int = 5
    address: str = ""
    hours: str = "08:00 AM - 10:30 PM"
    review_count: int = 140
    district: str = ""
    label_mask: int = field(init=False)

    def __post_init__(self) -> None:
        self.label_mask = labels_to_mask(self.labels)
        if "24_7" in self.labels and self.hours == "08:00 AM - 10:30 PM":
            self.hours = "Open 24 Hours"

    def to_dict(self) -> Dict:
        return {
            "store_id": self.store_id,
            "name": self.name,
            "lat": self.lat,
            "lon": self.lon,
            "labels": self.labels,
            "rating": self.rating,
            "price_tier": self.price_tier,
            "is_open": self.is_open,
            "wait_minutes": self.wait_minutes,
            "address": self.address,
            "hours": self.hours,
            "review_count": self.review_count,
            "district": self.district,
            "label_mask": self.label_mask,
        }


@dataclass
class KDNode:
    """Node in the Dynamic Bitmask-Augmented k-D Tree."""

    store: Store
    axis: int  # 0 = lat, 1 = lon
    left: Optional["KDNode"] = None
    right: Optional["KDNode"] = None
    deleted: bool = False
    # Aggregate subtree metadata for O(1) pruning
    subtree_size: int = 1
    active_count: int = 1
    subtree_mask: int = 0
    has_open: bool = True
    max_rating: float = 0.0
    min_lat: float = 0.0
    max_lat: float = 0.0
    min_lon: float = 0.0
    max_lon: float = 0.0

    def __post_init__(self) -> None:
        self.refresh_single()

    def refresh_single(self) -> None:
        self.min_lat = self.max_lat = self.store.lat
        self.min_lon = self.max_lon = self.store.lon
        if self.deleted:
            self.active_count = 0
            self.subtree_mask = 0
            self.has_open = False
            self.max_rating = 0.0
        else:
            self.active_count = 1
            self.subtree_mask = self.store.label_mask
            self.has_open = self.store.is_open
            self.max_rating = self.store.rating

    def pull_up(self) -> None:
        """Recompute aggregate bounds and bitmasks from children in O(1)."""
        self.refresh_single()
        self.subtree_size = 1
        for child in (self.left, self.right):
            if child is None:
                continue
            self.subtree_size += child.subtree_size
            self.active_count += child.active_count
            self.subtree_mask |= child.subtree_mask
            self.has_open = self.has_open or child.has_open
            if child.max_rating > self.max_rating:
                self.max_rating = child.max_rating
            self.min_lat = min(self.min_lat, child.min_lat)
            self.max_lat = max(self.max_lat, child.max_lat)
            self.min_lon = min(self.min_lon, child.min_lon)
            self.max_lon = max(self.max_lon, child.max_lon)


class DynamicKDTree:
    """Dynamic 2D k-D Tree with bitmask pruning and localized lazy rebalancing."""

    def __init__(self, stores: Optional[List[Store]] = None, imbalance_alpha: float = 1.65) -> None:
        self.imbalance_alpha = imbalance_alpha
        self.root: Optional[KDNode] = None
        self.index_by_id: Dict[str, Store] = {}
        self.stats = {
            "total_inserts": 0,
            "total_deletes": 0,
            "total_updates": 0,
            "local_rebalances": 0,
            "full_rebuilds": 0,
            "last_build_ms": 0.0,
            "last_update_ms": 0.0,
            "last_query_nodes_visited": 0,
            "last_query_nodes_pruned_mask": 0,
            "last_query_nodes_pruned_bbox": 0,
        }
        if stores:
            self.build(stores)

    def build(self, stores: List[Store]) -> None:
        t0 = time.perf_counter()
        self.index_by_id = {s.store_id: s for s in stores}
        self.root = self._build_recursive(list(stores), depth=0)
        self.stats["full_rebuilds"] += 1
        self.stats["last_build_ms"] = round((time.perf_counter() - t0) * 1000.0, 4)

    def _build_recursive(self, items: List[Store], depth: int) -> Optional[KDNode]:
        if not items:
            return None
        axis = depth % 2
        items.sort(key=lambda s: s.lat if axis == 0 else s.lon)
        mid = len(items) // 2
        node = KDNode(store=items[mid], axis=axis)
        node.left = self._build_recursive(items[:mid], depth + 1)
        node.right = self._build_recursive(items[mid + 1 :], depth + 1)
        node.pull_up()
        return node

    def insert(self, store: Store) -> Dict[str, object]:
        """Incrementally insert a store in O(log N) and rebalance locally only if needed."""
        t0 = time.perf_counter()
        if store.store_id in self.index_by_id:
            return self.update_store(store)
        self.index_by_id[store.store_id] = store
        rebalanced = False

        def _ins(node: Optional[KDNode], depth: int) -> Tuple[KDNode, bool]:
            if node is None:
                return KDNode(store=store, axis=depth % 2), False
            axis = node.axis
            coord_new = store.lat if axis == 0 else store.lon
            coord_cur = node.store.lat if axis == 0 else node.store.lon
            local_reb = False
            if coord_new < coord_cur:
                node.left, local_reb = _ins(node.left, depth + 1)
            else:
                node.right, local_reb = _ins(node.right, depth + 1)
            node.pull_up()
            # Scapegoat-style localized rebalancing check
            left_sz = node.left.subtree_size if node.left else 0
            right_sz = node.right.subtree_size if node.right else 0
            if node.subtree_size >= 8 and max(left_sz, right_sz) > self.imbalance_alpha * (min(left_sz, right_sz) + 1):
                active = self._collect_active(node)
                rebuilt = self._build_recursive(active, depth)
                self.stats["local_rebalances"] += 1
                local_reb = True
                return rebuilt if rebuilt else node, local_reb
            return node, local_reb

        self.root, rebalanced = _ins(self.root, 0)
        self.stats["total_inserts"] += 1
        elapsed = round((time.perf_counter() - t0) * 1000.0, 4)
        self.stats["last_update_ms"] = elapsed
        return {"rebalanced_subtree": rebalanced, "elapsed_ms": elapsed}

    def soft_delete(self, store_id: str) -> Dict[str, object]:
        """O(log N) soft delete using tombstones; triggers localized cleanup only when sparse."""
        t0 = time.perf_counter()
        target = self.index_by_id.pop(store_id, None)
        if target is None:
            return {"deleted": False, "rebalanced_subtree": False, "elapsed_ms": 0.0}
        rebalanced = False

        def _del(node: Optional[KDNode], depth: int) -> Tuple[Optional[KDNode], bool]:
            if node is None:
                return None, False
            if node.store.store_id == store_id and not node.deleted:
                node.deleted = True
                node.pull_up()
                return node, False
            axis = node.axis
            coord_t = target.lat if axis == 0 else target.lon
            coord_c = node.store.lat if axis == 0 else node.store.lon
            local_reb = False
            if coord_t < coord_c:
                node.left, local_reb = _del(node.left, depth + 1)
            elif coord_t > coord_c:
                node.right, local_reb = _del(node.right, depth + 1)
            else:
                # Equal split coordinate: check both branches if needed
                node.left, reb_l = _del(node.left, depth + 1)
                node.right, reb_r = _del(node.right, depth + 1)
                local_reb = reb_l or reb_r
            if node:
                node.pull_up()
                if node.subtree_size >= 6 and node.active_count < node.subtree_size * 0.65:
                    active = self._collect_active(node)
                    rebuilt = self._build_recursive(active, depth)
                    self.stats["local_rebalances"] += 1
                    return rebuilt, True
            return node, local_reb

        self.root, rebalanced = _del(self.root, 0)
        self.stats["total_deletes"] += 1
        elapsed = round((time.perf_counter() - t0) * 1000.0, 4)
        self.stats["last_update_ms"] = elapsed
        return {"deleted": True, "rebalanced_subtree": rebalanced, "elapsed_ms": elapsed}

    def update_store(self, updated: Store) -> Dict[str, object]:
        """Update store attributes in-place if coordinates unchanged, or move dynamically."""
        t0 = time.perf_counter()
        existing = self.index_by_id.get(updated.store_id)
        if existing is None:
            return self.insert(updated)
        coords_changed = abs(existing.lat - updated.lat) > 1e-9 or abs(existing.lon - updated.lon) > 1e-9
        if coords_changed:
            self.soft_delete(updated.store_id)
            res = self.insert(updated)
            self.stats["total_updates"] += 1
            return res

        # Update attributes in-place and pull up bitmasks along search path in O(log N)
        def _upd(node: Optional[KDNode]) -> bool:
            if node is None:
                return False
            if node.store.store_id == updated.store_id and not node.deleted:
                node.store = updated
                node.pull_up()
                return True
            axis = node.axis
            coord_u = updated.lat if axis == 0 else updated.lon
            coord_c = node.store.lat if axis == 0 else node.store.lon
            found = False
            if coord_u <= coord_c:
                found = _upd(node.left)
            if not found and coord_u >= coord_c:
                found = _upd(node.right)
            if found:
                node.pull_up()
            return found

        _upd(self.root)
        self.index_by_id[updated.store_id] = updated
        self.stats["total_updates"] += 1
        elapsed = round((time.perf_counter() - t0) * 1000.0, 4)
        self.stats["last_update_ms"] = elapsed
        return {"in_place": True, "elapsed_ms": elapsed}

    def _collect_active(self, node: Optional[KDNode]) -> List[Store]:
        if node is None:
            return []
        res: List[Store] = []
        stack = [node]
        while stack:
            cur = stack.pop()
            if not cur.deleted:
                res.append(cur.store)
            if cur.left:
                stack.append(cur.left)
            if cur.right:
                stack.append(cur.right)
        return res

    def active_stores(self) -> List[Store]:
        return list(self.index_by_id.values())

    def query_knn_candidates(
        self,
        query_lat: float,
        query_lon: float,
        k: int = 5,
        required_labels: Optional[List[str]] = None,
        match_mode: str = "any",  # "any" or "all"
        only_open: bool = False,
        min_rating: float = 0.0,
        max_radius_km: Optional[float] = None,
    ) -> Tuple[List[Tuple[float, Store]], Dict[str, int]]:
        """Execute Bitmask-Pruned k-NN / Range query using geodesic bounding-box pruning."""
        import heapq

        req_mask = labels_to_mask(required_labels or [])
        # Max-heap storing (-distance_km, tie_idx, Store)
        heap: List[Tuple[float, int, Store]] = []
        tie = 0
        metrics = {"visited": 0, "pruned_mask": 0, "pruned_attr": 0, "pruned_bbox": 0}

        def _bbox_min_dist_km(node: KDNode) -> float:
            clat = min(max(query_lat, node.min_lat), node.max_lat)
            clon = min(max(query_lon, node.min_lon), node.max_lon)
            return haversine_km(query_lat, query_lon, clat, clon)

        def _matches_mask(mask_val: int, is_subtree: bool) -> bool:
            if req_mask == 0:
                return True
            if is_subtree:
                if match_mode == "all":
                    return (mask_val & req_mask) == req_mask
                return (mask_val & req_mask) != 0
            if match_mode == "all":
                return (mask_val & req_mask) == req_mask
            return (mask_val & req_mask) != 0

        def _search(node: Optional[KDNode]) -> None:
            nonlocal tie
            if node is None or node.active_count == 0:
                return
            metrics["visited"] += 1

            # 1. O(1) Bitmask pruning (replaces Vo2d overlapping tables)
            if not _matches_mask(node.subtree_mask, is_subtree=True):
                metrics["pruned_mask"] += 1
                return

            # 2. Attribute bounds pruning
            if (only_open and not node.has_open) or node.max_rating < min_rating:
                metrics["pruned_attr"] += 1
                return

            # 3. Spatial bounding-box pruning
            current_worst = -heap[0][0] if len(heap) >= k else float("inf")
            limit_km = min(current_worst, max_radius_km) if max_radius_km is not None else current_worst
            if _bbox_min_dist_km(node) > limit_km:
                metrics["pruned_bbox"] += 1
                return

            # Evaluate current node store
            if not node.deleted:
                s = node.store
                if (
                    _matches_mask(s.label_mask, is_subtree=False)
                    and (not only_open or s.is_open)
                    and s.rating >= min_rating
                ):
                    d_km = haversine_km(query_lat, query_lon, s.lat, s.lon)
                    if max_radius_km is None or d_km <= max_radius_km:
                        if len(heap) < k:
                            tie += 1
                            heapq.heappush(heap, (-d_km, tie, s))
                        elif d_km < -heap[0][0]:
                            tie += 1
                            heapq.heapreplace(heap, (-d_km, tie, s))

            # Visit closer child branch first
            q_coord = query_lat if node.axis == 0 else query_lon
            n_coord = node.store.lat if node.axis == 0 else node.store.lon
            first, second = (node.left, node.right) if q_coord < n_coord else (node.right, node.left)
            _search(first)
            _search(second)

        _search(self.root)
        results = sorted([(-neg_d, s) for neg_d, _, s in heap], key=lambda item: item[0])
        self.stats["last_query_nodes_visited"] = metrics["visited"]
        self.stats["last_query_nodes_pruned_mask"] = metrics["pruned_mask"]
        self.stats["last_query_nodes_pruned_bbox"] = metrics["pruned_bbox"]
        return results, metrics

    def get_split_segments(self, bounds: Dict[str, float], max_depth: int = 7) -> List[Dict]:
        """Return k-D tree splitting hyperplanes for interactive map visualization."""
        segments: List[Dict] = []

        def _walk(
            node: Optional[KDNode],
            min_lat: float,
            max_lat: float,
            min_lon: float,
            max_lon: float,
            depth: int,
        ) -> None:
            if node is None or depth > max_depth:
                return
            if node.axis == 0:
                # Horizontal split at store.lat
                segments.append(
                    {
                        "depth": depth,
                        "axis": "lat",
                        "lat1": node.store.lat,
                        "lon1": min_lon,
                        "lat2": node.store.lat,
                        "lon2": max_lon,
                        "store_id": node.store.store_id,
                    }
                )
                _walk(node.left, min_lat, node.store.lat, min_lon, max_lon, depth + 1)
                _walk(node.right, node.store.lat, max_lat, min_lon, max_lon, depth + 1)
            else:
                # Vertical split at store.lon
                segments.append(
                    {
                        "depth": depth,
                        "axis": "lon",
                        "lat1": min_lat,
                        "lon1": node.store.lon,
                        "lat2": max_lat,
                        "lon2": node.store.lon,
                        "store_id": node.store.store_id,
                    }
                )
                _walk(node.left, min_lat, max_lat, min_lon, node.store.lon, depth + 1)
                _walk(node.right, min_lat, max_lat, node.store.lon, max_lon, depth + 1)

        _walk(
            self.root,
            bounds["min_lat"],
            bounds["max_lat"],
            bounds["min_lon"],
            bounds["max_lon"],
            0,
        )
        return segments

    def query_box(
        self,
        min_lat: float,
        max_lat: float,
        min_lon: float,
        max_lon: float,
        required_labels: Optional[List[str]] = None,
        match_mode: str = "any",
        only_open: bool = False,
        min_rating: float = 0.0,
    ) -> Tuple[List[Store], Dict[str, int]]:
        """Orthogonal range query inside [min_lat..max_lat, min_lon..max_lon] with bitmask pruning."""
        req_mask = labels_to_mask(required_labels or [])
        found: List[Store] = []
        metrics = {"visited": 0, "pruned_mask": 0, "pruned_bbox": 0}

        def _match(mask_val: int, is_subtree: bool) -> bool:
            if req_mask == 0:
                return True
            if match_mode == "all":
                return (mask_val & req_mask) == req_mask
            return (mask_val & req_mask) != 0

        def _walk(node: Optional[KDNode]) -> None:
            if node is None or node.active_count == 0:
                return
            metrics["visited"] += 1
            if not _match(node.subtree_mask, is_subtree=True):
                metrics["pruned_mask"] += 1
                return
            if only_open and not node.has_open:
                return
            if node.max_rating < min_rating:
                return
            if node.max_lat < min_lat or node.min_lat > max_lat or node.max_lon < min_lon or node.min_lon > max_lon:
                metrics["pruned_bbox"] += 1
                return

            if not node.deleted:
                s = node.store
                if (
                    min_lat <= s.lat <= max_lat
                    and min_lon <= s.lon <= max_lon
                    and _match(s.label_mask, is_subtree=False)
                    and (not only_open or s.is_open)
                    and s.rating >= min_rating
                ):
                    found.append(s)

            _walk(node.left)
            _walk(node.right)

        _walk(self.root)
        return found, metrics

    def tree_health(self) -> Dict[str, object]:
        """Compute live structural health metrics of the Dynamic k-D Tree."""
        if self.root is None:
            return {
                "active_nodes": 0,
                "total_nodes": 0,
                "tombstone_count": 0,
                "tombstone_ratio": 0.0,
                "max_depth": 0,
                "ideal_depth": 0,
                "balance_efficiency_pct": 100.0,
            }

        total_nodes = self.root.subtree_size
        active_nodes = self.root.active_count
        tombstones = max(0, total_nodes - active_nodes)
        max_depth = 0
        stack: List[Tuple[KDNode, int]] = [(self.root, 1)]
        while stack:
            cur, d = stack.pop()
            if d > max_depth:
                max_depth = d
            if cur.left:
                stack.append((cur.left, d + 1))
            if cur.right:
                stack.append((cur.right, d + 1))

        ideal_depth = max(1, math.ceil(math.log2(max(2, total_nodes + 1))))
        balance_eff = round(min(100.0, (ideal_depth / max(1, max_depth)) * 100.0), 1)
        return {
            "active_nodes": active_nodes,
            "total_nodes": total_nodes,
            "tombstone_count": tombstones,
            "tombstone_ratio": round(tombstones / max(1, total_nodes), 3),
            "max_depth": max_depth,
            "ideal_depth": ideal_depth,
            "balance_efficiency_pct": balance_eff,
        }

    def rebalance_full(self) -> Dict[str, object]:
        """Manually compact tombstones and restore optimal median-split balance."""
        active = self.active_stores()
        self.build(active)
        return {"health": self.tree_health(), "build_ms": self.stats["last_build_ms"]}

    def export_tree_snapshot(self, max_depth: int = 4) -> Optional[Dict[str, object]]:
        """Export hierarchical tree snapshot for live SVG k-D Tree Inspector."""
        def _snap(node: Optional[KDNode], depth: int) -> Optional[Dict[str, object]]:
            if node is None or depth > max_depth:
                return None
            return {
                "store_id": node.store.store_id,
                "name": node.store.name,
                "lat": node.store.lat,
                "lon": node.store.lon,
                "axis": "lat" if node.axis == 0 else "lon",
                "depth": depth,
                "deleted": node.deleted,
                "subtree_size": node.subtree_size,
                "active_count": node.active_count,
                "subtree_mask_bin": format(node.subtree_mask, "012b"),
                "subtree_mask": node.subtree_mask,
                "has_open": node.has_open,
                "max_rating": node.max_rating,
                "left": _snap(node.left, depth + 1),
                "right": _snap(node.right, depth + 1),
            }

        return _snap(self.root, 0)

    def trace_knn_query(
        self,
        query_lat: float,
        query_lon: float,
        k: int = 5,
        required_labels: Optional[List[str]] = None,
        match_mode: str = "any",
        only_open: bool = False,
        min_rating: float = 0.0,
        max_radius_km: Optional[float] = None,
        max_events: int = 120,
    ) -> Dict[str, object]:
        """Execute Bitmask k-NN query while recording step-by-step pruning trace for visualization."""
        import heapq

        req_mask = labels_to_mask(required_labels or [])
        heap: List[Tuple[float, int, Store]] = []
        tie = 0
        events: List[Dict[str, object]] = []
        metrics = {"visited": 0, "pruned_mask": 0, "pruned_attr": 0, "pruned_bbox": 0}

        def _bbox_min_dist_km(node: KDNode) -> float:
            clat = min(max(query_lat, node.min_lat), node.max_lat)
            clon = min(max(query_lon, node.min_lon), node.max_lon)
            return haversine_km(query_lat, query_lon, clat, clon)

        def _matches_mask(mask_val: int) -> bool:
            if req_mask == 0:
                return True
            if match_mode == "all":
                return (mask_val & req_mask) == req_mask
            return (mask_val & req_mask) != 0

        def _record(node: KDNode, depth: int, status: str, reason: str) -> None:
            if len(events) >= max_events:
                return
            events.append(
                {
                    "step": len(events) + 1,
                    "store_id": node.store.store_id,
                    "store_name": node.store.name,
                    "lat": node.store.lat,
                    "lon": node.store.lon,
                    "axis": "lat" if node.axis == 0 else "lon",
                    "depth": depth,
                    "status": status,
                    "reason": reason,
                    "bbox": [node.min_lat, node.min_lon, node.max_lat, node.max_lon],
                    "subtree_mask_bin": format(node.subtree_mask, "012b"),
                }
            )

        def _search(node: Optional[KDNode], depth: int) -> None:
            nonlocal tie
            if node is None or node.active_count == 0:
                return
            metrics["visited"] += 1

            if not _matches_mask(node.subtree_mask):
                metrics["pruned_mask"] += 1
                _record(node, depth, "pruned_mask", "O(1) Bitmask mismatch — entire subtree skipped")
                return

            if (only_open and not node.has_open) or node.max_rating < min_rating:
                metrics["pruned_attr"] += 1
                _record(node, depth, "pruned_attr", "Subtree attribute bounds (open/rating) skipped")
                return

            current_worst = -heap[0][0] if len(heap) >= k else float("inf")
            limit_km = min(current_worst, max_radius_km) if max_radius_km is not None else current_worst
            if _bbox_min_dist_km(node) > limit_km:
                metrics["pruned_bbox"] += 1
                _record(node, depth, "pruned_bbox", "Geodesic bounding box farther than k-th best")
                return

            matched_node = False
            if not node.deleted:
                s = node.store
                if _matches_mask(s.label_mask) and (not only_open or s.is_open) and s.rating >= min_rating:
                    d_km = haversine_km(query_lat, query_lon, s.lat, s.lon)
                    if max_radius_km is None or d_km <= max_radius_km:
                        if len(heap) < k:
                            tie += 1
                            heapq.heappush(heap, (-d_km, tie, s))
                            matched_node = True
                        elif d_km < -heap[0][0]:
                            tie += 1
                            heapq.heapreplace(heap, (-d_km, tie, s))
                            matched_node = True

            _record(
                node,
                depth,
                "matched" if matched_node else "visited",
                "Added to Top-k candidates" if matched_node else "Descended child branches",
            )

            q_coord = query_lat if node.axis == 0 else query_lon
            n_coord = node.store.lat if node.axis == 0 else node.store.lon
            first, second = (node.left, node.right) if q_coord < n_coord else (node.right, node.left)
            _search(first, depth + 1)
            _search(second, depth + 1)

        _search(self.root, 0)
        results = sorted([(-neg_d, s) for neg_d, _, s in heap], key=lambda item: item[0])
        return {
            "results": [s.to_dict() | {"distance_km": round(d, 4)} for d, s in results],
            "metrics": metrics,
            "req_mask_bin": format(req_mask, "012b"),
            "events": events,
        }
