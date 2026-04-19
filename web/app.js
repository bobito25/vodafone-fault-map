const map = L.map("map", { zoomControl: true });
map.setView([48.1663, 11.5860], 16);

L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 20,
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
}).addTo(map);

const markerLayer = L.layerGroup().addTo(map);
const buildingLayer = L.geoJSON(null, {
  style: (feature) => {
    const count = feature?.properties?.faultCount || 0;
    return {
      color: "#1c2b26",
      weight: 1,
      fillColor: colorForFaultCount(count),
      fillOpacity: 0.72,
    };
  },
  onEachFeature: (feature, layer) => {
    const addresses = Array.isArray(feature?.properties?.addresses) ? feature.properties.addresses : [];
    if (addresses.length === 0) return;

    layer.on("click", () => {
      const preferred = addresses.find((x) => (x.faultCount || 0) > 0) || addresses[0];
      selectedAddressId = preferred?.addressId || "";
      if (addresses.length === 1) {
        renderDetails(preferred);
      } else {
        renderBuildingDetails(addresses);
      }
    });

    const faultCount = feature?.properties?.faultCount || 0;
    const label = addresses.length === 1 ? addresses[0].label : `${addresses.length} addresses`;
    layer.bindTooltip(`${label} - ${faultCount} fault(s)`, { direction: "top" });
  },
}).addTo(map);
let knownVersion = "";
let selectedAddressId = "";
let latestRebuildToken = 0;
let lastHealthSummary = "Updater: pending";
let lastHealthState = "pending";

const OVERPASS_URL = "https://overpass-api.de/api/interpreter";

function formatIsoTimestamp(value) {
  if (!value) return "n/a";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleTimeString();
}

function composeStatusLine(prefix) {
  return `${prefix} | ${lastHealthSummary}`;
}

function renderUpdaterBadge() {
  const host = document.getElementById("updater-health");
  if (!host) return;

  host.classList.remove("ok", "error", "pending");
  host.classList.add(lastHealthState);

  if (lastHealthState === "ok") {
    host.textContent = "Updater OK";
    return;
  }
  if (lastHealthState === "error") {
    host.textContent = "Updater Error";
    return;
  }
  host.textContent = "Updater Pending";
}

async function refreshHealthSummary() {
  try {
    const response = await fetch("/api/health", { cache: "no-store" });
    if (!response.ok) {
      lastHealthSummary = `Updater health unavailable (HTTP ${response.status})`;
      lastHealthState = "error";
      renderUpdaterBadge();
      return;
    }

    const payload = await response.json();
    const updater = payload?.updater || {};
    if (updater.ok === true) {
      const at = formatIsoTimestamp(updater.finishedAt || updater.startedAt);
      const duration = Number.isFinite(updater.durationSeconds) ? `${updater.durationSeconds}s` : "n/a";
      lastHealthSummary = `Updater OK at ${at} (${duration})`;
      lastHealthState = "ok";
      renderUpdaterBadge();
      return;
    }
    if (updater.ok === false) {
      const at = formatIsoTimestamp(updater.finishedAt || updater.startedAt);
      const code = updater.exitCode ?? "?";
      lastHealthSummary = `Updater failed at ${at} (exit ${code})`;
      lastHealthState = "error";
      renderUpdaterBadge();
      return;
    }
    lastHealthSummary = updater.message || "Updater: waiting for first run";
    lastHealthState = "pending";
    renderUpdaterBadge();
  } catch (error) {
    lastHealthSummary = `Updater health error: ${error.message}`;
    lastHealthState = "error";
    renderUpdaterBadge();
  }
}

function colorForFaultCount(count) {
  if (count <= 0) return "#2f875f";
  if (count === 1) return "#c98e2e";
  return "#b03a2e";
}

function badgeClass(count) {
  if (count <= 0) return "ok";
  if (count === 1) return "warn";
  return "danger";
}

function updateStats(stats) {
  const host = document.getElementById("stats");
  host.innerHTML = "";

  const definitions = [
    ["Total mapped", stats.total ?? 0],
    ["With faults", stats.withFault ?? 0],
    ["No faults", stats.withoutFault ?? 0],
    ["Unmapped", stats.unmapped ?? 0],
  ];

  for (const [label, value] of definitions) {
    const card = document.createElement("div");
    card.className = "stat";
    card.innerHTML = `<div class="label">${label}</div><div class="value">${value}</div>`;
    host.appendChild(card);
  }
}

function renderDetails(item) {
  const panel = document.getElementById("details");
  if (!item) {
    panel.innerHTML = `
      <h2>Address Details</h2>
      <div class="hint">Click a marker to inspect fault information.</div>
    `;
    return;
  }

  const faults = item.faults || [];
  const faultHtml = faults.length
    ? faults
        .map(
          (fault) => `
            <article class="fault-item">
              <h3>${fault.faultId || "Fault"}</h3>
              <p><strong>Category:</strong> ${fault.category || "-"}</p>
              <p><strong>Service:</strong> ${fault.serviceType || "-"}</p>
              <p><strong>Affected:</strong> ${fault.affectedServices || "-"}</p>
              ${fault.description ? `<p>${fault.description}</p>` : ""}
              ${fault.text ? `<p>${fault.text}</p>` : ""}
            </article>
          `
        )
        .join("")
    : `<div class="hint">No known faults for this address.</div>`;

  panel.innerHTML = `
    <h2>Address Details</h2>
    <div class="address-title">${item.label}</div>
    <div class="badge ${badgeClass(item.faultCount)}">${item.faultCount} fault(s)</div>
    <div class="fault-list">${faultHtml}</div>
  `;
}

function renderBuildingDetails(addresses) {
  const panel = document.getElementById("details");
  const ranked = [...addresses].sort((a, b) => (b.faultCount || 0) - (a.faultCount || 0));
  const faultTotal = ranked.reduce((sum, item) => sum + (item.faultCount || 0), 0);
  const entries = ranked
    .map(
      (item) => `
        <article class="fault-item building-address-item">
          <h3>${item.label || "Address"}</h3>
          <p><strong>Faults:</strong> ${item.faultCount || 0}</p>
        </article>
      `
    )
    .join("");

  panel.innerHTML = `
    <h2>Building Details</h2>
    <div class="address-title">${ranked.length} mapped addresses in this building</div>
    <div class="badge ${badgeClass(faultTotal)}">${faultTotal} total fault(s)</div>
    <div class="fault-list">${entries}</div>
  `;
}

function buildOverpassQuery(bounds) {
  const south = bounds.getSouth().toFixed(6);
  const west = bounds.getWest().toFixed(6);
  const north = bounds.getNorth().toFixed(6);
  const east = bounds.getEast().toFixed(6);
  return `[out:json][timeout:20];(way["building"](${south},${west},${north},${east});relation["building"](${south},${west},${north},${east}););out geom;`;
}

function ringFromGeometry(geometry) {
  if (!Array.isArray(geometry) || geometry.length < 3) return null;
  const ring = geometry
    .map((point) => {
      if (!point || !Number.isFinite(point.lat) || !Number.isFinite(point.lon)) return null;
      return [point.lon, point.lat];
    })
    .filter(Boolean);

  if (ring.length < 3) return null;
  const first = ring[0];
  const last = ring[ring.length - 1];
  if (first[0] !== last[0] || first[1] !== last[1]) {
    ring.push([first[0], first[1]]);
  }
  return ring;
}

function buildingFeaturesFromOverpass(elements) {
  const features = [];
  for (const element of elements || []) {
    if (element?.type === "way") {
      const ring = ringFromGeometry(element.geometry);
      if (!ring) continue;
      features.push({
        type: "Feature",
        geometry: { type: "Polygon", coordinates: [ring] },
        properties: { osmType: "way", osmId: element.id, addresses: [], faultCount: 0 },
      });
    }

    if (element?.type === "relation" && Array.isArray(element.members)) {
      const outers = element.members
        .filter((member) => member?.role === "outer")
        .map((member) => ringFromGeometry(member.geometry))
        .filter(Boolean);
      if (outers.length === 0) continue;

      const inners = element.members
        .filter((member) => member?.role === "inner")
        .map((member) => ringFromGeometry(member.geometry))
        .filter(Boolean);

      const coordinates = [...outers, ...inners];
      features.push({
        type: "Feature",
        geometry: { type: "Polygon", coordinates },
        properties: { osmType: "relation", osmId: element.id, addresses: [], faultCount: 0 },
      });
    }
  }
  return features;
}

function pointInRing(point, ring) {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const xi = ring[i][0];
    const yi = ring[i][1];
    const xj = ring[j][0];
    const yj = ring[j][1];
    const intersects = yi > point[1] !== yj > point[1] && point[0] < ((xj - xi) * (point[1] - yi)) / ((yj - yi) || 1e-12) + xi;
    if (intersects) inside = !inside;
  }
  return inside;
}

function pointInPolygon(point, coordinates) {
  if (!Array.isArray(coordinates) || coordinates.length === 0) return false;
  if (!pointInRing(point, coordinates[0])) return false;
  for (let i = 1; i < coordinates.length; i += 1) {
    if (pointInRing(point, coordinates[i])) return false;
  }
  return true;
}

function featureBounds(coordinates) {
  let minLon = Infinity;
  let minLat = Infinity;
  let maxLon = -Infinity;
  let maxLat = -Infinity;

  for (const ring of coordinates || []) {
    for (const [lon, lat] of ring || []) {
      if (lon < minLon) minLon = lon;
      if (lon > maxLon) maxLon = lon;
      if (lat < minLat) minLat = lat;
      if (lat > maxLat) maxLat = lat;
    }
  }

  return { minLon, minLat, maxLon, maxLat };
}

function pointInBox(point, box) {
  return point[0] >= box.minLon && point[0] <= box.maxLon && point[1] >= box.minLat && point[1] <= box.maxLat;
}

async function fetchBuildingFeatures(bounds) {
  const query = buildOverpassQuery(bounds);
  const response = await fetch(OVERPASS_URL, {
    method: "POST",
    headers: { "Content-Type": "text/plain;charset=UTF-8" },
    body: query,
  });

  if (!response.ok) {
    throw new Error(`Building lookup failed: HTTP ${response.status}`);
  }

  const payload = await response.json();
  return buildingFeaturesFromOverpass(payload.elements);
}

function assignAddressesToBuildings(items, features) {
  const enriched = features.map((feature) => {
    const coordinates = feature?.geometry?.coordinates;
    return {
      ...feature,
      _bounds: featureBounds(coordinates),
      properties: {
        ...feature.properties,
        addresses: [],
        faultCount: 0,
      },
    };
  });

  const fallbackItems = [];
  for (const item of items) {
    const point = [item.lon, item.lat];
    let match = null;

    for (const feature of enriched) {
      if (!pointInBox(point, feature._bounds)) continue;
      if (pointInPolygon(point, feature.geometry.coordinates)) {
        match = feature;
        break;
      }
    }

    if (match) {
      match.properties.addresses.push(item);
      match.properties.faultCount = Math.max(match.properties.faultCount, item.faultCount || 0);
    } else {
      fallbackItems.push(item);
    }
  }

  return {
    features: enriched
      .filter((feature) => feature.properties.addresses.length > 0)
      .map((feature) => {
        const { _bounds, ...clean } = feature;
        return clean;
      }),
    fallbackItems,
  };
}

async function rebuildMap(items) {
  const rebuildToken = Date.now();
  latestRebuildToken = rebuildToken;

  markerLayer.clearLayers();
  buildingLayer.clearLayers();

  const points = [];
  for (const item of items) {
    if (!Number.isFinite(item.lat) || !Number.isFinite(item.lon)) continue;
    points.push([item.lat, item.lon]);
  }

  if (points.length === 0) return;

  const bounds = L.latLngBounds(points).pad(0.18);
  map.fitBounds(bounds, { animate: false, maxZoom: 18 });

  const status = document.getElementById("status");
  let fallbackItems = items;

  try {
    status.textContent = "Loading building footprints...";
    const features = await fetchBuildingFeatures(bounds);
    if (latestRebuildToken !== rebuildToken) return;

    const assigned = assignAddressesToBuildings(items, features);
    buildingLayer.addData({ type: "FeatureCollection", features: assigned.features });
    fallbackItems = assigned.fallbackItems;
  } catch (_error) {
    fallbackItems = items;
  }

  if (latestRebuildToken !== rebuildToken) return;

  for (const item of fallbackItems) {
    const marker = L.circleMarker([item.lat, item.lon], {
      radius: 5,
      stroke: true,
      weight: 1,
      color: "#1c2b26",
      fillColor: colorForFaultCount(item.faultCount || 0),
      fillOpacity: 0.88,
    });

    marker.bindTooltip(`${item.label || "Address"} (no building match)`, { direction: "top" });
    marker.on("click", () => {
      selectedAddressId = item.addressId || "";
      renderDetails(item);
    });
    marker.addTo(markerLayer);
  }

}

async function fetchData() {
  const status = document.getElementById("status");
  try {
    await refreshHealthSummary();
    const response = await fetch("/api/data", { cache: "no-store" });
    if (!response.ok) {
      throw new Error(`HTTP ${response.status}`);
    }

    const payload = await response.json();
    const items = Array.isArray(payload.items) ? payload.items : [];
    const version = payload.version || "";

    const previousVersion = knownVersion;
    knownVersion = version;

    updateStats(payload.stats || {});

    if (version !== previousVersion) {
      await rebuildMap(items);
      if (selectedAddressId) {
        renderDetails(items.find((x) => x.addressId === selectedAddressId) || null);
      }
      status.textContent = composeStatusLine(`Updated ${new Date().toLocaleTimeString()}`);
    } else {
      status.textContent = composeStatusLine(`Watching for changes ${new Date().toLocaleTimeString()}`);
    }
  } catch (error) {
    status.textContent = `Data fetch failed: ${error.message}`;
  }
}

fetchData();
setInterval(fetchData, 4000);
