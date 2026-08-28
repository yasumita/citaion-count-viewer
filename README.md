# Citation Count Viewer

[日本語版: README-ja.md](README-ja.md)

A self-hosted web app for browsing papers from selected machine-learning / NLP venues,
sorted by citation count.

- Toggle each venue on/off with a single click
- Pick a start and end year from dropdowns
- Sort by citation count, ascending or descending
- Page through results 10 / 20 / 50 / 100 at a time
- Titles link out to arXiv (or Semantic Scholar when there is no arXiv id)

Paper data is **ingested into a local SQLite database ahead of time**, so browsing never
touches the Semantic Scholar API. Refreshing that data is an administrator-only operation.

---

## Requirements

- Python 3.12+
- [`uv`](https://docs.astral.sh/uv/)

No Node.js and no build step: the frontend is plain HTML/CSS/JS served by the API.

> **Note:** if `uv` was installed to `~/.local/bin`, that directory may not be on your `PATH`
> in non-interactive shells. Either add it, or invoke `~/.local/bin/uv` directly.

## Setup

```bash
uv sync
```

## First run

The database ships empty (it is gitignored), so an administrator must populate it once:

```bash
uv run cvadmin init
uv run cvadmin refresh
```

A full refresh covers 6 venues × 10 years = 60 partitions and takes roughly **10–25 minutes**
against the unauthenticated Semantic Scholar API. It is resumable in the sense that any subset
can be re-run independently (see below).

## Running the app

```bash
uv run uvicorn citation_viewer.api:app --host 127.0.0.1 --port 8000
```

Then open <http://127.0.0.1:8000>.

The current filter state lives in the URL query string, so any view can be bookmarked or
shared and the browser Back button works as expected.

---

## Administration

Data updates require **shell access to the host as a user who can write the database file**.
This is enforced structurally, not by convention:

- The web application exposes **no route that writes** — every endpoint is `GET`.
- The web application opens SQLite through a **read-only URI** (`file:…?mode=ro`), so it cannot
  modify papers even if it were reached through an unexpected code path.
- All mutation lives in the `cvadmin` CLI, which is a separate console script.

For a stricter deployment, run `cvadmin` as an admin user who owns `data/papers.db`, and run
uvicorn as a service account with read-only permission on that file.

### CLI

```bash
uv run cvadmin init                                     # create the schema
uv run cvadmin refresh                                  # all venues, all years
uv run cvadmin refresh --venue neurips --venue icml     # only these venues (repeatable)
uv run cvadmin refresh --year-from 2025 --year-to 2026  # only these years
uv run cvadmin status                                   # what is stored, per venue x year
uv run cvadmin refresh -v                               # verbose (per-request logging)
```

Refreshing replaces one `(venue, year)` partition at a time inside a single transaction, so a
run can be interrupted and repeated safely, and papers that Semantic Scholar has since
reclassified do not linger as stale rows.

**The web server does not need restarting after a refresh.** Its read-only connection sees each
committed partition on the next query, so you can refresh while the app is serving traffic.
(Venue counts shown on the toggle buttons come from page load, so an open browser tab shows the
new numbers after a reload.)

Keeping citation counts current usually just means re-running the recent years periodically:

```bash
uv run cvadmin refresh --year-from 2024 --year-to 2026
```

### Semantic Scholar API key (optional)

The bulk endpoint works without a key, but the unauthenticated pool is shared and returns
HTTP 429 frequently — the ingester retries with exponential backoff and honours `Retry-After`.
If you have a key, set it and refreshes get considerably faster:

```bash
S2_API_KEY=your-key uv run cvadmin refresh
```

---

## Extending

**Everything configurable lives in [`config/venues.toml`](config/venues.toml).** Neither the API
nor the frontend hardcodes a venue or a year; the frontend builds its controls from `/api/meta`
at page load.

### Adding a venue

Append a block and refresh:

```toml
[[venue]]
key      = "aistats"        # internal id, stored in the database
label    = "AISTATS"        # button text in the UI
s2_query = "AISTATS"        # value sent to Semantic Scholar's ?venue= parameter
```

```bash
uv run cvadmin refresh --venue aistats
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
```

### Changing page-size options

`PAGE_SIZES` in [`src/citation_viewer/config.py`](src/citation_viewer/config.py). The API
rejects any page size outside that set, so a hand-crafted request cannot ask for an unbounded page.

---

## Data notes

- Counts reflect **Semantic Scholar's own venue classification**, which is broader than a
  conference's accepted-papers list: it includes some preprints and adjacent tracks. For
  example, NAACL shows ~97 papers in 2020 even though NAACL held no 2020 meeting.
- **The most recent year is sparse, and unevenly so.** Semantic Scholar indexes a conference
  well after it takes place, so the current year fills in gradually — and at very different
  rates per venue. As of the 2026-08 snapshot, ACL 2026 held 3,612 papers while NeurIPS had 73,
  ICLR 22, ICML 17, EMNLP 20 and NAACL 7. Those ACL records carry DBLP/DOI/arXiv identifiers and
  S2's canonical ACL venue id, but no ACL Anthology id; all six venues are fetched by identical
  code, so the disparity comes from S2's indexing, not from this tool. Re-run
  `cvadmin refresh` for the current year periodically.
- Citation counts are a snapshot from the last refresh, not live values.

## Project layout

```
config/venues.toml            # venues + year range -- the extension point
src/citation_viewer/
  config.py                   # loads and validates venues.toml
  db.py                       # schema, read-only / read-write connections, queries
  ingest.py                   # Semantic Scholar bulk fetch, paging, 429 backoff
  admin.py                    # cvadmin CLI (the only writer)
  api.py                      # FastAPI app, read-only
  static/                     # frontend (no build step)
data/papers.db                # created by cvadmin; gitignored
tests/                        # pytest suite; no network access required
```

## Tests

```bash
uv run pytest
```

The suite runs entirely offline — Semantic Scholar responses are faked with
`httpx.MockTransport`.

## API

| Endpoint | Purpose |
|---|---|
| `GET /api/meta` | Venues, year bounds, page sizes, last refresh time |
| `GET /api/papers` | `venues`, `year_from`, `year_to`, `order`, `page`, `page_size` |
| `GET /healthz` | Whether the database is loaded |

```bash
curl "http://127.0.0.1:8000/api/papers?venues=neurips,iclr&year_from=2020&year_to=2022&order=desc&page=1&page_size=10"
```

## Attribution

Paper metadata and citation counts come from the
[Semantic Scholar Academic Graph API](https://www.semanticscholar.org/product/api).
