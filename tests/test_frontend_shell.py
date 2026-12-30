"""Public HTTP tests for spec 003 slice 2: approved shell and CSS-only themes.

Covers AC1 (shell parts: notice and attribution on root and HTML 503), AC3
(primary navigation), AC8 (viewport and system theme) and the shell portions of
AC6/AC7: landmarks, local stylesheet only and no script or theme control.

The cohort table reflow, the phone hit areas and the pinned browser matrix are
later slices; these tests stay on the server-rendered HTML and the stylesheet.
"""

from __future__ import annotations

import csv
import re
import textwrap
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ida.app import app, get_cohorts
from ida.data import load_cohorts

#: The one viewport declaration every B-owned page carries.
VIEWPORT = "width=device-width, initial-scale=1"

#: The context notice exactly as written in the 001 page contract.
CONTEXT_NOTICE = (
    "ADA rates of different therapeutics are not comparable without their clinical context. "
    "This page serves research only and makes no medical or regulatory statement."
)

#: DOI as required by 001 and spec 003; the visible text links to its resolver.
DOI = "10.3389/fimmu.2026.1816949"
DOI_URL = f"https://doi.org/{DOI}"

#: Footer facts required on every HTML page.
FOOTER_TEXTS = ("Immunogenicity Database Collaborative", "CC BY 4.0", DOI)

#: The exact neutral placeholders required by spec 003; never accessible names.
FILTER_PLACEHOLDERS = {
    "inn": "All substances",
    "indication": "All categories",
    "route": "All routes",
}

client = TestClient(app)


@contextmanager
def populated_data(cohorts_csv: Path) -> Iterator[TestClient]:
    """Serve the controlled 001 fixture excerpt only inside this context.

    The dependency override is process-wide, so it is removed on exit. A test
    that also needs the absent-data state must therefore request it *after*
    leaving this context; otherwise that request would inherit the populated
    data and stop exercising the HTML 503 page.
    """
    cohorts = load_cohorts(cohorts_csv)
    app.dependency_overrides[get_cohorts] = lambda: cohorts
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_cohorts, None)


@pytest.fixture
def root_client(cohorts_csv: Path) -> Iterator[TestClient]:
    """Serve the controlled 001 fixture excerpt through the root route."""
    with populated_data(cohorts_csv) as controlled:
        yield controlled


@pytest.fixture
def populated_client(tmp_path: Path) -> Iterator[TestClient]:
    """Serve a controlled CSV with 60 measured rows, enough for a full second page.

    The field of interest in the second page differs from the first page, so the
    test can prove which rows were rendered. The file is written inside the
    test's temporary directory; the shared fixtures stay untouched.
    """
    header = [
        "IDC Row identifier",
        "Trial ID",
        "Molecule Assessed for ADA INN Name",
        "Disease Indication Category",
        "Therapeutic Route of Administration",
        "Number of Patients analyzed for ADA",
        "Number of ADA+ patients",
        "Frequency of ADA+ patients",
    ]
    path = tmp_path / "second-page.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        for number in range(1, 61):
            writer.writerow(
                [
                    f"CT{number:04d}_A1_001",
                    f"CT{number:04d}",
                    "Testmab",
                    "Inflammation and autoimmunity",
                    "Subcutaneous",
                    "100",
                    "5",
                    "5.0",
                ]
            )

    cohorts = load_cohorts(path)
    assert len(cohorts) == 60
    app.dependency_overrides[get_cohorts] = lambda: cohorts
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_cohorts, None)


def opening_tags(html: str, tag: str) -> list[str]:
    """Return the attribute string of every opening `<tag ...>` in the page."""
    return re.findall(rf"<{tag}\b([^>]*)>", html, re.S)


def tag_attributes(tag: str) -> dict[str, str]:
    """Return the quoted attributes of one opening tag, keyed by name."""
    return dict(re.findall(r'([a-zA-Z_:][-a-zA-Z0-9_:.]*)="([^"]*)"', tag))


def without_comments(html: str) -> str:
    """Drop HTML comments so hidden markup never satisfies an assertion."""
    return re.sub(r"<!--.*?-->", "", html, flags=re.S)


def one_element_with_attr(html: str, tag: str, name: str, value: str) -> dict[str, str]:
    """Return the attributes of the single element matching `name=value`."""
    matches = [
        attributes
        for attributes in (tag_attributes(raw) for raw in opening_tags(html, tag))
        if attributes.get(name) == value
    ]
    assert len(matches) == 1, f"expected exactly one <{tag} {name}={value!r}>, got {len(matches)}"
    return matches[0]


def primary_navigation(html: str) -> str:
    """Return the inner HTML of the single `Primary` navigation landmark."""
    navigation = [
        match
        for match in re.finditer(r"<nav\b([^>]*)>(.*?)</nav>", without_comments(html), re.S)
        if tag_attributes(match.group(1)).get("aria-label") == "Primary"
    ]
    assert len(navigation) == 1, "the page must have exactly one Primary navigation"
    return navigation[0].group(2)


def navigation_links(html: str) -> list[dict[str, str]]:
    """Return the text and attributes of every link inside the Primary navigation."""
    return [
        {"text": text.strip(), **tag_attributes(raw)}
        for raw, text in re.findall(r"<a\b([^>]*)>(.*?)</a>", primary_navigation(html), re.S)
    ]


def footer_text(html: str) -> str:
    """Return the stripped inner text of the visible page footer."""
    match = re.search(r'<footer id="footer">(.*?)</footer>', without_comments(html), re.S)
    assert match is not None, "the page has no footer with id 'footer'"
    return re.sub(r"<[^>]+>", " ", match.group(1)).strip()


def context_notice_text(html: str) -> str:
    """Return the exact visible context notice text."""
    match = re.search(r'<p id="context-notice">(.*?)</p>', without_comments(html), re.S)
    assert match is not None, "the page has no context notice"
    return match.group(1).strip()


def doi_links(html: str) -> list[dict[str, str]]:
    """Return the text and attributes of every anchor whose text is the DOI."""
    return [
        {"text": text.strip(), **tag_attributes(raw)}
        for raw, text in re.findall(r"<a\b([^>]*)>(.*?)</a>", without_comments(html), re.S)
        if text.strip().startswith(DOI)
    ]


def assert_notice_and_attribution(html: str) -> None:
    """Assert the exact context notice, footer facts and the linked DOI."""
    assert context_notice_text(html) == CONTEXT_NOTICE
    footer = footer_text(html)
    for text in FOOTER_TEXTS:
        assert text in footer, f"footer is missing {text!r}"
    links = doi_links(html)
    assert len(links) == 1, "the DOI must be visible exactly once as a link"
    assert links[0]["href"] == DOI_URL


def stylesheet(html: str) -> dict[str, str]:
    """Return the single linked stylesheet, which must be the local manifest URL."""
    links = [
        attributes
        for attributes in (tag_attributes(raw) for raw in opening_tags(html, "link"))
        if "stylesheet" in attributes.get("rel", "").split()
    ]
    assert len(links) == 1, "every page links exactly one stylesheet"
    assert links[0].get("href") == "/assets/explorer.css"
    return links[0]


def css_media_block(css: str, prelude: str) -> str:
    """Return the inner text of the block that starts with `prelude {`."""
    start = css.index(prelude) + len(prelude)
    opening = css.index("{", start)
    depth = 0
    for position in range(opening, len(css)):
        if css[position] == "{":
            depth += 1
        elif css[position] == "}":
            depth -= 1
            if depth == 0:
                return css[opening + 1 : position]
    raise AssertionError(f"the rule {prelude!r} has no closing brace")


def css_rule(css: str, selector: str) -> str:
    """Return the declarations of the single top-level rule for `selector`.

    The selector must start its own line, so `#site-header` never matches
    `#site-header :focus-visible`. Exactly one rule must exist; a missing rule
    is a failure, not an empty result.
    """
    pattern = rf"(?m)^{re.escape(selector)}\s*\{{([^}}]*)\}}"
    matches = re.findall(pattern, css)
    assert len(matches) == 1, f"expected exactly one rule for {selector!r}, got {len(matches)}"
    return matches[0]


def main_inner(html: str) -> str:
    """Return the inner HTML of the single main landmark."""
    matches = re.findall(r"<main\b[^>]*>(.*?)</main>", without_comments(html), re.S)
    assert len(matches) == 1, "the page must have exactly one main landmark"
    return matches[0]


def element_start(html: str, tag: str, element_id: str) -> int:
    """Return the offset of the opening tag with `id=element_id`.

    Matching by tag and id, rather than by a literal opening tag, tolerates
    valid accessibility attributes such as `role="table"` or `aria-label`.
    """
    pattern = rf"<{tag}\b([^>]*)>"
    for match in re.finditer(pattern, html, re.S):
        if tag_attributes(match.group(1)).get("id") == element_id:
            return match.start()
    raise AssertionError(f"the page has no <{tag} id={element_id!r}>")


def element_inner(html: str, tag: str, element_id: str) -> str:
    """Return the inner HTML of the single element with `id=element_id`."""
    pattern = rf"<{tag}\b([^>]*)>(.*?)</{tag}>"
    matches = [
        match
        for match in re.finditer(pattern, html, re.S)
        if tag_attributes(match.group(1)).get("id") == element_id
    ]
    assert len(matches) == 1, f"expected exactly one <{tag} id={element_id!r}>"
    return matches[0].group(2)


def visible_cell_text(cell_html: str) -> str:
    """Return the collapsed visible text of one table cell, dropping any markup."""
    return " ".join(re.sub(r"<[^>]+>", " ", cell_html).split())


def hex_rgb(value: str) -> tuple[float, float, float]:
    """Return the sRGB channels of a `#rrggbb` colour as floats in 0..1."""
    digits = value.lstrip("#")
    assert len(digits) == 6, value
    red, green, blue = (int(digits[index : index + 2], 16) / 255 for index in (0, 2, 4))
    return red, green, blue


def relative_luminance(value: str) -> float:
    """Return the WCAG relative luminance of a `#rrggbb` colour."""
    channels = [
        channel / 12.92 if channel <= 0.03928 else ((channel + 0.055) / 1.055) ** 2.4
        for channel in hex_rgb(value)
    ]
    red, green, blue = channels
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast_ratio(first: str, second: str) -> float:
    """Return the WCAG contrast ratio between two `#rrggbb` colours."""
    lighter, darker = sorted((relative_luminance(first), relative_luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def theme_token(css: str, scheme: str, name: str) -> str:
    """Return the literal `#rrggbb` value of a custom property in one scheme."""
    if scheme == "light":
        scope = css_rule(css, ":root")
    else:
        scope = css_media_block(css, "@media (prefers-color-scheme: dark)")
    match = re.search(rf"{re.escape(name)}\s*:\s*(#[0-9a-fA-F]{{6}})", scope)
    assert match is not None, f"the token {name} is not defined for the {scheme} scheme"
    return match.group(1)


@pytest.mark.parametrize("path", ["/cohorts", "/cohorts?inn=adalimumab", "/cohorts?page=2"])
def test_ac8_root_pages_declare_one_unrestricted_viewport(
    root_client: TestClient, path: str
) -> None:
    """Exactly one viewport tag, device width, initial scale 1, zoom not limited."""
    html = root_client.get(path).text

    viewports = [
        attributes
        for attributes in (tag_attributes(raw) for raw in opening_tags(html, "meta"))
        if attributes.get("name", "").lower() == "viewport"
    ]
    assert len(viewports) == 1, "every page declares exactly one viewport"
    assert viewports[0]["content"] == VIEWPORT
    for restriction in ("maximum-scale", "minimum-scale", "user-scalable"):
        assert restriction not in viewports[0]["content"].lower()


def test_ac8_unavailable_page_declares_one_unrestricted_viewport() -> None:
    """The HTML 503 page carries the same single viewport declaration."""
    response = client.get("/cohorts")

    assert response.status_code == 503
    viewports = [
        attributes
        for attributes in (tag_attributes(raw) for raw in opening_tags(response.text, "meta"))
        if attributes.get("name", "").lower() == "viewport"
    ]
    assert len(viewports) == 1
    assert viewports[0]["content"] == VIEWPORT


@pytest.mark.parametrize("path", ["/cohorts", "/cohorts?inn=adalimumab", "/cohorts?page=2"])
def test_ac3_primary_navigation_has_only_cohorts_and_marks_the_root(
    root_client: TestClient, path: str
) -> None:
    """`Primary` holds only `Cohorts` -> `/` and is current on root states."""
    html = root_client.get(path).text

    links = navigation_links(html)
    assert [link["text"] for link in links] == [
        "Home",
        "Overview",
        "Cohorts",
        "Therapeutics",
        "Methods",
    ]
    assert [link["href"] for link in links] == [
        "/",
        "/overview",
        "/cohorts",
        "/therapeutics",
        "/about/methods",
    ]
    assert [link.get("aria-current") for link in links] == [None, None, "page", None, None]


def test_ac3_unavailable_page_keeps_the_primary_landmark_current() -> None:
    """The 503 page is the root view, so `Cohorts` stays current there too."""
    response = client.get("/cohorts")

    assert response.status_code == 503
    links = navigation_links(response.text)
    assert [link["text"] for link in links] == [
        "Home",
        "Overview",
        "Cohorts",
        "Therapeutics",
        "Methods",
    ]
    assert [link["href"] for link in links] == [
        "/",
        "/overview",
        "/cohorts",
        "/therapeutics",
        "/about/methods",
    ]
    assert [link.get("aria-current") for link in links] == [None, None, "page", None, None]


def test_ac1_root_page_has_shell_landmarks(root_client: TestClient) -> None:
    """The shell exposes one header, one main and the existing footer."""
    html = root_client.get("/cohorts").text

    assert len(opening_tags(html, "header")) == 1
    assert len(opening_tags(html, "main")) == 1
    assert len(re.findall(r'<footer id="footer">', html)) == 1


def test_ac1_root_page_carries_notice_attribution_and_linked_doi(
    root_client: TestClient,
) -> None:
    """Root page: exact notice, source, license and a DOI linker."""
    response = root_client.get("/cohorts")

    assert response.status_code == 200
    assert_notice_and_attribution(response.text)


def test_ac1_unavailable_page_carries_notice_attribution_and_linked_doi() -> None:
    """HTML 503: exact notice, source, license and a DOI linker."""
    response = client.get("/cohorts")

    assert response.status_code == 503
    assert_notice_and_attribution(response.text)


#: The visible new-tab cue, worded exactly as in the Methods bibliography.
NEW_TAB_CUE = "(opens in a new tab)"


def test_ac19_footer_doi_link_follows_the_external_link_contract(
    root_client: TestClient,
) -> None:
    """The footer DOI link is the fixed resolver, opens a new tab and says so."""
    html = without_comments(root_client.get("/cohorts").text)
    footer = re.search(r'<footer id="footer">(.*?)</footer>', html, re.S)
    assert footer is not None, "the page has no footer with id 'footer'"
    inner = footer.group(1)

    anchors = [
        (tag_attributes(raw), text)
        for raw, text in re.findall(r"<a\b([^>]*)>(.*?)</a>", inner, re.S)
        if text.strip().startswith(DOI)
    ]
    assert len(anchors) == 1, "the footer links the DOI exactly once"
    attributes, _ = anchors[0]
    assert attributes["href"] == DOI_URL
    assert attributes["target"] == "_blank"
    assert attributes["rel"] == "noopener noreferrer"

    # The fixed destination and visible identifier are checked above; the cue
    # now lives inside the same anchor (asserted below).
    # The cue lives inside the existing anchor: a local decorative icon plus
    # visually hidden wording, never a second focusable control or an adjacent
    # long hint text.
    cue_match = re.search(r'<a class="doi-link"[^>]*>(.*?)</a>', inner, re.S)
    assert cue_match is not None
    anchor_inner = cue_match.group(1)
    assert DOI in anchor_inner
    assert '<svg class="new-tab-icon" aria-hidden="true"' in anchor_inner, (
        "the footer anchor carries the compact local new-tab icon"
    )
    assert f'<span class="methods-new-tab"> {NEW_TAB_CUE}</span>' in anchor_inner, (
        "the new-tab wording must live inside the DOI anchor"
    )
    assert f'</a><span class="methods-new-tab"> {NEW_TAB_CUE}</span>' not in inner, (
        "the cue must not sit beside the anchor as a second element"
    )
    assert NEW_TAB_CUE in footer_text(html)


def test_ac1_notice_sits_between_the_filters_and_the_results(root_client: TestClient) -> None:
    """A populated root page shows the notice before any cohort row."""
    response = root_client.get("/cohorts")

    assert response.status_code == 200
    html = without_comments(response.text)
    assert html.count('id="context-notice"') == 1
    form_end = html.index("</form>")
    notice = html.index('<p id="context-notice">')
    total = html.index('id="total"')
    table = element_start(html, "table", "cohorts")
    assert form_end < notice < total < table, "the notice must precede the results"


def test_ac1_unavailable_page_places_the_notice_inside_main() -> None:
    """The 503 page keeps exactly one notice, inside the main landmark."""
    response = client.get("/cohorts")

    assert response.status_code == 503
    html = without_comments(response.text)
    assert html.count('id="context-notice"') == 1
    assert 'id="context-notice"' in main_inner(html)
    assert html.index('<p id="context-notice">') < html.index("<footer")


def test_ac3_each_filter_label_is_grouped_with_its_control(root_client: TestClient) -> None:
    """Each visible label and its input are one layout unit with an explicit link."""
    html = root_client.get("/cohorts").text

    form = re.search(r'<form id="filters".*?</form>', html, re.S)
    assert form is not None, "the filter form is missing"
    groups = re.findall(r'<div class="filter-field">(.*?)</div>', form.group(0), re.S)
    assert len(groups) == 3, "each of the three filters is its own group"
    linked_ids = set()
    for group in groups:
        label = re.search(r'<label for="([^"]+)">(.*?)</label>', group, re.S)
        assert label is not None, "the group has no label"
        control = re.search(r"<input\b([^>]*)>|<select\b([^>]*)>", group)
        assert control is not None, "the group has no control"
        assert tag_attributes(control.group(1) or control.group(2)).get("id") == label.group(1)
        assert group.index("<label") < control.start(), "the label sits above its control"
        linked_ids.add(label.group(1))
    assert linked_ids == {"inn", "indication", "route"}
    assert "<button" not in "".join(groups), "the submit action is not a filter field"


def test_ac4_filter_inputs_render_the_approved_placeholders(root_client: TestClient) -> None:
    """Every filter input carries the exact neutral placeholder from the spec.

    Placeholders are static even when a filter is applied; the applied value is
    echoed separately in the `value` attribute.
    """
    html = root_client.get("/cohorts?inn=adalimumab").text

    inputs = {
        attributes.get("id"): attributes
        for attributes in (tag_attributes(raw) for raw in opening_tags(html, "input"))
    }
    assert inputs["inn"].get("name") == "inn"
    assert inputs["inn"].get("type") == "text"
    assert inputs["inn"].get("placeholder") == FILTER_PLACEHOLDERS["inn"]
    assert inputs["inn"].get("value") == "adalimumab"

    selects = {
        tag_attributes(raw).get("id"): (tag_attributes(raw), body)
        for raw, body in re.findall(r"<select\b([^>]*)>(.*?)</select>", html, re.S)
    }
    for element_id, neutral in (
        ("indication", FILTER_PLACEHOLDERS["indication"]),
        ("route", FILTER_PLACEHOLDERS["route"]),
    ):
        attributes, body = selects[element_id]
        assert attributes.get("name") == element_id
        first_option = re.search(r'<option value="([^"]*)"[^>]*>(.*?)</option>', body, re.S)
        assert first_option is not None, f"the {element_id} select has no neutral option"
        assert first_option.group(1) == ""
        assert first_option.group(2).strip() == neutral
        assert " selected" in first_option.group(0), "the neutral option is selected by default"


def test_ac8_filter_surface_uses_the_approved_bordered_themed_panel() -> None:
    """The filter fields and submit action sit on the approved themed surface.

    The approved desktop and phone references show a bordered, padded surface
    around the form; bare layout spacing is not enough.
    """
    css = client.get("/assets/explorer.css", headers={"accept-encoding": "identity"}).text

    filters = css_rule(css, "#filters")
    assert "background: var(--surface)" in filters
    assert re.search(r"border:\s*1px solid var\(--divider\)", filters), (
        "the filter surface needs a visible themed border"
    )
    radius = re.search(r"border-radius:\s*([^;]+);", filters)
    assert radius is not None and radius.group(1).strip() == "4px"
    padding = re.search(r"padding:\s*([^;]+);", filters)
    assert padding is not None, "the filter surface needs its own padding"
    assert padding.group(1).strip() not in {"0", "0px"}

    placeholder = css_rule(css, "#filters input::placeholder")
    assert "color: var(--text-placeholder)" in placeholder
    assert "font-style: italic" in placeholder


def test_ac3_filter_fields_stack_their_labels_above_the_controls() -> None:
    """The stylesheet lays each label/control pair out vertically as one unit."""
    css = client.get("/assets/explorer.css", headers={"accept-encoding": "identity"}).text

    field = css_rule(css, ".filter-field")
    assert "display: flex" in field
    assert "flex-direction: column" in field
    assert "display: block" in css_rule(css, "#filters label")


def test_ac3_phone_filter_layout_gives_indication_and_route_one_row() -> None:
    """At the phone breakpoint the approved three-row filter layout applies.

    Active substance spans the first row, indication category and route share the
    second row, and the submit action spans the third. This is a source-level
    check; the rendered browser matrix belongs to a later slice.
    """
    css = client.get("/assets/explorer.css", headers={"accept-encoding": "identity"}).text

    mobile = textwrap.dedent(css_media_block(css, "@media (max-width: 600px)"))
    filters = css_rule(mobile, "#filters")
    assert "display: grid" in filters
    columns = re.search(r"grid-template-columns:\s*([^;]+);", filters)
    assert columns is not None, "the phone filter grid must declare its columns"
    assert len(columns.group(1).split()) == 2, "the phone filter grid must have two columns"

    first = css_rule(mobile, "#filters .filter-field:first-child")
    assert "grid-column: 1 / -1" in first, "Active substance spans the first row"
    submit = css_rule(mobile, "#filters button")
    assert "grid-column: 1 / -1" in submit, "the submit action spans the third row"


def test_ac3_populated_second_page_keeps_navigation_and_notice(
    populated_client: TestClient,
) -> None:
    """A populated later page renders its rows, its Previous link and the notice."""
    response = populated_client.get("/cohorts?page=2")

    assert response.status_code == 200
    html = without_comments(response.text)
    assert "60 results" in html
    body = re.search(r"<tbody\b[^>]*>(.*?)</tbody>", html, re.S)
    assert body is not None
    rows = re.findall(r"<tr\b[^>]*>(.*?)</tr>", body.group(1), re.S)
    assert len(rows) == 10, "the second page of 60 rows holds 10 measured rows"
    trial_ids = []
    for row in rows:
        cells = re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S)
        assert cells, "every cohort row has cells"
        identifier = re.search(r"CT\d{4}", visible_cell_text(cells[0]))
        assert identifier is not None, "the first cell carries the trial identifier"
        trial_ids.append(identifier.group(0))
    assert trial_ids == [f"CT{number:04d}" for number in range(51, 61)], (
        "the second page renders the measured rows in order"
    )

    form_end = html.index("</form>")
    notice = html.index('<p id="context-notice">')
    table = element_start(html, "table", "cohorts")
    assert form_end < notice < table

    links = navigation_links(response.text)
    assert [link["text"] for link in links] == [
        "Home",
        "Overview",
        "Cohorts",
        "Therapeutics",
        "Methods",
    ]
    assert [link["href"] for link in links] == [
        "/",
        "/overview",
        "/cohorts",
        "/therapeutics",
        "/about/methods",
    ]
    assert [link.get("aria-current") for link in links] == [None, None, "page", None, None]

    pagination = element_inner(html, "nav", "pagination")
    assert 'rel="prev"' in pagination
    assert "?page=1" in pagination
    assert 'rel="next"' not in pagination


def test_ac3_populated_page_parsing_tolerates_table_role_and_pagination_name(
    populated_client: TestClient,
) -> None:
    """The result-order and pagination checks survive valid accessibility attributes.

    A later slice may restate the table role with `role="table"` and give the
    pagination landmark a distinguishing accessible name; neither may break the
    notice placement or pagination assertions.
    """
    html = without_comments(populated_client.get("/cohorts?page=2").text)
    table_open = re.search(r"<table\b[^>]*>", html)
    assert table_open is not None
    hardening = html.replace(table_open.group(0), table_open.group(0)[:-1] + ' role="table">', 1)
    pagination_open = re.search(r'<nav\b[^>]*\bid="pagination"[^>]*>', hardening)
    assert pagination_open is not None
    hardening = hardening.replace(
        pagination_open.group(0), pagination_open.group(0)[:-1] + ' aria-label="Pagination">', 1
    )
    assert 'role="table"' in hardening
    assert 'aria-label="Pagination"' in hardening

    assert element_start(hardening, "table", "cohorts") > hardening.index('<p id="context-notice">')
    pagination = element_inner(hardening, "nav", "pagination")
    assert 'rel="prev"' in pagination
    assert "?page=1" in pagination
    assert 'rel="next"' not in pagination


def test_ac6_shell_offers_a_skip_link_to_main(cohorts_csv: Path) -> None:
    """Root and 503 start the page with a keyboard skip link to the main landmark."""
    with populated_data(cohorts_csv):
        root = client.get("/cohorts")
        assert root.status_code == 200
        root_html = root.text

    unavailable = client.get("/cohorts")
    assert unavailable.status_code == 503

    for html in (root_html, unavailable.text):
        page = without_comments(html)
        assert page.count('id="skip-link"') == 1
        first_link = re.search(r"<a\b([^>]*)>(.*?)</a>", page, re.S)
        assert first_link is not None, "the page has no anchor"
        assert "skip-link" in first_link.group(1), "the skip link is the first anchor"
        attributes = tag_attributes(first_link.group(1))
        assert attributes["href"] == "#main"
        assert first_link.group(2).strip(), "the skip link needs an accessible name"
        assert [tag_attributes(raw) for raw in opening_tags(page, "main")][0]["id"] == "main"
        assert "skip-link" not in primary_navigation(page)


def test_ac6_skip_link_is_hidden_until_it_receives_focus() -> None:
    """The skip link is off-screen by default and becomes visible when focused."""
    css = client.get("/assets/explorer.css", headers={"accept-encoding": "identity"}).text

    rule = css_rule(css, ".skip-link")
    assert "position: absolute" in rule
    assert "display: none" not in rule
    assert "visibility: hidden" not in rule
    focus = css_rule(css, ".skip-link:focus")
    assert "top:" in focus


def test_ac6_skip_link_focus_outline_contrasts_with_the_header_in_both_themes() -> None:
    """The focused skip link's outline reaches 3:1 against the header it sits over.

    When focused, the skip link floats over `#site-header`. The generic accent
    outline only reached 1.82:1 against the light shell, below AC6's 3:1
    minimum, so the shell indicator token is required in both schemes.
    """
    css = client.get("/assets/explorer.css", headers={"accept-encoding": "identity"}).text

    focus = css_rule(css, ".skip-link:focus-visible")
    outline = re.search(r"outline:\s*2px solid var\((--[a-z-]+)\)", focus)
    assert outline is not None, "the skip link focus outline must be a shell token"
    outline_token = outline.group(1)

    header = re.search(r"background:\s*var\((--[a-z-]+)\)", css_rule(css, "#site-header"))
    assert header is not None
    header_token = header.group(1)

    for scheme in ("light", "dark"):
        ratio = contrast_ratio(
            theme_token(css, scheme, outline_token),
            theme_token(css, scheme, header_token),
        )
        assert ratio >= 3.0, (
            f"the {scheme} skip link outline contrast is {ratio:.2f}:1, below the 3:1 minimum"
        )


def test_ac8_applied_shell_states_use_the_theme_tokens() -> None:
    """The applied shell is styled from the design tokens in both schemes.

    A stylesheet that only defines the token variables (the pre-shell baseline)
    has no rule for the shell, the notice or the footer and fails here.
    """
    css = client.get("/assets/explorer.css", headers={"accept-encoding": "identity"}).text

    body = css_rule(css, "body")
    assert "background: var(--canvas)" in body
    assert "color: var(--text)" in body

    header = css_rule(css, "#site-header")
    assert "background: var(--shell)" in header
    assert "color: var(--shell-text)" in header

    notice = css_rule(css, "#context-notice")
    assert "var(--text-secondary)" in notice

    footer = css_rule(css, "#footer")
    assert "background: var(--surface-secondary)" in footer
    assert "var(--divider)" in footer

    field = css_rule(css, "#filters input")
    assert "background: var(--surface)" in field
    assert "var(--outline)" in field

    dark = css_media_block(css, "@media (prefers-color-scheme: dark)")
    assert "--shell: #192b39" in dark
    assert "--shell-indicator: #75d6c6" in dark
    assert "--surface-secondary: #1d3143" in dark
    assert css.count("#192b39") == 1, "the dark shell value only lives in the dark scheme"


@pytest.mark.parametrize("unavailable", [False, True], ids=["root", "unavailable"])
def test_ac8_stylesheet_is_local_and_served(cohorts_csv: Path, unavailable: bool) -> None:
    """Both HTML states link the single local manifest stylesheet, served as CSS."""
    if unavailable:
        response = client.get("/cohorts")
        assert response.status_code == 503
    else:
        with populated_data(cohorts_csv):
            response = client.get("/cohorts")
            assert response.status_code == 200

    assert stylesheet(response.text).get("href") == "/assets/explorer.css"
    asset = client.get("/assets/explorer.css", headers={"accept-encoding": "identity"})
    assert asset.status_code == 200
    assert asset.headers["content-type"].split(";")[0].strip().lower() == "text/css"
    assert asset.content


def test_ac7_no_script_theme_control_or_external_asset_is_delivered(
    cohorts_csv: Path,
) -> None:
    """No script, no theme control and no remote asset in either HTML state."""
    with populated_data(cohorts_csv):
        root = client.get("/cohorts")
        assert root.status_code == 200
        root_html = root.text

    unavailable = client.get("/cohorts")
    assert unavailable.status_code == 503

    for html in (root_html, unavailable.text):
        assert "<script" not in html.lower()
        assert "javascript:" not in html.lower()
        for marker in ('id="theme', "data-theme", 'name="theme'):
            assert marker not in html.lower()
        assert opening_tags(html, "script") == []
        for raw in [*opening_tags(html, "link"), *opening_tags(html, "img")]:
            attributes = tag_attributes(raw)
            reference = attributes.get("href") or attributes.get("src") or ""
            assert not reference.startswith(("http://", "https://", "//")), reference


def test_ac8_css_follows_the_system_theme_without_script() -> None:
    """Light tokens are the default; dark tokens live only in the media query."""
    css = client.get("/assets/explorer.css", headers={"accept-encoding": "identity"}).text

    assert css.count("prefers-color-scheme: dark") == 1
    light = css_media_block(css, ":root")
    assert "color-scheme: light" in light
    assert "--canvas: #edf2f6" in light
    assert "--text: #17283a" in light

    dark = css_media_block(css, "@media (prefers-color-scheme: dark)")
    assert "color-scheme: dark" in dark
    assert "--canvas: #101d29" in dark
    assert "--text: #edf5fc" in dark
    assert "--rate: #8be0ce" in dark

    lowered = css.lower()
    assert "localstorage" not in lowered
    assert "javascript:" not in lowered
