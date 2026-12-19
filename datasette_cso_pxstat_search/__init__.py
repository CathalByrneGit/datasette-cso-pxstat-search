"""Search the CSO PxStat catalog and hand a table's CSV export to Import from URL."""

from urllib.parse import urlencode

from datasette import Forbidden, Response, hookimpl
from datasette_import_from_url.errors import ImportProblem
from datasette_import_from_url.permissions import authorized

from .catalog import (
    FREQUENCIES,
    LANGUAGES,
    ORDERS,
    Catalog,
    CatalogError,
    import_params,
)

PLUGIN = "datasette-cso-pxstat-search"
PATH = "/-/pxstat-search"


def get_catalog(datasette):
    catalog = getattr(datasette, "_pxstat_search_catalog", None)
    if catalog is None:
        config = datasette.plugin_config(PLUGIN) or {}
        language = config.get("language", "en")
        if language not in LANGUAGES:
            language = "en"
        hours = config.get("max_age_hours", 24)
        try:
            max_age = max(float(hours), 0.0) * 3600
        except (TypeError, ValueError):
            max_age = 24 * 3600
        catalog = Catalog(datasette, language=language, max_age=max_age)
        datasette._pxstat_search_catalog = catalog
    return catalog


async def can_import(ds, actor, database, table=None):
    try:
        await authorized(ds, actor, database, table, use=False)
    except ImportProblem:
        return False
    return True


def action(ds, **params):
    return {
        "label": "Search CSO PxStat",
        "description": "Find a CSO table to import into this table."
        if "table" in params
        else "Find a Central Statistics Office (Ireland) table to import as a new table.",
        "href": ds.urls.path(PATH) + ("?" + urlencode(params) if params else ""),
    }


@hookimpl
def startup(datasette):
    async def inner():
        catalog = get_catalog(datasette)
        await catalog.ensure_schema()
        if (datasette.plugin_config(PLUGIN) or {}).get("prefetch"):
            state = await catalog.state()
            if not state or not state["table_count"]:
                catalog.refresh_in_background()

    return inner


@hookimpl
def homepage_actions(datasette, actor):
    async def actions():
        for database in datasette.databases:
            if await can_import(datasette, actor, database):
                return [action(datasette)]
        return []

    return actions


@hookimpl
def database_actions(datasette, actor, database):
    async def actions():
        if await can_import(datasette, actor, database):
            return [action(datasette, database=database)]
        return []

    return actions


@hookimpl
def table_actions(datasette, actor, database, table):
    async def actions():
        if await can_import(datasette, actor, database, table):
            return [action(datasette, database=database, table=table)]
        return []

    return actions


@hookimpl
def register_routes():
    return [
        (f"^{PATH}$", search_page),
        (f"^{PATH}/search\\.json$", search_json),
        (f"^{PATH}/subjects\\.json$", subjects_json),
        (f"^{PATH}/tables/(?P<code>[A-Za-z0-9]{{1,20}})\\.json$", table_json),
    ]


@hookimpl
def register_agent_tools(datasette):
    # This hook is defined by the optional datasette-agent plugin.
    from .agent_tools import get_agent_tools

    return get_agent_tools()


def get_only(request):
    if request.method != "GET":
        return Response.text("GET required", status=405, headers={"Allow": "GET"})
    return None


async def search_page(datasette, request):
    if response := get_only(request):
        return response
    database = request.args.get("database")
    table = request.args.get("table")
    if table is not None:
        if not database or not await can_import(
            datasette, request.actor, database, table
        ):
            raise Forbidden("You cannot import into this table.")
        destinations = {database: datasette.urls.table(database, table)}
    else:
        destinations = {
            name: datasette.urls.database(name)
            for name in datasette.databases
            if await can_import(datasette, request.actor, name)
        }
        if database is None:
            database = next(iter(destinations), None)
        if database not in destinations:
            raise Forbidden(
                "You need a writable database and permission to import from a URL."
            )
    html = await datasette.render_template(
        "pxstat_search.html",
        {
            "database": database,
            "table": table,
            "destinations": destinations,
            "frequencies": FREQUENCIES,
            "api": datasette.urls.path(PATH),
        },
        request=request,
        view_name="pxstat-search",
    )
    return Response.html(html, headers={"Cache-Control": "no-store"})


def error(message, status=400):
    return Response.json({"ok": False, "error": message}, status=status)


async def search_json(datasette, request):
    if response := get_only(request):
        return response
    if not await datasette.allowed(action="view-instance", actor=request.actor):
        raise Forbidden("view-instance")
    args = request.args
    order = args.get("order") or "relevance"
    if order not in ORDERS:
        return error("Unknown order.")
    try:
        limit = int(args.get("limit") or 20)
        page = int(args.get("page") or 1)
    except ValueError:
        return error("limit and page must be integers.")
    limit = max(1, min(limit, 50))
    page = max(1, page)
    catalog = get_catalog(datasette)
    try:
        data = await catalog.search(
            args.get("q", ""),
            frequency=args.get("frequency") or None,
            subject=args.get("subject") or None,
            updated_since=args.get("updated_since") or None,
            order=order,
            limit=limit,
            offset=(page - 1) * limit,
        )
    except CatalogError as ex:
        return error(str(ex), status=502)
    for result in data["results"]:
        result["import"] = import_params(result, language=catalog.language)
    data["page"] = page
    data["catalog"] = await catalog.status()
    data["ok"] = True
    return Response.json(data, headers={"Cache-Control": "no-store"})


async def subjects_json(datasette, request):
    if response := get_only(request):
        return response
    if not await datasette.allowed(action="view-instance", actor=request.actor):
        raise Forbidden("view-instance")
    catalog = get_catalog(datasette)
    try:
        themes = await catalog.subjects()
    except CatalogError as ex:
        return error(str(ex), status=502)
    return Response.json(
        {"ok": True, "themes": themes, "catalog": await catalog.status()},
        headers={"Cache-Control": "no-store"},
    )


async def table_json(datasette, request):
    if response := get_only(request):
        return response
    if not await datasette.allowed(action="view-instance", actor=request.actor):
        raise Forbidden("view-instance")
    try:
        details = await get_catalog(datasette).details(request.url_vars["code"])
    except CatalogError as ex:
        return error(str(ex), status=404 if "has no table" in str(ex) else 502)
    return Response.json(dict(ok=True, **details))
