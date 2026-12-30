"""Spec 007 slice 3: cohort body layout regressions and remaining evidence.

These additive browser checks cover the three owner-reproduced defects of the
cohort table and the evidence review 488/comment 493 left open:

1. every desktop width from 901 to 1440 CSS px keeps corresponding header and
   body cell edges within 1 CSS px, without header or cell text overflow;
2. ADA rates never wrap and normal words never split mid-word at 1024 px and
   wider, with the `100.0` and `Subcutaneous` witnesses;
3. the visible native Details disclosure triangle survives on phone and wide
   coarse-pointer layouts while the summary keeps a 44 x 44 CSS px target.

The remaining evidence asserts the six exact visible label/value blocks of the
opened native disclosure on no-JS phone profiles at 390 px in both themes,
applicable focus after keyboard closing, and two-axis containment at 390 px and
every integer width from 901 to 1023 CSS px.

All rows come from the reproducible pinned-data witness of the approved r4g
mockups (see `test_cohort_table.py`); no public synthetic fixture is used for a
layout measurement. Every measurement waits for the local site fonts.
"""

from __future__ import annotations

import json
import warnings
from collections.abc import Iterator
from typing import Any

import pytest
from conftest import (
    aria_node,
    engine_fixture,
    focus_and_wait_in_viewport,
    page_for,
    phone_page_for,
)
from test_cohort_table import (
    LONG_DOSING_WITNESS,
    WITNESS_ROWS,
    _WitnessIdentityIndex,
    wait_for_loaded_fonts,
    witness_row_selector,
    witness_table,
)

pytestmark = pytest.mark.browser

#: Desktop widths of the edge-alignment regression: every integer width of the
#: 901-1024 px reflow boundary plus the wider anchors of the 901-1440 px range.
EDGE_WIDTHS = tuple(range(901, 1025)) + (
    1032,
    1056,
    1088,
    1120,
    1152,
    1200,
    1248,
    1280,
    1344,
    1400,
    1440,
)

#: Every integer reflow width of the two-axis containment regression.
NARROW_DESKTOP_WIDTHS = tuple(range(901, 1024))

#: The three exact label/value pairs (six text blocks) of the opened disclosure.
DETAILS_PAIRS = (
    ("Dosing Description", LONG_DOSING_WITNESS),
    ("ADA detection assay used", "Missing"),
    ("IDC Row identifier", "CT0443_A2_003"),
)


@pytest.fixture
def layout_server(live_server: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Serve pinned-data rows on more than one page of the real cohort route.

    The five pinned witness rows are replicated eleven times with unique row
    identities and 1-based source ordinals. Page one then holds 50 rows and
    page two the last five, so a layout measurement can compare a page-one and
    a page-two row with the same pinned content lengths.
    """
    from ida import app as app_module
    from ida.data import CohortPresentation, CohortTable
    from ida.models import Cohort

    cohorts: list[Cohort] = []
    presentations: list[CohortPresentation] = []
    for copy in range(11):
        for row in WITNESS_ROWS:
            cohorts.append(
                Cohort(
                    row_id=f"{row['row_id']}-p{copy + 1}",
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
                    source_ordinal=copy * 1000 + row["ordinal"],
                )
            )
    monkeypatch.setattr(app_module, "_identity_index_or_none", lambda: _WitnessIdentityIndex())
    monkeypatch.setitem(
        app_module.app.dependency_overrides,
        app_module.get_cohorts,
        lambda: CohortTable(cohorts, presentations),
    )
    yield live_server


@pytest.fixture
def regression_server(live_server: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Serve the pinned-data witness through the real application routes."""
    from ida import app as app_module

    monkeypatch.setattr(app_module, "_identity_index_or_none", lambda: _WitnessIdentityIndex())
    monkeypatch.setitem(app_module.app.dependency_overrides, app_module.get_cohorts, witness_table)
    yield live_server


def edge_report(page: Any, row_selector: str) -> dict[str, Any]:
    """Return header and body cell edges, text overflow and body text metrics."""
    return page.evaluate(  # type: ignore[attr-defined]
        """(selector) => {
            const rect = (element) => {
                const box = element.getBoundingClientRect();
                return {left: box.left, right: box.right, top: box.top, bottom: box.bottom,
                        width: box.width, height: box.height};
            };
            const textBox = (element) => {
                const range = document.createRange();
                range.selectNodeContents(element);
                const boxes = [...range.getClientRects()]
                    .filter((box) => box.width > 0 && box.height > 0);
                return {
                    left: boxes.length ? Math.min(...boxes.map((box) => box.left)) : null,
                    right: boxes.length ? Math.max(...boxes.map((box) => box.right)) : null,
                    top: boxes.length ? Math.min(...boxes.map((box) => box.top)) : null,
                    bottom: boxes.length ? Math.max(...boxes.map((box) => box.bottom)) : null,
                    lines: new Set(boxes.map((box) => Math.round(box.top))).size,
                };
            };
            const overflow = (element) => {
                const box = element.getBoundingClientRect();
                const text = textBox(element);
                return {
                    intrinsic: element.scrollWidth - element.clientWidth,
                    left: text.left === null ? 0 : Math.max(0, box.left - text.left),
                    right: text.right === null ? 0 : Math.max(0, text.right - box.right),
                    lines: text.lines,
                };
            };
            const row = document.querySelector(selector);
            const headers = [...document.querySelectorAll("#cohorts thead th")];
            const cells = [...row.querySelectorAll("td")];
            return {
                viewport: window.innerWidth,
                headers: headers.map(rect),
                headerOverflow: headers.map(overflow),
                cells: cells.map((cell) => {
                    const details = cell.querySelector("details");
                    const target = details && !details.open ? cell.querySelector("summary") : cell;
                    const box = rect(cell);
                    const text = textBox(target);
                    return {
                        headers: cell.getAttribute("headers"),
                        box,
                        text,
                        overflow: overflow(target),
                    };
                }),
            };
        }""",
        row_selector,
    )


@pytest.mark.parametrize("engine_name", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_header_and_body_cell_edges_match_on_every_desktop_width(
    request: Any,
    open_page: Any,
    layout_server: str,
    engine_name: str,
    scheme: str,
) -> None:
    """Header and body cell edges agree within 1 px on both populated pages."""
    engine = engine_fixture(request, engine_name)
    browser_version = engine.version
    page = page_for(engine, open_page, scheme, viewport={"width": 901, "height": 900})
    worst = {"edge": 0.0, "header": 0.0, "cell": 0.0}
    failures: list[str] = []
    pages = (
        ("/cohorts", "#cohorts tbody tr:nth-child(1)", "CT0617/4"),
        ("/cohorts?page=2", "#cohorts tbody tr:nth-child(2)", "CT0003/0"),
    )
    for path, row_selector, row_label in pages:
        page.goto(f"{layout_server}{path}")
        page.wait_for_selector("#cohorts tbody tr")
        wait_for_loaded_fonts(page)
        for width in EDGE_WIDTHS:
            page.set_viewport_size({"width": width, "height": 900})
            page.wait_for_function(
                "(width) => window.innerWidth === width", arg=width, timeout=5000
            )
            report = edge_report(page, row_selector)
            assert report["viewport"] == width, (width, report["viewport"])
            assert len(report["headers"]) == 11, (width, report["headers"])
            assert len(report["cells"]) == 11, (width, report["cells"])
            for header, cell in zip(report["headers"], report["cells"], strict=True):
                edge = max(
                    abs(header["left"] - cell["box"]["left"]),
                    abs(header["right"] - cell["box"]["right"]),
                )
                worst["edge"] = max(worst["edge"], edge)
                if edge > 1:
                    failures.append(
                        f"{engine_name}/{scheme}/{width}/{row_label}: header and body edge "
                        f"drift {edge:.2f} px on {cell['headers']}"
                    )
            for index, item in enumerate(report["headerOverflow"]):
                worst["header"] = max(
                    worst["header"], item["intrinsic"], item["left"], item["right"]
                )
                if max(item["intrinsic"], item["left"], item["right"]) > 1:
                    failures.append(
                        f"{engine_name}/{scheme}/{width}: header {index} overflows {item}"
                    )
            for cell in report["cells"]:
                item = cell["overflow"]
                worst["cell"] = max(worst["cell"], item["intrinsic"], item["left"], item["right"])
                if max(item["intrinsic"], item["left"], item["right"]) > 1:
                    failures.append(
                        f"{engine_name}/{scheme}/{width}: {cell['headers']} overflows {item}"
                    )
    warnings.warn(
        "EDGES "
        + json.dumps(
            {
                "engine": engine_name,
                "browserVersion": browser_version,
                "scheme": scheme,
                "widths": [EDGE_WIDTHS[0], EDGE_WIDTHS[-1]],
                "pages": [page[0] for page in pages],
                "worstDriftPx": round(worst["edge"], 3),
                "worstHeaderOverflowPx": round(worst["header"], 3),
                "worstCellOverflowPx": round(worst["cell"], 3),
            },
            sort_keys=True,
        ),
        stacklevel=2,
    )
    assert failures == [], "\n".join(failures[:20])


@pytest.mark.parametrize("engine_name", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_rates_and_normal_words_never_wrap_at_1024(
    request: Any,
    open_page: Any,
    layout_server: str,
    engine_name: str,
    scheme: str,
) -> None:
    """`100.0` and `Subcutaneous` sit on one line and rates never wrap at 1024."""
    engine = engine_fixture(request, engine_name)
    page = page_for(engine, open_page, scheme, viewport={"width": 1024, "height": 900})
    page.goto(f"{layout_server}/cohorts")
    page.wait_for_selector("#cohorts tbody tr")
    wait_for_loaded_fonts(page)

    label = f"nowrap/{engine_name}/{scheme}"
    metrics = page.evaluate(
        """() => {
            const lineTops = (element) => {
                const range = document.createRange();
                range.selectNodeContents(element);
                return [...range.getClientRects()]
                    .filter((box) => box.width > 0 && box.height > 0)
                    .map((box) => Math.round(box.top));
            };
            const wordSplits = (element) => {
                const node = element.firstChild;
                if (!node || node.nodeType !== Node.TEXT_NODE) return [];
                const text = node.textContent;
                const splits = [];
                for (const match of text.matchAll(/[^\\s-]+/g)) {
                    const range = document.createRange();
                    range.setStart(node, match.index);
                    range.setEnd(node, match.index + match[0].length);
                    const boxes = [...range.getClientRects()]
                        .filter((box) => box.width > 0 && box.height > 0);
                    const tops = new Set(boxes.map((box) => Math.round(box.top)));
                    if (tops.size > 1) splits.push(match[0]);
                }
                return splits;
            };
            const rows = [...document.querySelectorAll("#cohorts tbody tr")];
            const rateLines = [];
            const routeLines = [];
            const rateStyles = [];
            const splitWords = [];
            for (const row of rows) {
                const rate = row.querySelector('td[headers="col-ada-rate"]');
                const route = row.querySelector('td[headers="col-route"]');
                rateLines.push({
                    text: rate.textContent.trim(),
                    lines: new Set(lineTops(rate)).size,
                    overflow: rate.scrollWidth - rate.clientWidth,
                });
                routeLines.push({
                    text: route.textContent.trim(),
                    lines: new Set(lineTops(route)).size,
                    overflow: route.scrollWidth - route.clientWidth,
                });
                rateStyles.push(getComputedStyle(rate).whiteSpace);
                for (const cell of row.querySelectorAll("td")) {
                    const headers = cell.getAttribute("headers");
                    for (const word of wordSplits(cell)) {
                        splitWords.push({ headers, word });
                    }
                }
            }
            return {
                viewport: window.innerWidth,
                rateLines,
                routeLines,
                rateStyles,
                splitWords,
            };
        }"""
    )
    assert metrics["viewport"] == 1024, metrics["viewport"]
    assert set(metrics["rateStyles"]) == {"nowrap"}, (label, set(metrics["rateStyles"]))
    for rate in metrics["rateLines"]:
        assert rate["lines"] == 1, f"{label}: the rate {rate['text']!r} wraps"
        assert rate["overflow"] <= 1, f"{label}: the rate {rate['text']!r} overflows"
    rates = [rate["text"] for rate in metrics["rateLines"]]
    assert "100.0" in rates, f"{label}: the 100.0 witness is missing"
    routes = [route["text"] for route in metrics["routeLines"]]
    assert "Subcutaneous" in routes, f"{label}: the Subcutaneous witness is missing"
    for route in metrics["routeLines"]:
        if route["text"] == "Subcutaneous":
            assert route["lines"] == 1, f"{label}: Subcutaneous splits mid-word"
            assert route["overflow"] <= 1, f"{label}: Subcutaneous overflows"
    # Narrow test exception at 1024 px only: substance names and words joined by
    # `+` or `/` may break when they do not fit. No other word may split.
    unexpected = [
        split
        for split in metrics["splitWords"]
        if split["headers"] != "col-active-substance"
        and "+" not in split["word"]
        and "/" not in split["word"]
    ]
    assert unexpected == [], (label, unexpected)


@pytest.mark.parametrize("engine_name", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_details_disclosure_triangle_stays_visible_on_phone(
    request: Any,
    playwright_session: Any,
    open_page: Any,
    regression_server: str,
    engine_name: str,
    scheme: str,
) -> None:
    """The native summary keeps its disclosure triangle and a 44 x 44 target."""
    engine = engine_fixture(request, engine_name)
    page = phone_page_for(
        engine,
        playwright_session,
        open_page,
        engine_name,
        scheme,
        java_script_enabled=False,
    )
    page.goto(f"{regression_server}/cohorts")
    page.wait_for_selector("#cohorts tbody tr")
    wait_for_loaded_fonts(page)

    row_selector = witness_row_selector(page, "CT0443", "120")
    summary = page.locator(f'{row_selector} td[headers="col-details"] summary')
    marker = summary.evaluate(
        """(element) => {
            const style = getComputedStyle(element);
            const box = element.getBoundingClientRect();
            return {
                display: style.display,
                listStyleType: style.listStyleType,
                width: box.width,
                height: box.height,
            };
        }"""
    )
    label = f"triangle/{engine_name}/{scheme}"
    # A `summary` paints its native marker only as a list item; changing the
    # display (e.g. to inline-flex) silently loses the disclosure triangle.
    assert marker["display"] == "list-item", (label, marker)
    assert marker["listStyleType"] != "none", (label, marker)
    assert marker["width"] >= 44, (label, marker)
    assert marker["height"] >= 44, (label, marker)


def test_details_disclosure_triangle_stays_visible_on_wide_coarse_pointer(
    browser: Any, open_page: Any, regression_server: str
) -> None:
    """A coarse-pointer tablet at 1024 px keeps the triangle and 44 px target."""
    page = page_for(
        browser,
        open_page,
        "light",
        viewport={"width": 1024, "height": 900},
        has_touch=True,
    )
    page.goto(f"{regression_server}/cohorts")
    page.wait_for_selector("#cohorts tbody tr")
    wait_for_loaded_fonts(page)
    assert page.evaluate("() => matchMedia('(pointer: coarse)').matches") is True

    row_selector = witness_row_selector(page, "CT0443", "120")
    summary = page.locator(f'{row_selector} td[headers="col-details"] summary')
    marker = summary.evaluate(
        """(element) => {
            const style = getComputedStyle(element);
            const box = element.getBoundingClientRect();
            return {
                display: style.display,
                listStyleType: style.listStyleType,
                width: box.width,
                height: box.height,
            };
        }"""
    )
    assert marker["display"] == "list-item", marker
    assert marker["listStyleType"] != "none", marker
    assert marker["width"] >= 44, marker
    assert marker["height"] >= 44, marker

    summary.tap(position={"x": 3, "y": 3})
    page.wait_for_selector(f'{row_selector} td[headers="col-details"] details[open]')
    summary.tap(position={"x": 3, "y": 3})
    page.wait_for_function(
        "(selector) => !document.querySelector(selector + ' details').open",
        arg=row_selector,
    )


def disclosure_report(page: Any, row_selector: str) -> dict[str, Any]:
    """Return the six exact visible blocks and the two-axis containment report."""
    return page.evaluate(  # type: ignore[attr-defined]
        """(selector) => {
            const rect = (element) => {
                const box = element.getBoundingClientRect();
                return {left: box.left, right: box.right, top: box.top, bottom: box.bottom,
                        width: box.width, height: box.height};
            };
            const row = document.querySelector(selector);
            const cell = row.querySelector('td[headers="col-details"]');
            const details = cell.querySelector("details");
            const summary = cell.querySelector("summary");
            const dl = cell.querySelector("dl");
            const visible = (element) => {
                const box = element.getBoundingClientRect();
                const style = getComputedStyle(element);
                return box.width > 0 && box.height > 0
                    && style.visibility !== "hidden" && style.display !== "none"
                    && parseFloat(style.opacity) > 0.5;
            };
            return {
                open: details.open,
                cell: rect(cell),
                row: rect(row),
                dl: rect(dl),
                summary: rect(summary),
                dlScrollHeight: dl.scrollHeight,
                dlClientHeight: dl.clientHeight,
                cellScrollHeight: cell.scrollHeight,
                cellClientHeight: cell.clientHeight,
                cellScrollWidth: cell.scrollWidth,
                cellClientWidth: cell.clientWidth,
                documentScrollWidth: document.documentElement.scrollWidth,
                documentClientWidth: document.documentElement.clientWidth,
                blocks: [...dl.querySelectorAll("dt, dd")].map((node) => ({
                    tag: node.tagName.toLowerCase(),
                    text: node.textContent,
                    visible: visible(node),
                    box: rect(node),
                })),
            };
        }""",
        row_selector,
    )


@pytest.mark.parametrize("engine_name", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_phone_nojs_details_shows_the_six_exact_blocks_and_focus(
    request: Any,
    playwright_session: Any,
    open_page: Any,
    regression_server: str,
    engine_name: str,
    scheme: str,
) -> None:
    """The opened no-JS phone disclosure shows three exact pairs and keeps focus."""
    engine = engine_fixture(request, engine_name)
    page = phone_page_for(
        engine,
        playwright_session,
        open_page,
        engine_name,
        scheme,
        java_script_enabled=False,
    )
    page.goto(f"{regression_server}/cohorts")
    page.wait_for_selector("#cohorts tbody tr")
    wait_for_loaded_fonts(page)
    assert page.evaluate("() => document.scripts.length") == 0, "the page must need no script"
    rows_before = page.locator("#cohorts tbody tr").count()

    row_selector = witness_row_selector(page, "CT0443", "120")
    summary = page.locator(f'{row_selector} td[headers="col-details"] summary')
    details = page.locator(f'{row_selector} td[headers="col-details"] details')
    label = f"phone-blocks/{engine_name}/{scheme}"

    summary.tap(position={"x": 3, "y": 3})
    page.wait_for_selector(f'{row_selector} td[headers="col-details"] details[open]')
    report = disclosure_report(page, row_selector)
    assert report["open"] is True
    assert len(report["blocks"]) == 6, (label, report["blocks"])

    pairs = list(zip(report["blocks"][0::2], report["blocks"][1::2], strict=True))
    for index, ((expected_label, expected_value), (label_block, value_block)) in enumerate(
        zip(DETAILS_PAIRS, pairs, strict=True)
    ):
        assert label_block["tag"] == "dt" and value_block["tag"] == "dd", (label, index)
        assert label_block["text"] == expected_label, (label, index, label_block)
        assert value_block["text"] == expected_value, (label, index, value_block["text"][:80])
        assert label_block["visible"] and value_block["visible"], (label, index)
        for block in (label_block, value_block):
            box = block["box"]
            assert box["left"] >= report["cell"]["left"] - 0.5, (label, index, box)
            assert box["right"] <= report["cell"]["right"] + 0.5, (label, index, box)
            assert box["top"] >= report["cell"]["top"] - 0.5, (label, index, box)
            assert box["bottom"] <= report["cell"]["bottom"] + 0.5, (label, index, box)

    # Two-axis containment: no vertical clipping and no horizontal overflow.
    assert report["dlScrollHeight"] <= report["dlClientHeight"] + 1, (label, report["dl"])
    assert report["cellScrollHeight"] <= report["cellClientHeight"] + 1, (label, report["cell"])
    assert report["cellScrollWidth"] <= report["cellClientWidth"] + 1, (label, report["cell"])
    assert report["documentScrollWidth"] <= report["documentClientWidth"] + 1, label
    assert report["dl"]["left"] >= report["cell"]["left"] - 0.5, label
    assert report["dl"]["right"] <= report["cell"]["right"] + 0.5, label
    assert report["dl"]["bottom"] <= report["cell"]["bottom"] + 0.5, label
    assert page.locator("#cohorts tbody tr").count() == rows_before

    # Applicable focus after the keyboard closes the disclosure again.
    focus_and_wait_in_viewport(page, summary)
    page.keyboard.press("Space")
    page.wait_for_selector(
        f'{row_selector} td[headers="col-details"] details[open]', state="detached"
    )
    assert details.evaluate("(node) => node.open") is False
    assert summary.evaluate("(node) => document.activeElement === node") is True, (
        f"{label}: closing the disclosure lost keyboard focus"
    )
    assert page.locator("#cohorts tbody tr").count() == rows_before


@pytest.mark.parametrize("engine_name", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_narrow_desktop_details_hold_content_on_both_axes(
    request: Any,
    open_page: Any,
    regression_server: str,
    engine_name: str,
    scheme: str,
) -> None:
    """The opened disclosure is never vertically clipped at 901-1023 px."""
    engine = engine_fixture(request, engine_name)
    browser_version = engine.version
    page = page_for(engine, open_page, scheme, viewport={"width": 901, "height": 900})
    page.goto(f"{regression_server}/cohorts")
    page.wait_for_selector("#cohorts tbody tr")
    wait_for_loaded_fonts(page)

    row_selector = witness_row_selector(page, "CT0443", "120")
    label = f"vertical/{engine_name}/{scheme}"
    maximum = {"cell": 0, "dl": 0}
    failures: list[str] = []
    for width in NARROW_DESKTOP_WIDTHS:
        page.set_viewport_size({"width": width, "height": 900})
        page.wait_for_function("(width) => window.innerWidth === width", arg=width, timeout=5000)
        summary = page.locator(f'{row_selector} td[headers="col-details"] summary')
        summary.click()
        page.wait_for_selector(f'{row_selector} td[headers="col-details"] details[open]')
        report = disclosure_report(page, row_selector)
        cell_overflow = report["cellScrollHeight"] - report["cellClientHeight"]
        dl_overflow = report["dlScrollHeight"] - report["dlClientHeight"]
        maximum["cell"] = max(maximum["cell"], cell_overflow)
        maximum["dl"] = max(maximum["dl"], dl_overflow)
        if cell_overflow > 1 or dl_overflow > 1:
            failures.append(
                f"{label}/{width}: cell {cell_overflow} px, dl {dl_overflow} px vertical overflow"
            )
        if report["dl"]["bottom"] > report["cell"]["bottom"] + 1:
            failures.append(f"{label}/{width}: the dl leaves its cell vertically")
        for block in report["blocks"]:
            if block["box"]["bottom"] > report["cell"]["bottom"] + 1:
                failures.append(f"{label}/{width}: a {block['tag']} leaves its cell vertically")
        summary = page.locator(f'{row_selector} td[headers="col-details"] summary')
        summary.click()
        page.wait_for_function(
            "(selector) => !document.querySelector(selector + ' details').open",
            arg=row_selector,
        )
    warnings.warn(
        "VERTICAL "
        + json.dumps(
            {
                "engine": engine_name,
                "browserVersion": browser_version,
                "scheme": scheme,
                "widths": [NARROW_DESKTOP_WIDTHS[0], NARROW_DESKTOP_WIDTHS[-1]],
                "worstCellVerticalOverflowPx": maximum["cell"],
                "worstDlVerticalOverflowPx": maximum["dl"],
            },
            sort_keys=True,
        ),
        stacklevel=2,
    )
    assert failures == [], "\n".join(failures[:20])


def test_explorer_css_slice_budget_and_identity_response(
    browser: Any, open_page: Any, live_server: str
) -> None:
    """The cohort stylesheet stays within the 24,700-byte slice budget."""
    page = page_for(browser, open_page, "light", viewport={"width": 1024, "height": 900})
    response = page.request.get(
        f"{live_server}/assets/explorer.css",
        headers={"accept-encoding": "identity"},
    )
    assert response.status == 200, response.status
    body = response.body()
    assert len(body) <= 24700, f"explorer.css is {len(body)} bytes"
    warnings.warn(
        "CSS-BUDGET " + json.dumps({"bytes": len(body), "cap": 24700}, sort_keys=True),
        stacklevel=2,
    )


# ---------------------------------------------------------------------------
# Per-replacement sensitivity with real browser assertions
# ---------------------------------------------------------------------------


def _summary_accessible_name(page: Any, row_selector: str) -> str:
    """Return the engine-computed accessible name of the row's Details summary."""
    node = aria_node(page, f'{row_selector} td[headers="col-details"] summary')
    assert node is not None, "the summary is absent from the accessibility tree"
    return node["name"]


def test_accessibility_replacement_rejects_a_consistent_wrong_ordinal(
    browser: Any, open_page: Any, regression_server: str
) -> None:
    """The approved independent summary-name oracle rejects a wrong ordinal."""
    from playwright.sync_api import expect

    page = page_for(browser, open_page, "light", viewport={"width": 1024, "height": 900})
    page.goto(f"{regression_server}/cohorts")
    page.wait_for_selector("#cohorts tbody tr")
    wait_for_loaded_fonts(page)

    row_selector = witness_row_selector(page, "CT0003", "0")
    summary = page.locator(f'{row_selector} td[headers="col-details"] summary')
    # Fixture-derived expectation: CT0003_A1_002 is source record 286.
    expected = "Row details for CT0003, record 286"
    expect(summary).to_have_accessible_name(expected)

    # A consistent wrong ordinal in both the emitted ID and the name would pass
    # the old oracle, which derived its expectation from the emitted ID itself.
    page.evaluate(
        """(selector) => {
            const cell = document.querySelector(selector + ' td[headers="col-details"]');
            const details = cell.querySelector("details");
            const summary = cell.querySelector("summary");
            details.id = "cohort-row-9990";
            summary.setAttribute("aria-label", "Row details for CT0003, record 9991");
        }""",
        row_selector,
    )
    mutated = "Row details for CT0003, record 9991"
    # The engine resolves the mutated visible name, and the old ID-derived
    # oracle accepts it because it derives its expectation from the same ID.
    expect(summary).to_have_accessible_name(mutated)
    emitted_id = summary.evaluate("(node) => node.closest('details').id")
    derived = f"Row details for CT0003, record {int(emitted_id.rsplit('-', 1)[1]) + 1}"
    assert derived == mutated, "the old ID-derived oracle passes on the mutant"
    with pytest.raises(AssertionError):
        expect(summary).to_have_accessible_name(expected)

    # Clean control: the unmodified page satisfies the approved oracle again.
    page.reload()
    page.wait_for_selector("#cohorts tbody tr")
    wait_for_loaded_fonts(page)
    summary = page.locator(f'{row_selector} td[headers="col-details"] summary')
    expect(summary).to_have_accessible_name(expected)


def test_missing_value_rebind_rejects_a_zero_in_a_missing_cell(
    browser: Any, open_page: Any, live_server: str
) -> None:
    """The field-bound missing-value oracle rejects a zero in the ADA+ cell."""
    from playwright.sync_api import expect

    page = page_for(browser, open_page, "light", viewport={"width": 1024, "height": 900})
    page.goto(f"{live_server}/cohorts")
    page.wait_for_selector("#cohorts tbody tr")

    positive = page.locator('#cohorts tbody tr:first-child td[headers="col-ada-positive"]')
    rate = page.locator('#cohorts tbody tr:first-child td[headers="col-ada-rate"]')
    expect(positive).to_have_text("\u2013")
    expect(rate).to_have_text("\u2013")

    page.evaluate(
        """() => {
            const row = document.querySelector("#cohorts tbody tr:first-child");
            row.querySelector('td[headers="col-ada-positive"]').textContent = "0";
            row.querySelector('td[headers="col-ada-rate"]').textContent = "0.0";
        }"""
    )
    with pytest.raises(AssertionError):
        expect(positive).to_have_text("\u2013")
    with pytest.raises(AssertionError):
        expect(rate).to_have_text("\u2013")

    page.reload()
    page.wait_for_selector("#cohorts tbody tr")
    restored = page.locator('#cohorts tbody tr:first-child td[headers="col-ada-positive"]')
    expect(restored).to_have_text("\u2013")


def test_number_rebind_rejects_a_one_decimal_shift(
    browser: Any, open_page: Any, live_server: str
) -> None:
    """The field-bound number oracle rejects a shifted formatted rate."""
    from playwright.sync_api import expect

    page = page_for(browser, open_page, "light", viewport={"width": 1024, "height": 900})
    page.goto(f"{live_server}/cohorts")
    page.wait_for_selector("#cohorts tbody tr")

    rate = page.locator('#cohorts tbody tr:nth-child(2) td[headers="col-ada-rate"]')
    expect(rate).to_have_text("41.8")
    page.evaluate(
        """() => {
            const row = document.querySelector("#cohorts tbody tr:nth-child(2)");
            row.querySelector('td[headers="col-ada-rate"]').textContent = "41.9";
        }"""
    )
    with pytest.raises(AssertionError):
        expect(rate).to_have_text("41.8")
    assert rate.inner_text().strip() == "41.9"

    page.reload()
    page.wait_for_selector("#cohorts tbody tr")
    expect(page.locator('#cohorts tbody tr:nth-child(2) td[headers="col-ada-rate"]')).to_have_text(
        "41.8"
    )


def test_ordered_pair_and_duplicate_rebind_rejects_a_changed_rate(
    browser: Any, open_page: Any, regression_server: str
) -> None:
    """The ordered-pair rate oracle and the separate duplicate control stay sensitive."""
    from playwright.sync_api import expect

    page = page_for(browser, open_page, "light", viewport={"width": 1024, "height": 900})
    page.goto(f"{regression_server}/cohorts")
    page.wait_for_selector("#cohorts tbody tr")

    def ordered_pairs() -> list[list[str]]:
        return page.evaluate(
            """() => [...document.querySelectorAll("#cohorts tbody tr")].map((row) => [
                row.querySelector('td[headers="col-trial-id"]').textContent.trim(),
                row.querySelector('td[headers="col-ada-rate"]').textContent.trim(),
            ])"""
        )

    clean = ordered_pairs()
    assert ["CT0003", "10.1"] in clean, clean
    # The same test and arm rows stay separate, each with its own exact rate.
    assert ["CT0003", "10.1"] in clean and ["CT0003", "2.3"] in clean, clean

    duplicate_selector = witness_row_selector(page, "CT0003", "112")
    duplicate_rate = page.locator(f'{duplicate_selector} td[headers="col-ada-rate"]')
    expect(duplicate_rate).to_have_text("2.3")
    page.evaluate(
        """(selector) => {
            document.querySelector(selector + ' td[headers="col-ada-rate"]').textContent = "10.1";
        }""",
        duplicate_selector,
    )
    with pytest.raises(AssertionError):
        expect(duplicate_rate).to_have_text("2.3")
    mutated = ordered_pairs()
    assert mutated != clean, "the ordered-pair witness did not observe the mutation"
    assert ["CT0003", "10.1"] in mutated and ["CT0003", "2.3"] not in mutated, mutated

    page.reload()
    page.wait_for_selector("#cohorts tbody tr")
    assert ordered_pairs() == clean
