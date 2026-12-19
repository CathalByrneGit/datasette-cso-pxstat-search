(() => {
  const root = document.querySelector("main.pxs");
  const api = root.dataset.api;
  const existing = root.hasAttribute("data-existing");
  const form = document.getElementById("pxs-search");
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
  const pageSize = 20;
  const dates = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
  const details = new Map();
  let pending;
  let subjectsLoaded = false;
  let subjectRetry;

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

  function showCatalog(catalog) {
    if (!catalog?.table_count) return;
    let text = plural(catalog.table_count, "table") + " in the PxStat catalog, fetched " + ago(catalog.fetched_at) + ".";
    if (catalog.loading_topics) text += " Loading topics in the background…";
    catalogNote.textContent = text + " CSO data is licensed under CC BY 4.0.";
  }

  async function getJSON(path, signal) {
    const response = await fetch(api + path, { signal, credentials: "same-origin" });
    let data;
    try {
      data = await response.json();
    } catch {
      throw new Error("Unexpected response (HTTP " + response.status + "). Try again.");
    }
    if (!response.ok || !data.ok) throw new Error(data.error || "Request failed (HTTP " + response.status + ").");
    return data;
  }

  async function loadSubjects() {
    if (subjectsLoaded) return;
    clearTimeout(subjectRetry);
    try {
      const data = await getJSON("/subjects.json");
      if (!data.themes.length) {
        // Topics come from a slower PxStat API. Check again shortly.
        if (data.catalog.loading_topics) subjectRetry = setTimeout(loadSubjects, 30000);
        return;
      }
      const selected = new URLSearchParams(location.search).get("subject") || subject.value;
      subject.replaceChildren(new Option("All topics", ""));
      for (const theme of data.themes) {
        const group = document.createElement("optgroup");
        group.label = theme.theme || "Other";
        for (const item of theme.subjects) {
          group.append(new Option(item.subject + " (" + item.count.toLocaleString() + ")", item.subject));
        }
        subject.append(group);
      }
      subject.value = selected;
      if (subject.selectedIndex < 0) subject.value = "";
      subjectsLoaded = !data.catalog.loading_topics;
      if (!subjectsLoaded) subjectRetry = setTimeout(() => loadSubjects(), 60000);
    } catch {
      // The topic filter is optional.
    }
  }

  function selectSubject(value) {
    if (![...subject.options].some((option) => option.value === value)) {
      subject.append(new Option(value, value));
    }
    subject.value = value;
    search();
    status.focus();
  }

  function importHref(item) {
    const params = new URLSearchParams(item.import);
    if (existing) params.delete("table_name");
    const info = details.get(item.code);
    if (info?.expected_rows > 0) params.set("expected_rows", info.expected_rows);
    if (info && names.checked) {
      for (const [column, name] of Object.entries(info.suggested_names || {})) {
        params.set("name." + column, name);
      }
    }
    return root.dataset.destination + "#import-from-url?" + params;
  }

  function periodText(item) {
    if (!item.first_period) return null;
    const span = item.first_period === item.last_period ? item.first_period : item.first_period + " – " + item.last_period;
    return span + (item.period_count > 1 ? " (" + plural(item.period_count, "period") + ")" : "");
  }

  function resultItem(item) {
    const node = template.content.firstElementChild.cloneNode(true);
    node.dataset.code = item.code;
    node._item = item;
    const source = node.querySelector(".pxs-source");
    source.href = item.page_url;
    source.textContent = item.title;
    node.querySelector(".pxs-code").textContent = item.code;
    const meta = [item.frequency, periodText(item)];
    const updated = Date.parse(item.updated);
    if (Number.isFinite(updated)) meta.push("Updated " + dates.format(updated));
    if (item.exceptional) meta.push("Exceptional release");
    node.querySelector(".pxs-meta").textContent = meta.filter(Boolean).join("  ·  ");
    const topic = node.querySelector(".pxs-topic");
    if (item.subject) {
      for (const [i, value] of [item.subject, item.product].filter(Boolean).entries()) {
        if (i) topic.append(" › ");
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = value;
        button.title = "Show tables in " + value;
        button.onclick = () => selectSubject(value);
        topic.append(button);
      }
    }
    if (item.dimensions.length) {
      node.querySelector(".pxs-dimensions").textContent = "By " + item.dimensions.join(", ");
    }
    const link = node.querySelector(".pxs-import");
    link.href = importHref(item);
    link.setAttribute("aria-label", "Import " + item.code + " " + item.title);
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
    if (!topic.textContent && info.subject) {
      topic.textContent = [info.subject, info.product].filter(Boolean).join(" › ");
    }
    node.querySelector(".pxs-import").href = importHref(node._item);
  }

  // Fetch each table's metadata as it scrolls into view. The row count lets
  // the import show progress, and the column names make friendly names possible.
  // Importing never waits for this.
  async function loadDetails(node, signal) {
    const code = node.dataset.code;
    try {
      if (!details.has(code)) {
        const data = await getJSON("/tables/" + encodeURIComponent(code) + ".json", signal);
        details.set(code, data);
      }
      if (!signal.aborted) showDetails(node, details.get(code));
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

  async function search(page = 1, { restore = false } = {}) {
    pending?.abort();
    pager.hidden = true;
    results.replaceChildren();
    const term = query.value.trim();
    const order = sort.value;
    const params = new URLSearchParams();
    if (term) params.set("q", term);
    if (subject.value) params.set("subject", subject.value);
    if (frequency.value) params.set("frequency", frequency.value);
    if (order !== "relevance") params.set("order", order);
    if (page > 1) params.set("page", page);
    if (!restore) {
      const url = new URL(location.href);
      for (const key of ["q", "subject", "frequency", "order", "page"]) {
        if (params.has(key)) url.searchParams.set(key, params.get(key));
        else url.searchParams.delete(key);
      }
      if (url.href !== location.href) history.pushState(null, "", url);
    }
    sort.options[0].textContent = term ? "Relevance" : "Relevance (recently updated)";
    message(subjectsLoaded || term ? "Searching…" : "Searching the PxStat catalog…");
    const controller = new AbortController();
    pending = controller;
    params.set("limit", pageSize);
    try {
      const data = await getJSON("/search.json?" + params, controller.signal);
      if (controller.signal.aborted) return;
      showCatalog(data.catalog);
      loadSubjects();
      if (!data.results.length) {
        message(page > 1 ? "No more results." : "No tables found. Try fewer or different words.");
        return;
      }
      let text = plural(data.total, "table");
      if (data.match === "any") text += " matching any of your words";
      message(text);
      const items = data.results.map(resultItem);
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
    query.value = params.get("q") || "";
    const wanted = params.get("subject") || "";
    if (wanted && ![...subject.options].some((option) => option.value === wanted)) {
      subject.append(new Option(wanted, wanted));
    }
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
    search();
  });
  subject.onchange = frequency.onchange = sort.onchange = () => search();
  names.onchange = () => {
    const url = new URL(location.href);
    if (names.checked) url.searchParams.delete("names");
    else url.searchParams.set("names", "0");
    history.replaceState(null, "", url);
    for (const node of results.children) node.querySelector(".pxs-import").href = importHref(node._item);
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
