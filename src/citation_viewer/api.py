"""Read-only HTTP API and static frontend host.

Every connection this module opens is read-only (:func:`db.connect_ro`), so the
web tier cannot alter stored papers even if a caller reaches an unexpected code
path. Data updates go through the ``cvadmin`` CLI.
"""

from __future__ import annotations

import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import db
from .config import DEFAULT_PAGE_SIZE, PAGE_SIZES, AppConfig, db_path, get_config

STATIC_DIR = Path(__file__).parent / "static"

_state: dict[str, object] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Open one shared read-only connection for the process."""
    _state["config"] = get_config()
    try:
        _state["conn"] = db.connect_ro(db_path())
    except db.DatabaseMissing:
        _state["conn"] = None  # surfaced per-request as 503, not a boot crash
    yield
    conn = _state.get("conn")
    if conn is not None:
        conn.close()


app = FastAPI(title="Citation Count Viewer", lifespan=lifespan)


def get_conn() -> sqlite3.Connection:
    conn = _state.get("conn")
    if conn is None:
        raise HTTPException(
            status_code=503,
            detail="Paper database is not available. An administrator must run "
                   "'cvadmin init' and 'cvadmin refresh'.",
        )
    return conn


def config() -> AppConfig:
    return _state.get("config") or get_config()


def _parse_venues(raw: str | None, cfg: AppConfig) -> list[str]:
    """Split the comma-separated venues parameter and validate against config.

    Omitting the parameter means "all venues"; passing it empty means "none
    selected", which is a legitimate UI state (the user toggled everything off)
    and yields an empty result rather than an error.
    """
    if raw is None:
        return list(cfg.venue_keys)
    keys = [k.strip() for k in raw.split(",") if k.strip()]
    unknown = [k for k in keys if k not in cfg.venue_keys]
    if unknown:
        raise HTTPException(400, detail=f"unknown venue(s): {', '.join(unknown)}")
    seen: set[str] = set()
    return [k for k in keys if not (k in seen or seen.add(k))]


@app.get("/api/meta")
def meta(conn: sqlite3.Connection = Depends(get_conn)):
    """Everything the frontend needs to build its controls."""
    cfg = config()
    counts = db.venue_counts(conn)
    return {
        "venues": [
            {"key": v.key, "label": v.label, "count": counts.get(v.key, 0)}
            for v in cfg.venues
        ],
        "years": {"min": cfg.year_min, "max": cfg.year_max},
        "page_sizes": list(PAGE_SIZES),
        "default_page_size": DEFAULT_PAGE_SIZE,
        "total_papers": sum(counts.values()),
        "last_refresh": db.get_meta(conn, "last_refresh"),
    }


@app.get("/api/papers")
def papers(
    venues: str | None = Query(None, description="comma-separated venue keys"),
    year_from: int | None = Query(None),
    year_to: int | None = Query(None),
    order: str = Query("desc", pattern="^(asc|desc)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE),
    conn: sqlite3.Connection = Depends(get_conn),
):
    cfg = config()
    if page_size not in PAGE_SIZES:
        raise HTTPException(
            400, detail=f"page_size must be one of {', '.join(map(str, PAGE_SIZES))}"
        )

    keys = _parse_venues(venues, cfg)
    y_from = cfg.clamp_year(year_from if year_from is not None else cfg.year_min)
    y_to = cfg.clamp_year(year_to if year_to is not None else cfg.year_max)
    if y_from > y_to:
        y_from, y_to = y_to, y_from

    total = db.count_papers(conn, keys, y_from, y_to)
    total_pages = max(1, -(-total // page_size))  # ceil
    page = min(page, total_pages)  # a stale deep page clamps to the last one

    rows = db.list_papers(
        conn, keys, y_from, y_to,
        order=order, limit=page_size, offset=(page - 1) * page_size,
    )
    labels = {v.key: v.label for v in cfg.venues}
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "order": order,
        "year_from": y_from,
        "year_to": y_to,
        "venues": keys,
        "items": [
            {
                "paper_id": p.paper_id,
                "title": p.title,
                "venue": labels.get(p.venue_key, p.venue_key),
                "venue_key": p.venue_key,
                "year": p.year,
                "citation_count": p.citation_count,
                "link": (
                    f"https://arxiv.org/abs/{p.arxiv_id}" if p.arxiv_id
                    else p.url or f"https://www.semanticscholar.org/paper/{p.paper_id}"
                ),
            }
            for p in rows
        ],
    }


@app.get("/healthz")
def healthz():
    return {"ok": _state.get("conn") is not None}


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
