import sqlite3

import pytest

from citation_viewer import db
from conftest import make_papers


def seed(conn):
    db.replace_partition(conn, "neurips", 2017, make_papers("neurips", 2017, [100, 50, 5]), "t")
    db.replace_partition(conn, "neurips", 2018, make_papers("neurips", 2018, [200, 1]), "t")
    db.replace_partition(conn, "icml", 2017, make_papers("icml", 2017, [80, 8]), "t")
    db.replace_partition(conn, "icml", 2019, make_papers("icml", 2019, [7]), "t")


def test_filters_by_venue(conn):
    seed(conn)
    assert db.count_papers(conn, ["neurips"], 2017, 2019) == 5
    assert db.count_papers(conn, ["icml"], 2017, 2019) == 3
    assert db.count_papers(conn, ["neurips", "icml"], 2017, 2019) == 8


def test_filters_by_year_range(conn):
    seed(conn)
    assert db.count_papers(conn, ["neurips", "icml"], 2017, 2017) == 5
    assert db.count_papers(conn, ["neurips", "icml"], 2018, 2019) == 3
    assert db.count_papers(conn, ["neurips", "icml"], 2019, 2019) == 1


def test_no_venues_selected_is_empty_not_an_error(conn):
    seed(conn)
    assert db.count_papers(conn, [], 2017, 2019) == 0
    assert db.list_papers(conn, [], 2017, 2019) == []


def test_descending_order(conn):
    seed(conn)
    rows = db.list_papers(conn, ["neurips", "icml"], 2017, 2019, order="desc", limit=100)
    assert [r.citation_count for r in rows] == [200, 100, 80, 50, 8, 7, 5, 1]


def test_ascending_order(conn):
    seed(conn)
    rows = db.list_papers(conn, ["neurips", "icml"], 2017, 2019, order="asc", limit=100)
    assert [r.citation_count for r in rows] == [1, 5, 7, 8, 50, 80, 100, 200]


def test_paging_over_tied_citation_counts_is_lossless(conn):
    """Every row appears exactly once when paging through heavy ties.

    Low citation counts tie constantly in the real data. Without the paper_id
    tiebreak in the ORDER BY, SQLite is free to order tied rows differently
    between the two queries backing two adjacent pages, which silently
    duplicates some papers and drops others.
    """
    db.replace_partition(conn, "neurips", 2017, make_papers("neurips", 2017, [0] * 47), "t")
    seen = []
    page_size = 10
    for page in range(5):
        rows = db.list_papers(
            conn, ["neurips"], 2017, 2017,
            order="desc", limit=page_size, offset=page * page_size,
        )
        seen.extend(r.paper_id for r in rows)
    assert len(seen) == 47
    assert len(set(seen)) == 47


def test_replace_partition_removes_stale_rows(conn):
    db.replace_partition(conn, "neurips", 2017, make_papers("neurips", 2017, [1, 2, 3]), "t1")
    db.replace_partition(conn, "neurips", 2017, make_papers("neurips", 2017, [9]), "t2")
    assert db.count_papers(conn, ["neurips"], 2017, 2017) == 1
    rows = db.ingest_report(conn)
    assert [(r["venue_key"], r["year"], r["paper_count"], r["fetched_at"]) for r in rows] == [
        ("neurips", 2017, 1, "t2")
    ]


def test_replace_partition_leaves_other_partitions_alone(conn):
    seed(conn)
    db.replace_partition(conn, "neurips", 2017, [], "t")
    assert db.count_papers(conn, ["neurips"], 2017, 2017) == 0
    assert db.count_papers(conn, ["neurips"], 2018, 2018) == 2
    assert db.count_papers(conn, ["icml"], 2017, 2019) == 3


def test_venue_counts_and_meta(conn):
    seed(conn)
    assert db.venue_counts(conn) == {"neurips": 5, "icml": 3}
    assert db.get_meta(conn, "last_refresh") is None
    db.set_meta(conn, "last_refresh", "2026-08-28T00:00:00")
    db.set_meta(conn, "last_refresh", "2026-08-29T00:00:00")
    assert db.get_meta(conn, "last_refresh") == "2026-08-29T00:00:00"


def test_web_connection_cannot_write(db_file):
    """The admin boundary: the read-only connection the API uses rejects writes."""
    ro = db.connect_ro(db_file)
    try:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            ro.execute(
                "INSERT INTO papers (paper_id, title, venue_key, year, citation_count)"
                " VALUES ('x', 'T', 'neurips', 2020, 0)"
            )
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            ro.execute("DELETE FROM papers")
    finally:
        ro.close()


def test_connect_ro_reports_a_missing_database(tmp_path):
    with pytest.raises(db.DatabaseMissing, match="cvadmin init"):
        db.connect_ro(tmp_path / "absent.db")
