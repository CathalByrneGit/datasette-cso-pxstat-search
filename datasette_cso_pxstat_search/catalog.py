"""Cache the CSO PxStat catalog in Datasette's internal database and search it.

PxStat publishes its whole catalog as one JSON-stat collection (about 13,000
tables, 25 MB). Browsers should not download that on every visit, so the
server fetches it once, keeps a compact copy with a full-text index in the
internal database, and refreshes it in the background when it gets old.
"""

import asyncio
import json
import math
import re
import time
from dataclasses import dataclass, field

API_BASE = "https://ws.cso.ie/public/api.restful"
JSONRPC_URL = "https://ws.cso.ie/public/api.jsonrpc"
PAGE_URL = "https://data.cso.ie/table/{code}"
CSV_URL = API_BASE + "/PxStat.Data.Cube_API.ReadDataset/{code}/CSV/1.0/{language}"
METADATA_URL = API_BASE + "/PxStat.Data.Cube_API.ReadMetadata/{code}/JSON-stat/2.0/{language}"
LICENSE = "CC BY 4.0"
LICENSE_URL = "https://creativecommons.org/licenses/by/4.0/"
SOURCE = "Central Statistics Office, Ireland (PxStat)"

LANGUAGES = ("en", "ga")
CODE_RE = re.compile(r"^[A-Za-z0-9]{1,20}$")
FREQUENCIES = {
    "A1": "Annual",
    "H1": "Half-yearly",
    "Q1": "Quarterly",
    "M1": "Monthly",
    "W1": "Weekly",
    "D1": "Daily",
}
ORDERS = ("relevance", "updated", "oldest", "code", "title", "periods")
MAX_LIMIT = 50
DETAILS_TTL = 3600
DETAILS_CACHE_SIZE = 512

SCHEMA = """
create table if not exists pxstat_search_tables (
    code text primary key,
    title text not null,
    updated text,
    frequency text,
    time_label text,
    first_period text,
    last_period text,
    period_count integer,
    dimensions text not null default '[]',
    exceptional integer not null default 0,
    theme text,
    subject text,
    product text
);
create virtual table if not exists pxstat_search_fts using fts5(
    code, title, dimensions, subject, product,
    content='pxstat_search_tables',
    tokenize='porter unicode61 remove_diacritics 2'
);
-- Topics come from PxStat's slower navigation API. Keep them across catalog
-- refreshes so that a new catalog is searchable by subject straight away.
create table if not exists pxstat_search_topics (
    code text primary key,
    theme text,
    subject text,
    product text
);
create table if not exists pxstat_search_state (
    id integer primary key check (id = 1),
    language text,
    fetched_at real,
    table_count integer,
    topics_fetched_at real
);
"""
DROP_SCHEMA = """
drop table if exists pxstat_search_fts;
drop table if exists pxstat_search_tables;
drop table if exists pxstat_search_topics;
drop table if exists pxstat_search_state;
"""
APPLY_TOPICS = """
update pxstat_search_tables set theme = t.theme, subject = t.subject, product = t.product
from pxstat_search_topics t where t.code = pxstat_search_tables.code
"""


class CatalogError(Exception):
    """The catalog or a table's metadata could not be fetched from PxStat."""


async def http_request(method, url, payload=None, timeout=120.0):
    """Return (status, bytes). Tests replace this function."""
    import httpx2

    async with httpx2.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        if method == "POST":
            response = await client.post(url, json=payload)
        else:
            response = await client.get(url)
    return response.status_code, response.content


def csv_url(code, language="en"):
    return CSV_URL.format(code=code, language=language)


def page_url(code):
    return PAGE_URL.format(code=code)


def valid_code(code):
    return isinstance(code, str) and bool(CODE_RE.match(code))


def table_name(code, title, max_length=60):
    """Suggest a short, SQL-friendly table name such as hpm09_residential_property."""
    slug = re.sub(r"[^a-z0-9]+", "_", (title or "").lower()).strip("_")
    name = code.lower()
    for word in slug.split("_"):
        if not word or len(name) + 1 + len(word) > max_length:
            break
        name += "_" + word
    return name


def parse_collection(data):
    """Turn a ReadCollection JSON-stat response into catalog rows."""
    try:
        items = data["result"]["link"]["item"]
    except (KeyError, TypeError):
        raise CatalogError("Unexpected catalog response from PxStat.") from None
    rows = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        code = (item.get("extension") or {}).get("matrix")
        if not valid_code(code):
            continue
        dimensions = item.get("dimension") or {}
        role = item.get("role") or {}
        time_ids = role.get("time") or []
        metric_ids = set(role.get("metric") or [])
        frequency = time_label = first = last = None
        period_count = None
        if time_ids and time_ids[0] in dimensions:
            time_id = time_ids[0]
            match = re.match(r"^TLIST\((\w+)\)$", time_id)
            frequency = match[1] if match else None
            time_dimension = dimensions[time_id]
            time_label = time_dimension.get("label")
            category = time_dimension.get("category") or {}
            index = category.get("index") or []
            labels = category.get("label") or {}
            if isinstance(index, dict):
                index = sorted(index, key=index.get)
            if index:
                ordered = sorted(index)
                first = labels.get(ordered[0], ordered[0])
                last = labels.get(ordered[-1], ordered[-1])
                period_count = len(index)
        labels = [
            dimension.get("label") or key
            for key, dimension in dimensions.items()
            if key not in metric_ids and key not in time_ids
        ]
        rows[code] = (
            code,
            str(item.get("label") or code),
            item.get("updated"),
            frequency,
            time_label,
            first,
            last,
            period_count,
            json.dumps(labels, ensure_ascii=False),
            1 if (item.get("extension") or {}).get("exceptional") else 0,
            None,
            None,
            None,
        )
    if not rows:
        raise CatalogError("The PxStat catalog was empty.")
    return list(rows.values())


def fts_query(q, any_term=False):
    terms = re.findall(r"\w+", q or "")
    if not terms:
        return None
    joiner = " OR " if any_term else " "
    return joiner.join('"{}"*'.format(term) for term in terms[:20])


def clean_note(text):
    """Convert PxStat's BBCode-style notes into plain text."""
    text = re.sub(r"\[url=([^\]]+)\](.*?)\[/url\]", r"\2 (\1)", text or "", flags=re.S)
    text = re.sub(r"\[/?[a-zA-Z]+(?:=[^\]]*)?\]", "", text)
    return re.sub(r"[ \t]+", " ", text).strip()


def parse_metadata(code, data, language="en"):
    """Summarise a ReadMetadata JSON-stat response."""
    if not isinstance(data, dict) or not isinstance(data.get("dimension"), dict):
        raise CatalogError(f"Unexpected metadata for {code} from PxStat.")
    extension = data.get("extension") or {}
    role = data.get("role") or {}
    ids = data.get("id") or list(data["dimension"])
    sizes = data.get("size") or []
    dimensions = []
    statistics = []
    for position, key in enumerate(ids):
        dimension = data["dimension"].get(key) or {}
        category = dimension.get("category") or {}
        index = category.get("index") or []
        if isinstance(index, dict):
            index = sorted(index, key=index.get)
        labels = category.get("label") or {}
        size = sizes[position] if position < len(sizes) else len(index)
        kind = (
            "time"
            if key in (role.get("time") or [])
            else "metric"
            if key in (role.get("metric") or [])
            else "classification"
        )
        values = [labels.get(value, value) for value in index]
        label = dimension.get("label") or key
        entry = {
            "id": key,
            "label": label,
            "role": kind,
            "size": size,
            # CSV exports have a code column named after the dimension ID and
            # a column named after its label, plus " Label" for the metric.
            "csv_columns": [key, label + " Label" if kind == "metric" else label],
        }
        if kind == "time" and values:
            entry["first"] = values[0]
            entry["last"] = values[-1]
        else:
            entry["values"] = values[:12]
            if len(values) > 12:
                entry["more_values"] = len(values) - 12
        dimensions.append(entry)
        if kind == "metric":
            units = category.get("unit") or {}
            for value in index:
                statistics.append(
                    {
                        "code": value,
                        "label": labels.get(value, value),
                        "unit": (units.get(value) or {}).get("label"),
                    }
                )
    expected_rows = math.prod(sizes) if sizes and all(isinstance(s, int) for s in sizes) else None
    notes = [clean_note(note) for note in data.get("note") or [] if isinstance(note, str)]
    subject = extension.get("subject") or {}
    product = extension.get("product") or {}
    return {
        "code": code,
        "title": data.get("label") or code,
        "updated": data.get("updated"),
        "subject": subject.get("value"),
        "product": product.get("value"),
        "official": extension.get("official"),
        "experimental": extension.get("experimental"),
        "archived": extension.get("archive"),
        "reasons": extension.get("reasons") or [],
        "expected_rows": expected_rows,
        "statistics": statistics[:40],
        "dimensions": dimensions,
        "notes": [note for note in notes if note],
        "page_url": page_url(code),
        "csv_url": csv_url(code, language),
        "csv_columns": [c for d in dimensions for c in d["csv_columns"]] + ["UNIT", "VALUE"],
        "suggested_names": suggested_names(dimensions),
        "license": LICENSE,
        "license_url": LICENSE_URL,
    }


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_") or "column"


def suggested_names(dimensions):
    """Map CSV columns such as TLIST(M1) and C02803V03373 to snake_case names."""
    names = {}
    used = set()

    def add(column, name):
        base, n = name, 2
        while name in used:
            name, n = f"{base}_{n}", n + 1
        used.add(name)
        names[column] = name

    for dimension in dimensions:
        code_column, label_column = dimension["csv_columns"]
        base = "statistic" if dimension["role"] == "metric" else slug(dimension["label"])
        add(label_column, base)
        add(code_column, base + "_code")
    add("UNIT", "unit")
    add("VALUE", "value")
    return names


def format_row(row, language="en"):
    code = row["code"]
    frequency = row["frequency"]
    return {
        "code": code,
        "title": row["title"],
        "updated": row["updated"],
        "frequency": FREQUENCIES.get(frequency, frequency),
        "frequency_code": frequency,
        "time_label": row["time_label"],
        "first_period": row["first_period"],
        "last_period": row["last_period"],
        "period_count": row["period_count"],
        "dimensions": json.loads(row["dimensions"] or "[]"),
        "exceptional": bool(row["exceptional"]),
        "theme": row["theme"],
        "subject": row["subject"],
        "product": row["product"],
        "page_url": page_url(code),
        "csv_url": csv_url(code, language),
        "table_name": table_name(code, row["title"]),
    }


def parse_navigation(data):
    """Return [(theme code, theme name)] from Navigation_API.Read."""
    try:
        return [(t["ThmCode"], t["ThmValue"]) for t in data["result"]]
    except (KeyError, TypeError):
        raise CatalogError("Unexpected navigation response from PxStat.") from None


def parse_theme(data):
    """Return topic rows from a Navigation_API.Search response for one theme."""
    rows = []
    for item in (data or {}).get("result") or []:
        code = item.get("MtrCode")
        if valid_code(code):
            rows.append((code, item.get("ThmValue"), item.get("SbjValue"), item.get("PrcValue")))
    return rows


async def jsonrpc(method, params, timeout=120.0):
    payload = {"jsonrpc": "2.0", "method": method, "params": params}
    try:
        status, body = await http_request("POST", JSONRPC_URL, payload, timeout=timeout)
    except Exception as ex:
        raise CatalogError(f"Could not reach PxStat: {ex}") from None
    if status != 200:
        raise CatalogError(f"PxStat returned HTTP {status}.")
    return body


@dataclass
class Catalog:
    datasette: object
    language: str = "en"
    max_age: float = 24 * 3600
    _refreshing: asyncio.Task | None = None
    _enriching: asyncio.Task | None = None
    _last_error: str | None = None
    _details: dict = field(default_factory=dict)
    _schema_ready: bool = False

    @property
    def db(self):
        return self.datasette.get_internal_database()

    async def ensure_schema(self):
        if self._schema_ready:
            return

        def migrate(conn):
            exists = conn.execute(
                "select 1 from sqlite_master where name = 'pxstat_search_state'"
            ).fetchone()
            current = conn.execute(
                "select 1 from pragma_table_info('pxstat_search_state') "
                "where name = 'topics_fetched_at'"
            ).fetchone()
            if exists and not current:
                # Drop a cache created by an older version. It is rebuilt on demand.
                conn.executescript(DROP_SCHEMA)
            conn.executescript(SCHEMA)

        await self.db.execute_write_fn(migrate)
        self._schema_ready = True

    async def state(self):
        await self.ensure_schema()
        row = (
            await self.db.execute("select * from pxstat_search_state where id = 1")
        ).first()
        return dict(row) if row else None

    async def status(self):
        state = await self.state() or {}
        return {
            "language": self.language,
            "table_count": state.get("table_count") or 0,
            "fetched_at": state.get("fetched_at"),
            "topics_fetched_at": state.get("topics_fetched_at"),
            "refreshing": bool(self._refreshing and not self._refreshing.done()),
            "loading_topics": bool(self._enriching and not self._enriching.done()),
        }

    async def refresh(self):
        """Download the catalog and replace the cached copy."""
        body = await jsonrpc(
            "PxStat.Data.Cube_API.ReadCollection", {"language": self.language}
        )

        def parse():
            try:
                return parse_collection(json.loads(body))
            except ValueError:
                raise CatalogError("PxStat returned invalid JSON.") from None

        rows = await asyncio.to_thread(parse)
        await self.ensure_schema()
        language = self.language

        def write(conn):
            with conn:
                previous = conn.execute(
                    "select language from pxstat_search_state where id = 1"
                ).fetchone()
                if previous and previous[0] != language:
                    conn.execute("delete from pxstat_search_topics")
                    conn.execute("update pxstat_search_state set topics_fetched_at = null")
                conn.execute("delete from pxstat_search_tables")
                conn.executemany(
                    "insert into pxstat_search_tables values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    rows,
                )
                conn.execute(APPLY_TOPICS)
                conn.execute(
                    "insert into pxstat_search_fts(pxstat_search_fts) values ('rebuild')"
                )
                conn.execute(
                    "insert into pxstat_search_state (id, language, fetched_at, table_count) "
                    "values (1, ?, ?, ?) on conflict (id) do update set "
                    "language = excluded.language, fetched_at = excluded.fetched_at, "
                    "table_count = excluded.table_count",
                    [language, time.time(), len(rows)],
                )

        await self.db.execute_write_fn(write)
        state = await self.state()
        if not state.get("topics_fetched_at") or (
            time.time() - state["topics_fetched_at"] > self.max_age
        ):
            self.load_topics_in_background()
        return len(rows)

    async def load_topics(self):
        """Fetch theme, subject and product for every table, one theme at a time."""
        body = await jsonrpc(
            "PxStat.System.Navigation.Navigation_API.Read",
            {"LngIsoCode": self.language},
            timeout=60.0,
        )
        try:
            themes = parse_navigation(json.loads(body))
        except ValueError:
            raise CatalogError("PxStat returned invalid JSON.") from None
        failed = False
        seen = set()
        for code, _ in themes:
            try:
                body = await jsonrpc(
                    "PxStat.System.Navigation.Navigation_API.Search",
                    {"LngIsoCode": self.language, "ThmCode": code},
                    timeout=600.0,
                )
                rows = await asyncio.to_thread(lambda: parse_theme(json.loads(body)))
            except (CatalogError, ValueError):
                failed = True
                continue
            # A table can appear under several themes. Keep the first one.
            rows = [row for row in rows if row[0] not in seen]
            seen.update(row[0] for row in rows)

            def write(conn, rows=rows):
                with conn:
                    conn.executemany(
                        "insert or replace into pxstat_search_topics values (?,?,?,?)", rows
                    )
                    conn.execute(APPLY_TOPICS)
                    conn.execute(
                        "insert into pxstat_search_fts(pxstat_search_fts) values ('rebuild')"
                    )

            await self.db.execute_write_fn(write)
        if not failed:
            await self.db.execute_write(
                "update pxstat_search_state set topics_fetched_at = ? where id = 1",
                [time.time()],
            )

    def load_topics_in_background(self):
        if self._enriching and not self._enriching.done():
            return self._enriching

        async def run():
            try:
                await self.load_topics()
            except CatalogError:
                pass

        self._enriching = asyncio.get_running_loop().create_task(run())
        return self._enriching

    def refresh_in_background(self):
        if self._refreshing and not self._refreshing.done():
            return self._refreshing

        async def run():
            try:
                await self.refresh()
                self._last_error = None
            except CatalogError as ex:
                # Keep serving any cached catalog. The next search retries.
                self._last_error = str(ex)

        self._refreshing = asyncio.get_running_loop().create_task(run())
        return self._refreshing

    async def ensure(self):
        """Make sure a catalog is available, refreshing a stale one in the background."""
        state = await self.state()
        if not state or not state["table_count"] or state["language"] != self.language:
            # Concurrent first searches share a single download.
            await asyncio.shield(self.refresh_in_background())
            state = await self.state()
            if not state or not state["table_count"] or state["language"] != self.language:
                raise CatalogError(self._last_error or "The PxStat catalog is not available.")
            return
        if time.time() - state["fetched_at"] > self.max_age:
            self.refresh_in_background()

    async def subjects(self):
        """Themes and subjects with table counts, once topics have loaded."""
        await self.ensure()
        rows = (
            await self.db.execute(
                "select theme, subject, count(*) as n from pxstat_search_tables "
                "where subject is not null group by theme, subject order by theme, subject"
            )
        ).rows
        themes = {}
        for row in rows:
            themes.setdefault(row["theme"], []).append(
                {"subject": row["subject"], "count": row["n"]}
            )
        return [{"theme": theme, "subjects": subjects} for theme, subjects in themes.items()]

    async def search(
        self,
        q="",
        *,
        frequency=None,
        subject=None,
        updated_since=None,
        order="relevance",
        limit=20,
        offset=0,
    ):
        await self.ensure()
        q = (q or "").strip()[:250]
        limit = max(1, min(int(limit), MAX_LIMIT))
        offset = max(0, int(offset))
        if order not in ORDERS:
            order = "relevance"
        if order == "relevance" and not q:
            order = "updated"
        where = []
        params = {}
        if frequency:
            if frequency not in FREQUENCIES:
                lookup = {v.lower(): k for k, v in FREQUENCIES.items()}
                frequency = lookup.get(str(frequency).lower(), frequency)
            where.append("t.frequency = :frequency")
            params["frequency"] = frequency
        if subject:
            where.append("(t.subject = :subject or t.product = :subject or t.theme = :subject)")
            params["subject"] = str(subject)
        if updated_since:
            where.append("t.updated >= :updated_since")
            params["updated_since"] = str(updated_since)
        orders = {
            "relevance": "(t.code = :exact) desc, bm25(pxstat_search_fts, 10.0, 5.0, 1.0, 1.0, 2.0), t.updated desc",
            "updated": "t.updated desc, t.code",
            "oldest": "t.updated, t.code",
            "code": "t.code",
            "title": "t.title collate nocase, t.code",
            "periods": "t.period_count desc, t.code",
        }
        params.update({"exact": q.upper(), "limit": limit, "offset": offset})
        match = "all"
        for any_term in (False, True):
            query = fts_query(q, any_term)
            clauses = list(where)
            if query:
                clauses.append("pxstat_search_fts match :query")
                params["query"] = query
                source = (
                    "pxstat_search_fts join pxstat_search_tables t "
                    "on t.rowid = pxstat_search_fts.rowid"
                )
            else:
                source = "pxstat_search_tables t"
            order_by = orders["updated" if order == "relevance" and not query else order]
            where_sql = (" where " + " and ".join(clauses)) if clauses else ""
            total = (
                await self.db.execute(f"select count(*) from {source}{where_sql}", params)
            ).single_value()
            if total or not query or any_term or len(re.findall(r"\w+", q)) < 2:
                break
            # No table matched every word. Fall back to tables matching any word.
            match = "any"
        rows = (
            await self.db.execute(
                f"select t.* from {source}{where_sql} order by {order_by} "
                "limit :limit offset :offset",
                params,
            )
        ).rows
        return {
            "q": q,
            "match": match if q else None,
            "order": order,
            "total": total,
            "offset": offset,
            "limit": limit,
            "results": [format_row(row, self.language) for row in rows],
        }

    async def get(self, code):
        """Return one table from the cached catalog, or None."""
        await self.ensure()
        row = (
            await self.db.execute(
                "select * from pxstat_search_tables where code = ? collate nocase",
                [code],
            )
        ).first()
        return format_row(row, self.language) if row else None

    async def details(self, code):
        """Fetch and cache a table's metadata, including the exact row count."""
        if not valid_code(code):
            raise CatalogError("Use a PxStat table code such as HPM09.")
        code = code.upper()
        cached = self._details.get(code)
        if cached and time.time() - cached[0] < DETAILS_TTL:
            return cached[1]
        url = METADATA_URL.format(code=code, language=self.language)
        try:
            status, body = await http_request("GET", url, timeout=30.0)
        except Exception as ex:
            raise CatalogError(f"Could not reach PxStat: {ex}") from None
        if status == 404:
            raise CatalogError(f"PxStat has no table {code}.")
        if status != 200:
            raise CatalogError(f"PxStat returned HTTP {status} for {code}.")
        try:
            data = json.loads(body)
        except ValueError:
            raise CatalogError(f"PxStat returned invalid metadata for {code}.") from None
        result = parse_metadata(code, data, self.language)
        if len(self._details) >= DETAILS_CACHE_SIZE:
            self._details.pop(next(iter(self._details)))
        self._details[code] = (time.time(), result)
        return result


def import_params(table, *, existing=False, expected_rows=None, language="en"):
    """Build the #import-from-url parameters for a catalog or metadata entry."""
    params = {
        "url": csv_url(table["code"], language),
        "format": "csv",
        "metadata.title": f"{table['code']}: {table['title']}",
        "metadata.source": SOURCE,
        "metadata.source_url": page_url(table["code"]),
        "metadata.license": LICENSE,
        "metadata.license_url": LICENSE_URL,
    }
    if not existing:
        params["table_name"] = table_name(table["code"], table["title"])
    if expected_rows:
        params["expected_rows"] = str(expected_rows)
    return params
