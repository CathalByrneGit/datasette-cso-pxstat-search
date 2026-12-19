import time

import pytest

from datasette_cso_pxstat_search import catalog
from conftest import COLLECTION, METADATA, wait_for_topics



async def search(ds, **params):
    response = await ds.client.get("/-/pxstat-search/search.json", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def codes(data):
    return [r["code"] for r in data["results"]]


def test_parse_collection():
    rows = {row[0]: row for row in catalog.parse_collection(COLLECTION)}
    assert set(rows) == {"HPM09", "HSA06", "RIA02", "MUM01", "XYZ01"}
    hpm = rows["HPM09"]
    assert hpm[1] == "Residential Property Price Index"
    assert hpm[3:8] == ("M1", "Month", "2005 January", "2026 October", 3)
    assert hpm[8] == '["Type of Residential Property"]'
    assert rows["XYZ01"][9] == 1


def test_parse_collection_rejects_garbage():
    with pytest.raises(catalog.CatalogError):
        catalog.parse_collection({"error": "nope"})
    with pytest.raises(catalog.CatalogError):
        catalog.parse_collection({"result": {"link": {"item": []}}})


@pytest.mark.parametrize(
    "code,title,expected",
    [
        ("HPM09", "Residential Property Price Index", "hpm09_residential_property_price_index"),
        ("B0101", "2002 Population: % Change (1996–2002)", "b0101_2002_population_change_1996_2002"),
        ("X1", "", "x1"),
        ("F1004", "a " * 100, "f1004" + "_a" * 27),
    ],
)
def test_table_name(code, title, expected):
    assert catalog.table_name(code, title) == expected
    assert len(expected) <= 60


def test_parse_metadata():
    details = catalog.parse_metadata("HPM09", METADATA)
    assert details["expected_rows"] == 12
    assert details["subject"] == "Prices"
    assert details["product"] == "House Prices"
    assert details["notes"] == ["See the release page (https://www.cso.ie/rppi) for more."]
    assert details["statistics"][0] == {
        "code": "HPM09C01",
        "label": "Residential Property Price Index",
        "unit": "Base 2015=100",
    }
    assert details["csv_columns"] == [
        "STATISTIC",
        "Statistic Label",
        "TLIST(M1)",
        "Month",
        "C02803V03373",
        "Type of Residential Property",
        "UNIT",
        "VALUE",
    ]
    assert details["suggested_names"] == {
        "Statistic Label": "statistic",
        "STATISTIC": "statistic_code",
        "Month": "month",
        "TLIST(M1)": "month_code",
        "Type of Residential Property": "type_of_residential_property",
        "C02803V03373": "type_of_residential_property_code",
        "UNIT": "unit",
        "VALUE": "value",
    }
    time_dimension = details["dimensions"][1]
    assert (time_dimension["first"], time_dimension["last"]) == ("2005 January", "2026 October")
    # Contact details are not passed on.
    assert "Someone" not in str(details)


def test_suggested_names_are_unique():
    names = catalog.suggested_names(
        [
            {"role": "classification", "label": "Value", "csv_columns": ["C1", "Value"]},
            {"role": "classification", "label": "Area", "csv_columns": ["C2", "Area"]},
            {"role": "classification", "label": "area", "csv_columns": ["C3", "area"]},
        ]
    )
    assert len(set(names.values())) == len(names)
    assert names["VALUE"] == "value_2"


async def test_search_downloads_catalog_once(ds, pxstat):
    data = await search(ds, q="price")
    assert data["ok"]
    assert data["catalog"]["table_count"] == 5
    await search(ds, q="rent")
    assert pxstat.count("ReadCollection") == 1


async def test_stemming_and_ranking(ds):
    # "prices" and "houses" are stemmed to match "Price" and "Houses".
    assert codes(await search(ds, q="house prices")) == ["HSA06"]
    assert set(codes(await search(ds, q="Prices"))) == {"HSA06", "HPM09"}
    # Dimension names are searchable.
    assert codes(await search(ds, q="bedrooms")) == ["RIA02"]
    # A code match comes first, and partial codes match by prefix.
    assert codes(await search(ds, q="hpm09"))[0] == "HPM09"
    assert codes(await search(ds, q="HPM")) == ["HPM09"]


async def test_falls_back_to_any_word(ds):
    data = await search(ds, q="rent dublin")
    assert data["match"] == "any"
    assert set(codes(data)) == {"RIA02", "XYZ01"}
    data = await search(ds, q="zzz")
    assert data["total"] == 0 and data["match"] == "all"


async def test_filters_orders_and_pages(ds):
    data = await search(ds, frequency="M1")
    assert set(codes(data)) == {"HPM09", "MUM01"}
    assert codes(await search(ds, frequency="Monthly", order="code")) == ["HPM09", "MUM01"]
    assert codes(await search(ds, order="updated"))[0] == "HPM09"
    assert codes(await search(ds, order="oldest"))[0] == "HSA06"
    assert codes(await search(ds, order="title"))[0] == "HSA06"
    assert codes(await search(ds, updated_since="2026-06-01", order="code")) == [
        "HPM09",
        "MUM01",
        "RIA02",
    ]
    first = await search(ds, order="code", limit=2)
    second = await search(ds, order="code", limit=2, page=2)
    assert first["total"] == 5
    assert codes(first) + codes(second) == ["HPM09", "HSA06", "MUM01", "RIA02"]
    result = first["results"][0]
    assert result["frequency"] == "Monthly"
    assert result["page_url"] == "https://data.cso.ie/table/HPM09"
    assert result["import"] == {
        "url": "https://ws.cso.ie/public/api.restful/PxStat.Data.Cube_API.ReadDataset/HPM09/CSV/1.0/en",
        "format": "csv",
        "metadata.title": "HPM09: Residential Property Price Index",
        "metadata.source": "Central Statistics Office, Ireland (PxStat)",
        "metadata.source_url": "https://data.cso.ie/table/HPM09",
        "metadata.license": "CC BY 4.0",
        "metadata.license_url": "https://creativecommons.org/licenses/by/4.0/",
        "table_name": "hpm09_residential_property_price_index",
    }


async def test_bad_search_params(ds):
    for params in ({"order": "nope"}, {"limit": "x"}):
        response = await ds.client.get("/-/pxstat-search/search.json", params=params)
        assert response.status_code == 400
    response = await ds.client.post("/-/pxstat-search/search.json")
    assert response.status_code == 405


async def test_topics_enrich_search(ds, pxstat):
    await search(ds, q="price")
    await wait_for_topics(ds)
    # The product name makes "house prices" find the price index too.
    assert set(codes(await search(ds, q="house prices"))) == {"HSA06", "HPM09"}
    hpm = (await search(ds, q="HPM09"))["results"][0]
    # A table listed under several themes keeps the first.
    assert (hpm["theme"], hpm["subject"], hpm["product"]) == ("Economy", "Prices", "House Prices")
    assert codes(await search(ds, subject="Prices")) == ["HPM09"]
    assert codes(await search(ds, subject="Labour")) == ["MUM01"]
    response = await ds.client.get("/-/pxstat-search/subjects.json")
    themes = response.json()["themes"]
    assert themes == [
        {"theme": "Economy", "subjects": [{"subject": "Housing", "count": 1}, {"subject": "Prices", "count": 1}]},
        {"theme": "Labour", "subjects": [{"subject": "Unemployment", "count": 1}]},
    ]
    state = await ds._pxstat_search_catalog.state()
    assert state["topics_fetched_at"]

    # Topics survive a catalog refresh without fetching them again.
    await ds._pxstat_search_catalog.refresh()
    assert pxstat.count("Navigation_API.Read") == 1
    assert (await search(ds, q="HPM09"))["results"][0]["product"] == "House Prices"


async def test_topics_failure_is_not_fatal(ds, pxstat):
    pxstat.fail_topics = True
    assert (await search(ds, q="price"))["total"] == 2
    await wait_for_topics(ds)
    assert (await search(ds, q="price"))["total"] == 2
    assert not (await ds._pxstat_search_catalog.state())["topics_fetched_at"]
    assert (await ds.client.get("/-/pxstat-search/subjects.json")).json()["themes"] == []


async def test_catalog_unavailable(ds, pxstat):
    pxstat.fail_collection = True
    response = await ds.client.get("/-/pxstat-search/search.json", params={"q": "x"})
    assert response.status_code == 502
    assert response.json() == {"ok": False, "error": "PxStat returned HTTP 503."}
    # A later search retries.
    pxstat.fail_collection = False
    assert (await search(ds, q="price"))["total"] == 2


async def test_stale_catalog_refreshes_in_background(ds, pxstat):
    await search(ds, q="price")
    cat = ds._pxstat_search_catalog
    await cat.db.execute_write(
        "update pxstat_search_state set fetched_at = ?", [time.time() - 2 * cat.max_age]
    )
    pxstat.fail_collection = True
    # Stale results are served while the refresh runs and fails.
    assert (await search(ds, q="price"))["total"] == 2
    await cat._refreshing
    assert pxstat.count("ReadCollection") == 2
    assert (await search(ds, q="price"))["total"] == 2


async def test_old_cache_schema_is_replaced(ds):
    db = ds.get_internal_database()
    await db.execute_write_script(
        "drop table pxstat_search_state; drop table pxstat_search_fts; "
        "drop table pxstat_search_tables; drop table pxstat_search_topics; "
        "create table pxstat_search_state (id integer primary key, language text, "
        "fetched_at real, table_count integer); "
        "insert into pxstat_search_state values (1, 'en', 1, 99);"
    )
    cat = ds._pxstat_search_catalog
    cat._schema_ready = False
    assert (await search(ds, q="price"))["catalog"]["table_count"] == 5


async def test_table_details(ds, pxstat):
    response = await ds.client.get("/-/pxstat-search/tables/HPM09.json")
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] and data["expected_rows"] == 12
    assert data["csv_url"].endswith("/HPM09/CSV/1.0/en")
    # Cached
    await ds.client.get("/-/pxstat-search/tables/hpm09.json")
    assert sum(1 for r in pxstat.requests if r[0] == "GET") == 1
    response = await ds.client.get("/-/pxstat-search/tables/ZZZ99.json")
    assert response.status_code == 404
    assert response.json()["error"] == "PxStat has no table ZZZ99."
    assert (await ds.client.get("/-/pxstat-search/tables/a-b.json")).status_code == 404


async def test_language_config(tmp_path, pxstat):
    from datasette.app import Datasette

    ds = Datasette(
        memory=True,
        config={"plugins": {"datasette-cso-pxstat-search": {"language": "ga", "max_age_hours": 1}}},
    )
    await ds.invoke_startup()
    data = await search(ds, q="price")
    assert data["catalog"]["language"] == "ga"
    assert data["results"][0]["csv_url"].endswith("/CSV/1.0/ga")
    assert pxstat.requests[0][2]["params"] == {"language": "ga"}
    assert ds._pxstat_search_catalog.max_age == 3600
    await wait_for_topics(ds)


def test_metric_label_column_follows_dimension_label():
    import copy

    data = copy.deepcopy(METADATA)
    data["dimension"]["STATISTIC"]["label"] = "STATISTIC"
    details = catalog.parse_metadata("HPM09", data)
    assert details["csv_columns"][:2] == ["STATISTIC", "STATISTIC Label"]
    assert details["suggested_names"]["STATISTIC Label"] == "statistic"
