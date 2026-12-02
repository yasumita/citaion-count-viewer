"""Browser query logic (site/query.js), run under Node against a real export.

On GitHub Pages the browser does the filtering, sorting and paging a server
used to do, so these tests feed files written by `cvadmin export` through
query.js the same way site/app.js does. Skipped when Node.js is not installed.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from citation_viewer import db, export
from conftest import make_papers

NODE = shutil.which("node")
QUERY_JS = Path(__file__).resolve().parents[1] / "site" / "query.js"

pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")

# Mirrors the refresh()/show() path in site/app.js.
HARNESS = r"""
const Q = require(process.argv[1]);
let input = "";
process.stdin.on("data", (d) => { input += d; }).on("end", () => {
  const { meta, rows, search } = JSON.parse(input);
  const state = Q.stateFromQuery(meta, search);
  const parts = Q.partitionsFor(meta, state.venues, state.yearFrom, state.yearTo);
  const sorted = Q.sortPapers(meta, parts, (p) => rows[p.venue + "/" + p.year], state.order);
  const page = Q.pageOf(sorted, state.page, state.pageSize);
  state.page = page.page;  // render() keeps the clamped page before writeUrl()
  page.items.forEach((item) => { item.link = Q.paperLink(item.ref); });
  process.stdout.write(JSON.stringify({ state, page, query: Q.queryFromState(state) }));
});
"""


CALL = r"""
const Q = require(process.argv[1]);
const [fn, ...args] = JSON.parse(process.argv[2]);
process.stdout.write(JSON.stringify(Q[fn](...args)));
"""


def call(fn, *args):
    """Call one exported query.js function under Node and return its result."""
    result = subprocess.run(
        [NODE, "-e", CALL, str(QUERY_JS), json.dumps([fn, *args])],
        capture_output=True, text=True, check=True,
    )
    return json.loads(result.stdout)


def seed(conn):
    db.replace_partition(conn, "neurips", 2017, make_papers("neurips", 2017, [100, 50, 5]), "t")
    db.replace_partition(conn, "neurips", 2018, make_papers("neurips", 2018, [200, 1]), "t")
    db.replace_partition(conn, "icml", 2017, make_papers("icml", 2017, [80, 8]), "t")
    db.replace_partition(conn, "icml", 2019, make_papers("icml", 2019, [7]), "t")


@pytest.fixture
def site(conn, config, tmp_path):
    """Export the database, then return a function that queries the export."""
    out = tmp_path / "data"

    def query(search=""):
        export.export_site(conn, config, out)
        meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
        rows = {
            f"{venue}/{year}": json.loads(
                (out / "papers" / venue / f"{year}.json").read_text(encoding="utf-8")
            )["papers"]
            for venue, years in meta["partitions"].items()
            for year in years
        }
        result = subprocess.run(
            [NODE, "-e", HARNESS, str(QUERY_JS)],
            input=json.dumps({"meta": meta, "rows": rows, "search": search}),
            capture_output=True, text=True, check=True,
        )
        return json.loads(result.stdout)

    return query


@pytest.fixture
def query(conn, site):
    seed(conn)
    return site


def cites(result):
    return [i["citation_count"] for i in result["page"]["items"]]


def test_defaults_to_all_venues_and_the_full_year_range(query):
    result = query()
    assert result["state"]["venues"] == ["neurips", "icml", "openvenue"]
    assert (result["state"]["yearFrom"], result["state"]["yearTo"]) == (2017, 2019)
    assert result["state"]["order"] == "desc"
    assert result["state"]["pageSize"] == 50
    assert result["page"]["total"] == 8


def test_descending_is_the_default_order(query):
    assert cites(query()) == [200, 100, 80, 50, 8, 7, 5, 1]


def test_ascending_order(query):
    assert cites(query("order=asc")) == [1, 5, 7, 8, 50, 80, 100, 200]


def test_unknown_order_falls_back_to_descending(query):
    assert cites(query("order=sideways")) == [200, 100, 80, 50, 8, 7, 5, 1]


def test_venue_filter(query):
    assert query("venues=icml")["page"]["total"] == 3
    assert query("venues=neurips,icml")["page"]["total"] == 8


def test_year_filter(query):
    assert query("year_from=2017&year_to=2017")["page"]["total"] == 5
    assert query("year_from=2019&year_to=2019")["page"]["total"] == 1


def test_inverted_year_range_moves_the_end_up_to_the_start(query):
    result = query("year_from=2019&year_to=2017")
    assert (result["state"]["yearFrom"], result["state"]["yearTo"]) == (2019, 2019)
    assert result["page"]["total"] == 1


def test_out_of_range_years_fall_back_to_the_full_range(query):
    result = query("year_from=1900&year_to=2999")
    assert (result["state"]["yearFrom"], result["state"]["yearTo"]) == (2017, 2019)


def test_no_venues_selected_is_an_empty_page_not_an_error(query):
    page = query("venues=")["page"]
    assert page["total"] == 0 and page["items"] == [] and page["total_pages"] == 1


def test_unknown_and_repeated_venues_are_dropped(query):
    assert query("venues=neurips,bogus")["state"]["venues"] == ["neurips"]
    result = query("venues=icml,icml")
    assert result["state"]["venues"] == ["icml"]
    assert result["page"]["total"] == 3


@pytest.mark.parametrize("size, pages", [(10, 1), (20, 1)])
def test_page_size_drives_page_count(query, size, pages):
    page = query(f"page_size={size}")["page"]
    assert page["page_size"] == size and page["total_pages"] == pages


def test_unsupported_page_size_falls_back_to_the_default(query):
    assert query("page_size=37")["page"]["page_size"] == 50


def test_page_beyond_the_end_clamps_to_the_last_page(query):
    result = query("page=99&page_size=10")
    assert result["page"]["page"] == 1
    assert len(result["page"]["items"]) == 8
    assert "page=1" in result["query"]


def test_page_below_one_starts_at_the_first_page(query):
    assert query("page=0")["page"]["page"] == 1


def test_state_round_trips_through_the_url(query):
    search = "venues=icml%2Cneurips&year_from=2018&year_to=2019&order=asc&page_size=10&page=1"
    assert query(search)["query"] == search


def test_items_carry_a_display_label_and_link(query):
    item = query("page_size=10")["page"]["items"][0]
    assert item["venue"] == "NeurIPS" and item["venue_key"] == "neurips"
    assert item["year"] == 2018 and item["citation_count"] == 200
    assert item["link"] == "https://www.semanticscholar.org/paper/neurips-2018-000"


def test_links_prefer_arxiv_then_a_custom_url_then_semantic_scholar(conn, site):
    db.replace_partition(conn, "neurips", 2017, [
        db.Paper("p1", "With arXiv", "neurips", 2017, 5,
                 url="https://www.semanticscholar.org/paper/p1", arxiv_id="1234.5678"),
        db.Paper("p2", "Custom URL", "neurips", 2017, 4, url="https://example.org/p2"),
        db.Paper("p3", "Without arXiv", "neurips", 2017, 3,
                 url="https://www.semanticscholar.org/paper/p3"),
    ], "t")
    assert [i["link"] for i in site()["page"]["items"]] == [
        "https://arxiv.org/abs/1234.5678",
        "https://example.org/p2",
        "https://www.semanticscholar.org/paper/p3",
    ]


@pytest.mark.parametrize("order", ["desc", "asc"])
def test_paging_over_ties_never_repeats_or_drops_a_paper(conn, site, order):
    db.replace_partition(conn, "neurips", 2017, make_papers("neurips", 2017, [0] * 45), "t")
    db.replace_partition(conn, "icml", 2018, make_papers("icml", 2018, [0] * 15), "t")
    seen = []
    for page in range(1, 7):
        result = site(f"page_size=10&page={page}&order={order}")
        assert result["page"]["total_pages"] == 6
        seen.extend(i["ref"] for i in result["page"]["items"])
    assert len(seen) == 60 and len(set(seen)) == 60


def test_freshness_names_one_date_when_every_partition_was_fetched_that_day():
    meta = {"fetched_range": {"oldest": "2026-12-02T15:13:25+00:00",
                              "newest": "2026-12-02T15:48:44+00:00"}}
    assert call("freshnessText", meta) == "Citation counts as of 2026-12-02 (UTC)."


def test_freshness_names_the_span_after_a_partial_refresh():
    meta = {"fetched_range": {"oldest": "2026-08-27T17:20:55+00:00",
                              "newest": "2026-12-02T15:48:44+00:00"}}
    text = call("freshnessText", meta)
    assert "between 2026-08-27 and 2026-12-02" in text


def test_freshness_is_empty_without_a_range():
    assert call("freshnessText", {"fetched_range": None}) == ""
