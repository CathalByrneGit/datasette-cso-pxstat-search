# datasette-cso-pxstat-search

[![Tests](https://github.com/CathalByrneGit/datasette-cso-pxstat-search/actions/workflows/test.yml/badge.svg)](https://github.com/CathalByrneGit/datasette-cso-pxstat-search/actions/workflows/test.yml)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](https://github.com/CathalByrneGit/datasette-cso-pxstat-search/blob/main/LICENSE)

Search the Central Statistics Office (Ireland) [PxStat](https://data.cso.ie/) catalog of about 13,000 tables and open a prefilled [Import from URL](https://github.com/datasette/datasette-import-from-url) dialog in Datasette. Includes [Datasette Agent](https://github.com/datasette/datasette-agent) tools so an agent can find CSO tables and propose imports.

This is the CSO equivalent of [datasette-open-data-search](https://github.com/datasette/datasette-open-data-search), which does the same for Socrata portals.

![Searching for rent by county](screenshot.png)

## Installation

Requires Python 3.11 or later and Datasette 1.0a49 or later.

```bash
datasette install datasette-cso-pxstat-search
```

This also installs [datasette-import-from-url](https://pypi.org/project/datasette-import-from-url/).

## Try it

```bash
datasette serve --create data.db --internal internal.db --root
```

Open the one-time sign-in link it prints, then choose **Search CSO PxStat** from the home page, a database page (to create a new table) or a table page (to add rows to that table). You can also visit `/-/pxstat-search`.

1. Enter keywords or a table code. Words are stemmed and matched against table codes, titles, dimension names (such as *County* or *Age Group*) and CSO subjects and products, so `house prices` finds the *Residential Property Price Index*. Narrow the results by **Topic** or **Frequency**, or sort by recently updated or longest series.
2. Each result shows the code, frequency, time coverage, last update, topic and dimensions. As results scroll into view, Datasette fetches each table's metadata to show the exact number of rows an import will create.
3. Click **Import**. The dialog opens with the full CSV export URL, a table name such as `hpm09_residential_property_price_index`, the row count for the progress bar, and table metadata: title, a link to the table on data.cso.ie and the CC BY 4.0 license. Click **Preview rows**, review, then **Start import**.

With **Friendly column names** checked, the import renames PxStat's CSV columns to snake_case. For example `TLIST(M1)` becomes `month_code`, `C02803V03373` becomes `type_of_residential_property_code` and `VALUE` becomes `value`. Each dimension keeps a code column and a label column.

Searches are linkable: `/-/pxstat-search?database=data&q=rent+county&frequency=A1`. Add `&subject=Prices` to filter by topic, `&order=updated` to sort by date or `&table=rents` to import into an existing table.

## How it works

PxStat publishes its whole catalog as a single 25 MB JSON-stat collection, too big for each browser to download. The first search downloads it on the server (a few seconds) and stores a compact copy with an SQLite full-text index in Datasette's internal database. Use `--internal internal.db` to keep it across restarts. The cache is refreshed in the background once it is older than `max_age_hours`, and stale results are served meanwhile.

PxStat's navigation API maps tables to themes, subjects and products, but it is slow (about five minutes for all themes). It loads in the background after the catalog, one theme at a time, and the **Topic** filter appears once some topics have arrived. Topics are kept across catalog refreshes.

The browser only talks to Datasette. Datasette contacts `ws.cso.ie` for the catalog, for table metadata, and when you preview or import a table. The same permissions apply as for Import from URL.

JSON endpoints, available to anyone with `view-instance`:

- `/-/pxstat-search/search.json?q=&frequency=&subject=&updated_since=&order=&page=&limit=`
- `/-/pxstat-search/subjects.json`
- `/-/pxstat-search/tables/HPM09.json` (dimensions, statistics and units, notes, CSV column names, suggested names, expected rows)

## Configuration

```yaml
plugins:
  datasette-cso-pxstat-search:
    language: en        # or "ga" for Irish titles and labels
    max_age_hours: 24   # refresh the cached catalog after this long
    prefetch: false     # download the catalog at startup instead of on first search
```

## Datasette Agent

With [datasette-agent](https://github.com/datasette/datasette-agent) installed, the agent gets four tools:

| Tool | Purpose |
|---|---|
| `cso_pxstat_docs` | Guide to the workflow below |
| `search_cso_pxstat` | Search the catalog by keyword, frequency, topic or update date |
| `cso_pxstat_table_details` | Dimensions, statistics, units, notes, exact CSV columns, suggested column names and row count for one table |
| `show_cso_pxstat_import_form` | Open the prefilled import dialog in the panel for the user to review. Fetches and imports nothing. |

A typical exchange: *"Import monthly unemployment by age group"* → the agent searches, checks `MUM01`'s details, and opens the import form with friendly column names. You click **Preview rows** and **Start import**, then ask the agent questions about the new table with SQL.

None of these tools need approval: they only read the public PxStat catalog and metadata from a fixed host, and the import itself still needs you to click through Import from URL's dialog. The tool names don't clash with the `search_pxstat_catalog` and `load_pxstat_table` tools in [CSO_datasette](https://github.com/CathalByrneGit/CSO_datasette), so both can be installed.

## Development

```bash
uv venv && uv pip install -e . --group dev datasette-agent
uv run python -m pytest
```

The tests use a fake PxStat API. To check the plugin's assumptions about PxStat (CSV column names and row counts) against the real service:

```bash
PXSTAT_LIVE=1 uv run python -m pytest tests/test_live.py
```
