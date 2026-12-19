import json
from urllib.parse import parse_qs

import pytest

from conftest import ROOT

agent_tools = pytest.importorskip("datasette_agent.tools")


async def call(ds, name, arguments, *, actor=ROOT, interactive=False):
    tools = {t.name: t for t in await agent_tools.get_agent_tools(ds)}
    return json.loads(
        await agent_tools.execute_agent_tool(
            tools[name], ds, actor, arguments=arguments, supports_browser_tasks=interactive
        )
    )


async def test_tools_registered_with_guide(ds):
    tools = {t.name: t for t in await agent_tools.get_agent_tools(ds)}
    names = {"cso_pxstat_docs", "search_cso_pxstat", "cso_pxstat_table_details", "show_cso_pxstat_import_form"}
    assert names <= set(tools)
    guide = (await call(ds, "cso_pxstat_docs", {}))["guide"]
    for name in names - {"cso_pxstat_docs"}:
        assert name in guide


async def test_search(ds):
    result = await call(ds, "search_cso_pxstat", {"q": "monthly unemployment"})
    assert result["ok"] and result["total"] == 1
    assert result["results"] == [
        {
            "code": "MUM01",
            "title": "Seasonally Adjusted Monthly Unemployment",
            "frequency": "Monthly",
            "time": "Month",
            "from": "199801",
            "to": "202611",
            "periods": 2,
            "dimensions": ["Age Group", "Sex"],
            "updated": "2026-12-02",
        }
    ]
    result = await call(ds, "search_cso_pxstat", {"q": "rent dublin"})
    assert "note" in result
    result = await call(ds, "search_cso_pxstat", {"q": "", "frequency": "Quarterly"})
    assert [r["code"] for r in result["results"]] == ["XYZ01"]
    assert result["results"][0]["exceptional"] is True
    result = await call(ds, "search_cso_pxstat", {"q": "zzz"})
    assert result["total"] == 0 and "message" in result


async def test_details(ds):
    result = await call(ds, "cso_pxstat_table_details", {"code": "HPM09"})
    assert result["ok"] and result["expected_rows"] == 12
    assert result["suggested_names"]["TLIST(M1)"] == "month_code"
    result = await call(ds, "cso_pxstat_table_details", {"code": "NOPE1"})
    assert result == {"ok": False, "error": "PxStat has no table NOPE1."}


@pytest.mark.parametrize("interactive", [True, False])
async def test_show_import_form_new_table(ds, pxstat, interactive):
    result = await call(
        ds,
        "show_cso_pxstat_import_form",
        {
            "database": "data",
            "code": "HPM09",
            "name": {"TLIST(M1)": "month_code", "VALUE": "value"},
            "skip": ["UNIT"],
        },
        interactive=interactive,
    )
    assert result["ok"], result
    page, fragment = result["path"].split("#import-from-url?")
    assert page == "/data"
    assert parse_qs(fragment) == {
        "url": ["https://ws.cso.ie/public/api.restful/PxStat.Data.Cube_API.ReadDataset/HPM09/CSV/1.0/en"],
        "format": ["csv"],
        "table_name": ["hpm09_residential_property_price_index"],
        "name.TLIST(M1)": ["month_code"],
        "name.VALUE": ["value"],
        "skip": ["UNIT"],
        "metadata.title": ["HPM09: Residential Property Price Index"],
        "metadata.source": ["Central Statistics Office, Ireland (PxStat)"],
        "metadata.source_url": ["https://data.cso.ie/table/HPM09"],
        "metadata.license": ["CC BY 4.0"],
        "metadata.license_url": ["https://creativecommons.org/licenses/by/4.0/"],
        "expected_rows": ["12"],
    }
    assert result["expected_rows"] == 12
    assert "data-agent-panel-link" in result["_html"]
    assert "12 rows" in result["_html"]
    assert result.get("_panel_url") == (result["path"] if interactive else None)
    # Only the catalog and metadata were fetched, never the CSV.
    assert not [r for r in pxstat.requests if "ReadDataset" in r[1]]


async def test_show_import_form_existing_table(ds):
    result = await call(
        ds,
        "show_cso_pxstat_import_form",
        {"database": "data", "code": "HSA06", "table": "cities", "name": {"Area": "name"}},
    )
    assert result["ok"], result
    page, fragment = result["path"].split("#import-from-url?")
    assert page == "/data/cities"
    params = parse_qs(fragment)
    assert "table_name" not in params
    assert params["name.Area"] == ["name"]
    # No metadata is available for this table, so there is no row count.
    assert "expected_rows" not in params


@pytest.mark.parametrize(
    "arguments,actor,error",
    [
        ({"database": "data", "code": "../x"}, ROOT, "Use a PxStat table code"),
        ({"database": "data", "code": "NOPE1"}, ROOT, "PxStat has no table NOPE1."),
        ({"database": "archive", "code": "HPM09"}, ROOT, "A writable database is required."),
        ({"database": "data", "code": "HPM09"}, {"id": "append"}, "permission"),
        ({"database": "data", "code": "HPM09"}, None, "permission"),
        ({"database": "data", "code": "HPM09", "type": {"VALUE": "date"}}, ROOT, "Invalid settings"),
    ],
)
async def test_show_import_form_errors(ds, arguments, actor, error):
    result = await call(ds, "show_cso_pxstat_import_form", arguments, actor=actor)
    assert not result["ok"]
    assert error in result["error"]
