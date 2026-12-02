"""Ingestion tests. All HTTP is faked via httpx.MockTransport -- no network."""

import httpx
import pytest

from citation_viewer import db, ingest
from citation_viewer.config import Venue


def record(pid, venue_id="vid-neurips", **kw):
    base = {
        "paperId": pid,
        "title": f"Paper {pid}",
        "year": 2020,
        "citationCount": 10,
        "venue": "Neural Information Processing Systems",
        "publicationVenue": {"id": venue_id, "name": "NeurIPS"},
        "externalIds": {"ArXiv": f"2020.{pid}"},
    }
    base.update(kw)
    return base


def client_for(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


NEURIPS = Venue("neurips", "NeurIPS", "NeurIPS", frozenset({"vid-neurips"}))
OPEN = Venue("open", "Open", "Open")


# ------------------------------- parsing ----------------------------------

def test_parse_paper_maps_fields():
    p = ingest.parse_paper(record("a1"), NEURIPS)
    assert p.paper_id == "a1"
    assert p.title == "Paper a1"
    assert p.venue_key == "neurips"
    assert p.year == 2020
    assert p.citation_count == 10
    assert p.arxiv_id == "2020.a1"
    assert p.url.endswith("a1")


def test_parse_paper_rejects_foreign_venue_id():
    """S2's ?venue= matching is fuzzy; the id whitelist is what makes it exact."""
    assert ingest.parse_paper(record("a1", venue_id="vid-other"), NEURIPS) is None
    assert ingest.parse_paper(record("a1", publicationVenue=None), NEURIPS) is None


def test_venue_without_whitelist_keeps_everything():
    assert ingest.parse_paper(record("a1", venue_id="anything"), OPEN) is not None
    assert ingest.parse_paper(record("a1", publicationVenue=None), OPEN) is not None


@pytest.mark.parametrize("bad", [
    {"paperId": None}, {"title": ""}, {"title": None}, {"year": None},
])
def test_parse_paper_skips_unusable_records(bad):
    assert ingest.parse_paper(record("a1", **bad), NEURIPS) is None


def test_missing_citation_count_defaults_to_zero():
    assert ingest.parse_paper(record("a1", citationCount=None), NEURIPS).citation_count == 0


# ------------------------------- paging -----------------------------------

def test_follows_continuation_tokens():
    pages = {
        None: {"total": 3, "token": "t1", "data": [record("a"), record("b")]},
        "t1": {"total": 3, "token": None, "data": [record("c")]},
    }
    seen_tokens = []

    def handler(request):
        token = request.url.params.get("token")
        seen_tokens.append(token)
        return httpx.Response(200, json=pages[token])

    with client_for(handler) as c:
        papers = ingest.fetch_partition(c, NEURIPS, 2020, sleeper=lambda s: None)

    assert seen_tokens == [None, "t1"]
    assert [p.paper_id for p in papers] == ["a", "b", "c"]


def test_deduplicates_papers_repeated_across_pages():
    pages = {
        None: {"token": "t1", "data": [record("a"), record("b")]},
        "t1": {"token": None, "data": [record("b"), record("c")]},
    }

    def handler(request):
        return httpx.Response(200, json=pages[request.url.params.get("token")])

    with client_for(handler) as c:
        papers = ingest.fetch_partition(c, NEURIPS, 2020, sleeper=lambda s: None)
    assert [p.paper_id for p in papers] == ["a", "b", "c"]


def test_stops_on_empty_page_even_with_a_token():
    def handler(request):
        return httpx.Response(200, json={"token": "endless", "data": []})

    with client_for(handler) as c:
        assert ingest.fetch_partition(c, NEURIPS, 2020, sleeper=lambda s: None) == []


def test_sends_expected_query_parameters():
    captured = {}

    def handler(request):
        captured.update(dict(request.url.params))
        return httpx.Response(200, json={"token": None, "data": []})

    with client_for(handler) as c:
        ingest.fetch_partition(c, NEURIPS, 2019, sleeper=lambda s: None)

    assert captured["venue"] == "NeurIPS"
    assert captured["year"] == "2019"
    assert captured["limit"] == "1000"
    assert "citationCount" in captured["fields"]


# ------------------------------- retries ----------------------------------

def test_retries_after_429_then_succeeds():
    calls = {"n": 0}
    slept = []

    def handler(request):
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(429, text="Too Many Requests")
        return httpx.Response(200, json={"token": None, "data": [record("a")]})

    with client_for(handler) as c:
        papers = ingest.fetch_partition(c, NEURIPS, 2020, sleeper=slept.append)

    assert calls["n"] == 3
    assert len(papers) == 1
    assert len(slept) == 2 and all(s > 0 for s in slept)


def test_honors_retry_after_header():
    calls = {"n": 0}
    slept = []

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "7"})
        return httpx.Response(200, json={"token": None, "data": []})

    with client_for(handler) as c:
        ingest.fetch_partition(c, NEURIPS, 2020, sleeper=slept.append)
    assert slept == [7.0]


@pytest.mark.parametrize("header", ["0", "0.2", "-5"])
def test_retry_after_shorter_than_the_rate_limit_is_raised_to_it(header):
    slept = []
    responses = [httpx.Response(429, headers={"Retry-After": header}),
                 httpx.Response(200, json={"token": None, "data": []})]

    with client_for(lambda request: responses.pop(0)) as c:
        ingest.fetch_partition(c, NEURIPS, 2020, sleeper=slept.append)
    assert slept == [ingest.REQUEST_PAUSE]


def test_requests_are_always_at_least_one_second_apart(conn, config):
    """S2 allows an API key 1 request/second across all endpoints.

    Drives a whole refresh through every path from one request to the next --
    next page, next partition, retry after 429 (with Retry-After: 0), transport
    error, 5xx, a partition that fails outright, and the end-of-run retry pass
    for a partition that ran out of retries -- on a fake clock that only
    sleeping advances, and checks the gap before every request.
    """
    clock = [0.0]
    sent = []
    script = [
        httpx.Response(429, headers={"Retry-After": "0"}),
        httpx.ConnectError("boom"),
        httpx.Response(200, json={"token": "t2", "data": [record("a")]}),
        httpx.Response(200, json={"token": None, "data": [record("b")]}),
        httpx.Response(400, text="bad request"),  # next partition fails outright
        httpx.Response(503),
        httpx.Response(200, json={"token": None, "data": []}),
        # The next partition runs out of retries; the retry pass fetches it.
        *[httpx.Response(429) for _ in range(ingest.MAX_ATTEMPTS)],
    ]

    def handler(request):
        sent.append(clock[0])
        step = script.pop(0) if script else httpx.Response(200, json={"data": []})
        if isinstance(step, Exception):
            raise step
        return step

    def sleeper(seconds):
        clock[0] += seconds

    with client_for(handler) as c:
        results = ingest.refresh(conn, config, client=c, sleeper=sleeper)

    assert not script, "every scripted response was used"
    assert len(results) == 9 and sum(not r.ok for r in results) == 1
    assert len(sent) == 4 + 1 + 2 + ingest.MAX_ATTEMPTS + 5 + 1
    gaps = [later - earlier for earlier, later in zip(sent, sent[1:])]
    assert min(gaps) >= ingest.MIN_REQUEST_INTERVAL


def test_gives_up_after_max_attempts():
    def handler(request):
        return httpx.Response(429)

    with client_for(handler) as c:
        with pytest.raises(ingest.IngestError, match="gave up"):
            ingest.fetch_partition(c, NEURIPS, 2020, sleeper=lambda s: None)


def test_does_not_retry_client_errors():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(400, text="bad request")

    with client_for(handler) as c:
        with pytest.raises(ingest.IngestError, match="HTTP 400"):
            ingest.fetch_partition(c, NEURIPS, 2020, sleeper=lambda s: None)
    assert calls["n"] == 1


def test_retries_transport_errors():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("boom")
        return httpx.Response(200, json={"token": None, "data": [record("a")]})

    with client_for(handler) as c:
        papers = ingest.fetch_partition(c, NEURIPS, 2020, sleeper=lambda s: None)
    assert len(papers) == 1


# ------------------------------- refresh ----------------------------------

def test_refresh_writes_every_partition(conn, config):
    def handler(request):
        venue = request.url.params["venue"]
        year = request.url.params["year"]
        vid = {"NeurIPS": "vid-neurips", "ICML": "vid-icml", "OpenVenue": "x"}[venue]
        return httpx.Response(200, json={
            "token": None,
            "data": [record(f"{venue}-{year}-{i}", venue_id=vid, year=int(year))
                     for i in range(3)],
        })

    with client_for(handler) as c:
        results = ingest.refresh(conn, config, client=c, sleeper=lambda s: None)

    assert len(results) == 9  # 3 venues x 3 years
    assert all(r.ok and r.count == 3 for r in results)
    assert db.venue_counts(conn) == {"neurips": 9, "icml": 9, "openvenue": 9}
    assert db.get_meta(conn, "last_refresh") is not None


def test_refresh_honors_venue_and_year_selection(conn, config):
    def handler(request):
        return httpx.Response(200, json={"token": None, "data": [record("p")]})

    with client_for(handler) as c:
        results = ingest.refresh(
            conn, config, venue_keys=["icml"], year_from=2018, year_to=2019,
            client=c, sleeper=lambda s: None,
        )
    assert [(r.venue_key, r.year) for r in results] == [("icml", 2018), ("icml", 2019)]


def test_refresh_continues_past_a_failing_partition(conn, config):
    """One rate-limited venue-year must not cost the whole multi-minute run."""
    def handler(request):
        venue = request.url.params["venue"]
        year = request.url.params["year"]
        if year == "2018":
            return httpx.Response(429)
        vid = {"NeurIPS": "vid-neurips", "ICML": "vid-icml", "OpenVenue": "x"}[venue]
        return httpx.Response(200, json={
            "token": None,
            "data": [record(f"{venue}-{year}", venue_id=vid, year=int(year))],
        })

    with client_for(handler) as c:
        results = ingest.refresh(conn, config, client=c, sleeper=lambda s: None)

    failed = [r for r in results if not r.ok]
    assert len(failed) == 3 and all(r.year == 2018 for r in failed)
    assert len([r for r in results if r.ok]) == 6
    assert sum(db.venue_counts(conn).values()) == 6


def test_partitions_that_run_out_of_retries_get_one_more_try(conn, config):
    """429s come in bursts; a partition that exhausted its retries is tried
    again once at the end of the run, after a cooldown."""
    calls = {}
    slept = []

    def handler(request):
        venue, year = request.url.params["venue"], request.url.params["year"]
        calls[(venue, year)] = calls.get((venue, year), 0) + 1
        if year == "2018" and calls[(venue, year)] <= ingest.MAX_ATTEMPTS:
            return httpx.Response(429)
        vid = {"NeurIPS": "vid-neurips", "ICML": "vid-icml", "OpenVenue": "x"}[venue]
        return httpx.Response(200, json={
            "token": None,
            "data": [record(f"{venue}-{year}", venue_id=vid, year=int(year))],
        })

    with client_for(handler) as c:
        results = ingest.refresh(conn, config, client=c, sleeper=slept.append)

    assert all(r.ok for r in results)
    assert [r.year for r in results] == [2017, 2018, 2019] * 3  # original order kept
    assert calls[("NeurIPS", "2018")] == ingest.MAX_ATTEMPTS + 1
    assert slept.count(ingest.RETRY_PASS_COOLDOWN) == 1
    assert sum(db.venue_counts(conn).values()) == 9


def test_errors_that_would_recur_are_not_retried_at_the_end(conn, config):
    calls = {"n": 0}
    slept = []

    def handler(request):
        calls["n"] += 1
        return httpx.Response(400, text="bad request")

    with client_for(handler) as c:
        results = ingest.refresh(conn, config, client=c, sleeper=slept.append)

    assert calls["n"] == 9  # one request per partition, no retry pass
    assert not any(r.ok or r.retryable for r in results)
    assert ingest.RETRY_PASS_COOLDOWN not in slept


def test_a_paper_is_stored_once_even_if_two_venues_claim_it(conn, config):
    """paper_id is the primary key, so a paper can never appear twice in a list.

    The shipped venues have disjoint publicationVenue whitelists, so this cannot
    happen with the default config. It becomes reachable only if someone adds a
    venue with no `s2_venue_ids`, and the last partition ingested wins.
    """
    def handler(request):
        # Every venue reports the same paper.
        return httpx.Response(200, json={
            "token": None,
            "data": [record("shared", venue_id="x", year=2017)],
        })

    with client_for(handler) as c:
        ingest.refresh(conn, config, venue_keys=["openvenue"], year_from=2017,
                       year_to=2017, client=c, sleeper=lambda s: None)
        ingest.refresh(conn, config, venue_keys=["neurips"], year_from=2017,
                       year_to=2017, client=c, sleeper=lambda s: None)

    assert conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0] == 1


def test_malformed_json_on_200_is_retried_not_fatal():
    """A truncated body must not abort a 20-minute refresh."""
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, text="<html>gateway hiccup</html>")
        return httpx.Response(200, json={"token": None, "data": [record("a")]})

    with client_for(handler) as c:
        papers = ingest.fetch_partition(c, NEURIPS, 2020, sleeper=lambda s: None)
    assert calls["n"] == 2 and len(papers) == 1


def test_persistently_malformed_json_gives_up_cleanly():
    def handler(request):
        return httpx.Response(200, text="not json")

    with client_for(handler) as c:
        with pytest.raises(ingest.IngestError, match="malformed JSON"):
            ingest.fetch_partition(c, NEURIPS, 2020, sleeper=lambda s: None)
