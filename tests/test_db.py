import sqlite3

import pytest

from citation_viewer import db
from conftest import make_papers


def seed(conn):
    db.replace_partition(conn, "neurips", 2017, make_papers("neurips", 2017, [100, 50, 5]), "t")
    db.replace_partition(conn, "neurips", 2018, make_papers("neurips", 2018, [200, 1]), "t")
    db.replace_partition(conn, "icml", 2017, make_papers("icml", 2017, [80, 8]), "t")
    db.replace_partition(conn, "icml", 2019, make_papers("icml", 2019, [7]), "t")


def ids(papers):
    return [p.paper_id for p in papers]


def test_partition_papers_returns_one_partition_ordered_by_id(conn):
    seed(conn)
    db.replace_partition(conn, "neurips", 2019, [
        db.Paper("b", "B", "neurips", 2019, 1),
        db.Paper("a", "A", "neurips", 2019, 9, arxiv_id="1234.5678"),
    ], "t")
    papers = db.partition_papers(conn, "neurips", 2019)
    assert ids(papers) == ["a", "b"]
    assert papers[0].arxiv_id == "1234.5678" and papers[0].citation_count == 9
    assert ids(db.partition_papers(conn, "icml", 2018)) == []


def test_replace_partition_removes_stale_rows(conn):
    db.replace_partition(conn, "neurips", 2017, make_papers("neurips", 2017, [1, 2, 3]), "t1")
    db.replace_partition(conn, "neurips", 2017, make_papers("neurips", 2017, [9]), "t2")
    assert len(db.partition_papers(conn, "neurips", 2017)) == 1
    rows = db.ingest_report(conn)
    assert [(r["venue_key"], r["year"], r["paper_count"], r["fetched_at"]) for r in rows] == [
        ("neurips", 2017, 1, "t2")
    ]


def test_replace_partition_leaves_other_partitions_alone(conn):
    seed(conn)
    db.replace_partition(conn, "neurips", 2017, [], "t")
    assert db.partition_papers(conn, "neurips", 2017) == []
    assert len(db.partition_papers(conn, "neurips", 2018)) == 2
    assert db.venue_counts(conn)["icml"] == 3


def test_venue_counts_and_meta(conn):
    seed(conn)
    assert db.venue_counts(conn) == {"neurips": 5, "icml": 3}
    assert db.get_meta(conn, "last_refresh") is None
    db.set_meta(conn, "last_refresh", "2026-08-28T00:00:00")
    db.set_meta(conn, "last_refresh", "2026-08-29T00:00:00")
    assert db.get_meta(conn, "last_refresh") == "2026-08-29T00:00:00"


def test_read_only_connection_cannot_write(db_file):
    """The read-only connection that export and status use rejects writes."""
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
