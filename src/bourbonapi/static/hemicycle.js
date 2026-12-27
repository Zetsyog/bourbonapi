// SPDX-License-Identifier: AGPL-3.0-or-later
// Schematic hemicycle: one dot per deputy, the groups as wedges from left to right.
// The order of the groups comes from the seat numbers of the Assemblée (placeHemicycle),
// which run from the right (1) to the left. Dots are colored by group or by vote.
(function () {
  "use strict";

  const { esc, LABELS, place, describe, deputyUrl, seats: seatsReady } = window.VoteMap;
  const SVG = "http://www.w3.org/2000/svg";
  const INNER = 0.4; // inner radius, the outer one being 1
  const POSITIONS = ["pour", "contre", "abstention", "non_votant", "absent"];
  const NO_GROUP = { id: "", name: "Sans groupe", short_name: "Sans groupe", color: "#888" };

  function median(values) {
    if (!values.length) return -Infinity; // groups without seat numbers go to the right
    const v = [...values].sort((a, b) => a - b);
    const mid = v.length >> 1;
    return v.length % 2 ? v[mid] : (v[mid - 1] + v[mid]) / 2;
  }

  // The groups from left to right, each with its seats in order.
  function arrange(seats) {
    const groups = new Map();
    for (const seat of seats) {
      const group = seat.group || NO_GROUP;
      if (!groups.has(group.id)) groups.set(group.id, { group, seats: [] });
      groups.get(group.id).seats.push(seat);
    }
    const blocks = [...groups.values()];
    for (const b of blocks) {
      b.median = median(b.seats.map((s) => s.hemicycle_seat).filter((n) => n != null));
      b.seats.sort(
        (x, y) =>
          (y.hemicycle_seat ?? -1) - (x.hemicycle_seat ?? -1) ||
          x.deputy.last_name.localeCompare(y.deputy.last_name, "fr"),
      );
    }
    blocks.sort((a, b) => b.median - a.median || a.group.name.localeCompare(b.group.name, "fr"));
    return blocks;
  }

  // n positions in a half-circle of rows, sorted from left to right, and the dot radius.
  function layout(n) {
    let rows = 1;
    let spacing, radii;
    for (; ; rows++) {
      spacing = (1 - INNER) / rows;
      radii = Array.from({ length: rows }, (_, i) => INNER + spacing * (i + 0.5));
      const capacity = radii.reduce((sum, r) => sum + Math.floor((Math.PI * r) / spacing) + 1, 0);
      if (capacity >= n) break;
    }
    // Seats per row in proportion to its radius (largest remainder).
    const total = radii.reduce((a, b) => a + b, 0);
    const exact = radii.map((r) => (n * r) / total);
    const counts = exact.map(Math.floor);
    const order = exact.map((x, i) => [x - counts[i], i]).sort((a, b) => b[0] - a[0]);
    const left = n - counts.reduce((a, b) => a + b, 0);
    for (let k = 0; k < left; k++) counts[order[k][1]]++;

    const points = [];
    radii.forEach((r, i) => {
      const m = counts[i];
      for (let j = 0; j < m; j++) {
        const angle = m === 1 ? Math.PI / 2 : Math.PI * (1 - j / (m - 1));
        points.push({ angle, r, x: r * Math.cos(angle), y: -r * Math.sin(angle) });
      }
    });
    points.sort((a, b) => b.angle - a.angle || a.r - b.r);
    return { points, dot: spacing * 0.4 };
  }

  function legendItem(swatch, label, count) {
    return `<li><span class="swatch" style="background: ${esc(swatch)}"></span>` +
      ` ${label} <span class="muted legend-count">${count}</span></li>`;
  }

  function draw(wrap) {
    const box = wrap.querySelector(".hemicycle");
    const groupLegend = wrap.querySelector(".hemicycle-legend-group");
    const voteLegend = wrap.querySelector(".hemicycle-legend-vote");
    const tip = document.createElement("div");
    tip.className = "hemicycle-tooltip";
    tip.hidden = true;
    wrap.append(tip);

    const svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("viewBox", "-1.03 -1.03 2.06 1.06");
    svg.setAttribute("role", "img");
    box.append(svg);
    let bySeat = new Map();

    function update(seats) {
      const blocks = arrange(seats);
      const ordered = blocks.flatMap((b) => b.seats);
      const { points, dot } = layout(ordered.length);
      bySeat = new Map();
      const parts = ordered.map((seat, i) => {
        const p = points[i];
        const id = String(i);
        bySeat.set(id, seat);
        const color = seat.group?.color || NO_GROUP.color;
        return (
          `<a href="${deputyUrl(seat.deputy.id)}" tabindex="-1" data-seat="${id}">` +
          `<circle cx="${p.x.toFixed(4)}" cy="${p.y.toFixed(4)}" r="${dot.toFixed(4)}" ` +
          `class="seat seat-${seat.position}" style="--group-color: ${esc(color)}"/></a>`
        );
      });
      svg.innerHTML = parts.join("");

      const summary = blocks.map((b) => `${b.group.short_name || b.group.name} ${b.seats.length}`);
      svg.setAttribute("aria-label", `Hémicycle, de la gauche vers la droite : ${summary.join(", ")}`);

      groupLegend.innerHTML = blocks
        .map((b) => legendItem(b.group.color || NO_GROUP.color, esc(b.group.short_name || b.group.name), b.seats.length))
        .join("");
      const counts = Object.fromEntries(POSITIONS.map((p) => [p, 0]));
      for (const seat of seats) counts[seat.position]++;
      voteLegend.innerHTML = POSITIONS.filter((p) => counts[p])
        .map((p) =>
          `<li><span class="swatch swatch-${p}"></span> ${LABELS[p]} ` +
          `<span class="muted legend-count">${counts[p]}</span></li>`)
        .join("");
    }

    function show(event) {
      const a = event.target.closest?.("a[data-seat]");
      const seat = a && bySeat.get(a.dataset.seat);
      if (!seat) {
        tip.hidden = true;
        return;
      }
      tip.innerHTML =
        `<strong>${place({ department: seat.department, number: seat.constituency })}</strong>` +
        `<br>${describe(seat)}`;
      tip.hidden = false;
      const dot = a.firstElementChild.getBoundingClientRect();
      const frame = wrap.getBoundingClientRect();
      const left = dot.left + dot.width / 2 - frame.left;
      const max = frame.width - tip.offsetWidth / 2;
      tip.style.left = `${Math.max(tip.offsetWidth / 2, Math.min(max, left))}px`;
      tip.style.top = `${dot.top - frame.top}px`;
    }
    svg.addEventListener("pointerover", show);
    svg.addEventListener("pointerleave", () => (tip.hidden = true));

    for (const input of wrap.querySelectorAll('input[name="hemicycle-mode"]')) {
      input.addEventListener("change", () => (wrap.dataset.mode = input.value));
      if (input.checked) wrap.dataset.mode = input.value;
    }

    return { update };
  }

  // Each hemicycle's instance, for other scripts: wrap.hemicycle.update(seats).
  for (const wrap of document.querySelectorAll(".hemicycle-wrap")) {
    const fail = (err) => {
      console.error(err);
      wrap.querySelector(".hemicycle").textContent = "L'hémicycle n'a pas pu être dessiné.";
    };
    try {
      const hemicycle = draw(wrap);
      wrap.hemicycle = hemicycle;
      // Unless another script showed other seats in the meantime.
      let shown = false;
      const update = hemicycle.update;
      hemicycle.update = (seats) => {
        shown = true;
        update(seats);
      };
      seatsReady.then((seats) => shown || update(seats)).catch(fail);
    } catch (err) {
      fail(err);
    }
  }
})();
