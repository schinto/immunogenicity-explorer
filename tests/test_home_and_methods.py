"""Public regression tests for Spec 006 slice 1: Home, redirect and shared shell.

Covers AC1/AC1a (Home content and bibliography), AC2 (legacy query redirect),
AC3 (canonical cohort journeys) and the server-rendered part of AC4/AC4a (exact
five-link navigation and current state). These tests never load cohort data for
Home or for the redirect, and they make no external request.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from ida.app import DataUnavailableError, app, get_cohorts, reset_cohorts_cache
from ida.models import Cohort

client = TestClient(app)

LEAD = (
    "Find reported anti-drug antibody frequencies and inspect the study context "
    "behind each observation."
)
NOTICE = (
    "ADA rates of different therapeutics are not comparable without their clinical "
    "context. This page serves research only and makes no medical or regulatory statement."
)
NOTES_URL = (
    "https://github.com/schinto/immunogenicity-explorer/blob/"
    "79785be59b2b8f15c2b540ee0ea4faa43c2ac1a2/docs/research/"
    "lessons_for_immunogenicity_explorer.md"
)

EXPECTED_NAV = [
    ("Home", "/"),
    ("Overview", "/overview"),
    ("Cohorts", "/cohorts"),
    ("Therapeutics", "/therapeutics"),
    ("Methods", "/about/methods"),
]


@pytest.fixture
def no_data(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Make any cohort load fail loudly, so Home cannot depend on data."""

    def _fail() -> list[Cohort]:
        raise AssertionError("Home must not load cohort data")

    app.dependency_overrides[get_cohorts] = _fail
    yield
    app.dependency_overrides.pop(get_cohorts, None)
    reset_cohorts_cache()


@pytest.fixture
def with_data() -> Iterator[list[Cohort]]:
    """Serve a small deterministic cohort set at `/cohorts`."""
    cohorts = [
        Cohort(
            row_id=f"CT{index:04d}_A1_001",
            trial_id=f"CT{index:04d}",
            inn_name="Adalimumab" if index % 2 == 0 else "Beta",
            indication_category="Inflammation",
            route="Subcutaneous",
            n_analyzed=100,
            n_ada_positive=10,
            ada_frequency_percent=10.0,
        )
        for index in range(60)
    ]
    app.dependency_overrides[get_cohorts] = lambda: cohorts
    yield cohorts
    app.dependency_overrides.pop(get_cohorts, None)
    reset_cohorts_cache()


def _nav(html: str) -> list[tuple[str, str, bool]]:
    nav = re.search(r'<nav id="primary-navigation"[^>]*>(.*?)</nav>', html, re.S)
    assert nav is not None
    return [
        (m.group("text"), m.group("href"), "aria-current" in m.group("current"))
        for m in re.finditer(
            r'<a href="(?P<href>[^"]+)"(?P<current>[^>]*)>(?P<text>[^<]*)</a>',
            nav.group(1),
        )
    ]


# --- AC1 / AC1a: Home content -------------------------------------------------


def test_home_renders_without_data_or_script(no_data: None) -> None:
    response = client.get("/")

    assert response.status_code == 200
    html = response.text
    assert "<h1" in html and re.search(
        r"<h1[^>]*>Explore clinical immunogenicity evidence</h1>", html
    )
    assert LEAD in html
    assert "For research only" in html
    assert NOTICE in html
    # No cohort table and no dashboard mount on Home.
    assert "<table" not in html.lower()
    assert "overview-dashboard" not in html
    assert "<script" not in html.lower()


def test_home_has_ordered_actions_and_task_links(no_data: None) -> None:
    html = client.get("/").text

    primary = html.index('href="/therapeutics">Explore therapeutics')
    secondary = html.index('href="/overview">View overview')
    assert primary < secondary

    tasks = [
        html.index('href="#ada">Understand ADA'),
        html.index('href="/cohorts">Investigate cohorts'),
        html.index('href="/about/methods">Review methods'),
    ]
    assert tasks == sorted(tasks)


def test_home_puts_ada_anchor_on_the_first_question(no_data: None) -> None:
    html = client.get("/").text

    # The fragment lands on the first question, not the framing heading.
    assert re.search(r'<h3[^>]*id="ada"[^>]*>What is immunogenicity\?</h3>', html)
    framing = re.search(r"<h2[^>]*>Understand ADA</h2>", html)
    assert framing is not None
    assert 'id="ada"' not in framing.group(0)


def test_home_lists_all_eighteen_sources_in_order(no_data: None) -> None:
    html = client.get("/").text

    positions = [html.index(f'id="source-{n}"') for n in range(1, 19)]
    assert positions == sorted(positions)
    for n in range(1, 19):
        assert f"[{n}]" in html
    assert NOTES_URL in html


def test_home_has_illustrations_with_text_equivalents(no_data: None) -> None:
    html = client.get("/").text

    assert "Reading one ADA frequency" in html
    assert "4 / 16 = 25%" in html
    assert "Two signals meet" in html
    assert "How anti-drug antibodies can form" in html
    assert "For specialists" in html


def test_home_citation_targets_resolve_on_the_page(no_data: None) -> None:
    html = client.get("/").text
    targets = set(re.findall(r'href="#(source-[0-9]+)"', html))
    ids = set(re.findall(r'id="(source-[0-9]+)"', html))
    assert targets and targets <= ids


# --- AC2: legacy query redirect ----------------------------------------------


@pytest.mark.parametrize("path", ["/", "/?"])
def test_empty_query_serves_home(no_data: None, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 200
    assert "Explore clinical immunogenicity evidence" in response.text


@pytest.mark.parametrize(
    "query",
    [
        "inn=adalimumab",
        "page=2",
        "inn=adalimumab&page=2",
        "inn=&page=",
        "zzz=1&zzz=2",
        "indication=A%26B&route=x%2Fy",
        "page=999",
        "inn=%C3%A4",
    ],
)
def test_legacy_query_redirects_to_cohorts_unchanged(query: str) -> None:
    response = client.get(f"/?{query}", follow_redirects=False)

    assert response.status_code == 307
    assert response.headers["location"] == f"/cohorts?{query}"


def test_redirect_location_has_no_scheme_authority_or_fragment() -> None:
    response = client.get("/?inn=adalimumab", follow_redirects=False)
    location = response.headers["location"]
    assert location.startswith("/cohorts?")
    assert "://" not in location
    assert "#" not in location


def test_encoded_control_sequence_is_not_decoded() -> None:
    response = client.get("/?page=1%00", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "/cohorts?page=1%00"


def test_following_the_redirect_matches_direct_cohorts(with_data: list[Cohort]) -> None:
    redirect = client.get("/?inn=Adalimumab&page=1", follow_redirects=False)
    assert redirect.status_code == 307
    location = redirect.headers["location"]

    followed = client.get(location)
    direct = client.get("/cohorts?inn=Adalimumab&page=1")
    assert followed.status_code == direct.status_code == 200
    assert followed.text == direct.text


def _call_raw_query(query: bytes) -> tuple[int, dict[bytes, bytes]]:
    from starlette.testclient import TestClient as _TC  # noqa: F401  (documented runner)

    messages: list[dict] = []

    async def receive() -> dict:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict) -> None:
        messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/",
        "raw_path": b"/",
        "root_path": "",
        "query_string": query,
        "headers": [(b"host", b"testserver")],
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
    }
    asyncio.run(app(scope, receive, send))
    start = next(m for m in messages if m["type"] == "http.response.start")
    return start["status"], dict(start.get("headers", []))


@pytest.mark.parametrize("byte", [0x00, 0x01, 0x09, 0x0A, 0x1F, 0x7F])
def test_literal_control_octet_is_rejected_without_location(byte: int) -> None:
    status, headers = _call_raw_query(b"page=1" + bytes([byte]))

    assert status == 400
    assert b"location" not in headers


# AC2 permits every received non-control octet to reach `Location` unchanged, so
# the transport must neither percent-encode, decode nor drop bytes. These cases
# are read straight off the ASGI `http.response.start` message: no HTTP client
# follows the redirect or normalises the header on the way.
_RAW_BYTE_QUERIES = [
    (b"inn=a\x80z", b"/cohorts?inn=a\x80z"),
    (b"x=\xff", b"/cohorts?x=\xff"),
    (b"x=a b", b"/cohorts?x=a b"),
    (b"page=1%00", b"/cohorts?page=1%00"),
    (b"x=%0A%7F", b"/cohorts?x=%0A%7F"),
]


@pytest.mark.parametrize(("query", "location"), _RAW_BYTE_QUERIES)
def test_raw_query_octets_reach_the_redirect_header_unchanged(
    query: bytes, location: bytes
) -> None:
    status, headers = _call_raw_query(query)

    assert status == 307
    assert headers[b"location"] == location


# --- AC3: canonical cohort journeys ------------------------------------------


def test_cohorts_is_canonical_and_forms_target_it(with_data: list[Cohort]) -> None:
    html = client.get("/cohorts").text

    assert '<form id="filters" class="filter-form" method="get" action="/cohorts">' in html
    assert "<table" in html
    assert "60 results" in html


def test_empty_state_reset_targets_cohorts(with_data: list[Cohort]) -> None:
    html = client.get("/cohorts?inn=doesnotexist").text
    assert 'id="reset-filters"' in html
    assert re.search(r'id="reset-filters"[^>]*href="/cohorts"', html)


def test_pagination_links_are_relative_under_cohorts(with_data: list[Cohort]) -> None:
    html = client.get("/cohorts").text
    assert 'rel="next" href="?page=2"' in html


def test_overview_no_js_link_targets_cohorts() -> None:
    html = client.get("/overview").text
    assert 'id="cohort-table-link" href="/cohorts"' in html


# --- AC4 / AC4a: exact navigation --------------------------------------------


@pytest.mark.parametrize(
    ("path", "current"),
    [
        ("/", "Home"),
        ("/overview", "Overview"),
        ("/cohorts", "Cohorts"),
        ("/therapeutics", "Therapeutics"),
        ("/about/methods", "Methods"),
    ],
)
def test_primary_navigation_exact_pairs_and_single_current(
    no_data: None, path: str, current: str
) -> None:
    # `/cohorts` needs data; provide it only for that destination.
    app.dependency_overrides[get_cohorts] = lambda: [
        Cohort(
            "CT0000_A1_001", "CT0000", "Adalimumab", "Inflammation", "Subcutaneous", 100, 10, 10.0
        )
    ]
    try:
        html = client.get(path).text
    finally:
        app.dependency_overrides.pop(get_cohorts, None)
        reset_cohorts_cache()

    links = _nav(html)
    assert [(text, href) for text, href, _ in links] == EXPECTED_NAV
    assert [text for text, _, is_current in links if is_current] == [current]


def test_unavailable_cohorts_keeps_exactly_one_current(monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise() -> list[Cohort]:
        raise DataUnavailableError("The cohort data is not available.")

    app.dependency_overrides[get_cohorts] = _raise
    try:
        response = client.get("/cohorts")
    finally:
        app.dependency_overrides.pop(get_cohorts, None)
        reset_cohorts_cache()

    assert response.status_code == 503
    links = _nav(response.text)
    assert [(text, href) for text, href, _ in links] == EXPECTED_NAV
    assert [text for text, _, is_current in links if is_current] == ["Cohorts"]
