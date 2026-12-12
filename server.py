"""Zero-dependency HTTP REST API & Static Web Server for GeoShield k-D Store Finder."""

from __future__ import annotations

import json
import mimetypes
import os
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List
from urllib.error import URLError
from urllib.parse import parse_qs, quote, urlparse
from urllib.request import Request, urlopen

from base_paper_sim import (
    export_voronoi_grid,
    run_ablation_sweeps,
    run_comparative_benchmark,
    run_live_query_battle,
    run_scaling_sweep,
)
from kd_tree import LABEL_CATALOG, DynamicKDTree, Store, haversine_km, road_network_km
from privacy import GeoPrivacyEngine, run_adversary_inference_audit
from recommender import PrivacyPreservingStoreFinder
from store_data import (
    CITY_PRESETS,
    HYDERABAD_LANDMARKS,
    generate_stores,
    generate_stores_around,
    get_city_preset,
    parse_stores_csv,
    stores_to_csv,
)


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_PUBLIC_DIR = os.path.join(BASE_DIR, "public")
STATIC_DIR = _PUBLIC_DIR if os.path.isdir(_PUBLIC_DIR) else os.path.join(BASE_DIR, "static")


class AppState:
    """Thread-safe container holding the live Dynamic k-D Tree, City Bounds, and Privacy Engine."""

    def __init__(self, initial_count: int = 240, city: str = "hyderabad") -> None:
        self.lock = threading.Lock()
        self.city = city
        preset = get_city_preset(city)
        self.bounds = dict(preset["bounds"])
        self.center = dict(preset["center"])
        self.districts = list(preset["districts"])
        self.stores = generate_stores(count=initial_count, seed=42, city=city)
        self.tree = DynamicKDTree(self.stores)
        self.privacy = GeoPrivacyEngine()
        self.finder = PrivacyPreservingStoreFinder(self.tree, self.privacy)

    def reset(self, count: int = 240, city: str | None = None) -> None:
        with self.lock:
            if city:
                self.city = city
            preset = get_city_preset(self.city)
            self.bounds = dict(preset["bounds"])
            self.center = dict(preset["center"])
            self.districts = list(preset["districts"])
            self.stores = generate_stores(count=count, seed=42, city=self.city)
            self.tree = DynamicKDTree(self.stores)
            self.privacy.reset_budget()
            self.finder = PrivacyPreservingStoreFinder(self.tree, self.privacy)


STATE = AppState()


def _fetch_json_url(url: str, timeout: float = 4.5) -> Any:
    req = Request(url, headers={"User-Agent": "GeoShield-KD-StoreFinder/2.0 (Academic Research)"})
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _compute_road_route(waypoints: List[Dict[str, float]]) -> Dict[str, object]:
    """Fetch real street-level route from OSRM with graceful urban street-grid fallback."""
    if len(waypoints) < 2:
        return {"coordinates": [], "distance_km": 0.0, "duration_min": 0.0, "steps": [], "source": "none"}

    coord_str = ";".join(f"{wp['lon']},{wp['lat']}" for wp in waypoints)
    osrm_url = (
        f"https://router.project-osrm.org/route/v1/driving/{coord_str}"
        "?overview=full&geometries=geojson&steps=true"
    )
    try:
        data = _fetch_json_url(osrm_url, timeout=4.5)
        if data.get("code") == "Ok" and data.get("routes"):
            route = data["routes"][0]
            coords = [[c[1], c[0]] for c in route["geometry"]["coordinates"]]
            steps: List[Dict[str, object]] = []
            for leg in route.get("legs", []):
                for st in leg.get("steps", []):
                    maneuver = st.get("maneuver", {})
                    mtype = maneuver.get("type", "continue")
                    mod = maneuver.get("modifier", "")
                    road = st.get("name") or "local road"
                    dist_m = round(float(st.get("distance", 0.0)))
                    if mtype == "arrive":
                        instruction = "Arrive at destination"
                    elif mtype == "depart":
                        instruction = f"Head {mod or 'straight'} on {road}".strip()
                    else:
                        instruction = f"{mtype.capitalize()} {mod} onto {road}".replace("  ", " ").strip()
                    steps.append({"instruction": instruction, "distance_m": dist_m})
            return {
                "coordinates": coords,
                "distance_km": round(float(route["distance"]) / 1000.0, 2),
                "duration_min": max(1, round(float(route["duration"]) / 60.0)),
                "steps": steps[:24],
                "source": "osrm",
            }
    except (URLError, TimeoutError, OSError, ValueError, KeyError):
        pass

    # Graceful offline fallback: L-shaped urban arterial polyline + road-network estimate
    coords = []
    steps = []
    total_km = 0.0
    for idx in range(len(waypoints) - 1):
        a = waypoints[idx]
        b = waypoints[idx + 1]
        mid_lat = (a["lat"] + b["lat"]) * 0.5
        elbow = [b["lat"], a["lon"]] if idx % 2 == 0 else [a["lat"], b["lon"]]
        coords.extend([[a["lat"], a["lon"]], elbow, [b["lat"], b["lon"]]])
        leg_km = road_network_km(a["lat"], a["lon"], b["lat"], b["lon"])
        total_km += leg_km
        steps.append(
            {
                "instruction": f"Proceed via arterial road toward Stop {idx + 1} ({round(leg_km, 2)} km)",
                "distance_m": int(round(leg_km * 1000)),
            }
        )
    return {
        "coordinates": coords,
        "distance_km": round(total_km, 2),
        "duration_min": max(2, round((total_km / 24.0) * 60.0)),
        "steps": steps,
        "source": "fallback",
    }


def _fetch_osm_pois(lat: float, lon: float, radius_m: int = 3500) -> Tuple[List[Store], str]:
    """Fetch real-world POIs around (lat, lon) via OpenStreetMap Overpass mirrors."""
    overpass_ql = (
        f"[out:json][timeout:6];"
        f"("
        f'node["shop"~"supermarket|convenience|bakery|electronics"](around:{radius_m},{lat},{lon});'
        f'node["amenity"~"pharmacy|cafe|charging_station|fast_food"](around:{radius_m},{lat},{lon});'
        f");out body 160;"
    )
    mirrors = [
        "https://overpass-api.de/api/interpreter",
        "https://overpass.kumi.systems/api/interpreter",
    ]
    stores: List[Store] = []
    for base_url in mirrors:
        url = f"{base_url}?data={quote(overpass_ql)}"
        try:
            data = _fetch_json_url(url, timeout=6.5)
            for idx, el in enumerate(data.get("elements", [])):
                tags = el.get("tags", {})
                name = tags.get("name")
                if not name:
                    continue
                labels: List[str] = []
                shop = tags.get("shop", "")
                amenity = tags.get("amenity", "")
                if shop in ("supermarket", "convenience"):
                    labels.append("grocery")
                if shop == "bakery":
                    labels.append("bakery")
                if shop == "electronics":
                    labels.append("electronics")
                if amenity == "pharmacy":
                    labels.append("pharmacy")
                if amenity in ("cafe", "fast_food"):
                    labels.append("cafe")
                if amenity == "charging_station":
                    labels.append("ev_charging")
                if tags.get("opening_hours") == "24/7":
                    labels.append("24_7")
                if tags.get("wheelchair") == "yes":
                    labels.append("wheelchair_accessible")
                if tags.get("drive_through") == "yes":
                    labels.append("drive_thru")
                if tags.get("organic") in ("yes", "only"):
                    labels.append("organic")
                if tags.get("parking"):
                    labels.append("parking")
                if not labels:
                    labels = ["grocery"]
                street = tags.get("addr:street") or tags.get("addr:suburb") or "OpenStreetMap Road"
                stores.append(
                    Store(
                        store_id=f"OSM-{el.get('id', idx)}",
                        name=name,
                        lat=round(float(el["lat"]), 6),
                        lon=round(float(el["lon"]), 6),
                        labels=labels,
                        rating=round(4.0 + ((idx * 7) % 10) / 10.0, 1),
                        price_tier=(idx % 3) + 1,
                        is_open=True,
                        wait_minutes=(idx % 9) + 2,
                        address=street,
                        hours=str(tags.get("opening_hours") or "08:00 AM - 10:30 PM"),
                    )
                )
            if len(stores) >= 8:
                return stores, "overpass"
        except (URLError, TimeoutError, OSError, ValueError, KeyError):
            continue
    return [], "fallback"


class RequestHandler(BaseHTTPRequestHandler):
    """Serves API JSON/CSV endpoints and static dashboard assets."""

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def _send_json(self, payload: Dict[str, Any], status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, text: str, content_type: str, filename: str | None = None) -> None:
        body = text.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _serve_static(self, rel_path: str) -> None:
        safe_name = os.path.basename(rel_path) if rel_path != "/" else "index.html"
        full_path = os.path.join(STATIC_DIR, safe_name)
        if not os.path.isfile(full_path):
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return
        ctype, _ = mimetypes.guess_type(full_path)
        with open(full_path, "rb") as f:
            data = f.read()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _parse_request(self) -> tuple[str, Dict[str, List[str]]]:
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        path = parsed.path
        if "__path" in qs and qs["__path"]:
            path = qs["__path"][0]
        elif path in ("/api/index", "/api/index.py"):
            orig = self.headers.get("x-vercel-original-url") or self.headers.get("x-invoke-path")
            if orig:
                orig_parsed = urlparse(orig)
                path = orig_parsed.path
                if not qs:
                    qs = parse_qs(orig_parsed.query)
        return path, qs

    def do_GET(self) -> None:
        path, qs = self._parse_request()
        if path in ("/", "/index.html", "/styles.css", "/app.js"):
            self._serve_static(path)
            return

        if path == "/api/state":
            with STATE.lock:
                stores = [s.to_dict() for s in STATE.tree.active_stores()]
                splits = STATE.tree.get_split_segments(STATE.bounds, max_depth=6)
                payload = {
                    "city": STATE.city,
                    "cities": {
                        k: {"label": v["label"], "center": v["center"], "bounds": v["bounds"]}
                        for k, v in CITY_PRESETS.items()
                    },
                    "districts": STATE.districts,
                    "center": STATE.center,
                    "stores": stores,
                    "store_count": len(stores),
                    "labels": list(LABEL_CATALOG.keys()),
                    "bounds": STATE.bounds,
                    "tree_stats": STATE.tree.stats,
                    "tree_health": STATE.tree.tree_health(),
                    "privacy_status": STATE.privacy.status(),
                    "kd_splits": splits,
                }
            self._send_json(payload)
            return

        if path == "/api/tree/snapshot":
            max_depth = max(2, min(5, int(qs.get("max_depth", ["4"])[0])))
            with STATE.lock:
                snap = STATE.tree.export_tree_snapshot(max_depth=max_depth)
                health = STATE.tree.tree_health()
                stats = dict(STATE.tree.stats)
            self._send_json({"root": snap, "health": health, "stats": stats})
            return

        if path == "/api/voronoi-overlay":
            labels_raw = qs.get("labels", [""])[0]
            req_labels = [x.strip() for x in labels_raw.split(",") if x.strip()]
            with STATE.lock:
                cells = export_voronoi_grid(
                    STATE.tree.active_stores(),
                    STATE.bounds,
                    required_labels=req_labels,
                    grid_res=18,
                )
            self._send_json({"cells": cells, "cell_count": len(cells)})
            return

        if path == "/api/geocode":
            query = qs.get("q", [""])[0].strip()
            if not query:
                self._send_json({"results": HYDERABAD_LANDMARKS[:8]})
                return
            ql = query.lower()
            local_hits: List[Dict[str, object]] = []
            for lm in HYDERABAD_LANDMARKS:
                if ql in lm["name"].lower():
                    local_hits.append({"name": lm["name"], "lat": lm["lat"], "lon": lm["lon"], "kind": "landmark"})
            with STATE.lock:
                for st in STATE.tree.active_stores():
                    if ql in st.name.lower() or ql in st.address.lower():
                        local_hits.append(
                            {
                                "name": f"{st.name} — {st.address}",
                                "lat": st.lat,
                                "lon": st.lon,
                                "store_id": st.store_id,
                                "kind": "store",
                            }
                        )
                        if len(local_hits) >= 8:
                            break
            remote_hits: List[Dict[str, object]] = []
            try:
                nom_url = (
                    f"https://nominatim.openstreetmap.org/search?format=json&limit=5&q={quote(query)}"
                )
                nom_data = _fetch_json_url(nom_url, timeout=3.5)
                for item in nom_data:
                    remote_hits.append(
                        {
                            "name": item.get("display_name", query),
                            "lat": float(item["lat"]),
                            "lon": float(item["lon"]),
                            "kind": "place",
                        }
                    )
            except (URLError, TimeoutError, OSError, ValueError, KeyError):
                pass
            combined = local_hits[:6] + remote_hits[:5]
            self._send_json({"results": combined[:10]})
            return

        if path == "/api/stores/export":
            with STATE.lock:
                csv_data = stores_to_csv(STATE.tree.active_stores())
            self._send_text(csv_data, "text/csv; charset=utf-8", filename=f"geoshield_{STATE.city}_stores.csv")
            return

        self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        path, _ = self._parse_request()
        try:
            body = self._read_json()
        except json.JSONDecodeError:
            self._send_json({"error": "Invalid JSON body"}, status=HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/search":
            with STATE.lock:
                res = STATE.finder.search(
                    real_lat=float(body.get("lat", STATE.center["lat"])),
                    real_lon=float(body.get("lon", STATE.center["lon"])),
                    k=int(body.get("k", 5)),
                    required_labels=list(body.get("labels", [])),
                    match_mode=str(body.get("match_mode", "any")),
                    distance_metric=str(body.get("distance_metric", "road")),
                    only_open=bool(body.get("only_open", False)),
                    min_rating=float(body.get("min_rating", 0.0)),
                    max_radius_km=float(body["max_radius_km"]) if body.get("max_radius_km") else None,
                    privacy_enabled=bool(body.get("privacy_enabled", True)),
                    epsilon=float(body.get("epsilon", 1.2)),
                    decoy_count=int(body.get("decoy_count", 3)),
                    weights=body.get("weights"),
                )
            self._send_json(res)
            return

        if path == "/api/search/trace":
            with STATE.lock:
                res = STATE.tree.trace_knn_query(
                    query_lat=float(body.get("lat", STATE.center["lat"])),
                    query_lon=float(body.get("lon", STATE.center["lon"])),
                    k=int(body.get("k", 5)),
                    required_labels=list(body.get("labels", [])),
                    match_mode=str(body.get("match_mode", "any")),
                    only_open=bool(body.get("only_open", False)),
                    min_rating=float(body.get("min_rating", 0.0)),
                    max_radius_km=float(body["max_radius_km"]) if body.get("max_radius_km") else None,
                )
            self._send_json(res)
            return

        if path == "/api/route":
            waypoints = list(body.get("waypoints", []))
            res = _compute_road_route(waypoints)
            self._send_json(res)
            return

        if path == "/api/stores/seed-around":
            lat = float(body.get("lat", STATE.center["lat"]))
            lon = float(body.get("lon", STATE.center["lon"]))
            place_name = str(body.get("place_name") or "Custom Region")
            count = max(40, min(600, int(body.get("count", 180))))
            stores, bounds, districts = generate_stores_around(lat, lon, place_name=place_name, count=count)
            with STATE.lock:
                STATE.city = "custom_global"
                STATE.bounds = bounds
                STATE.center = {"lat": lat, "lon": lon}
                STATE.districts = districts
                STATE.stores = stores
                STATE.tree = DynamicKDTree(stores)
                STATE.privacy.reset_budget()
                STATE.finder = PrivacyPreservingStoreFinder(STATE.tree, STATE.privacy)
                payload = {
                    "city": STATE.city,
                    "place_name": place_name,
                    "center": STATE.center,
                    "bounds": STATE.bounds,
                    "districts": STATE.districts,
                    "store_count": len(stores),
                    "tree_stats": STATE.tree.stats,
                    "tree_health": STATE.tree.tree_health(),
                    "kd_splits": STATE.tree.get_split_segments(STATE.bounds, max_depth=6),
                }
            self._send_json(payload)
            return

        if path == "/api/stores/osm-sync":
            lat = float(body.get("lat", STATE.center["lat"]))
            lon = float(body.get("lon", STATE.center["lon"]))
            radius_m = max(1200, min(6000, int(body.get("radius_m", 3500))))
            place_name = str(body.get("place_name") or "Live Map Area")
            osm_stores, source = _fetch_osm_pois(lat, lon, radius_m=radius_m)

            hyd_bounds = CITY_PRESETS["hyderabad"]["bounds"]
            in_hyderabad = (
                hyd_bounds["min_lat"] - 0.05 <= lat <= hyd_bounds["max_lat"] + 0.05
                and hyd_bounds["min_lon"] - 0.05 <= lon <= hyd_bounds["max_lon"] + 0.05
            )

            with STATE.lock:
                if not osm_stores:
                    if in_hyderabad and STATE.city == "hyderabad":
                        # Keep existing 240 Hyderabad stores intact if Overpass is rate-limited
                        payload = {
                            "source": "kept_hyderabad",
                            "store_count": len(STATE.tree.active_stores()),
                            "center": STATE.center,
                            "bounds": STATE.bounds,
                            "districts": STATE.districts,
                            "tree_stats": STATE.tree.stats,
                            "tree_health": STATE.tree.tree_health(),
                            "kd_splits": STATE.tree.get_split_segments(STATE.bounds, max_depth=6),
                        }
                        self._send_json(payload)
                        return
                    osm_stores, bounds, districts = generate_stores_around(lat, lon, place_name=place_name, count=240)
                else:
                    min_lat = min(s.lat for s in osm_stores) - 0.008
                    max_lat = max(s.lat for s in osm_stores) + 0.008
                    min_lon = min(s.lon for s in osm_stores) - 0.008
                    max_lon = max(s.lon for s in osm_stores) + 0.008
                    bounds = {"min_lat": min_lat, "max_lat": max_lat, "min_lon": min_lon, "max_lon": max_lon}
                    districts = list(CITY_PRESETS["hyderabad"]["districts"]) if in_hyderabad else [
                        {"name": place_name, "lat": lat, "lon": lon, "spread": 0.02}
                    ]

                STATE.city = "osm_live" if source == "overpass" else "custom_global"
                STATE.bounds = bounds
                STATE.center = {"lat": lat, "lon": lon}
                STATE.districts = districts
                STATE.stores = osm_stores
                STATE.tree = DynamicKDTree(osm_stores)
                STATE.privacy.reset_budget()
                STATE.finder = PrivacyPreservingStoreFinder(STATE.tree, STATE.privacy)
                payload = {
                    "source": source,
                    "store_count": len(osm_stores),
                    "center": STATE.center,
                    "bounds": STATE.bounds,
                    "districts": STATE.districts,
                    "tree_stats": STATE.tree.stats,
                    "tree_health": STATE.tree.tree_health(),
                    "kd_splits": STATE.tree.get_split_segments(STATE.bounds, max_depth=6),
                }
            self._send_json(payload)
            return

        if path == "/api/battle":
            with STATE.lock:
                active = STATE.tree.active_stores()
            res = run_live_query_battle(
                stores=active,
                lat=float(body.get("lat", STATE.center["lat"])),
                lon=float(body.get("lon", STATE.center["lon"])),
                k=int(body.get("k", 5)),
                labels=list(body.get("labels", ["grocery", "pharmacy"])),
                match_mode=str(body.get("match_mode", "any")),
                epsilon=float(body.get("epsilon", 1.2)),
                decoy_count=int(body.get("decoy_count", 3)),
            )
            self._send_json(res)
            return

        if path == "/api/trip":
            with STATE.lock:
                res = STATE.finder.plan_multi_stop_trip(
                    real_lat=float(body.get("lat", STATE.center["lat"])),
                    real_lon=float(body.get("lon", STATE.center["lon"])),
                    categories=list(body.get("categories", ["grocery", "pharmacy", "ev_charging"])),
                    distance_metric=str(body.get("distance_metric", "road")),
                    only_open=bool(body.get("only_open", False)),
                )
            self._send_json(res)
            return

        if path == "/api/box":
            with STATE.lock:
                stores, metrics = STATE.tree.query_box(
                    min_lat=float(body.get("min_lat", STATE.bounds["min_lat"])),
                    max_lat=float(body.get("max_lat", STATE.bounds["max_lat"])),
                    min_lon=float(body.get("min_lon", STATE.bounds["min_lon"])),
                    max_lon=float(body.get("max_lon", STATE.bounds["max_lon"])),
                    required_labels=list(body.get("labels", [])),
                    match_mode=str(body.get("match_mode", "any")),
                    only_open=bool(body.get("only_open", False)),
                    min_rating=float(body.get("min_rating", 0.0)),
                )
            self._send_json({"stores": [s.to_dict() for s in stores], "count": len(stores), "metrics": metrics})
            return

        if path == "/api/stores":
            with STATE.lock:
                next_num = len(STATE.tree.index_by_id) + STATE.tree.stats["total_inserts"] + 1
                sid = str(body.get("store_id") or f"ST-LIVE-{next_num:04d}")
                store = Store(
                    store_id=sid,
                    name=str(body.get("name") or f"Custom Store #{next_num}"),
                    lat=float(body.get("lat", STATE.center["lat"])),
                    lon=float(body.get("lon", STATE.center["lon"])),
                    labels=list(body.get("labels", ["grocery"])),
                    rating=float(body.get("rating", 4.5)),
                    price_tier=int(body.get("price_tier", 2)),
                    is_open=bool(body.get("is_open", True)),
                    wait_minutes=int(body.get("wait_minutes", 4)),
                    address=str(body.get("address") or "Live Dynamic Addition"),
                    hours=str(body.get("hours") or "08:00 AM - 10:30 PM"),
                )
                op = STATE.tree.insert(store)
                payload = {
                    "store": store.to_dict(),
                    "operation": op,
                    "tree_stats": STATE.tree.stats,
                    "tree_health": STATE.tree.tree_health(),
                    "kd_splits": STATE.tree.get_split_segments(STATE.bounds, max_depth=6),
                }
            self._send_json(payload, status=HTTPStatus.CREATED)
            return

        if path == "/api/stores/import":
            csv_text = str(body.get("csv", ""))
            try:
                stores, bounds = parse_stores_csv(csv_text)
            except (ValueError, KeyError) as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            with STATE.lock:
                STATE.city = "custom"
                STATE.bounds = bounds
                STATE.center = {
                    "lat": round((bounds["min_lat"] + bounds["max_lat"]) / 2.0, 6),
                    "lon": round((bounds["min_lon"] + bounds["max_lon"]) / 2.0, 6),
                }
                STATE.districts = [{"name": "Imported Region", "lat": STATE.center["lat"], "lon": STATE.center["lon"], "spread": 0.02}]
                STATE.stores = stores
                STATE.tree = DynamicKDTree(stores)
                STATE.privacy.reset_budget()
                STATE.finder = PrivacyPreservingStoreFinder(STATE.tree, STATE.privacy)
                payload = {
                    "store_count": len(stores),
                    "center": STATE.center,
                    "bounds": STATE.bounds,
                    "tree_health": STATE.tree.tree_health(),
                }
            self._send_json(payload)
            return

        if path == "/api/stores/reset":
            count = max(30, min(1200, int(body.get("count", 240))))
            city = body.get("city")
            STATE.reset(count=count, city=str(city) if city else None)
            with STATE.lock:
                payload = {
                    "city": STATE.city,
                    "center": STATE.center,
                    "bounds": STATE.bounds,
                    "districts": STATE.districts,
                    "store_count": len(STATE.tree.active_stores()),
                    "tree_stats": STATE.tree.stats,
                    "tree_health": STATE.tree.tree_health(),
                    "privacy_status": STATE.privacy.status(),
                    "kd_splits": STATE.tree.get_split_segments(STATE.bounds, max_depth=6),
                }
            self._send_json(payload)
            return

        if path == "/api/tree/rebalance":
            with STATE.lock:
                res = STATE.tree.rebalance_full()
                res["tree_stats"] = STATE.tree.stats
                res["kd_splits"] = STATE.tree.get_split_segments(STATE.bounds, max_depth=6)
            self._send_json(res)
            return

        if path == "/api/privacy/reset":
            with STATE.lock:
                STATE.privacy.reset_budget()
                status = STATE.privacy.status()
            self._send_json({"privacy_status": status})
            return

        if path == "/api/privacy/attack-sim":
            with STATE.lock:
                lat = float(body.get("lat", STATE.center["lat"]))
                lon = float(body.get("lon", STATE.center["lon"]))
            eps = float(body.get("epsilon", 1.2))
            decoys = int(body.get("decoy_count", 3))
            res = run_adversary_inference_audit(lat, lon, epsilon=eps, decoy_count=decoys, trials=35)
            self._send_json(res)
            return

        if path == "/api/benchmark":
            num_stores = max(50, min(1500, int(body.get("num_stores", 300))))
            k = max(1, min(20, int(body.get("k", 5))))
            labels = list(body.get("labels", ["grocery", "pharmacy"]))
            epsilon = float(body.get("epsilon", 1.2))
            res = run_comparative_benchmark(num_stores=num_stores, k=k, labels=labels, epsilon=epsilon)
            self._send_json(res)
            return

        if path == "/api/benchmark/sweep":
            sizes = [int(x) for x in body.get("sizes", [100, 250, 500, 800])]
            k = max(1, min(20, int(body.get("k", 5))))
            labels = list(body.get("labels", ["grocery", "pharmacy", "cafe"]))
            epsilon = float(body.get("epsilon", 1.2))
            res = run_scaling_sweep(sizes=sizes, k=k, labels=labels, epsilon=epsilon)
            self._send_json(res)
            return

        if path == "/api/benchmark/ablation":
            num_stores = max(80, min(600, int(body.get("num_stores", 220))))
            k = max(1, min(20, int(body.get("k", 5))))
            res = run_ablation_sweeps(num_stores=num_stores, k=k)
            self._send_json(res)
            return

        self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    def do_PUT(self) -> None:
        path, _ = self._parse_request()
        if not path.startswith("/api/stores/"):
            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return
        store_id = path.split("/api/stores/", 1)[1]
        body = self._read_json()
        with STATE.lock:
            existing = STATE.tree.index_by_id.get(store_id)
            if not existing:
                self._send_json({"error": "Store not found"}, status=HTTPStatus.NOT_FOUND)
                return
            updated = Store(
                store_id=store_id,
                name=str(body.get("name", existing.name)),
                lat=float(body.get("lat", existing.lat)),
                lon=float(body.get("lon", existing.lon)),
                labels=list(body.get("labels", existing.labels)),
                rating=float(body.get("rating", existing.rating)),
                price_tier=int(body.get("price_tier", existing.price_tier)),
                is_open=bool(body.get("is_open", existing.is_open)),
                wait_minutes=int(body.get("wait_minutes", existing.wait_minutes)),
                address=str(body.get("address", existing.address)),
                hours=str(body.get("hours", existing.hours)),
                review_count=existing.review_count,
                district=existing.district,
            )
            op = STATE.tree.update_store(updated)
            payload = {
                "store": updated.to_dict(),
                "operation": op,
                "tree_stats": STATE.tree.stats,
                "tree_health": STATE.tree.tree_health(),
            }
        self._send_json(payload)

    def do_DELETE(self) -> None:
        path, _ = self._parse_request()
        if not path.startswith("/api/stores/"):
            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return
        store_id = path.split("/api/stores/", 1)[1]
        with STATE.lock:
            op = STATE.tree.soft_delete(store_id)
            if not op["deleted"]:
                self._send_json({"error": "Store not found"}, status=HTTPStatus.NOT_FOUND)
                return
            payload = {
                "operation": op,
                "tree_stats": STATE.tree.stats,
                "tree_health": STATE.tree.tree_health(),
                "kd_splits": STATE.tree.get_split_segments(STATE.bounds, max_depth=6),
            }
        self._send_json(payload)


def create_server(host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), RequestHandler)


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8765"))
    srv = create_server(host, port)
    print(f"GeoShield k-D Store Finder running at http://{host}:{port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        srv.server_close()
