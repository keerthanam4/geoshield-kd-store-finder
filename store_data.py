"""Realistic Multi-City Urban Store Dataset Generator & CSV Helpers.

Defaults to Hyderabad Metro with authentic neighborhoods, landmarks, streets,
and multi-label retail/pharmacy/cafe/EV-charging stores. Also supports
Bengaluru, Manhattan, San Francisco, and custom CSV import.
"""

from __future__ import annotations

import csv
import io
import random
from typing import Dict, List, Tuple

from kd_tree import LABEL_CATALOG, Store


CITY_PRESETS: Dict[str, Dict] = {
    "hyderabad": {
        "label": "Hyderabad",
        "center": {"lat": 17.4156, "lon": 78.4347},
        "bounds": {"min_lat": 17.310, "max_lat": 17.530, "min_lon": 78.305, "max_lon": 78.590},
        "districts": [
            {"name": "Banjara Hills", "lat": 17.4156, "lon": 78.4347, "spread": 0.014},
            {"name": "Jubilee Hills", "lat": 17.4326, "lon": 78.4071, "spread": 0.014},
            {"name": "HITEC City & Madhapur", "lat": 17.4435, "lon": 78.3772, "spread": 0.015},
            {"name": "Gachibowli", "lat": 17.4401, "lon": 78.3489, "spread": 0.015},
            {"name": "Kondapur", "lat": 17.4622, "lon": 78.3568, "spread": 0.014},
            {"name": "Miyapur", "lat": 17.4968, "lon": 78.3614, "spread": 0.015},
            {"name": "Kukatpally (KPHB)", "lat": 17.4849, "lon": 78.4138, "spread": 0.015},
            {"name": "Ameerpet & SR Nagar", "lat": 17.4375, "lon": 78.4482, "spread": 0.012},
            {"name": "Somajiguda & Panjagutta", "lat": 17.4258, "lon": 78.4545, "spread": 0.012},
            {"name": "Secunderabad & Begumpet", "lat": 17.4399, "lon": 78.4983, "spread": 0.015},
            {"name": "Uppal & Habsiguda", "lat": 17.4058, "lon": 78.5591, "spread": 0.015},
            {"name": "LB Nagar & Dilsukhnagar", "lat": 17.3520, "lon": 78.5450, "spread": 0.015},
            {"name": "Charminar & Old City", "lat": 17.3616, "lon": 78.4747, "spread": 0.014},
            {"name": "Mehdipatnam & Tolichowki", "lat": 17.3958, "lon": 78.4312, "spread": 0.014},
        ],
        "streets": [
            "Road No. 12",
            "Road No. 36",
            "Madhapur Main Rd",
            "Necklace Rd",
            "Raj Bhavan Rd",
            "MG Road",
            "Sardar Patel Rd",
            "ISB Road",
            "KPHB Main Rd",
            "Nampally Station Rd",
            "Hitech City Main Rd",
            "Inner Ring Rd",
            "Tank Bund Rd",
        ],
    },
    "bengaluru": {
        "label": "Bengaluru",
        "center": {"lat": 12.9716, "lon": 77.5946},
        "bounds": {"min_lat": 12.875, "max_lat": 13.065, "min_lon": 77.495, "max_lon": 77.805},
        "districts": [
            {"name": "Central Hub", "lat": 12.9716, "lon": 77.5946, "spread": 0.014},
            {"name": "Indiranagar", "lat": 12.9784, "lon": 77.6408, "spread": 0.015},
            {"name": "Koramangala", "lat": 12.9352, "lon": 77.6245, "spread": 0.015},
            {"name": "Jayanagar", "lat": 12.9299, "lon": 77.5826, "spread": 0.014},
            {"name": "Malleshwaram", "lat": 13.0035, "lon": 77.5710, "spread": 0.014},
            {"name": "Whitefield", "lat": 12.9698, "lon": 77.7499, "spread": 0.018},
        ],
        "streets": ["MG Road", "100ft Ring Road", "Residency Ave", "Church Street", "Brigade Cross", "Lavelle Lane"],
    },
    "manhattan": {
        "label": "Manhattan",
        "center": {"lat": 40.7549, "lon": -73.9840},
        "bounds": {"min_lat": 40.700, "max_lat": 40.820, "min_lon": -74.025, "max_lon": -73.930},
        "districts": [
            {"name": "Midtown Core", "lat": 40.7549, "lon": -73.9840, "spread": 0.010},
            {"name": "SoHo & Tribeca", "lat": 40.7225, "lon": -74.0020, "spread": 0.009},
            {"name": "Upper West Side", "lat": 40.7850, "lon": -73.9740, "spread": 0.011},
            {"name": "Upper East Side", "lat": 40.7736, "lon": -73.9566, "spread": 0.011},
            {"name": "Chelsea Market", "lat": 40.7425, "lon": -74.0018, "spread": 0.009},
            {"name": "Financial District", "lat": 40.7075, "lon": -74.0089, "spread": 0.008},
        ],
        "streets": ["5th Ave", "Broadway", "Lexington Ave", "Madison Ave", "Canal St", "7th Ave"],
    },
    "san_francisco": {
        "label": "San Francisco",
        "center": {"lat": 37.7749, "lon": -122.4194},
        "bounds": {"min_lat": 37.710, "max_lat": 37.815, "min_lon": -122.515, "max_lon": -122.365},
        "districts": [
            {"name": "Downtown / SoMa", "lat": 37.7810, "lon": -122.4040, "spread": 0.012},
            {"name": "Mission District", "lat": 37.7599, "lon": -122.4148, "spread": 0.011},
            {"name": "Marina & Pacific", "lat": 37.8005, "lon": -122.4368, "spread": 0.010},
            {"name": "Sunset Retail", "lat": 37.7580, "lon": -122.4840, "spread": 0.014},
            {"name": "Haight & Castro", "lat": 37.7670, "lon": -122.4410, "spread": 0.011},
            {"name": "Embarcadero Pier", "lat": 37.7955, "lon": -122.3937, "spread": 0.010},
        ],
        "streets": ["Market St", "Mission St", "Van Ness Ave", "Geary Blvd", "Valencia St", "Columbus Ave"],
    },
}

HYD_ARCHETYPES: List[Dict] = [
    {"prefix": "Ratnadeep Supermarket", "core": ["grocery", "organic"], "optional": ["parking", "wheelchair_accessible"]},
    {"prefix": "Vijetha Fresh Mart", "core": ["grocery"], "optional": ["parking", "24_7", "organic"]},
    {"prefix": "Apollo Pharmacy", "core": ["pharmacy"], "optional": ["24_7", "wheelchair_accessible", "parking"]},
    {"prefix": "MedPlus Care", "core": ["pharmacy", "24_7"], "optional": ["drive_thru", "wheelchair_accessible"]},
    {"prefix": "Roastery Coffee House", "core": ["cafe", "bakery"], "optional": ["pet_friendly", "parking", "wheelchair_accessible"]},
    {"prefix": "Niloufer Cafe & Bakery", "core": ["cafe", "bakery"], "optional": ["24_7", "parking"]},
    {"prefix": "Karachi Bakery", "core": ["bakery"], "optional": ["cafe", "parking", "wheelchair_accessible"]},
    {"prefix": "Bajaj Electronics", "core": ["electronics"], "optional": ["parking", "wheelchair_accessible", "ev_charging"]},
    {"prefix": "Ather Grid & Brew", "core": ["ev_charging", "cafe"], "optional": ["24_7", "parking", "pet_friendly"]},
    {"prefix": "Q-Mart Hyperstore", "core": ["grocery", "pharmacy", "bakery"], "optional": ["parking", "ev_charging", "wheelchair_accessible"]},
]

GENERIC_ARCHETYPES: List[Dict] = [
    {"prefix": "FreshMart", "core": ["grocery", "organic"], "optional": ["parking", "24_7", "wheelchair_accessible"]},
    {"prefix": "MedPlus Care", "core": ["pharmacy"], "optional": ["24_7", "wheelchair_accessible", "drive_thru"]},
    {"prefix": "Roast & Bean", "core": ["cafe", "bakery"], "optional": ["pet_friendly", "parking", "wheelchair_accessible"]},
    {"prefix": "VoltTech Hub", "core": ["electronics"], "optional": ["parking", "wheelchair_accessible", "ev_charging"]},
    {"prefix": "GreenBasket", "core": ["grocery", "bakery", "organic"], "optional": ["parking", "ev_charging"]},
    {"prefix": "NightOwlRx", "core": ["pharmacy", "24_7"], "optional": ["drive_thru", "parking"]},
    {"prefix": "ChargePoint Cafe", "core": ["cafe", "ev_charging"], "optional": ["24_7", "pet_friendly", "parking"]},
    {"prefix": "Apex Superstore", "core": ["grocery", "pharmacy", "electronics"], "optional": ["parking", "wheelchair_accessible", "ev_charging"]},
    {"prefix": "Artisan Hearth", "core": ["bakery", "cafe"], "optional": ["organic", "pet_friendly"]},
    {"prefix": "QuickCharge Express", "core": ["ev_charging", "24_7"], "optional": ["cafe", "drive_thru", "parking"]},
]


HYDERABAD_LANDMARKS: List[Dict] = [
    {"name": "Cyber Towers, HITEC City, Hyderabad", "lat": 17.4504, "lon": 78.3808},
    {"name": "Mindspace IT Park, Madhapur, Hyderabad", "lat": 17.4416, "lon": 78.3827},
    {"name": "Inorbit Mall, Cyberabad, Hyderabad", "lat": 17.4342, "lon": 78.3863},
    {"name": "Banjara Hills Road No. 12, Hyderabad", "lat": 17.4126, "lon": 78.4398},
    {"name": "Jubilee Hills Checkpost, Hyderabad", "lat": 17.4293, "lon": 78.4125},
    {"name": "Gachibowli Financial District, Hyderabad", "lat": 17.4220, "lon": 78.3420},
    {"name": "Charminar, Old City, Hyderabad", "lat": 17.3616, "lon": 78.4747},
    {"name": "Tank Bund / Hussain Sagar, Hyderabad", "lat": 17.4239, "lon": 78.4738},
    {"name": "Secunderabad Railway Station, Hyderabad", "lat": 17.4344, "lon": 78.5013},
    {"name": "Ameerpet Metro Interchange, Hyderabad", "lat": 17.4359, "lon": 78.4449},
    {"name": "KPHB Colony Phase 3, Kukatpally, Hyderabad", "lat": 17.4892, "lon": 78.3935},
    {"name": "Begumpet Airport Area, Hyderabad", "lat": 17.4531, "lon": 78.4675},
    {"name": "Rajiv Gandhi Intl Stadium, Uppal, Hyderabad", "lat": 17.4065, "lon": 78.5504},
    {"name": "LB Nagar Circle, Hyderabad", "lat": 17.3457, "lon": 78.5522},
    {"name": "Kondapur Junction, Hyderabad", "lat": 17.4622, "lon": 78.3568},
    {"name": "Mehdipatnam Rythu Bazar, Hyderabad", "lat": 17.3958, "lon": 78.4312},
]


def get_city_preset(city: str = "hyderabad") -> Dict:
    return CITY_PRESETS.get(city, CITY_PRESETS["hyderabad"])


def _build_store_list(
    count: int,
    districts: List[Dict],
    bounds: Dict[str, float],
    streets: List[str],
    archetypes: List[Dict],
    seed: int = 42,
) -> List[Store]:
    rng = random.Random(seed)
    stores: List[Store] = []
    all_valid = set(LABEL_CATALOG.keys())
    hour_choices = [
        "07:00 AM - 11:00 PM",
        "08:00 AM - 10:30 PM",
        "09:00 AM - 11:30 PM",
        "06:30 AM - 10:00 PM",
    ]

    for i in range(count):
        district = districts[i % len(districts)]
        arch = archetypes[rng.randrange(len(archetypes))]

        lat = district["lat"] + rng.gauss(0.0, district["spread"] * 0.58)
        lon = district["lon"] + rng.gauss(0.0, district["spread"] * 0.58)
        lat = round(max(bounds["min_lat"] + 0.004, min(bounds["max_lat"] - 0.004, lat)), 6)
        lon = round(max(bounds["min_lon"] + 0.004, min(bounds["max_lon"] - 0.004, lon)), 6)

        labels = list(arch["core"])
        for opt in arch["optional"]:
            if rng.random() < 0.48 and opt not in labels:
                labels.append(opt)
        labels = [lbl for lbl in labels if lbl in all_valid]

        rating = round(min(5.0, max(3.0, rng.gauss(4.32, 0.40))), 1)
        price_tier = rng.choices([1, 2, 3], weights=[0.30, 0.50, 0.20])[0]
        is_open = True if "24_7" in labels else (rng.random() < 0.87)
        wait_minutes = rng.randint(2, 16) if is_open else 0
        review_count = rng.randint(45, 980)
        hours = "Open 24 Hours" if "24_7" in labels else rng.choice(hour_choices)
        plot_no = rng.randint(10, 480)
        street = rng.choice(streets)
        area_short = district["name"].split("&")[0].strip()
        name = f"{arch['prefix']} ({area_short})"

        stores.append(
            Store(
                store_id=f"ST-{i + 1:04d}",
                name=name,
                lat=lat,
                lon=lon,
                labels=labels,
                rating=rating,
                price_tier=price_tier,
                is_open=is_open,
                wait_minutes=wait_minutes,
                address=f"Plot {plot_no}, {street}, {district['name']}",
                hours=hours,
                review_count=review_count,
                district=area_short,
            )
        )

    return stores


def generate_stores(count: int = 240, seed: int = 42, city: str = "hyderabad") -> List[Store]:
    """Generate `count` realistic multi-label stores across urban districts for a city preset."""
    preset = get_city_preset(city)
    archetypes = HYD_ARCHETYPES if city == "hyderabad" else GENERIC_ARCHETYPES
    return _build_store_list(
        count=count,
        districts=preset["districts"],
        bounds=preset["bounds"],
        streets=preset["streets"],
        archetypes=archetypes,
        seed=seed,
    )


def generate_stores_around(
    lat: float,
    lon: float,
    place_name: str = "Custom City",
    count: int = 180,
    radius_deg: float = 0.055,
    seed: int = 99,
) -> Tuple[List[Store], Dict[str, float], List[Dict]]:
    """Generate realistic multi-label stores around ANY global (lat, lon) coordinate."""
    short_place = place_name.split(",")[0].strip() or "Local Area"
    districts = [
        {"name": f"{short_place} Central", "lat": lat, "lon": lon, "spread": radius_deg * 0.35},
        {"name": f"{short_place} North", "lat": lat + radius_deg * 0.42, "lon": lon - radius_deg * 0.12, "spread": radius_deg * 0.30},
        {"name": f"{short_place} South", "lat": lat - radius_deg * 0.42, "lon": lon + radius_deg * 0.15, "spread": radius_deg * 0.30},
        {"name": f"{short_place} East", "lat": lat + radius_deg * 0.12, "lon": lon + radius_deg * 0.48, "spread": radius_deg * 0.30},
        {"name": f"{short_place} West", "lat": lat - radius_deg * 0.10, "lon": lon - radius_deg * 0.48, "spread": radius_deg * 0.30},
    ]
    bounds = {
        "min_lat": round(lat - radius_deg * 1.1, 5),
        "max_lat": round(lat + radius_deg * 1.1, 5),
        "min_lon": round(lon - radius_deg * 1.1, 5),
        "max_lon": round(lon + radius_deg * 1.1, 5),
    }
    streets = ["Main Rd", "Station Rd", "Market St", "High St", "Park Ave", "Ring Rd"]
    stores = _build_store_list(
        count=count,
        districts=districts,
        bounds=bounds,
        streets=streets,
        archetypes=GENERIC_ARCHETYPES,
        seed=seed,
    )
    return stores, bounds, districts


def stores_to_csv(stores: List[Store]) -> str:
    """Serialize stores to CSV string for export."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["store_id", "name", "lat", "lon", "labels", "rating", "price_tier", "is_open", "wait_minutes", "address"])
    for s in stores:
        writer.writerow([
            s.store_id,
            s.name,
            s.lat,
            s.lon,
            "|".join(s.labels),
            s.rating,
            s.price_tier,
            "true" if s.is_open else "false",
            s.wait_minutes,
            s.address,
        ])
    return buf.getvalue()


def parse_stores_csv(csv_text: str) -> Tuple[List[Store], Dict[str, float]]:
    """Parse CSV rows into Store objects and compute auto-padded bounds."""
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    valid = set(LABEL_CATALOG.keys())
    stores: List[Store] = []
    for idx, row in enumerate(reader):
        raw_labels = [l.strip() for l in (row.get("labels") or "").replace(";", "|").split("|") if l.strip()]
        labels = [l for l in raw_labels if l in valid] or ["grocery"]
        stores.append(
            Store(
                store_id=(row.get("store_id") or f"CSV-{idx + 1:04d}").strip(),
                name=(row.get("name") or f"Imported Store #{idx + 1}").strip(),
                lat=float(row["lat"]),
                lon=float(row["lon"]),
                labels=labels,
                rating=float(row.get("rating") or 4.3),
                price_tier=int(row.get("price_tier") or 2),
                is_open=str(row.get("is_open") or "true").lower() in ("true", "1", "yes"),
                wait_minutes=int(row.get("wait_minutes") or 5),
                address=(row.get("address") or "Imported Dataset").strip(),
            )
        )
    if not stores:
        raise ValueError("CSV contains no valid store rows")
    min_lat = min(s.lat for s in stores)
    max_lat = max(s.lat for s in stores)
    min_lon = min(s.lon for s in stores)
    max_lon = max(s.lon for s in stores)
    pad_lat = max(0.01, (max_lat - min_lat) * 0.12)
    pad_lon = max(0.01, (max_lon - min_lon) * 0.12)
    bounds = {
        "min_lat": round(min_lat - pad_lat, 5),
        "max_lat": round(max_lat + pad_lat, 5),
        "min_lon": round(min_lon - pad_lon, 5),
        "max_lon": round(max_lon + pad_lon, 5),
    }
    return stores, bounds
