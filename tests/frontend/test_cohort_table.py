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
from conftest import page_for

pytestmark = pytest.mark.browser

#: A filter that matches no cohort at all: empty page 1.
EMPTY_PAGE_ONE = "/cohorts?inn=doesnotexist"

#: A filter that matches one page of cohorts; page 5 is an empty later page.
EMPTY_LATER_PAGE = "/cohorts?inn=deliberately&page=5"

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
    "Trial arm",
    "Timepoint",
    "Assessment through (days)",
    "Patients analyzed",
    "ADA+ patients",
    "ADA rate (%)",
    "Details",
)


def layout_report(page: Any) -> Any:
    """Return viewport, document width, viewport offenders and intrinsic overflows.

    An "offender" is an element whose border box leaves the viewport. An
    "intrinsic overflow" is an element whose own scroll width exceeds its client
    width, i.e. a nested content region that clips or scrolls inside the page.

    The one exception is the deliberately clipped phone heading row: its 1 x 1
    absolutely positioned `thead` is verified separately for clipping and for
    accessibility exposure (`test_ac8`), so its descendants are not reported as
    visible content that overflows. This is a narrow subtree exception, not a
    blanket exemption for `overflow: hidden`.
    """
    return page.evaluate(  # type: ignore[attr-defined]
        """() => {
            const name = (element) => element.tagName.toLowerCase()
                + (element.id ? "#" + element.id : "");
            const clippedHeadingRoot = (() => {
                const head = document.querySelector("#cohorts thead");
                if (!head) return null;
                const rect = head.getBoundingClientRect();
                const style = getComputedStyle(head);
                const clipped = rect.width <= 1 && rect.height <= 1
                    && style.position === "absolute"
                    && (style.overflow === "hidden" || style.clipPath !== "none");
                return clipped ? head : null;
            })();
            const inClippedHeading = (element) =>
                clippedHeadingRoot !== null
                && (element === clippedHeadingRoot || clippedHeadingRoot.contains(element));
            const offenders = [];
            const intrinsic = [];
            for (const element of document.body.querySelectorAll("*")) {
                const rect = element.getBoundingClientRect();
                if (rect.width === 0 && rect.height === 0) continue;
                if (rect.right > window.innerWidth + 0.5 || rect.left < -0.5) {
                    offenders.push(name(element));
                }
                if (inClippedHeading(element)) continue;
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
                // Closed disclosure content is not visible; Chromium can still
                // return rectangles for collapsed descendants, so a closed
                // Details cell is measured through its visible summary only.
                const details = cell.querySelector("details");
                const target = details && !details.open ? cell.querySelector("summary") : cell;
                range.selectNodeContents(target || cell);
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


def label_probe(page: Any) -> list[dict[str, Any]]:
    """Return the computed `::before` content of the first row split into parts.

    The CSS declares `content: "Trial ID" / ""`; the CSSOM serializes that as
    `"Trial ID" / ""` on engines that support alternate text. The visible string
    and the (empty) text alternative are therefore compared separately instead
    of stripping every quote from the whole computed value.
    """
    return page.evaluate(  # type: ignore[attr-defined]
        """() => [...document.querySelectorAll("#cohorts tbody tr:first-child td")]
            .map((cell) => {
                const content = getComputedStyle(cell, "::before").content;
                const separator = content.indexOf(" / ");
                const visible = separator === -1 ? content : content.slice(0, separator);
                const alternative = separator === -1 ? null : content.slice(separator + 3);
                const unquote = (value) => value.replace(/^"|"$/g, "");
                return {
                    content,
                    visible: unquote(visible),
                    alternative: alternative === null ? null : unquote(alternative),
                };
            })"""  # noqa: E501
    )


def native_accessibility_nodes(page: Any) -> list[dict[str, Any]]:
    """Return the Chromium engine accessibility tree for the page.

    `Accessibility.getFullAXTree` is the browser's own accessibility data, not
    Playwright's injected, DOM-derived `aria_snapshot`. It shows the roles and
    names assistive technology receives after the table/row/cell `display`
    changes and after the alternated CSS label text is resolved.

    Chromium does not expose the per-cell `headers` relation as a node
    property in this tree, so the eleven header pointers are asserted on the DOM
    separately and are not claimed as native relation evidence.
    """
    session = page.context.new_cdp_session(page)  # type: ignore[attr-defined]
    try:
        session.send("Accessibility.enable")
        return session.send("Accessibility.getFullAXTree")["nodes"]
    finally:
        session.detach()


def role_of(node: dict[str, Any]) -> str | None:
    """Return the accessibility role value of a CDP accessibility node."""
    return (node.get("role") or {}).get("value")


def name_of(node: dict[str, Any]) -> str:
    """Return the accessible name value of a CDP accessibility node."""
    return (node.get("name") or {}).get("value") or ""


def descendants(
    nodes_by_id: dict[int, dict[str, Any]], node: dict[str, Any]
) -> list[dict[str, Any]]:
    """Return all exposed descendants of an accessibility node."""
    found: list[dict[str, Any]] = []
    stack = list(node.get("childIds") or [])
    while stack:
        child = nodes_by_id.get(stack.pop())
        if child is None:
            continue
        if not child.get("ignored", False):
            found.append(child)
        stack.extend(child.get("childIds") or [])
    return found


def table_accessibility(
    page: Any,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[int, dict[str, Any]]]:
    """Return the single exposed `table` node, its descendants and the index."""
    nodes = native_accessibility_nodes(page)
    nodes_by_id = {
        node["nodeId"]: node
        for node in nodes
        # Keep ignored intermediates so the traversal can still reach children.
    }
    tables = [node for node in nodes if not node.get("ignored", False) and role_of(node) == "table"]
    assert len(tables) == 1, f"expected exactly one exposed table, got {len(tables)}"
    table = tables[0]
    return table, descendants(nodes_by_id, table), nodes_by_id


def boxes_overlap(first: dict[str, float], second: dict[str, float]) -> bool:
    """Return whether two rectangles intersect by more than half a CSS px."""
    return (
        first["left"] < second["right"] - 0.5
        and second["left"] < first["right"] - 0.5
        and first["top"] < second["bottom"] - 0.5
        and second["top"] < first["bottom"] - 0.5
    )


def test_ac2_phone_rows_reflow_into_labeled_stacks(phone_page: object, live_server: str) -> None:
    """At 390 px the single table stacks its eleven labeled fields inside each row."""
    phone_page.goto(f"{live_server}/cohorts")  # type: ignore[attr-defined]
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
    row = geometry["row"]
    assert len(cells) == 11
    for index, cell in enumerate(cells):
        # Every cell stays inside the cohort row on both axes; a cell may not
        # escape its row just because it still fits in the viewport.
        assert cell["left"] >= row["left"] - 0.5, f"cell {index + 1} leaves its row"
        assert cell["right"] <= row["right"] + 0.5, f"cell {index + 1} leaves its row"
        assert cell["top"] >= row["top"] - 0.5, f"cell {index + 1} leaves its row"
        assert cell["bottom"] <= row["bottom"] + 0.5, f"cell {index + 1} leaves its row"
        assert cell["textRects"], f"cell {index + 1} renders no text"
        for text_rect in cell["textRects"]:
            assert text_rect["right"] - text_rect["left"] > 0, (
                f"cell {index + 1} has an empty text rectangle"
            )
            assert text_rect["bottom"] - text_rect["top"] > 0, (
                f"cell {index + 1} has an empty text rectangle"
            )
            assert text_rect["left"] >= cell["left"] - 0.5, "text leaves its own cell"
            assert text_rect["right"] <= cell["right"] + 0.5, "text leaves its own cell"
            assert text_rect["top"] >= cell["top"] - 0.5, "text leaves its own cell"
            assert text_rect["bottom"] <= cell["bottom"] + 0.5, "text leaves its own cell"
            assert text_rect["left"] >= -0.5
            assert text_rect["right"] <= geometry["innerWidth"] + 0.5
        assert cell["scrollWidth"] <= cell["clientWidth"] + 1, (
            f"cell {index + 1} clips its own text"
        )

    # Indication (3), route (4), trial arm (5) and timepoint (6) each take one
    # full-width lane of the row.
    full_width = (row["right"] - row["left"]) - 40
    for index in (2, 3, 4, 5):
        assert abs(cells[index]["left"] - cells[0]["left"]) <= 0.5
        assert cells[index]["right"] - cells[index]["left"] >= full_width, (
            f"field {index + 1} is not full width"
        )
    # The arm and timepoint lanes are independent: each starts its own line.
    assert cells[3]["top"] >= cells[2]["bottom"] - 0.5, "route does not start a new line"
    assert cells[4]["top"] >= cells[3]["bottom"] - 0.5, "trial arm does not start a new line"
    assert cells[5]["top"] >= cells[4]["bottom"] - 0.5, "timepoint does not start a new line"

    # The three long controlled values must wrap, not sit on one clipped line.
    for index in (1, 2, 3):
        assert len(cells[index]["textRects"]) >= 2, (
            f"field {index + 1} does not wrap its long value"
        )

    # Assessment days, patients analyzed, ADA+ and rate share one numeric row
    # and a common baseline below their labels.
    numeric = (6, 7, 8, 9)
    for index in numeric:
        assert cells[index]["top"] >= cells[5]["bottom"] - 0.5, (
            f"numeric field {index + 1} does not start below the timepoint lane"
        )
    baselines = {round(cells[index]["bottom"], 1) for index in numeric}
    assert len(baselines) == 1, f"numeric values do not share a baseline: {baselines}"

    overlaps = [
        (first, second)
        for first in range(len(cells))
        for second in range(first + 1, len(cells))
        if boxes_overlap(cells[first], cells[second])
    ]
    assert overlaps == [], f"phone cells overlap: {overlaps}"

    labels = label_probe(phone_page)
    assert tuple(label["visible"] for label in labels) == FIELD_LABELS
    for index, label in enumerate(labels):
        assert label["alternative"] == "", (
            f"field {index + 1} repeats its label in the accessible name: {label['content']}"
        )

    first_cell = phone_page.locator("#cohorts tbody tr:first-child td").first  # type: ignore[attr-defined]
    assert first_cell.inner_text().strip() == "CT0000", (
        "the visible label must come from CSS, not from extra text in the cell"
    )


def test_ac2_phone_table_keeps_roles_headers_and_no_duplicate_labels(
    phone_page: object, live_server: str
) -> None:
    """The reflowed table stays one semantic table with eleven exposed headers.

    Each cell's accessible name is its value only: the repeated CSS label must
    not be added a second time to the name the `headers` association already
    exposes.
    """
    phone_page.goto(f"{live_server}/cohorts")  # type: ignore[attr-defined]
    phone_page.wait_for_selector("#cohorts tbody tr")  # type: ignore[attr-defined]

    header_ids = phone_page.evaluate(  # type: ignore[attr-defined]
        """() => [...document.querySelectorAll("#cohorts thead th")]
            .map((header) => header.id)"""
    )
    cell_headers = phone_page.evaluate(  # type: ignore[attr-defined]
        """() => [...document.querySelectorAll("#cohorts tbody tr:first-child td")]
            .map((cell) => cell.getAttribute("headers"))"""
    )
    assert len(header_ids) == 11
    assert cell_headers == header_ids

    resolved = phone_page.evaluate(  # type: ignore[attr-defined]
        """() => [...document.querySelectorAll("#cohorts tbody tr:first-child td")]
            .map((cell) => {
                const header = document.getElementById(cell.getAttribute("headers"));
                return header ? header.textContent.trim() : null;
            })"""
    )
    assert tuple(resolved) == FIELD_LABELS

    snapshot_table, table_nodes, nodes_by_id = table_accessibility(phone_page)
    assert role_of(snapshot_table) == "table"

    # Native accessibility evidence (Chromium engine tree): the eleven exposed
    # column headers and the body rows are descendants of the single table, and
    # each exposed cell is named by its value only. The CDP node list is not in
    # document order, so names are compared as a multiset; the document order
    # itself is asserted through the DOM `headers` associations above.
    columnheaders = [node for node in table_nodes if role_of(node) == "columnheader"]
    header_names = [name_of(node) for node in columnheaders]
    assert len(header_names) == 11, header_names
    assert sorted(header_names) == sorted(FIELD_LABELS), header_names

    rows = [node for node in table_nodes if role_of(node) == "row"]
    assert rows, "the exposed table has no row"
    row_cells: list[list[dict[str, Any]]] = []
    for row in rows:
        cells = [
            node for node in descendants(nodes_by_id, row) if role_of(node) in {"cell", "gridcell"}
        ]
        if cells:
            assert len(cells) == 11, [name_of(node) for node in cells]
            row_cells.append(cells)
    assert row_cells, "no exposed row contains the eleven cells"

    values = phone_page.evaluate(  # type: ignore[attr-defined]
        """() => [...document.querySelectorAll("#cohorts tbody tr:first-child td")]
            .map((cell) => cell.textContent.trim())"""
    )
    assert len(values) == 11
    first_row = [cells for cells in row_cells if any(name_of(node) == values[0] for node in cells)]
    assert len(first_row) == 1, f"the first cohort row is not exposed exactly once: {values[0]}"
    body_cells = first_row[0]
    assert values[0] == "CT0000"

    # The Details cell is identified by its header association, not by its
    # position in the engine list. Chromium exposes the summary's accessible
    # name, which is expected to be the exact row-specific disclosure name.
    details_identity = phone_page.evaluate(  # type: ignore[attr-defined]
        """() => {
            const cell = document.querySelector(
                '#cohorts tbody tr:first-child td[headers="col-details"]'
            );
            const firstCell = document.querySelector("#cohorts tbody tr:first-child td");
            const details = cell ? cell.querySelector("details") : null;
            const summary = cell ? cell.querySelector("summary") : null;
            return {
                detailsId: details ? details.id : null,
                summaries: cell ? cell.querySelectorAll("summary").length : 0,
                summaryText: summary ? summary.textContent.trim() : null,
                trial: firstCell ? firstCell.textContent.trim() : null,
            };
        }"""
    )
    assert details_identity["summaries"] == 1, details_identity
    assert details_identity["summaryText"] == "Details", details_identity
    ordinal_match = re.fullmatch(r"cohort-row-(\d+)", details_identity["detailsId"])
    assert ordinal_match is not None, details_identity
    expected_name = (
        f"Row details for {details_identity['trial']}, record {int(ordinal_match.group(1))}"
    )
    details_names = [
        name_of(node)
        for node in body_cells
        if name_of(node).startswith(f"Row details for {details_identity['trial']}, record ")
    ]
    assert details_names == [expected_name], details_names

    # The other ten cells keep the exact value-only multiset and the no-CSS-
    # label predicate.
    other_values = values[:10]
    other_names = [name for name in (name_of(node) for node in body_cells) if name in other_values]
    assert sorted(other_names) == sorted(other_values), (
        "each exposed cell name must be its value only, without the repeated CSS label"
    )
    for label in FIELD_LABELS:
        assert not any(
            name.startswith(f"{label} ") and name != label
            for name in (name_of(node) for node in body_cells if name_of(node) != expected_name)
        ), f"the label {label!r} leaked into an accessible cell name"


@pytest.mark.parametrize(
    "path",
    ["/cohorts?inn=deliberately&page=2", EMPTY_PAGE_ONE],
    ids=["paginated", "empty"],
)
def test_ac2_phone_states_never_scroll_horizontally(
    phone_page: object, live_server: str, path: str
) -> None:
    """Filtered, paginated and empty phone states stay inside 390 CSS px."""
    phone_page.goto(f"{live_server}{path}")  # type: ignore[attr-defined]
    # An empty successful page keeps an empty `<nav id="pagination">` with no
    # links, so it has no visible box; wait for attachment, not visibility.
    phone_page.wait_for_selector("#pagination", state="attached")  # type: ignore[attr-defined]
    if path == EMPTY_PAGE_ONE:
        phone_page.wait_for_selector("#empty")  # type: ignore[attr-defined]
        assert phone_page.locator("#pagination a").count() == 0  # type: ignore[attr-defined]
        assert phone_page.locator("#cohorts tbody tr").count() == 0  # type: ignore[attr-defined]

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
    phone_page.wait_for_url(re.compile(r"^http://127\.0\.0\.1:\d+/cohorts$"))  # type: ignore[attr-defined]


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
    phone_page.wait_for_url(re.compile(r"^http://127\.0\.0\.1:\d+/cohorts$"))  # type: ignore[attr-defined]


def test_ac4_later_empty_previous_keeps_the_filters_and_decrements(
    phone_page: object, live_server: str
) -> None:
    """The one link on a later empty page steps back one page with the filter.

    The controlled fixture has 60 matching cohorts and a page size of 50, so
    page 4 (after stepping back from page 5) is still empty. The test therefore
    asserts the exact query and the empty state, not a populated row.
    """
    phone_page.goto(f"{live_server}{EMPTY_LATER_PAGE}")  # type: ignore[attr-defined]
    links = phone_page.locator("#pagination a")  # type: ignore[attr-defined]
    assert links.count() == 1
    previous = links.first
    assert previous.inner_text().strip() == "Previous"
    href = previous.get_attribute("href")
    assert href is not None and "inn=deliberately" in href and "page=4" in href

    previous_box = previous.bounding_box()
    assert previous_box is not None, "Previous is not rendered"
    assert previous_box["width"] >= 44 and previous_box["height"] >= 44, (
        f"Previous on a later empty page is {previous_box}"
    )
    before = {
        "previous": previous_box,
        "reset": phone_page.locator("#reset-filters").bounding_box(),  # type: ignore[attr-defined]
    }
    assert all(box is not None for box in before.values()), before
    assert_no_overlap(before)  # type: ignore[arg-type]

    tap_near_edge(phone_page, previous)
    phone_page.wait_for_url(  # type: ignore[attr-defined]
        re.compile(r"^http://127\.0\.0\.1:\d+/cohorts\?inn=deliberately&page=4$")
    )
    assert phone_page.locator("#cohorts tbody tr").count() == 0  # type: ignore[attr-defined]
    assert phone_page.locator("#empty").is_visible()  # type: ignore[attr-defined]
    assert phone_page.locator("#reset-filters").is_visible()  # type: ignore[attr-defined]


def test_ac4_populated_previous_after_empty_page_arrives_with_rows(
    phone_page: object, live_server: str
) -> None:
    """Stepping back from an empty page 3 lands on populated page 2 with its rows."""
    phone_page.goto(f"{live_server}/cohorts?inn=deliberately&page=3")  # type: ignore[attr-defined]
    previous = phone_page.locator("#pagination a").first  # type: ignore[attr-defined]
    assert previous.inner_text().strip() == "Previous"
    href = previous.get_attribute("href")
    assert href is not None and "inn=deliberately" in href and "page=2" in href

    tap_near_edge(phone_page, previous)
    phone_page.wait_for_url(  # type: ignore[attr-defined]
        re.compile(r"^http://127\.0\.0\.1:\d+/cohorts\?inn=deliberately&page=2$")
    )
    phone_page.wait_for_selector("#cohorts tbody tr")  # type: ignore[attr-defined]
    assert phone_page.locator("#cohorts tbody tr").count() == 10  # type: ignore[attr-defined]
    assert phone_page.locator("#empty").count() == 0  # type: ignore[attr-defined]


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
    phone_page.goto(f"{live_server}/cohorts?inn=deliberately")  # type: ignore[attr-defined]
    boxes = control_boxes(phone_page, PAGE_ONE_CONTROLS)

    for selector, box in boxes.items():
        assert box["width"] >= 44 and box["height"] >= 44, f"{selector} is {box}"
    assert_no_overlap(boxes)


@pytest.mark.parametrize(
    "path", [EMPTY_PAGE_ONE, EMPTY_LATER_PAGE], ids=["empty-page-1", "empty-later-page"]
)
def test_ac5_phone_reset_reaches_forty_four_pixels(
    phone_page: object, live_server: str, path: str
) -> None:
    """The reset action is a full tap target on both distinct empty states."""
    phone_page.goto(f"{live_server}{path}")  # type: ignore[attr-defined]
    box = phone_page.locator("#reset-filters").bounding_box()  # type: ignore[attr-defined]

    assert box is not None, "#reset-filters is not rendered"
    assert box["width"] >= 44 and box["height"] >= 44, f"#reset-filters is {box}"


@pytest.mark.parametrize("field_id", ["inn", "indication", "route"])
def test_ac5_filter_input_activates_from_its_edge(
    phone_page: object, live_server: str, field_id: str
) -> None:
    """Tapping the edge of the INN input or either native select focuses it."""
    phone_page.goto(f"{live_server}/cohorts")  # type: ignore[attr-defined]
    field = phone_page.locator(f"#{field_id}")  # type: ignore[attr-defined]
    tap_near_edge(phone_page, field)
    focused = phone_page.evaluate(  # type: ignore[attr-defined]
        "() => document.activeElement && document.activeElement.id"
    )
    assert focused == field_id


def test_ac5_pagination_activates_from_its_edge(phone_page: object, live_server: str) -> None:
    """Tapping the edge of `Next` still advances one page."""
    phone_page.goto(f"{live_server}/cohorts?inn=deliberately")  # type: ignore[attr-defined]
    tap_near_edge(phone_page, phone_page.locator("#pagination a").first)  # type: ignore[attr-defined]
    phone_page.wait_for_url(re.compile(r"page=2"))  # type: ignore[attr-defined]


def test_ac6_missing_values_stay_a_dash_on_the_phone(phone_page: object, live_server: str) -> None:
    """The first controlled cohort renders the dash for its two missing values."""
    phone_page.goto(f"{live_server}/cohorts")  # type: ignore[attr-defined]
    cells = phone_page.locator("#cohorts tbody tr:first-child td")  # type: ignore[attr-defined]

    assert cells.nth(8).inner_text().strip() == "\u2013"
    assert cells.nth(9).inner_text().strip() == "\u2013"
    for index in (8, 9):
        assert cells.nth(index).inner_text().strip() not in {"0", "0.0", "None", "nan"}


#: Intermediate desktop widths of the CSS-06 Details-cell containment check.
CSS06_WIDTHS = (901, 960, 1023)


def details_geometry(page: Any) -> dict[str, Any]:
    """Return the closed or open geometry of the first row's Details cell."""
    return page.evaluate(  # type: ignore[attr-defined]
        """() => {
            const rect = (element) => {
                const box = element.getBoundingClientRect();
                return {
                    left: box.left, right: box.right, top: box.top, bottom: box.bottom,
                    width: box.width, height: box.height,
                };
            };
            const cell = document.querySelector(
                '#cohorts tbody tr:first-child td[headers="col-details"]'
            );
            const details = cell.querySelector("details");
            const summary = cell.querySelector("summary");
            const dl = cell.querySelector("dl");
            return {
                row: rect(cell.parentElement),
                table: rect(document.querySelector("#cohorts")),
                cell: rect(cell),
                summary: rect(summary),
                dl: dl ? rect(dl) : null,
                summaryText: summary.textContent.trim(),
                open: details.open,
                cellScroll: cell.scrollWidth,
                cellClient: cell.clientWidth,
                summaryScroll: summary.scrollWidth,
                summaryClient: summary.clientWidth,
                documentScroll: document.documentElement.scrollWidth,
                documentClient: document.documentElement.clientWidth,
            };
        }"""
    )


@pytest.mark.parametrize("engine_name", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", CSS06_WIDTHS)
def test_css06_details_cell_holds_closed_and_open_content(
    request: Any, open_page: Any, live_server: str, engine_name: str, scheme: str, width: int
) -> None:
    """The Details cell and its native disclosure never leave the table.

    Spec 007 CSS-06: across 901-1023 CSS px, in both pinned engines and both
    themes, the closed summary and the opened content stay inside the cell and
    the document does not scroll horizontally. Overflow is never hidden to pass.
    """
    engine = request.getfixturevalue("browser" if engine_name == "chromium" else "webkit_browser")
    page = page_for(engine, open_page, scheme, viewport={"width": width, "height": 900})
    page.goto(f"{live_server}/cohorts")
    page.wait_for_selector("#cohorts tbody tr")
    status = page.evaluate(
        "async () => { await document.fonts.ready; return document.fonts.status; }"
    )
    assert status == "loaded", "the measured widths require the loaded site font"

    closed = details_geometry(page)
    assert closed["summaryText"] == "Details"
    assert closed["open"] is False
    for name in ("summary", "cell"):
        assert closed[name]["left"] >= closed["row"]["left"] - 0.5, f"{name} leaves the row"
        assert closed[name]["right"] <= closed["row"]["right"] + 0.5, f"{name} leaves the row"
    assert closed["summary"]["left"] >= closed["cell"]["left"] - 0.5
    assert closed["summary"]["right"] <= closed["cell"]["right"] + 0.5
    assert closed["cellScroll"] <= closed["cellClient"] + 1, "the closed cell clips or overflows"
    assert closed["summaryScroll"] <= closed["summaryClient"] + 1, "the summary overflows"
    assert closed["documentScroll"] <= closed["documentClient"] + 1, (
        "the document scrolls horizontally"
    )

    page.locator('#cohorts tbody tr:first-child td[headers="col-details"] summary').click()
    page.wait_for_selector('#cohorts tbody tr:first-child td[headers="col-details"] details[open]')
    opened = details_geometry(page)
    assert opened["open"] is True
    assert opened["cell"]["left"] >= opened["row"]["left"] - 0.5
    assert opened["cell"]["right"] <= opened["row"]["right"] + 0.5
    for name in ("summary", "dl"):
        assert opened[name]["left"] >= opened["cell"]["left"] - 0.5, f"open {name} leaves the cell"
        assert opened[name]["right"] <= opened["cell"]["right"] + 0.5, (
            f"open {name} leaves the cell"
        )
    assert opened["documentScroll"] <= opened["documentClient"] + 1, (
        "the opened disclosure makes the document scroll horizontally"
    )
    assert page.evaluate(
        """() => {
            const cell = document.querySelector(
                '#cohorts tbody tr:first-child td[headers="col-details"]'
            );
            return [...cell.querySelectorAll("dt, dd")].every((node) => {
                const box = node.getBoundingClientRect();
                const cellBox = cell.getBoundingClientRect();
                return box.left >= cellBox.left - 0.5 && box.right <= cellBox.right + 0.5;
            });
        }"""
    ), "visible opened content escapes its cell"
    print(
        "CSS-06 EVIDENCE "
        f"engine={engine_name} scheme={scheme} width={width} "
        f"cell=({closed['cell']['width']:.1f}x{closed['cell']['height']:.1f}) "
        f"summary={closed['summary']['width']:.1f} "
        f"overflow=({closed['cellScroll'] - closed['cellClient']},"
        f"{closed['summaryScroll'] - closed['summaryClient']},"
        f"{closed['documentScroll'] - closed['documentClient']}) "
        f"open_cell=({opened['cell']['width']:.1f}x{opened['cell']['height']:.1f})"
    )


def test_ac8_dark_phone_page_keeps_the_reflow(phone_page_dark: object, live_server: str) -> None:
    """The dark scheme renders the same stacked table without horizontal scroll."""
    phone_page_dark.goto(f"{live_server}/cohorts")  # type: ignore[attr-defined]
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
            return {
                display: computed.display,
                visibility: computed.visibility,
                position: computed.position,
                overflow: computed.overflow,
            };
        }"""
    )
    assert style["display"] != "none" and style["visibility"] != "hidden", (
        "clipping must keep the header row in the accessibility tree"
    )
    assert style["position"] == "absolute" and style["overflow"] == "hidden", (
        "the heading row must be clipped by its own box, not removed"
    )
    table, table_nodes, _ = table_accessibility(phone_page_dark)
    assert role_of(table) == "table"
    columnheaders = [node for node in table_nodes if role_of(node) == "columnheader"]
    header_names = [name_of(node) for node in columnheaders]
    assert len(header_names) == 11, header_names
    assert sorted(header_names) == sorted(FIELD_LABELS), (
        "the clipped heading row must stay exposed as eleven column headers"
    )
