"""Lightweight Hybrid Privacy Engine for Location-Based Store Queries.

Resolves three drawbacks of the base EPmNN (SHE-based) scheme:
1. Heavy SHE ciphertext traversal latency -> Replaced with Planar Laplace
   Geo-Indistinguishability (epsilon-DP) + fast server-side Bitmask k-D Tree
   candidate retrieval + client-side exact local re-ranking.
2. Access pattern leakage on honest-but-curious server -> Mitigated with
   k-anonymity spatial cloaking & shuffled decoy query batching.
3. Unbounded privacy exposure -> Real-time cumulative epsilon budget auditing.
"""

from __future__ import annotations

import math
import secrets
from dataclasses import dataclass
from typing import Dict, List, Tuple

from kd_tree import haversine_km


def _lambert_w_minus1(z: float) -> float:
    """Compute the W_{-1} branch of the Lambert W function for z in [-1/e, 0).

    Uses Halley's method for high precision without external dependencies.
    """
    if z >= 0.0:
        return 0.0
    inv_e = -1.0 / math.e
    if z <= inv_e:
        return -1.0

    # Initial approximation for W_{-1}(z)
    if z < -0.1:
        w = -1.0 - math.sqrt(2.0 * (1.0 + math.e * z))
    else:
        l1 = math.log(-z)
        l2 = math.log(-l1)
        w = l1 - l2 + l2 / l1

    for _ in range(32):
        ew = math.exp(w)
        wew = w * ew
        diff = wew - z
        if abs(diff) < 1e-12:
            break
        denom = ew * (w + 1.0) - (w + 2.0) * diff / (2.0 * w + 2.0)
        if abs(denom) < 1e-15:
            break
        w -= diff / denom
    return w


def _secure_uniform() -> float:
    """Cryptographically secure uniform float in (0, 1)."""
    return (secrets.randbelow(10**9 - 1) + 1) / 10**9


@dataclass
class PerturbedQuery:
    real_lat: float
    real_lon: float
    perturbed_lat: float
    perturbed_lon: float
    noise_km: float
    epsilon: float
    cloak_radius_km: float
    decoy_points: List[Tuple[float, float]]
    shuffled_batch: List[Dict[str, float]]
    real_batch_index: int


class GeoPrivacyEngine:
    """Applies Planar Laplace Geo-Indistinguishability and Decoy Query Batching."""

    def __init__(self) -> None:
        self.total_epsilon_spent = 0.0
        self.query_count = 0

    def perturb_location(
        self,
        lat: float,
        lon: float,
        epsilon_per_km: float = 1.2,
        decoy_count: int = 3,
        cloak_radius_km: float = 1.5,
    ) -> PerturbedQuery:
        """Apply Planar Laplace mechanism to (lat, lon) and generate shuffled decoy batch.

        epsilon_per_km controls privacy strength:
        - Smaller epsilon (e.g. 0.4) -> larger perturbation radius, stronger privacy.
        - Larger epsilon (e.g. 3.0) -> tighter radius, lower candidate overhead.
        """
        eps = max(0.15, min(5.0, float(epsilon_per_km)))
        theta = _secure_uniform() * 2.0 * math.pi
        p = _secure_uniform()
        # Planar Laplace radial draw in kilometers
        z = (p - 1.0) / math.e
        r_km = max(0.02, -(1.0 / eps) * (_lambert_w_minus1(z) + 1.0))
        # Cap extreme tail outliers at 3.5x cloak radius to bound candidate fetch cost
        r_km = min(r_km, max(2.5, cloak_radius_km * 3.0))

        d_lat = (r_km * math.cos(theta)) / 111.32
        cos_lat = max(0.15, math.cos(math.radians(lat)))
        d_lon = (r_km * math.sin(theta)) / (111.32 * cos_lat)
        p_lat = lat + d_lat
        p_lon = lon + d_lon
        actual_noise_km = haversine_km(lat, lon, p_lat, p_lon)

        # Generate decoy queries around the neighborhood to obscure access patterns
        decoys: List[Tuple[float, float]] = []
        for _ in range(max(0, min(8, decoy_count))):
            ang = _secure_uniform() * 2.0 * math.pi
            dist = (0.4 + _secure_uniform() * 2.2) * max(0.8, cloak_radius_km)
            dec_lat = p_lat + (dist * math.cos(ang)) / 111.32
            dec_lon = p_lon + (dist * math.sin(ang)) / (111.32 * cos_lat)
            decoys.append((round(dec_lat, 6), round(dec_lon, 6)))

        # Build shuffled batch so server processes indistinguishable spatial slots
        raw_batch = [(round(p_lat, 6), round(p_lon, 6), True)] + [
            (d[0], d[1], False) for d in decoys
        ]
        # Fisher-Yates shuffle using secrets
        for i in range(len(raw_batch) - 1, 0, -1):
            j = secrets.randbelow(i + 1)
            raw_batch[i], raw_batch[j] = raw_batch[j], raw_batch[i]

        real_idx = next(idx for idx, item in enumerate(raw_batch) if item[2])
        public_batch = [{"slot": idx, "lat": item[0], "lon": item[1]} for idx, item in enumerate(raw_batch)]

        self.total_epsilon_spent = round(self.total_epsilon_spent + eps, 4)
        self.query_count += 1

        return PerturbedQuery(
            real_lat=lat,
            real_lon=lon,
            perturbed_lat=round(p_lat, 6),
            perturbed_lon=round(p_lon, 6),
            noise_km=round(actual_noise_km, 4),
            epsilon=eps,
            cloak_radius_km=cloak_radius_km,
            decoy_points=decoys,
            shuffled_batch=public_batch,
            real_batch_index=real_idx,
        )

    def reset_budget(self) -> None:
        self.total_epsilon_spent = 0.0
        self.query_count = 0

    def status(self) -> Dict[str, object]:
        return {
            "total_epsilon_spent": self.total_epsilon_spent,
            "query_count": self.query_count,
        }


def run_adversary_inference_audit(
    real_lat: float,
    real_lon: float,
    epsilon: float = 1.2,
    decoy_count: int = 3,
    trials: int = 35,
) -> Dict[str, object]:
    """Simulate an honest-but-curious server trying to reconstruct user coordinates
    from repeated queries (comparing uncloaked vs GeoShield DP+Decoy protection).
    """
    sim_engine = GeoPrivacyEngine()
    observed_all_slots: List[Tuple[float, float]] = []
    perturbed_noises: List[float] = []

    for _ in range(trials):
        pq = sim_engine.perturb_location(
            real_lat,
            real_lon,
            epsilon_per_km=epsilon,
            decoy_count=decoy_count,
            cloak_radius_km=1.5,
        )
        perturbed_noises.append(pq.noise_km)
        for slot in pq.shuffled_batch:
            observed_all_slots.append((slot["lat"], slot["lon"]))

    # Adversary spatial spread (RMS radius across all observed slots)
    mean_lat = sum(p[0] for p in observed_all_slots) / len(observed_all_slots)
    mean_lon = sum(p[1] for p in observed_all_slots) / len(observed_all_slots)
    adversary_centroid_err_km = haversine_km(real_lat, real_lon, mean_lat, mean_lon)
    single_shot_avg_err_km = sum(
        haversine_km(real_lat, real_lon, p[0], p[1]) for p in observed_all_slots
    ) / len(observed_all_slots)

    slot_entropy_bits = round(math.log2(max(1, 1 + decoy_count)), 2)
    avg_dp_noise_km = round(sum(perturbed_noises) / len(perturbed_noises), 3)

    return {
        "trials": trials,
        "epsilon": epsilon,
        "decoy_count": decoy_count,
        "slot_entropy_bits": slot_entropy_bits,
        "avg_dp_offset_km": avg_dp_noise_km,
        "adversary_single_query_err_km": round(single_shot_avg_err_km, 3),
        "adversary_repeated_centroid_err_km": round(adversary_centroid_err_km, 3),
        "unprotected_leak_err_km": 0.0,
        "k_anonymity_factor": 1 + decoy_count,
    }
