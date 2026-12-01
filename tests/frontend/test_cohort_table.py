"""Pinned browser scenarios for the spec 003 cohort table (slice 3).

These tests exercise the rendered phone table on the emulated 390 x 844
profiles: AC2 reflow, AC4 empty-state recovery, AC5 hit areas and the missing
data rendering. They need the pinned Playwright runner of spec 003 and are
therefore marked `browser`; the offline gate never collects this directory.

The full profile/state/scheme matrix, the 360 / 320 CSS px accessibility probes
and the resource inventory belong to the spec 003 slice 4 verification suite.
"""

from __future__ import annotations

import re

import pytest

pytestmark = pytest.mark.browser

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


def horizontal_overflow(page: object) -> tuple[int, int, list[str]]:
    """Return the viewport width, the document width and any element crossing the edge."""
    result = page.evaluate(  # type: ignore[attr-defined]
        """() => {
            const doc = document.documentElement;
            const offenders = [...document.body.querySelectorAll("*")]
                .filter((element) => {
                    const rect = element.getBoundingClientRect();
                    const overflowsRight = rect.right > window.innerWidth + 0.5;
                    const overflowsLeft = rect.left < -0.5;
                    return rect.width > 0 && (overflowsRight || overflowsLeft);
                })
                .map((element) => {
                    const suffix = element.id ? "#" + element.id : "";
                    return element.tagName.toLowerCase() + suffix;
                });
            return { viewport: window.innerWidth, document: doc.scrollWidth, offenders };
        }"""
    )
    return result["viewport"], result["document"], result["offenders"]


def test_ac2_phone_rows_reflow_into_labeled_stacks(phone_page: object, live_server: str) -> None:
    """At 390 px the single table stacks its seven labeled fields inside each row."""
    phone_page.goto(f"{live_server}/")  # type: ignore[attr-defined]
    phone_page.wait_for_selector("#cohorts tbody tr")  # type: ignore[attr-defined]

    viewport, document, offenders = horizontal_overflow(phone_page)
    assert document <= viewport, f"the phone page scrolls horizontally: {offenders}"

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
            const outside = cells.filter((cell) => {
                const leftOverflow = cell.left < rowRect.left - 0.5;
                const rightOverflow = cell.right > rowRect.right + 0.5;
                return leftOverflow || rightOverflow;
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
            return { outside: outside.length, overlaps };
        }"""
    )
    assert layout["outside"] == 0, "a phone cell leaves its cohort row"
    assert layout["overlaps"] == [], f"phone cells overlap: {layout['overlaps']}"

    first_cell = phone_page.locator("#cohorts tbody tr:first-child td").first  # type: ignore[attr-defined]
    assert first_cell.inner_text().strip() == "CT0000", (
        "the visible label must come from CSS, not from extra text in the cell"
    )


@pytest.mark.parametrize(
    "path",
    ["/?inn=deliberately&page=2", "/?inn=doesnotexist"],
    ids=["paginated", "empty"],
)
def test_ac2_phone_states_never_scroll_horizontally(
    phone_page: object, live_server: str, path: str
) -> None:
    """Filtered, paginated and empty phone states stay inside 390 CSS px."""
    phone_page.goto(f"{live_server}{path}")  # type: ignore[attr-defined]
    phone_page.wait_for_selector("#pagination")  # type: ignore[attr-defined]

    viewport, document, offenders = horizontal_overflow(phone_page)
    assert document <= viewport, f"{path} scrolls horizontally: {offenders}"


def test_ac4_empty_page_reset_is_keyboard_operable(phone_page: object, live_server: str) -> None:
    """Enter on the focused reset link returns to bare `/`."""
    phone_page.goto(f"{live_server}/?inn=doesnotexist")  # type: ignore[attr-defined]
    reset = phone_page.locator("#reset-filters")  # type: ignore[attr-defined]
    assert reset.is_visible()
    assert reset.inner_text().strip() == "Reset filters"

    reset.focus()
    phone_page.keyboard.press("Enter")  # type: ignore[attr-defined]
    phone_page.wait_for_url(re.compile(r"^http://127\.0\.0\.1:\d+/$"))  # type: ignore[attr-defined]


def test_ac4_empty_page_reset_is_touch_operable(phone_page: object, live_server: str) -> None:
    """A tap on the reset control returns to bare `/`."""
    phone_page.goto(f"{live_server}/?inn=doesnotexist")  # type: ignore[attr-defined]
    phone_page.locator("#reset-filters").tap()  # type: ignore[attr-defined]
    phone_page.wait_for_url(re.compile(r"^http://127\.0\.0\.1:\d+/$"))  # type: ignore[attr-defined]


@pytest.mark.parametrize("selector", PAGE_ONE_CONTROLS)
def test_ac5_phone_controls_reach_forty_four_pixels(
    phone_page: object, live_server: str, selector: str
) -> None:
    """Every enabled control on the first page measures at least 44 x 44 CSS px."""
    phone_page.goto(f"{live_server}/?inn=deliberately")  # type: ignore[attr-defined]
    box = phone_page.locator(selector).first.bounding_box()  # type: ignore[attr-defined]

    assert box is not None, f"{selector} is not rendered"
    assert box["width"] >= 44 and box["height"] >= 44, f"{selector} is {box}"


@pytest.mark.parametrize("selector", ["#pagination a", "#reset-filters"])
def test_ac5_phone_recovery_controls_reach_forty_four_pixels(
    phone_page: object, live_server: str, selector: str
) -> None:
    """Previous and the reset action are full tap targets on their own states."""
    path = "/?inn=doesnotexist" if selector == "#reset-filters" else "/?inn=deliberately&page=2"
    phone_page.goto(f"{live_server}{path}")  # type: ignore[attr-defined]
    box = phone_page.locator(selector).first.bounding_box()  # type: ignore[attr-defined]

    assert box is not None, f"{selector} is not rendered"
    assert box["width"] >= 44 and box["height"] >= 44, f"{selector} is {box}"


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

    viewport, document, offenders = horizontal_overflow(phone_page_dark)
    assert document <= viewport, f"the dark phone page scrolls horizontally: {offenders}"
    assert phone_page_dark.locator("#cohorts thead").is_hidden()  # type: ignore[attr-defined]
