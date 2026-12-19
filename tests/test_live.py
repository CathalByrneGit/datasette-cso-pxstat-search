"""Checks against the real PxStat API. Run with PXSTAT_LIVE=1 python -m pytest tests/test_live.py."""

import csv
import io
import json
import os

import pytest

from datasette_cso_pxstat_search import catalog

pytestmark = pytest.mark.skipif(not os.environ.get("PXSTAT_LIVE"), reason="Set PXSTAT_LIVE=1")


@pytest.mark.parametrize("code", ["HPM09", "LRW10", "HTQ02", "B0101", "EB022"])
async def test_metadata_predicts_csv_columns_and_rows(code):
    status, body = await catalog.http_request("GET", catalog.METADATA_URL.format(code=code, language="en"))
    assert status == 200
    details = catalog.parse_metadata(code, json.loads(body))
    status, body = await catalog.http_request("GET", catalog.csv_url(code))
    assert status == 200
    rows = list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))
    assert rows[0] == details["csv_columns"]
    assert len(rows) - 1 == details["expected_rows"]
    assert set(details["suggested_names"]) == set(rows[0])
