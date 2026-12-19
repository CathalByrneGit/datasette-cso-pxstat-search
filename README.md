# datasette-pxstat-search

[![Tests](https://github.com/CathalByrneGit/datasette-cso-pxstat-search/actions/workflows/test.yml/badge.svg)](https://github.com/CathalByrneGit/datasette-cso-pxstat-search/actions/workflows/test.yml)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](https://github.com/CathalByrneGit/datasette-cso-pxstat-search/blob/main/LICENSE)

Search [PxStat](https://github.com/CSOIreland/PxStat) statistics portals and open a prefilled [Import from URL](https://github.com/datasette/datasette-import-from-url) dialog in Datasette. Two portals are built in:

- **Ireland**: the Central Statistics Office's [data.cso.ie](https://data.cso.ie/), about 13,000 tables under CC BY 4.0
- **Northern Ireland**: NISRA's [data.nisra.gov.uk](https://data.nisra.gov.uk/), about 1,300 tables under the Open Government Licence v3.0

Choose which portals to search, one or several at once, or paste the URL of any other PxStat portal. Includes [Datasette Agent](https://github.com/datasette/datasette-agent) tools so an agent can find tables and propose imports.

This is the PxStat equivalent of [datasette-open-data-search](https://github.com/datasette/datasette-open-data-search), which does the same for Socrata portals.

![Searching both portals for house prices](screenshot.png)

## Installation

Requires Python 3.11 or later and Datasette 1.0a49 or later.

```bash
datasette install datasette-pxstat-search
```

This also installs [datasette-import-from-url](https://pypi.org/project/datasette-import-from-url/).

## Try it

```bash
datasette serve --create data.db --internal internal.db --root
```

Open the one-time sign-in link it prints, then choose **Search PxStat** from the home page, a database page (to create a new table) or a table page (to add rows to that table). You can also visit `/-/pxstat-search`.

1. Choose the portals to search with the buttons at the top, as you would pick cities in open-data-search. Only the CSO is on at first; turn NISRA on as well to search both. To search another portal, paste its URL, such as `https://data.example.org`, under **Add a PxStat portal**.
2. Enter keywords or a table code. Words are stemmed and matched against table codes, titles, dimension names (such as *County* or *Age Group*) and the portal's subjects and products, so `house prices` finds the CSO's *Residential Property Price Index*. Narrow the results by **Topic** or **Frequency**, or sort by recently updated or longest series.
3. Each result shows the portal, code, frequency, time coverage, last update, topic and dimensions. As results scroll into view, Datasette fetches each table's metadata, which gives the exact number of rows an import will create.
4. Click **Import**. The dialog opens with the full CSV export URL, a table name such as `hpm09_residential_property_price_index`, the row count for the progress bar, and table metadata: title, a link to the table on the portal, and its license. Click **Preview rows**, review, then **Start import**.

For CSO tables, with **Friendly column names** checked, the import renames the CSV columns to snake_case. For example `TLIST(M1)` becomes `month_code`, `C02803V03373` becomes `type_of_residential_property_code` and `VALUE` becomes `value`. Each dimension keeps a code column and a label column. The names are predicted from the table's metadata, following the CSO's CSV layout. Tables from other portals import with PxStat's own column names, since each portal labels its columns a little differently; rename them in the import dialog if you like.

PxStat refuses to export very large tables, such as Census small-area tables with over a million cells, as CSV. Import from URL then reports the portal's error.

Searches are linkable: `/-/pxstat-search?database=data&q=rent&portal=data.cso.ie&portal=data.nisra.gov.uk&frequency=Q1`. Repeat `portal` to search several portals; leave it out to search the first featured portal. Add `&subject=Housing` to filter by topic, `&order=updated` to sort by date or `&table=rents` to import into an existing table.

### Other PxStat portals

Paste a portal's website URL. Datasette finds its API address in the website's `js/env/app.env.js`, as the PxStat client does, so you do not need to know it. You can also paste the API host itself. The browser remembers portals you add under **Other portals**, storing only the host name in localStorage. Toggle them on and off like the built-in portals, or click × to forget one.

Adding a portal makes the Datasette server connect to a new host, so it requires the same permission as Import from URL: `import-from-url` on a database, which only the root user has by default. Requests go through Import from URL's network checks: public addresses only, checked after DNS resolution, default ports, no redirects. Once someone has added a portal, anyone who can view the instance can search its cached catalog until the server restarts.

## How it works

A PxStat portal publishes its whole catalog as a single JSON-stat collection, 25 MB for the CSO, too big for each browser to download. The first search of a portal downloads it on the server and stores a compact copy with an SQLite full-text index in Datasette's internal database. Use `--internal internal.db` to keep it across restarts. Each catalog is refreshed in the background once it is older than `max_age_hours`, and stale results are served meanwhile. At most 10 portals added by URL are cached.

PxStat's navigation API maps tables to themes, subjects and products, but it is slow (about five minutes for all of the CSO). It loads in the background after the catalog, one theme at a time, and the **Topic** filter fills in as topics arrive. Topics are kept across catalog refreshes.

The browser only talks to Datasette. Datasette contacts the portal's API for the catalog, for table metadata, and when you preview or import a table.

JSON endpoints, available to anyone with `view-instance`. Each takes `portal=HOST`, repeatable, defaulting to the first featured portal:

- `/-/pxstat-search/search.json?q=&portal=&frequency=&subject=&updated_since=&order=&page=&limit=`
- `/-/pxstat-search/subjects.json?portal=`
- `/-/pxstat-search/portals.json`
- `/-/pxstat-search/tables/HPM09.json?portal=` (dimensions, statistics and units, notes, expected rows and, for CSO tables, CSV columns and suggested names). Without `portal` it looks in every featured portal.

## Configuration

```yaml
plugins:
  datasette-pxstat-search:
    language: en          # or "ga" for Irish titles and labels where a portal has them
    max_age_hours: 24     # refresh cached catalogs after this long
    prefetch: false       # true, or a list of hosts, to download catalogs at startup
    custom_portals: true  # let users with import-from-url add portals by URL
    hide: []              # built-in portals to remove, e.g. [data.nisra.gov.uk]
    portals:              # more portals, or changes to the built-in ones
    - site: https://data.example.org
      name: Example Statistics
      license: CC BY 4.0
      license_url: https://creativecommons.org/licenses/by/4.0/
      # api: https://ws.example.org  # found from the site if omitted
      # featured: false              # no button, but searchable by host
```

## Datasette Agent

With [datasette-agent](https://github.com/datasette/datasette-agent) installed, the agent gets four tools:

| Tool | Purpose |
|---|---|
| `pxstat_docs` | Guide to the workflow below, and the featured portals |
| `search_pxstat` | Search one portal or several, by keyword, frequency, topic or update date |
| `pxstat_table_details` | Dimensions, statistics, units, notes and row count for one table, plus CSV columns and suggested column names for CSO tables |
| `show_pxstat_import_form` | Open the prefilled import dialog in the panel for the user to review. Fetches and imports nothing. |

Each tool takes an optional `portal`. Search takes a list too, and without one searches the first featured portal. Without one, the details and import tools find which featured portal has the code. A typical exchange: *"Compare monthly unemployment in Ireland and Northern Ireland"* → the agent searches both portals, checks the candidates' details, and opens import forms with friendly column names. You click **Preview rows** and **Start import**, then ask the agent questions about the new tables with SQL.

The tools need no approval: they read public catalogs and metadata, and the import still needs you to click through Import from URL's dialog. An agent can only add a portal by URL for an actor with `import-from-url`. The tool names don't clash with the `search_pxstat_catalog` and `load_pxstat_table` tools in [CSO_datasette](https://github.com/CathalByrneGit/CSO_datasette), so both can be installed.

## Development

```bash
uv venv && uv pip install -e . --group dev datasette-agent
uv run python -m pytest
```

The tests use fake PxStat APIs. To check the plugin's assumptions against the real CSO and NISRA portals (row counts, the CSO's CSV column names and API discovery):

```bash
PXSTAT_LIVE=1 uv run python -m pytest tests/test_live.py
```
