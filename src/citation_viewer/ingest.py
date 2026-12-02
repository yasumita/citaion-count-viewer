"""Fetch papers from the Semantic Scholar Graph API into the local database.

Uses the ``/paper/search/bulk`` endpoint, which returns up to 1000 papers per
request plus a continuation token. Unauthenticated callers share a small rate
limit pool and see HTTP 429 often, so retry/backoff here is load-bearing rather
than defensive: without it a full refresh reliably loses partitions.
"""

from __future__ import annotations

import logging
import os
import random
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterator

import httpx

from .config import AppConfig, Venue
from .db import Paper, replace_partition, set_meta

log = logging.getLogger("citation_viewer.ingest")

BULK_URL = "https://api.semanticscholar.org/graph/v1/paper/search/bulk"
FIELDS = "paperId,title,year,venue,publicationVenue,citationCount,externalIds"
PAGE_LIMIT = 1000

# Semantic Scholar allows an API key "1 request per second, cumulative across
# all endpoints". Every path from one request to the next -- the next page, the
# next partition, a retry -- waits at least REQUEST_PAUSE after the previous
# request *finished*, so requests reach S2 at least that far apart however the
# network delays them. Keep REQUEST_PAUSE above MIN_REQUEST_INTERVAL, with or
# without a key, and never run two refreshes with the same key at once.
MIN_REQUEST_INTERVAL = 1.0  # seconds; S2's per-key limit
REQUEST_PAUSE = 1.5         # seconds; the limit plus margin
MAX_ATTEMPTS = 6
# Partitions that still fail after MAX_ATTEMPTS get one more try at the end of
# the run, after this pause: 429s come in bursts, so they often succeed then.
RETRY_PASS_COOLDOWN = 60.0  # seconds
BASE_BACKOFF = 4.0       # seconds; doubles per attempt
MAX_BACKOFF = 90.0
RETRY_STATUS = {429, 500, 502, 503, 504}


class IngestError(Exception):
    """A partition could not be fetched.

    ``transient`` marks failures that only ran out of retries (rate limits,
    outages), as opposed to errors that would recur, such as HTTP 400.
    """

    def __init__(self, message: str, transient: bool = False):
        super().__init__(message)
        self.transient = transient


@dataclass
class PartitionResult:
    venue_key: str
    year: int
    count: int
    error: str | None = None
    retryable: bool = False  # failed only because retries ran out

    @property
    def ok(self) -> bool:
        return self.error is None


def build_client(timeout: float = 60.0) -> httpx.Client:
    """HTTP client, carrying an API key from ``S2_API_KEY`` when one is set."""
    headers = {"User-Agent": "citation-count-viewer/0.1 (local research tool)"}
    api_key = os.environ.get("S2_API_KEY")
    if api_key:
        headers["x-api-key"] = api_key
    return httpx.Client(timeout=timeout, headers=headers)


def _sleep_for(attempt: int, retry_after: str | None) -> float:
    """Backoff delay, honoring Retry-After when the server sends one.

    Never shorter than REQUEST_PAUSE: a retry is a request too, so it keeps to
    the rate limit even if the server answers ``Retry-After: 0``.
    """
    delay = None
    if retry_after:
        try:
            delay = float(retry_after)
        except ValueError:
            pass
    if delay is None:
        # jitter: avoid lockstep retries
        delay = BASE_BACKOFF * (2 ** attempt) * (0.7 + 0.6 * random.random())
    return min(max(delay, REQUEST_PAUSE), MAX_BACKOFF)


def _get_page(client: httpx.Client, params: dict, sleeper=time.sleep) -> dict:
    last_error: str = "no attempt made"
    for attempt in range(MAX_ATTEMPTS):
        try:
            response = client.get(BULK_URL, params=params)
        except httpx.HTTPError as exc:
            last_error = f"{type(exc).__name__}: {exc}"
        else:
            if response.status_code == 200:
                try:
                    return response.json()
                except ValueError as exc:
                    # A truncated or HTML body on a 200 is transient in practice;
                    # treat it as retryable rather than letting it abort the run.
                    last_error = f"malformed JSON body: {exc}"
                    if attempt < MAX_ATTEMPTS - 1:
                        delay = _sleep_for(attempt, None)
                        log.warning("  %s -- retrying in %.1fs", last_error, delay)
                        sleeper(delay)
                    continue
            last_error = f"HTTP {response.status_code}: {response.text[:200]}"
            if response.status_code not in RETRY_STATUS:
                raise IngestError(last_error)
            retry_after = response.headers.get("Retry-After")
            if attempt < MAX_ATTEMPTS - 1:
                delay = _sleep_for(attempt, retry_after)
                log.warning("  %s -- retrying in %.1fs", last_error, delay)
                sleeper(delay)
                continue
        if attempt < MAX_ATTEMPTS - 1:
            delay = _sleep_for(attempt, None)
            log.warning("  %s -- retrying in %.1fs", last_error, delay)
            sleeper(delay)
    raise IngestError(f"gave up after {MAX_ATTEMPTS} attempts: {last_error}", transient=True)


def parse_paper(record: dict, venue: Venue) -> Paper | None:
    """Convert one API record, or None if it should not be stored.

    Filters out records whose publicationVenue id falls outside the venue's
    configured whitelist -- S2's ?venue= matching is fuzzy, so this keeps an
    unrelated venue with a similar name from contaminating the data.
    """
    paper_id = record.get("paperId")
    title = (record.get("title") or "").strip()
    if not paper_id or not title:
        return None

    pub_venue = record.get("publicationVenue") or {}
    if not venue.accepts(pub_venue.get("id")):
        return None

    year = record.get("year")
    if year is None:
        return None

    external = record.get("externalIds") or {}
    return Paper(
        paper_id=paper_id,
        title=title,
        venue_key=venue.key,
        year=int(year),
        citation_count=int(record.get("citationCount") or 0),
        url=record.get("url") or f"https://www.semanticscholar.org/paper/{paper_id}",
        arxiv_id=external.get("ArXiv"),
    )


def fetch_partition(
    client: httpx.Client,
    venue: Venue,
    year: int,
    sleeper=time.sleep,
) -> list[Paper]:
    """All papers for one (venue, year), following continuation tokens."""
    papers: list[Paper] = []
    seen: set[str] = set()
    params = {
        "venue": venue.s2_query,
        "year": str(year),
        "fields": FIELDS,
        "limit": str(PAGE_LIMIT),
    }
    token: str | None = None
    page = 0
    while True:
        page_params = dict(params)
        if token:
            page_params["token"] = token
        payload = _get_page(client, page_params, sleeper=sleeper)
        page += 1

        records = payload.get("data") or []
        for record in records:
            paper = parse_paper(record, venue)
            # The API can repeat a paper across token pages; the DB primary key
            # would absorb it, but dedupe here so reported counts stay honest.
            if paper and paper.paper_id not in seen:
                seen.add(paper.paper_id)
                papers.append(paper)

        token = payload.get("token")
        if not token or not records:
            break
        sleeper(REQUEST_PAUSE)
    log.debug("  %s %d: %d pages, %d papers kept", venue.key, year, page, len(papers))
    return papers


def iter_partitions(
    config: AppConfig,
    venue_keys: list[str] | None,
    year_from: int,
    year_to: int,
) -> Iterator[tuple[Venue, int]]:
    selected = venue_keys or list(config.venue_keys)
    for key in selected:
        venue = config.venue(key)
        for year in range(year_from, year_to + 1):
            yield venue, year


def _refresh_partition(
    conn, client: httpx.Client, venue: Venue, year: int, label: str, sleeper,
) -> PartitionResult:
    try:
        papers = fetch_partition(client, venue, year, sleeper=sleeper)
    except IngestError as exc:
        log.error("%s FAILED: %s", label, exc)
        return PartitionResult(venue.key, year, 0, str(exc), retryable=exc.transient)
    fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    count = replace_partition(conn, venue.key, year, papers, fetched_at)
    log.info("%s -> %d papers", label, count)
    return PartitionResult(venue.key, year, count)


def refresh(
    conn,
    config: AppConfig,
    venue_keys: list[str] | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    client: httpx.Client | None = None,
    sleeper=time.sleep,
) -> list[PartitionResult]:
    """Refresh every selected (venue, year); returns one result per partition.

    A partition that fails is recorded and skipped rather than aborting the run:
    a full refresh takes many minutes, and one rate-limited venue-year should
    not cost all the others. Partitions that only ran out of retries get one
    more try at the end, after RETRY_PASS_COOLDOWN.
    """
    year_from = config.year_min if year_from is None else year_from
    year_to = config.year_max if year_to is None else year_to
    partitions = list(iter_partitions(config, venue_keys, year_from, year_to))

    owns_client = client is None
    client = client or build_client()
    results: list[PartitionResult] = []
    try:
        for i, (venue, year) in enumerate(partitions, start=1):
            if i > 1:
                sleeper(REQUEST_PAUSE)
            label = f"[{i}/{len(partitions)}] {venue.label} {year}"
            results.append(_refresh_partition(conn, client, venue, year, label, sleeper))

        retry = [i for i, r in enumerate(results) if r.retryable]
        if retry:
            log.info(
                "%d partition(s) ran out of retries; trying them once more in %.0fs",
                len(retry), RETRY_PASS_COOLDOWN,
            )
            sleeper(RETRY_PASS_COOLDOWN)
            for n, i in enumerate(retry, start=1):
                if n > 1:
                    sleeper(REQUEST_PAUSE)
                venue, year = partitions[i]
                label = f"[retry {n}/{len(retry)}] {venue.label} {year}"
                results[i] = _refresh_partition(conn, client, venue, year, label, sleeper)
    finally:
        if owns_client:
            client.close()

    if any(r.ok for r in results):
        set_meta(
            conn,
            "last_refresh",
            datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
    return results
