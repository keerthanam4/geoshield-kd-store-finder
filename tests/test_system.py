"""Comprehensive tests for GeoShield k-D Store Finder and Base Paper Simulator."""

from __future__ import annotations

import io
import json
import os
import sys
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from base_paper_sim import run_comparative_benchmark, run_scaling_sweep
from kd_tree import DynamicKDTree, Store, haversine_km
from privacy import GeoPrivacyEngine, run_adversary_inference_audit
from recommender import PrivacyPreservingStoreFinder
from server import RequestHandler
from store_data import generate_stores, parse_stores_csv, stores_to_csv


class TestDynamicKDTree(unittest.TestCase):
    def setUp(self) -> None:
        self.stores = generate_stores(count=180, seed=11)
        self.tree = DynamicKDTree(self.stores)

    def test_knn_matches_bruteforce_any_and_all(self) -> None:
        q_lat, q_lon = 12.965, 77.605
        for mode in ("any", "all"):
            req = ["grocery", "organic"]
            kd_res, metrics = self.tree.query_knn_candidates(
                q_lat, q_lon, k=5, required_labels=req, match_mode=mode, only_open=True
            )
            kd_ids = [s.store_id for _, s in kd_res]

            # Brute-force reference
            req_set = set(req)
            filtered = []
            for s in self.stores:
                if not s.is_open:
                    continue
                s_set = set(s.labels)
                ok = bool(s_set & req_set) if mode == "any" else req_set.issubset(s_set)
                if ok:
                    filtered.append((haversine_km(q_lat, q_lon, s.lat, s.lon), s.store_id))
            filtered.sort()
            bf_ids = [sid for _, sid in filtered[:5]]

            self.assertEqual(kd_ids, bf_ids, f"Mismatch for mode={mode}")
            self.assertGreater(metrics["pruned_mask"] + metrics["pruned_bbox"], 0)

    def test_dynamic_insert_update_and_soft_delete(self) -> None:
        initial_builds = self.tree.stats["full_rebuilds"]
        # Insert 15 dynamic stores near a cluster
        for i in range(15):
            st = Store(
                store_id=f"DYN-{i}",
                name=f"Dyn Store {i}",
                lat=12.97 + i * 0.0005,
                lon=77.59 + i * 0.0005,
                labels=["ev_charging", "24_7"],
                rating=4.9,
                is_open=True,
            )
            self.tree.insert(st)

        # Full rebuilds must NOT increase on dynamic inserts!
        self.assertEqual(self.tree.stats["full_rebuilds"], initial_builds)
        self.assertEqual(len(self.tree.active_stores()), 195)

        # Update attributes in-place
        updated = Store(
            store_id="DYN-0",
            name="Dyn Store 0 Updated",
            lat=12.97,
            lon=77.59,
            labels=["pharmacy", "24_7"],
            rating=3.2,
            is_open=False,
        )
        upd_res = self.tree.update_store(updated)
        self.assertTrue(upd_res.get("in_place"))

        # Soft delete half of dynamic stores
        for i in range(8):
            del_res = self.tree.soft_delete(f"DYN-{i}")
            self.assertTrue(del_res["deleted"])
        self.assertEqual(len(self.tree.active_stores()), 187)
        self.assertEqual(self.tree.stats["full_rebuilds"], initial_builds)


class TestPrivacyAndRecommender(unittest.TestCase):
    def test_privacy_perturbation_and_decoy_batch(self) -> None:
        priv = GeoPrivacyEngine()
        pq = priv.perturb_location(12.9716, 77.5946, epsilon_per_km=1.0, decoy_count=4)
        self.assertEqual(len(pq.shuffled_batch), 5)
        self.assertTrue(0 <= pq.real_batch_index < 5)
        self.assertGreater(pq.noise_km, 0.0)
        self.assertAlmostEqual(priv.total_epsilon_spent, 1.0)

    def test_search_and_multi_stop_trip(self) -> None:
        stores = generate_stores(count=200, seed=42)
        tree = DynamicKDTree(stores)
        priv = GeoPrivacyEngine()
        finder = PrivacyPreservingStoreFinder(tree, priv)

        res = finder.search(
            real_lat=12.9716,
            real_lon=77.5946,
            k=5,
            required_labels=["grocery", "pharmacy"],
            match_mode="any",
            distance_metric="road",
            privacy_enabled=True,
            epsilon=1.2,
            decoy_count=3,
        )
        self.assertEqual(len(res["results"]), 5)
        self.assertFalse(res["server_view"]["knows_real_location"])
        self.assertEqual(len(res["server_view"]["received_batch"]), 4)

        trip = finder.plan_multi_stop_trip(
            real_lat=12.9716,
            real_lon=77.5946,
            categories=["grocery", "pharmacy", "ev_charging"],
            only_open=True,
        )
        self.assertEqual(trip["uncovered_categories"], [])
        self.assertGreater(len(trip["stops"]), 0)
        self.assertGreater(trip["total_distance_km"], 0.0)


class TestBenchmarkAndHTTPServer(unittest.TestCase):
    def test_comparative_benchmark_shows_improvements(self) -> None:
        report = run_comparative_benchmark(num_stores=120, k=5, labels=["grocery", "pharmacy", "cafe"])
        base = report["base_paper"]
        prop = report["proposed_system"]
        self.assertGreater(base["she_ciphertext_ops"], 0)
        self.assertEqual(prop["she_ciphertext_ops"], 0)
        self.assertLess(prop["dynamic_update_ms"], base["dynamic_update_ms"])
        self.assertEqual(prop["geodesic_topk_recall_pct"], 100.0)

    def _dispatch_http(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict | str]:
        raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
        headers = f"Host: localhost\r\nContent-Length: {len(raw_body)}\r\n"
        if body is not None:
            headers += "Content-Type: application/json\r\n"
        raw_req = f"{method} {path} HTTP/1.1\r\n{headers}\r\n".encode("utf-8") + raw_body

        class _FakeSocket:
            def __init__(self, data: bytes) -> None:
                self._in = io.BytesIO(data)
                self._out = io.BytesIO()

            def makefile(self, mode: str, *args, **kwargs):
                return self._in if "r" in mode else self._out

            def sendall(self, data: bytes) -> None:
                self._out.write(data)

        sock = _FakeSocket(raw_req)
        RequestHandler(sock, ("127.0.0.1", 12345), None)
        raw_resp = sock._out.getvalue().decode("utf-8", errors="replace")
        head, _, resp_body = raw_resp.partition("\r\n\r\n")
        status_code = int(head.splitlines()[0].split()[1])
        try:
            return status_code, json.loads(resp_body)
        except json.JSONDecodeError:
            return status_code, resp_body

    def test_end_to_end_http_api(self) -> None:
        code, html = self._dispatch_http("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn("GeoShield Store Finder | Hyderabad", html)

        code, state_data = self._dispatch_http("GET", "/api/state")
        self.assertEqual(code, 200)
        self.assertEqual(state_data["city"], "hyderabad")
        self.assertGreaterEqual(len(state_data["districts"]), 8)
        self.assertGreaterEqual(state_data["store_count"], 200)

        code, search_data = self._dispatch_http(
            "POST", "/api/search", {"lat": 17.4156, "lon": 78.4347, "k": 4, "labels": ["cafe"]}
        )
        self.assertEqual(code, 200)
        self.assertEqual(len(search_data["results"]), 4)

        code, add_data = self._dispatch_http(
            "POST",
            "/api/stores",
            {"store_id": "API-TEST-1", "name": "API Test Mart", "lat": 17.416, "lon": 78.436, "labels": ["grocery"]},
        )
        self.assertEqual(code, 201)
        self.assertEqual(add_data["store"]["store_id"], "API-TEST-1")

        code, put_data = self._dispatch_http("PUT", "/api/stores/API-TEST-1", {"is_open": False})
        self.assertEqual(code, 200)
        self.assertFalse(put_data["store"]["is_open"])

        code, del_data = self._dispatch_http("DELETE", "/api/stores/API-TEST-1")
        self.assertEqual(code, 200)
        self.assertTrue(del_data["operation"]["deleted"])

        code, bench_data = self._dispatch_http(
            "POST", "/api/benchmark", {"num_stores": 100, "k": 5, "labels": ["grocery", "pharmacy"]}
        )
        self.assertEqual(code, 200)
        self.assertIn("improvements", bench_data)

        code, box_data = self._dispatch_http(
            "POST",
            "/api/box",
            {"min_lat": 17.35, "max_lat": 17.48, "min_lon": 78.36, "max_lon": 78.52, "labels": ["grocery"]},
        )
        self.assertEqual(code, 200)
        self.assertGreater(box_data["count"], 0)

        code, atk_data = self._dispatch_http(
            "POST", "/api/privacy/attack-sim", {"lat": 17.4156, "lon": 78.4347, "epsilon": 1.0, "decoy_count": 4}
        )
        self.assertEqual(code, 200)
        self.assertGreater(atk_data["adversary_single_query_err_km"], 0.1)
        self.assertEqual(atk_data["k_anonymity_factor"], 5)

        code, reb_data = self._dispatch_http("POST", "/api/tree/rebalance", {})
        self.assertEqual(code, 200)
        self.assertEqual(reb_data["health"]["tombstone_count"], 0)

        code, sweep_data = self._dispatch_http(
            "POST", "/api/benchmark/sweep", {"sizes": [80, 140], "k": 5, "labels": ["grocery", "cafe"]}
        )
        self.assertEqual(code, 200)
        self.assertEqual(len(sweep_data["points"]), 2)

        code, csv_text = self._dispatch_http("GET", "/api/stores/export")
        self.assertEqual(code, 200)
        self.assertIn("store_id,name,lat,lon", csv_text)

        # Reset to Manhattan preset and verify coordinates/bounds update
        code, reset_data = self._dispatch_http("POST", "/api/stores/reset", {"count": 90, "city": "manhattan"})
        self.assertEqual(code, 200)
        self.assertEqual(reset_data["city"], "manhattan")
        self.assertEqual(reset_data["store_count"], 90)

        # Test new research & Google-Maps endpoints: snapshot, trace, voronoi, geocode, route, seed-around, ablation
        code, snap = self._dispatch_http("GET", "/api/tree/snapshot?max_depth=3")
        self.assertEqual(code, 200)
        self.assertIsNotNone(snap["root"])

        code, trace = self._dispatch_http(
            "POST", "/api/search/trace", {"lat": 40.7549, "lon": -73.9840, "k": 3, "labels": ["grocery"]}
        )
        self.assertEqual(code, 200)
        self.assertGreater(len(trace["events"]), 0)

        code, vor = self._dispatch_http("GET", "/api/voronoi-overlay?labels=grocery")
        self.assertEqual(code, 200)
        self.assertGreater(vor["cell_count"], 0)

        code, geo = self._dispatch_http("GET", "/api/geocode?q=Charminar")
        self.assertEqual(code, 200)
        self.assertGreater(len(geo["results"]), 0)

        code, route = self._dispatch_http(
            "POST",
            "/api/route",
            {"waypoints": [{"lat": 17.4156, "lon": 78.4347}, {"lat": 17.4435, "lon": 78.3772}]},
        )
        self.assertEqual(code, 200)
        self.assertGreater(len(route["coordinates"]), 1)

        code, seeded = self._dispatch_http(
            "POST",
            "/api/stores/seed-around",
            {"lat": 17.9689, "lon": 79.5941, "place_name": "Warangal", "count": 60},
        )
        self.assertEqual(code, 200)
        self.assertEqual(seeded["store_count"], 60)

        code, abl = self._dispatch_http("POST", "/api/benchmark/ablation", {"num_stores": 90, "k": 3})
        self.assertEqual(code, 200)
        self.assertEqual(len(abl["label_sweep"]), 5)
        self.assertEqual(len(abl["privacy_sweep"]), 5)

        code, battle = self._dispatch_http(
            "POST", "/api/battle", {"lat": 17.4156, "lon": 78.4347, "k": 4, "labels": ["grocery", "pharmacy"]}
        )
        self.assertEqual(code, 200)
        self.assertGreater(battle["speedup_x"], 1.0)
        self.assertEqual(battle["proposed"]["she_ciphertext_ops"], 0)
        self.assertGreater(battle["base_paper"]["she_ciphertext_ops"], 0)

        # Restore default Hyderabad dataset
        self._dispatch_http("POST", "/api/stores/reset", {"count": 240, "city": "hyderabad"})

        # Verify Vercel rewrite query-path routing works cleanly
        code, vstate = self._dispatch_http("GET", "/api/index.py?__path=/api/state")
        self.assertEqual(code, 200)
        self.assertEqual(vstate["city"], "hyderabad")

        code, vgeo = self._dispatch_http("GET", "/api/index.py?__path=/api/geocode&q=Charminar")
        self.assertEqual(code, 200)
        self.assertGreater(len(vgeo["results"]), 0)

        # Verify Vercel serverless handler imports cleanly
        from api.index import handler as vercel_handler
        self.assertTrue(issubclass(vercel_handler, RequestHandler))

    def test_tree_health_csv_and_attack_audit(self) -> None:
        stores = generate_stores(count=60, seed=5, city="san_francisco")
        tree = DynamicKDTree(stores)
        health = tree.tree_health()
        self.assertEqual(health["active_nodes"], 60)
        self.assertGreater(health["balance_efficiency_pct"], 70.0)

        csv_str = stores_to_csv(stores[:15])
        parsed, bounds = parse_stores_csv(csv_str)
        self.assertEqual(len(parsed), 15)
        self.assertLess(bounds["min_lat"], bounds["max_lat"])

        audit = run_adversary_inference_audit(37.7749, -122.4194, epsilon=0.8, decoy_count=3, trials=20)
        self.assertGreater(audit["avg_dp_offset_km"], 0.1)

        sweep = run_scaling_sweep(sizes=[80, 120], k=3, labels=["grocery", "pharmacy"])
        self.assertEqual(len(sweep["points"]), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
