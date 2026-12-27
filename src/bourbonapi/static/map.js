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

  // A page of the site, also on the static site (bourbonapi build-static).
  function pageUrl(path) {
    return window.Bourbon ? window.Bourbon.url(path) : path;
  }

  // A deputy's page, in the legislature of the current page. The static site has one.
  function deputyUrl(id) {
    const url = `/deputes/${encodeURIComponent(id)}`;
    if (window.Bourbon) return pageUrl(url);
    const legislature = document.body.dataset.legislature;
    return legislature ? `${url}?legislature=${encodeURIComponent(legislature)}` : url;
  }

  // The seats of the page's scrutin: embedded in the page, or on the static site, fetched.
  // The map page of the static site shows the scrutin of its query string, if any.
  function loadSeats() {
    const el = document.querySelector(".vote-map-seats");
    if (!el) return Promise.resolve([]);
    if (!window.Bourbon || !el.dataset.id) return Promise.resolve(JSON.parse(el.textContent));
    const asked = document.querySelector(".map-page") && new URLSearchParams(location.search).get("scrutin");
    return window.Bourbon.scrutins().then(({ byId }) =>
      window.Bourbon.seats(byId.has(asked) ? asked : el.dataset.id),
    );
  }
  const seatsReady = loadSeats();
  seatsReady.catch(() => {});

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
    const html = `<strong>${place(p)}</strong>`;
    if (!seat) return html + `<br><span class="pos pos-vacant">${LABELS.vacant}</span>`;
    return html + "<br>" + describe(seat);
  }

  // The deputy of a seat, their group and how they voted, as HTML.
  function describe(seat) {
    const d = seat.deputy;
    let html = `${esc(d.first_name)} ${esc(d.last_name)}`;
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

  // Draws the map in wrap (a .vote-map-wrap) and returns { update(seats, counts) }.
  function draw(wrap, geo, seats) {
    const el = wrap.querySelector(".vote-map");
    let byKey = new Map();
    const c = colors();
    const full = el.classList.contains("vote-map-full");
    const positionOf = (key) => byKey.get(key)?.position ?? "vacant";

    const map = L.map(el, {
      crs: L.CRS.Simple,
      zoomSnap: 0.1,
      attributionControl: false,
      scrollWheelZoom: full,
    });

    const style = (f) => ({
      fillColor: c[positionOf(f.properties.key)],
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
        l.bindTooltip(() => tooltip(f.properties, byKey.get(key)), {
          sticky: true,
          direction: "top",
          className: "map-tooltip",
        });
        l.on({
          mouseover: () =>
            copies.get(key).forEach((x) => x.setStyle({ color: c.hover, weight: 2 }).bringToFront()),
          mouseout: () => copies.get(key).forEach((x) => layer.resetStyle(x)),
          click: () => {
            const seat = byKey.get(key);
            if (seat) window.location.href = deputyUrl(seat.deputy.id);
          },
        });
      },
    });

    // The map needs a view before anything is added to it.
    const bounds = layer.getBounds();
    map.setMaxBounds(bounds.pad(0.25));
    function fit() {
      map.setMinZoom(-Infinity);
      map.fitBounds(bounds, { padding: [8, 8], animate: false });
      map.setMinZoom(map.getZoom() - 1);
      map.setMaxZoom(map.getZoom() + 5);
    }
    fit();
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
    const tileLabels = [];
    for (const f of geo.features) {
      if (!f.properties.tile) continue;
      const [[x0, y0], , [x1, y1]] = f.geometry.coordinates[0];
      const marker = label([(y0 + y1) / 2, (x0 + x1) / 2], f.properties.tile, "map-tile-label");
      tileLabels.push([f.properties.key, marker.addTo(map)]);
    }

    // Fit the map again when its size changes, until the visitor zooms or pans.
    let moved = false;
    for (const type of ["pointerdown", "wheel", "keydown"]) {
      el.addEventListener(type, () => (moved = true), { passive: true });
    }
    new ResizeObserver(() => {
      map.invalidateSize({ animate: false });
      if (!moved) fit();
    }).observe(el);

    function update(seats, counts) {
      byKey = new Map(seats.map((s) => [s.key, s]));
      layer.setStyle(style);
      for (const [key, marker] of tileLabels) {
        const light = ["absent", "vacant"].includes(positionOf(key));
        marker.getElement()?.classList.toggle("map-tile-label-light", light);
      }
      if (counts) {
        for (const item of wrap.querySelectorAll(".map-legend [data-position]")) {
          const n = counts[item.dataset.position] ?? 0;
          item.hidden = n === 0;
          item.querySelector(".legend-count").textContent = n;
        }
      }
    }

    // The static site leaves the legend counts to the script.
    update(seats, window.Bourbon ? window.Bourbon.seatCounts(seats) : undefined);
    return { update };
  }

  // Each map's instance, as a promise, for other scripts: await wrap.voteMap.
  for (const wrap of document.querySelectorAll(".vote-map-wrap")) {
    const url = wrap.querySelector(".vote-map").dataset.geo;
    wrap.voteMap = Promise.all([loadGeometry(url), seatsReady])
      .then(([geo, seats]) => draw(wrap, geo, seats))
      .catch((err) => {
        console.error(err);
        wrap.querySelector(".vote-map").textContent = "La carte n'a pas pu être chargée.";
        throw err;
      });
    wrap.voteMap.catch(() => {});
  }

  window.VoteMap = { esc, LABELS, place, describe, deputyUrl, pageUrl, seats: seatsReady };
})();
