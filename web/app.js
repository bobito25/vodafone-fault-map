const map = L.map("map", { zoomControl: true });
map.setView([48.1663, 11.5860], 16);

L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 20,
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
}).addTo(map);

const markerLayer = L.layerGroup().addTo(map);
let knownVersion = "";
let selectedAddressId = "";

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

function rebuildMap(items) {
  markerLayer.clearLayers();

  const points = [];
  for (const item of items) {
    if (!Number.isFinite(item.lat) || !Number.isFinite(item.lon)) continue;
    points.push([item.lat, item.lon]);

    const marker = L.circleMarker([item.lat, item.lon], {
      radius: 6,
      stroke: true,
      weight: 1,
      color: "#0a1f19",
      fillColor: colorForFaultCount(item.faultCount || 0),
      fillOpacity: 0.9,
    });

    marker.bindTooltip(item.label || "Address", { direction: "top" });
    marker.on("click", () => {
      selectedAddressId = item.addressId || "";
      renderDetails(item);
    });
    marker.addTo(markerLayer);
  }

  if (points.length > 0) {
    const bounds = L.latLngBounds(points);
    map.fitBounds(bounds.pad(0.12), { animate: false, maxZoom: 18 });
  }
}

async function fetchData() {
  const status = document.getElementById("status");
  try {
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
      rebuildMap(items);
      if (selectedAddressId) {
        renderDetails(items.find((x) => x.addressId === selectedAddressId) || null);
      }
      status.textContent = `Updated ${new Date().toLocaleTimeString()}`;
    } else {
      status.textContent = `Watching for changes · ${new Date().toLocaleTimeString()}`;
    }
  } catch (error) {
    status.textContent = `Data fetch failed: ${error.message}`;
  }
}

fetchData();
setInterval(fetchData, 4000);
