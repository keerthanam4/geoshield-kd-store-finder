const state = {
  city: "hyderabad",
  districts: [],
  stores: [],
  labels: [],
  bounds: { min_lat: 17.31, max_lat: 17.53, min_lon: 78.305, max_lon: 78.59 },
  userLoc: { lat: 17.4156, lon: 78.4347 },
  kdSplits: [],
  voronoiCells: [],
  treeStats: {},
  treeHealth: {},
  selectedLabels: new Set(["grocery", "pharmacy"]),
  addLabels: new Set(["grocery", "organic"]),
  privacyMode: "balanced",
  showSplits: false,
  showVoronoi: false,
  showPrivacyCloud: false,
  addPinMode: false,
  mapStyle: "street",
  lastSearch: null,
  lastTrip: null,
  lastBoxScan: null,
  lastRoute: null,
  lastBenchmark: null,
  lastSweep: null,
  lastAblation: null,
  traceTimer: null,
  map: null,
  tileLayers: {},
  layers: {
    voronoi: null,
    splits: null,
    privacy: null,
    stores: null,
    highlights: null,
    route: null,
    trace: null,
    user: null,
  },
  storeMarkersById: {},
  activeStore: null,
};

const LABEL_META = {
  grocery: { icon: "🛒", text: "Grocery", color: "#10b981" },
  pharmacy: { icon: "💊", text: "Pharmacy", color: "#ef4444" },
  cafe: { icon: "☕", text: "Cafe", color: "#f59e0b" },
  bakery: { icon: "🥐", text: "Bakery", color: "#ec4899" },
  electronics: { icon: "💻", text: "Electronics", color: "#3b82f6" },
  ev_charging: { icon: "⚡", text: "EV Charging", color: "#8b5cf6" },
  "24_7": { icon: "🕒", text: "Open 24/7", color: "#0ea5e9" },
  parking: { icon: "🅿️", text: "Parking", color: "#64748b" },
  wheelchair_accessible: { icon: "♿", text: "Accessible", color: "#14b8a6" },
  pet_friendly: { icon: "🐾", text: "Pet Friendly", color: "#f97316" },
  organic: { icon: "🌿", text: "Organic", color: "#22c55e" },
  drive_thru: { icon: "🚗", text: "Drive-Thru", color: "#6366f1" },
};

const PRIVACY_PRESETS = {
  high: {
    enabled: true,
    epsilon: 0.6,
    decoys: 4,
    desc: "Strong cloaking (~1.5–3 km noise) + 4 shuffled decoy queries.",
  },
  balanced: {
    enabled: true,
    epsilon: 1.2,
    decoys: 3,
    desc: "Your real GPS stays on your device. Server only sees a cloaked point + 3 decoy queries.",
  },
  off: {
    enabled: false,
    epsilon: 1.2,
    decoys: 0,
    desc: "Privacy Shield is OFF — exact coordinates sent directly to server.",
  },
};

const SORT_WEIGHTS = {
  balanced: { distance: 0.55, rating: 0.25, price: 0.1, wait: 0.1 },
  nearest: { distance: 1.0, rating: 0.0, price: 0.0, wait: 0.0 },
  rated: { distance: 0.25, rating: 0.65, price: 0.05, wait: 0.05 },
};

function showToast(msg, ms = 2600) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add("hidden"), ms);
}

function getPrimaryColor(store) {
  for (const lbl of store.labels) {
    if (LABEL_META[lbl]) return LABEL_META[lbl].color;
  }
  return "#64748b";
}

function getPrimaryIcon(store) {
  for (const lbl of store.labels) {
    if (LABEL_META[lbl]) return LABEL_META[lbl].icon;
  }
  return "🏪";
}

function priceBadge(tier) {
  return "₹".repeat(Math.max(1, Math.min(3, tier || 2)));
}

async function api(url, method = "GET", body = null) {
  const opts = { method, headers: { "Content-Type": "application/json" } };
  if (body !== null) opts.body = JSON.stringify(body);
  try {
    const res = await fetch(url, opts);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  } catch (err) {
    if (method === "GET") {
      await new Promise((r) => setTimeout(r, 450));
      const retryRes = await fetch(url, opts);
      if (!retryRes.ok) throw new Error(`HTTP ${retryRes.status}`);
      return retryRes.json();
    }
    throw err;
  }
}

function switchSidebarView(viewName) {
  document.getElementById("sidebar-search-view").classList.toggle("hidden", viewName !== "search");
  document.getElementById("sidebar-detail-view").classList.toggle("hidden", viewName !== "detail");
  document.getElementById("sidebar-directions-view").classList.toggle("hidden", viewName !== "directions");
}

function initTabs() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      const tab = btn.dataset.tab;
      document.getElementById(`tab-${tab}`).classList.add("active");
      if (tab === "finder" && state.map) {
        setTimeout(() => state.map.invalidateSize(), 60);
      }
      if (tab === "tree") {
        loadTreeInspector();
      }
    });
  });
}

function initMap() {
  if (typeof window.L === "undefined") {
    document.getElementById("leaflet-map").classList.add("hidden");
    document.getElementById("fallback-canvas").classList.remove("hidden");
    return;
  }

  const map = L.map("leaflet-map", {
    center: [state.userLoc.lat, state.userLoc.lon],
    zoom: 13,
    zoomControl: true,
  });

  const street = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    attribution: "&copy; OpenStreetMap contributors",
    maxZoom: 19,
  }).addTo(map);

  const satellite = L.tileLayer(
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    { attribution: "Tiles &copy; Esri", maxZoom: 19 }
  );

  const dark = L.tileLayer(
    "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}",
    { attribution: "Tiles &copy; Esri", maxZoom: 16 }
  );

  state.map = map;
  state.tileLayers = { street, satellite, dark };
  state.layers.voronoi = L.layerGroup().addTo(map);
  state.layers.splits = L.layerGroup().addTo(map);
  state.layers.privacy = L.layerGroup().addTo(map);
  state.layers.stores = L.layerGroup().addTo(map);
  state.layers.route = L.layerGroup().addTo(map);
  state.layers.highlights = L.layerGroup().addTo(map);
  state.layers.trace = L.layerGroup().addTo(map);
  state.layers.user = L.layerGroup().addTo(map);

  map.on("click", async (e) => {
    const lat = Number(e.latlng.lat.toFixed(6));
    const lon = Number(e.latlng.lng.toFixed(6));
    if (state.addPinMode) {
      const labels = Array.from(state.selectedLabels);
      await api("/api/stores", "POST", {
        name: `New Store (${labels[0] || "grocery"})`,
        lat,
        lon,
        labels: labels.length ? labels : ["grocery"],
        rating: 4.6,
        price_tier: 2,
        is_open: true,
        address: `Pinned at ${lat.toFixed(4)}, ${lon.toFixed(4)}`,
      });
      showToast("Inserted new store in O(log N) without rebuilding index!");
      await refreshState();
      await runSearch();
      return;
    }
    state.userLoc = { lat, lon };
    checkGlobalBanner();
    renderUserPin();
    await runSearch();
  });
}

function checkGlobalBanner() {
  const b = state.bounds;
  const { lat, lon } = state.userLoc;
  const outside = lat < b.min_lat - 0.05 || lat > b.max_lat + 0.05 || lon < b.min_lon - 0.05 || lon > b.max_lon + 0.05;
  const banner = document.getElementById("global-seed-banner");
  if (outside) {
    document.getElementById("global-seed-text").textContent = `Pinned outside active dataset (${lat.toFixed(3)}, ${lon.toFixed(3)}).`;
    banner.classList.remove("hidden");
  } else {
    banner.classList.add("hidden");
  }
}

function renderAreaPills() {
  const strip = document.getElementById("area-strip");
  strip.innerHTML = "";
  (state.districts || []).forEach((d) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "area-pill";
    btn.textContent = d.name.split("&")[0].trim();
    btn.onclick = async () => {
      document.querySelectorAll(".area-pill").forEach((el) => el.classList.remove("active"));
      btn.classList.add("active");
      state.userLoc = { lat: d.lat, lon: d.lon };
      checkGlobalBanner();
      if (state.map) state.map.setView([d.lat, d.lon], 14, { animate: true });
      renderUserPin();
      await runSearch();
    };
    strip.appendChild(btn);
  });
}

function renderLabelChips() {
  const qContainer = document.getElementById("label-chips");
  const aContainer = document.getElementById("add-label-chips");
  qContainer.innerHTML = "";
  aContainer.innerHTML = "";

  const ordered = [
    "grocery", "pharmacy", "cafe", "bakery", "electronics", "ev_charging",
    "24_7", "organic", "parking", "wheelchair_accessible", "pet_friendly", "drive_thru",
  ].filter((l) => state.labels.includes(l));

  ordered.forEach((lbl) => {
    const meta = LABEL_META[lbl] || { icon: "🏷️", text: lbl };

    const c1 = document.createElement("button");
    c1.type = "button";
    c1.className = "cat-chip" + (state.selectedLabels.has(lbl) ? " selected" : "");
    c1.textContent = `${meta.icon} ${meta.text}`;
    c1.onclick = () => {
      if (state.selectedLabels.has(lbl)) state.selectedLabels.delete(lbl);
      else state.selectedLabels.add(lbl);
      c1.classList.toggle("selected");
      if (state.showVoronoi) loadVoronoiOverlay();
    };
    qContainer.appendChild(c1);

    const c2 = document.createElement("button");
    c2.type = "button";
    c2.className = "cat-chip" + (state.addLabels.has(lbl) ? " selected" : "");
    c2.textContent = `${meta.icon} ${meta.text}`;
    c2.onclick = () => {
      if (state.addLabels.has(lbl)) state.addLabels.delete(lbl);
      else state.addLabels.add(lbl);
      c2.classList.toggle("selected");
    };
    aContainer.appendChild(c2);
  });
}

function renderUserPin() {
  if (!state.map) {
    drawFallbackCanvas();
    return;
  }
  state.layers.user.clearLayers();
  const radiusKm = parseFloat(document.getElementById("q-radius").value) || 6;

  L.circle([state.userLoc.lat, state.userLoc.lon], {
    radius: radiusKm * 1000,
    color: "#1a73e8",
    weight: 1.5,
    dashArray: "6 6",
    fillColor: "#1a73e8",
    fillOpacity: 0.045,
    interactive: false,
  }).addTo(state.layers.user);

  const icon = L.divIcon({
    className: "",
    html: `<div class="gps-pulse-pin" title="Drag or click map to move"></div>`,
    iconSize: [18, 18],
    iconAnchor: [9, 9],
  });
  const marker = L.marker([state.userLoc.lat, state.userLoc.lon], { icon, draggable: true })
    .bindTooltip("Your Location (Drag me)", { direction: "top" })
    .addTo(state.layers.user);

  marker.on("dragend", async () => {
    const pos = marker.getLatLng();
    state.userLoc = { lat: Number(pos.lat.toFixed(6)), lon: Number(pos.lng.toFixed(6)) };
    checkGlobalBanner();
    renderUserPin();
    await runSearch();
  });
}

function renderStoreMarkers() {
  if (!state.map) {
    drawFallbackCanvas();
    return;
  }
  state.layers.stores.clearLayers();
  state.storeMarkersById = {};

  state.stores.forEach((st) => {
    const color = getPrimaryColor(st);
    const marker = L.circleMarker([st.lat, st.lon], {
      radius: 5.5,
      color: "#ffffff",
      weight: 1.5,
      fillColor: st.is_open ? color : "#94a3b8",
      fillOpacity: st.is_open ? 0.88 : 0.45,
    }).addTo(state.layers.stores);

    marker.bindTooltip(`${getPrimaryIcon(st)} ${st.name} (${st.rating}★)`, { direction: "top" });
    marker.on("click", (ev) => {
      L.DomEvent.stopPropagation(ev);
      openStoreDetail(st);
    });
    state.storeMarkersById[st.store_id] = marker;
  });
}

function renderKDSplits() {
  if (!state.map) {
    drawFallbackCanvas();
    return;
  }
  state.layers.splits.clearLayers();
  if (!state.showSplits) return;

  const palette = ["#2563eb", "#7c3aed", "#059669", "#d97706", "#0284c7", "#64748b"];
  state.kdSplits.forEach((seg) => {
    const color = palette[seg.depth % palette.length];
    L.polyline(
      [
        [seg.lat1, seg.lon1],
        [seg.lat2, seg.lon2],
      ],
      {
        color,
        weight: Math.max(1, 2.5 - seg.depth * 0.25),
        opacity: Math.max(0.24, 0.72 - seg.depth * 0.08),
        dashArray: seg.depth > 2 ? "4 4" : null,
        interactive: false,
      }
    ).addTo(state.layers.splits);
  });
}

async function loadVoronoiOverlay() {
  if (!state.map) return;
  state.layers.voronoi.clearLayers();
  if (!state.showVoronoi) return;

  const labels = Array.from(state.selectedLabels).join(",");
  const data = await api(`/api/voronoi-overlay?labels=${encodeURIComponent(labels)}`);
  state.voronoiCells = data.cells || [];

  const colors = ["#ef4444", "#f59e0b", "#10b981", "#3b82f6", "#8b5cf6", "#ec4899", "#14b8a6", "#6366f1"];
  const hashColor = (id) => {
    let h = 0;
    for (let i = 0; i < id.length; i++) h = (h * 31 + id.charCodeAt(i)) >>> 0;
    return colors[h % colors.length];
  };

  state.voronoiCells.forEach((cell) => {
    L.rectangle(cell.bounds, {
      color: "#475569",
      weight: 0.6,
      opacity: 0.35,
      fillColor: hashColor(cell.store_id),
      fillOpacity: 0.14,
      interactive: false,
    }).addTo(state.layers.voronoi);
  });
}

function renderPrivacyOverlay() {
  if (!state.map) {
    drawFallbackCanvas();
    return;
  }
  state.layers.privacy.clearLayers();
  if (!state.showPrivacyCloud || !state.lastSearch) return;

  const cv = state.lastSearch.client_view;
  const sv = state.lastSearch.server_view;
  const p = cv.perturbed_location;

  if (state.privacyMode !== "off") {
    L.circle([state.userLoc.lat, state.userLoc.lon], {
      radius: Math.max(400, cv.perturbation_noise_km * 1000),
      color: "#7c3aed",
      weight: 1.5,
      dashArray: "5 5",
      fillColor: "#7c3aed",
      fillOpacity: 0.08,
      interactive: false,
    }).addTo(state.layers.privacy);

    L.polyline(
      [
        [state.userLoc.lat, state.userLoc.lon],
        [p.lat, p.lon],
      ],
      { color: "#7c3aed", weight: 2, dashArray: "4 4", interactive: false }
    ).addTo(state.layers.privacy);

    L.circleMarker([p.lat, p.lon], {
      radius: 7,
      color: "#ffffff",
      weight: 2,
      fillColor: "#7c3aed",
      fillOpacity: 0.95,
    })
      .bindTooltip(`Cloaked Query Point (+${cv.perturbation_noise_km} km DP noise)`)
      .addTo(state.layers.privacy);

    (sv.received_batch || []).forEach((slot) => {
      if (Math.abs(slot.lat - p.lat) < 1e-5 && Math.abs(slot.lon - p.lon) < 1e-5) return;
      L.circleMarker([slot.lat, slot.lon], {
        radius: 5,
        color: "#6d28d9",
        weight: 1.5,
        fillColor: "#ede9fe",
        fillOpacity: 0.9,
      })
        .bindTooltip(`Decoy Query Slot #${slot.slot}`)
        .addTo(state.layers.privacy);
    });
  }
}

function renderHighlights() {
  if (!state.map) {
    drawFallbackCanvas();
    return;
  }
  state.layers.highlights.clearLayers();

  if (state.lastTrip && state.lastTrip.stops.length) {
    state.lastTrip.stops.forEach((st, idx) => {
      const badge = L.divIcon({
        className: "",
        html: `<div class="top-match-badge" style="background:#0f8b4c">${idx + 1}</div>`,
        iconSize: [26, 26],
        iconAnchor: [13, 13],
      });
      L.marker([st.lat, st.lon], { icon: badge })
        .bindTooltip(`Stop ${idx + 1}: ${st.name}`)
        .on("click", () => openStoreDetail(st))
        .addTo(state.layers.highlights);
    });
    return;
  }

  if (state.lastBoxScan) {
    state.lastBoxScan.stores.forEach((st) => {
      L.circleMarker([st.lat, st.lon], {
        radius: 7,
        color: "#0284c7",
        weight: 2,
        fillColor: "#bae6fd",
        fillOpacity: 0.85,
      })
        .on("click", () => openStoreDetail(st))
        .addTo(state.layers.highlights);
    });
    return;
  }

  if (state.lastSearch) {
    state.lastSearch.results.forEach((st, idx) => {
      const badge = L.divIcon({
        className: "",
        html: `<div class="top-match-badge" style="background:#1a73e8">${idx + 1}</div>`,
        iconSize: [26, 26],
        iconAnchor: [13, 13],
      });
      L.marker([st.lat, st.lon], { icon: badge })
        .bindTooltip(`#${idx + 1} ${st.name} (${st.exact_distance_km} km)`)
        .on("click", () => openStoreDetail(st))
        .addTo(state.layers.highlights);
    });
  }
}

function drawRoutePolyline(coords, color = "#0284c7") {
  if (!state.map) return;
  state.layers.route.clearLayers();
  if (!coords || coords.length < 2) return;

  L.polyline(coords, {
    color: "#ffffff",
    weight: 7,
    opacity: 0.85,
  }).addTo(state.layers.route);

  const line = L.polyline(coords, {
    color,
    weight: 4.5,
    opacity: 0.95,
  }).addTo(state.layers.route);

  state.map.fitBounds(line.getBounds(), { padding: [55, 55] });
}

function drawFallbackCanvas() {
  const canvas = document.getElementById("fallback-canvas");
  if (!canvas || canvas.classList.contains("hidden")) return;
  const ctx = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  ctx.fillStyle = "#f8fafc";
  ctx.fillRect(0, 0, w, h);

  const b = state.bounds;
  const toX = (lon) => 36 + ((lon - b.min_lon) / Math.max(1e-6, b.max_lon - b.min_lon)) * (w - 72);
  const toY = (lat) => h - 36 - ((lat - b.min_lat) / Math.max(1e-6, b.max_lat - b.min_lat)) * (h - 72);

  state.stores.forEach((s) => {
    ctx.beginPath();
    ctx.arc(toX(s.lon), toY(s.lat), 4.5, 0, Math.PI * 2);
    ctx.fillStyle = getPrimaryColor(s);
    ctx.fill();
  });

  ctx.beginPath();
  ctx.arc(toX(state.userLoc.lon), toY(state.userLoc.lat), 7, 0, Math.PI * 2);
  ctx.fillStyle = "#1a73e8";
  ctx.fill();
}

function getPrivacyConfig() {
  const mode = state.privacyMode;
  const eps = parseFloat(document.getElementById("q-epsilon").value) || 1.2;
  const decoys = parseInt(document.getElementById("q-decoys").value, 10) || 0;
  return {
    enabled: mode !== "off",
    epsilon: eps,
    decoy_count: mode === "off" ? 0 : decoys,
  };
}

async function runSearch() {
  state.lastTrip = null;
  state.lastBoxScan = null;
  state.layers.route.clearLayers();
  switchSidebarView("search");

  const priv = getPrivacyConfig();
  const payload = {
    lat: state.userLoc.lat,
    lon: state.userLoc.lon,
    k: parseInt(document.getElementById("q-k").value, 10),
    labels: Array.from(state.selectedLabels),
    match_mode: document.getElementById("q-match-mode").value,
    distance_metric: "road",
    only_open: document.getElementById("q-open").checked,
    min_rating: 0,
    max_radius_km: parseFloat(document.getElementById("q-radius").value),
    privacy_enabled: priv.enabled,
    epsilon: priv.epsilon,
    decoy_count: priv.decoy_count,
    weights: SORT_WEIGHTS[document.getElementById("sort-preset").value] || SORT_WEIGHTS.balanced,
  };

  const data = await api("/api/search", "POST", payload);
  state.lastSearch = data;
  renderSearchResults(data);
  renderPrivacyOverlay();
  renderHighlights();
  updateTechnicalDrawer(data);
  updateBudgetBadge(data.client_view.privacy_budget);
}

function renderSearchResults(data) {
  const list = document.getElementById("results-list");
  list.innerHTML = "";
  const results = data.results || [];
  document.getElementById("results-title").textContent = `${results.length} Top Stores Found`;
  document.getElementById("results-subtitle").textContent = `in ${data.timings_ms.total_end_to_end_ms} ms`;

  if (!results.length) {
    list.innerHTML = `<div class="muted" style="padding:12px;">No stores match your filters within this radius. Try increasing radius or selecting "Any".</div>`;
    return;
  }

  results.forEach((st, idx) => {
    const card = document.createElement("div");
    card.className = "store-card";
    const etaMin = Math.max(2, Math.round((st.exact_distance_km / 24) * 60));
    const chips = st.labels
      .slice(0, 4)
      .map((l) => {
        const m = LABEL_META[l] || { icon: "", text: l };
        return `<span class="mini-chip">${m.icon} ${m.text}</span>`;
      })
      .join("");

    card.innerHTML = `
      <div class="store-card-top">
        <div class="store-title"><span class="store-rank">${idx + 1}</span>${st.name}</div>
        <span class="score-pill">${st.composite_score}% match</span>
      </div>
      <div class="store-meta">
        <span>⭐ ${st.rating} (${st.review_count || 120})</span>
        <span>${priceBadge(st.price_tier)}</span>
        <span>🚗 ${st.exact_distance_km} km (~${etaMin} min)</span>
        <span class="${st.is_open ? "open-badge" : "closed-badge"}">${st.is_open ? "Open" : "Closed"}</span>
      </div>
      <div class="muted">${st.address}</div>
      <div class="store-card-footer">
        <div class="mini-chips">${chips}</div>
        <button type="button" class="dir-btn-inline">Directions</button>
      </div>
    `;

    card.querySelector(".dir-btn-inline").addEventListener("click", (ev) => {
      ev.stopPropagation();
      getDirectionsToStore(st);
    });

    card.addEventListener("click", () => {
      openStoreDetail(st);
    });
    list.appendChild(card);
  });
}

function openStoreDetail(st) {
  state.activeStore = st;
  if (state.map) state.map.panTo([st.lat, st.lon], { animate: true });
  document.getElementById("detail-id-badge").textContent = st.store_id;

  const chips = st.labels
    .map((l) => {
      const m = LABEL_META[l] || { icon: "🏷️", text: l };
      return `<span class="mini-chip">${m.icon} ${m.text}</span>`;
    })
    .join("");

  const distKm = st.exact_distance_km != null ? `${st.exact_distance_km} km` : "--";
  const body = document.getElementById("store-detail-body");
  body.innerHTML = `
    <div class="detail-hero">
      <h2>${getPrimaryIcon(st)} ${st.name}</h2>
      <div class="store-meta">
        <span>⭐ <strong>${st.rating}</strong> (${st.review_count || 120} reviews)</span>
        <span>${priceBadge(st.price_tier)}</span>
        <span class="${st.is_open ? "open-badge" : "closed-badge"}">${st.is_open ? "● Open Now" : "● Closed"}</span>
      </div>
      <div class="mini-chips" style="margin-top:8px;">${chips}</div>
    </div>

    <div class="detail-stats-grid">
      <div class="stat-tile"><strong>${distKm}</strong><span>Road Distance</span></div>
      <div class="stat-tile"><strong>${st.wait_minutes || 0} min</strong><span>Est. Wait</span></div>
      <div class="stat-tile"><strong>0b${(st.label_mask >>> 0).toString(2).padStart(8, "0")}</strong><span>Label Bitmask</span></div>
    </div>

    <div class="detail-info-list">
      <div>📍 <strong>Address:</strong> ${st.address || "Hyderabad Metro"}</div>
      <div>🕒 <strong>Hours:</strong> ${st.hours || "08:00 AM - 10:30 PM"}</div>
      <div>🌐 <strong>Coordinates:</strong> ${st.lat.toFixed(5)}, ${st.lon.toFixed(5)}</div>
    </div>

    <div class="action-row">
      <button type="button" class="btn primary" id="detail-btn-dir">🧭 Road Directions</button>
      <button type="button" class="btn outline" id="detail-btn-zoom">🔍 Zoom to Store</button>
    </div>

    <hr class="sep" style="margin:4px 0;" />
    <div class="section-label"><span>Live Dynamic k-D Operations (No Rebuild!)</span></div>
    <div class="action-row">
      <button type="button" class="btn outline small" id="detail-btn-edit">✏️ Edit Details</button>
      <button type="button" class="btn outline small" id="detail-btn-toggle">${st.is_open ? "Mark Closed" : "Mark Open"}</button>
    </div>
    <button type="button" class="btn danger small full" id="detail-btn-del">🗑️ Soft-Delete Store</button>
  `;

  document.getElementById("detail-btn-dir").onclick = () => getDirectionsToStore(st);
  document.getElementById("detail-btn-zoom").onclick = () => {
    if (state.map) state.map.setView([st.lat, st.lon], 16, { animate: true });
  };
  document.getElementById("detail-btn-edit").onclick = () => openEditStoreModal(st);
  document.getElementById("detail-btn-toggle").onclick = async () => {
    const res = await api(`/api/stores/${st.store_id}`, "PUT", { is_open: !st.is_open });
    showToast(`Updated ${st.name} in ${res.operation.elapsed_ms} ms (in-place)`);
    await refreshState();
    openStoreDetail(res.store);
  };
  document.getElementById("detail-btn-del").onclick = async () => {
    await api(`/api/stores/${st.store_id}`, "DELETE");
    showToast(`Soft-deleted ${st.name} via tombstone`);
    switchSidebarView("search");
    await refreshState();
    await runSearch();
  };

  switchSidebarView("detail");
}

async function getDirectionsToStore(st) {
  const waypoints = [
    { lat: state.userLoc.lat, lon: state.userLoc.lon },
    { lat: st.lat, lon: st.lon },
  ];
  const route = await api("/api/route", "POST", { waypoints });
  state.lastRoute = route;
  drawRoutePolyline(route.coordinates, "#1a73e8");

  document.getElementById("dir-source-badge").textContent =
    route.source === "osrm" ? "Live OSRM Street Route" : "Urban Arterial Route";

  const stepsHtml = (route.steps || [])
    .map(
      (s, i) => `
      <div class="route-step">
        <span class="step-num">${i + 1}</span>
        <div>
          <div>${s.instruction}</div>
          <div class="muted">${s.distance_m} m</div>
        </div>
      </div>`
    )
    .join("");

  document.getElementById("directions-body").innerHTML = `
    <div class="detail-hero">
      <h2>🧭 Route to ${st.name}</h2>
      <div class="store-meta">
        <span>📏 <strong>${route.distance_km} km</strong></span>
        <span>⏱️ <strong>${route.duration_min} min drive</strong></span>
      </div>
    </div>
    <div class="step-list">${stepsHtml}</div>
    <button type="button" class="btn outline full" id="btn-clear-route">Clear Route from Map</button>
  `;
  document.getElementById("btn-clear-route").onclick = () => {
    state.layers.route.clearLayers();
    switchSidebarView("search");
  };
  switchSidebarView("directions");
}

async function runMultiStopTrip() {
  const cats = Array.from(state.selectedLabels);
  const categories = cats.length ? cats : ["grocery", "pharmacy", "cafe"];
  const data = await api("/api/trip", "POST", {
    lat: state.userLoc.lat,
    lon: state.userLoc.lon,
    categories,
    distance_metric: "road",
    only_open: document.getElementById("q-open").checked,
  });

  state.lastTrip = data;
  state.lastBoxScan = null;
  renderHighlights();

  const stops = data.stops || [];
  if (stops.length) {
    const waypoints = [{ lat: state.userLoc.lat, lon: state.userLoc.lon }].concat(
      stops.map((s) => ({ lat: s.lat, lon: s.lon }))
    );
    const route = await api("/api/route", "POST", { waypoints });
    drawRoutePolyline(route.coordinates, "#0f8b4c");
  }

  switchSidebarView("search");
  const list = document.getElementById("results-list");
  list.innerHTML = "";
  const savedTxt =
    data.stops_saved_via_multilabel > 0
      ? ` • Multi-label saved ${data.stops_saved_via_multilabel} stop(s)!`
      : "";
  document.getElementById("results-title").textContent = `Multi-Stop Route (${stops.length} stops)`;
  document.getElementById("results-subtitle").textContent = `${data.total_distance_km} km${savedTxt}`;

  stops.forEach((st, idx) => {
    const card = document.createElement("div");
    card.className = "store-card";
    card.innerHTML = `
      <div class="store-card-top">
        <div class="store-title"><span class="store-rank" style="background:#0f8b4c">${idx + 1}</span>${st.name}</div>
        <span class="score-pill">+${st.leg_distance_km} km</span>
      </div>
      <div class="store-meta">
        <span>Covers: <strong>${st.satisfied_categories.join(", ")}</strong></span>
        <span>Total: ${st.cumulative_distance_km} km</span>
      </div>
      <div class="muted">${st.address}</div>
    `;
    card.addEventListener("click", () => openStoreDetail(st));
    list.appendChild(card);
  });
}

async function runTraceAnimation() {
  if (!state.map) return;
  clearInterval(state.traceTimer);
  state.layers.trace.clearLayers();

  const data = await api("/api/search/trace", "POST", {
    lat: state.userLoc.lat,
    lon: state.userLoc.lon,
    k: parseInt(document.getElementById("q-k").value, 10),
    labels: Array.from(state.selectedLabels),
    match_mode: document.getElementById("q-match-mode").value,
    only_open: document.getElementById("q-open").checked,
    max_radius_km: parseFloat(document.getElementById("q-radius").value),
  });

  const hud = document.getElementById("trace-hud");
  const hudBody = document.getElementById("trace-hud-body");
  hud.classList.remove("hidden");

  const events = data.events || [];
  let idx = 0;

  state.traceTimer = setInterval(() => {
    if (idx >= events.length) {
      clearInterval(state.traceTimer);
      hudBody.innerHTML = `
        <div><strong>Done!</strong> Visited ${data.metrics.visited} nodes.</div>
        <div>O(1) Bitmask Pruned: <strong>${data.metrics.pruned_mask}</strong> subtrees</div>
        <div>BBox Pruned: <strong>${data.metrics.pruned_bbox}</strong> subtrees</div>
      `;
      return;
    }

    const ev = events[idx++];
    const colorMap = {
      matched: "#10b981",
      visited: "#3b82f6",
      pruned_mask: "#ef4444",
      pruned_bbox: "#f59e0b",
      pruned_attr: "#a855f7",
    };
    const col = colorMap[ev.status] || "#64748b";

    if (ev.status.startsWith("pruned")) {
      L.rectangle(
        [
          [ev.bbox[0], ev.bbox[1]],
          [ev.bbox[2], ev.bbox[3]],
        ],
        {
          color: col,
          weight: 1.5,
          dashArray: "4 4",
          fillColor: col,
          fillOpacity: 0.12,
          interactive: false,
        }
      ).addTo(state.layers.trace);
    }

    L.circleMarker([ev.lat, ev.lon], {
      radius: ev.status === "matched" ? 8 : 5,
      color: "#ffffff",
      weight: 1.5,
      fillColor: col,
      fillOpacity: 0.95,
    }).addTo(state.layers.trace);

    hudBody.innerHTML = `
      <div>Step <strong>${ev.step}/${events.length}</strong> &bull; Depth ${ev.depth} (${ev.axis.toUpperCase()})</div>
      <div>Node: <strong>${ev.store_name}</strong></div>
      <div style="color:#93c5fd;margin-top:2px;">${ev.reason}</div>
      <div style="font-family:monospace;font-size:0.71rem;margin-top:3px;">Mask: 0b${ev.subtree_mask_bin}</div>
    `;
  }, 150);
}

function updateTechnicalDrawer(data) {
  const m = data.tree_metrics;
  document.getElementById("kd-metrics-bar").innerHTML = `
    <div class="tech-stat"><strong>${m.visited}</strong>Visited</div>
    <div class="tech-stat"><strong>${m.pruned_mask}</strong>Bitmask Pruned</div>
    <div class="tech-stat"><strong>${m.pruned_bbox}</strong>BBox Pruned</div>
  `;

  const cv = data.client_view;
  const sv = data.server_view;
  document.getElementById("audit-client").innerHTML = `
    <div>Real GPS: <code>${cv.real_location.lat.toFixed(4)}, ${cv.real_location.lon.toFixed(4)}</code></div>
    <div>DP Noise: <strong>${cv.perturbation_noise_km} km</strong></div>
    <div>Local Eval: <strong>${cv.candidates_evaluated_locally}</strong></div>
  `;
  document.getElementById("audit-server").innerHTML = `
    <div>Knows GPS? <strong>${sv.knows_real_location ? "YES (Off)" : "NO (Cloaked)"}</strong></div>
    <div>Batch Slots: <strong>${sv.received_batch.length}</strong></div>
    <div>Total ε Spent: <strong>${cv.privacy_budget.total_epsilon_spent}</strong></div>
  `;
}

function updateBudgetBadge(budget) {
  const pill = document.getElementById("pill-budget");
  if (state.privacyMode === "off") {
    pill.textContent = "🔓 Shield OFF";
    pill.classList.add("off");
    pill.classList.remove("shield");
  } else {
    pill.textContent = `🔒 Shield ON (ε=${budget.total_epsilon_spent})`;
    pill.classList.remove("off");
    pill.classList.add("shield");
  }
}

async function runBoxScan() {
  if (!state.map) return;
  const b = state.map.getBounds();
  const data = await api("/api/box", "POST", {
    min_lat: b.getSouth(),
    max_lat: b.getNorth(),
    min_lon: b.getWest(),
    max_lon: b.getEast(),
    labels: Array.from(state.selectedLabels),
    match_mode: document.getElementById("q-match-mode").value,
    only_open: document.getElementById("q-open").checked,
  });
  state.lastBoxScan = data;
  state.lastTrip = null;
  state.layers.route.clearLayers();
  renderHighlights();
  switchSidebarView("search");

  document.getElementById("results-title").textContent = `${data.count} Stores in Visible Area`;
  document.getElementById("results-subtitle").textContent = `Bitmask pruned ${data.metrics.pruned_mask} subtrees`;
  const list = document.getElementById("results-list");
  list.innerHTML = "";
  data.stores.slice(0, 25).forEach((st) => {
    const card = document.createElement("div");
    card.className = "store-card";
    card.innerHTML = `
      <div class="store-card-top">
        <div class="store-title">${getPrimaryIcon(st)} ${st.name}</div>
        <span class="score-pill">⭐ ${st.rating}</span>
      </div>
      <div class="muted">${st.address}</div>
    `;
    card.onclick = () => openStoreDetail(st);
    list.appendChild(card);
  });
}

/* Tab 2: Interactive SVG k-D Tree Inspector */
async function loadTreeInspector() {
  const data = await api("/api/tree/snapshot?max_depth=4");
  const h = data.health;
  const s = data.stats;

  document.getElementById("tree-inspector-kpis").innerHTML = `
    <div class="kpi-card"><div class="kpi-val">${h.active_nodes}</div><div class="kpi-lbl">Active Stores</div></div>
    <div class="kpi-card"><div class="kpi-val">${h.max_depth} / ${h.ideal_depth}</div><div class="kpi-lbl">Depth / Ideal log₂N</div></div>
    <div class="kpi-card highlight"><div class="kpi-val">${h.balance_efficiency_pct}%</div><div class="kpi-lbl">Tree Balance</div></div>
    <div class="kpi-card"><div class="kpi-val">${h.tombstone_count}</div><div class="kpi-lbl">Soft-Delete Tombstones</div></div>
    <div class="kpi-card"><div class="kpi-val">${s.local_rebalances}</div><div class="kpi-lbl">Localized Rebalances</div></div>
    <div class="kpi-card"><div class="kpi-val">${s.full_rebuilds}</div><div class="kpi-lbl">Full Rebuilds</div></div>
  `;

  renderSvgTree(data.root);
}

function renderSvgTree(root) {
  const svg = document.getElementById("kd-svg-canvas");
  svg.innerHTML = "";
  if (!root) return;

  const width = 1120;
  const levelHeight = 96;
  const ns = "http://www.w3.org/2000/svg";

  function drawNode(node, x, y, dx, depth) {
    if (!node) return;
    if (node.left) {
      const cx = x - dx;
      const cy = y + levelHeight;
      const line = document.createElementNS(ns, "line");
      line.setAttribute("x1", x);
      line.setAttribute("y1", y + 18);
      line.setAttribute("x2", cx);
      line.setAttribute("y2", cy - 18);
      line.setAttribute("stroke", "#cbd5e1");
      line.setAttribute("stroke-width", "2");
      svg.appendChild(line);
      drawNode(node.left, cx, cy, dx * 0.5, depth + 1);
    }
    if (node.right) {
      const cx = x + dx;
      const cy = y + levelHeight;
      const line = document.createElementNS(ns, "line");
      line.setAttribute("x1", x);
      line.setAttribute("y1", y + 18);
      line.setAttribute("x2", cx);
      line.setAttribute("y2", cy - 18);
      line.setAttribute("stroke", "#cbd5e1");
      line.setAttribute("stroke-width", "2");
      svg.appendChild(line);
      drawNode(node.right, cx, cy, dx * 0.5, depth + 1);
    }

    const g = document.createElementNS(ns, "g");
    g.style.cursor = "pointer";
    const boxW = depth <= 2 ? 124 : 88;
    const boxH = 38;
    const rect = document.createElementNS(ns, "rect");
    rect.setAttribute("x", x - boxW / 2);
    rect.setAttribute("y", y - boxH / 2);
    rect.setAttribute("width", boxW);
    rect.setAttribute("height", boxH);
    rect.setAttribute("rx", "9");
    rect.setAttribute("fill", node.deleted ? "#fef2f2" : node.axis === "lat" ? "#eff6ff" : "#f5f3ff");
    rect.setAttribute("stroke", node.deleted ? "#ef4444" : node.axis === "lat" ? "#2563eb" : "#7c3aed");
    rect.setAttribute("stroke-width", "1.6");
    g.appendChild(rect);

    const t1 = document.createElementNS(ns, "text");
    t1.setAttribute("x", x);
    t1.setAttribute("y", y - 3);
    t1.setAttribute("text-anchor", "middle");
    t1.setAttribute("font-size", depth <= 2 ? "10.5" : "9.5");
    t1.setAttribute("font-weight", "700");
    t1.setAttribute("fill", "#0f172a");
    t1.textContent = `${node.axis.toUpperCase()} (${node.active_count})`;
    g.appendChild(t1);

    const t2 = document.createElementNS(ns, "text");
    t2.setAttribute("x", x);
    t2.setAttribute("y", y + 11);
    t2.setAttribute("text-anchor", "middle");
    t2.setAttribute("font-size", "9");
    t2.setAttribute("font-family", "monospace");
    t2.setAttribute("fill", "#475569");
    t2.textContent = depth <= 2 ? node.store_id : `${node.lat.toFixed(2)},${node.lon.toFixed(2)}`;
    g.appendChild(t2);

    g.onclick = () => {
      document.getElementById("tree-node-detail").innerHTML = `
        <strong>${node.name}</strong> (<code>${node.store_id}</code>) &bull;
        Split Axis: <strong>${node.axis.toUpperCase()}</strong> at <code>${node.lat.toFixed(5)}, ${node.lon.toFixed(5)}</code> &bull;
        Subtree Active/Total: <strong>${node.active_count}/${node.subtree_size}</strong> &bull;
        12-Bit Subtree Label Mask: <code>0b${node.subtree_mask_bin}</code> &bull;
        Max Rating: <strong>${node.max_rating}★</strong>
      `;
    };
    svg.appendChild(g);
  }

  drawNode(root, width / 2, 42, 265, 0);
}

/* Tab 3: Store Manager */
function renderTreeStatsGrid() {
  const h = state.treeHealth || {};
  const s = state.treeStats || {};
  document.getElementById("tree-stats-grid").innerHTML = `
    <div class="tech-stat"><strong>${h.active_nodes || 0}</strong>Active</div>
    <div class="tech-stat"><strong>${h.max_depth || 0}/${h.ideal_depth || 0}</strong>Depth</div>
    <div class="tech-stat"><strong>${h.balance_efficiency_pct || 100}%</strong>Balance</div>
    <div class="tech-stat"><strong>${s.total_inserts || 0}</strong>Inserts</div>
    <div class="tech-stat"><strong>${s.local_rebalances || 0}</strong>Rebalances</div>
    <div class="tech-stat"><strong>${s.full_rebuilds || 0}</strong>Rebuilds</div>
  `;
}

function renderStoreTable() {
  const filter = (document.getElementById("dir-filter").value || "").toLowerCase();
  const tbody = document.getElementById("store-table-body");
  tbody.innerHTML = "";

  const matches = state.stores
    .filter((s) => {
      if (!filter) return true;
      return (
        s.name.toLowerCase().includes(filter) ||
        (s.address || "").toLowerCase().includes(filter) ||
        s.labels.join(" ").toLowerCase().includes(filter)
      );
    })
    .slice(0, 75);

  matches.forEach((s) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>
        <strong>${s.name}</strong>
        <div class="muted">${s.address || ""} (${s.lat.toFixed(4)}, ${s.lon.toFixed(4)})</div>
      </td>
      <td>${s.labels.map((l) => `<span class="mini-chip">${l}</span>`).join(" ")}</td>
      <td>⭐ ${s.rating}</td>
      <td><span class="${s.is_open ? "open-badge" : "closed-badge"}">${s.is_open ? "Open" : "Closed"}</span></td>
      <td>
        <div class="btn-inline">
          <button class="btn outline small btn-view">Map</button>
          <button class="btn outline small btn-edit">Edit</button>
          <button class="btn outline small btn-toggle">${s.is_open ? "Close" : "Open"}</button>
          <button class="btn danger small btn-del">Delete</button>
        </div>
      </td>
    `;
    tr.querySelector(".btn-view").onclick = () => {
      document.querySelector('[data-tab="finder"]').click();
      if (state.map) state.map.setView([s.lat, s.lon], 15, { animate: true });
      openStoreDetail(s);
    };
    tr.querySelector(".btn-edit").onclick = () => openEditStoreModal(s);
    tr.querySelector(".btn-toggle").onclick = async () => {
      await api(`/api/stores/${s.store_id}`, "PUT", { is_open: !s.is_open });
      await refreshState();
    };
    tr.querySelector(".btn-del").onclick = async () => {
      await api(`/api/stores/${s.store_id}`, "DELETE");
      await refreshState();
      await runSearch();
    };
    tbody.appendChild(tr);
  });
}

/* Tab 4: Benchmarks & Charts */
async function runBenchmark() {
  const payload = {
    num_stores: parseInt(document.getElementById("bench-n").value, 10),
    k: parseInt(document.getElementById("bench-k").value, 10),
    labels: Array.from(state.selectedLabels).length ? Array.from(state.selectedLabels) : ["grocery", "pharmacy"],
    epsilon: parseFloat(document.getElementById("bench-eps").value),
  };
  const data = await api("/api/benchmark", "POST", payload);
  state.lastBenchmark = data;
  const b = data.base_paper;
  const p = data.proposed_system;
  const imp = data.improvements;

  document.getElementById("bench-results").innerHTML = `
    <div class="bench-kpis">
      <div class="kpi-card highlight"><div class="kpi-val">${imp.query_speedup_x}x Faster</div><div class="kpi-lbl">Query Speedup vs. Base SHE</div></div>
      <div class="kpi-card highlight"><div class="kpi-val">${imp.update_speedup_x}x Faster</div><div class="kpi-lbl">Dynamic Insert vs. Voronoi Rebuild</div></div>
      <div class="kpi-card"><div class="kpi-val">${imp.aux_entry_reduction_pct}%</div><div class="kpi-lbl">Index Metadata Reduction</div></div>
      <div class="kpi-card"><div class="kpi-val">${p.geodesic_topk_recall_pct}%</div><div class="kpi-lbl">Exact Top-k Recall Guaranteed</div></div>
      <div class="kpi-card"><div class="kpi-val">${p.she_ciphertext_ops} vs ${b.she_ciphertext_ops}</div><div class="kpi-lbl">SHE Ciphertext Ops Eliminated</div></div>
    </div>
    <div class="table-wrap">
      <table class="data-table">
        <thead>
          <tr><th>Metric</th><th>Base Paper (EPmNN: Vo²d + SHE)</th><th>GeoShield Dynamic Bitmask k-D</th></tr>
        </thead>
        <tbody>
          <tr><td>Initial Index Build Time</td><td>${b.build_ms} ms</td><td><strong>${p.build_ms} ms</strong></td></tr>
          <tr><td>Dynamic Store Insert Cost</td><td>${b.dynamic_update_ms} ms (Full Rebuild)</td><td><strong>${p.dynamic_update_ms} ms (O(log N) Local)</strong></td></tr>
          <tr><td>Query Latency</td><td>${b.query_ms} ms</td><td><strong>${p.query_ms} ms</strong></td></tr>
          <tr><td>Auxiliary Metadata Entries</td><td>${b.index_aux_entries} overlapping pairs</td><td><strong>${p.index_aux_entries} bitmasks (1 int/node)</strong></td></tr>
          <tr><td>Geodesic Top-k Recall</td><td>${b.geodesic_topk_recall_pct}%</td><td><strong>${p.geodesic_topk_recall_pct}%</strong></td></tr>
          <tr><td>Dynamic CRUD / Road Routing / Decoys</td><td>Not Supported</td><td><strong>All Supported</strong></td></tr>
        </tbody>
      </table>
    </div>
  `;
}

function drawLineChart(canvasId, xLabels, seriesList) {
  const canvas = document.getElementById(canvasId);
  const ctx = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, w, h);

  const pad = { l: 52, r: 44, t: 30, b: 32 };
  const plotW = w - pad.l - pad.r;
  const plotH = h - pad.t - pad.b;
  const maxVal = Math.max(1, ...seriesList.flatMap((s) => s.values)) * 1.15;

  ctx.strokeStyle = "#e2e8f0";
  ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const gy = pad.t + (plotH * i) / 4;
    ctx.beginPath();
    ctx.moveTo(pad.l, gy);
    ctx.lineTo(w - pad.r, gy);
    ctx.stroke();
    ctx.fillStyle = "#64748b";
    ctx.font = "11px Inter, Segoe UI, sans-serif";
    ctx.fillText((maxVal * (1 - i / 4)).toFixed(1), 6, gy + 4);
  }

  xLabels.forEach((lbl, i) => {
    const gx = pad.l + (plotW * i) / Math.max(1, xLabels.length - 1);
    ctx.fillStyle = "#334155";
    ctx.font = "11px Inter, Segoe UI, sans-serif";
    ctx.fillText(String(lbl), gx - 12, h - 10);
  });

  seriesList.forEach((s, sIdx) => {
    ctx.strokeStyle = s.color;
    ctx.lineWidth = 2.6;
    ctx.beginPath();
    s.values.forEach((v, i) => {
      const gx = pad.l + (plotW * i) / Math.max(1, xLabels.length - 1);
      const gy = pad.t + plotH - (v / maxVal) * plotH;
      if (i === 0) ctx.moveTo(gx, gy);
      else ctx.lineTo(gx, gy);
    });
    ctx.stroke();

    s.values.forEach((v, i) => {
      const gx = pad.l + (plotW * i) / Math.max(1, xLabels.length - 1);
      const gy = pad.t + plotH - (v / maxVal) * plotH;
      ctx.beginPath();
      ctx.arc(gx, gy, 4, 0, Math.PI * 2);
      ctx.fillStyle = s.color;
      ctx.fill();
    });

    const lx = pad.l + sIdx * 185;
    ctx.fillStyle = s.color;
    ctx.fillRect(lx, 10, 12, 8);
    ctx.fillStyle = "#0f172a";
    ctx.font = "11px Inter, Segoe UI, sans-serif";
    ctx.fillText(s.label, lx + 16, 18);
  });
}

async function runScalingSweep() {
  const data = await api("/api/benchmark/sweep", "POST", {
    sizes: [100, 250, 500, 800],
    k: parseInt(document.getElementById("bench-k").value, 10),
    epsilon: parseFloat(document.getElementById("bench-eps").value),
  });
  state.lastSweep = data;
  document.getElementById("sweep-section").classList.remove("hidden");
  const pts = data.points;
  const xLabels = pts.map((p) => `N=${p.n}`);
  drawLineChart("chart-query-sweep", xLabels, [
    { label: "Base Paper (SHE)", color: "#dc2626", values: pts.map((p) => p.base_query_ms) },
    { label: "GeoShield k-D", color: "#1a73e8", values: pts.map((p) => p.prop_query_ms) },
  ]);
  drawLineChart("chart-aux-sweep", xLabels, [
    { label: "Base Overlapping Table", color: "#d97706", values: pts.map((p) => p.base_aux_entries) },
    { label: "Bitmask k-D Nodes", color: "#0f8b4c", values: pts.map((p) => p.prop_aux_entries) },
  ]);
}

async function runAblationSweeps() {
  const data = await api("/api/benchmark/ablation", "POST", { num_stores: 220, k: 5 });
  state.lastAblation = data;
  document.getElementById("ablation-section").classList.remove("hidden");

  const ls = data.label_sweep;
  drawLineChart(
    "chart-label-ablation",
    ls.map((x) => `L=${x.label_count}`),
    [
      { label: "Base Table Entries", color: "#dc2626", values: ls.map((x) => x.base_overlap_entries) },
      { label: "Bitmask k-D Nodes", color: "#0f8b4c", values: ls.map((x) => x.prop_bitmask_entries) },
    ]
  );

  const ps = data.privacy_sweep;
  drawLineChart(
    "chart-privacy-ablation",
    ps.map((x) => `ε=${x.epsilon}`),
    [
      { label: "Top-k Recall (%)", color: "#1a73e8", values: ps.map((x) => x.recall_pct) },
      { label: "Adv. Error (km x20)", color: "#7c3aed", values: ps.map((x) => x.adversary_err_km * 20) },
    ]
  );
}

function exportResearchReport() {
  if (!state.lastBenchmark) {
    showToast("Run a Benchmark first before exporting report.");
    return;
  }
  const b = state.lastBenchmark.base_paper;
  const p = state.lastBenchmark.proposed_system;
  const imp = state.lastBenchmark.improvements;
  const md = [
    "# GeoShield k-D Store Finder — Empirical Evaluation Report",
    "",
    "## Base Paper Analyzed",
    "- **Title:** Efficient and Privacy-Preserving Multi-Label Nearest Neighbors Query for Location-Based Recommendation Services (EPmNN)",
    `- **Dataset Size:** ${state.lastBenchmark.config.num_stores} stores (Hyderabad Metro)`,
    "",
    "## Live Benchmark Results",
    "| Metric | Base Paper (Vo2d + SHE) | GeoShield Dynamic Bitmask k-D | Improvement |",
    "|---|---:|---:|---:|",
    `| Initial Build (ms) | ${b.build_ms} | ${p.build_ms} | - |`,
    `| Dynamic Insert (ms) | ${b.dynamic_update_ms} | ${p.dynamic_update_ms} | ${imp.update_speedup_x}x faster |`,
    `| Query Latency (ms) | ${b.query_ms} | ${p.query_ms} | ${imp.query_speedup_x}x faster |`,
    `| Aux Index Entries | ${b.index_aux_entries} | ${p.index_aux_entries} | ${imp.aux_entry_reduction_pct}% smaller |`,
    `| Top-k Geodesic Recall | ${b.geodesic_topk_recall_pct}% | ${p.geodesic_topk_recall_pct}% | Guaranteed |`,
    `| SHE Ciphertext Ops | ${b.she_ciphertext_ops} | ${p.she_ciphertext_ops} | Eliminated |`,
  ].join("\n");

  const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "geoshield_kd_research_report.md";
  a.click();
}

/* Geocode Autocomplete */
function setupOmniSearch() {
  const input = document.getElementById("quick-search");
  const dropdown = document.getElementById("geocode-dropdown");
  let timer = null;

  input.addEventListener("input", () => {
    clearTimeout(timer);
    const q = input.value.trim();
    if (!q) {
      dropdown.classList.add("hidden");
      return;
    }
    timer = setTimeout(async () => {
      try {
        const data = await api(`/api/geocode?q=${encodeURIComponent(q)}`);
        const items = data.results || [];
        if (!items.length) {
          dropdown.classList.add("hidden");
          return;
        }
        dropdown.innerHTML = "";
        items.forEach((it) => {
          const row = document.createElement("div");
          row.className = "geo-item";
          row.innerHTML = `<span class="geo-kind">${it.kind || "place"}</span><span>${it.name}</span>`;
          row.onclick = async () => {
            dropdown.classList.add("hidden");
            input.value = it.name;
            state.userLoc = { lat: it.lat, lon: it.lon };
            if (state.map) state.map.setView([it.lat, it.lon], 14, { animate: true });
            checkGlobalBanner();
            renderUserPin();
            if (it.store_id) {
              const found = state.stores.find((s) => s.store_id === it.store_id);
              if (found) openStoreDetail(found);
            } else {
              await runSearch();
            }
          };
          dropdown.appendChild(row);
        });
        dropdown.classList.remove("hidden");
      } catch (_) {
        dropdown.classList.add("hidden");
      }
    }, 260);
  });

  document.addEventListener("click", (e) => {
    if (!e.target.closest(".omni-search-wrap")) dropdown.classList.add("hidden");
  });

  document.getElementById("btn-my-gps").onclick = () => {
    if (!navigator.geolocation) {
      showToast("Browser geolocation is unavailable.");
      return;
    }
    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        state.userLoc = {
          lat: Number(pos.coords.latitude.toFixed(6)),
          lon: Number(pos.coords.longitude.toFixed(6)),
        };
        if (state.map) state.map.setView([state.userLoc.lat, state.userLoc.lon], 14, { animate: true });
        checkGlobalBanner();
        renderUserPin();
        await runSearch();
      },
      () => showToast("Could not read GPS permission — click anywhere on map instead.")
    );
  };

  document.getElementById("btn-seed-here").onclick = async () => {
    const label = document.getElementById("quick-search").value.trim() || "Custom Region";
    await api("/api/stores/seed-around", "POST", {
      lat: state.userLoc.lat,
      lon: state.userLoc.lon,
      place_name: label,
      count: 180,
    });
    showToast(`Seeded 180 stores around ${label}!`);
    await refreshState();
    await runSearch();
  };
}

function applyStateData(data, centerMap = false) {
  state.city = data.city;
  state.districts = data.districts || [];
  state.stores = data.stores;
  state.labels = data.labels;
  state.bounds = data.bounds;
  state.kdSplits = data.kd_splits;
  state.treeStats = data.tree_stats;
  state.treeHealth = data.tree_health;

  if (centerMap && data.center) {
    state.userLoc = { lat: data.center.lat, lon: data.center.lon };
    if (state.map) state.map.setView([data.center.lat, data.center.lon], 13);
  }

  document.getElementById("pill-stores").textContent = `${data.store_count} Stores`;
  const citySel = document.getElementById("city-select");
  if (data.cities && data.cities[data.city]) {
    citySel.value = data.city;
  }
  updateBudgetBadge(data.privacy_status);
  checkGlobalBanner();
  renderAreaPills();
  renderLabelChips();
  renderUserPin();
  renderStoreMarkers();
  renderKDSplits();
  if (state.showVoronoi) loadVoronoiOverlay();
  renderTreeStatsGrid();
  renderStoreTable();
}

async function refreshState(centerMap = false) {
  const data = await api("/api/state");
  applyStateData(data, centerMap);
}

function bindEvents() {
  document.getElementById("city-select").addEventListener("change", async (e) => {
    await api("/api/stores/reset", "POST", {
      count: parseInt(document.getElementById("reset-count").value, 10) || 240,
      city: e.target.value,
    });
    await refreshState(true);
    await runSearch();
  });

  document.querySelectorAll("#privacy-presets .seg-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      document.querySelectorAll("#privacy-presets .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.privacyMode = btn.dataset.mode;
      const preset = PRIVACY_PRESETS[state.privacyMode];
      document.getElementById("q-epsilon").value = preset.epsilon;
      document.getElementById("lbl-eps-val").textContent = String(preset.epsilon);
      document.getElementById("q-decoys").value = preset.decoys;
      document.getElementById("lbl-decoy-val").textContent = String(preset.decoys);
      document.getElementById("privacy-caption").textContent = preset.desc;
      await runSearch();
    });
  });

  document.getElementById("q-epsilon").addEventListener("input", (e) => {
    document.getElementById("lbl-eps-val").textContent = e.target.value;
  });
  document.getElementById("q-decoys").addEventListener("input", (e) => {
    document.getElementById("lbl-decoy-val").textContent = e.target.value;
  });

  document.getElementById("btn-search").onclick = runSearch;
  document.getElementById("btn-trip").onclick = runMultiStopTrip;
  document.getElementById("btn-detail-back").onclick = () => switchSidebarView("search");
  document.getElementById("btn-dir-back").onclick = () => switchSidebarView("search");

  const setMapStyle = (style) => {
    if (!state.map) return;
    Object.values(state.tileLayers).forEach((layer) => state.map.removeLayer(layer));
    state.tileLayers[style].addTo(state.map);
    ["street", "sat", "dark"].forEach((s) =>
      document.getElementById(`btn-style-${s}`).classList.toggle("active", s === (style === "satellite" ? "sat" : style))
    );
  };
  document.getElementById("btn-style-street").onclick = () => setMapStyle("street");
  document.getElementById("btn-style-sat").onclick = () => setMapStyle("satellite");
  document.getElementById("btn-style-dark").onclick = () => setMapStyle("dark");

  document.getElementById("btn-toggle-splits").onclick = (e) => {
    state.showSplits = !state.showSplits;
    e.currentTarget.classList.toggle("active", state.showSplits);
    renderKDSplits();
  };
  document.getElementById("btn-toggle-voronoi").onclick = (e) => {
    state.showVoronoi = !state.showVoronoi;
    e.currentTarget.classList.toggle("active", state.showVoronoi);
    loadVoronoiOverlay();
  };
  document.getElementById("btn-toggle-privacy").onclick = (e) => {
    state.showPrivacyCloud = !state.showPrivacyCloud;
    e.currentTarget.classList.toggle("active", state.showPrivacyCloud);
    renderPrivacyOverlay();
  };
  document.getElementById("btn-toggle-add").onclick = (e) => {
    state.addPinMode = !state.addPinMode;
    e.currentTarget.classList.toggle("active", state.addPinMode);
    showToast(state.addPinMode ? "Click anywhere on the map to insert a new store." : "Add Store mode disabled.");
  };
  document.getElementById("btn-box-scan").onclick = runBoxScan;
  document.getElementById("btn-trace-map").onclick = runTraceAnimation;
  document.getElementById("btn-trace-anim").onclick = runTraceAnimation;
  document.getElementById("btn-close-trace").onclick = () => {
    clearInterval(state.traceTimer);
    state.layers.trace.clearLayers();
    document.getElementById("trace-hud").classList.add("hidden");
  };

  document.getElementById("btn-reset-budget").onclick = async () => {
    const res = await api("/api/privacy/reset", "POST", {});
    updateBudgetBadge(res.privacy_status);
    showToast("Privacy ε budget meter reset.");
  };

  document.getElementById("btn-attack-sim").onclick = async () => {
    const priv = getPrivacyConfig();
    const res = await api("/api/privacy/attack-sim", "POST", {
      lat: state.userLoc.lat,
      lon: state.userLoc.lon,
      epsilon: priv.epsilon,
      decoy_count: Math.max(1, priv.decoy_count),
    });
    const box = document.getElementById("attack-sim-box");
    box.classList.remove("hidden");
    box.innerHTML = `
      <strong>Adversary Reconstruction Audit (${res.trials} trials):</strong><br/>
      Unprotected Error: <strong>0.00 km</strong> (Full GPS Leak)<br/>
      GeoShield Avg Error: <strong>${res.adversary_single_query_err_km} km</strong> &bull;
      k-Anonymity: <strong>${res.k_anonymity_factor}-slot (${res.slot_entropy_bits} bits)</strong>
    `;
  };

  document.getElementById("btn-refresh-tree").onclick = loadTreeInspector;
  document.getElementById("btn-rebalance-tree-tab").onclick = async () => {
    await api("/api/tree/rebalance", "POST", {});
    await refreshState();
    await loadTreeInspector();
    showToast("k-D tree compacted and balanced.");
  };

  document.getElementById("form-add-store").addEventListener("submit", async (e) => {
    e.preventDefault();
    const res = await api("/api/stores", "POST", {
      name: document.getElementById("add-name").value,
      address: document.getElementById("add-addr").value,
      lat: parseFloat(document.getElementById("add-lat").value),
      lon: parseFloat(document.getElementById("add-lon").value),
      rating: parseFloat(document.getElementById("add-rating").value),
      price_tier: parseInt(document.getElementById("add-price").value, 10),
      labels: Array.from(state.addLabels),
      is_open: true,
    });
    showToast(`Added store in ${res.operation.elapsed_ms} ms!`);
    await refreshState();
  });

  document.getElementById("btn-global-seed").onclick = async () => {
    const place = document.getElementById("global-place-input").value.trim();
    if (!place) return;
    const geo = await api(`/api/geocode?q=${encodeURIComponent(place)}`);
    const top = (geo.results || [])[0];
    if (!top) {
      showToast("Place not found. Try another city name.");
      return;
    }
    await api("/api/stores/seed-around", "POST", {
      lat: top.lat,
      lon: top.lon,
      place_name: top.name,
      count: 180,
    });
    await refreshState(true);
    document.querySelector('[data-tab="finder"]').click();
    await runSearch();
    showToast(`Loaded 180 stores around ${top.name}`);
  };

  document.getElementById("btn-reset-dataset").onclick = async () => {
    await api("/api/stores/reset", "POST", {
      count: parseInt(document.getElementById("reset-count").value, 10) || 240,
      city: document.getElementById("city-select").value,
    });
    await refreshState(true);
    await runSearch();
  };

  document.getElementById("btn-rebalance-tree").onclick = async () => {
    await api("/api/tree/rebalance", "POST", {});
    await refreshState();
    showToast("k-D tree compacted.");
  };

  document.getElementById("csv-upload").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const text = await file.text();
    await api("/api/stores/import", "POST", { csv: text });
    await refreshState(true);
    await runSearch();
    showToast("Imported CSV dataset.");
  });

  document.getElementById("dir-filter").addEventListener("input", renderStoreTable);
  document.getElementById("btn-run-bench").onclick = runBenchmark;
  document.getElementById("btn-run-sweep").onclick = runScalingSweep;
  document.getElementById("btn-run-ablation").onclick = runAblationSweeps;
  document.getElementById("btn-export-report").onclick = exportResearchReport;

  document.getElementById("btn-osm-sync").onclick = syncLiveOsmStores;
  document.getElementById("btn-battle-map").onclick = runLiveQueryBattle;
  document.getElementById("btn-live-battle").onclick = runLiveQueryBattle;
  document.getElementById("btn-close-battle").onclick = () => document.getElementById("battle-modal").classList.add("hidden");
  document.getElementById("btn-close-edit").onclick = () => document.getElementById("edit-store-modal").classList.add("hidden");
  document.getElementById("btn-cancel-edit").onclick = () => document.getElementById("edit-store-modal").classList.add("hidden");
  document.getElementById("form-edit-store").addEventListener("submit", submitEditStore);

  document.getElementById("btn-start-tour").onclick = startVivaTour;
  document.getElementById("btn-viva-close").onclick = () => document.getElementById("viva-tour-card").classList.add("hidden");
  document.getElementById("btn-viva-prev").onclick = () => stepVivaTour(-1);
  document.getElementById("btn-viva-next").onclick = () => stepVivaTour(1);
}

/* Full Store Edit Modal */
let editSelectedLabels = new Set();

function openEditStoreModal(st) {
  document.getElementById("edit-id").value = st.store_id;
  document.getElementById("edit-name").value = st.name;
  document.getElementById("edit-addr").value = st.address || "";
  document.getElementById("edit-lat").value = st.lat;
  document.getElementById("edit-lon").value = st.lon;
  document.getElementById("edit-rating").value = st.rating;
  document.getElementById("edit-price").value = String(st.price_tier || 2);
  document.getElementById("edit-hours").value = st.hours || "08:00 AM - 10:30 PM";
  document.getElementById("edit-open").value = st.is_open ? "true" : "false";

  editSelectedLabels = new Set(st.labels || []);
  const box = document.getElementById("edit-label-chips");
  box.innerHTML = "";
  state.labels.forEach((lbl) => {
    const m = LABEL_META[lbl] || { icon: "🏷️", text: lbl };
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "cat-chip" + (editSelectedLabels.has(lbl) ? " selected" : "");
    chip.textContent = `${m.icon} ${m.text}`;
    chip.onclick = () => {
      if (editSelectedLabels.has(lbl)) editSelectedLabels.delete(lbl);
      else editSelectedLabels.add(lbl);
      chip.classList.toggle("selected");
    };
    box.appendChild(chip);
  });

  document.getElementById("edit-store-modal").classList.remove("hidden");
}

async function submitEditStore(e) {
  e.preventDefault();
  const sid = document.getElementById("edit-id").value;
  const payload = {
    name: document.getElementById("edit-name").value,
    address: document.getElementById("edit-addr").value,
    lat: parseFloat(document.getElementById("edit-lat").value),
    lon: parseFloat(document.getElementById("edit-lon").value),
    rating: parseFloat(document.getElementById("edit-rating").value),
    price_tier: parseInt(document.getElementById("edit-price").value, 10),
    hours: document.getElementById("edit-hours").value,
    is_open: document.getElementById("edit-open").value === "true",
    labels: Array.from(editSelectedLabels).length ? Array.from(editSelectedLabels) : ["grocery"],
  };
  const res = await api(`/api/stores/${sid}`, "PUT", payload);
  document.getElementById("edit-store-modal").classList.add("hidden");
  showToast(`Store updated in ${res.operation.elapsed_ms} ms without rebuilding index!`);
  await refreshState();
  await runSearch();
  if (state.activeStore && state.activeStore.store_id === sid) openStoreDetail(res.store);
}

/* Live OpenStreetMap POI Sync */
async function syncLiveOsmStores() {
  showToast("Fetching live real-world POIs from OpenStreetMap...");
  const center = state.map ? state.map.getCenter() : state.userLoc;
  const data = await api("/api/stores/osm-sync", "POST", {
    lat: center.lat,
    lon: center.lng ?? center.lon,
    radius_m: 3500,
    place_name: document.getElementById("quick-search").value.trim() || "Live Map Area",
  });
  await refreshState(false);
  await runSearch();
  showToast(
    data.source === "overpass"
      ? `Synced ${data.store_count} real OpenStreetMap stores into k-D Tree!`
      : data.source === "kept_hyderabad"
      ? "OpenStreetMap Overpass busy — keeping your 240 Hyderabad stores."
      : `Overpass busy — generated ${data.store_count} local stores around map center.`
  );
}

/* Side-by-Side Live Query Battle */
async function runLiveQueryBattle() {
  const modal = document.getElementById("battle-modal");
  const body = document.getElementById("battle-body");
  modal.classList.remove("hidden");
  body.innerHTML = `<p class="muted">Running 512-bit SHE Vo²d-tree vs. Dynamic Bitmask k-D Tree...</p>`;

  const priv = getPrivacyConfig();
  const data = await api("/api/battle", "POST", {
    lat: state.userLoc.lat,
    lon: state.userLoc.lon,
    k: parseInt(document.getElementById("q-k").value, 10),
    labels: Array.from(state.selectedLabels),
    match_mode: document.getElementById("q-match-mode").value,
    epsilon: priv.epsilon,
    decoy_count: Math.max(1, priv.decoy_count),
  });

  const b = data.base_paper;
  const p = data.proposed;
  document.getElementById("battle-subtitle").textContent =
    `Query at (${data.query.lat.toFixed(4)}, ${data.query.lon.toFixed(4)}) • Categories: ${data.query.labels.join(", ")} • Speedup: ${data.speedup_x}x faster`;

  const renderList = (items, isProp) =>
    items
      .map(
        (s, i) => `
      <div class="battle-item">
        <strong>#${i + 1} ${s.name}</strong>
        <div class="muted">${isProp ? `Road: ${s.exact_distance_km} km • Score: ${s.composite_score}%` : `Euclidean: ${s.distance_km} km • Single-criterion`}</div>
      </div>`
      )
      .join("");

  body.innerHTML = `
    <div class="bench-kpis" style="margin-top:0;">
      <div class="kpi-card highlight"><div class="kpi-val">${data.speedup_x}x Faster</div><div class="kpi-lbl">Live Query Speedup</div></div>
      <div class="kpi-card"><div class="kpi-val">${b.she_ciphertext_ops} &rarr; 0</div><div class="kpi-lbl">SHE Ciphertext Ops</div></div>
      <div class="kpi-card"><div class="kpi-val">${p.nodes_pruned_bitmask}</div><div class="kpi-lbl">Bitmask Subtrees Pruned</div></div>
    </div>
    <div class="battle-grid">
      <div class="battle-col base">
        <h3>Base Paper (EPmNN: Vo²d + SHE)</h3>
        <div class="muted">Query Time: <strong>${b.query_ms} ms</strong> &bull; Overlapping Pairs: <strong>${b.overlap_table_entries}</strong></div>
        <div class="battle-list">${renderList(b.results, false)}</div>
      </div>
      <div class="battle-col prop">
        <h3>Proposed: GeoShield Dynamic k-D</h3>
        <div class="muted">Query Time: <strong>${p.query_ms} ms</strong> &bull; Decoy Slots: <strong>${p.decoy_slots}</strong></div>
        <div class="battle-list">${renderList(p.results, true)}</div>
      </div>
    </div>
  `;
}

/* Guided 6-Step Viva Tour */
const VIVA_STEPS = [
  {
    title: "Drawback #1 & #6: Real Map + Dynamic O(log N) Index",
    body: "Unlike the base paper's theoretical offline simulation and static Vo²d-tree, GeoShield runs on a real OpenStreetMap/Satellite map centered on Hyderabad (and works anywhere globally). Click 'Add Store' or edit any store to update the k-D tree in O(log N) with zero full rebuilds.",
    action: () => {
      document.querySelector('[data-tab="finder"]').click();
      if (!state.showSplits) document.getElementById("btn-toggle-splits").click();
    },
  },
  {
    title: "Drawback #2: 64-Bit Subtree Bitmask vs. Overlapping Tables",
    body: "The base paper builds combinatorial O(|L|²) Voronoi overlapping tables. Here, every k-D node stores one 12-bit integer OR-mask of child labels to skip non-matching subtrees in O(1). Watch the SVG k-D Tree Inspector!",
    action: () => {
      document.querySelector('[data-tab="tree"]').click();
    },
  },
  {
    title: "Drawback #3 & #4: Geo-Indistinguishability + Shuffled Decoys",
    body: "Instead of slow 512-bit Homomorphic Encryption (SHE), your GPS is perturbed on-device using Planar Laplace DP and mixed with shuffled decoy slots. Triangle-inequality expansion guarantees 100% Top-k recall!",
    action: () => {
      document.querySelector('[data-tab="finder"]').click();
      if (!state.showPrivacyCloud) document.getElementById("btn-toggle-privacy").click();
    },
  },
  {
    title: "Step-by-Step Animated k-D Pruning Trace",
    body: "Click '⚡ Trace Search' to watch live node visits vs. red O(1) bitmask-pruned bounding boxes directly on the Hyderabad map!",
    action: () => {
      document.querySelector('[data-tab="finder"]').click();
      runTraceAnimation();
    },
  },
  {
    title: "Drawback #5: Real Road Directions & Multi-Stop Errand Route",
    body: "Instead of straight-line Euclidean 1-NN, GeoShield ranks by Road Distance, Rating, Price, and Wait Time—and plans optimal 2-Opt multi-stop routes with turn-by-turn street directions.",
    action: () => {
      document.querySelector('[data-tab="finder"]').click();
      runMultiStopTrip();
    },
  },
  {
    title: "Empirical Research Proof & Scaling Benchmarks",
    body: "Inspect the side-by-side latency speedup, index memory reduction, label-explosion ablation, and ε privacy-utility curves—and export a Markdown report for your viva!",
    action: () => {
      document.querySelector('[data-tab="benchmark"]').click();
    },
  },
];

let vivaIndex = 0;

function startVivaTour() {
  vivaIndex = 0;
  document.getElementById("viva-tour-card").classList.remove("hidden");
  renderVivaStep();
}

function stepVivaTour(delta) {
  vivaIndex = Math.max(0, Math.min(VIVA_STEPS.length - 1, vivaIndex + delta));
  renderVivaStep();
}

function renderVivaStep() {
  const step = VIVA_STEPS[vivaIndex];
  document.getElementById("viva-step-badge").textContent = `Step ${vivaIndex + 1} / ${VIVA_STEPS.length}`;
  document.getElementById("viva-title").textContent = step.title;
  document.getElementById("viva-body").textContent = step.body;
  document.getElementById("btn-viva-prev").disabled = vivaIndex === 0;
  document.getElementById("btn-viva-next").textContent = vivaIndex === VIVA_STEPS.length - 1 ? "Finish ✓" : "Next →";
  if (vivaIndex === VIVA_STEPS.length - 1) {
    document.getElementById("btn-viva-next").onclick = () => document.getElementById("viva-tour-card").classList.add("hidden");
  } else {
    document.getElementById("btn-viva-next").onclick = () => stepVivaTour(1);
  }
  step.action();
}

window.addEventListener("DOMContentLoaded", async () => {
  initTabs();
  initMap();
  bindEvents();
  setupOmniSearch();
  const initial = await api("/api/state");
  if (initial.city !== "hyderabad") {
    await api("/api/stores/reset", "POST", { count: 240, city: "hyderabad" });
    await refreshState(true);
  } else {
    applyStateData(initial, true);
  }
  await runSearch();
  await runBenchmark();
});
