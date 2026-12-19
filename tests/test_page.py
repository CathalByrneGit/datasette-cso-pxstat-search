import re
from html import unescape
from urllib.parse import parse_qs, urlsplit

import pytest

from conftest import ROOT

SEARCH = "/-/pxstat-search"


async def test_plugin_is_installed(ds):
    response = await ds.client.get("/-/plugins.json")
    assert "datasette-cso-pxstat-search" in {p["name"] for p in response.json()}


@pytest.mark.parametrize(
    "actor,can_create,can_append",
    [
        (ROOT, True, True),
        ({"id": "editor"}, True, True),
        ({"id": "append"}, False, True),
        ({"id": "write-only"}, False, False),
        ({"id": "no-insert"}, False, False),
        (None, False, False),
    ],
)
async def test_menu_and_direct_url_permissions(ds, actor, can_create, can_append):
    homepage = await ds.client.get("/", actor=actor)
    assert ("Search CSO PxStat" in homepage.text) == can_create
    for table, allowed in [(None, can_create), ("cities", can_append)]:
        page = await ds.client.get("/data/cities" if table else "/data", actor=actor)
        assert page.status_code == 200
        assert ("Search CSO PxStat" in page.text) == allowed
        params = {"database": "data"}
        if table:
            params["table"] = table
        search = await ds.client.get(SEARCH, params=params, actor=actor)
        assert search.status_code == (200 if allowed else 403)


@pytest.mark.parametrize("table", [None, "cities"])
async def test_menu_links_preserve_destination(ds, table):
    destination = ds.urls.table("data", table) if table else ds.urls.database("data")
    page = await ds.client.get(destination, actor=ROOT)
    link = re.search(r'<a href="([^"]+)"[^>]*>\s*Search CSO PxStat', page.text)
    href = unescape(link[1])
    assert urlsplit(href).path == SEARCH
    params = {"database": ["data"]}
    if table:
        params["table"] = [table]
    assert parse_qs(urlsplit(href).query) == params
    search = await ds.client.get(href, actor=ROOT)
    assert search.status_code == 200
    assert "no-store" in search.headers["cache-control"]
    assert f'data-destination="{destination}"' in search.text
    assert 'data-api="/-/pxstat-search"' in search.text
    assert ("data-existing" in search.text) == bool(table)


@pytest.mark.parametrize(
    "params",
    [
        {"database": "archive"},
        {"database": "missing"},
        {"table": "cities"},
        {"database": "data", "table": "missing"},
        {"database": "data", "table": "city_view"},
    ],
)
async def test_unavailable_destination(ds, params):
    response = await ds.client.get(SEARCH, params=params, actor=ROOT)
    assert response.status_code == 403


async def test_page_does_not_fetch_catalog(ds, pxstat):
    response = await ds.client.get(SEARCH, actor=ROOT)
    assert response.status_code == 200
    assert not pxstat.requests
    assert (await ds.client.post(SEARCH, actor=ROOT)).status_code == 405


async def test_json_requires_view_instance(tmp_path, pxstat):
    from datasette.app import Datasette

    ds = Datasette(memory=True, config={"allow": False})
    await ds.invoke_startup()
    for path in ("/search.json", "/subjects.json", "/tables/HPM09.json"):
        response = await ds.client.get(SEARCH + path)
        assert response.status_code == 403
    assert not pxstat.requests
