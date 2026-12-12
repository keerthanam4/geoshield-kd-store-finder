# GeoShield k-D: Privacy-Preserving Multi-Label Store Finder (Hyderabad & Global)

An upgraded, full-fledged **Location-Based Store Finder using Dynamic Bitmask k-D Trees**, built to analyze and resolve the core architectural drawbacks of the base research paper:
> **Base Paper:** *Efficient and Privacy-Preserving Multi-Label Nearest Neighbors Query for Location-Based Recommendation Services* (EPmNN — Fengwei Wang, Xinyu Wang, et al., *IEEE Transactions on Cloud Computing*).

---

## 1. Base Paper Drawbacks & Our Resolutions

| # | Base Paper Drawback (`EPmNN` / `Vo²d`-Tree + SHE) | Resolution in `GeoShield k-D` | Implementation |
|---|---|---|---|
| 1 | **Static Index & High Update Cost:** `Vo²d`-tree relies on static Voronoi cells & overlapping tables; adding/editing/removing stores forces full reconstruction. | **Dynamic Lazy-Rebalancing k-D Tree:** `O(log N)` incremental inserts, in-place updates, soft-delete tombstones, and scapegoat-style localized subtree rebalancing. | [kd_tree.py](kd_tree.py) |
| 2 | **Combinatorial Overlapping Tables:** Multi-label Voronoi overlapping tables grow at `O(\|L\|²)` in preprocessing time and metadata entries as label count increases. | **64-Bit Subtree Bitmask Pruning:** Each k-D node stores one integer bitwise-OR label mask + attribute bounds (`has_open`, `max_rating`) for `O(1)` subtree pruning. | [kd_tree.py](kd_tree.py) |
| 3 | **Heavy SHE Ciphertext Traversal Latency:** Running Symmetric Homomorphic Encryption arithmetic & comparisons at traversed tree nodes incurs high CPU latency. | **Planar Laplace Geo-Indistinguishability (`ε`-DP) + Triangle-Inequality Local Re-Ranking:** Fast server k-D candidate retrieval + exact client-side ranking (`100%` recall). | [privacy.py](privacy.py), [recommender.py](recommender.py) |
| 4 | **Access Pattern Leakage:** Single-point queries on an honest-but-curious cloud expose spatial hotspots over repeated queries. | **Shuffled Decoy Query Batching + Privacy Budget Tracker + Adversary Attack Audit:** Mixes the perturbed query inside shuffled decoy slots and tracks cumulative `ε`. | [privacy.py](privacy.py) |
| 5 | **Euclidean-Only Single-Criterion NN:** Ignores road detours, ratings, price tiers, open hours, wait times, and multi-stop errands. | **Real Road Routing (OSRM + Urban Fallback) + Multi-Criteria Top-k + 2-Opt Multi-Stop Trip Planner:** Weighted scoring and optimal multi-category errand route chaining. | [recommender.py](recommender.py), [server.py](server.py) |
| 6 | **No Real Map or Empirical Lab:** Lacks real map UX, tree inspection, and visual comparison against the base paper. | **Google-Maps-Style Hyderabad & Global Web App:** Real Street/Satellite/Dark map, global geocoding, animated k-D pruning trace, Voronoi vs. k-D overlay, interactive SVG Tree Inspector, and Research Benchmark Lab. | [server.py](server.py), [static/index.html](static/index.html) |

---

## 2. Project Structure

- `kd_tree.py` — `DynamicKDTree`, 64-bit `LabelBitmask` pruning, Haversine & Road-Network distance, localized rebalancing, step-by-step query trace, and SVG tree snapshot export.
- `privacy.py` — `GeoPrivacyEngine` with Planar Laplace Geo-Indistinguishability (`Lambert W_{-1}`), shuffled decoy query batching, and adversary reconstruction audit.
- `store_data.py` — 14-district Hyderabad Metro dataset, landmark directory, CSV import/export, and global `generate_stores_around(lat, lon)` seeder.
- `recommender.py` — `PrivacyPreservingStoreFinder` with Triangle-Inequality exact recall guarantee, weighted composite scoring, and 2-Opt Multi-Stop Errand Route planner.
- `base_paper_sim.py` — `BasePaperEPmNNSimulator` (`Vo²d` Voronoi grid + overlapping table + 512-bit modular SHE ciphertext simulation), scaling sweep, label-explosion ablation, and privacy-utility sweep.
- `server.py` — Zero-dependency Python 3.12 REST API, OpenStreetMap Nominatim geocoding proxy, OSRM road-routing proxy, and static web server (`http://127.0.0.1:8765`).
- `static/` — Google-Maps-style Explorer UI, Interactive SVG k-D Tree Inspector, Store & City Manager, and Research & Drawbacks Lab.
- `tests/test_system.py` — Unit & end-to-end HTTP API test suite.

---

## 3. Running Locally

Zero external Python dependencies required (Python 3.12+ standard library only):

```powershell
# Run automated unit & API tests
python -m unittest discover -s tests -v

# Start interactive web dashboard
python server.py
```

Then open `http://127.0.0.1:8765` in your browser.
