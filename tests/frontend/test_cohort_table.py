"""Pinned browser scenarios for the spec 003 cohort table (slice 3).

These tests exercise the rendered phone table on a touch-enabled emulated
390 x 844 profile: AC2 reflow, AC4 empty-state recovery, AC5 hit areas and the
missing data rendering. They need the pinned Playwright runner of spec 003 and
are therefore marked `browser`; the offline gate never collects this directory.

The full profile/state/scheme matrix, the 360 / 320 CSS px accessibility probes
and the resource inventory belong to the spec 003 slice 4 verification suite.
"""

from __future__ import annotations

import re
from typing import Any

import pytest

pytestmark = pytest.mark.browser

#: A filter that matches no cohort at all: empty page 1.
EMPTY_PAGE_ONE = "/?inn=doesnotexist"

#: A filter that matches one page of cohorts; page 5 is an empty later page.
EMPTY_LATER_PAGE = "/?inn=deliberately&page=5"

#: Selectors whose controls must reach the 44 x 44 CSS px tap target at 390 px.
PAGE_ONE_CONTROLS = (
    "#primary-navigation a",
    "#inn",
    "#indication",
    "#route",
    "#filters button",
    "#pagination a",
    ".doi-link",
)

#: Field labels repeated on every phone row, in the column order of the table.
FIELD_LABELS = (
    "Trial ID",
    "Active substance",
    "Indication category",
    "Route",
    "Patients analyzed",
    "ADA+ patients",
    "ADA rate (%)",
)


def layout_report(page: Any) -> Any:
    """Return viewport, document width, viewport offenders and intrinsic overflows.

    An "offender" is an element whose border box leaves the viewport. An
    "intrinsic overflow" is an element whose own scroll width exceeds its client
    width, i.e. a nested content region that clips or scrolls inside the page.
    """
    return page.evaluate(  # type: ignore[attr-defined]
        """() => {
            const name = (element) => element.tagName.toLowerCase()
                + (element.id ? "#" + element.id : "");
            const offenders = [];
            const intrinsic = [];
            for (const element of document.body.querySelectorAll("*")) {
                const rect = element.getBoundingClientRect();
                if (rect.width === 0 && rect.height === 0) continue;
                if (rect.right > window.innerWidth + 0.5 || rect.left < -0.5) {
                    offenders.push(name(element));
                }
                if (element.clientWidth > 0
                    && element.scrollWidth > element.clientWidth + 1) {
                    intrinsic.push(name(element));
                }
            }
            return {
                viewport: window.innerWidth,
                document: document.documentElement.scrollWidth,
                offenders,
                intrinsic,
            };
        }"""
    )


def table_geometry(page: Any) -> Any:
    """Return the actual viewport, viewport metadata and the first row geometry."""
    return page.evaluate(  # type: ignore[attr-defined]
        """() => {
            const meta = document.querySelector('meta[name="viewport"]');
            const row = document.querySelector("#cohorts tbody tr");
            const rowRect = row.getBoundingClientRect();
            const cells = [...row.querySelectorAll("td")].map((cell, index) => {
                const rect = cell.getBoundingClientRect();
                const range = document.createRange();
                range.selectNodeContents(cell);
                const textRects = [...range.getClientRects()].map((textRect) => ({
                    left: textRect.left,
                    right: textRect.right,
                    top: textRect.top,
                    bottom: textRect.bottom,
                }));
                return {
                    index,
                    left: rect.left,
                    right: rect.right,
                    top: rect.top,
                    bottom: rect.bottom,
                    clientWidth: cell.clientWidth,
                    scrollWidth: cell.scrollWidth,
                    textRects,
                };
            });
            return {
                innerWidth: window.innerWidth,
                viewportMeta: meta ? meta.getAttribute("content") : null,
                row: {
                    left: rowRect.left,
                    right: rowRect.right,
                    top: rowRect.top,
                    bottom: rowRect.bottom,
                },
                cells,
            };
        }"""
    )


def find_focus_by_keyboard(page: Any, target_id: str, limit: int = 40) -> None:
    """Press Tab until the element with `target_id` holds focus."""
    for _ in range(limit):
        page.keyboard.press("Tab")  # type: ignore[attr-defined]
        focused = page.evaluate(  # type: ignore[attr-defined]
            "() => document.activeElement && document.activeElement.id"
        )
        if focused == target_id:
            return
    raise AssertionError(f"tab order never reached #{target_id}")


def tap_near_edge(page: Any, locator: Any) -> None:
    """Tap three CSS px inside the top-left corner of a control."""
    locator.tap(position={"x": 3, "y": 3})  # type: ignore[attr-defined]


def test_ac2_phone_rows_reflow_into_labeled_stacks(phone_page: object, live_server: str) -> None:
    """At 390 px the single table stacks its seven labeled fields inside each row."""
    phone_page.goto(f"{live_server}/")  # type: ignore[attr-defined]
    phone_page.wait_for_selector("#cohorts tbody tr")  # type: ignore[attr-defined]

    report = layout_report(phone_page)
    assert report["viewport"] == 390, (
        f"the profile must render a 390 CSS px viewport, got {report['viewport']}"
    )
    assert report["document"] <= report["viewport"], (
        f"the phone page scrolls horizontally: {report['offenders']}"
    )
    assert report["intrinsic"] == [], "a nested region overflows its own box"

    geometry = table_geometry(phone_page)
    assert geometry["innerWidth"] == 390
    assert geometry["viewportMeta"] == "width=device-width, initial-scale=1"

    cells = geometry["cells"]
    assert len(cells) == 7
    row = geometry["row"]
    for cell in cells:
        for text_rect in cell["textRects"]:
            assert text_rect["left"] >= cell["left"] - 0.5, "text leaves its own cell"
            assert text_rect["right"] <= cell["right"] + 0.5, "text leaves its own cell"
            assert text_rect["left"] >= -0.5
            assert text_rect["right"] <= geometry["innerWidth"] + 0.5
        assert cell["scrollWidth"] <= cell["clientWidth"] + 1, (
            f"cell {cell['index'] + 1} clips its own text"
        )

    # Indication (3) and route (4) each take one full-width line of the row.
    full_width = (row["right"] - row["left"]) - 40
    for index in (2, 3):
        assert abs(cells[index]["left"] - cells[0]["left"]) <= 0.5
        assert cells[index]["right"] - cells[index]["left"] >= full_width, (
            f"field {index + 1} is not full width"
        )
    assert cells[3]["top"] >= cells[2]["bottom"] - 0.5, "route does not start a new line"

    labels = phone_page.evaluate(  # type: ignore[attr-defined]
        """() => [...document.querySelectorAll("#cohorts tbody tr:first-child td")]
            .map((cell) => getComputedStyle(cell, "::before").content.replace(/"/g, ""))"""
    )
    assert tuple(labels) == FIELD_LABELS

    layout = phone_page.evaluate(  # type: ignore[attr-defined]
        """() => {
            const row = document.querySelector("#cohorts tbody tr");
            const rowRect = row.getBoundingClientRect();
            const cells = [...row.querySelectorAll("td")].map((cell) => {
                const rect = cell.getBoundingClientRect();
                return { left: rect.left, right: rect.right, top: rect.top, bottom: rect.bottom };
            });
            const overlaps = [];
            for (let i = 0; i < cells.length; i += 1) {
                for (let j = i + 1; j < cells.length; j += 1) {
                    const a = cells[i];
                    const b = cells[j];
                    if (a.left < b.right - 0.5 && b.left < a.right - 0.5
                        && a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5) {
                        overlaps.push([i, j]);
                    }
                }
            }
            return { overlaps };
        }"""
    )
    assert layout["overlaps"] == [], f"phone cells overlap: {layout['overlaps']}"

    first_cell = phone_page.locator("#cohorts tbody tr:first-child td").first  # type: ignore[attr-defined]
    assert first_cell.inner_text().strip() == "CT0000", (
        "the visible label must come from CSS, not from extra text in the cell"
    )


def test_ac2_phone_table_keeps_roles_headers_and_no_duplicate_labels(
    phone_page: object, live_server: str
) -> None:
    """The reflowed table stays one semantic table with seven exposed headers.

    Each cell's accessible name is its value only: the repeated CSS label must
    not be added a second time to the name the `headers` association already
    exposes.
    """
    phone_page.goto(f"{live_server}/")  # type: ignore[attr-defined]
    phone_page.wait_for_selector("#cohorts tbody tr")  # type: ignore[attr-defined]

    header_ids = phone_page.evaluate(  # type: ignore[attr-defined]
        """() => [...document.querySelectorAll("#cohorts thead th")]
            .map((header) => header.id)"""
    )
    cell_headers = phone_page.evaluate(  # type: ignore[attr-defined]
        """() => [...document.querySelectorAll("#cohorts tbody tr:first-child td")]
            .map((cell) => cell.getAttribute("headers"))"""
    )
    assert len(header_ids) == 7
    assert cell_headers == header_ids

    resolved = phone_page.evaluate(  # type: ignore[attr-defined]
        """() => [...document.querySelectorAll("#cohorts tbody tr:first-child td")]
            .map((cell) => {
                const header = document.getElementById(cell.getAttribute("headers"));
                return header ? header.textContent.trim() : null;
            })"""
    )
    assert tuple(resolved) == FIELD_LABELS

    snapshot = phone_page.locator("#cohorts").aria_snapshot()  # type: ignore[attr-defined]
    assert "table" in snapshot
    assert snapshot.count("columnheader") == 7, snapshot
    for label in FIELD_LABELS:
        assert f'columnheader "{label}"' in snapshot
    assert 'cell "CT0000"' in snapshot, snapshot
    assert 'cell "Trial ID CT0000"' not in snapshot, "the repeated label duplicates the name"


@pytest.mark.parametrize(
    "path",
    ["/?inn=deliberately&page=2", EMPTY_PAGE_ONE],
    ids=["paginated", "empty"],
)
def test_ac2_phone_states_never_scroll_horizontally(
    phone_page: object, live_server: str, path: str
) -> None:
    """Filtered, paginated and empty phone states stay inside 390 CSS px."""
    phone_page.goto(f"{live_server}{path}")  # type: ignore[attr-defined]
    phone_page.wait_for_selector("#pagination")  # type: ignore[attr-defined]

    report = layout_report(phone_page)
    assert report["viewport"] == 390
    assert report["document"] <= report["viewport"], (
        f"{path} scrolls horizontally: {report['offenders']}"
    )
    assert report["intrinsic"] == [], f"{path} clips a nested content region"


@pytest.mark.parametrize(
    "path", [EMPTY_PAGE_ONE, EMPTY_LATER_PAGE], ids=["empty-page-1", "empty-later-page"]
)
def test_ac4_empty_reset_is_keyboard_operable(
    phone_page: object, live_server: str, path: str
) -> None:
    """Tab reaches the reset link with visible focus; Enter returns to bare `/`."""
    phone_page.goto(f"{live_server}{path}")  # type: ignore[attr-defined]
    reset = phone_page.locator("#reset-filters")  # type: ignore[attr-defined]
    assert reset.is_visible()
    assert reset.inner_text().strip() == "Reset filters"

    find_focus_by_keyboard(phone_page, "reset-filters")
    focus = reset.evaluate(  # type: ignore[attr-defined]
        """(element) => {
            const style = getComputedStyle(element);
            return {
                focusVisible: element.matches(":focus-visible"),
                outlineStyle: style.outlineStyle,
                outlineWidth: parseFloat(style.outlineWidth),
            };
        }"""
    )
    assert focus["focusVisible"], "keyboard focus is not visible on the reset link"
    assert focus["outlineStyle"] != "none" and focus["outlineWidth"] >= 2

    phone_page.keyboard.press("Enter")  # type: ignore[attr-defined]
    phone_page.wait_for_url(re.compile(r"^http://127\.0\.0\.1:\d+/$"))  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "path", [EMPTY_PAGE_ONE, EMPTY_LATER_PAGE], ids=["empty-page-1", "empty-later-page"]
)
def test_ac4_empty_reset_is_touch_operable_at_its_edge(
    phone_page: object, live_server: str, path: str
) -> None:
    """A tap in the corner of the reset control returns to bare `/`."""
    phone_page.goto(f"{live_server}{path}")  # type: ignore[attr-defined]
    assert phone_page.evaluate("() => navigator.maxTouchPoints") >= 1  # type: ignore[attr-defined]
    tap_near_edge(phone_page, phone_page.locator("#reset-filters"))  # type: ignore[attr-defined]
    phone_page.wait_for_url(re.compile(r"^http://127\.0\.0\.1:\d+/$"))  # type: ignore[attr-defined]


def test_ac4_later_empty_previous_keeps_the_filters_and_decrements(
    phone_page: object, live_server: str
) -> None:
    """The one link on a later empty page steps back one page with the filter."""
    phone_page.goto(f"{live_server}{EMPTY_LATER_PAGE}")  # type: ignore[attr-defined]
    links = phone_page.locator("#pagination a")  # type: ignore[attr-defined]
    assert links.count() == 1
    previous = links.first
    assert previous.inner_text().strip() == "Previous"
    href = previous.get_attribute("href")
    assert href is not None and "inn=deliberately" in href and "page=4" in href

    tap_near_edge(phone_page, previous)
    phone_page.wait_for_url(re.compile(r"page=4"))  # type: ignore[attr-defined]
    phone_page.wait_for_selector("#cohorts tbody tr")  # type: ignore[attr-defined]


def control_boxes(page: Any, selectors: tuple[str, ...]) -> dict[str, Any]:
    """Return the bounding box of the first match of every selector."""
    boxes = {}
    for selector in selectors:
        box = page.locator(selector).first.bounding_box()  # type: ignore[attr-defined]
        assert box is not None, f"{selector} is not rendered"
        boxes[selector] = box
    return boxes


def assert_no_overlap(boxes: dict[str, Any]) -> None:
    """Assert that no two control boxes intersect."""
    selectors = list(boxes)
    for index, first in enumerate(selectors):
        for second in selectors[index + 1 :]:
            a, b = boxes[first], boxes[second]
            overlaps = (
                a["x"] < b["x"] + b["width"] - 0.5
                and b["x"] < a["x"] + a["width"] - 0.5
                and a["y"] < b["y"] + b["height"] - 0.5
                and b["y"] < a["y"] + a["height"] - 0.5
            )
            assert not overlaps, f"{first} overlaps {second}"


def test_ac5_phone_controls_reach_forty_four_pixels_without_overlap(
    phone_page: object, live_server: str
) -> None:
    """Every enabled first-page control measures and occupies a distinct 44 px area."""
    phone_page.goto(f"{live_server}/?inn=deliberately")  # type: ignore[attr-defined]
    boxes = control_boxes(phone_page, PAGE_ONE_CONTROLS)

    for selector, box in boxes.items():
        assert box["width"] >= 44 and box["height"] >= 44, f"{selector} is {box}"
    assert_no_overlap(boxes)


@pytest.mark.parametrize(
    ("selector", "path"),
    [("#pagination a", "/?inn=deliberately"), ("#reset-filters", EMPTY_PAGE_ONE)],
    ids=["pagination", "reset"],
)
def test_ac5_phone_recovery_controls_reach_forty_four_pixels(
    phone_page: object, live_server: str, selector: str, path: str
) -> None:
    """Next and the reset action are full, edge-activatable tap targets."""
    phone_page.goto(f"{live_server}{path}")  # type: ignore[attr-defined]
    box = phone_page.locator(selector).first.bounding_box()  # type: ignore[attr-defined]

    assert box is not None, f"{selector} is not rendered"
    assert box["width"] >= 44 and box["height"] >= 44, f"{selector} is {box}"


def test_ac5_filter_input_activates_from_its_edge(phone_page: object, live_server: str) -> None:
    """Tapping the edge of an input focuses exactly that control."""
    phone_page.goto(f"{live_server}/")  # type: ignore[attr-defined]
    field = phone_page.locator("#indication")  # type: ignore[attr-defined]
    tap_near_edge(phone_page, field)
    focused = phone_page.evaluate(  # type: ignore[attr-defined]
        "() => document.activeElement && document.activeElement.id"
    )
    assert focused == "indication"


def test_ac5_pagination_activates_from_its_edge(phone_page: object, live_server: str) -> None:
    """Tapping the edge of `Next` still advances one page."""
    phone_page.goto(f"{live_server}/?inn=deliberately")  # type: ignore[attr-defined]
    tap_near_edge(phone_page, phone_page.locator("#pagination a").first)  # type: ignore[attr-defined]
    phone_page.wait_for_url(re.compile(r"page=2"))  # type: ignore[attr-defined]


def test_ac6_missing_values_stay_a_dash_on_the_phone(phone_page: object, live_server: str) -> None:
    """The first controlled cohort renders the dash for its two missing values."""
    phone_page.goto(f"{live_server}/")  # type: ignore[attr-defined]
    cells = phone_page.locator("#cohorts tbody tr:first-child td")  # type: ignore[attr-defined]

    assert cells.nth(5).inner_text().strip() == "\u2013"
    assert cells.nth(6).inner_text().strip() == "\u2013"
    for index in (5, 6):
        assert cells.nth(index).inner_text().strip() not in {"0", "0.0", "None", "nan"}


def test_ac8_dark_phone_page_keeps_the_reflow(phone_page_dark: object, live_server: str) -> None:
    """The dark scheme renders the same stacked table without horizontal scroll."""
    phone_page_dark.goto(f"{live_server}/")  # type: ignore[attr-defined]
    phone_page_dark.wait_for_selector("#cohorts tbody tr")  # type: ignore[attr-defined]

    report = layout_report(phone_page_dark)
    assert report["document"] <= report["viewport"], (
        f"the dark phone page scrolls horizontally: {report['offenders']}"
    )
    assert report["intrinsic"] == [], "the dark phone page clips a nested content region"

    head = phone_page_dark.locator("#cohorts thead")  # type: ignore[attr-defined]
    box = head.bounding_box()
    assert box is not None and box["width"] <= 1 and box["height"] <= 1, (
        "the heading row must stay visually clipped, not removed"
    )
    style = head.evaluate(  # type: ignore[attr-defined]
        """(element) => {
            const computed = getComputedStyle(element);
            return { display: computed.display, visibility: computed.visibility };
        }"""
    )
    assert style["display"] != "none" and style["visibility"] != "hidden", (
        "clipping must keep the header row in the accessibility tree"
    )
    snapshot = phone_page_dark.locator("#cohorts").aria_snapshot()  # type: ignore[attr-defined]
    assert snapshot.count("columnheader") == 7, snapshot
