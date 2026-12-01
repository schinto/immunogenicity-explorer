"""Pinned browser matrix for spec 003 (AC2, AC3, AC4, AC5, AC6 and AC8).

Every scenario uses the controlled loopback application from `conftest.py`.
The profile matrix is the one pinned by spec 003: Chromium desktop at
1440 x 900 and the two 390 x 844 touch phone profiles (Chromium `Pixel 7`
context and WebKit `iPhone 13` context). Phone emulation is not physical-device
acceptance; the owner's post-deployment smoke test stays separate.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from conftest import (
    DESKTOP_VIEWPORT,
    FIELD_LABELS,
    LONG_INDICATION,
    LONG_ROUTE,
    PHONE_CONTEXT,
    STATE_PATHS,
    accessible_names,
    assert_no_horizontal_scroll,
    assert_text_contrast,
    assert_viewport_metadata,
    colour_audit,
    contrast_ratio,
    engine_fixture,
    focus_by_keyboard,
    focus_outline,
    goto,
    layout,
    page_for,
    page_is_503,
    query_params,
    shell_report,
    table_associations,
    unavailable_page,
    url_pattern,
    visible_labels,
    wait_for_state,
)

pytestmark = pytest.mark.browser

LIGHT_CANVAS = "rgb(237, 242, 246)"
DARK_CANVAS = "rgb(16, 29, 41)"

DESKTOP_STATES = list(STATE_PATHS)

PHONE_CONTROLS = (
    "#primary-navigation a",
    "#inn",
    "#indication",
    "#route",
    "#filters button",
    "#pagination a",
    ".doi-link",
)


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
    assert len(associations["headers"]) == 7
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
    goto(page, f"{live_server}{STATE_PATHS.get(state, '/')}")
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
    goto(page, f"{live_server}{STATE_PATHS.get(state, '/')}")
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
    goto(page, f"{live_server}/?inn=deliberately&page=2")
    wait_for_state(page)
    assert page.url.endswith("/?inn=deliberately&page=2")
    assert page.locator("#inn").input_value() == "deliberately"
    assert page.locator("#cohorts tbody tr").count() == 10
    assert page.locator('#primary-navigation a[aria-current="page"]').count() == 1

    page.reload(wait_until="load")
    wait_for_state(page)
    assert page.url.endswith("/?inn=deliberately&page=2")
    assert page.locator("#inn").input_value() == "deliberately"
    assert page.locator("#cohorts tbody tr").count() == 10

    page.fill("#indication", LONG_INDICATION)
    page.fill("#route", LONG_ROUTE)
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
    assert page.url.endswith("/?inn=deliberately&page=2")
    assert page.locator("#inn").input_value() == "deliberately"
    assert page.locator("#cohorts tbody tr").count() == 10

    page.go_forward(wait_until="load")
    wait_for_state(page)
    assert page.url == filtered_url
    assert page.locator("#indication").input_value() == LONG_INDICATION
    assert page.locator("#route").input_value() == LONG_ROUTE

    focus_by_keyboard(page, "#primary-navigation a")
    outline = focus_outline(page, "#primary-navigation a")
    assert outline["focusVisible"] is True
    assert outline["outlineStyle"] != "none" and outline["outlineWidth"] >= 2
    page.keyboard.press("Enter")
    page.wait_for_url(url_pattern("/"))
    assert page.locator('#primary-navigation a[aria-current="page"]').count() == 1


def test_ac8_desktop_theme_changes_in_place(open_page: Any, browser: Any, live_server: str) -> None:
    """A system scheme change repaints the page without reload, URL or state loss."""
    page = page_for(browser, open_page, "light", viewport=DESKTOP_VIEWPORT)
    goto(page, f"{live_server}/?inn=deliberately")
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
    goto(page, f"{live_server}{STATE_PATHS.get(state, '/')}")
    wait_for_state(page)

    report = layout(page)
    assert_viewport_metadata(report, 360)
    assert_no_horizontal_scroll(report, f"360/{scheme}/{state}")
    assert report["bodyBackground"] == (DARK_CANVAS if scheme == "dark" else LIGHT_CANVAS)

    if state != "503":
        associations = table_associations(page)
        assert len(associations["headers"]) == 7
        assert [header["text"] for header in associations["headers"]] == list(FIELD_LABELS)
        if associations["rows"]:
            assert associations["cells"] == list(FIELD_LABELS)
            labels = visible_labels(page)
            assert tuple(label["visible"] for label in labels) == FIELD_LABELS

    assert_text_contrast(colour_audit(page))
    names = accessible_names(page)
    assert names["navigation"] == "Cohorts"
    assert names["doi"] == "10.3389/fimmu.2026.1816949"
    if state != "503":
        assert names["inn"] == "Active substance"
        assert names["indication"] == "Indication category"
        assert names["route"] == "Route"
        assert names["submit"] == "Filter"
    if state.startswith("empty"):
        assert names["reset"] == "Reset filters"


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
    goto(page, f"{live_server}{STATE_PATHS.get(state, '/')}")
    wait_for_state(page)

    report = shell_report(page)
    assert report["viewport"] == 320
    assert report["document"] <= report["viewport"], f"320/{scheme}/{state} scrolls horizontally"
    assert report["problems"] == [], f"320/{scheme}/{state}: {report['problems']}"
    assert_text_contrast(colour_audit(page))


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_ac6_visible_focus_and_outline_contrast(
    open_page: Any, browser: Any, live_server: str, scheme: str
) -> None:
    """Keyboard focus is visible and every focus outline reaches 3:1."""
    page = page_for(browser, open_page, scheme, viewport={"width": 360, "height": 900})
    goto(page, f"{live_server}/?inn=doesnotexist")
    wait_for_state(page)

    controls = (
        "#primary-navigation a",
        "#inn",
        "#indication",
        "#route",
        "#filters button",
        "#reset-filters",
        ".doi-link",
    )
    for selector in controls:
        focus_by_keyboard(page, selector)
        outline = focus_outline(page, selector)
        assert outline["focusVisible"] is True, f"{selector} has no visible keyboard focus"
        assert outline["outlineStyle"] != "none", f"{selector} has no focus outline"
        assert outline["outlineWidth"] >= 2, f"{selector} outline is too thin"
        indicator = outline["outlineColor"]
        assert indicator not in {"rgba(0, 0, 0, 0)", "transparent"}, selector
        ratio = contrast_ratio(_parse_rgb(indicator), _parse_rgb(outline["background"]))
        assert ratio + 0.01 >= 3.0, (
            f"{selector} focus outline {indicator} on {outline['background']} is {ratio:.2f}:1"
        )


def _parse_rgb(value: str) -> dict[str, float]:
    """Parse a computed `rgb(...)`/`rgba(...)` colour into channels."""
    numbers = value[value.index("(") + 1 : value.index(")")].split(",")
    return {
        "r": float(numbers[0]),
        "g": float(numbers[1]),
        "b": float(numbers[2]),
    }


# ---------------------------------------------------------------------------
# Phone matrix: Chromium `Pixel 7` context and WebKit `iPhone 13` context
# ---------------------------------------------------------------------------

PHONE_STATES = [
    (scheme, state)
    for scheme, states in (
        ("dark", [*STATE_PATHS, "503"]),
        ("light", ["default", "503"]),
    )
    for state in states
]


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize(("scheme", "state"), PHONE_STATES)
def test_ac2_ac8_phone_profile_matrix(
    request: Any, open_page: Any, live_server: str, engine: str, scheme: str, state: str
) -> None:
    """Each pinned phone profile renders its assigned state and scheme at 390 px."""
    browser = engine_fixture(request, engine)
    if state == "503":
        page = unavailable_page(browser, open_page, scheme, **PHONE_CONTEXT)
    else:
        page = page_for(browser, open_page, scheme, **PHONE_CONTEXT)
    goto(page, f"{live_server}{STATE_PATHS.get(state, '/')}")
    wait_for_state(page)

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
    report = layout(page)
    assert report["bodyBackground"] == (DARK_CANVAS if scheme == "dark" else LIGHT_CANVAS)

    if state != "503" and expected_rows(state):
        labels = visible_labels(page)
        assert tuple(label["visible"] for label in labels) == FIELD_LABELS
        # Chromium resolves the empty text alternative; the CSS label is
        # decorative and must not repeat in the accessible name.
        if engine == "chromium":
            for label in labels:
                assert label["alternative"] == "", label
        geometry = page.evaluate(
            """() => {
                const row = document.querySelector('#cohorts tbody tr');
                const rect = row.getBoundingClientRect();
                return [...row.querySelectorAll('td')].map((cell) => {
                    const cellRect = cell.getBoundingClientRect();
                    return {left: cellRect.left, right: cellRect.right,
                            top: cellRect.top, bottom: cellRect.bottom,
                            rowLeft: rect.left, rowRight: rect.right,
                            rowTop: rect.top, rowBottom: rect.bottom};
                });
            }"""
        )
        assert len(geometry) == 7
        for index, cell in enumerate(geometry):
            assert cell["left"] >= cell["rowLeft"] - 0.5, f"cell {index + 1} leaves its row"
            assert cell["right"] <= cell["rowRight"] + 0.5, f"cell {index + 1} leaves its row"
            assert cell["top"] >= cell["rowTop"] - 0.5, f"cell {index + 1} leaves its row"
            assert cell["bottom"] <= cell["rowBottom"] + 0.5, f"cell {index + 1} leaves its row"


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_ac3_ac4_phone_interactions(
    request: Any, open_page: Any, live_server: str, engine: str
) -> None:
    """Filter, paging, direct URL/reload, Back/Forward and touch reset work."""
    browser = engine_fixture(request, engine)
    page = page_for(browser, open_page, "light", **PHONE_CONTEXT)
    goto(page, f"{live_server}/")
    wait_for_state(page)

    page.fill("#inn", "deliberately")
    page.fill("#indication", LONG_INDICATION)
    page.fill("#route", LONG_ROUTE)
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

    previous = page.locator("#pagination a").first
    assert previous.inner_text().strip() == "Previous"
    with page.expect_navigation(wait_until="load"):
        previous.tap(position={"x": 3, "y": 3})
    wait_for_state(page)
    assert query_params(page)["page"] == "1"
    assert page.locator("#cohorts tbody tr").count() == 50

    page.go_back(wait_until="load")
    wait_for_state(page)
    assert query_params(page)["page"] == "2"
    page.go_forward(wait_until="load")
    wait_for_state(page)
    assert query_params(page)["page"] == "1"

    goto(page, f"{live_server}/?inn=doesnotexist")
    wait_for_state(page)
    page.locator("#reset-filters").tap(position={"x": 3, "y": 3})
    page.wait_for_url(url_pattern("/"))
    assert page.locator("#cohorts tbody tr").count() == 50


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_ac5_phone_hit_areas_and_actions(
    request: Any, open_page: Any, live_server: str, engine: str
) -> None:
    """Every enabled 390 px control reaches 44 x 44 and activates its action."""
    browser = engine_fixture(request, engine)
    page = page_for(browser, open_page, "light", **PHONE_CONTEXT)
    goto(page, f"{live_server}/?inn=deliberately")
    wait_for_state(page)

    boxes = {}
    for selector in PHONE_CONTROLS:
        box = page.locator(selector).first.bounding_box()
        assert box is not None, f"{selector} is not rendered"
        assert box["width"] >= 44 and box["height"] >= 44, f"{selector} is {box}"
        boxes[selector] = box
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

    page.locator("#indication").tap(position={"x": 3, "y": 3})
    assert page.evaluate("() => document.activeElement && document.activeElement.id") == (
        "indication"
    )

    page.locator("#pagination a").first.tap(position={"x": 3, "y": 3})
    page.wait_for_url(re.compile(r"/\?inn=deliberately&page=2"))
    wait_for_state(page)

    goto(page, f"{live_server}/?inn=doesnotexist")
    wait_for_state(page)
    reset = page.locator("#reset-filters")
    box = reset.bounding_box()
    assert box is not None and box["width"] >= 44 and box["height"] >= 44
    reset.tap(position={"x": 3, "y": 3})
    page.wait_for_url(url_pattern("/"))

    # Linked attribution: fulfil the destination locally so the test stays
    # offline, then verify the tap followed the visible DOI target.
    page.route(
        "https://doi.org/**",
        lambda route: route.fulfill(
            status=200, content_type="text/html", body="<title>DOI</title>"
        ),
    )
    goto(page, f"{live_server}/?inn=deliberately")
    wait_for_state(page)
    page.locator(".doi-link").tap(position={"x": 3, "y": 3})
    page.wait_for_url("https://doi.org/10.3389/fimmu.2026.1816949")


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_ac5_phone_empty_state_controls(
    request: Any, open_page: Any, live_server: str, engine: str
) -> None:
    """Both empty states expose full-size Previous/Reset targets where applicable."""
    browser = engine_fixture(request, engine)
    for path in ("/?inn=doesnotexist", "/?inn=deliberately&page=5"):
        page = page_for(browser, open_page, "light", **PHONE_CONTEXT)
        goto(page, f"{live_server}{path}")
        wait_for_state(page)
        selectors = ["#reset-filters"]
        if "page=5" in path:
            selectors.append("#pagination a")
        for selector in selectors:
            box = page.locator(selector).first.bounding_box()
            assert box is not None, f"{selector} is not rendered on {path}"
            assert box["width"] >= 44 and box["height"] >= 44, f"{selector} on {path}: {box}"
        page.context.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_ac8_phone_theme_changes_in_place(
    request: Any, open_page: Any, live_server: str, engine: str
) -> None:
    """The phone page repaints on a scheme change and keeps its table and URL."""
    browser = engine_fixture(request, engine)
    page = page_for(browser, open_page, "light", **PHONE_CONTEXT)
    goto(page, f"{live_server}/?inn=deliberately")
    wait_for_state(page)
    page.evaluate("() => { window.__themeProbe = 'kept'; }")
    rows = page.locator("#cohorts tbody tr").count()

    page.emulate_media(color_scheme="dark")
    assert layout(page)["bodyBackground"] == DARK_CANVAS
    assert page.evaluate("() => window.__themeProbe") == "kept"
    assert page.url.endswith("/?inn=deliberately")
    assert page.locator("#cohorts tbody tr").count() == rows
    assert page.locator("#inn").input_value() == "deliberately"

    page.emulate_media(color_scheme="light")
    assert layout(page)["bodyBackground"] == LIGHT_CANVAS


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_ac4_phone_filter_names_labels_and_placeholders(
    request: Any, open_page: Any, live_server: str, engine: str
) -> None:
    """The three filters keep their names, labels and neutral placeholders."""
    browser = engine_fixture(request, engine)
    page = page_for(browser, open_page, "light", **PHONE_CONTEXT)
    goto(page, f"{live_server}/")
    wait_for_state(page)

    expected = {
        "inn": ("Active substance", "All substances"),
        "indication": ("Indication category", "All categories"),
        "route": ("Route", "All routes"),
    }
    for field, (label, placeholder) in expected.items():
        assert page.locator(f'label[for="{field}"]').inner_text().strip() == label
        locator = page.locator(f"#{field}")
        assert locator.get_attribute("placeholder") == placeholder
        assert locator.get_attribute("name") == field
