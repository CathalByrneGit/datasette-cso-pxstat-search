(() => {
  const root = document.querySelector("main.pxs");
  const api = root.dataset.api;
  const existing = root.hasAttribute("data-existing");
  const form = document.getElementById("pxs-search");
  const portalSelect = document.getElementById("pxs-portal");
  const other = document.getElementById("pxs-other");
  const portalUrl = document.getElementById("pxs-portal-url");
  const forget = document.getElementById("pxs-forget");
  const query = document.getElementById("pxs-query");
  const subject = document.getElementById("pxs-subject");
  const frequency = document.getElementById("pxs-frequency");
  const names = document.getElementById("pxs-names");
  const sort = document.getElementById("pxs-order");
  const database = document.getElementById("pxs-database");
  const catalogNote = document.getElementById("pxs-catalog");
  const status = document.getElementById("pxs-status");
  const results = document.getElementById("pxs-results");
  const template = document.getElementById("pxs-result");
  const pager = document.getElementById("pxs-pagination");
  const prev = document.getElementById("pxs-prev");
  const next = document.getElementById("pxs-next");
  const storageKey = "datasette-pxstat-search.portals";
  const pageSize = 20;
  const dates = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
  const featured = new Set([...portalSelect.options].map((o) => o.value).filter((v) => v && v !== "other"));
  const details = new Map();
  let pending;
  let subjectsFor = null;
  let subjectRetry;

  // Only bare host names are sent to Datasette, which finds the portal's API.
  function hostFor(value) {
    value = value.trim();
    let url;
    try {
      url = new URL(value.includes("://") ? value : "https://" + value);
    } catch {
      return null;
    }
    const host = url.hostname.replace(/\.$/, "").toLowerCase();
    if (!["https:", "http:"].includes(url.protocol) || url.port || url.username || url.password ||
        !/^(?:[a-z0-9-]+\.)+[a-z]{2,}$/.test(host)) {
      return null;
    }
    return { "ws.cso.ie": "data.cso.ie", "ws-data.nisra.gov.uk": "data.nisra.gov.uk" }[host] || host;
  }

  function readRecent() {
    try {
      const stored = JSON.parse(localStorage.getItem(storageKey));
      if (Array.isArray(stored)) {
        return [...new Set(stored.filter((h) => typeof h === "string" && hostFor(h) === h && !featured.has(h)))];
      }
    } catch {
      // Storage can be disabled or contain invalid JSON.
    }
    return [];
  }

  let recent = readRecent();

  function portalOption(host) {
    return [...portalSelect.options].find((o) => o.value === host);
  }

  function renderRecent() {
    portalSelect.querySelector("optgroup")?.remove();
    for (const option of [...portalSelect.options]) {
      if (option.dataset.custom !== undefined) option.remove();
    }
    if (!recent.length) return;
    const group = document.createElement("optgroup");
    group.label = "Recent portals";
    for (const host of recent) group.append(new Option(host, host));
    portalSelect.insertBefore(group, portalOption("other") || null);
  }

  function saveRecent(hosts) {
    recent = hosts.slice(0, 10);
    try {
      localStorage.setItem(storageKey, JSON.stringify(recent));
    } catch {
      // Still offer recent portals on this page if storage is unavailable.
    }
    const selected = portalSelect.value;
    renderRecent();
    portalSelect.value = selected;
  }

  function remember(host) {
    if (!host || featured.has(host) || recent[0] === host) return;
    saveRecent([host, ...recent.filter((h) => h !== host)]);
  }

  // The selected portal host, "" for every featured portal, or null if a
  // pasted URL is not valid.
  function selectedPortal() {
    if (portalSelect.value !== "other") return portalSelect.value;
    return hostFor(portalUrl.value);
  }

  function setPortal(host) {
    if (!host || featured.has(host) || portalOption(host)) {
      portalSelect.value = host || "";
    } else {
      // A linked portal that isn't featured or recent.
      const option = new Option(host, host);
      option.dataset.custom = "";
      portalSelect.insertBefore(option, portalOption("other") || null);
      portalSelect.value = host;
    }
    updatePortalControls();
  }

  function updatePortalControls() {
    const value = portalSelect.value;
    if (other) other.hidden = value !== "other";
    if (forget) forget.hidden = !recent.includes(value);
    root.classList.toggle("pxs-all", value === "");
  }

  function message(text, error = false) {
    status.textContent = text;
    status.classList.toggle("pxs-error", error);
  }

  function plural(count, word) {
    return count.toLocaleString() + " " + word + (count === 1 ? "" : "s");
  }

  function ago(seconds) {
    const minutes = Math.round((Date.now() / 1000 - seconds) / 60);
    if (minutes < 2) return "just now";
    if (minutes < 120) return minutes + " minutes ago";
    const hours = Math.round(minutes / 60);
    return hours < 48 ? hours + " hours ago" : Math.round(hours / 24) + " days ago";
  }

  function showCatalog(portals) {
    const parts = portals.filter((p) => p.table_count).map((p, i) =>
      (i ? p.table_count.toLocaleString() : plural(p.table_count, "table")) + " from " + p.name);
    if (!parts.length) return;
    const oldest = Math.min(...portals.filter((p) => p.fetched_at).map((p) => p.fetched_at));
    let text = "Searching " + parts.join(" and ") + ". Catalogs fetched " + ago(oldest) + ".";
    if (portals.some((p) => p.loading_topics)) text += " Loading topics in the background…";
    const failed = portals.filter((p) => p.error && !p.table_count);
    if (failed.length) text += " Unavailable: " + failed.map((p) => p.name).join(", ") + ".";
    catalogNote.textContent = text;
  }

  async function getJSON(path, params, signal) {
    const response = await fetch(api + path + (params ? "?" + params : ""), { signal, credentials: "same-origin" });
    let data;
    try {
      data = await response.json();
    } catch {
      throw new Error("Unexpected response (HTTP " + response.status + "). Try again.");
    }
    if (!response.ok || !data.ok) throw new Error(data.error || "Request failed (HTTP " + response.status + ").");
    return data;
  }

  async function loadSubjects(portal) {
    clearTimeout(subjectRetry);
    if (subjectsFor === portal) return;
    try {
      const params = new URLSearchParams(portal ? { portal } : {});
      const data = await getJSON("/subjects.json", params);
      if (selectedPortal() !== portal) return;
      const loading = data.portals.some((p) => p.loading_topics);
      const selected = subject.value || new URLSearchParams(location.search).get("subject") || "";
      subject.replaceChildren(new Option("All topics", ""));
      for (const theme of data.themes) {
        const group = document.createElement("optgroup");
        group.label = theme.theme || "Other";
        for (const item of theme.subjects) {
          group.append(new Option(item.subject + " (" + item.count.toLocaleString() + ")", item.subject));
        }
        subject.append(group);
      }
      if (selected && ![...subject.options].some((o) => o.value === selected)) subject.append(new Option(selected, selected));
      subject.value = selected;
      // Topics come from a slower PxStat API. Check again until they arrive.
      if (loading) subjectRetry = setTimeout(() => loadSubjects(portal), 30000);
      else subjectsFor = portal;
    } catch {
      // The topic filter is optional.
    }
  }

  function selectSubject(value) {
    if (![...subject.options].some((option) => option.value === value)) subject.append(new Option(value, value));
    subject.value = value;
    search();
    status.focus();
  }

  function importHref(item) {
    const params = new URLSearchParams(item.import);
    if (existing) params.delete("table_name");
    const info = details.get(item.portal + "/" + item.code);
    if (info?.expected_rows > 0) params.set("expected_rows", info.expected_rows);
    if (info && names.checked) {
      for (const [column, name] of Object.entries(info.suggested_names || {})) params.set("name." + column, name);
    }
    return root.dataset.destination + "#import-from-url?" + params;
  }

  function periodText(item) {
    if (!item.first_period) return null;
    const span = item.first_period === item.last_period ? item.first_period : item.first_period + " – " + item.last_period;
    return span + (item.period_count > 1 ? " (" + plural(item.period_count, "period") + ")" : "");
  }

  function resultItem(item, many) {
    const node = template.content.firstElementChild.cloneNode(true);
    node._item = item;
    const source = node.querySelector(".pxs-source");
    if (item.page_url) source.href = item.page_url;
    else source.removeAttribute("target");
    source.textContent = item.title;
    if (many) {
      const badge = node.querySelector(".pxs-portal-name");
      badge.hidden = false;
      badge.textContent = item.portal_name;
    }
    node.querySelector(".pxs-code").textContent = item.code;
    const meta = [item.frequency, periodText(item)];
    const updated = Date.parse(item.updated);
    if (Number.isFinite(updated)) meta.push("Updated " + dates.format(updated));
    if (item.exceptional) meta.push("Exceptional release");
    node.querySelector(".pxs-meta").textContent = meta.filter(Boolean).join("  ·  ");
    const topic = node.querySelector(".pxs-topic");
    for (const [i, value] of [item.subject, item.product].filter(Boolean).entries()) {
      if (i) topic.append(" › ");
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = value;
      button.title = "Show tables in " + value;
      button.onclick = () => selectSubject(value);
      topic.append(button);
    }
    if (item.dimensions.length) node.querySelector(".pxs-dimensions").textContent = "By " + item.dimensions.join(", ");
    const link = node.querySelector(".pxs-import");
    link.href = importHref(item);
    link.setAttribute("aria-label", "Import " + item.code + " " + item.title);
    link.onclick = () => remember(item.portal);
    source.onclick = () => remember(item.portal);
    return node;
  }

  function showDetails(node, info) {
    const meta = node.querySelector(".pxs-meta");
    if (info.expected_rows != null && !node.querySelector(".pxs-rows")) {
      const rows = document.createElement("strong");
      rows.className = "pxs-rows";
      rows.textContent = plural(info.expected_rows, "row");
      meta.prepend(rows, meta.textContent ? "  ·  " : "");
    }
    const topic = node.querySelector(".pxs-topic");
    if (!topic.textContent && info.subject) topic.textContent = [info.subject, info.product].filter(Boolean).join(" › ");
    const link = node.querySelector(".pxs-import");
    if (info.csv_available === false) {
      const warning = node.querySelector(".pxs-warning");
      warning.hidden = false;
      warning.textContent = info.csv_error;
      link.removeAttribute("href");
      link.setAttribute("aria-disabled", "true");
      link.textContent = "No CSV";
      return;
    }
    link.href = importHref(node._item);
  }

  // Fetch each table's metadata as it scrolls into view. The row count lets
  // the import show progress, and the CSV header gives exact column names.
  // Importing never waits for this.
  async function loadDetails(node, signal) {
    const item = node._item;
    const key = item.portal + "/" + item.code;
    try {
      if (!details.has(key)) {
        const params = new URLSearchParams({ portal: item.portal });
        details.set(key, await getJSON("/tables/" + encodeURIComponent(item.code) + ".json", params, signal));
      }
      if (!signal.aborted) showDetails(node, details.get(key));
    } catch {
      // Keep the catalog entry. Import still works without a row count.
    }
  }

  function observeDetails(items, signal) {
    const observer = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        observer.unobserve(entry.target);
        loadDetails(entry.target, signal);
      }
    }, { rootMargin: "120px 0px" });
    signal.addEventListener("abort", () => observer.disconnect(), { once: true });
    for (const item of items) observer.observe(item);
  }

  async function search(page = 1, { restore = false, save = false } = {}) {
    pending?.abort();
    pending = null;
    pager.hidden = true;
    results.replaceChildren();
    updatePortalControls();
    const portal = selectedPortal();
    if (portal === null) {
      message(portalUrl.value.trim() ? "Enter a PxStat portal URL such as https://data.nisra.gov.uk." : "Paste the URL of a PxStat portal.", !!portalUrl.value.trim());
      portalUrl.focus();
      return;
    }
    if (subjectsFor !== portal && subjectsFor !== null) {
      subjectsFor = null;
      if (!restore) subject.value = "";
    }
    const term = query.value.trim();
    const order = sort.value;
    const params = new URLSearchParams();
    if (portal) params.set("portal", portal);
    if (term) params.set("q", term);
    if (subject.value) params.set("subject", subject.value);
    if (frequency.value) params.set("frequency", frequency.value);
    if (order !== "relevance") params.set("order", order);
    if (page > 1) params.set("page", page);
    if (!restore) {
      const url = new URL(location.href);
      for (const key of ["portal", "q", "subject", "frequency", "order", "page"]) {
        if (params.has(key)) url.searchParams.set(key, params.get(key));
        else url.searchParams.delete(key);
      }
      if (url.href !== location.href) history.pushState(null, "", url);
    }
    sort.options[0].textContent = term ? "Relevance" : "Relevance (recently updated)";
    const label = portal ? (portalOption(portal)?.textContent || portal) : "all portals";
    message("Searching " + label + "…");
    const controller = new AbortController();
    pending = controller;
    params.set("limit", pageSize);
    try {
      const data = await getJSON("/search.json", params, controller.signal);
      if (controller.signal.aborted) return;
      if (portal && !featured.has(portal)) {
        if (save || portalSelect.value === "other") remember(portal);
        setPortal(portal);
      }
      showCatalog(data.portals);
      loadSubjects(portal);
      if (!data.results.length) {
        message(page > 1 ? "No more results." : "No tables found. Try fewer or different words.");
        return;
      }
      let text = plural(data.total, "table");
      if (data.match === "any") text += " matching any of your words";
      message(text);
      const items = data.results.map((item) => resultItem(item, data.portals.length > 1));
      results.append(...items);
      observeDetails(items, controller.signal);
      const pages = Math.ceil(data.total / pageSize);
      pager.hidden = pages < 2;
      pager.querySelector("span").textContent = "Page " + page + " of " + pages.toLocaleString();
      prev.disabled = page <= 1;
      next.disabled = page >= pages;
      prev.onclick = () => { search(page - 1); status.focus(); };
      next.onclick = () => { search(page + 1); status.focus(); };
    } catch (error) {
      if (controller.signal.aborted) return;
      message(error instanceof TypeError ? "Could not reach Datasette. Check your connection and try again." : error.message, true);
    }
  }

  function load() {
    const params = new URLSearchParams(location.search);
    const host = params.get("portal") ? hostFor(params.get("portal")) : "";
    setPortal(host || "");
    query.value = params.get("q") || "";
    const wanted = params.get("subject") || "";
    if (wanted && ![...subject.options].some((option) => option.value === wanted)) subject.append(new Option(wanted, wanted));
    subject.value = wanted;
    frequency.value = params.get("frequency") || "";
    if (frequency.selectedIndex < 0) frequency.value = "";
    sort.value = params.get("order") || "relevance";
    if (sort.selectedIndex < 0) sort.value = "relevance";
    names.checked = params.get("names") !== "0";
    const page = Number(params.get("page"));
    search(Number.isSafeInteger(page) && page > 0 ? page : 1, { restore: true });
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    search(1, { save: true });
  });
  portalSelect.onchange = () => {
    updatePortalControls();
    if (portalSelect.value === "other") {
      portalUrl.focus();
      if (!portalUrl.value.trim()) return;
    }
    subject.value = "";
    search();
  };
  forget?.addEventListener("click", () => {
    const host = portalSelect.value;
    saveRecent(recent.filter((h) => h !== host));
    portalSelect.value = "";
    search();
  });
  subject.onchange = frequency.onchange = sort.onchange = () => search();
  names.onchange = () => {
    const url = new URL(location.href);
    if (names.checked) url.searchParams.delete("names");
    else url.searchParams.set("names", "0");
    history.replaceState(null, "", url);
    for (const node of results.children) {
      const link = node.querySelector(".pxs-import");
      if (link.hasAttribute("href")) link.href = importHref(node._item);
    }
  };
  if (database) {
    database.onchange = () => {
      const url = new URL(location.href);
      url.searchParams.set("database", database.value);
      location.assign(url);
    };
  }
  renderRecent();
  window.addEventListener("popstate", load);
  load();
})();
