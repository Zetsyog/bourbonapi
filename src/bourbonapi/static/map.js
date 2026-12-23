// SPDX-License-Identifier: AGPL-3.0-or-later
// Map of the circonscriptions on the scrutin pages, colored by how their deputy voted.
(function () {
  "use strict";

  const LABELS = {
    pour: "Pour",
    contre: "Contre",
    abstention: "Abstention",
    non_votant: "Non-votant",
    absent: "Absent",
    vacant: "Siège vacant",
  };
  const INTENDED = { ...LABELS, non_votant_volontaire: "Non-votant volontaire" };
  const CAUSES = {
    PAN: "président de l'Assemblée",
    PSE: "président de séance",
    MG: "membre du Gouvernement",
  };
  const COLOR_VARS = {
    pour: "--pour",
    contre: "--contre",
    abstention: "--abstention",
    non_votant: "--non-votant",
    absent: "--absent",
    vacant: "--vacant",
  };

  const geometries = {};
  function loadGeometry(url) {
    geometries[url] ??= fetch(url).then((r) => {
      if (!r.ok) throw new Error(`${url}: ${r.status}`);
      return r.json();
    });
    return geometries[url];
  }

  function colors() {
    const css = getComputedStyle(document.documentElement);
    const get = (name) => css.getPropertyValue(name).trim();
    const c = { line: get("--bg"), hover: get("--fg"), frame: get("--muted") };
    for (const [pos, name] of Object.entries(COLOR_VARS)) c[pos] = get(name);
    return c;
  }

  function esc(value) {
    return String(value ?? "").replace(
      /[&<>"']/g,
      (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch],
    );
  }

  function place(p) {
    const n = p.number === 1 ? "1<sup>re</sup>" : `${p.number}<sup>e</sup>`;
    return `${esc(p.department)}, ${n} circonscription`;
  }

  function tooltip(p, seat) {
    let html = `<strong>${place(p)}</strong>`;
    if (!seat) return html + `<br><span class="pos pos-vacant">${LABELS.vacant}</span>`;
    const d = seat.deputy;
    html += `<br>${esc(d.first_name)} ${esc(d.last_name)}`;
    if (seat.group) {
      const g = seat.group;
      html += ` <span class="badge" style="--group-color: ${esc(g.color || "#888")}">` +
        `${esc(g.short_name || g.name)}</span>`;
    }
    html += `<br><span class="pos pos-${seat.position}">${LABELS[seat.position]}</span>`;
    if (seat.by_delegation) html += ' <span class="muted">(délégation)</span>';
    if (seat.cause) html += ` <span class="muted">(${esc(CAUSES[seat.cause] || seat.cause)})</span>`;
    if (seat.correction) {
      const intended = INTENDED[seat.correction.intended_position] || "";
      html += `<br><span class="note">souhaitait voter : ${intended.toLowerCase()}</span>`;
    }
    return html;
  }

  function label(latlng, text, className) {
    return L.marker(latlng, {
      icon: L.divIcon({ className, html: `<span>${esc(text)}</span>`, iconSize: [0, 0] }),
      interactive: false,
      keyboard: false,
    });
  }

  function draw(wrap, geo) {
    const el = wrap.querySelector(".vote-map");
    const seats = JSON.parse(wrap.querySelector(".vote-map-seats").textContent);
    const byKey = new Map(seats.map((s) => [s.key, s]));
    const c = colors();
    const full = el.classList.contains("vote-map-full");

    const map = L.map(el, {
      crs: L.CRS.Simple,
      zoomSnap: 0.1,
      attributionControl: false,
      scrollWheelZoom: full,
    });

    const style = (f) => ({
      fillColor: c[byKey.get(f.properties.key)?.position ?? "vacant"],
      fillOpacity: 1,
      color: c.line,
      weight: f.properties.tile ? 1 : 0.6,
    });

    // A circonscription of Paris and its inner suburbs is drawn twice: on the
    // mainland and in the inset. Highlight both copies together.
    const copies = new Map();
    const layer = L.geoJSON(geo, {
      style,
      onEachFeature(f, l) {
        const key = f.properties.key;
        if (!copies.has(key)) copies.set(key, []);
        copies.get(key).push(l);
        const seat = byKey.get(key);
        l.bindTooltip(tooltip(f.properties, seat), {
          sticky: true,
          direction: "top",
          className: "map-tooltip",
        });
        l.on({
          mouseover: () =>
            copies.get(key).forEach((x) => x.setStyle({ color: c.hover, weight: 2 }).bringToFront()),
          mouseout: () => copies.get(key).forEach((x) => layer.resetStyle(x)),
          click: () => {
            if (seat) window.location.href = `/deputes/${encodeURIComponent(seat.deputy.id)}`;
          },
        });
      },
    });

    // The map needs a view before anything is added to it.
    const bounds = layer.getBounds();
    map.fitBounds(bounds, { padding: [8, 8] });
    map.setMinZoom(map.getZoom() - 1);
    map.setMaxZoom(map.getZoom() + 5);
    map.setMaxBounds(bounds.pad(0.25));
    layer.addTo(map);

    for (const { title, box } of geo.layout.frames) {
      const [x0, y0, x1, y1] = box;
      L.rectangle([[y0, x0], [y1, x1]], {
        color: c.frame,
        weight: 1,
        fill: false,
        interactive: false,
      }).addTo(map);
      label([y1, x0], title, "map-label").addTo(map);
    }
    for (const { title, x, y } of geo.layout.titles) {
      label([y, x], title, "map-label map-label-bare").addTo(map);
    }
    for (const f of geo.features) {
      if (!f.properties.tile) continue;
      const [[x0, y0], , [x1, y1]] = f.geometry.coordinates[0];
      const position = byKey.get(f.properties.key)?.position ?? "vacant";
      const light = position === "absent" || position === "vacant";
      const className = `map-tile-label${light ? " map-tile-label-light" : ""}`;
      label([(y0 + y1) / 2, (x0 + x1) / 2], f.properties.tile, className).addTo(map);
    }

    new ResizeObserver(() => map.invalidateSize()).observe(el);
  }

  for (const wrap of document.querySelectorAll(".vote-map-wrap")) {
    const url = wrap.querySelector(".vote-map").dataset.geo;
    loadGeometry(url)
      .then((geo) => draw(wrap, geo))
      .catch((err) => {
        console.error(err);
        wrap.querySelector(".vote-map").textContent = "La carte n'a pas pu être chargée.";
      });
  }
})();
