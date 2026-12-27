// SPDX-License-Identifier: AGPL-3.0-or-later
// The static version of the site (bourbonapi build-static): no server, so the lists
// that the server filters and pages are built here, from the JSON files in data/
// (see static_site.py for their format). Search, filters and pagination read the
// query string, as the server does: the host serves the same page whatever it is.
(function () {
  "use strict";

  const body = document.body;
  const base = body.dataset.base || "/";
  const PAGE_SIZE = 50; // web.PAGE_SIZE
  const SEATS = 577;

  // Short codes of the data files (static_site.POSITIONS).
  const POSITIONS = {
    p: "pour",
    c: "contre",
    a: "abstention",
    n: "non_votant",
    v: "non_votant_volontaire",
    x: "absent",
  };
  const POSITION_LABELS = {
    pour: "Pour",
    contre: "Contre",
    abstention: "Abstention",
    non_votant: "Non-votant",
    non_votant_volontaire: "Non-votant volontaire",
  };
  const CAUSE_LABELS = {
    PAN: "président de l'Assemblée",
    PSE: "président de séance",
    MG: "membre du Gouvernement",
  };
  const TYPE_LABELS = { SPO: "Scrutin ordinaire", SPS: "Scrutin solennel", MOC: "Motion de censure" };
  const MAP_LEGEND = ["pour", "contre", "abstention", "non_votant", "absent", "vacant"];
  const MONTHS = [
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
  ];

  // A page of the site: "/scrutins/X?q=y" -> "<base>scrutins/X/?q=y" (web.static_url).
  function url(path) {
    const [p, query] = path.split(/\?(.*)/s);
    let rel = p.replace(/^\/+|\/+$/g, "");
    if (rel && !rel.split("/").pop().includes(".")) rel += "/";
    return base + rel + (query !== undefined ? `?${query}` : "");
  }

  // Formatting, as the filters and macros of the templates.
  function esc(value) {
    return String(value ?? "").replace(
      /[&<>"']/g,
      (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch],
    );
  }
  // Jinja's capitalize: the first letter in upper case, the others in lower case.
  function capitalize(text) {
    const t = String(text ?? "");
    return t.charAt(0).toUpperCase() + t.slice(1).toLowerCase();
  }
  function dateFr(iso) {
    if (!iso) return "";
    const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
    return `${d} ${MONTHS[m - 1]} ${y}`;
  }
  function plural(n, word) {
    return `${n} ${word}${n === 1 ? "" : "s"}`;
  }
  // Lower case, without accents: what the search compares.
  function fold(text) {
    return String(text ?? "").normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
  }

  function groupBadge(g) {
    if (!g) return "";
    const attrs = `class="badge" title="${esc(g.name)}" style="--group-color: ${esc(g.color || "#888")}"`;
    const label = esc(g.short_name || g.name);
    return g.published
      ? `<a ${attrs} href="${esc(url(`/groupes/${g.id}`))}">${label}</a>`
      : `<span ${attrs}>${label}</span>`;
  }
  function position(p) {
    return `<span class="pos pos-${esc(p)}">${esc(POSITION_LABELS[p] || p || "")}</span>`;
  }
  function result(r) {
    return `<span class="result result-${r === "adopté" ? "yes" : "no"}">${esc(capitalize(r))}</span>`;
  }
  function correction(c) {
    if (!c) return "";
    const kind = c.kind === "dysfonctionnement" ? "Dysfonctionnement signalé" : "Mise au point";
    const intended = (POSITION_LABELS[c.intended_position] || c.intended_position || "").toLowerCase();
    return `<span class="note" title="${esc(kind)} : le résultat officiel n'est pas modifié">` +
      `souhaitait voter : ${esc(intended)}</span>`;
  }
  function bar(pour, contre, abstention) {
    const total = (pour || 0) + (contre || 0) + (abstention || 0);
    if (!total) return "";
    const width = (n) => (100 * (n || 0)) / total;
    return (
      `<div class="bar" role="img" aria-label="${pour} pour, ${contre} contre, ${abstention} abstentions">` +
      `<span class="bar-pour" style="width: ${width(pour)}%"></span>` +
      `<span class="bar-contre" style="width: ${width(contre)}%"></span>` +
      `<span class="bar-abstention" style="width: ${width(abstention)}%"></span></div>`
    );
  }
  function scrutinRow(s) {
    return (
      `<li class="scrutin-row"><div class="scrutin-meta">` +
      `<span>${dateFr(s.date)}</span><span>n° ${s.number}</span>` +
      (s.type_code !== "SPO" ? `<span class="tag">${esc(TYPE_LABELS[s.type_code] || s.type_code)}</span>` : "") +
      `${result(s.result)}</div>` +
      `<a class="scrutin-title" href="${esc(url(`/scrutins/${s.id}`))}">${esc(capitalize(s.title))}</a>` +
      `<div class="scrutin-counts">${bar(s.pour, s.contre, s.abstentions)}` +
      `<small>${s.pour} pour · ${s.contre} contre · ${s.abstentions} abstentions</small></div></li>`
    );
  }
  function deputyName(d) {
    return `<a href="${esc(url(`/deputes/${d.id}`))}">${esc(d.first_name)} ${esc(d.last_name)}</a>`;
  }

  // The page of rows asked for in the query string, and its links (web.pages).
  function paginate(rows, params) {
    const total = rows.length;
    const last = Math.max(1, Math.ceil(total / PAGE_SIZE));
    const page = Math.max(1, parseInt(params.get("page"), 10) || 1);
    const kept = new URLSearchParams();
    for (const [k, v] of params) if (k !== "page" && v) kept.append(k, v);
    const link = (n) => {
      const q = new URLSearchParams(kept);
      q.set("page", n);
      return `?${q}`;
    };
    let nav = "";
    if (last > 1) {
      nav =
        `<nav class="pagination">` +
        (page > 1 ? `<a href="${esc(link(page - 1))}">← Précédent</a>` : "") +
        `<span>Page ${page} / ${last}</span>` +
        (page < last ? `<a href="${esc(link(page + 1))}">Suivant →</a>` : "") +
        `</nav>`;
    }
    return { rows: rows.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE), total, nav };
  }

  // Data files, each fetched once.
  const files = new Map();
  function load(name) {
    if (!files.has(name)) {
      files.set(
        name,
        fetch(`${base}data/${name}`).then((r) => {
          if (!r.ok) throw new Error(`data/${name}: ${r.status}`);
          return r.json();
        }),
      );
    }
    return files.get(name);
  }

  let peoplePromise;
  function people() {
    peoplePromise ??= load("people.json").then((raw) => {
      const groups = raw.groups.map(([id, name, short_name, color, published]) => ({
        id, name, short_name, color, published: !!published,
      }));
      const deputies = raw.deputies.map(
        ([id, first_name, last_name, civility, group, department, constituency, active], order) => ({
          id, first_name, last_name, civility, order,
          group: group == null ? null : groups[group],
          department, constituency, active: !!active,
        }),
      );
      return { groups, deputies, departments: raw.departments, dossiers: raw.dossiers };
    });
    return peoplePromise;
  }

  let indexPromise;
  function scrutins() {
    indexPromise ??= Promise.all([load("scrutins.json"), people()]).then(([raw, p]) => {
      const list = raw.scrutins.map(
        ([id, number, date, type_code, result, title, pour, contre, abstentions, dossier_id]) => ({
          id, number, date, type_code, result, title, pour, contre, abstentions, dossier_id,
          legislature: raw.legislature,
          dossier_title: dossier_id ? p.dossiers[dossier_id] : null,
          search: fold(title),
        }),
      );
      return { list, byId: new Map(list.map((s) => [s.id, s])) };
    });
    return indexPromise;
  }

  // An optional correction of a row: [intended_position, kind].
  const correctionOf = (c) => (c ? { intended_position: c[0], kind: c[1] } : null);

  // The seats of a scrutin, as queries.scrutin_seats returns them, and its votes.
  const scrutinFiles = new Map();
  function scrutinData(id) {
    if (!scrutinFiles.has(id)) {
      scrutinFiles.set(
        id,
        Promise.all([load(`scrutins/${encodeURIComponent(id)}.json`), people()]).then(([raw, p]) => {
          const deputy = (i) => {
            const d = p.deputies[i];
            return { id: d.id, civility: d.civility, first_name: d.first_name, last_name: d.last_name };
          };
          const seats = raw.seats.map(([key, hemicycle_seat, d, g, pos, deleg, cause, corr]) => {
            const cut = key.lastIndexOf("-");
            const department_code = key.slice(0, cut);
            return {
              key,
              department: p.departments[department_code] ?? department_code,
              department_code,
              constituency: Number(key.slice(cut + 1)),
              hemicycle_seat,
              deputy: deputy(d),
              group: g == null ? null : p.groups[g],
              position: POSITIONS[pos],
              by_delegation: !!deleg,
              cause: cause ?? null,
              correction: correctionOf(corr),
              order: p.deputies[d].order,
            };
          });
          // The votes: the seats of those who voted, and anyone who voted without a seat.
          const votes = seats
            .filter((s) => s.position !== "absent")
            .concat(
              (raw.extra || []).map(([d, g, pos, deleg, cause, corr]) => ({
                deputy: deputy(d),
                group: g == null ? null : p.groups[g],
                position: POSITIONS[pos],
                by_delegation: !!deleg,
                cause: cause ?? null,
                correction: correctionOf(corr),
                order: p.deputies[d].order,
              })),
            )
            .sort((a, b) => a.order - b.order);
          return { seats, votes };
        }),
      );
    }
    return scrutinFiles.get(id);
  }

  // The counts of the map legend (web.map_context).
  function seatCounts(seats) {
    const counts = Object.fromEntries(MAP_LEGEND.map((k) => [k, 0]));
    for (const s of seats) if (s.position in counts) counts[s.position]++;
    counts.vacant = SEATS - seats.length;
    return counts;
  }

  // Scrutins that match filters {q, type, result, date_from, date_to, dossier}, newest first.
  async function filterScrutins(f) {
    const { list } = await scrutins();
    const words = fold(f.q || "").split(/\s+/).filter(Boolean);
    return list.filter(
      (s) =>
        (!f.type || s.type_code === f.type) &&
        (!f.result || s.result === f.result) &&
        (!f.date_from || s.date >= f.date_from) &&
        (!f.date_to || s.date <= f.date_to) &&
        (!f.dossier || s.dossier_id === f.dossier) &&
        words.every((w) => s.search.includes(w)),
    );
  }

  // What the map page shows for a scrutin (web.vote_map_data).
  async function mapData(id, filters) {
    const { list, byId } = await scrutins();
    const s = byId.get(id) || list[0];
    const { seats } = await scrutinData(s.id);
    // Previous: the closest older scrutin that matches; next: the closest newer one.
    const after = (a, b) => a.date > b.date || (a.date === b.date && a.number > b.number);
    const matching = await filterScrutins(filters);
    const prev = matching.find((x) => after(s, x));
    const next = matching.findLast((x) => after(x, s));
    return {
      scrutin: { ...s, date_fr: dateFr(s.date), type_label: TYPE_LABELS[s.type_code] || s.type_code },
      seats,
      counts: seatCounts(seats),
      prev: prev ? prev.id : null,
      next: next ? next.id : null,
    };
  }

  // Put the values of the query string back in a filter form, as the server does.
  function fillForm(form, params) {
    if (!form) return;
    for (const el of form.elements) {
      if (!el.name) continue;
      const value = params.get(el.name);
      if (el.type === "checkbox") el.checked = value === el.value;
      else if (value !== null) el.value = value;
    }
  }

  // The lists of the pages.
  const renderers = {
    async scrutins(el, params) {
      const dossier = params.get("dossier") || "";
      const input = document.querySelector('form.filters input[name="dossier"]');
      if (input && dossier) {
        input.disabled = false;
        input.value = dossier;
      }
      const rows = await filterScrutins(Object.fromEntries(params));
      const { dossiers } = await people();
      const line = document.querySelector(".static-dossier");
      if (line && dossier) {
        line.querySelector("strong").textContent = dossiers[dossier] || dossier;
        line.hidden = false;
      }
      const page = paginate(rows, params);
      el.innerHTML =
        `<p class="count">${plural(page.total, "scrutin")} · ${esc(body.dataset.legislature)}<sup>e</sup> législature</p>` +
        `<ul class="scrutin-list">${page.rows.map(scrutinRow).join("")}</ul>${page.nav}`;
    },

    async deputies(el, params) {
      const { deputies } = await people();
      const current = el.dataset.current === "1";
      const q = fold(params.get("q") || "");
      const group = params.get("group") || "";
      const all = params.get("all") === "true";
      const rows = deputies.filter(
        (d) =>
          (!q || fold(`${d.first_name} ${d.last_name} ${d.first_name} ${d.department || ""}`).includes(q)) &&
          (!group || d.group?.id === group) &&
          (!current || all || d.active),
      );
      const page = paginate(rows, params);
      const tr = (d) =>
        `<tr><td>${deputyName(d)}${current && !d.active ? ' <span class="muted">(ancien)</span>' : ""}</td>` +
        `<td>${groupBadge(d.group)}</td>` +
        `<td>${esc(d.department || "")}${d.constituency ? ` (${d.constituency}<sup>${d.constituency === 1 ? "re" : "e"}</sup>)` : ""}</td></tr>`;
      el.innerHTML =
        `<p class="count">${plural(page.total, "député")} · ${esc(body.dataset.legislature)}<sup>e</sup> législature</p>` +
        `<table class="deputies-table"><thead><tr><th>Nom</th><th>Groupe</th><th>Circonscription</th></tr></thead>` +
        `<tbody>${page.rows.map(tr).join("")}</tbody></table>${page.nav}`;
    },

    async "deputy-votes"(el, params) {
      const [raw, { list }] = await Promise.all([
        load(`deputes/${encodeURIComponent(el.dataset.id)}.json`),
        scrutins(),
      ]);
      const wanted = POSITION_LABELS[params.get("position")] ? params.get("position") : null;
      const words = fold(params.get("q") || "").split(/\s+/).filter(Boolean);
      const rows = raw.votes
        .map(([i, pos, deleg, cause, corr]) => ({
          scrutin: list[i],
          position: POSITIONS[pos],
          by_delegation: !!deleg,
          cause: cause ?? null,
          correction: correctionOf(corr),
        }))
        .filter(
          (v) => (!wanted || v.position === wanted) && words.every((w) => v.scrutin.search.includes(w)),
        );
      const page = paginate(rows, params);
      const tr = (v) =>
        `<tr><td class="nowrap">${dateFr(v.scrutin.date)}</td>` +
        `<td><a href="${esc(url(`/scrutins/${v.scrutin.id}`))}">${esc(capitalize(v.scrutin.title))}</a></td>` +
        `<td>${position(v.position)}` +
        (v.cause ? `<br><small class="muted">${esc(CAUSE_LABELS[v.cause] || v.cause)}</small>` : "") +
        (v.correction ? `<br>${correction(v.correction)}` : "") +
        `</td><td>${result(v.scrutin.result)}</td></tr>`;
      el.innerHTML =
        `<p class="count">${plural(page.total, "vote")}</p>` +
        `<table class="votes-table"><thead><tr><th>Date</th><th>Scrutin</th><th>Vote</th><th>Résultat</th></tr></thead>` +
        `<tbody>${page.rows.map(tr).join("")}</tbody></table>${page.nav}`;
    },

    async "group-votes"(el, params) {
      const [raw, { list }] = await Promise.all([
        load(`groupes/${encodeURIComponent(el.dataset.id)}.json`),
        scrutins(),
      ]);
      const page = paginate(raw.votes, params);
      const tr = ([i, majority, pour, contre, abstention]) => {
        const s = list[i];
        return (
          `<tr><td class="nowrap">${dateFr(s.date)}</td>` +
          `<td><a href="${esc(url(`/scrutins/${s.id}`))}">${esc(capitalize(s.title))}</a></td>` +
          `<td>${majority ? position(POSITIONS[majority]) : '<span class="muted">partagé</span>'}</td>` +
          `<td class="bar-cell">${bar(pour, contre, abstention)}<small>${pour} / ${contre} / ${abstention}</small></td>` +
          `<td>${result(s.result)}</td></tr>`
        );
      };
      el.innerHTML =
        `<table class="votes-table"><thead><tr><th>Date</th><th>Scrutin</th><th>Position</th><th>Détail</th><th>Résultat</th></tr></thead>` +
        `<tbody>${page.rows.map(tr).join("")}</tbody></table>${page.nav}`;
    },

    async "scrutin-votes"(el) {
      const { votes } = await scrutinData(el.dataset.id);
      const li = (v) =>
        `<li>${deputyName(v.deputy)} ${groupBadge(v.group)}` +
        (v.by_delegation ? ' <span class="muted" title="Vote par délégation">(délégation)</span>' : "") +
        (v.cause ? ` <span class="muted">(${esc(CAUSE_LABELS[v.cause] || v.cause)})</span>` : "") +
        (v.correction ? ` ${correction(v.correction)}` : "") +
        `</li>`;
      el.innerHTML = Object.keys(POSITION_LABELS)
        .map((pos) => {
          const list = votes.filter((v) => v.position === pos);
          if (!list.length) return "";
          return (
            `<section><h3>${position(pos)} <span class="muted">(${list.length})</span></h3>` +
            `<ul class="vote-list">${list.map(li).join("")}</ul></section>`
          );
        })
        .join("");
    },
  };

  function renderLists() {
    const params = new URLSearchParams(window.location.search);
    fillForm(document.querySelector("form.filters"), params);
    for (const el of document.querySelectorAll(".static-list[data-kind]")) {
      el.innerHTML = '<p class="loading-note">Chargement…</p>';
      renderers[el.dataset.kind](el, params).catch((err) => {
        console.error(err);
        el.innerHTML = '<p class="muted">La liste n\'a pas pu être chargée.</p>';
      });
    }
  }

  window.Bourbon = {
    base,
    url,
    load,
    people,
    scrutins,
    filterScrutins,
    mapData,
    seatCounts,
    // The seats of a scrutin, in the shape of queries.scrutin_seats.
    seats: (id) => scrutinData(id).then((d) => d.seats),
  };

  // Deferred scripts run once the page is parsed.
  renderLists();
})();
