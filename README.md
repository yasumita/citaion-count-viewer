# Citation Count Viewer

[日本語版: README-ja.md](README-ja.md)

A web app for browsing papers from selected machine-learning / NLP venues, sorted by citation
count. It is a static site, published with GitHub Pages.

- Toggle each venue on/off with a single click
- Pick a start and end year from dropdowns
- Sort by citation count, ascending or descending
- Page through results 10 / 20 / 50 / 100 at a time
- Titles link out to arXiv (or Semantic Scholar when there is no arXiv id)

Paper data is **ingested into a local SQLite database ahead of time** and then **exported as
static JSON** that the site reads, so browsing never touches the Semantic Scholar API and needs
no server: the browser filters, sorts and pages the data itself. Refreshing the data is an
administrator-only operation.

```
Semantic Scholar ──cvadmin refresh──▶ data/papers.db ──cvadmin export──▶ site/data/*.json
                                       (local, gitignored)                (committed)
                                                                               │ git push
                                                                               ▼
                                                     GitHub Actions ──▶ GitHub Pages
```

---

## Requirements

- Python 3.12+
- [`uv`](https://docs.astral.sh/uv/)

No build step: the frontend is plain HTML/CSS/JS in [`site/`](site/). (Node.js is optional; with
it installed, the test suite also checks the browser-side query logic.)

> **Note:** if `uv` was installed to `~/.local/bin`, that directory may not be on your `PATH`
> in non-interactive shells. Either add it, or invoke `~/.local/bin/uv` directly.

## Setup

```bash
uv sync
```

## First run

The database ships empty (it is gitignored), so an administrator must populate it once and
export it for the site:

```bash
uv run cvadmin init
uv run cvadmin refresh
uv run cvadmin export
```

A full refresh covers 6 venues × 10 years = 60 partitions and takes roughly **10–25 minutes**
against the unauthenticated Semantic Scholar API. It is resumable in the sense that any subset
can be re-run independently (see below).

## Previewing locally

```bash
uv run python -m http.server 8000 --directory site
```

Then open <http://127.0.0.1:8000>. (Opening `site/index.html` directly as a `file://` URL does
not work: browsers block `fetch()` of the data files there.)

The current filter state lives in the URL query string, so any view can be bookmarked or
shared and the browser Back button works as expected.

---

## Publishing on GitHub Pages

[`.github/workflows/pages.yml`](.github/workflows/pages.yml) publishes the `site/` folder
whenever a push to `main` changes something under `site/`. It builds nothing: it checks that
every file listed in `site/data/meta.json` is committed, then uploads the folder as is.

One-time setup on GitHub:

1. **Settings → Pages → Build and deployment → Source**: choose **GitHub Actions**.
2. Push to `main` (or run the workflow by hand from the **Actions** tab).

The site is then served at `https://<user>.github.io/<repository>/`. All paths in the site are
relative, so it works under that sub-path as well as at a custom domain's root.

> GitHub Pages on the Free plan requires a public repository. Publishing makes the exported
> titles and citation counts downloadable by anyone, as the site needs them to work. That
> redistribution is permitted by the data's license, with attribution — see
> [Data license and attribution](#data-license-and-attribution).

---

## Administration

Updating the published data requires **the local database and push access to the
repository**. The published site is static files: it has no server, no credentials and nothing
that writes, so visitors cannot change it.

- All mutation lives in the `cvadmin` CLI. `refresh` writes the local database; `export` and
  `status` open it through a **read-only URI** (`file:…?mode=ro`).
- What the site shows changes only when an exported `site/data/` is pushed to `main`.

### CLI

```bash
uv run cvadmin init                                     # create the schema
uv run cvadmin refresh                                  # all venues, all years
uv run cvadmin refresh --venue neurips --venue icml     # only these venues (repeatable)
uv run cvadmin refresh --year-from 2025 --year-to 2026  # only these years
uv run cvadmin status                                   # what is stored, per venue x year
uv run cvadmin refresh -v                               # verbose (per-request logging)
uv run cvadmin export                                   # write site/data/ for the site
```

Refreshing replaces one `(venue, year)` partition at a time inside a single transaction, so a
run can be interrupted and repeated safely, and papers that Semantic Scholar has since
reclassified do not linger as stale rows.

A partition that still gets HTTP 429 after its retries is tried once more at the end of the
run, after a 60-second pause (rate limits come in bursts). Anything still failing after that
is listed at the end, keeps its previous data, and can be re-run with `--venue`/`--year-from`
/`--year-to`; check with `cvadmin status`.

### Updating the published data

Keeping citation counts current usually just means re-running the recent years periodically,
then exporting and pushing:

```bash
uv run --env-file .env cvadmin refresh --year-from 2024 --year-to 2026
uv run cvadmin export
git add site/data
git commit -m "Refresh paper data"
git push
```

`export` always writes the whole of `site/data/` (it is replaced as a unit, so stale files
disappear), but its output is deterministic: rows are ordered by paper id, one per line, so the
commit only touches the rows whose citation counts actually changed. It warns when a configured
`(venue, year)` was never ingested.

(Drop `--env-file .env` if you have no API key; without one, expect many more partitions to
fail on rate limits.) Because a refresh like this leaves older years as they were, the site's
footer shows the range of dates the displayed citation counts were fetched on, not just the
time of the last run.

Visitors see the new data on their next page load: `meta.json` is always revalidated, and
partition files are fetched with the export's version in the URL, so browsers never mix cached
files from an older export with the new one.

### Semantic Scholar API key (optional)

The bulk endpoint works without a key, but the unauthenticated pool is shared and returns
HTTP 429 frequently — the ingester retries with exponential backoff and honours `Retry-After`.
If you have a key, refreshes get considerably faster and far more reliable. Put it in a `.env`
file at the project root (gitignored, so it is never committed or published):

```
S2_API_KEY=your-key
```

and load it with uv's `--env-file`:

```bash
uv run --env-file .env cvadmin refresh
```

Never put the key in `config/venues.toml` or the code: both are committed to the public
repository.

A key is limited to **1 request per second, cumulative across all endpoints**. The ingester waits
1.5 s after each request finishes before sending the next — between pages, between partitions,
and before every retry, even when the server answers `Retry-After: 0` — so a refresh stays
under that limit on its own. Do not run two refreshes at once, or use the same key elsewhere
while one is running: the limit is shared.

---

## Extending

**Everything configurable lives in [`config/venues.toml`](config/venues.toml).** Neither the
export nor the frontend hardcodes a venue or a year; the frontend builds its controls from
`site/data/meta.json` at page load. After any change below, run `cvadmin export` and push.

### Adding a venue

Append a block and refresh:

```toml
[[venue]]
key      = "aistats"        # internal id: letters, digits, '-' and '_' only
label    = "AISTATS"        # button text in the UI
s2_query = "AISTATS"        # value sent to Semantic Scholar's ?venue= parameter
```

```bash
uv run cvadmin refresh --venue aistats
uv run cvadmin export
```

`s2_venue_ids` is optional. Semantic Scholar's `?venue=` matching is fuzzy, so pinning the
venue's `publicationVenue.id` guarantees an unrelated venue with a similar name cannot
contaminate the data. To find the id, query the API once:

```bash
curl -s "https://api.semanticscholar.org/graph/v1/paper/search/bulk?venue=AISTATS&year=2024&fields=publicationVenue&limit=5"
```

The ids for the six shipped venues are already in the config file.

### Adding years

Widen the range and refresh the new years:

```toml
[years]
min = 2017
max = 2027
```

```bash
uv run cvadmin refresh --year-from 2027 --year-to 2027
uv run cvadmin export
```

### Changing page-size options

`PAGE_SIZES` in [`src/citation_viewer/config.py`](src/citation_viewer/config.py); it is
written to `meta.json` by the export. A shared URL with any other page size falls back to the
default.

---

## Data notes

- Counts reflect **Semantic Scholar's own venue classification**, which is broader than a
  conference's accepted-papers list: it includes some preprints and adjacent tracks. For
  example, NAACL shows ~97 papers in 2020 even though NAACL held no 2020 meeting.
- **The most recent year is sparse, and unevenly so.** Semantic Scholar indexes a conference
  well after it takes place, so the current year fills in gradually — and at very different
  rates per venue. As of the 2026-12 snapshot, the 2026 column holds 3,723 papers for ACL,
  2,683 for ICLR and 2,328 for EMNLP, but only 97 for NeurIPS, 23 for ICML (held in July) and 7
  for NAACL. (In the 2026-08 snapshot, ACL 2026 already had 3,612 while ICLR had 22.) All six
  venues are fetched by identical code, so the disparity comes from S2's indexing, not from this
  tool. Re-run `cvadmin refresh` for the current year periodically.
- Citation counts are a snapshot from the last refresh, not live values.

## Project layout

```
config/venues.toml            # venues + year range -- the extension point
src/citation_viewer/
  config.py                   # loads and validates venues.toml
  db.py                       # schema, read-only / read-write connections, queries
  ingest.py                   # Semantic Scholar bulk fetch, paging, 429 backoff
  export.py                   # writes site/data/ (static JSON) from the database
  admin.py                    # cvadmin CLI (the only writer)
site/                         # the published static site (no build step)
  index.html, style.css
  app.js                      # UI: controls, URL state, loading partitions
  query.js                    # filtering, sorting, paging (no DOM; tested under Node)
  data/                       # generated by `cvadmin export`; committed
.github/workflows/pages.yml   # deploys site/ to GitHub Pages
data/papers.db                # created by cvadmin; gitignored
tests/                        # pytest suite; no network access required
```

## Tests

```bash
uv run pytest
```

The suite runs entirely offline — Semantic Scholar responses are faked with
`httpx.MockTransport`. `tests/test_query_js.py` runs `site/query.js` under Node.js against a
real export; it is skipped when `node` is not on the `PATH`.

## Data files

`cvadmin export` writes, under `site/data/`:

| File | Contents |
|---|---|
| `meta.json` | Venues (with paper counts), year bounds, page sizes, last refresh time, `fetched_range` (oldest and newest fetch time of the partitions shown), the export `version`, the data `source` and license, and the paper count of every non-empty `(venue, year)` partition |
| `papers/<venue>/<year>.json` | `{"venue", "year", "papers": [[title, citation_count, ref], ...]}` |

`ref` is what the title links to, in compact form: `arXiv:<id>` for
`https://arxiv.org/abs/<id>`, a full `https://` URL used as is, or otherwise a Semantic Scholar
paper id. The browser loads only the partitions the current filters select.

## Data license and attribution

Paper metadata and citation counts come from the
[Semantic Scholar Academic Graph API](https://www.semanticscholar.org/product/api), whose use is
governed by the [Semantic Scholar API License Agreement](https://www.semanticscholar.org/product/api/license).
That agreement leaves the data itself to the licenses that accompany it, and Semantic Scholar's
`papers` collection (titles, years, venues, citation counts, ids) is licensed under
[ODC-BY 1.0](https://opendatacommons.org/licenses/by/1.0/), which permits redistribution with
attribution. Accordingly:

- The site footer credits Semantic Scholar (the API agreement's attribution requirement) and
  states the ODC-BY license.
- `site/data/meta.json` carries the same notice in its `source` field, so the exported data keeps
  its license notice wherever it is copied (ODC-BY §4.2).
- As the dataset's README requests for products and redistributions, please cite:

  > Kinney et al. (2023). *The Semantic Scholar Open Data Platform.*
  > [arXiv:2301.10140](https://arxiv.org/abs/2301.10140)

This project's own code is separate from that data license. The Semantic Scholar logo is not
used, as the agreement ties it to AI2's branding requirements.
