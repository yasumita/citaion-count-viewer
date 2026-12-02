"""Write the paper database out as the static files the site reads.

GitHub Pages serves files, not queries, so the published site cannot open
SQLite. ``cvadmin export`` instead turns the database into JSON that the browser
filters, sorts and pages itself (see ``site/query.js``)::

    <out>/meta.json                   venues, years, page sizes, partition counts
    <out>/papers/<venue>/<year>.json  the papers of one (venue, year) partition

Splitting by partition means the browser downloads only what the current
filters select. Each row is ``[title, citation_count, ref]``, where ``ref`` is
what the title links to, in the most compact form available:

* ``"arXiv:<id>"``      -> ``https://arxiv.org/abs/<id>``
* ``"https://..."``     -> used as is (a non-default URL recorded at ingest)
* anything else         -> a Semantic Scholar paper id

The output is deterministic -- rows ordered by paper id, one per line -- so
re-exporting unchanged data leaves git clean, and a refresh that only moves
citation counts shows up as a line-level diff of the rows that changed.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import db
from .config import DEFAULT_PAGE_SIZE, PAGE_SIZES, AppConfig

FORMAT = 1
ROW_FIELDS = ("title", "citation_count", "ref")
S2_PAPER_URL = "https://www.semanticscholar.org/paper/"

# Paper records are Semantic Scholar's "papers" collection, which is licensed
# under ODC-BY 1.0 and asks redistributions to cite the paper below. The
# export redistributes that data, so it carries the notice with it.
SOURCE = {
    "name": "Semantic Scholar Academic Graph",
    "url": "https://www.semanticscholar.org/product/api",
    "license": "ODC-BY-1.0",
    "license_url": "https://opendatacommons.org/licenses/by/1.0/",
    "citation": (
        "Kinney et al. (2023). The Semantic Scholar Open Data Platform. "
        "arXiv:2301.10140. https://arxiv.org/abs/2301.10140"
    ),
}


class ExportError(Exception):
    """The export could not be written."""


@dataclass(frozen=True)
class ExportSummary:
    out_dir: Path
    version: str
    papers: int
    partitions: int
    size_bytes: int
    # Configured (venue, year) partitions that `cvadmin refresh` never fetched.
    never_ingested: tuple[tuple[str, int], ...]


def paper_ref(paper: db.Paper) -> str:
    """The compact link target stored for a paper (see the module docstring)."""
    if paper.arxiv_id:
        return f"arXiv:{paper.arxiv_id}"
    url = paper.url or ""
    if url.startswith(("https://", "http://")) and url != S2_PAPER_URL + paper.paper_id:
        return url
    return paper.paper_id


def _row(paper: db.Paper) -> str:
    return json.dumps(
        [paper.title, paper.citation_count, paper_ref(paper)],
        ensure_ascii=False, separators=(",", ":"),
    )


def _partition_json(venue_key: str, year: int, papers: list[db.Paper]) -> str:
    rows = ",\n".join(_row(p) for p in papers)
    return f'{{"venue":{json.dumps(venue_key)},"year":{year},"papers":[\n{rows}\n]}}\n'


def export_site(
    conn: sqlite3.Connection, config: AppConfig, out_dir: str | Path,
) -> ExportSummary:
    """Write ``meta.json`` and every non-empty partition file into ``out_dir``.

    Only the venues and years in ``config`` are exported, so narrowing
    venues.toml takes papers off the site without touching the database.
    ``out_dir`` is replaced as a whole, which drops partition files left over
    from a previous export; the new tree is built beside it first, so an
    interrupted export leaves the previous one in place.
    """
    out_dir = Path(out_dir)
    _check_replaceable(out_dir)
    fetched_at = {(r["venue_key"], r["year"]): r["fetched_at"] for r in db.ingest_report(conn)}

    partitions: dict[str, str] = {}          # relative path -> file content
    counts: dict[str, dict[str, int]] = {}   # venue -> {year: papers}
    for venue in config.venues:
        for year in config.years:
            papers = db.partition_papers(conn, venue.key, year)
            if papers:
                partitions[f"papers/{venue.key}/{year}.json"] = (
                    _partition_json(venue.key, year, papers)
                )
                counts.setdefault(venue.key, {})[str(year)] = len(papers)

    # When the shown citation counts were fetched. A refresh of only recent
    # years leaves older partitions as they were, so the time of the last run
    # alone would overstate how current the whole site is.
    shown_fetched = sorted(
        fetched_at[(venue, int(year))]
        for venue, years in counts.items() for year in years
        if (venue, int(year)) in fetched_at
    )
    venue_totals = {v.key: sum(counts.get(v.key, {}).values()) for v in config.venues}
    meta = {
        "format": FORMAT,
        "version": "",  # filled in below, once the content it hashes is final
        "source": SOURCE,
        "last_refresh": db.get_meta(conn, "last_refresh"),
        "fetched_range": (
            {"oldest": shown_fetched[0], "newest": shown_fetched[-1]} if shown_fetched else None
        ),
        "years": {"min": config.year_min, "max": config.year_max},
        "page_sizes": list(PAGE_SIZES),
        "default_page_size": DEFAULT_PAGE_SIZE,
        "row_fields": list(ROW_FIELDS),
        "total_papers": sum(venue_totals.values()),
        "venues": [
            {"key": v.key, "label": v.label, "count": venue_totals[v.key]}
            for v in config.venues
        ],
        "partitions": counts,
    }
    # The frontend appends the version to partition URLs, so browsers holding
    # a cached copy from an older export fetch fresh files instead of mixing
    # old partitions with new metadata.
    digest = hashlib.sha256(json.dumps(meta, sort_keys=True).encode())
    for path in sorted(partitions):
        digest.update(f"\0{path}\0".encode())
        digest.update(partitions[path].encode())
    meta["version"] = digest.hexdigest()[:12]
    files = {"meta.json": json.dumps(meta, ensure_ascii=False, indent=2) + "\n", **partitions}

    out_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".export-", dir=out_dir.parent))
    try:
        for rel, content in files.items():
            target = staging / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        _swap_in(staging, out_dir)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    return ExportSummary(
        out_dir=out_dir,
        version=meta["version"],
        papers=meta["total_papers"],
        partitions=len(partitions),
        size_bytes=sum(len(c.encode()) for c in files.values()),
        never_ingested=tuple(
            (v.key, y) for v in config.venues for y in config.years
            if (v.key, y) not in fetched_at
        ),
    )


def _check_replaceable(out_dir: Path) -> None:
    """Refuse to replace a directory that is not a previous export."""
    if not out_dir.exists():
        return
    if not out_dir.is_dir():
        raise ExportError(f"{out_dir} exists and is not a directory")
    if any(out_dir.iterdir()) and not (out_dir / "meta.json").is_file():
        raise ExportError(
            f"refusing to replace {out_dir}: it is not empty and holds no meta.json "
            "from a previous export"
        )


def _swap_in(staging: Path, out_dir: Path) -> None:
    if not out_dir.exists():
        staging.rename(out_dir)
        return
    trash = Path(tempfile.mkdtemp(prefix=".export-old-", dir=out_dir.parent))
    try:
        out_dir.rename(trash / out_dir.name)
        try:
            staging.rename(out_dir)
        except BaseException:
            (trash / out_dir.name).rename(out_dir)  # put the previous export back
            raise
    finally:
        shutil.rmtree(trash, ignore_errors=True)
