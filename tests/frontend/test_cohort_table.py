"""Pinned browser scenarios for the spec 003 cohort table (slice 3).

These tests exercise the rendered phone table on a touch-enabled emulated
390 x 844 profile: AC2 reflow, AC4 empty-state recovery, AC5 hit areas and the
missing data rendering. They need the pinned Playwright runner of spec 003 and
are therefore marked `browser`; the offline gate never collects this directory.

The full profile/state/scheme matrix, the 360 / 320 CSS px accessibility probes
and the resource inventory belong to the spec 003 slice 4 verification suite.
"""

from __future__ import annotations

import json
import re
import warnings
from collections.abc import Iterator
from typing import Any

import pytest
from conftest import engine_fixture, focus_and_wait_in_viewport, page_for, phone_page_for

pytestmark = pytest.mark.browser

#: Every integer desktop width of the CSS-06 Details-cell containment check.
CSS06_WIDTHS = tuple(range(901, 1024))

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


def backend_node_id(page: Any, selector: str) -> int:
    """Return Chromium's backend DOM node id for the first node matching `selector`."""
    session = page.context.new_cdp_session(page)  # type: ignore[attr-defined]
    try:
        root = session.send("DOM.getDocument")["root"]["nodeId"]
        node = session.send("DOM.querySelector", {"nodeId": root, "selector": selector})
        assert node["nodeId"], f"no DOM node matches {selector!r}"
        described = session.send("DOM.describeNode", {"nodeId": node["nodeId"]})
        return int(described["node"]["backendNodeId"])
    finally:
        session.detach()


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

    wait_for_loaded_fonts(phone_page)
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

    # The Details cell is identified independently of its accessible name: the
    # DOM cell associated with the Details header is mapped to its engine
    # accessibility node by backend DOM node id, never by CDP array position or
    # by a name prefix. The expected name comes from the controlled fixture
    # (first source record of CT0000), not from any emitted DOM attribute.
    expected_details_name = "Row details for CT0000, record 1"
    details_selector = '#cohorts tbody tr:first-child td[headers="col-details"]'
    details_backend = backend_node_id(phone_page, details_selector)
    details_nodes = [node for node in body_cells if node.get("backendDOMNodeId") == details_backend]
    assert len(details_nodes) == 1, [
        (name_of(node), node.get("backendDOMNodeId")) for node in body_cells
    ]
    details_node = details_nodes[0]
    assert role_of(details_node) in {"cell", "gridcell"}, role_of(details_node)
    assert name_of(details_node) == expected_details_name, name_of(details_node)

    # Exactly one visible native summary in that cell carries the exact visible
    # text `Details` and the exact independently expected accessible name.
    from playwright.sync_api import expect as expect_locator

    summary = phone_page.locator(f"{details_selector} summary")  # type: ignore[attr-defined]
    expect_locator(summary).to_have_count(1)
    expect_locator(summary).to_be_visible()
    assert summary.inner_text().strip() == "Details"
    expect_locator(summary).to_have_accessible_name(expected_details_name)

    # Every other exposed cell keeps the exact value-only multiset and the
    # no-CSS-label predicate; nothing else is exempt.
    other_cell_names = [name_of(node) for node in body_cells if node is not details_node]
    assert sorted(other_cell_names) == sorted(values[:10]), other_cell_names
    for label in FIELD_LABELS:
        assert not any(
            name.startswith(f"{label} ") and name != label for name in other_cell_names
        ), f"the label {label!r} leaked into an accessible cell name"
        assert not (
            name_of(details_node).startswith(f"{label} ") and name_of(details_node) != label
        ), f"the label {label!r} leaked into the Details cell name"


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

    wait_for_loaded_fonts(phone_page)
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


# ---------------------------------------------------------------------------
# Pinned-data witness (approved r4g measurements) and desktop geometry
# ---------------------------------------------------------------------------

#: The pinned 1,757-character, six-line dosing witness of the open-row mockup.
LONG_DOSING_WITNESS = (
    "Atezo-g-benda: atezolizumab 840 milligrams (mg) intravenously (iv) on days 1 and 15 of "
    "cycles 2-6, during induction treatment, followed by 840 mg iv on days 1 and 2 of each "
    "month, starting with month 1, during maintenance treatment. atezo-g-chop: atezolizumab "
    "1200 mg iv on day 1 cycles 2-6, during induction treatment, followed by 840 mg iv on "
    "days 1 and 2 of each month, starting with month 1. atezo-r-chop: atezolizumab 1200 mg "
    "iv on day 1 cycles 2-8, during induction treatment, followed by 1200 mg iv on day 1 of "
    "cycles 9-25\n"
    "cyclophosphamide will be administered at a dose of 750 mg/m2 iv on day 1 of cycle 1-6/8, "
    "during induction treatment\n"
    "doxorubicin will be administered at a dose of 50 mg/m2 iv on day 1 of cycle 1-6/8, "
    "during induction treatment\n"
    "atezo-g-benda: obinutuzumab will be administered at a dose of 1000 mg iv on days 1, 8, "
    "and 15 of cycle 1 and 1000 mg iv on day 1 of cycles 2-6, during induction treatment, "
    "followed by 1000 mg iv on day 1 of every other month, starting with month 1, during "
    "maintenance treatment. atezo-g-chop: obinutuzumab will be administered at a dose of "
    "1000 mg iv on days 1, 8, and 15 of cycle 1 and 1000 mg iv on day 1 of cycles 2-6 during "
    "induction treatment, followed by 1000 mg iv on day 1 of every other month, starting "
    "with month 1 during maintenance treatment\n"
    "prednisone will be administered at a dose of 40 mg/m2 orally on days 1-5 of cycle 1-6/8, "
    "during induction treatment. prednisolone may be given if prednisone is unavailable. "
    "the 40 mg/m2 dose of prednisone on day 1 will be replaced by oral corticosteroids given "
    "as premedication on day 1 of cycle 1 (and subsequent cycles)\n"
    "vincristine will be administered at a dose of 1.4 mg/m2 (maximum 2 mg) iv on day 1 of "
    "cycle 1-6/8, during induction treatment"
)

#: The 13 measured indication categories and 6 routes of the pinned dataset.
MEASURED_INDICATIONS = (
    "Blood Disorders",
    "Cancer and neoplasms",
    "Cardiovascular",
    "Healthy Volunteer",
    "Infectious diseases",
    "Inflammation and autoimmunity",
    "Metobolic and endocrine disorders",
    "Musculoskeletal",
    "Neurological",
    "Non-inflammatory respiratory diseases",
    "Non-inflammatory skin diseases",
    "Renal and urogenital",
    "Unspecified",
)
MEASURED_ROUTES = (
    "Intramuscular",
    "Intravenous",
    "Not Applicable",
    "Ophthalmic",
    "Subcutaneous",
    "Subcutaneous or Intravenous",
)

#: The five named 1024 px pointer rows of the approved width-check mockup and
#: the open-row dosing witness, with their 1-based source ordinals.
WITNESS_ROWS: tuple[dict[str, Any], ...] = (
    {
        "row_id": "CT0617_A1_001",
        "trial_id": "CT0617",
        "inn": "A-dmDT390-bisFV",
        "indication": "Cancer and neoplasms",
        "route": "Intravenous",
        "analyzed": 30,
        "positive": 30,
        "rate": 100.0,
        "arm": "A-dmdt390-bisfv (ucht1) 2.5 \u2013 11.25 \u03bcg/kg",
        "timepoint": "Treatment period - day 4",
        "horizon": "4",
        "dosing": "2.5 \u2013 11.25 \u03bcg/kg over 15 minutes",
        "assay": "Not reported",
        "ordinal": 1,
    },
    {
        "row_id": "CT0003_A1_002",
        "trial_id": "CT0003",
        "inn": "Adalimumab",
        "indication": "Inflammation and autoimmunity",
        "route": "Subcutaneous",
        "analyzed": 513,
        "positive": 52,
        "rate": 10.1,
        "arm": "Experimental: adalimumab",
        "timepoint": "Period r-retreatment-week 0",
        "horizon": "0",
        "dosing": "Adalimumab 40 mg eow sc (after an 80 mg initial dose)",
        "assay": (
            "For immunogenicity, a subject was considered to be AAA+ if the subject had at "
            "least 1 AAA+ sample"
        ),
        "ordinal": 286,
    },
    {
        "row_id": "CT0003_A1_003",
        "trial_id": "CT0003",
        "inn": "Adalimumab",
        "indication": "Inflammation and autoimmunity",
        "route": "Subcutaneous",
        "analyzed": 482,
        "positive": 11,
        "rate": 2.3,
        "arm": "Experimental: adalimumab",
        "timepoint": "Period r-retreatment-week 16",
        "horizon": "112",
        "dosing": "Adalimumab 40 mg eow sc (after an 80 mg initial dose)",
        "assay": (
            "For immunogenicity, a subject was considered to be AAA+ if the subject had at "
            "least 1 AAA+ sample"
        ),
        "ordinal": 1541,
    },
    {
        "row_id": "CT0003_A1_001",
        "trial_id": "CT0003",
        "inn": "Adalimumab",
        "indication": "Inflammation and autoimmunity",
        "route": "Subcutaneous",
        "analyzed": 590,
        "positive": 11,
        "rate": 1.9,
        "arm": "Experimental: adalimumab",
        "timepoint": "Period w-withdrawal",
        "horizon": "2240",
        "dosing": (
            "Period w was at maximum a 52-week period of withdrawal from adalimumab "
            "therapy until relapse (pga >=3)"
        ),
        "assay": (
            "For immunogenicity, a subject was considered to be AAA+ if the subject had at "
            "least 1 AAA+ sample"
        ),
        "ordinal": 3317,
    },
    {
        "row_id": "CT0107_A1_002",
        "trial_id": "CT0107",
        "inn": "Adalimumab",
        "indication": "Inflammation and autoimmunity",
        "route": "Subcutaneous",
        "analyzed": 25,
        "positive": 4,
        "rate": 24.0,
        "arm": "Experimental: adalimumab",
        "timepoint": "Treatment period, week 24",
        "horizon": "168",
        "dosing": (
            "Participants received adalimumab administered subcutaneously every other week, "
            "with dosage determined by body weight at study entry (20 mg for children "
            "weighing less than 30 kg, 40 mg for children weighing 30 kg or more)"
        ),
        "assay": (
            "Serum samples with adalimumab concentration below 2 mcg/mL were selected for "
            "AAA analyses. Samples were considered AAA positive if the measured AAA "
            "concentration was above 20 ng/mL. A subject was considered to be AAA positive "
            "if the subject had at least one AAA positive sample observed within 30 days "
            "following the subjects last adalimumab dose"
        ),
        "ordinal": 1965,
    },
    {
        "row_id": "CT0443_A2_003",
        "trial_id": "CT0443",
        "inn": "Atezolizumab",
        "indication": "Cancer and neoplasms",
        "route": "Intravenous",
        "analyzed": 2,
        "positive": 0,
        "rate": 0.0,
        "arm": "Experimental: atezo-g-chop (safety run-in phase)",
        "timepoint": "Treatment period- atezolizumab day 120 follow up",
        "horizon": "120",
        "dosing": LONG_DOSING_WITNESS,
        "assay": None,
        "ordinal": 2242,
    },
)

#: The five named collapsed rows of the 1024 px pointer probe.
NAMED_1024_ROWS = (
    ("CT0617", "4"),
    ("CT0003", "0"),
    ("CT0003", "112"),
    ("CT0003", "2240"),
    ("CT0107", "168"),
)


class _WitnessIdentityIndex:
    """Minimal identity index that links Adalimumab to its evidence route."""

    def href_for_inn(self, inn_name: str | None) -> str | None:
        if inn_name == "Adalimumab":
            return "/therapeutics/adalimumab"
        return None


def witness_table() -> Any:
    """Return the pinned-data witness rows plus the full 13 x 6 option matrix."""
    from ida.data import CohortPresentation, CohortTable
    from ida.models import Cohort

    cohorts: list[Cohort] = []
    presentations: list[CohortPresentation] = []
    for row in WITNESS_ROWS:
        cohorts.append(
            Cohort(
                row_id=row["row_id"],
                trial_id=row["trial_id"],
                inn_name=row["inn"],
                indication_category=row["indication"],
                route=row["route"],
                n_analyzed=row["analyzed"],
                n_ada_positive=row["positive"],
                ada_frequency_percent=row["rate"],
            )
        )
        presentations.append(
            CohortPresentation(
                trial_arm=row["arm"],
                timepoint=row["timepoint"],
                assessment_horizon=row["horizon"],
                dosing_description=row["dosing"],
                assay=row["assay"],
                source_ordinal=row["ordinal"],
            )
        )
    index = 0
    for indication in MEASURED_INDICATIONS:
        for route in MEASURED_ROUTES:
            cohorts.append(
                Cohort(
                    row_id=f"ZZ{index:04d}_A1_001",
                    trial_id=f"ZZ{index:04d}",
                    inn_name="Zedmab",
                    indication_category=indication,
                    route=route,
                    n_analyzed=10,
                    n_ada_positive=1,
                    ada_frequency_percent=10.0,
                )
            )
            presentations.append(
                CohortPresentation(
                    trial_arm="Arm z",
                    timepoint="Day 1",
                    assessment_horizon="7",
                    dosing_description="Dose z",
                    assay="Assay z",
                    source_ordinal=5000 + index,
                )
            )
            index += 1
    return CohortTable(cohorts, presentations)


@pytest.fixture
def witness_server(live_server: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Serve the pinned-data witness through the real application routes."""
    from ida import app as app_module

    monkeypatch.setattr(app_module, "_identity_index_or_none", lambda: _WitnessIdentityIndex())
    monkeypatch.setitem(app_module.app.dependency_overrides, app_module.get_cohorts, witness_table)
    yield live_server


def witness_row_selector(page: Any, trial_id: str, horizon: str) -> str:
    """Return a selector for the witness row with this trial and horizon."""
    index = page.evaluate(  # type: ignore[attr-defined]
        """([trial, horizon]) => [...document.querySelectorAll("#cohorts tbody tr")]
            .findIndex((row) => {
                const trialText = row.querySelector('td[headers="col-trial-id"]');
                const horizonText = row.querySelector('td[headers="col-assessment-through"]');
                return trialText && horizonText
                    && trialText.textContent.trim() === trial
                    && horizonText.textContent.trim() === horizon;
            }) + 1""",
        [trial_id, horizon],
    )
    assert index > 0, f"no witness row for {trial_id}/{horizon}"
    return f"#cohorts tbody tr:nth-child({index})"


def wait_for_loaded_fonts(page: Any) -> None:
    """Wait until the local site fonts are loaded before measuring widths."""
    status = page.evaluate(  # type: ignore[attr-defined]
        "async () => { await document.fonts.ready; return document.fonts.status; }"
    )
    assert status == "loaded", "the measured widths require the loaded site font"


def details_geometry(page: Any, row_selector: str) -> dict[str, Any]:
    """Return the closed or open geometry of one witness row's Details area."""
    return page.evaluate(  # type: ignore[attr-defined]
        """(selector) => {
            const rect = (element) => {
                const box = element.getBoundingClientRect();
                return {
                    left: box.left, right: box.right, top: box.top, bottom: box.bottom,
                    width: box.width, height: box.height,
                };
            };
            const row = document.querySelector(selector);
            const cell = row.querySelector('td[headers="col-details"]');
            const details = cell.querySelector("details");
            const summary = cell.querySelector("summary");
            const dl = cell.querySelector("dl");
            const table = document.querySelector("#cohorts");
            return {
                row: rect(row),
                table: rect(table),
                cell: rect(cell),
                summary: rect(summary),
                dl: dl ? rect(dl) : null,
                summaryText: summary.textContent.trim(),
                open: details.open,
                cellScroll: cell.scrollWidth,
                cellClient: cell.clientWidth,
                rowScroll: row.scrollWidth,
                rowClient: row.clientWidth,
                tableScroll: table.scrollWidth,
                tableClient: table.clientWidth,
                dlScroll: dl ? dl.scrollWidth : 0,
                dlClient: dl ? dl.clientWidth : 0,
                summaryScroll: summary.scrollWidth,
                summaryClient: summary.clientWidth,
                documentScroll: document.documentElement.scrollWidth,
                documentClient: document.documentElement.clientWidth,
                innerWidth: window.innerWidth,
                blocks: [...cell.querySelectorAll("dt, dd")].map((node) => {
                    const box = node.getBoundingClientRect();
                    return {
                        tag: node.tagName.toLowerCase(),
                        left: box.left, right: box.right, top: box.top, bottom: box.bottom,
                        width: box.width, height: box.height,
                        scrollWidth: node.scrollWidth, clientWidth: node.clientWidth,
                    };
                }),
            };
        }""",
        row_selector,
    )


def assert_details_contained(instance: dict[str, Any], label: str) -> None:
    """Assert the Details cell and its content stay inside row, table and viewport."""
    for name in ("cell", "summary"):
        assert instance[name]["left"] >= instance["row"]["left"] - 0.5, (
            f"{label}: closed {name} leaves its row"
        )
        assert instance[name]["right"] <= instance["row"]["right"] + 0.5, (
            f"{label}: closed {name} leaves its row"
        )
    assert instance["summary"]["left"] >= instance["cell"]["left"] - 0.5, (
        f"{label}: summary leaves the cell"
    )
    assert instance["summary"]["right"] <= instance["cell"]["right"] + 0.5, (
        f"{label}: summary leaves the cell"
    )
    assert instance["cell"]["left"] >= instance["table"]["left"] - 0.5, label
    assert instance["cell"]["right"] <= instance["table"]["right"] + 0.5, label
    assert instance["cellScroll"] <= instance["cellClient"] + 1, (
        f"{label}: the cell clips or overflows horizontally"
    )
    assert instance["rowScroll"] <= instance["rowClient"] + 1, (
        f"{label}: the row clips or overflows horizontally"
    )
    assert instance["tableScroll"] <= instance["tableClient"] + 1, (
        f"{label}: the table clips or overflows horizontally"
    )
    assert instance["summaryScroll"] <= instance["summaryClient"] + 1, (
        f"{label}: the summary clips or overflows horizontally"
    )
    assert instance["documentScroll"] <= instance["documentClient"] + 1, (
        f"{label}: the document scrolls horizontally"
    )


def css06_measurement(geometry: dict[str, Any], width: int, state: str) -> dict[str, Any]:
    """Return the observed and expected dimensions and overflow of one sample.

    The containment expectation is expressed in CSS px: the cell's border box
    lies inside its row's, the row lies inside the document's client width, and
    no probed region may overflow by more than the suite's 1 px tolerance.
    """
    overflow = {
        "cell": geometry["cellScroll"] - geometry["cellClient"],
        "row": geometry["rowScroll"] - geometry["rowClient"],
        "table": geometry["tableScroll"] - geometry["tableClient"],
        "summary": geometry["summaryScroll"] - geometry["summaryClient"],
        "dl": (geometry["dlScroll"] - geometry["dlClient"]) if geometry["dl"] else 0,
        "document": geometry["documentScroll"] - geometry["documentClient"],
    }
    observed = {
        "viewport": geometry["innerWidth"],
        "documentClient": geometry["documentClient"],
        "row": [round(geometry["row"]["left"], 1), round(geometry["row"]["right"], 1)],
        "cell": [round(geometry["cell"]["left"], 1), round(geometry["cell"]["right"], 1)],
        "table": [round(geometry["table"]["left"], 1), round(geometry["table"]["right"], 1)],
        "summary": [
            round(geometry["summary"]["left"], 1),
            round(geometry["summary"]["right"], 1),
        ],
        "dl": (
            [round(geometry["dl"]["left"], 1), round(geometry["dl"]["right"], 1)]
            if geometry["dl"]
            else None
        ),
        "overflowPx": overflow,
    }
    expected = {
        "viewport": width,
        "cellInsideRow": [round(geometry["row"]["left"], 1), round(geometry["row"]["right"], 1)],
        "rowInsideDocument": [0, geometry["documentClient"]],
        "maxOverflowPx": 1,
        "state": state,
    }
    return {"expected": expected, "observed": observed}


def report_css06(
    engine_name: str,
    browser_version: str,
    scheme: str,
    width: int,
    row_label: str,
    measurement: dict[str, Any],
) -> None:
    """Record one CSS-06 sample with width, row, engine/version, theme and dimensions."""
    sample = {
        "width": width,
        "engine": engine_name,
        "browserVersion": browser_version,
        "scheme": scheme,
        "row": row_label,
        **measurement,
    }
    warnings.warn("CSS06 " + json.dumps(sample, sort_keys=True), stacklevel=2)


@pytest.mark.parametrize("engine_name", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_css06_details_cell_holds_closed_and_open_content(
    request: Any,
    open_page: Any,
    witness_server: str,
    engine_name: str,
    scheme: str,
) -> None:
    """The Details cell and its native disclosure never leave the table.

    Spec 007 CSS-06 on the reproducible long-dosing witness (CT0443, 1,757
    characters): at every integer CSS px from 901 to 1023 inclusive, in both
    pinned engines and both themes, the closed summary and the opened content
    stay inside the cell and no cell, row, table, `dl`, visible `dt`/`dd` block
    or document scrolls horizontally. Overflow is never hidden to pass, and
    every sample records the width, row, engine/version, theme and observed and
    expected dimensions with the measured overflow.
    """
    engine = request.getfixturevalue("browser" if engine_name == "chromium" else "webkit_browser")
    browser_version = engine.version
    page = page_for(engine, open_page, scheme, viewport={"width": 901, "height": 900})
    page.goto(f"{witness_server}/cohorts")
    page.wait_for_selector("#cohorts tbody tr")
    wait_for_loaded_fonts(page)

    row_selector = witness_row_selector(page, "CT0443", "120")
    row_label = "CT0443/120"
    for width in CSS06_WIDTHS:
        page.set_viewport_size({"width": width, "height": 900})
        page.wait_for_function("(width) => window.innerWidth === width", arg=width, timeout=5000)
        label = f"css06/{engine_name}/{scheme}/{width}"
        summary = page.locator(f'{row_selector} td[headers="col-details"] summary')

        closed = details_geometry(page, row_selector)
        assert closed["summaryText"] == "Details"
        assert closed["open"] is False
        closed_measurement = css06_measurement(closed, width, "closed")
        report_css06(engine_name, browser_version, scheme, width, row_label, closed_measurement)
        assert closed_measurement["observed"]["viewport"] == width, (
            f"{label}: the closed sample renders {closed_measurement['observed']['viewport']} px"
        )
        assert_details_contained(closed, f"{label}/closed")

        summary.click()
        page.wait_for_selector(f'{row_selector} td[headers="col-details"] details[open]')
        opened = details_geometry(page, row_selector)
        assert opened["open"] is True
        assert opened["cell"]["left"] >= opened["row"]["left"] - 0.5
        assert opened["cell"]["right"] <= opened["row"]["right"] + 0.5
        for name in ("summary", "dl"):
            assert opened[name]["left"] >= opened["cell"]["left"] - 0.5, (
                f"{label}: open {name} leaves the cell"
            )
            assert opened[name]["right"] <= opened["cell"]["right"] + 0.5, (
                f"{label}: open {name} leaves the cell"
            )
        assert opened["dlScroll"] <= opened["dlClient"] + 1, (
            f"{label}: the open dl clips or overflows"
        )
        assert_details_contained(opened, f"{label}/open")
        for block in opened["blocks"]:
            assert block["left"] >= opened["cell"]["left"] - 0.5, block
            assert block["right"] <= opened["cell"]["right"] + 0.5, block
            assert block["top"] >= opened["cell"]["top"] - 0.5, block
            assert block["bottom"] <= opened["cell"]["bottom"] + 0.5, block
            assert block["scrollWidth"] <= block["clientWidth"] + 1, block
        opened_measurement = css06_measurement(opened, width, "open")
        report_css06(engine_name, browser_version, scheme, width, row_label, opened_measurement)
        for region, overflow in opened_measurement["observed"]["overflowPx"].items():
            assert overflow <= opened_measurement["expected"]["maxOverflowPx"], (
                f"{label}: {region} overflows by {overflow} px"
            )

        # The native disclosure toggles closed again without losing the row.
        summary.click()
        page.wait_for_function(
            """(selector) => !document.querySelector(selector + ' details').open""",
            arg=row_selector,
        )
        again = details_geometry(page, row_selector)
        assert again["open"] is False, label
        assert page.locator("#cohorts tbody tr").count() == 50, "the disclosure added a row"


@pytest.mark.parametrize("engine_name", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_ac4_open_details_uses_the_full_row_two_column_layout(
    request: Any,
    open_page: Any,
    witness_server: str,
    engine_name: str,
    scheme: str,
) -> None:
    """An opened desktop disclosure spans the row with a two-column definition list."""
    engine = request.getfixturevalue("browser" if engine_name == "chromium" else "webkit_browser")
    page = page_for(engine, open_page, scheme, viewport={"width": 1024, "height": 900})
    page.goto(f"{witness_server}/cohorts")
    page.wait_for_selector("#cohorts tbody tr")
    wait_for_loaded_fonts(page)

    row_selector = witness_row_selector(page, "CT0443", "120")
    page.locator(f'{row_selector} td[headers="col-details"] summary').click()
    page.wait_for_selector(f'{row_selector} td[headers="col-details"] details[open]')
    opened = details_geometry(page, row_selector)

    # The open Details cell spans the full table row instead of its 6% column.
    assert opened["cell"]["width"] >= opened["row"]["width"] * 0.95, opened["cell"]
    assert opened["cell"]["left"] <= opened["row"]["left"] + 1, opened["cell"]

    # The definition list is a readable two-column grid: label left, value right.
    blocks = opened["blocks"]
    assert len(blocks) == 6, blocks
    pairs = list(zip(blocks[0::2], blocks[1::2], strict=True))
    for label, value in pairs:
        assert label["tag"] == "dt" and value["tag"] == "dd"
        assert label["left"] < value["left"], (label, value)
        assert value["left"] - label["right"] >= 4, (
            f"{engine_name}/{scheme}: definition column gap is too small"
        )
        assert value["top"] < label["bottom"] + 4, (
            f"{engine_name}/{scheme}: value does not sit beside its label"
        )
        assert value["width"] >= label["width"] * 2, (label, value)

    # The 1,757-character dosing text wraps inside its value column, unclipped.
    dosing = pairs[0][1]
    assert dosing["width"] >= opened["cell"]["width"] * 0.5, dosing
    assert dosing["scrollWidth"] <= dosing["clientWidth"] + 1, dosing
    assert dosing["height"] > 6 * 14, f"{engine_name}/{scheme}: dosing folded into {dosing}"
    assert_details_contained(opened, f"open/{engine_name}/{scheme}")


def _row_geometry(page: Any, selector: str) -> dict[str, Any]:
    """Return row, header and cell text-line geometry of one collapsed row."""
    return page.evaluate(  # type: ignore[attr-defined]
        """(selector) => {
            const lineCount = (element) => {
                const range = document.createRange();
                range.selectNodeContents(element);
                const tops = new Set(
                    [...range.getClientRects()]
                        .filter((box) => box.width > 0 && box.height > 0)
                        .map((box) => Math.round(box.top))
                );
                return tops.size;
            };
            const row = document.querySelector(selector);
            const rowBox = row.getBoundingClientRect();
            const cells = [...row.querySelectorAll("td")].map((cell) => {
                const details = cell.querySelector("details");
                const target = details && !details.open ? cell.querySelector("summary") : cell;
                const box = cell.getBoundingClientRect();
                const range = document.createRange();
                range.selectNodeContents(target);
                const textRects = [...range.getClientRects()].filter(
                    (item) => item.width > 0 && item.height > 0
                );
                const text = textRects.length
                    ? {
                          left: Math.min(...textRects.map((item) => item.left)),
                          right: Math.max(...textRects.map((item) => item.right)),
                      }
                    : { left: box.left, right: box.left };
                return {
                    header: cell.getAttribute("headers"),
                    left: box.left,
                    right: box.right,
                    top: box.top,
                    bottom: box.bottom,
                    width: box.width,
                    textLeft: text.left,
                    textRight: text.right,
                    lines: lineCount(target),
                    scrollWidth: cell.scrollWidth,
                    clientWidth: cell.clientWidth,
                };
            });
            const headers = [...document.querySelectorAll("#cohorts thead th")].map((header) => {
                const box = header.getBoundingClientRect();
                return {
                    left: box.left,
                    right: box.right,
                    background: getComputedStyle(header).backgroundColor,
                };
            });
            return {
                row: {
                    left: rowBox.left,
                    right: rowBox.right,
                    top: rowBox.top,
                    bottom: rowBox.bottom,
                    width: rowBox.width,
                    height: rowBox.height,
                },
                cells,
                headers,
            };
        }""",
        selector,
    )


@pytest.mark.parametrize("engine_name", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_ac4_five_named_1024_pointer_rows_stay_compact(
    request: Any,
    open_page: Any,
    witness_server: str,
    engine_name: str,
    scheme: str,
) -> None:
    """The five named 1024 px pointer rows keep two-line text and <65 px height."""
    engine = request.getfixturevalue("browser" if engine_name == "chromium" else "webkit_browser")
    page = page_for(engine, open_page, scheme, viewport={"width": 1024, "height": 900})
    page.goto(f"{witness_server}/cohorts")
    page.wait_for_selector("#cohorts tbody tr")
    wait_for_loaded_fonts(page)

    for trial_id, horizon in NAMED_1024_ROWS:
        selector = witness_row_selector(page, trial_id, horizon)
        geometry = _row_geometry(page, selector)
        label = f"{engine_name}/{scheme}/{trial_id}/{horizon}"
        warnings.warn(
            f"WIDTH-CHECK {label} height={geometry['row']['height']:.1f} "
            f"lines={[cell['lines'] for cell in geometry['cells']]}",
            stacklevel=1,
        )
        assert geometry["row"]["height"] < 65, (
            f"{label}: row is {geometry['row']['height']:.1f} px tall"
        )
        cells = geometry["cells"]
        assert len(cells) == 11, f"{label}: {len(cells)} cells"
        for cell in cells:
            assert cell["lines"] <= 2, f"{label}: {cell['header']} renders {cell['lines']} lines"
            assert cell["scrollWidth"] <= cell["clientWidth"] + 1, (
                f"{label}: {cell['header']} overflows horizontally"
            )
            assert cell["left"] >= geometry["row"]["left"] - 0.5, (label, cell)
            assert cell["right"] <= geometry["row"]["right"] + 0.5, (label, cell)
        # A clear visible gap separates Route from Trial arm (including
        # Subcutaneous) and ADA rate (%) from Details.
        route = cells[3]
        arm = cells[4]
        rate = cells[9]
        details_cell = cells[10]
        assert arm["textLeft"] - route["textRight"] >= 4, (
            f"{label}: Route/Trial arm gap too small: {route} / {arm}"
        )
        assert details_cell["textLeft"] - rate["textRight"] >= 4, (
            f"{label}: ADA rate/Details gap too small: {rate} / {details_cell}"
        )
        # One uninterrupted header fill: contiguous cells with a single colour.
        headers = geometry["headers"]
        assert len(headers) == 11
        assert len({header["background"] for header in headers}) == 1, label
        for earlier, later in zip(headers, headers[1:], strict=False):
            assert abs(earlier["right"] - later["left"]) <= 0.5, (
                f"{label}: gap in the header fill between {earlier} and {later}"
            )


def test_ac5_witness_selects_offer_the_full_measured_inventory(
    browser: Any, open_page: Any, witness_server: str
) -> None:
    """The native selects offer all 13 categories and 6 routes plus neutral options."""
    page = page_for(browser, open_page, "light", viewport={"width": 1024, "height": 900})
    page.goto(f"{witness_server}/cohorts")
    page.wait_for_selector("#cohorts tbody tr")

    indication_values = page.locator("#indication option").evaluate_all(
        "(options) => options.map((option) => option.value)"
    )
    route_values = page.locator("#route option").evaluate_all(
        "(options) => options.map((option) => option.value)"
    )
    assert indication_values == ["", *MEASURED_INDICATIONS]
    assert route_values == ["", *MEASURED_ROUTES]
    assert page.locator("#indication option:checked").inner_text().strip() == "All categories"
    assert page.locator("#route option:checked").inner_text().strip() == "All routes"


def test_ac4_desktop_disclosure_works_without_script_mouse_keyboard_and_touch(
    browser: Any, open_page: Any, witness_server: str
) -> None:
    """No-JS desktop disclosure works by mouse and keyboard without focus loss."""
    page = page_for(browser, open_page, "light", viewport={"width": 1024, "height": 900})
    page.goto(f"{witness_server}/cohorts")
    page.wait_for_selector("#cohorts tbody tr")
    wait_for_loaded_fonts(page)
    assert page.evaluate("() => document.scripts.length") == 0, "the page must need no script"
    rows_before = page.locator("#cohorts tbody tr").count()

    row_selector = witness_row_selector(page, "CT0443", "120")
    summary = page.locator(f'{row_selector} td[headers="col-details"] summary')
    details = page.locator(f'{row_selector} td[headers="col-details"] details')

    summary.click()
    page.wait_for_function(
        "(selector) => document.querySelector(selector + ' details').open",
        arg=row_selector,
    )
    assert details.evaluate("(node) => node.open") is True
    assert page.locator("#cohorts tbody tr").count() == rows_before
    summary.click()
    page.wait_for_function(
        "(selector) => !document.querySelector(selector + ' details').open",
        arg=row_selector,
    )
    assert details.evaluate("(node) => node.open") is False

    focus_and_wait_in_viewport(page, summary)
    page.keyboard.press("Enter")
    page.wait_for_function(
        "(selector) => document.querySelector(selector + ' details').open",
        arg=row_selector,
    )
    assert details.evaluate("(node) => node.open") is True
    focused = page.evaluate(
        """() => {
            const active = document.activeElement;
            return active ? active.tagName.toLowerCase() : null;
        }"""
    )
    assert focused == "summary", "opening the disclosure lost keyboard focus"
    assert details.evaluate("(node) => node.contains(document.activeElement)") is True
    page.keyboard.press("Space")
    assert details.evaluate("(node) => node.open") is False
    assert page.locator("#cohorts tbody tr").count() == rows_before


def test_ac4_coarse_pointer_desktop_controls_reach_44_pixels_and_activate_at_edge(
    browser: Any, open_page: Any, witness_server: str
) -> None:
    """A touch tablet at 1024 px gets 44 x 44 targets and edge activation."""
    page = page_for(
        browser,
        open_page,
        "light",
        viewport={"width": 1024, "height": 900},
        has_touch=True,
    )
    page.goto(f"{witness_server}/cohorts")
    page.wait_for_selector("#cohorts tbody tr")
    wait_for_loaded_fonts(page)
    assert page.evaluate("() => matchMedia('(pointer: coarse)').matches") is True

    row_selector = witness_row_selector(page, "CT0003", "0")
    summary = page.locator(f'{row_selector} td[headers="col-details"] summary')
    link = page.locator(f'{row_selector} td[headers="col-active-substance"] a.inn-evidence-link')
    assert link.count() == 1, "the Adalimumab witness row has no substance link"
    for name, control in (("summary", summary), ("substance link", link)):
        box = control.bounding_box()
        assert box is not None, f"{name} has no box"
        assert box["width"] >= 44, (name, box)
        assert box["height"] >= 44, (name, box)

    # Edge activation: a tap 3 px inside the top-left corner toggles the disclosure.
    summary.tap(position={"x": 3, "y": 3})
    page.wait_for_selector(f'{row_selector} td[headers="col-details"] details[open]')
    assert page.locator("#cohorts tbody tr").count() == 50
    summary = page.locator(f'{row_selector} td[headers="col-details"] summary')
    summary.tap(position={"x": 3, "y": 3})
    page.wait_for_function(
        """(selector) => !document.querySelector(selector + ' details').open""",
        arg=row_selector,
    )

    # Edge activation of the substance link: a tap on its corner activates it.
    page.evaluate(
        """() => {
            window.__witnessLinkClick = null;
            for (const anchor of document.querySelectorAll("a.inn-evidence-link")) {
                anchor.addEventListener("click", (event) => {
                    event.preventDefault();
                    window.__witnessLinkClick = anchor.getAttribute("href");
                });
            }
        }"""
    )
    link.tap(position={"x": 3, "y": 3})
    assert page.evaluate("() => window.__witnessLinkClick") == "/therapeutics/adalimumab"


@pytest.mark.parametrize("engine_name", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_ac4_phone_native_details_work_without_script(
    request: Any,
    playwright_session: Any,
    open_page: Any,
    witness_server: str,
    engine_name: str,
    scheme: str,
) -> None:
    """The native phone disclosure works with JavaScript explicitly disabled.

    At 390 CSS px in the `Pixel 7` Chromium and `iPhone 13` WebKit profiles,
    both themes: the summary is a 44 x 44 target, a tap 3 px inside its corner
    opens it, the expanded definition list stays inside the row without any
    horizontal overflow, a second edge tap closes it without adding a row, and
    keyboard focus is timed and kept while Space opens and closes it.
    """
    engine = engine_fixture(request, engine_name)
    page = phone_page_for(
        engine,
        playwright_session,
        open_page,
        engine_name,
        scheme,
        java_script_enabled=False,
    )
    page.goto(f"{witness_server}/cohorts")
    page.wait_for_selector("#cohorts tbody tr")
    wait_for_loaded_fonts(page)
    assert page.evaluate("() => document.scripts.length") == 0, "the page must need no script"
    rows_before = page.locator("#cohorts tbody tr").count()
    assert rows_before == 50

    row_selector = witness_row_selector(page, "CT0443", "120")
    summary = page.locator(f'{row_selector} td[headers="col-details"] summary')
    details = page.locator(f'{row_selector} td[headers="col-details"] details')
    label = f"phone-nojs/{engine_name}/{scheme}"

    box = summary.bounding_box()
    assert box is not None, f"{label}: the summary has no box"
    assert box["width"] >= 44, (label, box)
    assert box["height"] >= 44, (label, box)

    # Edge activation: a tap 3 px inside the top-left corner opens the disclosure.
    summary.tap(position={"x": 3, "y": 3})
    page.wait_for_selector(f'{row_selector} td[headers="col-details"] details[open]')
    opened = details_geometry(page, row_selector)
    assert opened["open"] is True
    assert opened["dl"] is not None, f"{label}: the open cell has no definition list"
    for name in ("summary", "dl"):
        assert opened[name]["left"] >= opened["cell"]["left"] - 0.5, (label, name)
        assert opened[name]["right"] <= opened["cell"]["right"] + 0.5, (label, name)
    assert opened["dlScroll"] <= opened["dlClient"] + 1, f"{label}: the open dl clips"
    assert_details_contained(opened, f"{label}/open")
    assert page.locator("#cohorts tbody tr").count() == rows_before

    # A second edge tap closes it again without touching the row set.
    summary.tap(position={"x": 3, "y": 3})
    page.wait_for_selector(
        f'{row_selector} td[headers="col-details"] details[open]', state="detached"
    )
    assert details.evaluate("(node) => node.open") is False
    assert page.locator("#cohorts tbody tr").count() == rows_before

    # Timed focus: the helper waits until this element holds focus and is in view.
    focus_and_wait_in_viewport(page, summary)
    assert summary.evaluate("(node) => document.activeElement === node") is True
    page.keyboard.press("Space")
    page.wait_for_selector(f'{row_selector} td[headers="col-details"] details[open]')
    assert summary.evaluate("(node) => document.activeElement === node") is True, (
        f"{label}: opening the disclosure lost keyboard focus"
    )
    page.keyboard.press("Space")
    page.wait_for_selector(
        f'{row_selector} td[headers="col-details"] details[open]', state="detached"
    )
    assert details.evaluate("(node) => node.open") is False
    assert page.locator("#cohorts tbody tr").count() == rows_before


def test_ac8_dark_phone_page_keeps_the_reflow(phone_page_dark: object, live_server: str) -> None:
    """The dark scheme renders the same stacked table without horizontal scroll."""
    phone_page_dark.goto(f"{live_server}/cohorts")  # type: ignore[attr-defined]
    phone_page_dark.wait_for_selector("#cohorts tbody tr")  # type: ignore[attr-defined]

    wait_for_loaded_fonts(phone_page_dark)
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
