"""Optional Datasette Agent tools for finding CSO PxStat tables and proposing imports."""

import json
from importlib.resources import files
from urllib.parse import urlencode

from datasette_agent.tools import AgentTool
from datasette_import_from_url.agent_tools import show_import_url_form
from markupsafe import Markup

from .catalog import FREQUENCIES, CatalogError, import_params, valid_code

MODEL_OUTPUT_CHARS = 10_000


def get_agent_tools():
    return [
        AgentTool(
            name="cso_pxstat_docs",
            description=(
                "Learn how to find Central Statistics Office (Ireland) PxStat tables "
                "and suggest importing them. Read this before the other cso_pxstat tools."
            ),
            input_schema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            fn=cso_pxstat_docs,
        ),
        AgentTool(
            name="search_cso_pxstat",
            description=(
                "Search the catalog of about 13,000 CSO Ireland PxStat tables by keyword. "
                "Matches words in table codes, titles and dimension names, with stemming, "
                "so 'house prices' finds 'Residential Property Price Index'. Returns table "
                "codes, titles, frequency, time coverage and dimensions. Leave q empty and "
                "order by 'updated' to see recently published tables."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "q": {
                        "type": "string",
                        "description": "Keywords or a table code, e.g. 'rent dublin' or 'HPM09'",
                    },
                    "frequency": {
                        "type": "string",
                        "enum": list(FREQUENCIES.values()),
                        "description": "Only tables with this time frequency",
                    },
                    "updated_since": {
                        "type": "string",
                        "description": "Only tables updated on or after this ISO date, e.g. 2026-01-01",
                    },
                    "order": {
                        "type": "string",
                        "enum": ["relevance", "updated", "oldest", "code", "title", "periods"],
                        "description": "Default relevance, or updated when q is empty",
                    },
                    "limit": {"type": "integer", "minimum": 1, "maximum": 25},
                    "offset": {"type": "integer", "minimum": 0},
                },
                "additionalProperties": False,
            },
            fn=search_cso_pxstat,
        ),
        AgentTool(
            name="cso_pxstat_table_details",
            description=(
                "Fetch metadata for one PxStat table by code: subject, dimensions with "
                "example values, statistics and units, notes, the exact CSV column names, "
                "suggested snake_case column names and the number of rows an import will create."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "Table code, e.g. HPM09"},
                },
                "required": ["code"],
                "additionalProperties": False,
            },
            fn=cso_pxstat_table_details,
        ),
        AgentTool(
            name="show_cso_pxstat_import_form",
            description=(
                "Open the Import from URL dialog prefilled with a PxStat table's full CSV "
                "export, table metadata, license and row count, for the user to review. "
                "Does not fetch or import anything. Pass table to add rows to an existing "
                "table, or omit it to create a new table."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "database": {"type": "string", "description": "Writable database"},
                    "code": {"type": "string", "description": "PxStat table code"},
                    "table": {
                        "type": "string",
                        "description": "Existing table to import into",
                    },
                    "table_name": {
                        "type": "string",
                        "description": "New table name. Defaults to the code plus title words.",
                    },
                    "name": {
                        "type": "object",
                        "additionalProperties": {"type": "string"},
                        "description": (
                            "CSV column to destination column names. Use suggested_names "
                            "from cso_pxstat_table_details."
                        ),
                    },
                    "type": {
                        "type": "object",
                        "additionalProperties": {
                            "type": "string",
                            "enum": ["text", "integer", "float"],
                        },
                        "description": "CSV column to new column types",
                    },
                    "skip": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "CSV columns to omit",
                    },
                },
                "required": ["database", "code"],
                "additionalProperties": False,
            },
            fn=show_cso_pxstat_import_form,
        ),
    ]


def catalog(datasette):
    from . import get_catalog

    return get_catalog(datasette)


def problem(message):
    return json.dumps({"ok": False, "error": message})


async def cso_pxstat_docs(datasette, actor):
    guide = files(__package__).joinpath("agent_guide.md").read_text(encoding="utf-8")
    return json.dumps({"ok": True, "guide": guide})


def compact(result):
    entry = {
        "code": result["code"],
        "title": result["title"],
        "frequency": result["frequency"],
        "time": result["time_label"],
        "from": result["first_period"],
        "to": result["last_period"],
        "periods": result["period_count"],
        "dimensions": result["dimensions"],
        "updated": (result["updated"] or "")[:10] or None,
    }
    if result["exceptional"]:
        entry["exceptional"] = True
    return {k: v for k, v in entry.items() if v not in (None, [], "")}


async def search_cso_pxstat(
    datasette,
    actor,
    q="",
    frequency=None,
    updated_since=None,
    order="relevance",
    limit=10,
    offset=0,
):
    try:
        data = await catalog(datasette).search(
            q,
            frequency=frequency,
            updated_since=updated_since,
            order=order,
            limit=min(int(limit), 25),
            offset=offset,
        )
    except (CatalogError, ValueError, TypeError) as ex:
        return problem(str(ex))
    result = {
        "ok": True,
        "total": data["total"],
        "offset": data["offset"],
        "results": [],
    }
    if data["match"] == "any":
        result["note"] = "No table matched every word. Showing tables matching any word."
    size = len(json.dumps(result))
    for row in data["results"]:
        entry = compact(row)
        size += len(json.dumps(entry)) + 1
        if size > MODEL_OUTPUT_CHARS:
            result["truncated"] = True
            break
        result["results"].append(entry)
    if not data["total"]:
        result["message"] = "No tables found. Try fewer or different words."
    return json.dumps(result, ensure_ascii=False)


async def cso_pxstat_table_details(datasette, actor, code):
    try:
        details = await catalog(datasette).details(code)
    except CatalogError as ex:
        return problem(str(ex))
    result = dict(ok=True, **details)
    result.pop("license_url", None)
    text = json.dumps(result, ensure_ascii=False)
    if len(text) > MODEL_OUTPUT_CHARS:
        for dimension in result["dimensions"]:
            dimension.pop("values", None)
        result["notes"] = [note[:500] for note in result["notes"]][:5]
        text = json.dumps(result, ensure_ascii=False)
    return text


async def show_cso_pxstat_import_form(
    datasette,
    actor,
    *,
    database,
    code,
    table=None,
    table_name=None,
    name=None,
    type=None,
    skip=None,
    context=None,
):
    if not valid_code(code):
        return problem("Use a PxStat table code such as HPM09.")
    cat = catalog(datasette)
    details = None
    try:
        entry = await cat.get(code)
    except CatalogError:
        entry = None
    try:
        details = await cat.details(code)
    except CatalogError as ex:
        if entry is None:
            return problem(str(ex))
    entry = entry or details
    params = import_params(
        entry,
        existing=table is not None,
        expected_rows=details and details["expected_rows"],
        language=cat.language,
    )
    arguments = {"database": database, "url": params.pop("url"), "format": "csv"}
    if table is not None:
        arguments["table"] = table
    else:
        arguments["table_name"] = table_name or params.get("table_name")
    params.pop("table_name", None)
    params.pop("format")
    for key, value in (("name", name), ("type", type), ("skip", skip)):
        if value:
            arguments[key] = value
    # Import from URL validates the destination, permissions and column options.
    result = json.loads(
        await show_import_url_form(datasette, actor, context=context, **arguments)
    )
    if not result.get("ok"):
        return json.dumps(result)
    path = result["path"] + "&" + urlencode(params)
    destination = table or arguments["table_name"]
    rows = details and details["expected_rows"]
    html = Markup(
        '<p><a data-agent-panel-link href="{}"><strong>Review import of {}</strong></a>'
        " · {} / {}<br><small>{}{}. Click Preview rows, then Start import.</small></p>"
    ).format(
        path,
        entry["code"],
        database,
        destination,
        entry["title"],
        f" · {rows:,} rows" if rows else "",
    )
    out = {
        "ok": True,
        "path": path,
        "expected_rows": rows,
        "_html": str(html),
        "message": result["message"],
    }
    if "_panel_url" in result:
        out["_panel_url"] = path
    return json.dumps(out)
