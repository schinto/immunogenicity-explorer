"""Production-image coverage for the Spec 006 slice 1 Home page.

Checkpoint 1 scope only: Home is served from the installed distribution without
cohort data and without scripts, its navigation is the exact R2 five pairs and
its delivered references stay local apart from the user-activated bibliography
and the shared DOI link. Artwork paint, citation hit areas and the Overview
bundle belong to the later checkpoints and are not asserted here.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

from ida.app import DataUnavailableError, app, get_cohorts

pytestmark = pytest.mark.image

client = TestClient(app, follow_redirects=False)

CONTEXT_NOTICE = (
    "ADA rates of different therapeutics are not comparable without their clinical context."
)
DOI_URL = "https://doi.org/10.3389/fimmu.2026.1816949"

#: The eighteen Home bibliography sources, in bibliography order. None of them
#: is fetched by the page; each is a user-activated external anchor.
SOURCE_URLS = [
    "https://doi.org/10.3389/fimmu.2026.1816949",
    "https://doi.org/10.1002/psp4.70184",
    "https://github.com/schinto/immunogenicity-explorer/blob/"
    "79785be59b2b8f15c2b540ee0ea4faa43c2ac1a2/docs/research/"
    "lessons_for_immunogenicity_explorer.md",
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

EXPECTED_NAV = [
    ("Home", "/"),
    ("Overview", "/overview"),
    ("Cohorts", "/cohorts"),
    ("Therapeutics", "/therapeutics"),
    ("Methods", "/about/methods"),
]


@pytest.fixture
def unavailable() -> Iterator[None]:
    """Fail every cohort load, so Home must answer from the static template."""

    def _raise() -> list[object]:
        raise DataUnavailableError("The cohort data is not available.")

    app.dependency_overrides[get_cohorts] = _raise
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_cohorts, None)


def nav_pairs(html: str) -> list[tuple[str, str, bool]]:
    """Return the primary-navigation pairs and their current flags."""
    nav = re.search(r'<nav id="primary-navigation"[^>]*>(.*?)</nav>', html, re.S)
    assert nav is not None
    return [
        (match.group("text"), match.group("href"), "aria-current" in match.group("current"))
        for match in re.finditer(
            r'<a href="(?P<href>[^"]+)"(?P<current>[^>]*)>(?P<text>[^<]*)</a>',
            nav.group(1),
        )
    ]


def test_home_is_served_from_the_installed_package_without_data(unavailable: None) -> None:
    """Home answers 200 with its full content while cohort data is unavailable."""
    response = client.get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0].strip().lower() == "text/html"
    html = response.text
    assert "Explore clinical immunogenicity evidence" in html
    assert "For research only" in html
    assert "For specialists" in html
    assert "4 / 16 = 25%" in html
    assert 'id="ada"' in html
    assert len(re.findall(r'id="source-[0-9]+"', html)) == 18
    assert CONTEXT_NOTICE in html
    assert "Source: Immunogenicity Database Collaborative" in html
    assert "License: CC BY 4.0" in html
    # The same unavailable dependency does fail the cohort surface.
    assert client.get("/cohorts").status_code == 503


def test_home_delivers_no_script_theme_control_or_dashboard_asset() -> None:
    """Home ships the shell and local CSS only; no dashboard or E asset loads."""
    response = client.get("/")

    assert response.status_code == 200
    html = response.text
    assert "<script" not in html.lower()
    assert not re.search(r"""name=["']theme["']""", html, re.IGNORECASE)
    assert not re.search(r"""id=["']theme["']""", html, re.IGNORECASE)
    assert "/assets/overview/" not in html
    assert "/assets/therapeutics/" not in html
    assert 'id="overview-dashboard"' not in html
    assert "<table" not in html.lower()
    assert len(re.findall(r"<meta name=\"viewport\" ", html)) == 1
    assert html.count('<link rel="stylesheet" href="/assets/explorer.css">') == 1


def test_home_references_only_local_assets_and_user_activated_sources() -> None:
    """Every reference is local or the exact user-activated bibliography/DOI set."""
    html = client.get("/").text

    references = re.findall(r'(?:src|href)="([^"]+)"', html)
    external = [url for url in references if url.startswith(("http://", "https://"))]
    assert external == [*SOURCE_URLS, DOI_URL]
    assert all(url.startswith(("/", "#")) for url in references if url not in external)


def test_home_navigation_is_the_exact_five_pairs_with_home_current() -> None:
    """Home renders the shared header with exactly one current Home link."""
    links = nav_pairs(client.get("/").text)

    assert [(text, href) for text, href, _ in links] == EXPECTED_NAV
    assert [text for text, _, current in links if current] == ["Home"]


# --- Checkpoint 2: figure names, paints and separated claim rows -------------

#: The four independently sourced interpreting claims and their source links.
INTERPRETING_CLAIMS = [
    ("A high frequency is not automatically unfavorable.", ["#source-12"]),
    (
        "Titers are assay-dependent relative measures",
        ["#source-8", "#source-13", "#source-14"],
    ),
    ("Interpret findings with drug exposure", ["#source-8", "#source-9", "#source-15"]),
    ("ICH M10", ["#source-8", "#source-17", "#source-18"]),
]

#: Every Home citation tail in document order: 22 tails, 38 individual links.
EXPECTED_TAILS = [
    ["#source-1"],
    ["#source-1", "#source-3"],
    ["#source-1", "#source-3"],
    ["#source-1", "#source-2", "#source-3"],
    ["#source-9"],
    *[["#source-4", "#source-5"]] * 5,
    ["#source-1"],
    ["#source-16"],
    ["#source-8", "#source-10"],
    ["#source-1"],
    ["#source-12"],
    ["#source-8", "#source-13", "#source-14"],
    ["#source-8", "#source-9", "#source-15"],
    ["#source-8", "#source-17", "#source-18"],
    ["#source-7"],
    ["#source-6"],
    ["#source-11"],
    ["#source-8"],
]


def artwork_blocks(html: str) -> list[str]:
    """Return every inline `role="img"` SVG block of the Home page."""
    return [block for block in re.findall(r"<svg\b.*?</svg>", html, re.S) if 'role="img"' in block]


def test_home_figure_names_reference_their_own_text_alternatives(unavailable: None) -> None:
    """AC1a/AC7a: every figure names itself with its own unique title and desc."""
    blocks = artwork_blocks(client.get("/").text)

    # Two measurement variants plus the wide and stacked theme-aware mechanism
    # pictures.
    assert len(blocks) == 4
    assert sum("art-week24-" in block for block in blocks) == 2
    assert sum("im-w-" in block or "im-p-" in block for block in blocks) == 2
    seen: set[str] = set()
    for block in blocks:
        labelled = re.search(r'aria-labelledby="([^"]+)"', block)
        assert labelled is not None
        tokens = labelled.group(1).split()
        assert len(tokens) == 2, labelled.group(1)
        for token in tokens:
            assert token not in seen, f"reused accessible-name id {token}"
            assert f'id="{token}"' in block, f"{token} is missing from its own figure"
            seen.add(token)
        assert re.search(rf'<title id="{tokens[0]}"', block), tokens[0]
        assert re.search(rf'<desc id="{tokens[1]}"', block), tokens[1]


def test_home_artwork_paints_are_defined_locally(unavailable: None) -> None:
    """AC1a: no undefined custom properties and no default-black dark labels."""
    html = client.get("/").text

    for undefined in ("--paper", "--line", "--accent"):
        assert f"var({undefined})" not in html
    blocks = artwork_blocks(html)
    assert len(blocks) == 4
    for block in blocks:
        if "mechanism-art" in block:
            # The mechanism pictures paint theme-aware labels from the Home
            # tokens, not duplicated light/dark inline colours.
            assert "style=" not in block
            assert re.search(r'(?:fill|stroke)="#[0-9a-fA-F]{6}"', block) is None
            classes = re.findall(r'<text\b[^>]*class="(art-(?:heading|sub))"', block)
            assert "art-heading" in classes and "art-sub" in classes, block[:80]
            for text_tag in re.findall(r"<text\b[^>]*>", block):
                assert re.search(r'class="art-(?:heading|sub)"', text_tag), text_tag
            continue
        inherited = re.search(r'<g fill="(#[0-9a-fA-F]{6})">', block)
        text_paints: list[str] = []
        for tag in re.findall(r"<text\b[^>]*>", block):
            explicit = re.search(r"fill:(#[0-9a-fA-F]{6})", tag) or re.search(
                r'fill="(#[0-9a-fA-F]{6})"', tag
            )
            paint = explicit.group(1) if explicit else (inherited.group(1) if inherited else None)
            assert paint is not None, f"text without a local paint in {block[:60]}"
            text_paints.append(paint)
        assert text_paints, "figure paints no text"
        if "-dark-" in block:
            for value in text_paints:
                channels = [int(value[1 + index : 3 + index], 16) for index in (0, 2, 4)]
                assert sum(channels) / 3 > 100, f"dark figure text {value} is too dark"

    css = client.get("/assets/explorer.css").text
    assert re.search(r"\.mechanism-art\s*\{[^}]*color:\s*var\(--text-secondary\)", css)
    assert re.search(
        r"\.art-ground\s*\{[^}]*fill:\s*var\(--home-sheet\)[^}]*stroke:\s*var\(--home-line\)",
        css,
    )
    assert re.search(r"\.mechanism-art text\s*\{[^}]*fill:\s*var\(--text\)", css)
    assert re.search(r"\.mechanism-art \.art-sub\s*\{[^}]*fill:\s*var\(--text-secondary\)", css)
    assert re.search(
        r"\.art-flow\.warm,\s*\.art-drug,\s*\.art-peptide\s*\{[^}]*stroke:\s*#995023", css
    )
    assert re.search(
        r"@media\s*\(prefers-color-scheme:\s*dark\)\s*\{\s*"
        r"\.art-flow\.warm,\s*\.art-drug,\s*\.art-peptide\s*\{[^}]*stroke:\s*#f3b582",
        css,
    )
    for token in ("--home-sheet", "--home-line", "--home-accent", "--home-tint"):
        assert re.search(rf"{re.escape(token)}:\s*#[0-9a-fA-F]{{6}}", html), token
    for token in ("--text", "--text-secondary"):
        assert re.search(rf"{re.escape(token)}:\s*#[0-9a-fA-F]{{6}}", css), token


def test_home_interpreting_claims_are_separate_rows(unavailable: None) -> None:
    """AC7a: each independently sourced claim is its own row with its own source."""
    html = client.get("/").text
    group = re.search(r'<div class="home-claims">(.*?)</div>', html, re.S)
    assert group is not None
    rows = re.findall(r"<p>(.*?)</p>", group.group(1), re.S)
    assert len(rows) == len(INTERPRETING_CLAIMS)
    for row, (lead, hrefs) in zip(rows, INTERPRETING_CLAIMS, strict=True):
        assert lead in row
        markers = re.findall(r'<a class="cite" href="([^"]+)"', row)
        assert markers == hrefs


class _CitationTailParser(HTMLParser):
    """Count Home citations and how many sit inside a non-wrapping tail."""

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, set[str]]] = []
        self.citations = 0
        self.in_tail = 0
        self.open_tails: list[list[str]] = []
        self.tails: list[list[str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        classes = set((attributes.get("class") or "").split())
        if "cite-tail" in classes:
            self.open_tails.append([])
        if tag == "a" and "cite" in classes:
            self.citations += 1
            if any("cite-tail" in entry for _, entry in self.stack):
                self.in_tail += 1
                self.open_tails[-1].append(attributes.get("href") or "")
        if tag not in {"br", "img", "meta", "link", "input", "hr"}:
            self.stack.append((tag, classes))

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                for _, classes in self.stack[index:]:
                    if "cite-tail" in classes:
                        self.tails.append(self.open_tails.pop())
                del self.stack[index:]
                return


def test_home_citation_tails_and_hit_region_are_delivered(unavailable: None) -> None:
    """AC7a: the installed page keeps every citation tail together and out of flow."""
    response = client.get("/")
    parser = _CitationTailParser()
    parser.feed(response.text)
    assert parser.citations == 38
    assert parser.in_tail == parser.citations
    assert parser.tails == EXPECTED_TAILS
    assert 'class="home-source-groups"' not in response.text
    assert 'href="#sources-' not in response.text
    # Cluster members carry no enlarged pseudo-region; the singleton keeps it.
    assert ".cite-cluster .cite::after { content: none; }" in response.text

    stylesheet = client.get("/assets/explorer.css")
    assert stylesheet.status_code == 200
    css = stylesheet.text
    assert ".cite-source,.cite-tail{white-space:nowrap}" in css
    pseudo = re.search(r"\.cite::after\s*\{(?P<body>[^}]*)\}", css)
    assert pseudo is not None
    assert re.search(r"position:\s*absolute", pseudo.group("body"))
    assert re.search(r"width:\s*44px", pseudo.group("body"))
    assert re.search(r"height:\s*44px", pseudo.group("body"))
    clearance = re.search(r"\.home-mechanism-copy li[^{]*\{[^}]*padding-bottom:\s*12px", css)
    assert clearance is not None, "cited rows must reserve target clearance"


# --- AC5: the installed Methods page and its stylesheet ----------------------

METHODS_NOTES_URL = (
    "https://github.com/schinto/immunogenicity-explorer/blob/"
    "79785be59b2b8f15c2b540ee0ea4faa43c2ac1a2/docs/research/"
    "lessons_for_immunogenicity_explorer.md"
)

METHODS_COUNTS = [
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

METHODS_SECTION_IDS = [
    "methods-selection",
    "methods-xn",
    "methods-terms",
    "methods-limits",
    "methods-counts",
    "methods-validation",
    "methods-discrepancies",
    "methods-eligibility",
    "methods-references",
]


def test_methods_is_served_from_the_installed_package_without_data(unavailable: None) -> None:
    """AC5: the installed Methods page carries the recount while data is unavailable."""
    response = client.get("/about/methods")

    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0].strip().lower() == "text/html"
    html = response.text
    assert "<h1" in html and ">Methods</h1>" in html
    positions = [html.index(f'id="{section_id}"') for section_id in METHODS_SECTION_IDS]
    assert positions == sorted(positions)
    for number in range(1, 10):
        assert f'id="ref-{number}"' in html
    prose = " ".join(html.split())
    for value in METHODS_COUNTS:
        assert value in prose, value
    assert "reported by the paper; not reconstructed from this data release" in prose
    assert 'href="/overview#panel-c6"' in html
    assert METHODS_NOTES_URL in html
    assert "<figure" in html and "eligibility-branches" in html
    assert "Therapeutic Naïve" in html
    assert CONTEXT_NOTICE in html
    assert "Source: Immunogenicity Database Collaborative" in html
    assert "License: CC BY 4.0" in html
    # The same unavailable dependency does fail the cohort surface.
    assert client.get("/cohorts").status_code == 503


def test_methods_ships_no_script_dashboard_asset_or_table() -> None:
    """AC5/AC7: Methods loads the shared local stylesheet only."""
    html = client.get("/about/methods").text

    assert "<script" not in html.lower()
    assert "/assets/overview/" not in html
    assert "/assets/therapeutics/" not in html
    assert 'id="overview-dashboard"' not in html
    assert "<table" not in html.lower()
    assert len(re.findall(r"<meta name=\"viewport\" ", html)) == 1
    assert html.count('<link rel="stylesheet" href="/assets/explorer.css">') == 1


def test_methods_styles_are_installed_within_the_css_budget() -> None:
    """AC5: the Methods scoped rules ship inside the 26 KiB shared-stylesheet budget."""
    response = client.get("/assets/explorer.css", headers={"accept-encoding": "identity"})

    assert response.status_code == 200
    css = response.text
    assert ".eligibility-branches{display:flex;flex-wrap:wrap;" in css
    assert ".eligibility-branches>li{flex:1 1 240px;min-width:0}" in css
    assert ".methods-evidence-link{display:inline-flex;line-height:44px}" in css
    assert len(response.content) <= 26_624


def test_methods_counts_citation_ships_a_bounded_hit_target() -> None:
    """AC7: the new [1] citation reserves a content box for its 44 px target."""
    response = client.get("/assets/explorer.css", headers={"accept-encoding": "identity"})

    assert response.status_code == 200
    css = response.text
    assert ".methods-cc{min-width:44px}" in css
    assert len(response.content) <= 26_624
