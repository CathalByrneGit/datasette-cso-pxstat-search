"""Search PxStat catalogs and hand a table's CSV export to Import from URL."""

from urllib.parse import urlencode

from datasette import Forbidden, Response, hookimpl
from datasette_import_from_url.errors import ImportProblem
from datasette_import_from_url.permissions import authorized

from .catalog import FREQUENCIES, ORDERS, Catalogs, CatalogError, import_params
from .portals import PortalError, configured_portals, host_for

MAX_SELECTED_PORTALS = 5

PLUGIN = "datasette-pxstat-search"
PATH = "/-/pxstat-search"


def plugin_config(datasette):
    return datasette.plugin_config(PLUGIN) or {}


def get_catalogs(datasette):
    catalogs = getattr(datasette, "_pxstat_search", None)
    if catalogs is None:
        config = plugin_config(datasette)
        try:
            max_age = max(float(config.get("max_age_hours", 24)), 0.0) * 3600
        except (TypeError, ValueError):
            max_age = 24 * 3600
        catalogs = Catalogs(datasette, configured_portals(config), max_age=max_age)
        datasette._pxstat_search = catalogs
    return catalogs


async def can_import(ds, actor, database, table=None):
    try:
        await authorized(ds, actor, database, table, use=False)
    except ImportProblem:
        return False
    return True


async def can_add_portals(datasette, actor):
    """Portals added by URL make the server fetch from new hosts.

    Allow that only for actors who may already make the server fetch URLs.
    """
    if not plugin_config(datasette).get("custom_portals", True):
        return False
    for database in datasette.databases:
        if await can_import(datasette, actor, database):
            return True
    return False


def action(ds, **params):
    return {
        "label": "Search PxStat",
        "description": "Find a CSO, NISRA or other PxStat table to import into this table."
        if "table" in params
        else "Find a CSO, NISRA or other PxStat table to import as a new table.",
        "href": ds.urls.path(PATH) + ("?" + urlencode(params) if params else ""),
    }


@hookimpl
def startup(datasette):
    async def inner():
        catalogs = get_catalogs(datasette)
        await catalogs.ensure_schema()
        prefetch = plugin_config(datasette).get("prefetch")
        if prefetch:
            hosts = catalogs.portals if prefetch is True else prefetch
            for host in hosts:
                portal = catalogs.known(host)
                if portal and portal.api and not await catalogs.state(portal):
                    catalogs.refresh_in_background(portal)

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
        (f"^{PATH}/portals\\.json$", portals_json),
        (f"^{PATH}/tables/(?P<code>[A-Za-z0-9]{{1,40}})\\.json$", table_json),
    ]


@hookimpl
def register_agent_tools(datasette):
    # This hook is defined by the optional datasette-agent plugin.
    from .agent_tools import get_agent_tools

    return get_agent_tools()


class BadRequest(Exception):
    pass


async def resolve_portals(datasette, actor, values, default="first"):
    """Turn portal parameters into a list of Portals, without duplicates.

    values is a host or URL, or a list of them. With none, use the first
    featured portal (default="first") or every featured portal
    (default="featured", for finding which portal holds a table code).
    """
    catalogs = get_catalogs(datasette)
    if isinstance(values, str):
        values = [values]
    values = [v for v in (values or []) if v and v.strip()]
    if not values:
        featured = catalogs.featured()
        if not featured:
            raise BadRequest("No PxStat portal is configured. Pass a portal URL.")
        return featured if default == "featured" else featured[:1]
    if len(values) > MAX_SELECTED_PORTALS:
        raise BadRequest(f"Search at most {MAX_SELECTED_PORTALS} portals at once.")
    portals = []
    for value in values:
        host = host_for(value)
        if host is None:
            raise BadRequest("Enter a PxStat portal URL such as https://data.nisra.gov.uk.")
        allow_custom = host in catalogs.portals or await can_add_portals(datasette, actor)
        if not allow_custom and not catalogs.known(host):
            raise BadRequest(
                "You need permission to import from a URL to search other PxStat portals."
            )
        try:
            portal = await catalogs.portal(host, allow_custom=allow_custom)
        except PortalError as ex:
            raise BadRequest(str(ex)) from None
        if portal not in portals:
            portals.append(portal)
    return portals


def get_only(request):
    if request.method != "GET":
        return Response.text("GET required", status=405, headers={"Allow": "GET"})
    return None


async def check_view(datasette, request):
    if not await datasette.allowed(action="view-instance", actor=request.actor):
        raise Forbidden("view-instance")


def error(message, status=400):
    return Response.json({"ok": False, "error": message}, status=status)


async def search_page(datasette, request):
    if response := get_only(request):
        return response
    database = request.args.get("database")
    table = request.args.get("table")
    if table is not None:
        if not database or not await can_import(datasette, request.actor, database, table):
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
            raise Forbidden("You need a writable database and permission to import from a URL.")
    catalogs = get_catalogs(datasette)
    html = await datasette.render_template(
        "pxstat_search.html",
        {
            "database": database,
            "table": table,
            "destinations": destinations,
            "frequencies": FREQUENCIES,
            "portals": catalogs.featured(),
            "custom_portals": await can_add_portals(datasette, request.actor),
            "api": datasette.urls.path(PATH),
        },
        request=request,
        view_name="pxstat-search",
    )
    return Response.html(html, headers={"Cache-Control": "no-store"})


async def search_json(datasette, request):
    if response := get_only(request):
        return response
    await check_view(datasette, request)
    args = request.args
    order = args.get("order") or "relevance"
    if order not in ORDERS:
        return error("Unknown order.")
    try:
        limit = max(1, min(int(args.get("limit") or 20), 50))
        page = max(1, int(args.get("page") or 1))
    except ValueError:
        return error("limit and page must be integers.")
    catalogs = get_catalogs(datasette)
    try:
        portals = await resolve_portals(datasette, request.actor, args.getlist("portal"))
        data = await catalogs.search(
            portals,
            args.get("q", ""),
            frequency=args.get("frequency") or None,
            subject=args.get("subject") or None,
            updated_since=args.get("updated_since") or None,
            order=order,
            limit=limit,
            offset=(page - 1) * limit,
        )
    except BadRequest as ex:
        return error(str(ex))
    except CatalogError as ex:
        return error(str(ex), status=502)
    by_host = {p.host: p for p in portals}
    copyrights = {p.host: await catalogs.copyright(p) for p in portals}
    for result in data["results"]:
        portal = by_host[result["portal"]]
        result["import"] = import_params(result, portal, copyright=copyrights[portal.host])
    data["page"] = page
    data["portals"] = await catalogs.status(portals)
    data["ok"] = True
    return Response.json(data, headers={"Cache-Control": "no-store"})


async def subjects_json(datasette, request):
    if response := get_only(request):
        return response
    await check_view(datasette, request)
    catalogs = get_catalogs(datasette)
    try:
        portals = await resolve_portals(datasette, request.actor, request.args.getlist("portal"))
        themes = await catalogs.subjects(portals)
    except BadRequest as ex:
        return error(str(ex))
    except CatalogError as ex:
        return error(str(ex), status=502)
    return Response.json(
        {"ok": True, "themes": themes, "portals": await catalogs.status(portals)},
        headers={"Cache-Control": "no-store"},
    )


async def portals_json(datasette, request):
    if response := get_only(request):
        return response
    await check_view(datasette, request)
    catalogs = get_catalogs(datasette)
    return Response.json(
        {
            "ok": True,
            "portals": await catalogs.status(list(catalogs.portals.values())),
            "custom_portals": await can_add_portals(datasette, request.actor),
        }
    )


async def table_json(datasette, request):
    if response := get_only(request):
        return response
    await check_view(datasette, request)
    catalogs = get_catalogs(datasette)
    code = request.url_vars["code"]
    try:
        portals = await resolve_portals(
            datasette, request.actor, request.args.getlist("portal"), default="featured"
        )
        if len(portals) > 1:
            found = await catalogs.find(portals, code)
            if not found:
                return error(f"No table {code.upper()} in this site's PxStat portals.", 404)
            portals = [catalogs.known(found[0]["portal"])]
        details = await catalogs.details(portals[0], code)
    except BadRequest as ex:
        return error(str(ex))
    except CatalogError as ex:
        return error(str(ex), status=404 if "has no table" in str(ex) else 502)
    return Response.json(dict(ok=True, **details))
