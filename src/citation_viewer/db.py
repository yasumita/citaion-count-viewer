"""SQLite schema, connections, and the paper queries.

The database is the admin's working copy; the public site never touches it and
is built from it by ``cvadmin export``. Only ``cvadmin refresh``/``init`` open it
with :func:`connect_rw`; the export and ``status`` use :func:`connect_ro`, which
opens SQLite's ``mode=ro`` URI and so cannot modify the data.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

SCHEMA = """
CREATE TABLE IF NOT EXISTS papers (
    paper_id       TEXT PRIMARY KEY,
    title          TEXT NOT NULL,
    venue_key      TEXT NOT NULL,
    year           INTEGER NOT NULL,
    citation_count INTEGER NOT NULL DEFAULT 0,
    url            TEXT,
    arxiv_id       TEXT
);

-- Serves the common filter (venue + year) and keeps the sort column adjacent.
CREATE INDEX IF NOT EXISTS idx_papers_scan
    ON papers(venue_key, year, citation_count);
CREATE INDEX IF NOT EXISTS idx_papers_cite
    ON papers(citation_count);

CREATE TABLE IF NOT EXISTS ingest_log (
    venue_key   TEXT    NOT NULL,
    year        INTEGER NOT NULL,
    fetched_at  TEXT    NOT NULL,
    paper_count INTEGER NOT NULL,
    PRIMARY KEY (venue_key, year)
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


@dataclass(frozen=True)
class Paper:
    paper_id: str
    title: str
    venue_key: str
    year: int
    citation_count: int
    url: str | None = None
    arxiv_id: str | None = None


class DatabaseMissing(Exception):
    """The database file does not exist yet (run ``cvadmin init``)."""


def connect_rw(path: str | Path) -> sqlite3.Connection:
    """Read/write connection. Admin CLI only."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def connect_ro(path: str | Path) -> sqlite3.Connection:
    """Read-only connection, for commands that must not mutate data."""
    path = Path(path)
    if not path.exists():
        raise DatabaseMissing(
            f"database not found at {path}; run 'cvadmin init' then 'cvadmin refresh'"
        )
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(path: str | Path) -> None:
    with connect_rw(path) as conn:
        conn.executescript(SCHEMA)


def replace_partition(
    conn: sqlite3.Connection,
    venue_key: str,
    year: int,
    papers: Iterable[Paper],
    fetched_at: str,
) -> int:
    """Atomically swap in the papers for one (venue, year).

    Replacing the whole partition rather than upserting means papers that S2 has
    since reclassified out of this venue/year do not linger as stale rows.
    """
    rows = [
        (p.paper_id, p.title, venue_key, year, p.citation_count, p.url, p.arxiv_id)
        for p in papers
    ]
    with conn:  # one transaction: delete + insert + log
        conn.execute(
            "DELETE FROM papers WHERE venue_key = ? AND year = ?", (venue_key, year)
        )
        conn.executemany(
            "INSERT OR REPLACE INTO papers"
            " (paper_id, title, venue_key, year, citation_count, url, arxiv_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.execute(
            "INSERT INTO ingest_log (venue_key, year, fetched_at, paper_count)"
            " VALUES (?, ?, ?, ?)"
            " ON CONFLICT(venue_key, year) DO UPDATE SET"
            " fetched_at = excluded.fetched_at, paper_count = excluded.paper_count",
            (venue_key, year, fetched_at, len(rows)),
        )
    return len(rows)


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    with conn:
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


_PAPER_COLUMNS = "paper_id, title, venue_key, year, citation_count, url, arxiv_id"


def _to_paper(r: sqlite3.Row) -> Paper:
    return Paper(
        paper_id=r["paper_id"],
        title=r["title"],
        venue_key=r["venue_key"],
        year=r["year"],
        citation_count=r["citation_count"],
        url=r["url"],
        arxiv_id=r["arxiv_id"],
    )


def _where(venue_keys: Sequence[str], year_from: int, year_to: int) -> tuple[str, list]:
    placeholders = ", ".join("?" for _ in venue_keys)
    clause = f"WHERE venue_key IN ({placeholders}) AND year BETWEEN ? AND ?"
    return clause, [*venue_keys, year_from, year_to]


def count_papers(
    conn: sqlite3.Connection,
    venue_keys: Sequence[str],
    year_from: int,
    year_to: int,
) -> int:
    if not venue_keys:
        return 0
    clause, params = _where(venue_keys, year_from, year_to)
    row = conn.execute(f"SELECT COUNT(*) AS n FROM papers {clause}", params).fetchone()
    return int(row["n"])


def list_papers(
    conn: sqlite3.Connection,
    venue_keys: Sequence[str],
    year_from: int,
    year_to: int,
    order: str = "desc",
    limit: int = 50,
    offset: int = 0,
) -> list[Paper]:
    """Page of papers ordered by citation count.

    ``paper_id`` is a secondary sort key so the ordering is *total*: citation
    counts tie constantly at the low end, and without a stable tiebreak SQLite
    may order tied rows differently between the queries backing two pages,
    which would duplicate some rows and skip others as the user pages through.
    """
    if not venue_keys:
        return []
    direction = "ASC" if order == "asc" else "DESC"
    clause, params = _where(venue_keys, year_from, year_to)
    sql = (
        f"SELECT {_PAPER_COLUMNS} FROM papers {clause}"
        f" ORDER BY citation_count {direction}, paper_id ASC"
        " LIMIT ? OFFSET ?"
    )
    rows = conn.execute(sql, [*params, limit, offset]).fetchall()
    return [_to_paper(r) for r in rows]


def partition_papers(conn: sqlite3.Connection, venue_key: str, year: int) -> list[Paper]:
    """Every paper of one (venue, year), ordered by ``paper_id``.

    The fixed order keeps the exported file stable between refreshes, so only
    rows whose data actually changed show up in a diff.
    """
    rows = conn.execute(
        f"SELECT {_PAPER_COLUMNS} FROM papers"
        " WHERE venue_key = ? AND year = ? ORDER BY paper_id",
        (venue_key, year),
    ).fetchall()
    return [_to_paper(r) for r in rows]


def venue_counts(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute(
        "SELECT venue_key, COUNT(*) AS n FROM papers GROUP BY venue_key"
    ).fetchall()
    return {r["venue_key"]: int(r["n"]) for r in rows}


def ingest_report(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT venue_key, year, fetched_at, paper_count FROM ingest_log"
        " ORDER BY venue_key, year"
    ).fetchall()
