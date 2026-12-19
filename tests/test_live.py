"""Checks against real PxStat portals. Run with PXSTAT_LIVE=1 python -m pytest tests/test_live.py."""

import csv
import io
import json
import os

import pytest

from datasette_pxstat_search import catalog, net, portals

pytestmark = pytest.mark.skipif(not os.environ.get("PXSTAT_LIVE"), reason="Set PXSTAT_LIVE=1")
CSO, NISRA = portals.BUILT_IN


@pytest.mark.parametrize(
    "portal,code",
    [(CSO, "HPM09"), (CSO, "LRW10"), (CSO, "HTQ02"), (CSO, "B0101"), (NISRA, "TRUSTINST"), (NISRA, "MYE01T01")],
)
async def test_metadata_and_header_describe_the_csv(portal, code):
    status, body = await net.http_request("GET", portal.metadata_url(code))
    assert status == 200
    details = catalog.parse_metadata(portal, code, json.loads(body))
    status, line = await net.http_first_line(portal.csv_url(code))
    assert status == 200
    header = catalog.parse_header(line)
    names = catalog.suggested_names(header, details["dimensions"])
    status, body = await net.http_request("GET", portal.csv_url(code))
    rows = list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))
    assert rows[0] == header
    assert len(rows) - 1 == details["expected_rows"]
    assert set(names) == set(header)
    assert not any(name.startswith(("c0", "tlist")) for name in names.values())


@pytest.mark.parametrize("host,api", [("data.nisra.gov.uk", "https://ws-data.nisra.gov.uk"), ("data.cso.ie", "https://ws.cso.ie")])
async def test_discover_api_from_website(host, api):
    portal = await portals.discover(host)
    assert portal.api == api
    assert portal.site == f"https://{host}"


async def test_discover_api_host():
    portal = await portals.discover("ws.cso.ie")
    assert portal.api == "https://ws.cso.ie"
