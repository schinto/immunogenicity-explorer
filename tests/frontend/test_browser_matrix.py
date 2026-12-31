"""Pinned browser matrix for spec 003 (AC2, AC3, AC4, AC5, AC6 and AC8).

Every scenario uses the controlled loopback application from `conftest.py`.
The profile matrix is the one pinned by spec 003: Chromium desktop at
1440 x 900 plus the named `Pixel 7` (Chromium) and `iPhone 13` (WebKit)
profiles at an explicit 390 x 844 viewport. The Pixel list runs in light and
the iPhone list in dark, with the extra default/503 state of the other scheme,
exactly as the spec table assigns them. Phone emulation is not physical-device
acceptance; the owner's post-deployment smoke test stays separate.

Engine evidence comes from the browser's own accessibility tree and geometry
(`aria_snapshot`, bounding rectangles, computed styles); the explicit `headers`
attribute relation is the DOM fallback for engines that do not expose per-cell
header relations.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any
from urllib.parse import urlsplit

import pytest
from conftest import (
    DESKTOP_VIEWPORT,
    FIELD_LABELS,
    LONG_INDICATION,
    LONG_ROUTE,
    PHONE_VIEWPORT,
    PROFILE_DEVICES,
    STATE_PATHS,
    accessible_names,
    aria_names,
    aria_node,
    assert_cells_inside_row_without_overlap,
    assert_control_boundaries,
    assert_no_horizontal_scroll,
    assert_rendered_labels,
    assert_text_contrast,
    assert_viewport_metadata,
    colour_audit,
    contrast_ratio,
    control_boundaries,
    engine_fixture,
    focus_by_keyboard,
    focus_outline,
    goto,
    label_paint,
    layout,
    page_for,
    page_is_503,
    phone_page_for,
    profile_report,
    query_params,
    row_cell_geometry,
    shell_report,
    table_associations,
    table_header_exposure,
    unavailable_page,
    url_pattern,
    visible_labels,
    wait_for_state,
)

pytestmark = pytest.mark.browser

LIGHT_CANVAS = "rgb(237, 242, 246)"
DARK_CANVAS = "rgb(16, 29, 41)"
DOI_TEXT = "10.3389/fimmu.2026.1816949"

DESKTOP_STATES = list(STATE_PATHS)

NAV = "#primary-navigation a"
#: The Cohorts entry, targeted by exact href because the shared navigation is
#: now ordered Home, Overview, Cohorts, Therapeutics, Methods.
COHORTS_LINK = '#primary-navigation a[href="/cohorts"]'
FILTER_FIELDS = ("#inn", "#indication", "#route")
SUBMIT = "#filters button"
NEXT = '#pagination a[rel="next"]'
PREVIOUS = '#pagination a[rel="prev"]'
RESET = "#reset-filters"
DOI = ".doi-link"

#: Every enabled 390 px control of one state, measured together for AC5.
PHONE_STATE_CONTROLS = {
    "default": (NAV, *FILTER_FIELDS, SUBMIT, NEXT, DOI),
    "filtered": (NAV, *FILTER_FIELDS, SUBMIT, NEXT, DOI),
    "paginated": (NAV, *FILTER_FIELDS, SUBMIT, PREVIOUS, DOI),
    "empty-page-1": (NAV, *FILTER_FIELDS, SUBMIT, RESET, DOI),
    "empty-later-page": (NAV, *FILTER_FIELDS, SUBMIT, RESET, PREVIOUS, DOI),
    "503": (NAV, DOI),
}

#: One edge-activation case per control and state that needs direct evidence.
EDGE_CASES = (
    ("default", COHORTS_LINK, "navigation"),
    ("filtered", COHORTS_LINK, "navigation"),
    ("503", COHORTS_LINK, "navigation-503"),
    ("default", "#inn", "focus"),
    ("default", "#indication", "focus"),
    ("default", "#route", "focus"),
    ("default", SUBMIT, "submit"),
    ("default", NEXT, "next-default"),
    ("filtered", NEXT, "next"),
    ("paginated", PREVIOUS, "previous"),
    ("empty-page-1", RESET, "reset"),
    ("empty-later-page", RESET, "reset"),
    ("empty-later-page", PREVIOUS, "previous-later"),
    ("default", DOI, "doi"),
    ("503", DOI, "doi"),
)


def _edge_case_id(case: tuple[str, str, str]) -> str:
    """Return a readable parametrize id for one edge-activation case."""
    state, selector, mode = case
    cleaned = selector.strip("#.").replace('"', "").replace("[", "").replace("]", "")
    return f"{state}-{cleaned}-{mode}"


EDGE_CASE_IDS = [_edge_case_id(case) for case in EDGE_CASES]

#: The scheme each named phone profile runs its full state list in.
PHONE_SCHEMES = {"chromium": "light", "webkit": "dark"}

#: Markers that prove the context really carries the named device descriptor.
PROFILE_UA_MARKERS = {"chromium": "Pixel 7", "webkit": "iPhone"}


def expected_rows(state: str) -> int:
    """Return the controlled row count of a successful state."""
    return {
        "default": 50,
        "filtered": 50,
        "paginated": 10,
        "empty-page-1": 0,
        "empty-later-page": 0,
    }[state]


def assert_common_state(page: Any, state: str, width: int) -> None:
    """Assert reflow, viewport metadata and state-specific structure."""
    report = layout(page)
    assert_viewport_metadata(report, width)
    assert_no_horizontal_scroll(report, state)

    if state == "503":
        assert page_is_503(page)
        assert page.locator("#reset-filters").count() == 0
        assert page.locator("#cohorts").count() == 0
        assert page.locator("#context-notice").is_visible()
        assert page.locator("#footer").is_visible()
        return

    associations = table_associations(page)
    assert len(associations["headers"]) == 11
    assert [header["text"] for header in associations["headers"]] == list(FIELD_LABELS)
    assert associations["rows"] == expected_rows(state)
    assert page.locator("#pagination").count() == 1
    assert page.locator('#primary-navigation a[aria-current="page"]').count() == 1

    if state.startswith("empty"):
        assert page.locator("#empty").is_visible()
        assert page.locator("#empty").inner_text().strip() == "No results"
        assert page.locator("#reset-filters").is_visible()
        assert page.locator("#cohorts tbody tr").count() == 0
    else:
        assert page.locator("#empty").count() == 0
        assert page.locator("#cohorts tbody tr").count() == expected_rows(state)

    if state == "empty-page-1":
        assert page.locator("#pagination a").count() == 0
    if state == "empty-later-page":
        links = page.locator("#pagination a")
        assert links.count() == 1
        assert links.first.inner_text().strip() == "Previous"
        href = links.first.get_attribute("href")
        assert href is not None and "inn=deliberately" in href and "page=4" in href


def assert_control_names(names: dict[str, Any], state: str) -> None:
    """Assert the engine-computed roles and names of the controls of one state."""
    assert names["navigation"] == {"role": "link", "name": "Cohorts"}
    assert names["doi"] == {
        "role": "link",
        "name": f"{DOI_TEXT} (opens in a new tab)",
    }
    if state == "503":
        assert names["inn"] is None
        assert names["reset"] is None
        return
    assert names["inn"] == {"role": "combobox", "name": "Active substance"}
    assert names["indication"] == {"role": "combobox", "name": "Indication category"}
    assert names["route"] == {"role": "combobox", "name": "Route"}
    assert names["submit"] == {"role": "button", "name": "Filter"}
    if state.startswith("empty"):
        assert names["reset"] == {"role": "link", "name": "Reset filters"}
    else:
        assert names["reset"] is None

    labels = [node["name"] for node in names["pagination"] if node]
    if state in {"default", "filtered"}:
        assert labels == ["Next"]
    elif state == "paginated":
        # The controlled data has two pages: page 2 is the last page.
        assert labels == ["Previous"]
    elif state == "empty-page-1":
        assert labels == []
    elif state == "empty-later-page":
        assert labels == ["Previous"]


def assert_profile_table(page: Any, engine: str, state: str) -> None:
    """Assert engine-exposed headers/rows, DOM associations and cell geometry."""
    exposure = table_header_exposure(page)
    headers = [node for node in aria_names(exposure["headers"]) if node["role"] == "columnheader"]
    assert [node["role"] for node in headers] == ["columnheader"] * 11, (
        f"{engine} header roles: {exposure['headers']}"
    )
    assert [node["name"] for node in headers] == list(FIELD_LABELS), (
        f"{engine} header names: {headers}"
    )

    rows = aria_names(exposure["row"])
    cells = [node for node in rows if node["role"] == "cell"]
    assert len(cells) == 11, f"{engine} exposed row cells: {rows}"
    values = page.evaluate(
        """() => [...document.querySelectorAll('#cohorts tbody tr:first-child td')]
            .map((cell) => cell.textContent.trim())"""
    )
    # The ten value cells keep the existing value/name predicate unchanged.
    for node, value in zip(cells[:10], values[:10], strict=True):
        assert value and value in node["name"], (
            f"{engine} cell accessible name {node['name']!r} lacks {value!r}"
        )

    # The Details cell is found by its header association, never by array
    # position, and its native summary is named independently of the snapshot.
    # The row identity comes from the controlled fixture, not from emitted DOM.
    from playwright.sync_api import expect as expect_locator

    expected_first_trial = {
        "default": "CT0000",
        "filtered": "CT0000",
        "paginated": "CT0050",
    }[state]
    expected_details_name = f"Row details for {expected_first_trial}, record 1"
    details = page.evaluate(
        """() => {
            const row = document.querySelector('#cohorts tbody tr:first-child');
            const trial = row.querySelector('td').textContent.trim();
            return [...row.querySelectorAll('td')]
                .filter((cell) => {
                    const header = document.getElementById(cell.getAttribute('headers'));
                    return header && header.textContent.trim() === 'Details';
                })
                .map((cell) => {
                    const details = cell.querySelector('details');
                    const summary = cell.querySelector('summary');
                    return {
                        trial,
                        detailsId: details ? details.id : null,
                        summaries: cell.querySelectorAll('summary').length,
                        summaryText: summary ? summary.textContent.trim() : null,
                        summaryVisible: summary
                            ? summary.getBoundingClientRect().width > 0
                                && summary.getBoundingClientRect().height > 0
                            : false,
                    };
                });
        }"""
    )
    assert len(details) == 1, f"{engine} Details cells: {details}"
    details_cell = details[0]
    assert details_cell["trial"] == expected_first_trial, details_cell
    assert details_cell["summaries"] == 1, details_cell
    assert details_cell["summaryText"] == "Details", details_cell
    assert details_cell["summaryVisible"] is True, details_cell
    assert details_cell["detailsId"] == (
        f"cohort-row-{expected_details_name.rsplit(' ', 1)[-1]}"
    ), details_cell
    summary = page.locator('#cohorts tbody tr:first-child td[headers="col-details"] summary')
    expect_locator(summary).to_have_count(1)
    expect_locator(summary).to_be_visible()
    expect_locator(summary).to_have_text("Details")
    expect_locator(summary).to_have_accessible_name(expected_details_name)

    # DOM fallback: the explicit `headers` attribute resolves to the field label
    # on every rendered row, not only the first one.
    associations = table_associations(page)
    assert [header["text"] for header in associations["headers"]] == list(FIELD_LABELS)
    assert associations["rows"] == expected_rows(state)
    for row_index, row_cells in enumerate(associations["rowCells"], start=1):
        assert row_cells == list(FIELD_LABELS), (
            f"{engine} row {row_index} resolved headers: {row_cells}"
        )

    labels = visible_labels(page)
    assert len(labels) == associations["rows"], (
        f"{engine} label rows: expected {associations['rows']}, found {len(labels)}"
    )
    assert_rendered_labels(labels, f"{engine}/{state}", label_paint(page))
    for row_index, row_labels in enumerate(labels, start=1):
        assert tuple(label["visible"] for label in row_labels) == FIELD_LABELS, (
            f"{engine} row {row_index} visible labels: {row_labels}"
        )
        if engine == "chromium":
            # Chromium resolves the empty text alternative; the CSS label is
            # decorative and must not repeat in the accessible name.
            for label in row_labels:
                assert label["alternative"] == "", (row_index, label)

    geometry = row_cell_geometry(page)
    assert len(geometry) == associations["rows"], (
        f"{engine} geometry rows: expected {associations['rows']}, found {len(geometry)}"
    )
    for row_index, row_geometry in enumerate(geometry, start=1):
        assert_cells_inside_row_without_overlap(row_geometry, f"{engine}/{state} row {row_index}")
    print(
        f"TABLE EVIDENCE engine={engine} state={state} "
        f"headers={[node['name'] for node in headers]} "
        f"cells={[node['name'] for node in cells]} rows={associations['rows']} "
        "association=dom-headers-attribute"
    )


# ---------------------------------------------------------------------------
# Chromium desktop, 1440 x 900
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("state", [*DESKTOP_STATES, "503"])
def test_ac2_desktop_light_states(
    open_page: Any, browser: Any, live_server: str, state: str
) -> None:
    """Every light desktop state renders without clipping or horizontal scroll."""
    if state == "503":
        page = unavailable_page(browser, open_page, "light", viewport=DESKTOP_VIEWPORT)
    else:
        page = page_for(browser, open_page, "light", viewport=DESKTOP_VIEWPORT)
    goto(page, f"{live_server}{STATE_PATHS.get(state, '/cohorts')}")
    wait_for_state(page)

    assert_common_state(page, state, 1440)
    report = layout(page)
    assert report["bodyBackground"] == LIGHT_CANVAS
    assert "light" in report["colorScheme"]
    assert page.locator("h1").count() == (0 if state == "503" else 1)


@pytest.mark.parametrize("state", ["default", "503"])
def test_ac8_desktop_dark_states(
    open_page: Any, browser: Any, live_server: str, state: str
) -> None:
    """The dark desktop default and 503 pages follow the dark system scheme."""
    if state == "503":
        page = unavailable_page(browser, open_page, "dark", viewport=DESKTOP_VIEWPORT)
    else:
        page = page_for(browser, open_page, "dark", viewport=DESKTOP_VIEWPORT)
    goto(page, f"{live_server}{STATE_PATHS.get(state, '/cohorts')}")
    wait_for_state(page)

    assert_common_state(page, state, 1440)
    report = layout(page)
    assert report["bodyBackground"] == DARK_CANVAS
    assert "dark" in report["colorScheme"]


def test_ac3_desktop_url_reload_history_and_primary_navigation(
    open_page: Any, browser: Any, live_server: str
) -> None:
    """Direct URLs, reload, Back/Forward and `Cohorts` keep the URL-backed state."""
    page = page_for(browser, open_page, "light", viewport=DESKTOP_VIEWPORT)
    goto(page, f"{live_server}/cohorts?inn=deliberately&page=2")
    wait_for_state(page)
    assert page.url.endswith("/cohorts?inn=deliberately&page=2")
    assert page.locator("#inn").input_value() == "deliberately"
    assert page.locator("#cohorts tbody tr").count() == 10
    assert page.locator('#primary-navigation a[aria-current="page"]').count() == 1

    page.reload(wait_until="load")
    wait_for_state(page)
    assert page.url.endswith("/cohorts?inn=deliberately&page=2")
    assert page.locator("#inn").input_value() == "deliberately"
    assert page.locator("#cohorts tbody tr").count() == 10

    page.select_option("#indication", LONG_INDICATION)
    page.select_option("#route", LONG_ROUTE)
    with page.expect_navigation(wait_until="load"):
        page.click("#filters button")
    wait_for_state(page)
    assert query_params(page) == {
        "inn": "deliberately",
        "indication": LONG_INDICATION,
        "route": LONG_ROUTE,
    }
    assert page.locator("#cohorts tbody tr").count() == 50
    filtered_url = page.url
    assert page.locator("#indication").input_value() == LONG_INDICATION
    assert page.locator("#route").input_value() == LONG_ROUTE

    page.go_back(wait_until="load")
    wait_for_state(page)
    assert page.url.endswith("/cohorts?inn=deliberately&page=2")
    assert page.locator("#inn").input_value() == "deliberately"
    assert page.locator("#cohorts tbody tr").count() == 10

    page.go_forward(wait_until="load")
    wait_for_state(page)
    assert page.url == filtered_url
    assert page.locator("#indication").input_value() == LONG_INDICATION
    assert page.locator("#route").input_value() == LONG_ROUTE

    focus_by_keyboard(page, COHORTS_LINK)
    outline = focus_outline(page, COHORTS_LINK)
    assert outline["focusVisible"] is True
    assert outline["outlineStyle"] != "none" and outline["outlineWidth"] >= 2
    page.keyboard.press("Enter")
    page.wait_for_url(url_pattern("/cohorts"))
    assert page.locator('#primary-navigation a[aria-current="page"]').count() == 1


def test_ac8_desktop_theme_changes_in_place(open_page: Any, browser: Any, live_server: str) -> None:
    """A system scheme change repaints the page without reload, URL or state loss."""
    page = page_for(browser, open_page, "light", viewport=DESKTOP_VIEWPORT)
    goto(page, f"{live_server}/cohorts?inn=deliberately")
    wait_for_state(page)
    page.evaluate("() => { window.__themeProbe = 'kept'; }")
    marker = page.evaluate("() => window.__themeProbe")
    rows = page.locator("#cohorts tbody tr").count()
    url = page.url

    page.emulate_media(color_scheme="dark")
    assert layout(page)["bodyBackground"] == DARK_CANVAS
    assert page.evaluate("() => window.__themeProbe") == marker
    assert page.url == url
    assert page.locator("#cohorts tbody tr").count() == rows
    assert page.locator("#inn").input_value() == "deliberately"

    page.emulate_media(color_scheme="light")
    assert layout(page)["bodyBackground"] == LIGHT_CANVAS
    assert page.evaluate("() => window.__themeProbe") == marker


# ---------------------------------------------------------------------------
# AC6: 360 and 320 CSS px accessibility probes, both schemes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("state", [*DESKTOP_STATES, "503"])
def test_ac6_360_probe_geometry_and_contrast(
    open_page: Any, browser: Any, live_server: str, scheme: str, state: str
) -> None:
    """At 360 CSS px every state stays inside its containers in both schemes."""
    if state == "503":
        page = unavailable_page(browser, open_page, scheme, viewport={"width": 360, "height": 900})
    else:
        page = page_for(browser, open_page, scheme, viewport={"width": 360, "height": 900})
    goto(page, f"{live_server}{STATE_PATHS.get(state, '/cohorts')}")
    wait_for_state(page)

    report = layout(page)
    assert_viewport_metadata(report, 360)
    assert_no_horizontal_scroll(report, f"360/{scheme}/{state}")
    assert report["bodyBackground"] == (DARK_CANVAS if scheme == "dark" else LIGHT_CANVAS)

    if state != "503":
        associations = table_associations(page)
        assert len(associations["headers"]) == 11
        assert [header["text"] for header in associations["headers"]] == list(FIELD_LABELS)
        if associations["rows"]:
            for row_index, row_cells in enumerate(associations["rowCells"], start=1):
                assert row_cells == list(FIELD_LABELS), (
                    f"360/{scheme}/{state} row {row_index} resolved headers: {row_cells}"
                )
            labels = visible_labels(page)
            assert_rendered_labels(labels, f"360/{scheme}/{state}", label_paint(page))
            for row_index, row_labels in enumerate(labels, start=1):
                assert tuple(label["visible"] for label in row_labels) == FIELD_LABELS, (
                    f"360/{scheme}/{state} row {row_index} labels: {row_labels}"
                )
            geometry = row_cell_geometry(page)
            for row_index, row_geometry in enumerate(geometry, start=1):
                assert_cells_inside_row_without_overlap(
                    row_geometry, f"360/{scheme}/{state} row {row_index}"
                )

    samples = colour_audit(page)
    if state != "503":
        assert [s for s in samples if s["colourSource"].startswith("placeholder")], (
            f"360/{scheme}/{state} sampled no placeholder text"
        )
    assert_text_contrast(samples)
    if state != "503":
        assert_control_boundaries(control_boundaries(page))
    assert_control_names(accessible_names(page), state)


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("state", [*DESKTOP_STATES, "503"])
def test_ac6_320_probe_shell_geometry_and_contrast(
    open_page: Any, browser: Any, live_server: str, scheme: str, state: str
) -> None:
    """At 320 CSS px the shell and controls fit; table cells are not a gate."""
    if state == "503":
        page = unavailable_page(browser, open_page, scheme, viewport={"width": 320, "height": 900})
    else:
        page = page_for(browser, open_page, scheme, viewport={"width": 320, "height": 900})
    goto(page, f"{live_server}{STATE_PATHS.get(state, '/cohorts')}")
    wait_for_state(page)

    report = shell_report(page)
    assert report["viewport"] == 320
    assert report["document"] <= report["viewport"], f"320/{scheme}/{state} scrolls horizontally"
    assert report["problems"] == [], f"320/{scheme}/{state}: {report['problems']}"

    samples = colour_audit(page)
    if state != "503":
        assert [s for s in samples if s["colourSource"].startswith("placeholder")], (
            f"320/{scheme}/{state} sampled no placeholder text"
        )
    assert_text_contrast(samples)
    if state != "503":
        assert_control_boundaries(control_boundaries(page))
    assert_control_names(accessible_names(page), state)


def test_ac6_boundary_probe_rejects_a_missing_control_boundary(
    open_page: Any, browser: Any, live_server: str
) -> None:
    """A control without border or fill fails even while the other controls pass."""
    page = page_for(browser, open_page, "light", viewport={"width": 320, "height": 900})
    goto(page, f"{live_server}/cohorts")
    wait_for_state(page)
    assert_control_boundaries(control_boundaries(page))

    # Remove only Indication's border and fill. Every other control keeps a
    # qualifying boundary, so silently dropping the missing one must fail.
    page.add_style_tag(
        content=(
            "#indication { border-color: transparent !important;"
            " background-color: transparent !important; }"
        )
    )
    mutated = control_boundaries(page)
    others = [
        sample
        for sample in mutated
        if sample["selector"] != "#indication" and sample["boundary"] is not None
    ]
    assert others, "expected the other controls to keep their boundary"
    with pytest.raises(AssertionError, match="#indication"):
        assert_control_boundaries(mutated)


FOCUS_STATES = (
    "default",
    "filtered",
    "paginated",
    "empty-page-1",
    "empty-later-page",
    "503",
)

FOCUS_CONTROLS = {
    "default": (
        COHORTS_LINK,
        "#inn",
        "#indication",
        "#route",
        "#filters button",
        '#pagination a[rel="next"]',
        ".doi-link",
    ),
    "filtered": (
        COHORTS_LINK,
        "#inn",
        "#indication",
        "#route",
        "#filters button",
        '#pagination a[rel="next"]',
        ".doi-link",
    ),
    "paginated": (
        COHORTS_LINK,
        "#inn",
        "#indication",
        "#route",
        "#filters button",
        '#pagination a[rel="prev"]',
        ".doi-link",
    ),
    "empty-page-1": (
        COHORTS_LINK,
        "#inn",
        "#indication",
        "#route",
        "#filters button",
        "#reset-filters",
        ".doi-link",
    ),
    "empty-later-page": (
        COHORTS_LINK,
        "#inn",
        "#indication",
        "#route",
        "#filters button",
        "#reset-filters",
        '#pagination a[rel="prev"]',
        ".doi-link",
    ),
    "503": (COHORTS_LINK, ".doi-link"),
}


def assert_focus_visible(page: Any, selectors: tuple[str, ...], label: str) -> None:
    """Assert keyboard focus is visible and each outline reaches 3:1."""
    for selector in selectors:
        focus_by_keyboard(page, selector)
        outline = focus_outline(page, selector)
        assert outline["focusVisible"] is True, f"{label} {selector} has no visible keyboard focus"
        assert outline["outlineStyle"] != "none", f"{label} {selector} has no focus outline"
        assert outline["outlineWidth"] >= 2, f"{label} {selector} outline is too thin"
        indicator = outline["outlineColor"]
        assert indicator not in {"rgba(0, 0, 0, 0)", "transparent"}, f"{label} {selector}"
        assert_outline_contrast(outline, outline["background"], f"{label} {selector}")


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("state", FOCUS_STATES)
def test_ac6_360_visible_focus_and_outline_contrast(
    open_page: Any, browser: Any, live_server: str, scheme: str, state: str
) -> None:
    """Keyboard focus is visible at 360 px on every state, including paging controls."""
    if state == "503":
        page = unavailable_page(browser, open_page, scheme, viewport={"width": 360, "height": 900})
    else:
        page = page_for(browser, open_page, scheme, viewport={"width": 360, "height": 900})
    goto(page, f"{live_server}{STATE_PATHS.get(state, '/cohorts')}")
    wait_for_state(page)
    assert_focus_visible(page, FOCUS_CONTROLS[state], f"360/{scheme}/{state}")


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("state", FOCUS_STATES)
def test_ac6_320_visible_focus_and_outline_contrast(
    open_page: Any, browser: Any, live_server: str, scheme: str, state: str
) -> None:
    """Keyboard focus is visible at 320 px on every state, including paging controls."""
    if state == "503":
        page = unavailable_page(browser, open_page, scheme, viewport={"width": 320, "height": 900})
    else:
        page = page_for(browser, open_page, scheme, viewport={"width": 320, "height": 900})
    goto(page, f"{live_server}{STATE_PATHS.get(state, '/cohorts')}")
    wait_for_state(page)
    assert_focus_visible(page, FOCUS_CONTROLS[state], f"320/{scheme}/{state}")


def _parse_rgba(value: str) -> dict[str, float]:
    """Parse a computed `rgb(...)`/`rgba(...)` colour into channels plus alpha."""
    numbers = value[value.index("(") + 1 : value.index(")")].split(",")
    return {
        "r": float(numbers[0]),
        "g": float(numbers[1]),
        "b": float(numbers[2]),
        "a": float(numbers[3]) if len(numbers) > 3 else 1.0,
    }


def _composite_over(colour: dict[str, float], background: dict[str, float]) -> dict[str, float]:
    """Composite a (possibly translucent) colour over an opaque background."""
    alpha = colour["a"]
    return {
        channel: colour[channel] * alpha + background[channel] * (1.0 - alpha)
        for channel in ("r", "g", "b")
    }


def assert_outline_contrast(outline: dict[str, Any], background: str, label: str) -> float:
    """Assert the focus outline reaches 3:1 over the painted background.

    The computed `outline-color` may be translucent; its alpha is composited
    over the measured adjacent paint before the contrast is calculated, so a
    near-transparent outline cannot be reported as high contrast.
    """
    foreground = _parse_rgba(outline["outlineColor"])
    adjacent = _parse_rgba(background)
    painted = _composite_over(foreground, adjacent)
    ratio = contrast_ratio(painted, adjacent)
    assert ratio + 0.01 >= 3.0, (
        f"{label} focus outline {outline['outlineColor']} composited over {background} "
        f"is {ratio:.2f}:1"
    )
    return ratio


def _skip_link_reveal(page: Any) -> dict[str, Any]:
    """Return the focused skip link's revealed bounds and the painted shell behind it.

    The link floats over the header, so its 3 px offset outline sits on the
    header's `--shell` paint, not on the body canvas that `focus_outline`'s
    ancestor walk would report. Sampling `elementsFromPoint` just outside the
    outline reads the actually painted background instead of a token.
    """
    return page.locator("#skip-link").evaluate(
        """(element) => {
            const rect = element.getBoundingClientRect();
            const style = getComputedStyle(element);
            const parse = (value) => {
                const match = value.match(/rgba?\\(([^)]+)\\)/);
                if (!match) return null;
                const parts = match[1].split(',').map((part) => parseFloat(part.trim()));
                return {r: parts[0], g: parts[1], b: parts[2],
                        a: parts.length > 3 ? parts[3] : 1};
            };
            const offset = parseFloat(style.outlineOffset) || 0;
            const x = rect.left + rect.width / 2;
            const y = Math.max(0, rect.top - offset - 3);
            let background = null;
            for (const node of document.elementsFromPoint(x, y)) {
                if (node === element || element.contains(node)) continue;
                const colour = parse(getComputedStyle(node).backgroundColor);
                if (colour && colour.a >= 0.99) {
                    background = `rgb(${colour.r}, ${colour.g}, ${colour.b})`;
                    break;
                }
            }
            return {
                top: rect.top,
                left: rect.left,
                right: rect.right,
                bottom: rect.bottom,
                width: rect.width,
                height: rect.height,
                viewportWidth: window.innerWidth,
                viewportHeight: window.innerHeight,
                background,
            };
        }"""
    )


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [320, 360])
def test_ac6_skip_link_is_the_first_tab_stop(
    open_page: Any, browser: Any, live_server: str, scheme: str, width: int
) -> None:
    """The skip link is the first Tab stop, revealed, named and outlined at 320/360."""
    page = page_for(browser, open_page, scheme, viewport={"width": width, "height": 900})
    goto(page, f"{live_server}/cohorts")
    wait_for_state(page)

    # Before focus the link is parked above the viewport, so a revealed box
    # after Tab proves the focus style moved it into view.
    before = page.locator("#skip-link").bounding_box()
    assert before is not None, "the skip link is not rendered"
    assert before["y"] < 0, f"{width}/{scheme}: skip link was already in view: {before}"

    page.keyboard.press("Tab")
    focused = page.evaluate("() => document.activeElement && document.activeElement.id")
    assert focused == "skip-link", f"{width}/{scheme}: first Tab stop was {focused!r}"

    node = aria_node(page, "#skip-link")
    assert node == {"role": "link", "name": "Skip to main content"}, node

    reveal = _skip_link_reveal(page)
    assert reveal["width"] > 0 and reveal["height"] >= 44, reveal
    assert reveal["top"] >= 0 and reveal["left"] >= 0, reveal
    assert reveal["right"] <= reveal["viewportWidth"] + 0.5, reveal
    assert reveal["bottom"] <= reveal["viewportHeight"] + 0.5, reveal

    outline = focus_outline(page, "#skip-link")
    assert outline["focusVisible"] is True, f"{width}/{scheme}: skip link focus is not visible"
    assert outline["outlineStyle"] != "none", outline
    assert outline["outlineWidth"] >= 2, outline
    assert outline["outlineColor"] not in {"rgba(0, 0, 0, 0)", "transparent"}, outline
    assert reveal["background"] is not None, f"{width}/{scheme}: no painted shell behind link"
    ratio = assert_outline_contrast(outline, reveal["background"], f"{width}/{scheme} skip link")
    print(
        f"SKIP LINK EVIDENCE {width}/{scheme} bounds={reveal['width']:.0f}x{reveal['height']:.0f} "
        f"shell={reveal['background']} outline={outline['outlineColor']} ratio={ratio:.2f}"
    )


def test_ac6_low_alpha_focus_outline_negative_control(
    open_page: Any, browser: Any, live_server: str
) -> None:
    """A low-alpha outline that composites to about 1.1:1 must fail the shared check."""
    page = page_for(browser, open_page, "light", viewport={"width": 320, "height": 900})
    goto(page, f"{live_server}/cohorts")
    wait_for_state(page)
    page.keyboard.press("Tab")
    focused = page.evaluate("() => document.activeElement && document.activeElement.id")
    assert focused == "skip-link", f"first Tab stop was {focused!r}"

    reveal = _skip_link_reveal(page)
    outline = focus_outline(page, "#skip-link")
    # Passing control: the real focus outline still reaches 3:1 composited.
    assert_outline_contrast(outline, reveal["background"], "normal focus")

    page.add_style_tag(
        content="#skip-link { outline-color: rgba(194, 226, 255, 0.05) !important; }"
    )
    mutated = focus_outline(page, "#skip-link")
    colour = _parse_rgba(mutated["outlineColor"])
    assert colour["a"] < 0.2, f"the low-alpha style did not apply: {mutated}"
    with pytest.raises(AssertionError, match="low-alpha outline"):
        assert_outline_contrast(mutated, reveal["background"], "low-alpha outline")


# ---------------------------------------------------------------------------
# Phone matrix: named `Pixel 7` (Chromium) and `iPhone 13` (WebKit) profiles
# ---------------------------------------------------------------------------

#: Spec 003 profile table: Pixel runs the full list in light, iPhone in dark,
#: and each profile additionally renders its other-scheme default and 503.
PROFILE_STATES = {
    "chromium": [("light", state) for state in [*STATE_PATHS, "503"]]
    + [("dark", "default"), ("dark", "503")],
    "webkit": [("dark", state) for state in [*STATE_PATHS, "503"]]
    + [("light", "default"), ("light", "503")],
}
PROFILE_CASES = [
    (engine, scheme, state) for engine, cases in PROFILE_STATES.items() for scheme, state in cases
]


@pytest.mark.parametrize(("engine", "scheme", "state"), PROFILE_CASES)
def test_ac2_ac8_phone_profile_matrix(
    request: Any, open_page: Any, live_server: str, engine: str, scheme: str, state: str
) -> None:
    """Each named phone profile renders its assigned state and scheme at 390 px."""
    engine_browser = engine_fixture(request, engine)
    playwright = request.getfixturevalue("playwright_session")
    page = phone_page_for(
        engine_browser, playwright, open_page, engine, scheme, unavailable=state == "503"
    )
    goto(page, f"{live_server}{STATE_PATHS.get(state, '/cohorts')}")
    wait_for_state(page)
    label = f"{engine}/{PROFILE_DEVICES[engine]}/{scheme}/{state}"

    report = profile_report(page, engine, engine_browser.version, scheme)
    assert report["width"] == PHONE_VIEWPORT["width"], report
    assert report["mediaScheme"] == scheme, report
    assert scheme in report["cssColorScheme"], report
    assert PROFILE_UA_MARKERS[engine] in report["userAgent"], report

    # WebKitGTK reports `navigator.maxTouchPoints == 0` even when Playwright's
    # touch emulation is active, so assert the delivered touch surface instead:
    # the page must receive the touchstart of a synthesized tap.
    touch = page.evaluate(
        """() => {
            window.__touchProbe = 0;
            window.addEventListener(
                'touchstart',
                () => { window.__touchProbe += 1; },
                {once: true, passive: true},
            );
            return {
                maxTouchPoints: navigator.maxTouchPoints,
                touchstartEvent: 'ontouchstart' in window,
            };
        }"""
    )
    assert touch["touchstartEvent"] or touch["maxTouchPoints"] >= 1, touch
    page.touchscreen.tap(1, 1)
    assert page.evaluate("() => window.__touchProbe") == 1, "the phone profile received no touch"

    assert_common_state(page, state, 390)
    background = layout(page)["bodyBackground"]
    assert background == (DARK_CANVAS if scheme == "dark" else LIGHT_CANVAS)

    if state != "503" and expected_rows(state):
        assert_profile_table(page, engine, state)

    assert_text_contrast(colour_audit(page))
    assert_control_names(accessible_names(page), state)

    # Reload, not only the initial render, must keep the profile appearance,
    # the native colour scheme and the URL-backed state (AC8).
    page.reload(wait_until="load")
    wait_for_state(page)
    reloaded = layout(page)
    assert reloaded["viewport"] == PHONE_VIEWPORT["width"], label
    assert reloaded["bodyBackground"] == background, label
    assert scheme in reloaded["colorScheme"], label
    assert (
        page.evaluate(
            "() => window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'"
        )
        == scheme
    ), label
    if state != "503":
        assert page.locator("#cohorts tbody tr").count() == expected_rows(state), label
    print(f"RELOAD EVIDENCE {label} width={reloaded['viewport']} scheme={scheme}")


# ---------------------------------------------------------------------------
# AC3/AC4/AC5 phone behaviour on both named profiles
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_ac3_ac4_phone_interactions(
    request: Any, open_page: Any, live_server: str, engine: str
) -> None:
    """Filter, paging, direct URL/reload, Back/Forward and touch reset work."""
    engine_browser = engine_fixture(request, engine)
    playwright = request.getfixturevalue("playwright_session")
    page = phone_page_for(engine_browser, playwright, open_page, engine, PHONE_SCHEMES[engine])
    goto(page, f"{live_server}/cohorts")
    wait_for_state(page)

    page.fill("#inn", "deliberately")
    page.select_option("#indication", LONG_INDICATION)
    page.select_option("#route", LONG_ROUTE)
    with page.expect_navigation(wait_until="load"):
        page.tap("#filters button")
    wait_for_state(page)
    assert query_params(page) == {
        "inn": "deliberately",
        "indication": LONG_INDICATION,
        "route": LONG_ROUTE,
    }
    assert page.locator("#cohorts tbody tr").count() == 50

    with page.expect_navigation(wait_until="load"):
        page.tap("#pagination a")
    wait_for_state(page)
    assert query_params(page)["page"] == "2"
    assert page.locator("#cohorts tbody tr").count() == 10

    page.reload(wait_until="load")
    wait_for_state(page)
    assert query_params(page) == {
        "inn": "deliberately",
        "indication": LONG_INDICATION,
        "route": LONG_ROUTE,
        "page": "2",
    }
    assert page.locator("#inn").input_value() == "deliberately"

    previous = page.locator('#pagination a[rel="prev"]')
    assert previous.inner_text().strip() == "Previous"
    with page.expect_navigation(wait_until="load"):
        previous.tap(position={"x": 3, "y": 3})
    wait_for_state(page)
    assert urlsplit(page.url).path == "/cohorts"
    assert query_params(page) == {
        "inn": "deliberately",
        "indication": LONG_INDICATION,
        "route": LONG_ROUTE,
        "page": "1",
    }
    assert page.locator("#cohorts tbody tr").count() == 50

    page.go_back(wait_until="load")
    wait_for_state(page)
    assert query_params(page)["page"] == "2"
    page.go_forward(wait_until="load")
    wait_for_state(page)
    assert query_params(page)["page"] == "1"

    goto(page, f"{live_server}/cohorts?inn=doesnotexist")
    wait_for_state(page)
    page.locator("#reset-filters").tap(position={"x": 3, "y": 3})
    page.wait_for_url(url_pattern("/cohorts"))
    assert query_params(page) == {}
    assert page.locator("#cohorts tbody tr").count() == 50


def measure_controls(page: Any, selectors: tuple[str, ...]) -> dict[str, dict[str, float]]:
    """Assert each selector renders at least 44 x 44 and return its box."""
    boxes = {}
    for selector in selectors:
        locator = page.locator(selector).first
        assert locator.count() == 1, f"{selector} is not rendered exactly once"
        box = locator.bounding_box()
        assert box is not None, f"{selector} is not rendered"
        assert box["width"] >= 44 and box["height"] >= 44, f"{selector} is {box}"
        boxes[selector] = box
    return boxes


def assert_boxes_do_not_overlap(boxes: dict[str, dict[str, float]]) -> None:
    """Assert no two measured control areas intersect."""
    selectors = list(boxes)
    for index, first in enumerate(selectors):
        for second in selectors[index + 1 :]:
            a, b = boxes[first], boxes[second]
            overlap = (
                a["x"] < b["x"] + b["width"] - 0.5
                and b["x"] < a["x"] + a["width"] - 0.5
                and a["y"] < b["y"] + b["height"] - 0.5
                and b["y"] < a["y"] + a["height"] - 0.5
            )
            assert not overlap, f"{first} overlaps {second}"


def assert_previous_navigation(page: Any, expected_query: dict[str, str]) -> None:
    """Assert a Previous tap reached the cohort root with the full expected query.

    Asserting only a `page=` suffix lets a link that silently drops the active
    filters pass. This checks the path and the complete query after the tap, so
    a dropped `inn` (or any other changed parameter) fails the test.
    """
    assert urlsplit(page.url).path == "/cohorts", f"Previous left the root path: {page.url}"
    assert query_params(page) == expected_query, (
        f"Previous dropped or changed the URL state: {page.url}"
    )


def assert_edge_activation(page: Any, selector: str, mode: str) -> None:
    """Tap one control at its 3 x 3 corner and assert the observable result."""
    corner = {"x": 3, "y": 3}
    if mode == "focus":
        page.locator(selector).first.tap(position=corner)
        field = selector.lstrip("#")
        assert (
            page.evaluate("() => document.activeElement && document.activeElement.id") == field
        ), f"{selector} did not take focus from its corner"
        return
    if mode == "submit":
        page.fill("#inn", "deliberately")
        with page.expect_navigation(wait_until="load"):
            page.locator(selector).first.tap(position=corner)
        wait_for_state(page)
        assert query_params(page) == {"inn": "deliberately", "indication": "", "route": ""}
        assert page.locator("#cohorts tbody tr").count() == 50
        return
    if mode in {"next", "next-default"}:
        with page.expect_navigation(wait_until="load"):
            page.locator(selector).first.tap(position=corner)
        wait_for_state(page)
        if mode == "next-default":
            # A default page carries no filter, so Next must go to `/` with
            # exactly `page=2` and render the page-2 rows, not page 1.
            assert urlsplit(page.url).path == "/cohorts", f"Next left the root path: {page.url}"
            assert query_params(page) == {"page": "2"}, (
                f"default Next invented filter state: {page.url}"
            )
            rows = page.locator("#cohorts tbody tr")
            assert rows.count() == 10, f"default Next rendered {rows.count()} rows"
            first = rows.first.locator("td").first.inner_text().strip()
            last = rows.last.locator("td").first.inner_text().strip()
            assert first == "CT0050", f"default Next rendered {first!r} as first page-2 row"
            assert last == "CT0059", f"default Next rendered {last!r} as last page-2 row"
        else:
            page.wait_for_url(re.compile(r"/cohorts\?inn=deliberately&page=2$"))
            wait_for_state(page)
            assert page.locator("#cohorts tbody tr").count() == 10
        return
    if mode in {"previous", "previous-later"}:
        with page.expect_navigation(wait_until="load"):
            page.locator(selector).first.tap(position=corner)
        wait_for_state(page)
        expected_page = "1" if mode == "previous" else "4"
        assert_previous_navigation(page, {"inn": "deliberately", "page": expected_page})
        expected_rows = 50 if mode == "previous" else 0
        assert page.locator("#cohorts tbody tr").count() == expected_rows
        if mode == "previous-later":
            assert page.locator("#empty").is_visible()
            assert page.locator(RESET).is_visible()
        return
    if mode == "reset":
        with page.expect_navigation(wait_until="load"):
            page.locator(selector).first.tap(position=corner)
        page.wait_for_url(url_pattern("/cohorts"))
        wait_for_state(page)
        assert page.locator("#cohorts tbody tr").count() == 50
        return
    if mode == "doi":
        # AC19: the source link opens a new tab, so the activation lands in a
        # popup. The context route keeps that popup offline, exactly like the
        # existing overview source-link tests.
        page.context.route(
            "https://doi.org/**",
            lambda route: route.fulfill(
                status=200, content_type="text/html", body="<title>DOI</title>"
            ),
        )
        with page.expect_popup() as popup_info:
            page.locator(selector).first.tap(position=corner)
        popup = popup_info.value
        popup.wait_for_url(f"https://doi.org/{DOI_TEXT}")
        assert popup.url == f"https://doi.org/{DOI_TEXT}"
        return

    # Navigation link: a new document must load the bare cohort root. A marker
    # set on the old document must be gone, which proves a navigation and not
    # only a re-render of the same 503 page.
    page.evaluate("() => { window.__edgeProbe = 'before'; }")
    with page.expect_navigation(wait_until="load"):
        page.locator(selector).first.tap(position=corner)
    page.wait_for_url(url_pattern("/cohorts"))
    assert query_params(page) == {}, f"the navigation link changed the URL state: {page.url}"
    assert page.evaluate("() => window.__edgeProbe") is None, (
        "the navigation link did not load a new document"
    )
    if mode == "navigation-503":
        assert page_is_503(page)


@pytest.mark.parametrize(("engine", "scheme", "state"), PROFILE_CASES)
def test_ac5_phone_hit_areas_per_state(
    request: Any, open_page: Any, live_server: str, engine: str, scheme: str, state: str
) -> None:
    """All controls of one assigned 390 px state/scheme reach 44 x 44 and do not overlap."""
    engine_browser = engine_fixture(request, engine)
    playwright = request.getfixturevalue("playwright_session")
    page = phone_page_for(
        engine_browser,
        playwright,
        open_page,
        engine,
        scheme,
        unavailable=state == "503",
    )
    goto(page, f"{live_server}{STATE_PATHS.get(state, '/cohorts')}")
    wait_for_state(page)
    boxes = measure_controls(page, PHONE_STATE_CONTROLS[state])
    assert_boxes_do_not_overlap(boxes)
    measured = " ".join(
        f"{selector}={box['width']:.0f}x{box['height']:.0f}" for selector, box in boxes.items()
    )
    print(f"AC5 hit areas engine={engine} scheme={scheme} state={state} {measured}")


#: The alternate scheme each profile renders its default and 503 state in.
ALT_SCHEMES = {"chromium": "dark", "webkit": "light"}


def _edge_matrix() -> list[tuple[str, str, str, str, str]]:
    """Return every assigned profile/scheme/state edge action.

    Each profile runs its full edge list in its primary scheme; the alternate
    default and 503 states get the same distinct edge actions, because those
    states are part of the assigned profile matrix too.
    """
    matrix = []
    for engine, primary in PHONE_SCHEMES.items():
        for state, selector, mode in EDGE_CASES:
            matrix.append((engine, primary, state, selector, mode))
        for state, selector, mode in EDGE_CASES:
            if state in {"default", "503"}:
                matrix.append((engine, ALT_SCHEMES[engine], state, selector, mode))
    return matrix


EDGE_MATRIX = _edge_matrix()
EDGE_MATRIX_IDS = [
    f"{engine}-{scheme}-{_edge_case_id((state, selector, mode))}"
    for engine, scheme, state, selector, mode in EDGE_MATRIX
]


@pytest.mark.parametrize(
    ("engine", "scheme", "state", "selector", "mode"), EDGE_MATRIX, ids=EDGE_MATRIX_IDS
)
def test_ac5_phone_edge_activation(  # noqa: PLR0913
    request: Any,
    open_page: Any,
    live_server: str,
    engine: str,
    scheme: str,
    state: str,
    selector: str,
    mode: str,
) -> None:
    """Every control activates from its 3 x 3 corner with an observable result."""
    engine_browser = engine_fixture(request, engine)
    playwright = request.getfixturevalue("playwright_session")
    page = phone_page_for(
        engine_browser,
        playwright,
        open_page,
        engine,
        scheme,
        unavailable=state == "503",
    )
    path = "/cohorts?inn=deliberately" if state == "503" else STATE_PATHS[state]
    goto(page, f"{live_server}{path}")
    wait_for_state(page)
    assert_edge_activation(page, selector, mode)


def test_ac4_previous_dropped_filter_negative_control(
    request: Any, open_page: Any, live_server: str
) -> None:
    """A Previous link that silently drops the active INN must fail the post-tap assertion."""
    engine_browser = request.getfixturevalue("browser")
    playwright = request.getfixturevalue("playwright_session")
    page = phone_page_for(engine_browser, playwright, open_page, "chromium", "light")
    goto(page, f"{live_server}/cohorts?inn=deliberately&page=5")
    wait_for_state(page)

    # The unmodified link carries the full expected state.
    href = page.locator(PREVIOUS).get_attribute("href")
    assert href is not None and "inn=deliberately" in href and "page=4" in href

    # Break only the link's filter retention, exactly as the review probe did.
    page.locator(PREVIOUS).evaluate("(link) => link.setAttribute('href', '/cohorts?page=4')")
    with page.expect_navigation(wait_until="load"):
        page.locator(PREVIOUS).first.tap(position={"x": 3, "y": 3})
    wait_for_state(page)
    assert query_params(page) == {"page": "4"}
    with pytest.raises(AssertionError, match="URL state"):
        assert_previous_navigation(page, {"inn": "deliberately", "page": "4"})


def test_ac5_hit_area_probe_rejects_a_narrow_dark_503_target(
    request: Any, open_page: Any, live_server: str
) -> None:
    """A 24 px tall dark 503 DOI target must fail AC5 while the other controls pass."""
    engine_browser = request.getfixturevalue("browser")
    playwright = request.getfixturevalue("playwright_session")
    page = phone_page_for(
        engine_browser, playwright, open_page, "chromium", "dark", unavailable=True
    )
    goto(page, f"{live_server}/cohorts")
    wait_for_state(page)
    measure_controls(page, PHONE_STATE_CONTROLS["503"])

    page.add_style_tag(content=".doi-link { min-height: 0 !important; height: 24px !important; }")
    mutated = page.locator(DOI).first.bounding_box()
    assert mutated is not None and mutated["height"] < 44, mutated
    for selector in PHONE_STATE_CONTROLS["503"]:
        if selector == DOI:
            continue
        box = page.locator(selector).first.bounding_box()
        assert box is not None and box["width"] >= 44 and box["height"] >= 44, (
            f"{selector} was mutated too: {box}"
        )
    with pytest.raises(AssertionError, match=re.escape(DOI)):
        measure_controls(page, PHONE_STATE_CONTROLS["503"])


def test_ac2_row_geometry_probe_rejects_a_second_row_overlap(
    request: Any, open_page: Any, live_server: str
) -> None:
    """A Route cell that overlaps within row 2 must fail, while row 1 still passes."""
    engine_browser = request.getfixturevalue("browser")
    playwright = request.getfixturevalue("playwright_session")
    page = phone_page_for(engine_browser, playwright, open_page, "chromium", "light")
    goto(page, f"{live_server}/cohorts")
    wait_for_state(page)

    geometry = row_cell_geometry(page)
    assert len(geometry) >= 2, f"expected multiple rows, found {len(geometry)}"
    assert_cells_inside_row_without_overlap(geometry[0], "row 1")

    page.add_style_tag(
        content=(
            "#cohorts tbody tr:nth-child(even) td:nth-child(4) { transform: translateY(-12px); }"
        )
    )
    mutated = row_cell_geometry(page)
    assert_cells_inside_row_without_overlap(mutated[0], "row 1")
    with pytest.raises(AssertionError, match="row 2"):
        assert_cells_inside_row_without_overlap(mutated[1], "row 2")


def test_ac2_label_probe_rejects_a_hidden_second_row_label(
    request: Any, open_page: Any, live_server: str
) -> None:
    """A second-row generated label that is not painted must fail while row 1 passes."""
    engine_browser = request.getfixturevalue("browser")
    playwright = request.getfixturevalue("playwright_session")
    page = phone_page_for(engine_browser, playwright, open_page, "chromium", "light")
    goto(page, f"{live_server}/cohorts")
    wait_for_state(page)

    labels = visible_labels(page)
    assert len(labels) >= 2, f"expected multiple rows, found {len(labels)}"
    assert_rendered_labels(labels, "before mutation", label_paint(page))
    assert all(cell["rendered"] for cell in labels[0]), labels[0]

    # Hide only the second row's generated labels. `visibility: hidden` keeps
    # the box and the computed content, so a content-only probe would pass.
    page.add_style_tag(
        content="#cohorts tbody tr:nth-child(2) td::before { visibility: hidden !important; }"
    )
    mutated = visible_labels(page)
    assert_rendered_labels(mutated[:1], "row 1", label_paint(page)[:1])
    assert all(cell["rendered"] is False for cell in mutated[1]), (
        f"hidden row 2 labels still measured as rendered: {mutated[1]}"
    )
    with pytest.raises(AssertionError, match="row 2"):
        assert_rendered_labels(mutated, "labels")


def test_ac2_label_probe_rejects_a_clipped_second_row_label(
    request: Any, open_page: Any, live_server: str
) -> None:
    """A fully clipped second-row label must fail while row 1 stays painted."""
    engine_browser = request.getfixturevalue("browser")
    playwright = request.getfixturevalue("playwright_session")
    page = phone_page_for(engine_browser, playwright, open_page, "chromium", "light")
    goto(page, f"{live_server}/cohorts")
    wait_for_state(page)

    labels = visible_labels(page)
    painted = label_paint(page)
    assert len(labels) >= 2, f"expected multiple rows, found {len(labels)}"
    assert_rendered_labels(labels, "before mutation", painted)

    # `clip-path: inset(50%)` fully clips the label but keeps its box and
    # height contribution, so the computed-content and height-delta probes
    # still report it as rendered. Only the paint probe sees the clipping.
    page.add_style_tag(
        content="#cohorts tbody tr:nth-child(2) td::before { clip-path: inset(50%) !important; }"
    )
    clipped_labels = visible_labels(page)
    clipped_paint = label_paint(page)
    assert all(cell["rendered"] for cell in clipped_labels[1]), (
        f"this repaint regression only matters when the layout probe still passes: "
        f"{clipped_labels[1]}"
    )
    assert all(clipped_paint[0]), f"row 1 stopped painting its labels: {clipped_labels[0]}"
    assert not any(clipped_paint[1]), (
        f"fully clipped row 2 labels still measured as painted: {clipped_labels[1]}"
    )
    assert_rendered_labels(clipped_labels[:1], "row 1", clipped_paint[:1])
    with pytest.raises(AssertionError, match="row 2"):
        assert_rendered_labels(clipped_labels, "labels", clipped_paint)


def test_ac2_label_paint_probe_rejects_a_single_clipped_field(
    request: Any, open_page: Any, live_server: str
) -> None:
    """Clipping exactly one field label must fail that field while six siblings pass."""
    engine_browser = request.getfixturevalue("browser")
    playwright = request.getfixturevalue("playwright_session")
    page = phone_page_for(engine_browser, playwright, open_page, "chromium", "light")
    goto(page, f"{live_server}{STATE_PATHS['paginated']}")
    wait_for_state(page)

    labels = visible_labels(page)
    painted = label_paint(page)
    assert len(labels) >= 2, f"expected multiple rows, found {len(labels)}"
    assert_rendered_labels(labels, "before mutation", painted)

    # Clip only the first field's generated label in row 2. Six painted
    # siblings in the same row must not mask the missing seventh field.
    page.add_style_tag(
        content=(
            "#cohorts tbody tr:nth-child(2) td:nth-child(1)::before "
            "{ clip-path: inset(50%) !important; }"
        )
    )
    clipped_labels = visible_labels(page)
    clipped_paint = label_paint(page)
    assert all(cell["rendered"] for cell in clipped_labels[1]), (
        f"this paint regression only matters when the layout probe still passes: "
        f"{clipped_labels[1]}"
    )
    assert all(clipped_paint[0]), f"row 1 stopped painting its labels: {clipped_labels[0]}"
    assert clipped_paint[1][0] is False, (
        f"the clipped row 2 field label still measured as painted: {clipped_labels[1][0]}"
    )
    assert all(clipped_paint[1][1:]), (
        f"clipping one field changed its six painted siblings: {clipped_labels[1]}"
    )
    assert_rendered_labels(clipped_labels[:1], "row 1", clipped_paint[:1])
    with pytest.raises(AssertionError, match="row 2 column 1"):
        assert_rendered_labels(clipped_labels, "labels", clipped_paint)


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_ac8_phone_theme_changes_in_place(
    request: Any, open_page: Any, live_server: str, engine: str
) -> None:
    """The phone page repaints on a scheme change and keeps its table and URL."""
    engine_browser = engine_fixture(request, engine)
    playwright = request.getfixturevalue("playwright_session")
    page = phone_page_for(engine_browser, playwright, open_page, engine, PHONE_SCHEMES[engine])
    goto(page, f"{live_server}/cohorts?inn=deliberately")
    wait_for_state(page)
    page.evaluate("() => { window.__themeProbe = 'kept'; }")
    rows = page.locator("#cohorts tbody tr").count()
    start = PHONE_SCHEMES[engine]
    other = "dark" if start == "light" else "light"

    page.emulate_media(color_scheme=other)
    assert layout(page)["bodyBackground"] == (DARK_CANVAS if other == "dark" else LIGHT_CANVAS)
    assert page.evaluate("() => window.__themeProbe") == "kept"
    assert page.url.endswith("/cohorts?inn=deliberately")
    assert page.locator("#cohorts tbody tr").count() == rows
    assert page.locator("#inn").input_value() == "deliberately"

    page.emulate_media(color_scheme=start)
    assert layout(page)["bodyBackground"] == (DARK_CANVAS if start == "dark" else LIGHT_CANVAS)


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_ac4_phone_filter_names_labels_and_placeholders(
    request: Any, open_page: Any, live_server: str, engine: str
) -> None:
    """The three filters keep their names, labels and neutral placeholders."""
    engine_browser = engine_fixture(request, engine)
    playwright = request.getfixturevalue("playwright_session")
    page = phone_page_for(engine_browser, playwright, open_page, engine, PHONE_SCHEMES[engine])
    goto(page, f"{live_server}/cohorts")
    wait_for_state(page)

    for field, label in (
        ("inn", "Active substance"),
        ("indication", "Indication category"),
        ("route", "Route"),
    ):
        assert page.locator(f'label[for="{field}"]').inner_text().strip() == label
        locator = page.locator(f"#{field}")
        assert locator.get_attribute("name") == field
    # Only the permissive INN text input keeps a placeholder.
    inn = page.locator("#inn")
    assert inn.get_attribute("placeholder") == "All substances"
    assert inn.get_attribute("list") == "substances"
    # The two native selects carry exact selected neutral options instead.
    for field, neutral in (("indication", "All categories"), ("route", "All routes")):
        select = page.locator(f"#{field}")
        assert select.evaluate("(node) => node.tagName") == "SELECT"
        assert select.input_value() == ""
        assert select.locator("option:checked").inner_text().strip() == neutral


#: The exact outbound destinations of the 18 numbered Home references, in order.
HOME_NEW_TAB_URLS = (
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
)


def test_ac19_new_tab_cue_is_visible_and_named_on_shell_pages(
    phone_page: Any,
    open_page: Any,
    browser: Any,
    playwright_session: Any,
    live_server: str,
    loopback_guard: Any,
) -> None:
    """AC19: shared footer, Home references and Methods anchors paint an icon and are named."""
    for path in ("/", "/cohorts", "/about/methods"):
        goto(phone_page, f"{live_server}{path}")
        if path == "/cohorts":
            wait_for_state(phone_page)
        elif path == "/":
            phone_page.wait_for_selector("#home-bibliography")
        else:
            phone_page.wait_for_selector("#bibliography")
        anchors = phone_page.locator("a[target='_blank']")
        assert anchors.count() >= 1, path
        if path == "/":
            references = phone_page.locator("#home-bibliography a[target='_blank']")
            assert references.count() == 18, path
            assert [references.nth(index).get_attribute("href") for index in range(18)] == list(
                HOME_NEW_TAB_URLS
            ), path
            # Eighteen numbered references plus the shared footer DOI link.
            assert anchors.count() == 19, path
        for index in range(anchors.count()):
            anchor = anchors.nth(index)
            href = anchor.get_attribute("href")
            assert href is not None and urlsplit(href).scheme in ("http", "https"), (path, index)
            assert anchor.get_attribute("target") == "_blank", (path, index)
            assert anchor.get_attribute("rel") == "noopener noreferrer", (path, index)
            icon = anchor.locator("svg.new-tab-icon")
            assert icon.count() == 1, (path, index)
            assert icon.is_visible(), (path, index)
            assert icon.get_attribute("aria-hidden") == "true", (path, index)
            assert icon.get_attribute("focusable") == "false", (path, index)
            hidden = anchor.locator(".methods-new-tab")
            assert hidden.count() == 1, (path, index)
            box = hidden.bounding_box()
            assert box is not None and box["width"] <= 1 and box["height"] <= 1, (path, index, box)
            text = " ".join(anchor.inner_text().split())
            assert text.endswith("(opens in a new tab)"), (path, index, text)
            assert text != "(opens in a new tab)", (path, index, text)
            snapshot = anchor.aria_snapshot()
            assert "opens in a new tab" in snapshot, (path, index, snapshot)
            assert text.removesuffix("(opens in a new tab)").strip() in snapshot, (
                path,
                index,
                snapshot,
            )
            node = aria_node(phone_page, "a[target='_blank']", index)
            assert node is not None, (path, index)
            assert node["role"] == "link", (path, index, node)
            assert node["name"].endswith("(opens in a new tab)"), (path, index, node)
            assert node["name"] != "(opens in a new tab)", (path, index, node)
        assert_no_horizontal_scroll(layout(phone_page), f"{path} new-tab cue")
    assert loopback_guard.blocked == []

    # Stub the first bibliography destination and prove the anchor still opens
    # its new tab without escaping the controlled network.
    goto(phone_page, f"{live_server}/about/methods")
    phone_page.wait_for_selector("#bibliography")
    first = phone_page.locator("#bibliography a[target='_blank']").first
    first.scroll_into_view_if_needed()
    destination = first.get_attribute("href")
    assert destination is not None
    parts = urlsplit(destination)
    phone_page.context.route(
        f"{parts.scheme}://{parts.netloc}/**",
        lambda route: route.fulfill(
            status=200, content_type="text/html", body="<title>Stubbed source</title>"
        ),
    )
    with phone_page.context.expect_page() as popup_info:
        first.tap()
    popup = popup_info.value
    popup.wait_for_load_state()
    assert popup.url == destination
    popup.close()
    assert loopback_guard.blocked == []

    # The same controlled activation on Home: a numbered reference opens its
    # exact destination in a new tab without escaping the local stub.
    goto(phone_page, f"{live_server}/")
    phone_page.wait_for_selector("#home-bibliography")
    home_first = phone_page.locator("#home-bibliography a[target='_blank']").first
    home_first.scroll_into_view_if_needed()
    home_destination = home_first.get_attribute("href")
    assert home_destination == HOME_NEW_TAB_URLS[0]
    home_parts = urlsplit(home_destination)
    phone_page.context.route(
        f"{home_parts.scheme}://{home_parts.netloc}/**",
        lambda route: route.fulfill(
            status=200, content_type="text/html", body="<title>Stubbed source</title>"
        ),
    )
    with phone_page.context.expect_page() as home_popup_info:
        home_first.tap()
    home_popup = home_popup_info.value
    home_popup.wait_for_load_state()
    assert home_popup.url == home_destination
    home_popup.close()
    assert loopback_guard.blocked == []

    # The 503 shell renders the same shared footer cue and computed name.
    page = phone_page_for(browser, playwright_session, open_page, "chromium", unavailable=True)
    goto(page, f"{live_server}/cohorts")
    page.wait_for_selector("#unavailable")
    assert page.locator(".doi-link svg.new-tab-icon").count() == 1
    assert page.locator(".doi-link svg.new-tab-icon").is_visible()
    assert page.locator(".doi-link").get_attribute("target") == "_blank"
    assert page.locator(".doi-link").get_attribute("rel") == "noopener noreferrer"
    node = aria_node(page, ".doi-link")
    assert node is not None and node["name"].endswith("(opens in a new tab)")
    assert page.locator(".doi-link .methods-new-tab").count() == 1
    page.context.close()


# --- AC20: every external Methods anchor opens in a new tab ------------------

#: The unchanged literal destination of both `Project notes` evidence links.
METHODS_NOTES_HREF = (
    "https://github.com/schinto/immunogenicity-explorer/blob/"
    "79785be59b2b8f15c2b540ee0ea4faa43c2ac1a2/docs/research/"
    "lessons_for_immunogenicity_explorer.md"
)

#: The nine bibliography entries, exact href and visible title, in DOM order.
METHODS_BIBLIOGRAPHY = (
    (
        "https://doi.org/10.3389/fimmu.2026.1816949",
        "Agnihotri et al. (2026), Immunogenicity Database Collaborative dataset paper",
    ),
    (
        "https://public-pages-files-2025.frontiersin.org/articles/1816949/file/"
        "Data_Sheet_1.pdf/1816949_data-sheet_1/1",
        "IDC paper, Data Sheet 1 (dataset design and maximum-frequency convention)",
    ),
    (
        "https://www.fda.gov/media/119788/download",
        "FDA (2019), Immunogenicity Testing of Therapeutic Protein Products",
    ),
    (
        "https://www.ema.europa.eu/en/documents/scientific-guideline/"
        "guideline-immunogenicity-assessment-therapeutic-proteins-revision-1_en.pdf",
        "EMA (2017), Guideline on immunogenicity assessment of therapeutic proteins",
    ),
    (
        "https://www.fda.gov/media/155871/download",
        "FDA draft labeling guidance (source of the comparison caveat)",
    ),
    (
        "https://doi.org/10.1093/rheumatology/key309",
        "Leu et al. (2019), golimumab assay re-test",
    ),
    (
        "https://pmc.ncbi.nlm.nih.gov/articles/PMC4906211/",
        "Song et al. (2016), review of therapeutic antibody immunogenicity",
    ),
    (
        "https://projecteuclid.org/euclid.ss/1009213286",
        "Brown, Cai and DasGupta (2001), Interval Estimation for a Binomial Proportion",
    ),
    (
        "https://doi.org/10.1208/s12248-015-9857-y",
        "Wang et al. (2016), review of reported immunogenicity and pharmacokinetic information",
    ),
)

#: The shared external footer link, whose destination equals bibliography [1].
METHODS_FOOTER_HREF = "https://doi.org/10.3389/fimmu.2026.1816949"

#: Every rendered anchor with its external classification and new-tab evidence.
#: Classification is independent of `target`, so a missing policy cannot hide a
#: link from the census.
METHODS_EXTERNAL_ANCHORS_SCRIPT = """() => [...document.querySelectorAll('a[href]')]
    .map((anchor, index) => {
        const resolved = new URL(anchor.getAttribute('href'), window.location.href);
        const external = (resolved.protocol === 'http:' || resolved.protocol === 'https:')
            && resolved.origin !== window.location.origin;
        const icon = anchor.querySelector('svg.new-tab-icon');
        const cue = anchor.querySelector('.methods-new-tab');
        const iconBox = icon ? icon.getBoundingClientRect() : null;
        const iconStyle = icon ? getComputedStyle(icon) : null;
        const cueBox = cue ? cue.getBoundingClientRect() : null;
        return {
            index,
            href: anchor.getAttribute('href'),
            resolved: resolved.href,
            external,
            classes: anchor.className,
            text: anchor.textContent,
            target: anchor.getAttribute('target'),
            rel: anchor.getAttribute('rel'),
            iconCount: anchor.querySelectorAll('svg.new-tab-icon').length,
            iconVisible: Boolean(iconBox) && iconBox.width > 0 && iconBox.height > 0
                && iconStyle.display !== 'none' && iconStyle.visibility !== 'hidden',
            iconAriaHidden: icon ? icon.getAttribute('aria-hidden') : null,
            iconFocusable: icon ? icon.getAttribute('focusable') : null,
            cueCount: anchor.querySelectorAll('.methods-new-tab').length,
            cueText: cue ? cue.textContent : null,
            cueWidth: cueBox ? cueBox.width : null,
            cueHeight: cueBox ? cueBox.height : null,
        };
    })
    .filter((entry) => entry.external)"""


def test_ac20_methods_external_anchors_open_in_a_new_tab(
    phone_page: Any,
    live_server: str,
    loopback_guard: Any,
) -> None:
    """AC20: every external Methods anchor keeps identity and its new-tab policy."""
    goto(phone_page, f"{live_server}/about/methods")
    phone_page.wait_for_selector("#methods-title")

    external = phone_page.eval_on_selector_all("a[href]", METHODS_EXTERNAL_ANCHORS_SCRIPT)
    for entry in external:
        entry["text"] = " ".join(entry["text"].split())
        if entry["cueText"] is not None:
            entry["cueText"] = " ".join(entry["cueText"].split())
    expected_destinations = Counter(
        [
            METHODS_NOTES_HREF,
            METHODS_NOTES_HREF,
            *(href for href, _ in METHODS_BIBLIOGRAPHY),
            METHODS_FOOTER_HREF,
        ]
    )
    observed_destinations = Counter(entry["resolved"] for entry in external)
    assert observed_destinations == expected_destinations, (
        "external anchor census changed",
        observed_destinations - expected_destinations,
        expected_destinations - observed_destinations,
    )

    def identity(entry: dict[str, Any]) -> str:
        return entry["text"].removesuffix("(opens in a new tab)").strip()

    # Both separately named project notes keep their destination and class.
    note_labels = (
        "Project notes: recount and count definitions",
        "Project notes: clinical interpretation",
    )
    note_entries = []
    for label in note_labels:
        matches = [entry for entry in external if identity(entry) == label]
        assert len(matches) == 1, (label, [entry["text"] for entry in external])
        note = matches[0]
        assert note["href"] == METHODS_NOTES_HREF, (label, note["href"])
        assert note["resolved"] == METHODS_NOTES_HREF, (label, note["resolved"])
        assert note["classes"] == "methods-evidence-link", (label, note["classes"])
        note_entries.append(note)

    # The nine bibliography entries keep their exact destinations, order and titles.
    bibliography = phone_page.locator("#bibliography a")
    assert bibliography.count() == len(METHODS_BIBLIOGRAPHY)
    assert bibliography.evaluate_all(
        "(nodes) => nodes.map((node) => node.getAttribute('href'))"
    ) == [href for href, _ in METHODS_BIBLIOGRAPHY]
    for href, title in METHODS_BIBLIOGRAPHY:
        matches = [
            entry for entry in external if entry["resolved"] == href and identity(entry) == title
        ]
        assert len(matches) == 1, (href, title, [entry["text"] for entry in external])
        assert matches[0]["href"] == href, (href, matches[0]["href"])

    # The shared footer link is part of the census and keeps its source identity.
    footer = phone_page.locator("#footer .doi-link")
    assert footer.count() == 1
    assert footer.get_attribute("href") == METHODS_FOOTER_HREF
    footer_entries = [
        entry for entry in external if identity(entry) == "10.3389/fimmu.2026.1816949"
    ]
    assert len(footer_entries) == 1, [entry["text"] for entry in external]
    assert footer_entries[0]["href"] == METHODS_FOOTER_HREF

    for entry in external:
        label = (entry["text"], entry["href"])
        assert entry["target"] == "_blank", label
        assert entry["rel"] == "noopener noreferrer", label
        assert entry["iconCount"] == 1, label
        assert entry["iconVisible"], label
        assert entry["iconAriaHidden"] == "true", label
        assert entry["iconFocusable"] == "false", label
        assert entry["cueCount"] == 1, label
        assert entry["cueText"] == "(opens in a new tab)", label
        assert entry["cueWidth"] is not None and entry["cueWidth"] <= 1, label
        assert entry["cueHeight"] is not None and entry["cueHeight"] <= 1, label
        text = entry["text"]
        assert text.endswith("(opens in a new tab)"), label
        assert text != "(opens in a new tab)", label
        assert identity(entry), label
        node = aria_node(phone_page, "a[href]", entry["index"])
        assert node is not None and node["role"] == "link", (label, node)
        assert node["name"].endswith("(opens in a new tab)"), (label, node)
        assert identity(entry) in node["name"], (label, node)

    # The two notes anchors keep a phone-usable target and keyboard focus.
    for note in note_entries:
        anchor = phone_page.locator("a[href]").nth(note["index"])
        box = anchor.bounding_box()
        assert box is not None and box["height"] >= 44 and box["width"] >= 44, (note["text"], box)
        anchor.focus()
        assert anchor.evaluate("(node) => document.activeElement === node"), note["text"]
    assert_no_horizontal_scroll(layout(phone_page), "Methods external links")

    # Activate both notes anchors against a locally fulfilled exact destination.
    parts = urlsplit(METHODS_NOTES_HREF)
    phone_page.context.route(
        f"{parts.scheme}://{parts.netloc}/**",
        lambda route: route.fulfill(
            status=200,
            content_type="text/html",
            body="<title>Stubbed project notes</title>",
        ),
    )
    original_route = phone_page.url
    for note in note_entries:
        anchor = phone_page.locator("a[href]").nth(note["index"])
        anchor.scroll_into_view_if_needed()
        with phone_page.context.expect_page() as popup_info:
            anchor.tap()
        popup = popup_info.value
        popup.wait_for_load_state()
        assert popup.url == METHODS_NOTES_HREF, (note["text"], popup.url)
        assert popup.title() == "Stubbed project notes", note["text"]
        popup.close()
        assert phone_page.url == original_route, (note["text"], phone_page.url)
        assert phone_page.locator("#methods-title").count() == 1, note["text"]
    assert loopback_guard.blocked == [], loopback_guard.blocked


# --- Public regression: aria_names reads YAML single-quoted snapshot keys -----


def test_aria_names_parses_yaml_single_quoted_snapshot_keys() -> None:
    """The shared parser reads quoted colon-space node keys and decodes YAML escapes.

    Playwright serializes a node key that contains a colon followed by a space
    as a YAML single-quoted scalar, so a link named `Project notes: ...` renders
    as `- 'link "Project notes: ..."'`. The starting parser only matched an
    unquoted key, so the quoted link produced no node. An unquoted link stays a
    passing control and the corrected parser reads all keys in document order.

    YAML escapes a literal apostrophe inside a single-quoted scalar by doubling
    it, so `Project notes: author's work` serializes as
    `- 'link "Project notes: author''s work"'`. Dropping the escape instead of
    decoding it would silently corrupt that accessible name, so this regression
    pins the exact decoded name rather than only the presence of a node.
    """
    unquoted = '- link "Cohorts"'
    quoted = "- 'link \"Project notes: recount and count definitions (opens in a new tab)\"'"
    quoted_escaped = "- 'link \"Project notes: author''s work\"'"
    snapshot = "\n".join((unquoted, quoted, quoted_escaped))

    # The starting parser (no key unwrapping) cannot read either quoted key,
    # while the unquoted control keeps parsing — this is the defect the fix
    # corrects.
    starting_parser = re.compile(r'^(?P<role>[a-z]+)(?: "(?P<name>[^"]*)")?')
    assert starting_parser.match(quoted[2:]) is None
    assert starting_parser.match(quoted_escaped[2:]) is None
    assert starting_parser.match(unquoted[2:]) is not None

    assert aria_names(snapshot) == [
        {"role": "link", "name": "Cohorts"},
        {
            "role": "link",
            "name": "Project notes: recount and count definitions (opens in a new tab)",
        },
        {"role": "link", "name": "Project notes: author's work"},
    ]
