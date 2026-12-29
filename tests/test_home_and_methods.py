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
from decimal import Decimal
from fractions import Fraction
from html import unescape as html_unescape
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ida.app import DataUnavailableError, app, get_cohorts, reset_cohorts_cache
from ida.data_v2 import ProjectedRow, Snapshot, _parse_source_percent, _routed_derived
from ida.models import Cohort
from ida.overview import OverviewFilters, _exact_difference, _source_diagnostics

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

BASELINE_SOURCE_HREFS = [
    "https://doi.org/10.3389/fimmu.2026.1816949",
    "https://doi.org/10.1002/psp4.70184",
    NOTES_URL,
    "https://www.ncbi.nlm.nih.gov/sites/books/NBK26926/",
    "https://www.ncbi.nlm.nih.gov/sites/books/NBK27142/",
    "https://doi.org/10.26508/lsa.202302095",
    "https://doi.org/10.3389/fimmu.2023.1215939",
    "https://www.fda.gov/regulatory-information/search-fda-guidance-documents/"
    "immunogenicity-testing-therapeutic-protein-products-developing-and-validating-"
    "assays-anti-drug",
    "https://www.hhs.gov/guidance/sites/default/files/hhs-guidance-documents/FDA/"
    "Immunogenicity-Assessment-for-Therapeutic-Protein-Products.pdf",
    "https://doi.org/10.3389/fimmu.2024.1457993",
    "https://doi.org/10.3389/fimmu.2017.00500",
    "https://doi.org/10.3389/fimmu.2026.1751717",
    "https://doi.org/10.1080/17576180.2026.2677736",
    "https://doi.org/10.1080/17576180.2026.2672455",
    "https://doi.org/10.1080/17576180.2026.2667854",
    "https://www.ncbi.nlm.nih.gov/books/NBK338448/",
    "https://database.ich.org/sites/default/files/M10_Guideline_Step4_2022_0524.pdf#page=7",
    "https://www.fda.gov/regulatory-information/search-fda-guidance-documents/"
    "bioanalytical-method-validation-biomarkers",
]

# Every inline citation link in document order: 38 individual links in 22
# claim tails (16 prose tails with 27 links, the possible-effects tail and the
# five mechanism steps with two links each).
EXPECTED_CITE_HREFS = (
    ["#source-1"]
    + ["#source-1", "#source-3"]
    + ["#source-1", "#source-3"]
    + ["#source-1", "#source-2", "#source-3"]
    + ["#source-9"]
    + ["#source-4", "#source-5"] * 5
    + ["#source-1"]
    + ["#source-16"]
    + ["#source-8", "#source-10"]
    + ["#source-1"]
    + ["#source-12"]
    + ["#source-8", "#source-13", "#source-14"]
    + ["#source-8", "#source-9", "#source-15"]
    + ["#source-8", "#source-17", "#source-18"]
    + ["#source-7"]
    + ["#source-6"]
    + ["#source-11"]
    + ["#source-8"]
)

LEGACY_ALIASES = {
    "sources-1-3": "source-1",
    "sources-1-2-3": "source-1",
    "sources-4-5": "source-4",
    "sources-8-10": "source-8",
    "sources-8-12-13": "source-8",
    "sources-8-13-14": "source-8",
    "sources-8-9-15": "source-8",
    "sources-8-17-18": "source-8",
}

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
        html.index('href="#ada">Understand anti-drug antibodies (ADA)'),
        html.index('href="/cohorts">Investigate cohorts'),
        html.index('href="/about/methods">Review methods'),
    ]
    assert tasks == sorted(tasks)


def test_home_puts_ada_anchor_on_the_first_question(no_data: None) -> None:
    html = client.get("/").text

    # The fragment lands on the first question, not the framing heading.
    assert re.search(r'<h3[^>]*id="ada"[^>]*>What is immunogenicity\?</h3>', html)
    framing = re.search(r"<h2[^>]*>Understand anti-drug antibodies \(ADA\)</h2>", html)
    assert framing is not None
    assert 'id="ada"' not in framing.group(0)


def test_home_lists_all_eighteen_sources_in_order(no_data: None) -> None:
    html = client.get("/").text

    bibliography = re.search(r'<ol[^>]*class="home-source-list"[^>]*>(.*?)</ol>', html, re.S)
    assert bibliography is not None
    items = re.findall(r'<li id="source-(\d+)"[^>]*>(.*?)</li>', bibliography.group(1), re.S)
    assert [int(number) for number, _ in items] == list(range(1, 19))
    hrefs = []
    for _, body in items:
        link = re.search(r'<a href="([^"]+)"', body)
        assert link is not None
        hrefs.append(link.group(1))
    assert hrefs == BASELINE_SOURCE_HREFS
    assert hrefs[2] == NOTES_URL
    # The ordered list renders the visible numbers; the entries carry no
    # bracketed marker text of their own.
    assert all(re.search(r"\[\d", body) is None for _, body in items)


def test_home_has_illustrations_with_text_equivalents(no_data: None) -> None:
    html = client.get("/").text

    assert "Reading one ADA frequency" in html
    assert "4 / 16 = 25%" in html
    assert "How anti-drug antibodies can form" in html
    assert "For specialists" in html

    # The paired accessible equivalent carries the same five numbered steps and
    # both named B-cell signals, in the frozen copy's order.
    alternative = re.search(r'<p[^>]*id="mechanism-alt"[^>]*>(.*?)</p>', html, re.S)
    assert alternative is not None
    text = html_unescape(re.sub(r"<[^>]+>", "", alternative.group(1)))
    steps = [
        "Show pieces of the drug",
        "Recognize the pieces",
        "Bind the intact drug",
        "Show pieces and get help",
        "Make antibodies or remember",
    ]
    positions = [text.index(f"{number}. {step}") for number, step in enumerate(steps, 1)]
    assert positions == sorted(positions)
    assert positions[2] < text.index("Signal 1") < positions[3]
    assert positions[3] < text.index("Signal 2") < positions[4]


def test_home_citation_targets_resolve_on_the_page(no_data: None) -> None:
    html = client.get("/").text
    targets = set(re.findall(r'href="#(source-[0-9]+)"', html))
    ids = set(re.findall(r'id="(source-[0-9]+)"', html))
    assert targets and targets <= ids

    # No grouped block or grouped link survives; every inline marker is an
    # individual link with its own accessible name, in the frozen order.
    assert "home-source-groups" not in html
    assert 'href="#sources-' not in html
    links = re.findall(
        r'<a class="cite" href="(#source-\d+)"[^>]*aria-label="(Source \d+)">\[(\d+)\]</a>',
        html,
    )
    assert len(links) == 38
    assert [href for href, _, _ in links] == EXPECTED_CITE_HREFS
    assert len(re.findall(r'<span class="cite-tail">', html)) == 22
    for href, name, number in links:
        assert href == f"#source-{number}"
        assert name == f"Source {number}"

    # The eight legacy fragment aliases exist once each, in flow, at the mapped
    # numbered entry, and are not links.
    for alias in LEGACY_ALIASES:
        assert html.count(f'id="{alias}"') == 1
    bibliography = re.search(r'<ol[^>]*class="home-source-list"[^>]*>(.*?)</ol>', html, re.S)
    assert bibliography is not None
    for number, body in re.findall(
        r'<li id="source-(\d+)"[^>]*>(.*?)</li>', bibliography.group(1), re.S
    ):
        for alias, owner in LEGACY_ALIASES.items():
            if owner != f"source-{number}":
                assert f'id="{alias}"' not in body
    assert 'href="#sources-' not in bibliography.group(0)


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


# --- AC5: Methods documentation and verified recount --------------------------

DATA_MD = Path(__file__).resolve().parent.parent / "DATA.md"

#: The four existing Methods explanations, in document order.
EXISTING_METHODS_SECTIONS = [
    "methods-selection",
    "methods-xn",
    "methods-terms",
    "methods-limits",
]

#: The four R3 additions, in the frozen order.
R3_METHODS_SECTIONS = [
    "methods-counts",
    "methods-validation",
    "methods-discrepancies",
    "methods-eligibility",
]

#: Every critical value the recount reproduces and both documents must state.
R3_COUNT_VALUES = [
    "4,146",
    "1,788",
    "727",
    "218",
    "3,334",
    "726",
    "139",
    "79",
    "111",
    "1,974",
    "1,791",
    "2,705",
    "629",
    "3,281",
    "74",
    "67",
]

REPORTED_LABEL = "reported by the paper; not reconstructed from this data release"


def _methods_html() -> str:
    return client.get("/about/methods").text


def _section(html: str, section_id: str) -> str:
    """Return the inner markup of one section, failing when it is absent."""
    match = re.search(rf'<section id="{section_id}".*?</section>', html, re.S)
    assert match is not None, f"missing section #{section_id}"
    return match.group(0)


def _text(markup: str) -> str:
    """Collapse source newlines the way the rendered prose reads to a visitor."""
    return re.sub(r"\s+", " ", markup)


def test_methods_renders_without_script_or_clinical_data(no_data: None) -> None:
    """AC5: Methods is static HTML and never needs the cohort dataset."""
    response = client.get("/about/methods")

    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0].strip().lower() == "text/html"
    html = response.text
    assert "<script" not in html.lower()
    assert 'id="methods-title"' in html
    assert "does not load cohort data" in html
    assert "Source: Immunogenicity Database Collaborative" in html
    assert "License: CC BY 4.0" in html


def test_methods_preserves_existing_sections_and_citation_anchors(no_data: None) -> None:
    """AC5: the four existing explanations, IDs and all nine references survive."""
    html = _methods_html()

    positions = [html.index(f'id="{section_id}"') for section_id in EXISTING_METHODS_SECTIONS]
    assert positions == sorted(positions)
    for number in range(1, 10):
        assert f'id="ref-{number}"' in html
    # The FDA guidance keeps its existing key; the recount uses [1], never [3].
    fda = re.search(r'<li id="ref-3">(.*?)</li>', html, re.S)
    assert fda is not None and "FDA (2019)" in fda.group(1)
    assert 'href="#ref-3"' in _section(html, "methods-limits")
    assert 'href="#ref-5"' in _section(html, "methods-limits")


def test_methods_appends_the_r3_sections_in_order_before_references(no_data: None) -> None:
    """AC5/R3: the four additions sit after the existing sections and before references."""
    html = _methods_html()

    positions = [
        html.index(f'id="{section_id}"')
        for section_id in [*EXISTING_METHODS_SECTIONS, *R3_METHODS_SECTIONS, "methods-references"]
    ]
    assert positions == sorted(positions)
    assert html.index('id="methods-references"') > positions[-2]
    for section_id in R3_METHODS_SECTIONS:
        assert '<h2 id="' in _section(html, section_id)


def test_methods_states_reported_and_recounted_values_with_units(no_data: None) -> None:
    """AC5: reported and recounted figures keep their distinct labels and units."""
    counts = _text(_section(_methods_html(), "methods-counts"))

    assert "4,146" in counts and REPORTED_LABEL in counts
    assert "1,788" in counts and "cohort_group_id" in counts
    assert "Therapeutic Exposed" in counts
    assert "727" in counts and "218" in counts
    assert "3,334 clinical source rows" in counts
    assert "not equivalent to paper datapoints" in counts
    assert "726 distinct" in counts
    assert "111 distinct assessed INNs" in counts
    assert "139" in counts and "79" in counts
    # The reported datapoint count is explicitly not reconstructed.
    assert re.search(r"4,146[^.]*" + re.escape(REPORTED_LABEL), counts + ".", re.S)


def test_methods_presents_explorer_key_counts_as_key_counts(no_data: None) -> None:
    """AC5: the Explorer key totals are keys, not denominators or selected cohorts."""
    counts = _text(_section(_methods_html(), "methods-counts"))

    assert "1,974" in counts and "1,791" in counts
    assert "trial ID, arm ID and ADA target" in counts
    assert "key counts" in counts
    assert "not tested denominators" in counts
    assert "selected Overview cohorts" in counts


def test_methods_links_to_the_existing_c6_diagnostics(no_data: None) -> None:
    """AC5: the discrepancy section points at the deployed C6 panel."""
    section = _section(_methods_html(), "methods-discrepancies")
    discrepancies = _text(section)

    assert 'href="/overview#panel-c6"' in section
    assert "3,334" in discrepancies
    assert "74" in discrepancies and "67" in discrepancies
    assert "row counts, not cohort counts" in discrepancies
    assert "0.5" in discrepancies and "2 percentage points" in discrepancies


def test_methods_eligibility_figure_branches_from_all_source_rows(no_data: None) -> None:
    """AC5: both branches start at 3,334 and are not chained into a total."""
    eligibility = _section(_methods_html(), "methods-eligibility")

    figure = re.search(r"<figure[^>]*>(.*?)</figure>", eligibility, re.S)
    assert figure is not None
    figure_html = figure.group(1)
    caption = re.search(r"<figcaption>(.*?)</figcaption>", figure_html, re.S)
    assert caption is not None and "3,334" in caption.group(1)
    assert "full clinical table" in caption.group(1)

    branches_html = re.search(r"<ul[^>]*>(.*?)</ul>", figure_html, re.S)
    assert branches_html is not None
    branches = re.findall(r"<li>(.*?)</li>", branches_html.group(1), re.S)
    assert len(branches) == 2
    denominator, exposure = branches
    assert "Denominator availability" in denominator
    assert "3,281" in denominator and "2,705" not in denominator
    assert "Exposure status" in exposure
    assert "2,705" in exposure and "629" in exposure
    assert "3,281" not in exposure
    # The original spellings stay identifiable and are not rewritten.
    assert "628" in exposure and "Therapeutic Naive" in exposure
    assert "Therapeutic Naïve" in exposure

    after = eligibility[eligibility.index("</figure>") :]
    assert "not a partition of the 3,281 rows" in after
    assert "missing cohort keys" in after
    assert "final eligible" not in _methods_html().lower()


def test_methods_and_data_md_share_the_r3_definitions() -> None:
    """AC5: the page and DATA.md carry the same values, units and definitions."""
    html = _text(_methods_html())
    data_md = _text(DATA_MD.read_text(encoding="utf-8"))

    for value in R3_COUNT_VALUES:
        assert value in html, f"Methods is missing {value}"
        assert value in data_md, f"DATA.md is missing {value}"
    for phrase in (
        REPORTED_LABEL,
        "row counts, not cohort counts",
        "exactly 0.5 does not flag",
    ):
        assert phrase in html, phrase
        assert phrase in data_md, phrase
    # The aggregate table is recount evidence with its own published key.
    assert "aggregated_ada_values.csv" in data_md
    assert "cohort_group_id" in data_md


# --- AC5: controlled fixtures for the existing parser and C6 bands -----------

_CLINICAL_FIELDS = (
    "Trial ID",
    "IDC Row identifier",
    "Immunogenicity testing",
    "Molecule Assessed for ADA INN Name",
    "Therapeutic Assessed for ADA ID",
    "Therapeutic Exposure Status",
    "Number of Patients analyzed for ADA",
    "Number of ADA+ patients",
    "Frequency of ADA+ patients",
    "ADA detection assay used",
    "Number of patients analyzed for nADA",
    "Number of patients with nADAs",
    "Frequency nADA+ patients reported",
    "nADAs detected",
    "Average ADA titers",
    "Average nADA's titers",
    "ADA interpreted to impact PK",
    "ADA interpreted to impact Efficacy",
)


def _clinical_row(**overrides: str) -> dict[str, str]:
    values = dict.fromkeys(_CLINICAL_FIELDS, "")
    values.update(
        {
            "Trial ID": "CT9001",
            "IDC Row identifier": "CT9001_A1_001",
            "Immunogenicity testing": "Anti-Alpha Antibodies",
            "Molecule Assessed for ADA INN Name": "Alpha",
            "Therapeutic Assessed for ADA ID": "T1",
            "Therapeutic Exposure Status": "Therapeutic Exposed",
        }
    )
    values.update(overrides)
    return values


def _projected_rows(
    cases: list[tuple[str, dict[str, str]]],
) -> list[ProjectedRow]:
    """Project controlled clinical rows through the existing derivation."""
    rows = []
    for index, (label, overrides) in enumerate(cases, start=1):
        clinical = _clinical_row(**overrides)
        derived = _routed_derived(clinical, None)
        assert isinstance(derived["cohort_key"], list | None)
        rows.append(
            ProjectedRow(source_index=index, clinical=clinical, therapeutic=None, derived=derived)
        )
        rows[-1].derived["case"] = label
    return rows


def _snapshot(rows: list[ProjectedRow]) -> Snapshot:
    return Snapshot(
        dataset_version="1.0.0",
        source_commit="f5a381206c37585b1fd2f120d9b188c86360534a",
        rows=tuple(rows),
        controlled_values={},
        column_definitions={},
    )


def test_existing_source_percentage_parser_keeps_its_exact_grammar() -> None:
    """AC5: the deployed parser accepts exactly the trimmed decimal grammar."""
    assert _parse_source_percent("33.8333333333333") == Decimal("33.8333333333333")
    assert _parse_source_percent(" 13 ") == Decimal("13")
    assert _parse_source_percent(".5") == Decimal("0.5")
    assert _parse_source_percent("0") == Decimal("0")
    assert _parse_source_percent("100") == Decimal("100")
    for invalid in ("", "5.", "+1", "-1", "1e2", "1E2", "12%", "abc", "101", "nan", "inf"):
        assert _parse_source_percent(invalid) is None, invalid


def test_c6_bands_use_exact_rationals_and_the_frozen_boundaries() -> None:
    """AC5: (0.5, 2] and >2 pp are decided exactly, from the existing rule."""
    rows = _projected_rows(
        [
            (
                "just_below_half",
                {
                    "Number of Patients analyzed for ADA": "3",
                    "Number of ADA+ patients": "1",
                    "Frequency of ADA+ patients": "33.8333333333333",
                },
            ),
            (
                "exactly_half",
                {
                    "Number of Patients analyzed for ADA": "8",
                    "Number of ADA+ patients": "1",
                    "Frequency of ADA+ patients": "13",
                },
            ),
            (
                "just_above_half",
                {
                    "Number of Patients analyzed for ADA": "3",
                    "Number of ADA+ patients": "1",
                    "Frequency of ADA+ patients": "34",
                },
            ),
            (
                "just_below_two",
                {
                    "Number of Patients analyzed for ADA": "8",
                    "Number of ADA+ patients": "1",
                    "Frequency of ADA+ patients": "14.49",
                },
            ),
            (
                "exactly_two",
                {
                    "Number of Patients analyzed for ADA": "8",
                    "Number of ADA+ patients": "1",
                    "Frequency of ADA+ patients": "14.5",
                },
            ),
            (
                "just_above_two",
                {
                    "Number of Patients analyzed for ADA": "8",
                    "Number of ADA+ patients": "1",
                    "Frequency of ADA+ patients": "14.5001",
                },
            ),
            (
                "invalid_n",
                {
                    "Number of Patients analyzed for ADA": "0",
                    "Number of ADA+ patients": "0",
                    "Frequency of ADA+ patients": "90",
                },
            ),
            (
                "invalid_x",
                {
                    "Number of Patients analyzed for ADA": "4",
                    "Number of ADA+ patients": "5",
                    "Frequency of ADA+ patients": "90",
                },
            ),
            (
                "missing_source",
                {
                    "Number of Patients analyzed for ADA": "8",
                    "Number of ADA+ patients": "1",
                    "Frequency of ADA+ patients": "",
                },
            ),
            (
                "invalid_source",
                {
                    "Number of Patients analyzed for ADA": "8",
                    "Number of ADA+ patients": "1",
                    "Frequency of ADA+ patients": "1e2",
                },
            ),
            (
                "missing_n",
                {
                    "Number of Patients analyzed for ADA": "",
                    "Number of ADA+ patients": "",
                    "Frequency of ADA+ patients": "95",
                },
            ),
        ]
    )
    by_case = {row.derived["case"]: row for row in rows}

    below = _exact_difference(by_case["just_below_half"])
    half = _exact_difference(by_case["exactly_half"])
    above = _exact_difference(by_case["just_above_half"])
    assert isinstance(below, Fraction) and isinstance(half, Fraction)
    assert below == abs(Fraction(100, 3) - Fraction(Decimal("33.8333333333333")))
    assert below < Fraction(1, 2)
    assert half == Fraction(1, 2)
    assert isinstance(above, Fraction) and Fraction(1, 2) < above <= Fraction(2)
    assert _exact_difference(by_case["just_below_two"]) == Fraction(199, 100)
    assert _exact_difference(by_case["exactly_two"]) == Fraction(2)
    assert _exact_difference(by_case["just_above_two"]) == Fraction("2.0001")
    for missing in ("invalid_n", "invalid_x", "missing_source", "invalid_source", "missing_n"):
        assert _exact_difference(by_case[missing]) is None, missing

    filters = OverviewFilters(params={})
    totals = _source_diagnostics(_snapshot(rows), filters)
    # Lower band: just_above_half, just_below_two and exactly_two.
    assert totals["discrepancy_over_0_5_through_2_pp"] == 3
    # Upper band: just_above_two only; exactly 2 stays in the lower band.
    assert totals["discrepancy_over_2_pp"] == 1
    assert totals["missing_ada_n"] == 1


def test_controlled_rows_keep_row_key_and_exposure_units_separate() -> None:
    """AC5: a row, a key and an exposure partition are different units."""
    rows = _projected_rows(
        [
            (
                "first",
                {"Number of Patients analyzed for ADA": "10", "Number of ADA+ patients": "2"},
            ),
            (
                "same_key",
                {
                    "IDC Row identifier": "CT9001_A1_002",
                    "Number of Patients analyzed for ADA": "8",
                    "Number of ADA+ patients": "1",
                },
            ),
            (
                "other_target",
                {
                    "Immunogenicity testing": "Anti-Beta Antibodies",
                    "Number of Patients analyzed for ADA": "6",
                    "Number of ADA+ patients": "1",
                },
            ),
            (
                "other_arm",
                {
                    "IDC Row identifier": "CT9001_A2_001",
                    "Number of Patients analyzed for ADA": "6",
                    "Number of ADA+ patients": "1",
                },
            ),
            (
                "naive",
                {
                    "Therapeutic Exposure Status": "Therapeutic Naive",
                    "Number of Patients analyzed for ADA": "6",
                    "Number of ADA+ patients": "1",
                },
            ),
            (
                "naive_umlaut",
                {
                    "Therapeutic Exposure Status": "Therapeutic Naïve",
                    "Number of Patients analyzed for ADA": "6",
                    "Number of ADA+ patients": "1",
                },
            ),
        ]
    )
    by_case = {row.derived["case"]: row for row in rows}

    # One clinical row stays one source row.
    assert [row.source_index for row in rows] == list(range(1, 7))
    assert by_case["first"].derived["cohort_key"] == [
        "CT9001",
        "A1",
        "Anti-Alpha Antibodies",
    ]
    assert by_case["same_key"].derived["cohort_key"] == by_case["first"].derived["cohort_key"]
    assert by_case["other_target"].derived["cohort_key"] != by_case["first"].derived["cohort_key"]
    assert by_case["other_arm"].derived["cohort_key"] != by_case["first"].derived["cohort_key"]
    assert by_case["first"].derived["exposure"] == "exposed"
    assert by_case["naive"].derived["exposure"] == "naive"
    assert by_case["naive_umlaut"].derived["exposure"] == "naive"


# --- AC5 review round 1: definitions, clinical limits and discrepancy contract --


def test_methods_states_the_aggregate_and_runtime_key_definitions(no_data: None) -> None:
    """AC5: 1,974/1,791 are recorded tuples; 1,973/1,788 are runtime identities."""
    counts = _text(_section(_methods_html(), "methods-counts"))
    data_md = _text(DATA_MD.read_text(encoding="utf-8"))

    for document in (counts, data_md):
        # The frozen required values stay.
        assert "1,974" in document and "1,791" in document
        # The aggregate-source counting rule is explicit, not implied.
        assert "aggregated_ada_values.csv" in document
        assert "Trial Arm Identifier" in document
        assert "across every row" in document
        assert "1,973" in document
        assert "1,788" in document
        assert "runtime identity" in document
        # The difference between the two key counts has its stated cause.
        assert "two" in document and "trial ID that disagrees" in document
        assert "no ADA target" in document
    assert "unfiltered" in counts and "exposed" in counts


def test_runtime_identity_keys_exclude_the_recorded_invalid_rows() -> None:
    """AC5: recorded aggregate tuples and non-null runtime keys are different units."""
    rows = _projected_rows(
        [
            (
                "valid",
                {"Number of Patients analyzed for ADA": "8", "Number of ADA+ patients": "1"},
            ),
            (
                "trial_mismatch",
                {
                    "Trial ID": "CT9002",
                    "IDC Row identifier": "CT9001_A1_002",
                    "Number of Patients analyzed for ADA": "8",
                    "Number of ADA+ patients": "1",
                },
            ),
            (
                "missing_target",
                {
                    "IDC Row identifier": "CT9001_A2_001",
                    "Immunogenicity testing": "  ",
                    "Number of Patients analyzed for ADA": "8",
                    "Number of ADA+ patients": "1",
                },
            ),
        ]
    )
    by_case = {row.derived["case"]: row for row in rows}

    recorded = {
        (
            row.clinical["Trial ID"],
            row.clinical["IDC Row identifier"].split("_")[1],
            row.clinical["Immunogenicity testing"],
        )
        for row in rows
    }
    valid = {
        tuple(row.derived["cohort_key"])
        for row in rows
        if isinstance(row.derived["cohort_key"], list)
    }
    assert len(recorded) == 3
    assert valid == {("CT9001", "A1", "Anti-Alpha Antibodies")}
    assert by_case["trial_mismatch"].derived["identity_issue"] == "trial_mismatch"
    assert by_case["missing_target"].derived["identity_issue"] == "missing_ada_target"


def test_methods_validation_section_states_the_b2_limits(no_data: None) -> None:
    """AC5/R3: the clinical interpretation and absent-field limits are asserted."""
    validation = _text(_section(_methods_html(), "methods-validation"))

    assert "not patient-level incidence" in validation
    assert "inform assessment at the clinical cohort level" in validation
    assert "cannot directly validate an epitope predictor" in validation
    assert "no model has been validated" in validation
    for absent in (
        "peptide-level validation labels",
        "HLA typing",
        "patient-level persistence",
        "outcomes",
        "assay sensitivity",
        "tolerance",
        "cut-point",
        "drug concentrations",
        "product quality",
    ):
        assert absent in validation, absent


def test_methods_discrepancy_copy_pins_direction_scope_and_conditions(no_data: None) -> None:
    """AC5/R3: band direction, inclusivity, scope and comparable-row rule hold."""
    section = _section(_methods_html(), "methods-discrepancies")
    discrepancies = _text(section)
    data_md = _text(DATA_MD.read_text(encoding="utf-8"))

    for document in (discrepancies, data_md):
        assert "more than 0.5 and at most 2 percentage points" in document
        assert "more than 2 percentage points" in document
        # The lower band is stated first; a reversed cutoff would swap these.
        assert document.index("more than 0.5") < document.index("more than 2 percentage points")
        assert "before timepoint selection and without user filters" in document
        assert "row counts, not cohort counts" in document
        assert "not the denominator for a discrepancy rate" in document
        assert "exactly 0.5 does not flag" in document
        assert "exactly 2 belongs to the lower band" in document
        assert "diagnostics, not exclusions" in document
        assert "binary floating-point" in document
        assert "[0, 100]" in document
        assert "including rows without a cohort key" in document
    assert "n &gt; 0" in discrepancies
    assert "0 &le; x &le; n" in discrepancies
    assert "n > 0" in data_md and "0 <= x <= n" in data_md
    assert 'href="/overview#panel-c6"' in section


# --- Spec 007 AC2: frozen mechanism copy, alternative and artwork labels ------

# The five numbered Home mechanism sentences from the frozen
# `specs/007-evidence-information-design/HOME-COPY.md`, without the `Artwork:`
# portion, compared after whitespace normalisation only.
MECHANISM_STEP_SENTENCES = [
    "Show pieces of the drug. A cell that takes up the drug and shows pieces of it "
    "to other immune cells (antigen-presenting cell, APC) displays pieces in a "
    "surface holder (major histocompatibility complex class II, MHC-II).",
    "Recognize the pieces. A cell that recognizes the displayed pieces and can "
    "later help activate the antibody response (helper T cell, CD4) recognizes a "
    "matching piece on the APC.",
    "Bind the intact drug. A cell that can start the antibody response (B cell) "
    "binds the intact drug with its surface detector (B-cell receptor, BCR). This "
    "is Signal 1.",
    "Show pieces and get help. The B cell takes up the bound drug and displays "
    "pieces using its own MHC-II. The helper T cell recognizes a matching piece on "
    "that B cell and helps it through direct contact (CD40L on the T cell binds "
    "CD40 on the B cell) and chemical messages (cytokines). This is Signal 2.",
    "Make antibodies or remember. Some activated B cells can become cells that "
    "release antibodies (plasma cells). Others can become cells that help the body "
    "respond again later (memory B cells).",
]

# The complete text alternative in document order, including the possible
# effects, with `·` for the copy's middle dots.
MECHANISM_ALTERNATIVE_TEXT = (
    "1. Show pieces of the drug. APC shows drug pieces in MHC-II. "
    "2. Recognize the pieces. Helper T cell recognizes a displayed piece. "
    "3. Bind the intact drug. Signal 1 · B-cell receptor binds intact drug. "
    "4. Show pieces and get help. B cell takes up the drug and shows pieces in "
    "MHC-II; helper recognizes them. Signal 2 · CD40L → CD40 contact plus "
    "cytokines. "
    "5. Make antibodies or remember. Plasma cells can release antibodies; memory "
    "B cells can help respond again. Possible effects. Anti-drug antibodies may "
    "reduce the drug’s activity, speed up its removal, or be associated with "
    "allergic-type reactions."
)

# Every rendered `<text>` label of the two theme-aware mechanism drawings, in
# document order, for the wide and the stacked layout separately.
WIDE_ARTWORK_LABELS = [
    "Protein drug",
    "1 · APC shows drug pieces",
    "Displayed in MHC-II",
    "2 · Helper T cell (CD4)",
    "Recognizes a displayed piece",
    "3 · B cell binds intact drug",
    "Signal 1 · B-cell receptor (BCR)",
    "CD40L–CD40 contact",
    "Cytokines",
    "Same helper T cell",
    "4 · B cell takes up and shows drug pieces",
    "Helper recognizes a matching piece",
    "Signal 2 · CD40L–CD40 + cytokines",
    "5 · Plasma cell",
    "Releases anti-drug antibodies",
    "5 · Memory B cell",
    "Can respond again",
]

STACKED_ARTWORK_LABELS = [
    "Protein drug",
    "1 · APC shows pieces",
    "Displayed in MHC-II",
    "2 · Helper T cell (CD4)",
    "Recognizes a piece",
    "3 · B cell binds intact drug",
    "Signal 1 · BCR binding",
    "CD40L–CD40 contact",
    "Cytokines",
    "Same helper T cell",
    "4 · B cell takes up and shows drug pieces",
    "Helper recognizes a matching piece",
    "Signal 2 · CD40L–CD40 + cytokines",
    "5 · Plasma cell",
    "Releases anti-drug",
    "antibodies",
    "5 · Memory B cell",
    "Can respond again",
]


def _ac2_normalise(text: str) -> str:
    """Collapse runs of whitespace only, keeping case and punctuation."""

    return " ".join(text.split())


def _ac2_visible_text(fragment: str) -> str:
    return _ac2_normalise(html_unescape(re.sub(r"<[^>]+>", "", fragment)))


def _ac2_artwork_labels(html: str, wrapper: str) -> list[str]:
    block = re.search(rf'<div class="illus [^"]*home-art-{wrapper}"[^>]*>(.*?)</div>', html, re.S)
    assert block is not None
    return [
        html_unescape(re.sub(r"<[^>]+>", "", label))
        for label in re.findall(r"<text[^>]*>(.*?)</text>", block.group(1), re.S)
    ]


def test_home_mechanism_copy_equals_the_frozen_steps_in_order(no_data: None) -> None:
    html = client.get("/").text
    copy = re.search(r'<div class="home-mechanism-copy">(.*?)</div>', html, re.S)
    assert copy is not None
    ordered_list = re.search(r"<ol>(.*?)</ol>", copy.group(1), re.S)
    assert ordered_list is not None
    items = re.findall(r"<li>(.*?)</li>", ordered_list.group(1), re.S)
    assert len(items) == 5

    for item, sentence in zip(items, MECHANISM_STEP_SENTENCES, strict=True):
        head, marker, tail = item.partition('<span class="cite-tail">')
        assert marker, item
        # The whole sentence, word for word, with no missing or extra text.
        assert _ac2_visible_text(head) == sentence
        # The citation tail holds exactly the two ordered markers and no prose.
        assert re.findall(r'href="(#source-\d+)"', tail) == ["#source-4", "#source-5"]
        assert _ac2_visible_text(tail) == "[4] [5]"


def test_home_mechanism_alternative_text_is_the_complete_frozen_copy(
    no_data: None,
) -> None:
    html = client.get("/").text
    alternative = re.search(r'<p[^>]*id="mechanism-alt"[^>]*>(.*?)</p>', html, re.S)
    assert alternative is not None

    assert _ac2_visible_text(alternative.group(1)) == MECHANISM_ALTERNATIVE_TEXT
    assert (
        "4. Show pieces and get help. B cell takes up the drug and shows pieces in "
        "MHC-II; helper recognizes them." in MECHANISM_ALTERNATIVE_TEXT
    )


def test_home_mechanism_artwork_labels_are_complete_in_both_layouts(
    no_data: None,
) -> None:
    html = client.get("/").text

    assert _ac2_artwork_labels(html, "wide") == WIDE_ARTWORK_LABELS
    assert _ac2_artwork_labels(html, "signals") == STACKED_ARTWORK_LABELS
