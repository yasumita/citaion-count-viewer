"""API tests against a temp database, driven through FastAPI's TestClient."""

import pytest
from fastapi.testclient import TestClient

from citation_viewer import api, db
from conftest import make_papers


@pytest.fixture
def client(db_file, config, monkeypatch):
    conn = db.connect_rw(db_file)
    db.replace_partition(conn, "neurips", 2017, make_papers("neurips", 2017, [100, 50, 5]), "t")
    db.replace_partition(conn, "neurips", 2018, make_papers("neurips", 2018, [200, 1]), "t")
    db.replace_partition(conn, "icml", 2017, make_papers("icml", 2017, [80, 8]), "t")
    db.replace_partition(conn, "icml", 2019, make_papers("icml", 2019, [7]), "t")
    db.set_meta(conn, "last_refresh", "2026-08-28T00:00:00+00:00")
    conn.close()

    monkeypatch.setattr(api, "db_path", lambda: db_file)
    monkeypatch.setattr(api, "get_config", lambda: config)
    with TestClient(api.app) as c:
        yield c


def titles(response):
    return [i["title"] for i in response.json()["items"]]


def cites(response):
    return [i["citation_count"] for i in response.json()["items"]]


def test_meta_describes_the_configured_venues_and_years(client):
    body = client.get("/api/meta").json()
    assert [v["key"] for v in body["venues"]] == ["neurips", "icml", "openvenue"]
    assert [v["label"] for v in body["venues"]] == ["NeurIPS", "ICML", "OpenVenue"]
    assert [v["count"] for v in body["venues"]] == [5, 3, 0]
    assert body["years"] == {"min": 2017, "max": 2019}
    assert body["page_sizes"] == [10, 20, 50, 100]
    assert body["default_page_size"] == 50
    assert body["total_papers"] == 8
    assert body["last_refresh"].startswith("2026-08-28")


def test_defaults_to_all_venues_and_the_full_year_range(client):
    body = client.get("/api/papers").json()
    assert body["total"] == 8
    assert body["year_from"] == 2017 and body["year_to"] == 2019
    assert body["order"] == "desc"


def test_descending_is_the_default_order(client):
    assert cites(client.get("/api/papers")) == [200, 100, 80, 50, 8, 7, 5, 1]


def test_ascending_order(client):
    assert cites(client.get("/api/papers?order=asc")) == [1, 5, 7, 8, 50, 80, 100, 200]


def test_venue_filter(client):
    assert client.get("/api/papers?venues=icml").json()["total"] == 3
    assert client.get("/api/papers?venues=neurips,icml").json()["total"] == 8


def test_year_filter(client):
    assert client.get("/api/papers?year_from=2017&year_to=2017").json()["total"] == 5
    assert client.get("/api/papers?year_from=2019&year_to=2019").json()["total"] == 1


def test_inverted_year_range_is_swapped_not_rejected(client):
    body = client.get("/api/papers?year_from=2019&year_to=2017").json()
    assert (body["year_from"], body["year_to"]) == (2017, 2019)
    assert body["total"] == 8


def test_out_of_range_years_are_clamped(client):
    body = client.get("/api/papers?year_from=1900&year_to=2999").json()
    assert (body["year_from"], body["year_to"]) == (2017, 2019)


def test_no_venues_selected_returns_an_empty_page_not_an_error(client):
    r = client.get("/api/papers?venues=")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 0 and body["items"] == [] and body["total_pages"] == 1


def test_unknown_venue_is_rejected(client):
    r = client.get("/api/papers?venues=neurips,bogus")
    assert r.status_code == 400
    assert "bogus" in r.json()["detail"]


def test_duplicate_venue_keys_do_not_duplicate_rows(client):
    assert client.get("/api/papers?venues=icml,icml").json()["total"] == 3


@pytest.mark.parametrize("size, pages", [(10, 1), (20, 1)])
def test_page_size_drives_page_count(client, size, pages):
    body = client.get(f"/api/papers?page_size={size}").json()
    assert body["page_size"] == size and body["total_pages"] == pages


def test_paging_splits_results(client):
    p1 = client.get("/api/papers?page_size=10&page=1&order=desc")
    assert len(p1.json()["items"]) == 8
    small = client.get("/api/papers?page_size=10&page=1&venues=neurips")
    assert small.json()["total_pages"] == 1


def test_page_beyond_the_end_clamps_to_the_last_page(client):
    body = client.get("/api/papers?page=99&page_size=10").json()
    assert body["page"] == 1
    assert len(body["items"]) == 8


def test_rejects_unsupported_page_size(client):
    r = client.get("/api/papers?page_size=37")
    assert r.status_code == 400
    assert "10, 20, 50, 100" in r.json()["detail"]


def test_rejects_bad_order(client):
    assert client.get("/api/papers?order=sideways").status_code == 422


def test_rejects_page_below_one(client):
    assert client.get("/api/papers?page=0").status_code == 422


def test_items_carry_a_display_label_and_link(client):
    item = client.get("/api/papers?page_size=10").json()["items"][0]
    assert item["venue"] == "NeurIPS" and item["venue_key"] == "neurips"
    assert item["link"].startswith("https://")
    assert set(item) == {
        "paper_id", "title", "venue", "venue_key", "year", "citation_count", "link",
    }


def test_arxiv_id_is_preferred_for_the_link(db_file, config, monkeypatch):
    conn = db.connect_rw(db_file)
    db.replace_partition(conn, "neurips", 2017, [
        db.Paper("p1", "With arXiv", "neurips", 2017, 5,
                 url="https://www.semanticscholar.org/paper/p1", arxiv_id="1234.5678"),
        db.Paper("p2", "Without arXiv", "neurips", 2017, 4,
                 url="https://www.semanticscholar.org/paper/p2", arxiv_id=None),
    ], "t")
    conn.close()
    monkeypatch.setattr(api, "db_path", lambda: db_file)
    monkeypatch.setattr(api, "get_config", lambda: config)
    with TestClient(api.app) as c:
        items = c.get("/api/papers").json()["items"]
    assert items[0]["link"] == "https://arxiv.org/abs/1234.5678"
    assert items[1]["link"] == "https://www.semanticscholar.org/paper/p2"


def test_paging_over_ties_never_repeats_or_drops_a_paper(db_file, config, monkeypatch):
    conn = db.connect_rw(db_file)
    db.replace_partition(conn, "neurips", 2017, make_papers("neurips", 2017, [0] * 45), "t")
    conn.close()
    monkeypatch.setattr(api, "db_path", lambda: db_file)
    monkeypatch.setattr(api, "get_config", lambda: config)

    seen = []
    with TestClient(api.app) as c:
        first = c.get("/api/papers?page_size=10&page=1").json()
        assert first["total_pages"] == 5
        for page in range(1, 6):
            body = c.get(f"/api/papers?page_size=10&page={page}").json()
            seen.extend(i["paper_id"] for i in body["items"])
    assert len(seen) == 45 and len(set(seen)) == 45


def test_serves_the_frontend(client):
    r = client.get("/")
    assert r.status_code == 200 and "Citation Count Viewer" in r.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/style.css").status_code == 200


def test_no_route_can_write(client):
    """The API exposes no data-mutating endpoint; refresh is admin-CLI only."""
    methods = {m for route in api.app.routes for m in getattr(route, "methods", set())}
    assert methods <= {"GET", "HEAD"}


def test_reports_503_when_the_database_is_absent(tmp_path, config, monkeypatch):
    monkeypatch.setattr(api, "db_path", lambda: tmp_path / "absent.db")
    monkeypatch.setattr(api, "get_config", lambda: config)
    with TestClient(api.app) as c:
        assert c.get("/healthz").json() == {"ok": False}
        r = c.get("/api/meta")
        assert r.status_code == 503 and "cvadmin" in r.json()["detail"]
