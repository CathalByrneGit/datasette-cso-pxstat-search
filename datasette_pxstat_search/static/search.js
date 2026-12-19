(() => {
  const root = document.querySelector("main.pxs");
  const api = root.dataset.api;
  const existing = root.hasAttribute("data-existing");
  const form = document.getElementById("pxs-search");
  const featuredGroup = root.querySelector(".pxs-portals");
  const recentGroup = root.querySelector(".pxs-recent");
  const portalUrl = document.getElementById("pxs-portal-url");
  const addPortal = document.getElementById("pxs-add-portal");
  const query = document.getElementById("pxs-query");
  const subject = document.getElementById("pxs-subject");
  const frequency = document.getElementById("pxs-frequency");
  const names = document.getElementById("pxs-names");
  const namesOption = document.getElementById("pxs-names-option");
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
  const maxSelected = 5;
  const dates = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
  const featuredButtons = [...featuredGroup.querySelectorAll("button[data-host]")];
  const featured = featuredButtons.map((b) => b.dataset.host);
  const withNames = new Set(featuredButtons.filter((b) => b.hasAttribute("data-names")).map((b) => b.dataset.host));
  const details = new Map();
  let selected = featured.slice(0, 1);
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
        return [...new Set(stored.filter((h) => typeof h === "string" && hostFor(h) === h && !featured.includes(h)))];
      }
    } catch {
      // Storage can be disabled or contain invalid JSON.
    }
    return [];
  }

  let recent = readRecent();

  function portalName(host) {
    return featuredButtons.find((b) => b.dataset.host === host)?.textContent || host;
  }

  // Recent portals, and any selected portal that isn't featured, each with a
  // toggle and a button to forget it.
  function renderPortals() {
    for (const button of featuredButtons) {
      button.setAttribute("aria-pressed", String(selected.includes(button.dataset.host)));
    }
    const custom = [...recent, ...selected.filter((h) => !featured.includes(h) && !recent.includes(h))];
    recentGroup.replaceChildren("Other portals");
    for (const host of custom) {
      const pair = document.createElement("span");
      const toggle = document.createElement("button");
      toggle.type = "button";
      toggle.textContent = host;
      toggle.setAttribute("aria-pressed", String(selected.includes(host)));
      toggle.onclick = () => togglePortal(host);
      const forget = document.createElement("button");
      forget.type = "button";
      forget.textContent = "×";
      forget.setAttribute("aria-label", "Forget " + host);
      forget.onclick = () => {
        saveRecent(recent.filter((h) => h !== host));
        if (selected.includes(host)) {
          selected = selected.filter((h) => h !== host);
          if (!selected.length) selected = featured.slice(0, 1);
          subject.value = "";
          search();
        } else {
          renderPortals();
        }
      };
      pair.append(toggle, forget);
      recentGroup.append(pair);
    }
    recentGroup.hidden = !custom.length;
    if (namesOption) namesOption.hidden = !selected.some((h) => withNames.has(h));
  }

  function saveRecent(hosts) {
    recent = hosts.slice(0, 10);
    try {
      localStorage.setItem(storageKey, JSON.stringify(recent));
    } catch {
      // Still offer recent portals on this page if storage is unavailable.
    }
    renderPortals();
  }

  function remember(host) {
    if (!host || featured.includes(host) || recent[0] === host) return;
    saveRecent([host, ...recent.filter((h) => h !== host)]);
  }

  // Turn a portal on or off. At least one portal stays on.
  function togglePortal(host) {
    if (selected.includes(host)) {
      if (selected.length === 1) return;
      selected = selected.filter((h) => h !== host);
    } else {
      if (selected.length >= maxSelected) {
        message("Search at most " + maxSelected + " portals at once.", true);
        return;
      }
      selected = [...selected, host];
    }
    subject.value = "";
    search();
  }

  function addPortalFromInput() {
    const host = hostFor(portalUrl.value);
    if (!host) {
      message(portalUrl.value.trim() ? "Enter a PxStat portal URL such as https://data.nisra.gov.uk." : "Paste the URL of a PxStat portal.", true);
      portalUrl.focus();
      return;
    }
    portalUrl.value = "";
    if (selected.includes(host)) {
      search();
      return;
    }
    if (selected.length >= maxSelected) {
      message("Search at most " + maxSelected + " portals at once.", true);
      return;
    }
    const before = selected;
    selected = [...selected, host];
    subject.value = "";
    search(1, { adding: { host, before } });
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

  function portalParams() {
    const params = new URLSearchParams();
    for (const host of selected) params.append("portal", host);
    return params;
  }

  async function loadSubjects() {
    clearTimeout(subjectRetry);
    const key = selected.join(" ");
    if (subjectsFor === key) return;
    try {
      const data = await getJSON("/subjects.json", portalParams());
      if (selected.join(" ") !== key) return;
      const loading = data.portals.some((p) => p.loading_topics);
      const chosen = subject.value || new URLSearchParams(location.search).get("subject") || "";
      subject.replaceChildren(new Option("All topics", ""));
      for (const theme of data.themes) {
        const group = document.createElement("optgroup");
        group.label = theme.theme || "Other";
        for (const item of theme.subjects) {
          group.append(new Option(item.subject + " (" + item.count.toLocaleString() + ")", item.subject));
        }
        subject.append(group);
      }
      if (chosen && ![...subject.options].some((o) => o.value === chosen)) subject.append(new Option(chosen, chosen));
      subject.value = chosen;
      // Topics come from a slower PxStat API. Check again until they arrive.
      if (loading) subjectRetry = setTimeout(loadSubjects, 30000);
      else subjectsFor = key;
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
    // Friendly names are predicted from metadata for CSO tables only.
    if (info?.suggested_names && names.checked) {
      for (const [column, name] of Object.entries(info.suggested_names)) params.set("name." + column, name);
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
    node.querySelector(".pxs-import").href = importHref(node._item);
  }

  // Fetch each table's metadata as it scrolls into view. The row count lets
  // the import show progress, and for CSO tables the dimensions give friendly
  // column names. Importing never waits for this.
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

  async function search(page = 1, { restore = false, adding = null } = {}) {
    pending?.abort();
    pending = null;
    pager.hidden = true;
    results.replaceChildren();
    renderPortals();
    const key = selected.join(" ");
    if (subjectsFor !== key && subjectsFor !== null) {
      subjectsFor = null;
      if (!restore) subject.value = "";
    }
    const term = query.value.trim();
    const order = sort.value;
    const params = portalParams();
    if (term) params.set("q", term);
    if (subject.value) params.set("subject", subject.value);
    if (frequency.value) params.set("frequency", frequency.value);
    if (order !== "relevance") params.set("order", order);
    if (page > 1) params.set("page", page);
    const url = new URL(location.href);
    for (const name of ["portal", "q", "subject", "frequency", "order", "page"]) url.searchParams.delete(name);
    // The first featured portal alone is the default, so leave it out.
    const portals = key === featured[0] ? new URLSearchParams() : portalParams();
    for (const [name, value] of [...portals, ...[...params].filter(([n]) => n !== "portal")]) {
      url.searchParams.append(name, value);
    }
    const saveUrl = () => {
      if (!restore && url.href !== location.href) history.pushState(null, "", url);
    };
    // A pasted portal goes into the page URL once it has been found.
    if (!adding) saveUrl();
    sort.options[0].textContent = term ? "Relevance" : "Relevance (recently updated)";
    message("Searching " + selected.map(portalName).join(" and ") + "…");
    const controller = new AbortController();
    pending = controller;
    params.set("limit", pageSize);
    try {
      const data = await getJSON("/search.json", params, controller.signal);
      if (controller.signal.aborted) return;
      if (adding) {
        remember(adding.host);
        saveUrl();
      }
      showCatalog(data.portals);
      loadSubjects();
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
      if (adding) {
        // Keep the previous selection when a pasted portal can't be used.
        selected = adding.before;
        renderPortals();
        if (portalUrl) portalUrl.value = adding.host;
      }
      message(error instanceof TypeError ? "Could not reach Datasette. Check your connection and try again." : error.message, true);
    }
  }

  function load() {
    const params = new URLSearchParams(location.search);
    const hosts = [...new Set(params.getAll("portal").map(hostFor).filter(Boolean))].slice(0, maxSelected);
    selected = hosts.length ? hosts : featured.slice(0, 1);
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
    // Enter in the portal URL box adds that portal.
    if (portalUrl?.value.trim()) addPortalFromInput();
    else search();
  });
  for (const button of featuredButtons) button.onclick = () => togglePortal(button.dataset.host);
  addPortal?.addEventListener("click", addPortalFromInput);
  subject.onchange = frequency.onchange = sort.onchange = () => search();
  names.onchange = () => {
    const url = new URL(location.href);
    if (names.checked) url.searchParams.delete("names");
    else url.searchParams.set("names", "0");
    history.replaceState(null, "", url);
    for (const node of results.children) {
      node.querySelector(".pxs-import").href = importHref(node._item);
    }
  };
  if (database) {
    database.onchange = () => {
      const url = new URL(location.href);
      url.searchParams.set("database", database.value);
      location.assign(url);
    };
  }
  window.addEventListener("popstate", load);
  load();
})();
