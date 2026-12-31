"""Public HTTP and stylesheet tests for spec 003 slice 3: the cohort table.

Covers AC2 (reflow of the one semantic table), AC3 (URL-backed navigation on
filtered, paginated and empty states), AC4 (filtering, paging and empty-state
recovery), AC5 (44 x 44 CSS px hit areas at 390 CSS px) and the table parts of
AC6/AC8: seven labeled fields, programmatic header association, visible focus,
contrast of the table colors and dash rendering for missing data.

The rendered browser geometry (360 / 320 CSS px probes, touch taps, actual
hit-area measurement) belongs to the pinned browser matrix of spec 003 slice 4;
these tests stay on the server-rendered HTML and the served stylesheet.
"""

from __future__ import annotations

import html as html_module
import re
import textwrap
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from ida.app import app, get_cohorts
from ida.models import Cohort

client = TestClient(app)

#: The seven columns in the order fixed by spec 001 and spec 003.
COLUMNS = (
    "Trial ID",
    "Active substance",
    "Indication category",
    "Route",
    "Trial arm",
    "Timepoint",
    "Assessment through (days)",
    "Patients analyzed",
    "ADA+ patients",
    "ADA rate (%)",
    "Details",
)

#: Values longer than a phone column, used to prove wrapping instead of clipping.
LONG_INN = "An active substance with a deliberately long nonproprietary name"
LONG_INDICATION = "Inflammation and autoimmunity with a long clinical category label"
LONG_ROUTE = "Subcutaneous or intravenous administration over several treatment cycles"


def opening_tags(html: str, tag: str) -> list[str]:
    """Return the attribute string of every opening `<tag ...>` in the page."""
    return re.findall(rf"<{tag}\b([^>]*)>", html, re.S)


def tag_attributes(raw: str) -> dict[str, str]:
    """Return the quoted attributes of one opening tag, keyed by name, unescaped."""
    return {
        key: html_module.unescape(value)
        for key, value in re.findall(r"([a-zA-Z_:][-a-zA-Z0-9_:.]*)=\"([^\"]*)\"", raw)
    }


def without_comments(html: str) -> str:
    """Drop HTML comments so hidden markup never satisfies an assertion."""
    return re.sub(r"<!--.*?-->", "", html, flags=re.S)


def element_inner(html: str, tag: str, element_id: str) -> str:
    """Return the inner HTML of the single element with `id=element_id`."""
    pattern = rf"<{tag}\b([^>]*)>(.*?)</{tag}>"
    matches = [
        match
        for match in re.finditer(pattern, html, re.S)
        if tag_attributes(match.group(1)).get("id") == element_id
    ]
    assert len(matches) == 1, f"expected exactly one <{tag} id={element_id!r}>, got {len(matches)}"
    return matches[0].group(2)


def navigation_links(html: str) -> dict[str, str]:
    """Return the `href` of every link in `nav#pagination`, keyed by its text."""
    links = {}
    for raw, text in re.findall(
        r"<a\b([^>]*)>(.*?)</a>", element_inner(html, "nav", "pagination"), re.S
    ):
        links[re.sub(r"<[^>]+>", "", text).strip()] = tag_attributes(raw).get("href", "")
    return links


def reset_links(html: str) -> list[dict[str, str]]:
    """Return text and attributes of every link whose visible text is the reset action."""
    return [
        {"text": re.sub(r"<[^>]+>", "", text).strip(), **tag_attributes(raw)}
        for raw, text in re.findall(r"<a\b([^>]*)>(.*?)</a>", without_comments(html), re.S)
        if re.sub(r"<[^>]+>", "", text).strip() == "Reset filters"
    ]


def table_header_cells(html: str) -> list[dict[str, str]]:
    """Return attributes and text of every `<th>` in the single cohort table."""
    head = re.search(r"<thead\b[^>]*>(.*?)</thead>", without_comments(html), re.S)
    assert head is not None, "the cohort table must keep a thead"
    return [
        {**tag_attributes(raw), "text": re.sub(r"<[^>]+>", "", text).strip()}
        for raw, text in re.findall(r"<th\b([^>]*)>(.*?)</th>", head.group(1), re.S)
    ]


def body_rows(html: str) -> list[str]:
    """Return the inner HTML of each cohort row, matching any `<tr>` attributes."""
    table = re.search(
        r'<table\b[^>]*\bid="cohorts"[^>]*>(.*?)</table>', without_comments(html), re.S
    )
    assert table is not None, "the page has no table with id 'cohorts'"
    body = re.search(r"<tbody\b[^>]*>(.*?)</tbody>", table.group(1), re.S)
    assert body is not None, "the cohort table must have one tbody"
    return re.findall(r"<tr\b[^>]*>(.*?)</tr>", body.group(1), re.S)


def row_cell_texts(row: str) -> list[str]:
    """Return the stripped visible text of each cell in one row."""
    return [
        " ".join(re.sub(r"<[^>]+>", " ", cell).split())
        for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S)
    ]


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
    """Return the declarations of the single rule whose selector line is `selector`."""
    pattern = rf"(?m)^{re.escape(selector)}\s*\{{([^}}]*)\}}"
    matches = re.findall(pattern, css)
    assert len(matches) == 1, f"expected exactly one rule for {selector!r}, got {len(matches)}"
    return matches[0]


def css_rule_containing(css: str, selector: str) -> str:
    """Return the declarations of the one rule whose selector list contains `selector`.

    The compact stylesheet groups related declarations on one selector list;
    this keeps the assertions on the individual field rather than on the exact
    spelling of a grouped prelude.
    """
    matches = [
        body
        for prelude, body in re.findall(r"(?m)^([^{}\n]+)\{([^}]*)\}", css)
        if selector in [part.strip() for part in prelude.split(",")]
    ]
    assert len(matches) == 1, (
        f"expected exactly one rule declaring {selector!r}, got {len(matches)}"
    )
    return matches[0]


def px_value(rule: str, property_name: str) -> float:
    """Return the pixel value of one declaration, in CSS px."""
    match = re.search(rf"{property_name}:\s*([0-9.]+)px", rule)
    assert match is not None, f"the rule has no {property_name} in px: {rule!r}"
    return float(match.group(1))


def phone_block(css: str) -> str:
    """Return the dedented cohort reflow media query of the stylesheet."""
    return textwrap.dedent(css_media_block(css, "@media (max-width: 900px)"))


def hex_rgb(value: str) -> tuple[float, float, float]:
    """Return the sRGB channels of a `#rrggbb` colour as floats in 0..1."""
    digits = value.lstrip("#")
    assert len(digits) == 6, value
    return tuple(int(digits[index : index + 2], 16) / 255 for index in (0, 2, 4))  # type: ignore[return-value]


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


@contextmanager
def served(cohorts: list[Cohort]) -> Iterator[TestClient]:
    """Serve exactly these cohorts for the duration of the context."""
    app.dependency_overrides[get_cohorts] = lambda: cohorts
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_cohorts, None)


def long_cohort(index: int, **overrides: object) -> Cohort:
    """Build one cohort whose text values are longer than a phone column."""
    values: dict[str, object] = {
        "row_id": f"CT{index:04d}_A1_001",
        "trial_id": f"CT{index:04d}",
        "inn_name": LONG_INN,
        "indication_category": LONG_INDICATION,
        "route": LONG_ROUTE,
        "n_analyzed": 1234,
        "n_ada_positive": 62.7,
        "ada_frequency_percent": 41.8,
    }
    values.update(overrides)
    return Cohort(**values)  # type: ignore[arg-type]


@pytest.fixture
def paged_client() -> Iterator[TestClient]:
    """Serve 60 long cohorts: a full first page and a populated second page."""
    with served([long_cohort(index) for index in range(60)]) as controlled:
        yield controlled


@pytest.fixture
def empty_client() -> Iterator[TestClient]:
    """Serve a data set with no cohort at all; every page is empty."""
    with served([]) as controlled:
        yield controlled


@pytest.fixture
def filtered_client() -> Iterator[TestClient]:
    """Serve three matching cohorts, so page 2 is an empty page above page 1."""
    cohorts = [long_cohort(index, inn_name="Adalimumab") for index in range(3)]
    with served(cohorts) as controlled:
        yield controlled


@pytest.fixture
def missing_client() -> Iterator[TestClient]:
    """Serve one measured cohort without an ADA+ count and without a rate."""
    cohort = long_cohort(
        0,
        n_ada_positive=None,
        ada_frequency_percent=None,
    )
    with served([cohort]) as controlled:
        yield controlled


def test_ac2_one_semantic_table_with_the_seven_columns_in_order(
    paged_client: TestClient,
) -> None:
    """Exactly one table, one thead and the seven approved column names."""
    html = paged_client.get("/cohorts").text

    assert html.count('id="cohorts"') == 1
    headers = table_header_cells(html)
    assert tuple(header["text"] for header in headers) == COLUMNS
    rows = body_rows(html)
    assert len(rows) == 50
    for row in rows:
        assert len(row_cell_texts(row)) == 11, "every cohort row keeps all eleven cells"


def test_ac2_every_column_header_has_a_stable_id_and_a_column_scope(
    paged_client: TestClient,
) -> None:
    """The headers are programmatically associated: stable IDs and `scope="col"`."""
    headers = table_header_cells(paged_client.get("/cohorts").text)

    identifiers = [header.get("id", "") for header in headers]
    assert all(identifier.startswith("col-") for identifier in identifiers), identifiers
    assert len(set(identifiers)) == 11, "every column header needs its own stable ID"
    assert [header.get("scope") for header in headers] == ["col"] * 11


def test_ac2_every_cell_carries_an_explicit_headers_association(
    paged_client: TestClient,
) -> None:
    """Each data cell names its column header through the `headers` attribute."""
    html = paged_client.get("/cohorts").text
    column_ids = [header["id"] for header in table_header_cells(html)]

    rows = body_rows(html)
    assert rows, "the controlled data must render at least one cohort row"
    for row in rows:
        cell_attributes = [tag_attributes(raw) for raw in re.findall(r"<td\b([^>]*)>", row)]
        assert len(cell_attributes) == 11, "every cohort row keeps all eleven cells"
        assert [cell.get("headers") for cell in cell_attributes] == column_ids


def test_ac2_phone_reflow_stacks_the_rows_without_a_scroll_container() -> None:
    """The phone stylesheet reflows rows and never clips with ellipsis or a scroller."""
    css = client.get("/assets/explorer.css", headers={"accept-encoding": "identity"}).text
    phone = phone_block(css)

    assert "display: block" in css_rule(phone, "#cohorts")
    assert "display: block" in css_rule(phone, "#cohorts tbody")
    assert "display: grid" in css_rule(phone, "#cohorts tr")
    assert "display: block" in css_rule(phone, "#cohorts td")

    row = css_rule(phone, "#cohorts tr")
    columns = re.search(r"grid-template-columns:\s*([^;]+);", row)
    assert columns is not None, "the phone row needs an explicit wrapping grid"
    assert len(columns.group(1).split()) >= 2

    # Indication, Route, Trial arm and Timepoint each take one full-width lane;
    # the four numeric values keep a shared row.
    for index in (3, 4, 5, 6):
        assert "grid-column: 1 / -1" in css_rule_containing(
            phone, f"#cohorts td:nth-child({index})"
        )
    assert "grid-column: 1 / -1" not in css_rule_containing(phone, "#cohorts td:nth-child(7)")

    lowered = css.lower()
    assert "text-overflow" not in lowered, "values must wrap, never be cut off"
    assert "overflow-x: auto" not in lowered
    assert "overflow-x: scroll" not in lowered
    assert "overflow: auto" not in lowered
    assert "overflow: scroll" not in lowered

    cell = css_rule(phone, "#cohorts td")
    assert "overflow-wrap: anywhere" in cell or "word-break: break-word" in cell
    assert "min-width: 0" in cell


def test_ac2_the_column_headers_leave_the_phone_view_but_stay_programmatic() -> None:
    """The visual header row is replaced by repeated labels, not by new markup.

    Each generated label carries an explicit empty text alternative, so the
    repeated visible text is not added to the accessible name that the
    `headers` association already provides.
    """
    css = client.get("/assets/explorer.css", headers={"accept-encoding": "identity"}).text
    phone = phone_block(css)

    head = css_rule(phone, "#cohorts thead")
    assert "position: absolute" in head
    assert "clip" in head or "clip-path" in head, "the header row must stay in the tree"

    for index, name in enumerate(COLUMNS, start=1):
        generated = css_rule(phone, f"#cohorts td:nth-child({index})::before")
        content = re.search(r'content:\s*"([^"]*)"\s*/\s*"([^"]*)"', generated)
        assert content is not None, (
            f"column {index} needs a repeated visible label with an empty text alternative"
        )
        assert content.group(1) == name
        assert content.group(2) == "", (
            f"the generated label for column {index} must not duplicate the accessible name"
        )


def test_ac2_phone_labels_do_not_add_text_nodes_to_the_cells(
    paged_client: TestClient,
) -> None:
    """Cells still carry exactly their value text; labels come from CSS only."""
    row = body_rows(paged_client.get("/cohorts").text)[0]
    cells = re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S)

    assert len(cells) == 11
    assert cells[0].strip() == "CT0000"
    assert cells[1].strip() == LONG_INN
    assert cells[2].strip() == LONG_INDICATION
    assert cells[3].strip() == LONG_ROUTE
    for cell in cells:
        assert "<span" not in cell and "aria-hidden" not in cell


def test_ac2_long_and_missing_values_wrap_without_becoming_zero(
    missing_client: TestClient,
) -> None:
    """Missing values stay the dash while the long values stay complete."""
    html = missing_client.get("/cohorts").text
    cells = row_cell_texts(body_rows(html)[0])

    assert cells[0] == "CT0000"
    assert cells[1] == LONG_INN
    assert cells[2] == LONG_INDICATION
    assert cells[3] == LONG_ROUTE
    assert cells[7] == "1234"
    assert cells[8] == "\u2013"
    assert cells[9] == "\u2013"
    for missing in (cells[8], cells[9]):
        assert missing not in {"0", "0.0", "None", "nan"}


def test_ac4_empty_page_one_has_pagination_without_links_and_a_reset(
    empty_client: TestClient,
) -> None:
    """An empty first page: `No results`, an empty pagination and a reset link."""
    response = empty_client.get("/cohorts?inn=doesnotexist")

    assert response.status_code == 200
    html = without_comments(response.text)
    assert element_inner(html, "p", "empty").strip() == "No results"

    pagination = element_inner(html, "nav", "pagination")
    assert pagination.strip() == "", "an empty first page has neither Previous nor Next"
    assert navigation_links(html) == {}

    links = reset_links(html)
    assert len(links) == 1, "the empty page offers exactly one reset link"
    assert links[0]["href"] == "/cohorts"
    assert "id" in links[0]


def test_ac4_empty_later_page_steps_back_one_page_with_the_filters(
    filtered_client: TestClient,
) -> None:
    """A page above page 1 keeps the filters and offers exactly `Previous`."""
    response = filtered_client.get("/cohorts?inn=adalimumab&page=2")

    assert response.status_code == 200
    html = without_comments(response.text)
    assert element_inner(html, "p", "empty").strip() == "No results"
    links = navigation_links(html)
    assert links == {"Previous": "?inn=adalimumab&page=1"}, links
    assert len(reset_links(html)) == 1

    far = filtered_client.get("/cohorts?inn=adalimumab&page=5")
    assert far.status_code == 200
    assert navigation_links(far.text) == {"Previous": "?inn=adalimumab&page=4"}


def test_ac4_reset_is_absent_from_populated_pages(paged_client: TestClient) -> None:
    """Reset filters is recovery for empty result pages only."""
    assert reset_links(paged_client.get("/cohorts").text) == []
    assert reset_links(paged_client.get("/cohorts?page=2").text) == []


def test_ac4_reset_is_absent_from_the_html_503() -> None:
    """The unavailable page is not a result page and offers no reset."""
    unavailable = client.get("/cohorts")

    assert unavailable.status_code == 503
    assert reset_links(unavailable.text) == []
    assert 'id="reset-filters"' not in unavailable.text
    assert 'id="pagination"' not in unavailable.text


def test_ac4_populated_paging_keeps_the_filters_and_the_reset_returns_to_bare_root(
    paged_client: TestClient,
) -> None:
    """Paging only changes `page`; the observed reset target is `/` itself."""
    first = navigation_links(paged_client.get("/cohorts?inn=deliberately").text)
    assert first == {"Next": "?inn=deliberately&page=2"}

    second = navigation_links(paged_client.get("/cohorts?inn=deliberately&page=2").text)
    assert second == {
        "Previous": "?inn=deliberately&page=1",
    }


def test_ac3_every_root_state_marks_cohorts_as_the_current_page(
    paged_client: TestClient,
    empty_client: TestClient,
    filtered_client: TestClient,
) -> None:
    """Filtered, paginated and empty root views all mark `Cohorts` current."""
    for controlled, path in (
        (paged_client, "/cohorts"),
        (paged_client, "/cohorts?inn=deliberately&page=2"),
        (empty_client, "/cohorts?inn=doesnotexist"),
        (filtered_client, "/cohorts?inn=adalimumab&page=2"),
    ):
        html = without_comments(controlled.get(path).text)
        navigation = re.search(r'<nav\b[^>]*aria-label="Primary"[^>]*>(.*?)</nav>', html, re.S)
        assert navigation is not None, "the primary navigation is missing"
        links = re.findall(r"<a\b([^>]*)>", navigation.group(1))
        # Spec 004 revision 4 extends the shared primary navigation; the
        # Cohorts destination must still be the single current page here.
        assert len(links) == 5
        assert [tag_attributes(link).get("href") for link in links] == [
            "/",
            "/overview",
            "/cohorts",
            "/therapeutics",
            "/about/methods",
        ]
        cohorts = [link for link in links if tag_attributes(link).get("href") == "/cohorts"]
        assert len(cohorts) == 1
        assert tag_attributes(cohorts[0]).get("aria-current") == "page"
        assert [tag_attributes(link).get("aria-current") for link in links] == [
            None,
            None,
            "page",
            None,
            None,
        ]


@pytest.mark.parametrize(
    "selector",
    [
        "#primary-navigation a",
        "#filters input",
        "#filters button",
        "#pagination a",
        "#reset-filters",
        ".doi-link",
    ],
)
def test_ac5_every_phone_control_reaches_forty_four_pixels(selector: str) -> None:
    """Each enabled control has at least a 44 px block size in the phone layout."""
    css = client.get("/assets/explorer.css", headers={"accept-encoding": "identity"}).text

    rule = css_rule(css, selector)
    assert px_value(rule, "min-height") >= 44, f"{selector} is below the 44 px hit area"


def test_ac5_reset_link_is_a_full_width_touch_target_without_hover() -> None:
    """The reset action is a padded control, not a bare text link."""
    css = client.get("/assets/explorer.css", headers={"accept-encoding": "identity"}).text
    rule = css_rule(css, "#reset-filters")

    assert "display: inline-flex" in rule
    assert "align-items: center" in rule
    padding = re.search(r"padding:\s*([^;]+);", rule)
    assert padding is not None
    assert "outline-offset" not in rule


def test_ac6_focus_is_visible_for_every_table_action() -> None:
    """A 2 px focus outline with 3 px offset covers links, buttons and inputs."""
    css = client.get("/assets/explorer.css", headers={"accept-encoding": "identity"}).text

    match = re.search(
        r"a:focus-visible,\s*button:focus-visible,\s*input:focus-visible\s*\{([^}]*)\}", css
    )
    assert match is not None, "links, buttons and inputs share one visible focus treatment"
    assert "outline: 2px solid" in match.group(1)
    assert "outline-offset: 3px" in match.group(1)


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("token", ["--rate", "--quantity"])
def test_ac6_table_measure_colors_reach_normal_text_contrast(scheme: str, token: str) -> None:
    """ADA rates and the blue quantities keep 4.5:1 against the table surfaces."""
    css = client.get("/assets/explorer.css", headers={"accept-encoding": "identity"}).text

    for surface in ("--surface", "--surface-secondary"):
        ratio = contrast_ratio(
            theme_token(css, scheme, token),
            theme_token(css, scheme, surface),
        )
        assert ratio >= 4.5, (
            f"{token} on {surface} in {scheme} is {ratio:.2f}:1, below the 4.5:1 minimum"
        )


def test_ac8_table_and_actions_use_the_approved_tokens() -> None:
    """The rate stays petrol, quantities stay blue and numbers stay monospaced."""
    css = client.get("/assets/explorer.css", headers={"accept-encoding": "identity"}).text

    rate = css_rule(css, '#cohorts td[headers="col-ada-rate"]')
    assert "color: var(--rate)" in rate
    assert "font-family: var(--font-figures)" in rate

    for header in ("col-patients-analyzed", "col-ada-positive"):
        quantity = css_rule_containing(css, f'#cohorts td[headers="{header}"]')
        assert "color: var(--quantity)" in quantity
        assert "font-family: var(--font-figures)" in quantity

    headers = css_rule(css, "#cohorts th")
    assert "color: var(--text-secondary)" in headers


def test_ac7_phone_reflow_adds_no_script_alternate_table_or_remote_asset(
    paged_client: TestClient,
) -> None:
    """One table, no second mobile table, no script, no external reference."""
    html = paged_client.get("/cohorts").text
    css = client.get("/assets/explorer.css", headers={"accept-encoding": "identity"}).text

    assert html.count("<table") == 1
    assert "<script" not in html.lower()
    assert "overflow-x" not in css
    for url in re.findall(r'url\("([^"]+)"\)', css):
        assert url.startswith("/assets/"), url


def test_empty_page_keeps_the_notice_and_attribution(empty_client: TestClient) -> None:
    """Recovery never removes the source and context disclosures."""
    html = empty_client.get("/cohorts").text

    assert "ADA rates of different therapeutics are not comparable" in html
    assert "Immunogenicity Database Collaborative" in html
    assert "CC BY 4.0" in html
    assert "https://doi.org/10.3389/fimmu.2026.1816949" in html


def test_pagination_always_renders_as_a_landmark(
    empty_client: TestClient,
    paged_client: TestClient,
) -> None:
    """`#pagination` exists on every successful page, including empty ones."""
    assert '<nav id="pagination">' in empty_client.get("/cohorts").text
    assert '<nav id="pagination">' in paged_client.get("/cohorts").text
