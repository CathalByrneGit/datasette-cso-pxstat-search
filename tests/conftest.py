import json
import sqlite3

import pytest
import pytest_asyncio
from datasette.app import Datasette

from datasette_cso_pxstat_search import catalog

ROOT = {"id": "root"}


def dimension(label, index=None, labels=None):
    category = {}
    if index is not None:
        category = {"index": index, "label": labels or {i: i for i in index}}
    return {"label": label, "category": category}


def item(code, title, time_id, periods, dimensions, updated, period_labels=None):
    dims = {"STATISTIC": dimension("STATISTIC")}
    dims[time_id] = dimension(dimensions.pop(0), periods, period_labels)
    for key, label in dimensions:
        dims[key] = dimension(label)
    return {
        "dimension": dims,
        "extension": {"matrix": code, "exceptional": code == "XYZ01"},
        "id": list(dims),
        "label": title,
        "role": {"metric": ["STATISTIC"], "time": [time_id]},
        "updated": updated,
    }


COLLECTION = {
    "result": {
        "link": {
            "item": [
                item(
                    "HPM09",
                    "Residential Property Price Index",
                    "TLIST(M1)",
                    ["200501", "200502", "202610"],
                    ["Month", ("C02803V03373", "Type of Residential Property")],
                    "2026-12-16T11:00:00Z",
                    {"200501": "2005 January", "200502": "2005 February", "202610": "2026 October"},
                ),
                item(
                    "HSA06",
                    "Average Price of Houses",
                    "TLIST(A1)",
                    ["1975", "2016"],
                    ["Year", ("C01", "Area")],
                    "2020-01-01T11:00:00Z",
                ),
                item(
                    "RIA02",
                    "RTB Average Monthly Rent Report",
                    "TLIST(A1)",
                    ["2008", "2025"],
                    ["Year", ("C02", "Number of Bedrooms"), ("C03", "Property Type"), ("C04", "Location")],
                    "2026-06-01T11:00:00Z",
                ),
                item(
                    "MUM01",
                    "Seasonally Adjusted Monthly Unemployment",
                    "TLIST(M1)",
                    ["199801", "202611"],
                    ["Month", ("C05", "Age Group"), ("C06", "Sex")],
                    "2026-12-02T11:00:00Z",
                ),
                item(
                    "XYZ01",
                    "Dublin Bus Passengers",
                    "TLIST(Q1)",
                    ["20201", "20204"],
                    ["Quarter", ("C07", "Route")],
                    "2025-03-01T11:00:00Z",
                    {"20201": "2020Q1", "20204": "2020Q4"},
                ),
                {"extension": {"matrix": "../bad"}, "label": "Ignored"},
            ]
        }
    }
}

NAVIGATION = {"result": [{"ThmCode": 7, "ThmValue": "Economy"}, {"ThmCode": 9, "ThmValue": "Other"}]}
THEMES = {
    7: {
        "result": [
            {"MtrCode": "HPM09", "ThmValue": "Economy", "SbjValue": "Prices", "PrcValue": "House Prices"},
            {"MtrCode": "HSA06", "ThmValue": "Economy", "SbjValue": "Housing", "PrcValue": "Housing Statistics"},
        ]
    },
    9: {
        "result": [
            {"MtrCode": "HPM09", "ThmValue": "Other", "SbjValue": "Duplicate", "PrcValue": "Ignored"},
            {"MtrCode": "MUM01", "ThmValue": "Labour", "SbjValue": "Unemployment", "PrcValue": "Monthly Unemployment"},
        ]
    },
}

METADATA = {
    "class": "dataset",
    "id": ["STATISTIC", "TLIST(M1)", "C02803V03373"],
    "size": [2, 3, 2],
    "label": "Residential Property Price Index",
    "updated": "2026-12-16T11:00:00.000Z",
    "role": {"metric": ["STATISTIC"], "time": ["TLIST(M1)"]},
    "note": ["", "See the [url=https://www.cso.ie/rppi]release page[/url] for [b]more[/b]."],
    "extension": {
        "matrix": "HPM09",
        "subject": {"code": 28, "value": "Prices"},
        "product": {"code": "RPPI", "value": "House Prices"},
        "official": True,
        "experimental": False,
        "archive": False,
        "reasons": ["Planned Routine Revision"],
        "contact": {"name": "Someone", "email": "someone@example.org"},
    },
    "dimension": {
        "STATISTIC": {
            "label": "Statistic",
            "category": {
                "index": ["HPM09C01", "HPM09C02"],
                "label": {"HPM09C01": "Residential Property Price Index", "HPM09C02": "Percentage Change over 1 month"},
                "unit": {"HPM09C01": {"label": "Base 2015=100"}, "HPM09C02": {"label": "%"}},
            },
        },
        "TLIST(M1)": {
            "label": "Month",
            "category": {
                "index": ["200501", "200502", "202610"],
                "label": {"200501": "2005 January", "200502": "2005 February", "202610": "2026 October"},
            },
        },
        "C02803V03373": {
            "label": "Type of Residential Property",
            "category": {"index": ["-", "01"], "label": {"-": "National - all", "01": "National - houses"}},
        },
    },
}


class FakePxStat:
    def __init__(self):
        self.requests = []
        self.collection = COLLECTION
        self.fail_collection = False
        self.fail_topics = False

    async def __call__(self, method, url, payload=None, timeout=0):
        self.requests.append((method, url, payload))
        if method == "GET":
            if "/HPM09/" in url:
                return 200, json.dumps(METADATA).encode()
            return 404, b"NotFound"
        name = payload["method"]
        if name.endswith("ReadCollection"):
            if self.fail_collection:
                return 503, b""
            return 200, json.dumps(self.collection).encode()
        if self.fail_topics:
            raise OSError("network down")
        if name.endswith("Navigation_API.Read"):
            return 200, json.dumps(NAVIGATION).encode()
        return 200, json.dumps(THEMES[payload["params"]["ThmCode"]]).encode()

    def count(self, method_suffix):
        return sum(1 for r in self.requests if r[2] and r[2]["method"].endswith(method_suffix))


@pytest.fixture
def pxstat(monkeypatch):
    fake = FakePxStat()
    monkeypatch.setattr(catalog, "http_request", fake)
    return fake


@pytest_asyncio.fixture
async def ds(tmp_path, pxstat):
    data = tmp_path / "data.db"
    archive = tmp_path / "archive.db"
    archive.touch()
    with sqlite3.connect(data) as conn:
        conn.execute("create table cities (name text)")
        conn.execute("create view city_view as select * from cities")
    permissions = {
        "import-from-url": {"id": ["root", "editor", "append", "no-insert"]},
        "create-table": {"id": ["root", "editor", "write-only", "no-insert"]},
        "insert-row": {"id": ["root", "editor", "append", "write-only"]},
    }
    ds = Datasette(
        [str(data)],
        immutables=[str(archive)],
        config={"databases": {"data": {"permissions": permissions}}},
    )
    ds.root_enabled = True
    await ds.invoke_startup()
    try:
        yield ds
    finally:
        catalog_ = getattr(ds, "_pxstat_search_catalog", None)
        for task in (catalog_._refreshing, catalog_._enriching) if catalog_ else ():
            if task and not task.done():
                task.cancel()
        await ds.invoke_shutdown()


async def wait_for_topics(ds):
    task = ds._pxstat_search_catalog._enriching
    if task:
        await task
