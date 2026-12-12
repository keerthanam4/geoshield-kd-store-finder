# GeoShield k-D: Privacy-Preserving Multi-Label Store Finder (Hyderabad & Global)

[![Live Demo](https://img.shields.io/badge/Live%20Demo-Vercel-000000?style=for-the-badge&logo=vercel)](https://geoshield-kd-store-finder.vercel.app)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20External-10B981?style=for-the-badge)](#)

An upgraded, full-stack **Location-Based Store Finder using Dynamic Bitmask k-D Trees**, built to analyze and resolve the core architectural drawbacks of the base research paper:

> **Base Paper:** *Efficient and Privacy-Preserving Multi-Label Nearest Neighbors Query for Location-Based Recommendation Services* (`EPmNN` — Fengwei Wang, Xinyu Wang, et al., *IEEE Transactions on Cloud Computing*, 2026).

🌐 **Live Production App:** **[geoshield-kd-store-finder.vercel.app](https://geoshield-kd-store-finder.vercel.app)**

---

## 📸 Screenshots

### 1. Google-Maps-Style Explorer (Hyderabad + k-D Grid + Privacy Cloud + OSRM Road Route)
![Explore Map with Hyderabad OSRM Route and k-D Grid](docs/screenshots/01-explore-map.png)

### 2. Side-by-Side Live Query Battle (`EPmNN` vs. `GeoShield Dynamic k-D`)
![Live Query Battle Modal](docs/screenshots/02-query-battle.png)

### 3. Interactive SVG k-D Tree & 12-Bit Subtree Bitmask Inspector
![Interactive k-D Tree Inspector](docs/screenshots/03-kd-tree-inspector.png)

### 4. Research Evaluation, Empirical Scaling & Drawbacks Lab
![Research & Drawbacks Lab](docs/screenshots/04-research-lab.png)

---

## 🔬 Base Paper Drawbacks & Our Resolutions

| # | Base Paper Drawback (`EPmNN` / `Vo²d`-Tree + SHE) | Resolution in `GeoShield k-D` | Implementation |
|---|---|---|---|
| **1** | **Static Index & High Update Cost:** `Vo²d`-tree relies on static Voronoi cells & overlapping tables; adding, editing, or removing stores forces full reconstruction. | **Dynamic Lazy-Rebalancing k-D Tree:** `O(log N)` incremental inserts, in-place updates, tombstone soft-deletes, and localized scapegoat-style subtree rebalancing. | [kd_tree.py](kd_tree.py) |
| **2** | **Combinatorial Overlapping Table Explosion:** Multi-label Voronoi overlapping tables grow at `O(\|L\|²)` pairs in build time and storage as categories increase. | **64-Bit Subtree Bitmask + Bounds Pruning:** Each k-D node stores one integer bitwise-OR label mask + `has_open` / `max_rating` bounds for `O(1)` subtree pruning. | [kd_tree.py](kd_tree.py) |
| **3** | **Heavy SHE Ciphertext Traversal Latency:** Running modular Symmetric Homomorphic Encryption arithmetic and comparisons at visited nodes incurs high CPU delay. | **Planar Laplace Geo-Indistinguishability (`ε`-DP) + Triangle-Inequality Local Re-Ranking:** Fast k-D candidate fetch + exact local ranking with **100% Top-k recall**. | [privacy.py](privacy.py), [recommender.py](recommender.py) |
| **4** | **Access Pattern & Hotspot Leakage:** Repeated single-point queries expose home/work spatial hotspots to an honest-but-curious server. | **Shuffled Decoy Query Batching + Privacy Budget (`ε`) Meter + Adversary Inference Audit:** Mixes the cloaked query with realistic decoy slots. | [privacy.py](privacy.py) |
| **5** | **Euclidean-Only Single-Criterion NN:** Ignores actual road detours, store ratings, price tiers, open hours, wait times, and multi-stop errands. | **Live OSRM Road Routing + Multi-Criteria Scoring + 2-Opt Multi-Stop Trip Planner:** Turn-by-turn street routes and optimal multi-category errand chaining. | [recommender.py](recommender.py), [server.py](server.py) |
| **6** | **No Real Map or Interactive Lab:** Purely theoretical simulation with no usable store-finder UX or tree/privacy visualizers. | **Google-Maps-Style Hyderabad & Global Web App:** Street/Satellite/Dark tiles, global geocoding, live OSM POI sync, animated k-D trace, and Guided Viva Tour. | [public/index.html](public/index.html), [public/app.js](public/app.js) |

---

## ✨ Key Features

* **Hyderabad Default + Worldwide Coverage:** Pre-seeded across **14 Hyderabad neighborhoods** (*Banjara Hills, Jubilee Hills, HITEC City, Gachibowli, Kondapur, Miyapur, KPHB, Ameerpet, Somajiguda, Secunderabad, Uppal, LB Nagar, Charminar, Mehdipatnam*) plus OpenStreetMap Nominatim global search, GPS pin, and **Live OSM Overpass POI Sync**.
* **Google-Maps-Grade UI:** Omni-search autocomplete, Street/Satellite/Dark map switcher, Store Detail Drawer, live OSRM turn-by-turn Road Directions, and Multi-Stop Errand Route Planner.
* **Interactive Research Visualizers:** Toggleable k-D Partition Grid, Base Paper Static Voronoi Grid overlay, animated step-by-step k-D Bitmask Pruning Trace, Privacy Cloud & Decoy visualization, SVG Binary k-D Tree Inspector, and **🎓 6-Step Guided Viva Tour**.
* **Empirical Benchmark Suite:** Live side-by-side **⚔️ Query Battle**, Scaling Sweep (`N = 100 → 800`), Label-Explosion (`L = 3 → 11`) & Privacy-Utility (`ε = 0.4 → 3.0`) ablations, and 1-click Markdown report export.

---

## 📁 Project Structure

```text
kd-store-finder/
├── api/index.py          # Vercel Python Serverless Function entrypoint
├── public/               # Static Google-Maps-style frontend (served via Vercel CDN & server.py)
│   ├── index.html
│   ├── styles.css
│   └── app.js
├── docs/screenshots/     # README showcase screenshots
├── tests/test_system.py  # Automated unit & end-to-end HTTP API test suite
├── kd_tree.py            # Dynamic Bitmask k-D Tree, localized rebalancing & pruning trace
├── privacy.py            # Planar Laplace Geo-Indistinguishability & decoy query batching
├── recommender.py        # Multi-criteria Top-k re-ranking & 2-Opt multi-stop trip planner
├── base_paper_sim.py     # EPmNN (Vo²d + SHE) reference simulator & ablation benchmarks
├── store_data.py         # Hyderabad 14-district dataset, landmarks & global seeder
├── server.py             # Zero-dependency Python REST API, OSRM & Nominatim/Overpass proxies
└── vercel.json           # Vercel Python rewrite & CDN configuration
```

---

## 🚀 Running Locally

Zero external Python dependencies required (Python 3.12+ standard library only):

```powershell
# 1. Run automated unit & API tests
python -m unittest discover -s tests -v

# 2. Start the interactive web dashboard
python server.py
```

Then open **http://127.0.0.1:8765** in your browser.
