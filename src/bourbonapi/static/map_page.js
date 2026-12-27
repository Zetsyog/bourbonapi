// SPDX-License-Identifier: AGPL-3.0-or-later
// The map page (/carte): pick a scrutin in the list, or step with the previous/next
// buttons or the arrow keys, and the map shows it without reloading the page.
(function () {
  "use strict";

  const page = document.querySelector(".map-page");
  if (!page) return;
  const { esc, pageUrl } = window.VoteMap;
  // On the static site (bourbonapi build-static), the data comes from its JSON files.
  const staticSite = window.Bourbon;
  const mapUrl = pageUrl("/carte");
  const form = page.querySelector(".map-filters");
  const list = page.querySelector(".map-list");
  const more = page.querySelector(".map-more");
  const count = page.querySelector(".map-count");
  const head = page.querySelector(".map-head");
  const wrap = page.querySelector(".vote-map-wrap");
  const mapEl = wrap.querySelector(".vote-map");
  const hemicycleWrap = page.querySelector(".hemicycle-wrap");
  const pageSize = Number(page.dataset.pageSize);
  const dateFormat = new Intl.DateTimeFormat("fr-FR", {
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });

  let current = form.elements.scrutin.value;
  let neighbors = {
    prev: head.querySelector('[data-step="prev"]').dataset.id || null,
    next: head.querySelector('[data-step="next"]').dataset.id || null,
  };
  let filters = readFilters();
  let loaded = list.children.length;
  let total = Number(page.dataset.total);
  let request = null;
  const cache = new Map();

  function readFilters() {
    const f = {};
    for (const name of ["q", "type", "result"]) {
      const value = form.elements[name].value.trim();
      if (value) f[name] = value;
    }
    return f;
  }

  function query(extra) {
    return new URLSearchParams({ ...extra, ...filters }).toString();
  }

  function capitalize(text) {
    return text.charAt(0).toUpperCase() + text.slice(1);
  }

  function resultBadge(result) {
    const yes = result === "adopté";
    return `<span class="result result-${yes ? "yes" : "no"}">${esc(capitalize(result))}</span>`;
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

  function stepLink(direction, target, label) {
    if (!target) return `<span class="step" data-step="${direction}" aria-disabled="true">${label}</span>`;
    return (
      `<a class="step" data-step="${direction}" data-id="${esc(target)}" ` +
      `href="${esc(mapUrl)}?${esc(query({ scrutin: target }))}">${label}</a>`
    );
  }

  function renderHead(s) {
    head.innerHTML =
      `<nav class="map-steps" aria-label="Scrutin précédent ou suivant">` +
      `${stepLink("prev", neighbors.prev, "← Précédent")} ${stepLink("next", neighbors.next, "Suivant →")}</nav>` +
      `<h2 class="map-title"><a href="${esc(pageUrl(`/scrutins/${encodeURIComponent(s.id)}`))}">${esc(capitalize(s.title))}</a></h2>` +
      `<div class="scrutin-meta"><span>${esc(s.date_fr)}</span><span>n° ${s.number}</span>` +
      `<span>${esc(s.type_label)}</span>${resultBadge(s.result)}` +
      `<span>${s.pour} pour · ${s.contre} contre · ${s.abstentions} abstentions</span></div>` +
      bar(s.pour, s.contre, s.abstentions);
  }

  function renderItem(s) {
    const date = dateFormat.format(new Date(s.date));
    const currentAttr = s.id === current ? ' aria-current="true"' : "";
    return (
      `<li><a class="map-item" data-id="${esc(s.id)}" href="${esc(mapUrl)}?${esc(query({ scrutin: s.id }))}"${currentAttr}>` +
      `<span class="map-item-meta">${esc(date)} · n° ${s.number} · ${resultBadge(s.result)}</span>` +
      `<span class="map-item-title">${esc(capitalize(s.title))}</span>` +
      `${bar(s.pour, s.contre, s.abstentions)}</a></li>`
    );
  }

  function highlight() {
    for (const a of list.querySelectorAll(".map-item")) {
      if (a.dataset.id === current) a.setAttribute("aria-current", "true");
      else a.removeAttribute("aria-current");
    }
  }

  // Shows a scrutin. push: add it to the browser history (not when going back).
  async function show(id, { push = true } = {}) {
    const key = query({ scrutin: id });
    request?.abort();
    request = new AbortController();
    mapEl.classList.add("loading");
    try {
      let data = cache.get(key);
      if (!data) {
        if (staticSite) {
          data = await staticSite.mapData(id, filters);
        } else {
          const r = await fetch(`/carte/donnees?${key}`, { signal: request.signal });
          if (!r.ok) throw new Error(`${r.status}`);
          data = await r.json();
        }
        cache.set(key, data);
      }
      const map = await wrap.voteMap;
      current = data.scrutin.id;
      neighbors = { prev: data.prev, next: data.next };
      form.elements.scrutin.value = current;
      map.update(data.seats, data.counts);
      hemicycleWrap?.hemicycle?.update(data.seats);
      renderHead(data.scrutin);
      highlight();
      document.title = `Carte · ${capitalize(data.scrutin.title)} · BourbonAPI`;
      if (push) history.pushState({ id: current }, "", `${mapUrl}?${query({ scrutin: current })}`);
    } catch (err) {
      if (err.name !== "AbortError") {
        console.error(err);
        window.location.href = `${mapUrl}?${key}`; // fall back to a full page load
      }
    } finally {
      mapEl.classList.remove("loading");
    }
  }

  // A page of the scrutins that match the filters: { total, data }.
  async function fetchList(offset) {
    if (staticSite) {
      const rows = await staticSite.filterScrutins(filters);
      return { total: rows.length, data: rows.slice(offset, offset + pageSize) };
    }
    const apiFilters = new URLSearchParams({ limit: pageSize, offset });
    for (const [k, v] of Object.entries(filters)) apiFilters.set(k, v);
    const r = await fetch(`/api/v1/scrutins?${apiFilters}`);
    if (!r.ok) throw new Error(`${r.status}`);
    const body = await r.json();
    return { total: body.meta.total, data: body.data };
  }

  async function loadList({ append }) {
    const body = await fetchList(append ? loaded : 0);
    total = body.total;
    const html = body.data.map(renderItem).join("");
    if (append) list.insertAdjacentHTML("beforeend", html);
    else list.innerHTML = html;
    loaded = list.children.length;
    count.textContent = `${total} scrutin${total === 1 ? "" : "s"}`;
    more.hidden = loaded >= total;
  }

  function followLink(event) {
    const a = event.target.closest("a[data-id]");
    if (!a || event.ctrlKey || event.metaKey || event.shiftKey || event.button !== 0) return;
    event.preventDefault();
    show(a.dataset.id);
  }

  list.addEventListener("click", followLink);
  head.addEventListener("click", followLink);
  more.addEventListener("click", () => loadList({ append: true }).catch(console.error));

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    filters = readFilters();
    // Same scrutin, but its previous/next now follow the new filters.
    Promise.all([loadList({ append: false }), show(current)]).catch(console.error);
  });

  document.addEventListener("keydown", (event) => {
    const typing = event.target instanceof Element && event.target.closest("input, select, textarea");
    if (typing || event.altKey || event.ctrlKey || event.metaKey) return;
    const target = { ArrowLeft: neighbors.prev, ArrowRight: neighbors.next }[event.key];
    if (target) {
      event.preventDefault();
      show(target);
    }
  });

  window.addEventListener("popstate", () => {
    const params = new URLSearchParams(window.location.search);
    for (const name of ["q", "type", "result"]) form.elements[name].value = params.get(name) || "";
    const changed = JSON.stringify(readFilters()) !== JSON.stringify(filters);
    filters = readFilters();
    if (changed) loadList({ append: false }).catch(console.error);
    show(params.get("scrutin") || current, { push: false });
  });

  if (staticSite) {
    // The static page holds the latest scrutin and no filters: show what the link asks for.
    const params = new URLSearchParams(window.location.search);
    for (const name of ["q", "type", "result"]) form.elements[name].value = params.get(name) || "";
    filters = readFilters();
    if (Object.keys(filters).length) loadList({ append: false }).catch(console.error);
    staticSite
      .scrutins()
      .then(({ byId }) => {
        const asked = params.get("scrutin");
        const id = byId.has(asked) ? asked : current;
        history.replaceState({ id }, "", `${mapUrl}?${query({ scrutin: id })}`);
        if (id !== current || Object.keys(filters).length) return show(id, { push: false });
      })
      .catch(console.error);
  } else {
    history.replaceState({ id: current }, "", `${mapUrl}?${query({ scrutin: current })}`);
  }
})();
