"""Pinned browser verification for the spec 004 revision 4 overview (slice 5).

The suite runs only inside the pinned Playwright runner of spec 003
(`pytest tests/frontend/ -m browser`). It serves the application on loopback
with a controlled four-file pinned-source fixture and the installed overview
bundle, so the requests, the two-stage delivery, the recovery controls, the
system theme, the responsive layout and the no-script shell are exercised as
public behaviour rather than reimplemented in the test.

The previous slice build is shipped under `src/ida/static/overview/`, so the
source checkout can serve the same content-addressed entry the production
image installs. External network access is never performed: every automatic
request is asserted to stay on the exact loopback origin.
"""

from __future__ import annotations

import base64
import contextlib
import csv
import hashlib
import io
import json
import math
import os
import re
import statistics
import urllib.request
import warnings
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

import ida.api_v2 as api_v2
import ida.data_v2 as data_v2
from ida.idc_manifest import V2_RUNTIME_FILES
from ida.models import Cohort

pytestmark = pytest.mark.browser

CONTROLLED_FIELDS = ["Table", "Column Header", "Allowed Value", "Value Order"]
VARIABLES_FIELDS = ["Table", "Column Header", "Explanation"]
HYPER = "Frequency of patients with hypersensitivity or injection site reactions"

DESKTOP_VIEWPORT = {"width": 1440, "height": 900}
PHONE_VIEWPORT = {"width": 390, "height": 844}
PHONE_DEVICES = {"chromium": "Pixel 7", "webkit": "iPhone 13"}

LIGHT_CANVAS = "rgb(237, 242, 246)"
DARK_CANVAS = "rgb(16, 29, 41)"

#: Directory of the controlled pinned-source dataset served by `overview_server`.
PINNED_DATA_DIR: Path | None = None


# ---------------------------------------------------------------------------
# Controlled pinned-source fixture
# ---------------------------------------------------------------------------


def _clinical(**overrides: str) -> dict[str, str]:
    values = dict.fromkeys(data_v2.CLINICAL_FIELDS, "")
    values.update(
        {
            "Trial ID": "CT1001",
            "IDC Row identifier": "CT1001_A1_001",
            "Immunogenicity testing": "Anti-Alpha Antibodies",
            "Molecule Assessed for ADA INN Name": "Alpha",
            "Therapeutic Assessed for ADA ID": "T1",
            "Therapeutic Exposure Status": "Therapeutic Exposed",
            "Disease Indication Category": "Disease A",
            "Therapeutic Route of Administration": "Subcutaneous",
            "Randomized or Not Randomized": "Yes",
            "Trial Start Date": "2001-05-01",
            "Number of Patients analyzed for ADA": "20",
            "Number of ADA+ patients": "10",
            "Frequency of ADA+ patients": "50",
            "ADA detection assay used": "Assay A",
            "Trial External Source": "Clinicaltrials.gov",
            "External Source Identifier": "NCT00611208",
        }
    )
    values.update(overrides)
    return values


def _therapeutic(**overrides: str) -> dict[str, str]:
    values = dict.fromkeys(data_v2.THERAPEUTIC_FIELDS, "")
    values.update({"Therapeutic ID": "T1", "Protein Modality": "Protein", "Species": "Human"})
    values.update(overrides)
    return values


def _csv_bytes(fields: Sequence[str], records: list[dict[str, str]]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(fields)
    writer.writerows([[record[field] for field in fields] for record in records])
    return buffer.getvalue().encode("utf-8")


def _rows() -> list[dict[str, str]]:
    rows = [
        _clinical(),
        _clinical(
            **{
                "Trial ID": "CT1002",
                "IDC Row identifier": "CT1002_A1_001",
                "Molecule Assessed for ADA INN Name": "Alpha",
                "Trial Start Date": "2002-01-01",
                "Number of Patients analyzed for ADA": "8",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "12.5",
                "ADA detection assay used": "",
                "Trial External Source": "Journal Article",
                "External Source Identifier": "10.1002/example(A)+B",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT1001",
                "IDC Row identifier": "CT1001_A2_001",
                "Molecule Assessed for ADA INN Name": "Alpha",
                "Therapeutic Route of Administration": "Intravenous",
                "Number of Patients analyzed for ADA": "20",
                "Number of ADA+ patients": "4",
                "Frequency of ADA+ patients": "20",
                "Trial External Source": "EU Clinical Trials Register",
                "External Source Identifier": "2004-001236-23",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT1003",
                "IDC Row identifier": "CT1003_A1_001",
                "Molecule Assessed for ADA INN Name": "Beta",
                "Therapeutic Route of Administration": "Intravenous",
                "Number of Patients analyzed for ADA": "12",
                "Number of ADA+ patients": "12",
                "Frequency of ADA+ patients": "100",
                "Trial External Source": "",
                "External Source Identifier": "",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT1004",
                "IDC Row identifier": "CT1004_A1_001",
                "Molecule Assessed for ADA INN Name": "Beta",
                "Trial Start Date": "",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "0",
                "Frequency of ADA+ patients": "0",
                "Trial External Source": "FDA Label",
                "External Source Identifier": "NCT00611208",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT1005",
                "IDC Row identifier": "CT1005_A1_001",
                "Molecule Assessed for ADA INN Name": "Gamma",
                "Trial Start Date": "2004-03-01",
                "Number of Patients analyzed for ADA": "15",
                "Number of ADA+ patients": "3",
                "Frequency of ADA+ patients": "20",
                "Trial External Source": "Journal Article",
                "External Source Identifier": "<b>x</b>",
            }
        ),
        # Therapeutic-naive partition, both spellings.
        _clinical(
            **{
                "Trial ID": "CT1006",
                "IDC Row identifier": "CT1006_A1_001",
                "Molecule Assessed for ADA INN Name": "Delta",
                "Therapeutic Exposure Status": "Therapeutic Naive",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "10",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT1007",
                "IDC Row identifier": "CT1007_A1_001",
                "Molecule Assessed for ADA INN Name": "Delta",
                "Therapeutic Exposure Status": "Therapeutic Naïve",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "10",
                # A naive row whose source type has no fixed link template:
                # the identifier stays literal and must never become an anchor.
                "Trial External Source": "Journal Article",
                "External Source Identifier": "<b>x</b>",
            }
        ),
        # Excluded exposure and a missing denominator row.
        _clinical(
            **{
                "Trial ID": "CT1008",
                "IDC Row identifier": "CT1008_A1_001",
                "Therapeutic Exposure Status": "",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT1009",
                "IDC Row identifier": "CT1009_A1_001",
                "Number of Patients analyzed for ADA": "",
                "Number of ADA+ patients": "",
                "Frequency of ADA+ patients": "95",
            }
        ),
    ]
    return rows


def _write_dataset(directory: Path, rows: Sequence[dict[str, str]] | None = None) -> None:
    therapeutics = [
        _therapeutic(),
        _therapeutic(**{"Therapeutic ID": "T2", "Protein Modality": "Monoclonal antibody"}),
        _therapeutic(**{"Therapeutic ID": "T3", "Protein Modality": "Monoclonal Antibody"}),
    ]
    (directory / "clinical_trials.csv").write_bytes(
        _csv_bytes(data_v2.CLINICAL_FIELDS, _rows() if rows is None else rows)
    )
    (directory / "therapeutics.csv").write_bytes(
        _csv_bytes(data_v2.THERAPEUTIC_FIELDS, therapeutics)
    )
    (directory / "controlled_language.csv").write_bytes(
        _csv_bytes(
            CONTROLLED_FIELDS,
            [
                {
                    "Table": "clinical_trials",
                    "Column Header": "Disease Indication Category",
                    "Allowed Value": "Disease A",
                    "Value Order": "1",
                },
                {
                    "Table": "therapeutics",
                    "Column Header": "Species",
                    "Allowed Value": "Human",
                    "Value Order": "1",
                },
            ],
        )
    )
    (directory / "variables_explained.csv").write_bytes(
        _csv_bytes(
            VARIABLES_FIELDS,
            [
                {
                    "Table": "clinical_trials",
                    "Column Header": "Trial ID",
                    "Explanation": "Trial identifier.",
                },
                {
                    "Table": "therapeutics",
                    "Column Header": "Therapeutic ID",
                    "Explanation": "Unique therapeutic identifier.",
                },
            ],
        )
    )


@contextlib.contextmanager
def _scoped_dataset(directory: Path, rows: Sequence[dict[str, str]]) -> Iterator[None]:
    """Serve one controlled source variant for a single test.

    The session server reads the snapshot from ``IDA_DATA_DIR`` per request,
    so a scoped dataset gives the nonmatching-route and neither-route cases a
    real, internally consistent summary and observation payload instead of a
    fabricated response.
    """
    _write_dataset(directory, rows)
    digests = {
        name: hashlib.sha256((directory / name).read_bytes()).hexdigest()
        for name in V2_RUNTIME_FILES
    }
    original_files = data_v2.FILES
    previous = os.environ.get("IDA_DATA_DIR")
    data_v2.FILES = {**data_v2.FILES, **digests}
    os.environ["IDA_DATA_DIR"] = str(directory)
    api_v2.reset_v2_cache()
    try:
        yield
    finally:
        data_v2.FILES = original_files
        if previous is None:
            os.environ.pop("IDA_DATA_DIR", None)
        else:
            os.environ["IDA_DATA_DIR"] = previous
        api_v2.reset_v2_cache()


def _controlled_cohorts() -> list[Cohort]:
    return [
        Cohort(
            row_id="CT1001_A1_001",
            trial_id="CT1001",
            inn_name="Alpha",
            indication_category="Disease A",
            route="Subcutaneous",
            n_analyzed=20,
            n_ada_positive=10,
            ada_frequency_percent=50.0,
        )
    ]


@pytest.fixture(scope="session")
def overview_server(live_server: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Serve the app on the controlled loopback server and pinned-source fixture.

    Reuses the session `live_server` of spec 003 so the controlled cohort
    dependency it installs stays in place for every browser module, including
    the spec 003 unavailable-state pages.
    """
    global PINNED_DATA_DIR
    directory = tmp_path_factory.mktemp("overview-data")
    _write_dataset(directory)
    PINNED_DATA_DIR = directory
    original_files = data_v2.FILES
    digests = {
        name: hashlib.sha256((directory / name).read_bytes()).hexdigest()
        for name in V2_RUNTIME_FILES
    }
    data_v2.FILES = {**data_v2.FILES, **digests}
    api_v2.reset_v2_cache()
    try:
        yield live_server
    finally:
        data_v2.FILES = original_files
        api_v2.reset_v2_cache()


@pytest.fixture(scope="session")
def playwright_instance(playwright_session: Any) -> Iterator[Any]:
    """Reuse the single sync Playwright instance of the session.

    `tests/frontend/conftest.py` opens one `sync_playwright()` for the whole
    session because a second one in the same thread raises "It looks like you
    are using Playwright Sync API inside the asyncio loop".
    """
    yield playwright_session


@pytest.fixture(autouse=True)
def _pinned_dataset_environment(overview_server: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep `IDA_DATA_DIR` on the controlled dataset for every test of this module.

    `tests/conftest.py` points `IDA_DATA_DIR` at an empty directory for each
    test, which would run after the session server starts. Re-point it here so
    the v2 snapshot is verified against the controlled pinned source.
    """
    assert PINNED_DATA_DIR is not None
    monkeypatch.setenv("IDA_DATA_DIR", str(PINNED_DATA_DIR))
    api_v2.reset_v2_cache()


@pytest.fixture(scope="session")
def chromium_browser(playwright_instance: Any) -> Iterator[Any]:
    instance = playwright_instance.chromium.launch()
    try:
        yield instance
    finally:
        instance.close()


@pytest.fixture(scope="session")
def firefox_browser(playwright_instance: Any) -> Iterator[Any]:
    instance = playwright_instance.firefox.launch()
    try:
        yield instance
    finally:
        instance.close()


@pytest.fixture(scope="session")
def webkit_browser(playwright_instance: Any) -> Iterator[Any]:
    instance = playwright_instance.webkit.launch()
    try:
        yield instance
    finally:
        instance.close()


@pytest.fixture(scope="session")
def all_browsers(
    chromium_browser: Any, firefox_browser: Any, webkit_browser: Any
) -> dict[str, Any]:
    return {"chromium": chromium_browser, "firefox": firefox_browser, "webkit": webkit_browser}


# ---------------------------------------------------------------------------
# Probes
# ---------------------------------------------------------------------------


def open_page(engine: Any, *, scheme: str = "light", javascript: bool = True, **kwargs: Any) -> Any:
    context = engine.new_context(
        viewport=DESKTOP_VIEWPORT,
        color_scheme=scheme,
        java_script_enabled=javascript,
        **kwargs,
    )
    return context.new_page()


def phone_page(playwright: Any, engine: Any, name: str, scheme: str = "light") -> Any:
    options = dict(playwright.devices[PHONE_DEVICES[name]])
    options.pop("default_browser_type", None)
    options["viewport"] = dict(PHONE_VIEWPORT)
    options["color_scheme"] = scheme
    context = engine.new_context(**options)
    return context.new_page()


def open_chart_data(page: Any, *ids: str) -> None:
    """Open the named native chart-data disclosures (all when none is named).

    The disclosure rows are mounted only while open, so a caller reading table
    content has to open the disclosure through its summary, exactly as a user
    would. A synthetic click fires the native toggle that Svelte binds to.
    """
    if ids:
        for node_id in ids:
            page.wait_for_selector(f"#{node_id}", state="attached")
        nodes = [page.locator(f"#{node_id}") for node_id in ids]
    else:
        nodes = [
            page.locator("details.chart-data").nth(index)
            for index in range(page.locator("details.chart-data").count())
        ]
    for node in nodes:
        node.evaluate(
            """(node) => {
                if (!node || node.tagName !== 'DETAILS' || node.open) return;
                const summary = node.querySelector(':scope > summary');
                if (summary) summary.click();
            }"""
        )


def wait_ready(page: Any) -> None:
    page.wait_for_selector("#overview-content", state="attached")
    page.wait_for_selector("#kpi-cohorts")
    open_chart_data(page)
    page.wait_for_selector("#c2-table", state="attached")


def wait_details(page: Any) -> None:
    page.wait_for_selector("#observations-table")
    open_chart_data(page)
    page.wait_for_selector("#c2-table", state="attached")


def collectors(page: Any) -> dict[str, list[str]]:
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    return {"requests": requests}


def external_requests(urls: Sequence[str], origin: str) -> list[str]:
    from urllib.parse import urlsplit

    approved = urlsplit(origin)
    found = []
    for url in urls:
        candidate = urlsplit(url)
        if (
            candidate.scheme != approved.scheme
            or candidate.hostname != approved.hostname
            or candidate.port != approved.port
        ):
            found.append(url)
    return found


def layout_offenders(page: Any) -> dict[str, Any]:
    return page.evaluate(
        """() => {
            const offenders = [];
            const intrinsic = [];
            for (const element of document.body.querySelectorAll('*')) {
                // SVG text has no CSS content box; its client/scroll widths are
                // glyph metrics, not layout overflow, so the AC14 content gate
                // covers HTML elements and the document width only.
                if (element instanceof SVGElement) continue;
                if (element.classList.contains('visually-hidden')) continue;
                // The stacked observations table keeps its real column headers
                // for assistive technology and visually clips them, exactly
                // like the cohort table head below the phone breakpoint. Only
                // the actually clipped header is exempt: if the phone CSS (or
                // any later change) exposes the head, its cells are checked
                // like every other element so visible overflow is still caught.
                const observationHead = document.querySelector('#observations-table thead');
                let observationHeadClipped = false;
                if (observationHead) {
                    const headStyle = getComputedStyle(observationHead);
                    const headRect = observationHead.getBoundingClientRect();
                    observationHeadClipped = headStyle.position === 'absolute'
                        && headStyle.overflow !== 'visible'
                        && headStyle.clip !== 'auto'
                        && headRect.width <= 1.5
                        && headRect.height <= 1.5;
                }
                if (observationHead && observationHeadClipped
                    && (element === observationHead
                        || observationHead.contains(element))) continue;
                // The phone section row is the one permitted local horizontal
                // scroller: its own rect stays in the viewport, its offscreen
                // links live inside the row's scrollport. The nav container
                // itself is still checked like every other element, and is
                // exempt only from the intrinsic-width rule because it is the
                // scroller.
                const isNav = element.id === 'overview-sections';
                const inSectionRow = !isNav && element.closest('#overview-sections') !== null;
                const rect = element.getBoundingClientRect();
                if (rect.width === 0 && rect.height === 0) continue;
                const named = element.tagName.toLowerCase()
                    + (element.id ? '#' + element.id : '');
                if (!inSectionRow
                    && (rect.right > window.innerWidth + 0.5 || rect.left < -0.5)) {
                    offenders.push(named);
                }
                if (!inSectionRow && !isNav
                    && element.clientWidth > 0 && element.scrollWidth > element.clientWidth + 1) {
                    intrinsic.push(named);
                }
            }
            return {
                viewport: window.innerWidth,
                document: document.documentElement.scrollWidth,
                offenders,
                intrinsic,
                meta: document.querySelector('meta[name="viewport"]')?.getAttribute('content'),
            };
        }"""
    )


def control_boxes(page: Any, selectors: Sequence[str]) -> dict[str, Any]:
    boxes = {}
    for selector in selectors:
        locator = page.locator(selector).first
        if locator.count() == 0:
            continue
        box = locator.bounding_box()
        assert box is not None, selector
        boxes[selector] = box
    return boxes


def undersized_controls(page: Any, selectors: Sequence[str]) -> list[dict[str, Any]]:
    """Return every matching control whose actual hit box is below 44 x 44."""
    return page.evaluate(
        """(selectors) => {
            const small = [];
            for (const selector of selectors) {
                const nodes = document.querySelectorAll(selector);
                nodes.forEach((node, index) => {
                    const rect = node.getBoundingClientRect();
                    if (rect.width < 44 || rect.height < 44) {
                        small.push({
                            selector,
                            index,
                            width: Math.round(rect.width * 100) / 100,
                            height: Math.round(rect.height * 100) / 100,
                        });
                    }
                });
            }
            return small;
        }""",
        list(selectors),
    )


#: Controls that must reach a 44 x 44 CSS px area on the phone overview.
PHONE_CONTROLS = (
    "#filter-indication",
    "#filter-route",
    "#filter-scale",
    'label[for="filter-baseline"]',
    'label[for="filter-hide-small"]',
    "#apply-overview-filters",
    "#overview-filters select",
    "#phone-filters > summary",
    "#filter-chips button",
    "#reset-overview",
    "#c7-reset",
    ".why summary",
    ".group-details > summary",
)

#: Every table/action/control selector that must expose a 44 x 44 hit area.
PHONE_HIT_AREAS = PHONE_CONTROLS + (
    "#observations-table a",
    "#baseline-table a",
    "#baseline-table-empty a",
    "#c4-across-studies-table a",
    "#c4-contrasts-table a",
    "#panel-c3 table a",
    ".chart-action",
    "#c5-table button",
    "#c2-data > summary",
    "#c4-across-data > summary",
    "#c4-contrasts-data > summary",
    "#c5-data > summary",
    "#baseline-data > summary",
    ".c5-year-details > summary",
    "#observations-prev",
    "#observations-next",
    "details.why a",
    "#summary-retry",
    "#invalid-retry",
    "#observations-retry",
    "#empty-observations-retry",
    "#unavailable-cohort-link",
    "#unavailable-download-link",
    "#invalid-reset-link",
    "#empty-reset",
    "#reset-overview",
    "#c7-reset",
    "#reload-details",
    "#reload-overview",
)


def expand_disclosures(page: Any) -> None:
    """Open every disclosure so its controls take part in hit testing.

    Each disclosure is toggled in its own protocol round trip, so a state
    update from one toggle is flushed before the next, and a rapid synthetic
    burst cannot leave only the last of several keyed disclosures open.
    """
    selector = (
        "details.why, details.group-details, details.chart-data, "
        "details.c5-year-details, #phone-filters"
    )
    # Opening one chart-data disclosure can mount new nested disclosures, which
    # shifts the node list. Repeat until every disclosure is open so a late
    # remount cannot leave the last ones closed.
    for _ in range(6):
        if page.evaluate(
            "(sel) => [...document.querySelectorAll(sel)].every((node) => node.open)",
            selector,
        ):
            return
        count = page.locator(selector).count()
        for index in range(count):
            node = page.locator(selector).nth(index)
            node.evaluate(
                """(node) => {
                    if (node.open) return;
                    const summary = node.querySelector(':scope > summary');
                    if (summary) summary.click();
                    else node.open = true;
                }"""
            )


def hit_test_offenders(page: Any, selectors: Sequence[str]) -> list[dict[str, Any]]:
    """Return controls whose center or inset edge is not the control itself."""
    return page.evaluate(
        """async (selectors) => {
            const offenders = [];
            const describe = (node) => node
                ? node.tagName.toLowerCase() + (node.id ? '#' + node.id : '') : null;
            const frame = () => new Promise((resolve) => requestAnimationFrame(resolve));
            for (const selector of selectors) {
                const nodes = [...document.querySelectorAll(selector)];
                for (const [index, node] of nodes.entries()) {
                    if (!(node instanceof HTMLElement)) continue;
                    const rect = node.getBoundingClientRect();
                    if (rect.width === 0 || rect.height === 0) continue;
                    // Scroll explicitly and wait one frame: native scrollIntoView
                    // animates under the stylesheet's smooth scrolling, which
                    // would otherwise leave the point outside the viewport.
                    const top = window.scrollY + rect.top
                        - window.innerHeight / 2 + rect.height / 2;
                    window.scrollTo({top, left: 0, behavior: 'instant'});
                    await frame();
                    const box = node.getBoundingClientRect();
                    const points = [
                        [box.left + 3, box.top + 3],
                        [box.right - 3, box.top + 3],
                        [box.left + 3, box.bottom - 3],
                        [box.right - 3, box.bottom - 3],
                        [box.left + box.width / 2, box.top + box.height / 2],
                    ];
                    for (const [x, y] of points) {
                        const hit = document.elementFromPoint(x, y);
                        const wrapped = hit instanceof HTMLLabelElement
                            && (hit.control === node || hit.contains(node));
                        if (!hit || !(hit === node || node.contains(hit) || wrapped)) {
                            offenders.push({
                                selector,
                                index,
                                point: [Math.round(x), Math.round(y)],
                                hit: describe(hit),
                            });
                            break;
                        }
                    }
                }
            }
            return offenders;
        }""",
        list(selectors),
    )


def focus_and_activate(page: Any, selector: str) -> None:
    """Focus a real control and activate it with the keyboard."""
    page.locator(selector).first.focus()
    assert page.evaluate(
        "(selector) => document.activeElement === document.querySelector(selector)",
        selector,
    )
    page.keyboard.press("Enter")


def keyboard_focus_ring_visible(page: Any, selector: str) -> bool:
    """Return whether the control shows a visible focus ring after keyboard use."""
    locator = page.locator(selector).first
    locator.focus()
    # One keyboard round-trip makes the focus origin keyboard-visible.
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Tab")
    return page.evaluate(
        """(selector) => {
            const node = document.activeElement;
            if (!node || !node.matches(selector)) return false;
            const style = getComputedStyle(node);
            return style.outlineStyle !== 'none' || style.outlineWidth !== '0px'
                || style.boxShadow !== 'none';
        }""",
        selector,
    )


def assert_deadline_boundary(
    *,
    pending_at_ms: int,
    failed_at_ms: int,
    deadline_ms: int = 5000,
    tolerance_ms: int = 2,
    expected_pending_ms: int | None = None,
) -> None:
    """Require a stage to be pending pre-deadline and fail at its own deadline.

    ``pending_at_ms`` is sampled on the frozen clock before the deadline;
    ``failed_at_ms`` is the actual signal-abort time relative to the stage
    request start, sampled with ``run_for`` so an early timer keeps its own
    timestamp. A failure before the boundary or one that only appears later is
    rejected; the ±2 ms window admits only the boundary itself, not the
    reviewer's +4,990 ms early-expiry counterexample.
    """
    expected = deadline_ms - 20 if expected_pending_ms is None else expected_pending_ms
    assert pending_at_ms == expected, "not sampled just before its own deadline"
    assert deadline_ms - tolerance_ms <= failed_at_ms <= deadline_ms + tolerance_ms, (
        "did not fail at its deadline"
    )


def install_deadline_clock(
    page: Any,
    deadline_shift_ms: int = 0,
    abort_shift_ms: int = 0,
    fetch_shift_ms: int = 0,
    noop_abort_after_ms: int = 0,
) -> None:
    """Record each stage's timer start, fetch start, and first signal abort.

    The stage timer is created before its request event, so measuring the
    request is too late for a boundary assertion. This init script records the
    exact ``Date.now()`` at ``setTimeout(..., 5000)`` creation and records every
    stage fetch together with the exact ``AbortSignal`` it was given. Only the
    first ``AbortController.abort`` that actually transitions a signal is
    recorded, so a later no-op call on an already-aborted signal cannot replace
    an early abort time. ``deadline_shift`` moves the whole stage timer;
    ``abort_shift`` keeps the recorded 5 s boundary but fires the callback early
    or late; ``fetch_shift`` genuinely delays the request start; and
    ``noop_abort_after_ms`` schedules a second, no-op ``abort()`` after the real
    early transition on the same signal.
    """
    script = """
        (() => {
            const shift = __SHIFT__;
            const abortShift = __ABORT_SHIFT__;
            const fetchShift = __FETCH_SHIFT__;
            const noopAfter = __NOOP_AFTER__;
            window.__stageDeadlines = [];
            window.__stageStarts = [];
            window.__stageFetches = [];
            window.__stageAborts = [];
            window.__stageAbortCalls = [];
            const originalTimeout = window.setTimeout;
            window.setTimeout = function (callback, delay, ...args) {
                if (delay === 5000 || delay === 5000 + shift) {
                    window.__stageStarts.push(Date.now());
                    window.__stageDeadlines.push(Date.now() + 5000 + shift);
                    delay = 5000 + shift + abortShift;
                }
                return originalTimeout.call(this, callback, delay, ...args);
            };
            const originalFetch = window.fetch;
            window.fetch = function (input, ...args) {
                const url = typeof input === "string" ? input : (input && input.url) || "";
                if (!url.includes("/overview/")) {
                    return originalFetch.apply(this, [input, ...args]);
                }
                const init = args[0];
                const signal = (init && init.signal) || (input && input.signal) || null;
                const target = this;
                const callArgs = [input, ...args];
                const invoke = () => {
                    window.__stageFetches.push({ url, signal, start: Date.now() });
                    return originalFetch.apply(target, callArgs);
                };
                if (fetchShift) {
                    return new Promise((resolve, reject) => {
                        originalTimeout.call(window, () => {
                            try {
                                resolve(invoke());
                            } catch (error) {
                                reject(error);
                            }
                        }, fetchShift);
                    });
                }
                return invoke();
            };
            const originalAbort = AbortController.prototype.abort;
            AbortController.prototype.abort = function (...args) {
                // Every caller, including the on-time no-op below, goes through
                // this same public method. Calls and actual transitions are
                // recorded separately: a signal aborts once, but the wrapper
                // may legitimately be called again on the dead signal.
                const time = Date.now();
                const signal = this.signal;
                const wasAborted = signal.aborted;
                window.__stageAbortCalls.push({ time, signal, wasAborted });
                if (!wasAborted) {
                    window.__stageAborts.push({ time, signal });
                    if (noopAfter > 0) {
                        const controller = this;
                        originalTimeout.call(window, () => {
                            AbortController.prototype.abort.call(controller);
                        }, noopAfter);
                    }
                }
                return originalAbort.apply(this, args);
            };
        })();
        """
    page.add_init_script(
        script.replace("__SHIFT__", str(deadline_shift_ms))
        .replace("__ABORT_SHIFT__", str(abort_shift_ms))
        .replace("__FETCH_SHIFT__", str(fetch_shift_ms))
        .replace("__NOOP_AFTER__", str(noop_abort_after_ms))
    )


def stage_fetch_start(page: Any) -> int:
    """Return the controlled-clock start of the latest overview stage request."""
    start = page.evaluate("() => window.__stageFetches.at(-1)?.start")
    assert isinstance(start, int), "the stage request was never issued"
    return start


def _abort_calls(page: Any) -> dict[str, Any]:
    """Count wrapper calls and real transitions on the latest request's signal.

    The on-time no-op is issued through the same public ``abort()`` method, so
    a recorder that treats every call as an abort would report two transitions
    here. Only one signal actually transitioned: the early one.
    """
    return page.evaluate(
        """() => {
            const request = window.__stageFetches.at(-1);
            if (!request) return {error: 'the stage request was never issued'};
            const calls = window.__stageAbortCalls.filter(
                (entry) => entry.signal === request.signal
            );
            const transitions = window.__stageAborts.filter(
                (entry) => entry.signal === request.signal
            );
            return {
                calls: calls.length,
                transitions: transitions.length,
                was_aborted: calls.map((entry) => entry.wasAborted),
            };
        }"""
    )


def freeze_stage_before_deadline(page: Any, start: int) -> int:
    """Freeze the clock 20 ms before the request's 5 s deadline."""
    # Playwright's pause_at takes epoch seconds, while Date.now reports ms.
    page.clock.pause_at((start + 4980) / 1000)
    now = page.evaluate("() => Date.now()")
    assert now == start + 4980, (now, start)
    return now - start


def freeze_stage_before_timer_deadline(page: Any, start: int) -> tuple[int, int]:
    """Freeze 20 ms before the stage timer's own deadline.

    Unlike ``freeze_stage_before_deadline``, the target is derived from the
    recorded timer deadline, so a request that genuinely began after its timer
    is still sampled before the timer fires. Returns the pending age relative to
    the request start and the independently computed expectation for it.
    """
    timer_start = page.evaluate("() => window.__stageStarts.at(-1)")
    deadline = page.evaluate("() => window.__stageDeadlines.at(-1)")
    assert isinstance(timer_start, int), "the stage timer was never created"
    assert isinstance(deadline, int), "the stage deadline was never created"
    assert deadline == timer_start + 5000, (timer_start, deadline)
    target = deadline - 20
    page.clock.pause_at(target / 1000)
    now = page.evaluate("() => Date.now()")
    assert now == target, (now, target)
    return now - start, target - start


def fail_stage_at_exact_deadline(page: Any, start: int, failure_selector: str) -> int:
    """Advance to the stage timer's boundary and sample this request's abort.

    The returned value is the controlled-clock time of the ``abort()`` call that
    rejected *this* stage fetch, relative to the start of that fetch. The abort
    is paired with the exact ``AbortSignal`` handed to the request, and the
    ``start`` argument is checked against the recorded request start, so an
    implementation whose signal expires early relative to its own request (or a
    later unrelated abort) cannot pass by keeping the scheduled timer time.
    """
    deadline = page.evaluate("() => window.__stageDeadlines.at(-1)")
    assert isinstance(deadline, int), "the stage deadline was never created"
    # Advance with run_for so every due timer fires at its own scheduled time.
    # A jump (pause_at) would report the target time even for an early timer.
    # The running clock can already have passed the boundary between the
    # pre-deadline sample and this call, in which case the timer has fired.
    now = page.evaluate("() => Date.now()")
    remaining = deadline - now
    if remaining > 0:
        page.clock.run_for(remaining)
    page.wait_for_selector(failure_selector)
    result = page.evaluate(
        """(start) => {
            const request = window.__stageFetches.at(-1);
            if (!request) return {error: 'the stage request was never issued'};
            if (request.start !== start) {
                return {error: 'request start changed', got: request.start};
            }
            const aborts = window.__stageAborts.filter(
                (entry) => entry.signal === request.signal && entry.time >= request.start
            );
            if (!aborts.length) return {error: 'no abort for this request signal'};
            // The first real transition on this signal, never a later no-op.
            return {elapsed: aborts[0].time - request.start};
        }""",
        start,
    )
    assert "elapsed" in result, result["error"]
    return int(result["elapsed"])


def touch_edge_activate(page: Any, selector: str) -> None:
    """Touch the inset edge of a control, not just its center."""
    locator = page.locator(selector).first
    locator.scroll_into_view_if_needed()
    box = locator.bounding_box()
    assert box is not None, selector
    page.touchscreen.tap(box["x"] + 3, box["y"] + 3)


def touch_swipe(page: Any, x: float, y: float, x_distance: int) -> None:
    """Dispatch a real trusted touch drag through the DevTools protocol.

    ``page.touchscreen`` only exposes taps in this Playwright build, so a real
    touch drag is driven by CDP touch events. WebKit has no equivalent here;
    its confinement evidence stays keyboard focus based and is reported
    separately from physical iOS touch.
    """
    session = page.context.new_cdp_session(page)
    start_x = x
    try:
        session.send(
            "Input.dispatchTouchEvent",
            {
                "type": "touchStart",
                "touchPoints": [{"id": 1, "x": start_x, "y": y}],
            },
        )
        steps = 8
        for step in range(1, steps + 1):
            session.send(
                "Input.dispatchTouchEvent",
                {
                    "type": "touchMove",
                    "touchPoints": [
                        {
                            "id": 1,
                            "x": start_x + (x_distance * step) / steps,
                            "y": y,
                        }
                    ],
                },
            )
            page.evaluate("() => new Promise((resolve) => requestAnimationFrame(resolve))")
        session.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    finally:
        session.detach()


def _control_probe(page: Any, selector: str) -> dict[str, Any]:
    """Probe every matching node, not just the first one.

    Hidden and disabled siblings are reported separately from undersized or
    occluded controls, so a state probe cannot accept a hidden first match
    while an unusable visible sibling stays unchecked.
    """
    return page.evaluate(
        """(selector) => {
            const result = {count: 0, hidden: [], disabled: [], undersized: [], occluded: []};
            const nodes = [...document.querySelectorAll(selector)];
            result.count = nodes.length;
            const describe = (node) => node
                ? node.tagName.toLowerCase() + (node.id ? '#' + node.id : '') : null;
            nodes.forEach((node, index) => {
                if (!(node instanceof HTMLElement)) {
                    result.hidden.push({index});
                    return;
                }
                const style = getComputedStyle(node);
                const rect = node.getBoundingClientRect();
                const check = node.checkVisibility ? node.checkVisibility({
                    checkOpacity: true,
                    checkVisibilityCSS: true,
                }) : true;
                const visible = check && style.visibility !== 'hidden'
                    && style.display !== 'none' && Number(style.opacity) !== 0
                    && rect.width > 0 && rect.height > 0;
                if (!visible) {
                    result.hidden.push({index});
                    return;
                }
                if (node.matches(':disabled')
                    || node.getAttribute('aria-disabled') === 'true') {
                    result.disabled.push({index});
                    return;
                }
                if (rect.width < 44 || rect.height < 44) {
                    result.undersized.push({
                        index,
                        width: Math.round(rect.width * 100) / 100,
                        height: Math.round(rect.height * 100) / 100,
                    });
                    return;
                }
                node.scrollIntoView({block: 'center', inline: 'center'});
                const box = node.getBoundingClientRect();
                // Edge midpoints and the center stay inside rounded controls
                // (pills, bordered buttons) while still detecting an occluder
                // at any edge of the actual hit area.
                const points = [
                    [box.left + box.width / 2, box.top + 3],
                    [box.left + box.width / 2, box.bottom - 3],
                    [box.left + 3, box.top + box.height / 2],
                    [box.right - 3, box.top + box.height / 2],
                    [box.left + box.width / 2, box.top + box.height / 2],
                ];
                for (const [x, y] of points) {
                    const hit = document.elementFromPoint(x, y);
                    const wrapped = hit instanceof HTMLLabelElement
                        && (hit.control === node || hit.contains(node));
                    if (!hit || !(hit === node || node.contains(hit) || wrapped)) {
                        result.occluded.push({
                            index,
                            point: [Math.round(x), Math.round(y)],
                            hit: describe(hit),
                        });
                        break;
                    }
                }
            });
            return result;
        }""",
        selector,
    )


#: Form controls expected in every state whose accepted summary renders the
#: filter form; the full group is checked, not a handpicked first select.
PHONE_FILTER_FORM = (
    "#filter-indication",
    "#filter-route",
    "#filter-modality",
    "#filter-species",
    "#filter-randomized",
    "#filter-year",
    "#filter-ada-bin",
    "#filter-has-assay",
    "#filter-scale",
    'label[for="filter-baseline"]',
    'label[for="filter-hide-small"]',
    "#apply-overview-filters",
)

#: Shell destinations shared by every state, including the no-script shell and
#: the keyboard-revealed skip link.
PHONE_SHELL = ("#primary-navigation a", "footer .doi-link", "#skip-link")

#: Both reset destinations rendered by an accepted summary.
PHONE_RESETS = ("#reset-overview", "#c7-reset")

#: Chart/table actions rendered by the accepted summary before details resolve.
PHONE_CHART_ACTIONS = (".chart-action", "#c5-table button")

#: Disclosures and the local citation anchors they reveal when expanded.
PHONE_DISCLOSURES = (".why summary", "details.why a")

#: Observation-dependent disclosure summaries and their source anchors.
PHONE_DETAIL_DISCLOSURES = (".group-details > summary", "details.group-details a")

#: Source anchors by rendered observation surface in the ready-with-baseline
#: state; every rendered surface is checked, and the empty branch has its own.
PHONE_SOURCE_LINKS = (
    "#observations-table a",
    "#baseline-table a",
    "#c4-across-studies-table a",
    "#c4-contrasts-table a",
    "#panel-c3 table a",
)


def assert_phone_state(page: Any, groups: dict[str, Sequence[str]] | Sequence[str]) -> None:
    """Require every expected action group to be usable in the current state.

    Each expected selector must have at least one match and every matching
    visible, enabled control must expose a real 44 x 44 hit area that is not
    occluded. Hidden and disabled siblings are failures of this probe, so a
    regression on a later sibling cannot hide behind an earlier match.
    """
    if not isinstance(groups, dict):
        groups = {"state": groups}
    if any("#skip-link" in selectors for selectors in groups.values()):
        # The skip link is only revealed while focused. Probe it while focused,
        # then hide it again so it cannot cover the shell controls below.
        page.locator("#skip-link").focus()
        assert page.evaluate("() => document.activeElement?.id") == "skip-link"
        report = _control_probe(page, "#skip-link")
        assert report["count"] == 1, report
        assert not report["hidden"] and not report["disabled"], report
        assert not report["undersized"] and not report["occluded"], report
        page.evaluate("() => document.activeElement?.blur()")
    expand_disclosures(page)
    for group, selectors in groups.items():
        for selector in selectors:
            if selector == "#skip-link":
                continue
            report = _control_probe(page, selector)
            assert report["count"] >= 1, f"{group}: {selector} is missing"
            assert report["hidden"] == [], f"{group}: {selector} hidden {report['hidden']}"
            assert report["disabled"] == [], f"{group}: {selector} disabled {report['disabled']}"
            assert report["undersized"] == [], (
                f"{group}: {selector} undersized {report['undersized']}"
            )
            assert report["occluded"] == [], f"{group}: {selector} occluded {report['occluded']}"
    report = layout_offenders(page)
    assert report["viewport"] == 390, report
    assert report["document"] <= report["viewport"], report["offenders"]
    assert report["offenders"] == [], report
    assert report["intrinsic"] == [], report


# ---------------------------------------------------------------------------
# First view, ordering and two-stage delivery
# ---------------------------------------------------------------------------


def test_first_view_kpis_and_mark_precede_the_observation_request(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC15/AC22: C1/C2 paint, the mark is set, then exactly one detail request starts."""
    page = open_page(chromium_browser)
    page.add_init_script(
        """(() => {
            window.__overviewRequests = [];
            const original = window.fetch;
            window.fetch = (...args) => {
                window.__overviewRequests.push({
                    url: String(args[0]),
                    at: performance.now(),
                });
                return original(...args);
            };
        })();"""
    )
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    assert page.locator("#kpi-trials").inner_text().strip() == "5"
    assert page.locator("#kpi-inns").inner_text().strip() == "3"
    assert page.locator("#kpi-cohorts").inner_text().strip() == "6"
    assert page.locator("#kpi-patients").inner_text().strip() == "85"
    assert page.locator("#c2-table tbody tr").count() == 11
    page.wait_for_function(
        "() => performance.getEntriesByName('overview-first-meaningful-view').length === 1"
    )
    wait_details(page)

    timeline = page.evaluate(
        """() => {
            const mark = performance.getEntriesByName('overview-first-meaningful-view')[0];
            const observations = window.__overviewRequests.filter(
                (entry) => entry.url.includes('/overview/observations'));
            return { mark: mark.startTime, observations: observations.map((entry) => entry.at) };
        }"""
    )
    assert len(timeline["observations"]) == 1
    assert timeline["mark"] > 0
    assert timeline["observations"][0] >= timeline["mark"]


def test_summary_paints_before_a_pending_observation_response(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC22: C1, C2, C1 shares, C6 diagnostics and baseline paint while details pend."""
    page = open_page(chromium_browser)
    held: list[Any] = []

    def hold(route: Any) -> None:
        held.append(route)

    page.route("**/overview/observations*", hold)
    page.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
    wait_ready(page)
    assert page.locator("#kpi-assay").inner_text().strip().startswith("83.33%")
    assert page.locator("#c6-source-rows").is_visible()
    assert page.locator("#baseline-count").is_visible()
    # The detail request is pending, so no detail table exists yet.
    assert page.locator("#observations-table").count() == 0
    assert held, "the observation request was not intercepted"
    held[0].continue_()
    wait_details(page)
    assert page.locator("#baseline-table tbody tr").count() >= 1
    page.unroute("**/overview/observations*")


def test_filter_changes_reuse_one_observation_snapshot(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC22: one detail fetch per live version survives filter changes and history."""
    page = open_page(chromium_browser)
    page.add_init_script(
        """(() => {
            window.__detailRequests = 0;
            const original = window.fetch;
            window.fetch = (...args) => {
                if (String(args[0]).includes('/overview/observations')) {
                    window.__detailRequests += 1;
                }
                return original(...args);
            };
        })();"""
    )
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    wait_details(page)
    before = page.locator("#observations-table tbody tr").count()
    assert before == 6

    page.select_option("#filter-route", "Subcutaneous")
    page.click("#apply-overview-filters")
    page.wait_for_function("() => location.search.includes('route=Subcutaneous')")
    page.wait_for_function(
        "() => document.querySelectorAll('#observations-table tbody tr').length === 4"
    )
    after_rows = page.locator("#observations-table tbody tr")
    assert after_rows.count() == 4
    assert all(
        "CT1001" in text or "CT1002" in text or "CT1004" in text or "CT1005" in text
        for text in after_rows.all_inner_texts()
    )

    page.go_back()
    page.wait_for_function("() => !location.search.includes('route=')")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 0")
    page.wait_for_function(
        "() => document.querySelectorAll('#observations-table tbody tr').length === 6"
    )
    page.go_forward()
    page.wait_for_function("() => location.search.includes('route=Subcutaneous')")
    page.wait_for_function(
        "() => document.querySelectorAll('#observations-table tbody tr').length === 4"
    )
    assert page.evaluate("() => window.__detailRequests") == 1


def test_a_filter_change_while_details_pend_shares_the_pending_request(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC21/AC22: a second accepted summary never aborts or duplicates the detail fetch."""
    page = open_page(chromium_browser)
    held: list[Any] = []
    page.add_init_script(
        """(() => {
            window.__detailRequests = 0;
            const original = window.fetch;
            window.fetch = (...args) => {
                if (String(args[0]).includes('/overview/observations'))
                    window.__detailRequests += 1;
                return original(...args);
            };
        })();"""
    )
    page.route("**/overview/observations*", lambda route: held.append(route))
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    page.wait_for_function("() => window.__detailRequests === 1")
    page.select_option("#filter-route", "Subcutaneous")
    page.click("#apply-overview-filters")
    page.wait_for_function("() => location.search.includes('route=Subcutaneous')")
    # The first detail response is still pending; the new summary must not
    # reset the detail lifecycle or start a second request.
    assert page.locator("#observations-table").count() == 0
    assert page.evaluate("() => window.__detailRequests") == 1
    assert held, "the observation request was not intercepted"
    held[0].continue_()
    page.unroute("**/overview/observations*")
    wait_details(page)
    assert page.locator("#observations-table tbody tr").count() >= 1


def test_a_detail_failure_stays_latched_across_a_filter_change(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC21/AC22: a failed detail fetch is not auto-retried by a new summary."""
    page = open_page(chromium_browser)
    page.add_init_script(
        """(() => {
            window.__detailRequests = 0;
            const original = window.fetch;
            window.fetch = (...args) => {
                if (String(args[0]).includes('/overview/observations'))
                    window.__detailRequests += 1;
                return original(...args);
            };
        })();"""
    )
    page.route("**/overview/observations*", lambda route: route.abort("failed"))
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    page.wait_for_selector("#observations-unavailable")
    assert page.locator("#observations-table").count() == 0
    assert page.evaluate("() => window.__detailRequests") == 1
    page.select_option("#filter-route", "Subcutaneous")
    page.click("#apply-overview-filters")
    page.wait_for_function("() => location.search.includes('route=Subcutaneous')")
    page.wait_for_selector("#observations-unavailable")
    assert page.evaluate("() => window.__detailRequests") == 1
    assert page.locator("#observations-table").count() == 0
    page.unroute("**/overview/observations*")
    with page.expect_request("**/overview/observations*"):
        page.click("#observations-retry")
    wait_details(page)


# ---------------------------------------------------------------------------
# Summary recovery
# ---------------------------------------------------------------------------


def test_summary_network_failure_retries_exactly_once(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC15/AC22: summary failure shows Retry; one Retry is one same summary request."""
    page = open_page(chromium_browser)
    page.route("**/overview/data*", lambda route: route.abort("failed"))
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#overview-unavailable")
    assert page.locator("#summary-retry").is_visible()
    assert page.locator("#overview-content").count() == 0

    page.unroute("**/overview/data*")
    with page.expect_request("**/overview/data*") as request_info:
        page.click("#summary-retry")
    assert "/overview/data" in request_info.value.url
    wait_ready(page)
    assert page.locator("#kpi-cohorts").inner_text().strip() == "6"


def test_repeated_summary_503_keeps_the_query_and_recovers_on_explicit_retry(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC15/AC22: repeated summary 503s never auto-retry or leak a stale view."""
    page = open_page(chromium_browser)
    calls: dict[str, Any] = {"count": 0, "urls": []}
    observation_requests: list[str] = []
    page.on(
        "request",
        lambda request: (
            observation_requests.append(request.url)
            if "/overview/observations" in request.url
            else None
        ),
    )

    def handler(route: Any) -> None:
        calls["count"] += 1
        calls["urls"].append(route.request.url)
        if calls["count"] <= 2:
            route.fulfill(
                status=503,
                content_type="application/json",
                body='{"error":"overview_unavailable"}',
            )
        else:
            route.continue_()

    page.route("**/overview/data*", handler)
    page.goto(f"{overview_server}/overview?route=Subcutaneous", wait_until="load")
    page.wait_for_selector("#overview-unavailable")
    assert calls["count"] == 1
    history_length = page.evaluate("() => history.length")
    assert page.evaluate("() => location.search") == "?route=Subcutaneous"
    assert page.locator("#overview-content").count() == 0
    assert page.locator("#kpi-cohorts").count() == 0
    assert observation_requests == []

    with page.expect_response(lambda response: "/overview/data" in response.url) as first_retry:
        page.click("#summary-retry")
    assert first_retry.value.status == 503
    assert calls["count"] == 2
    page.wait_for_selector("#overview-unavailable")
    assert page.evaluate("() => history.length") == history_length
    assert page.evaluate("() => location.search") == "?route=Subcutaneous"
    assert page.locator("#overview-content").count() == 0
    assert observation_requests == []

    with page.expect_response(lambda response: "/overview/data" in response.url) as recovered:
        page.click("#summary-retry")
    assert recovered.value.status == 200
    wait_ready(page)
    assert calls["count"] == 3
    assert all("route=Subcutaneous" in url for url in calls["urls"])
    assert page.evaluate("() => location.search") == "?route=Subcutaneous"
    assert page.evaluate("() => history.length") == history_length
    wait_details(page)
    assert page.locator("#observations-table tbody tr").count() == 4


def test_summary_deadline_aborts_one_request_and_recovers(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC15/AC22: the summary's own 5 s deadline aborts; no automatic retry."""
    context = chromium_browser.new_context(viewport=DESKTOP_VIEWPORT, color_scheme="light")
    page = context.new_page()
    page.clock.install()
    install_deadline_clock(page)
    requests: list[str] = []
    page.on(
        "request",
        lambda request: requests.append(request.url) if "/overview/data" in request.url else None,
    )
    held: list[Any] = []
    page.route("**/overview/data*", lambda route: held.append(route))
    page.goto(f"{overview_server}/overview?route=Subcutaneous", wait_until="load")
    page.wait_for_selector("#loading-overview")
    assert len(requests) == 1
    history_length = page.evaluate("() => history.length")
    start = stage_fetch_start(page)
    pending_at = freeze_stage_before_deadline(page, start)
    assert page.locator("#loading-overview").count() == 1, "ended before its deadline"
    assert page.locator("#overview-unavailable").count() == 0
    failed_at = fail_stage_at_exact_deadline(page, start, "#overview-unavailable")
    assert_deadline_boundary(pending_at_ms=pending_at, failed_at_ms=failed_at)
    assert len(requests) == 1, "a timed-out summary must not retry automatically"
    assert page.evaluate("() => location.search") == "?route=Subcutaneous"
    assert page.evaluate("() => history.length") == history_length
    assert page.locator("#overview-content").count() == 0
    page.unroute("**/overview/data*")
    with page.expect_response(lambda response: "/overview/data" in response.url) as recovered:
        page.click("#summary-retry")
    assert recovered.value.status == 200
    wait_ready(page)
    assert len(requests) == 2
    assert requests[1] == requests[0], (requests[0], requests[1])
    assert page.evaluate("() => history.length") == history_length
    assert page.locator("#kpi-cohorts").inner_text().strip() == "4"
    context.close()


def test_deadline_boundary_check_rejects_early_and_late_aborts() -> None:
    """AC15/AC22 negative controls through the deadline-boundary assertion."""
    assert_deadline_boundary(pending_at_ms=4980, failed_at_ms=5000)
    with pytest.raises(AssertionError, match="not sampled just before"):
        # Sampling exactly at the boundary is not a pre-deadline observation.
        assert_deadline_boundary(pending_at_ms=4999, failed_at_ms=5000)
    with pytest.raises(AssertionError, match="did not fail at its deadline"):
        # An implementation that only fails after 6 s misses its own deadline.
        assert_deadline_boundary(pending_at_ms=4980, failed_at_ms=6000)
    with pytest.raises(AssertionError, match="did not fail at its deadline"):
        assert_deadline_boundary(pending_at_ms=4980, failed_at_ms=0)


@pytest.mark.parametrize("shift", [-1000, 1000])
def test_early_and_late_stage_timers_are_rejected(
    chromium_browser: Any, overview_server: str, shift: int
) -> None:
    """AC15/AC22: only the timer moves; the normal boundary check rejects it."""
    summary_page = chromium_browser.new_context(
        viewport=DESKTOP_VIEWPORT, color_scheme="light"
    ).new_page()
    summary_page.clock.install()
    install_deadline_clock(summary_page, deadline_shift_ms=shift)
    held: list[Any] = []
    summary_page.route("**/overview/data*", lambda route: held.append(route))
    summary_page.goto(f"{overview_server}/overview", wait_until="load")
    summary_page.wait_for_selector("#loading-overview")
    start = stage_fetch_start(summary_page)
    pending_at = freeze_stage_before_deadline(summary_page, start)
    if shift < 0:
        with pytest.raises(AssertionError, match="ended before its deadline"):
            assert summary_page.locator("#loading-overview").count() == 1, (
                "ended before its deadline"
            )
    else:
        failed_at = fail_stage_at_exact_deadline(summary_page, start, "#overview-unavailable")
        with pytest.raises(AssertionError, match="did not fail at its deadline"):
            assert_deadline_boundary(pending_at_ms=pending_at, failed_at_ms=failed_at)
    for route in held:
        route.abort()
    summary_page.context.close()

    detail_page = chromium_browser.new_context(
        viewport=DESKTOP_VIEWPORT, color_scheme="light"
    ).new_page()
    detail_page.clock.install()
    install_deadline_clock(detail_page, deadline_shift_ms=shift)
    held_details: list[Any] = []
    detail_page.route("**/overview/observations*", lambda route: held_details.append(route))
    detail_page.goto(f"{overview_server}/overview", wait_until="load")
    detail_page.wait_for_selector("#kpi-cohorts")
    detail_page.wait_for_selector("#loading-observations")
    start = stage_fetch_start(detail_page)
    pending_at = freeze_stage_before_deadline(detail_page, start)
    if shift < 0:
        with pytest.raises(AssertionError, match="ended before its deadline"):
            assert detail_page.locator("#loading-observations").count() == 1, (
                "ended before its deadline"
            )
    else:
        failed_at = fail_stage_at_exact_deadline(detail_page, start, "#observations-retry")
        with pytest.raises(AssertionError, match="did not fail at its deadline"):
            assert_deadline_boundary(pending_at_ms=pending_at, failed_at_ms=failed_at)
    for route in held_details:
        route.abort()
    detail_page.context.close()


def test_near_boundary_early_abort_is_rejected(chromium_browser: Any, overview_server: str) -> None:
    """AC15/AC22: an abort at +4,990 ms cannot pass by keeping a +5,000 ms timer.

    Only the real signal-abort timing moves; the recorded scheduled boundary,
    the pending pre-deadline sample, the query/history and the summary stay
    valid, so the ordinary boundary assertion is the one that rejects it.
    """
    summary_page = chromium_browser.new_context(
        viewport=DESKTOP_VIEWPORT, color_scheme="light"
    ).new_page()
    summary_page.clock.install()
    install_deadline_clock(summary_page, abort_shift_ms=-10)
    summary_held: list[Any] = []
    summary_page.route("**/overview/data*", lambda route: summary_held.append(route))
    summary_page.goto(f"{overview_server}/overview", wait_until="load")
    summary_page.wait_for_selector("#loading-overview")
    start = stage_fetch_start(summary_page)
    pending_at = freeze_stage_before_deadline(summary_page, start)
    failed_at = fail_stage_at_exact_deadline(summary_page, start, "#overview-unavailable")
    assert 4985 <= failed_at <= 4990, failed_at
    with pytest.raises(AssertionError, match="did not fail at its deadline"):
        assert_deadline_boundary(pending_at_ms=pending_at, failed_at_ms=failed_at)
    for route in summary_held:
        route.abort()
    summary_page.context.close()

    detail_page = chromium_browser.new_context(
        viewport=DESKTOP_VIEWPORT, color_scheme="light"
    ).new_page()
    detail_page.clock.install()
    install_deadline_clock(detail_page, abort_shift_ms=-10)
    detail_held: list[Any] = []
    detail_page.route("**/overview/observations*", lambda route: detail_held.append(route))
    detail_page.goto(f"{overview_server}/overview", wait_until="load")
    detail_page.wait_for_selector("#kpi-cohorts")
    detail_page.wait_for_selector("#loading-observations")
    start = stage_fetch_start(detail_page)
    pending_at = freeze_stage_before_deadline(detail_page, start)
    failed_at = fail_stage_at_exact_deadline(detail_page, start, "#observations-retry")
    assert 4985 <= failed_at <= 4990, failed_at
    with pytest.raises(AssertionError, match="did not fail at its deadline"):
        assert_deadline_boundary(pending_at_ms=pending_at, failed_at_ms=failed_at)
    for route in detail_held:
        route.abort()
    detail_page.context.close()


def test_onschedule_noop_abort_cannot_mask_an_early_transition(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC15/AC22: a real +4,990 ms abort cannot pass via a +5,000 ms no-op call.

    The signal first transitions at +4,990 ms; the same, already-aborted signal
    then receives an on-time ``abort()`` at +5,000 ms. The helper must sample
    the first real transition, so the ordinary boundary assertion rejects the
    early expiry even though the recorded scheduled deadline stays +5,000 ms.
    """
    summary_page = chromium_browser.new_context(
        viewport=DESKTOP_VIEWPORT, color_scheme="light"
    ).new_page()
    summary_page.clock.install()
    install_deadline_clock(summary_page, abort_shift_ms=-10, noop_abort_after_ms=10)
    summary_held: list[Any] = []
    summary_page.route("**/overview/data*", lambda route: summary_held.append(route))
    summary_page.goto(f"{overview_server}/overview", wait_until="load")
    summary_page.wait_for_selector("#loading-overview")
    start = stage_fetch_start(summary_page)
    pending_at = freeze_stage_before_deadline(summary_page, start)
    failed_at = fail_stage_at_exact_deadline(summary_page, start, "#overview-unavailable")
    assert 4985 <= failed_at <= 4990, failed_at
    with pytest.raises(AssertionError, match="did not fail at its deadline"):
        assert_deadline_boundary(pending_at_ms=pending_at, failed_at_ms=failed_at)
    assert _abort_calls(summary_page) == {
        "calls": 2,
        "transitions": 1,
        "was_aborted": [False, True],
    }
    for route in summary_held:
        route.abort()
    summary_page.context.close()

    detail_page = chromium_browser.new_context(
        viewport=DESKTOP_VIEWPORT, color_scheme="light"
    ).new_page()
    detail_page.clock.install()
    install_deadline_clock(detail_page, abort_shift_ms=-10, noop_abort_after_ms=10)
    detail_held: list[Any] = []
    detail_page.route("**/overview/observations*", lambda route: detail_held.append(route))
    detail_page.goto(f"{overview_server}/overview", wait_until="load")
    detail_page.wait_for_selector("#kpi-cohorts")
    detail_page.wait_for_selector("#loading-observations")
    start = stage_fetch_start(detail_page)
    pending_at = freeze_stage_before_deadline(detail_page, start)
    failed_at = fail_stage_at_exact_deadline(detail_page, start, "#observations-retry")
    assert 4985 <= failed_at <= 4990, failed_at
    with pytest.raises(AssertionError, match="did not fail at its deadline"):
        assert_deadline_boundary(pending_at_ms=pending_at, failed_at_ms=failed_at)
    assert _abort_calls(detail_page) == {
        "calls": 2,
        "transitions": 1,
        "was_aborted": [False, True],
    }
    for route in detail_held:
        route.abort()
    detail_page.context.close()


def test_fetch_relative_early_deadline_is_rejected(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC15/AC22: a request that is only 4,990 ms old at abort cannot pass.

    The timer keeps its full 5,000 ms from its own start, but the request begins
    after it. The ordinary boundary assertion measures the abort against the
    request's own start and rejects the shorter expiry on both stages, while
    the pending, query, history and request-count conditions stay valid.
    """
    summary_page = chromium_browser.new_context(
        viewport=DESKTOP_VIEWPORT, color_scheme="light"
    ).new_page()
    summary_page.clock.install()
    install_deadline_clock(summary_page, fetch_shift_ms=10)
    summary_held: list[Any] = []
    summary_page.route("**/overview/data*", lambda route: summary_held.append(route))
    summary_page.goto(f"{overview_server}/overview", wait_until="load")
    summary_page.wait_for_selector("#loading-overview")
    summary_page.wait_for_function("() => window.__stageFetches.length >= 1")
    start = stage_fetch_start(summary_page)
    pending_at, expected_pending = freeze_stage_before_timer_deadline(summary_page, start)
    assert summary_page.locator("#loading-overview").count() == 1
    failed_at = fail_stage_at_exact_deadline(summary_page, start, "#overview-unavailable")
    # The genuinely delayed request is measurably younger than its timer's
    # 5,000 ms deadline; any value strictly below the boundary is early.
    assert 4900 <= failed_at <= 4995, failed_at
    with pytest.raises(AssertionError, match="did not fail at its deadline"):
        assert_deadline_boundary(
            pending_at_ms=pending_at,
            failed_at_ms=failed_at,
            expected_pending_ms=expected_pending,
        )
    for route in summary_held:
        route.abort()
    summary_page.context.close()

    detail_page = chromium_browser.new_context(
        viewport=DESKTOP_VIEWPORT, color_scheme="light"
    ).new_page()
    detail_page.clock.install()
    install_deadline_clock(detail_page, fetch_shift_ms=10)
    detail_held: list[Any] = []
    detail_page.route("**/overview/observations*", lambda route: detail_held.append(route))
    detail_page.goto(f"{overview_server}/overview", wait_until="load")
    detail_page.wait_for_selector("#kpi-cohorts")
    detail_page.wait_for_selector("#loading-observations")
    detail_page.wait_for_function(
        "() => (window.__stageFetches.at(-1)?.url || '').includes('/overview/observations')"
    )
    start = stage_fetch_start(detail_page)
    pending_at, expected_pending = freeze_stage_before_timer_deadline(detail_page, start)
    assert detail_page.locator("#loading-observations").count() == 1
    failed_at = fail_stage_at_exact_deadline(detail_page, start, "#observations-retry")
    assert 4900 <= failed_at <= 4995, failed_at
    with pytest.raises(AssertionError, match="did not fail at its deadline"):
        assert_deadline_boundary(
            pending_at_ms=pending_at,
            failed_at_ms=failed_at,
            expected_pending_ms=expected_pending,
        )
    for route in detail_held:
        route.abort()
    detail_page.context.close()


def test_invalid_filters_are_named_without_a_retry(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC13/AC15: a recognized invalid filter names the field and offers Reset only."""
    page = open_page(chromium_browser)
    page.goto(f"{overview_server}/overview?route=Bogus", wait_until="load")
    page.wait_for_selector("#invalid-filters")
    assert page.locator("#invalid-field-list li").all_inner_texts() == ["route"]
    assert page.locator("#summary-retry").count() == 0
    page.click("#invalid-retry")
    page.wait_for_function("() => location.pathname === '/overview' && location.search === ''")
    wait_ready(page)


def test_empty_state_keeps_diagnostics_and_has_no_summary_retry(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC13/AC15: a valid empty result is not an error and offers Reset."""
    page = open_page(chromium_browser)
    page.goto(
        f"{overview_server}/overview?route=Intravenous&year=2002",
        wait_until="load",
    )
    page.wait_for_selector("#overview-empty")
    assert page.locator("#empty-panels").is_visible()
    assert page.locator("#summary-retry").count() == 0
    assert page.locator("#empty-panels table tbody tr").count() >= 1


def test_empty_baseline_count_paints_from_the_summary_before_details(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC22: the accepted C7 baseline count does not wait for observations.

    The genuine `?baseline=1&ada_bin=10-20&year=2001` summary is empty with two
    naive baseline references. The labeled count must be visible while the
    detail request is held and must survive a detail failure, while the baseline
    rows stay gated until valid observations arrive.
    """
    query = "baseline=1&ada_bin=10-20&year=2001"
    expected = "Therapeutic-naive baseline: 2 cohorts (kept separate)"
    page = open_page(chromium_browser)
    held: list[Any] = []
    page.route("**/overview/observations*", lambda route: held.append(route))
    page.goto(f"{overview_server}/overview?{query}", wait_until="load")
    page.wait_for_selector("#overview-empty")
    page.wait_for_selector("#loading-empty-observations")
    assert page.locator("#baseline-count-empty").is_visible()
    assert page.locator("#baseline-count-empty").inner_text().strip() == expected
    assert page.locator("#baseline-table-empty").count() == 0
    assert held, "the observation request was not intercepted"
    held[0].continue_()
    page.wait_for_selector("#baseline-data-empty", state="attached")
    open_chart_data(page, "baseline-data-empty")
    page.wait_for_selector("#baseline-table-empty")
    assert page.locator("#baseline-count-empty").inner_text().strip() == expected
    assert page.locator("#baseline-table-empty tbody tr").count() == 2
    page.close()

    failing = open_page(chromium_browser)
    failing.route(
        "**/overview/observations*",
        lambda route: route.fulfill(
            status=503,
            content_type="application/json",
            body='{"error":"overview_unavailable"}',
        ),
    )
    failing.goto(f"{overview_server}/overview?{query}", wait_until="load")
    failing.wait_for_selector("#overview-empty")
    failing.wait_for_selector("#empty-observations-unavailable")
    assert failing.locator("#baseline-count-empty").is_visible()
    assert failing.locator("#baseline-count-empty").inner_text().strip() == expected
    assert failing.locator("#baseline-table-empty").count() == 0
    failing.unroute("**/overview/observations*")
    failing.close()


def test_dataset_version_change_hides_both_views(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC21: a later valid summary with another version stops the numeric view."""
    page = open_page(chromium_browser)
    calls = {"n": 0}

    def second_version(route: Any) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            route.continue_()
            return

        def mutate(body: dict[str, Any]) -> None:
            body["dataset_version"] = body["dataset_version"] + "-next"
            body["observations_url"] = (
                "/overview/observations?dataset_version=" + body["dataset_version"]
            )

        _mutated_summary(route, mutate)

    page.route("**/overview/data*", second_version)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    page.select_option("#filter-route", "Subcutaneous")
    page.click("#apply-overview-filters")
    page.wait_for_selector("#dataset-updated")
    assert "Daten aktualisiert" in page.locator("#dataset-updated").inner_text()
    assert page.locator("#overview-content").count() == 0
    assert page.locator("#kpi-cohorts").count() == 0
    page.unroute("**/overview/data*")


# ---------------------------------------------------------------------------
# Detail recovery
# ---------------------------------------------------------------------------


def test_detail_failure_keeps_summary_and_retries_one_request(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC22: details fail alone; summary stays usable and Retry is explicit."""
    page = open_page(chromium_browser)
    page.route("**/overview/observations*", lambda route: route.abort("failed"))
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    page.wait_for_selector("#observations-unavailable")
    assert page.locator("#kpi-cohorts").inner_text().strip() == "6"
    assert page.locator("#c2-table tbody tr").count() == 11

    page.unroute("**/overview/observations*")
    with page.expect_request("**/overview/observations*") as request_info:
        page.click("#observations-retry")
    assert "dataset_version=" in request_info.value.url
    wait_details(page)
    assert page.locator("#observations-table tbody tr").count() >= 6


def test_detail_deadline_aborts_one_request_and_keeps_the_summary(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC15/AC22: the detail request's 5 s deadline fails only details."""
    context = chromium_browser.new_context(viewport=DESKTOP_VIEWPORT, color_scheme="light")
    page = context.new_page()
    page.clock.install()
    install_deadline_clock(page)
    detail_requests: list[str] = []
    page.on(
        "request",
        lambda request: (
            detail_requests.append(request.url) if "/overview/observations" in request.url else None
        ),
    )
    held: list[Any] = []
    page.route("**/overview/observations*", lambda route: held.append(route))
    page.goto(f"{overview_server}/overview?route=Subcutaneous", wait_until="load")
    page.wait_for_selector("#kpi-cohorts")
    for _ in range(20):
        if detail_requests:
            break
        page.clock.run_for(50)
    assert detail_requests, "the readiness chain never started the detail request"
    page.wait_for_selector("#loading-observations")
    assert len(detail_requests) == 1
    history_length = page.evaluate("() => history.length")
    start = stage_fetch_start(page)
    pending_at = freeze_stage_before_deadline(page, start)
    assert page.locator("#loading-observations").count() == 1, "ended before its deadline"
    assert page.locator("#observations-retry").count() == 0
    failed_at = fail_stage_at_exact_deadline(page, start, "#observations-retry")
    assert_deadline_boundary(pending_at_ms=pending_at, failed_at_ms=failed_at)
    assert len(detail_requests) == 1, "a timed-out detail request must not retry"
    assert page.evaluate("() => location.search") == "?route=Subcutaneous"
    assert page.evaluate("() => history.length") == history_length
    # The accepted summary stays fully usable; no partial detail table appears.
    open_chart_data(page)
    assert page.locator("#kpi-cohorts").inner_text().strip() == "4"
    assert page.locator("#c2-table tbody tr").count() == 11
    assert page.locator("#c4-across-studies-summary-table").count() == 1
    assert page.locator("#observations-table").count() == 0
    assert page.locator("#loading-observations").count() == 0
    page.unroute("**/overview/observations*")
    with page.expect_request("**/overview/observations*") as retried:
        page.click("#observations-retry")
    assert "dataset_version=" in retried.value.url
    wait_details(page)
    assert page.locator("#observations-table tbody tr").count() == 4
    assert len(detail_requests) == 2
    assert detail_requests[1] == detail_requests[0], (detail_requests[0], detail_requests[1])
    assert page.evaluate("() => history.length") == history_length
    context.close()


def test_detail_version_conflict_keeps_the_valid_summary(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC21: a detail 409 stops detail requests but keeps the summary."""
    page = open_page(chromium_browser)
    page.route(
        "**/overview/observations*",
        lambda route: route.fulfill(
            status=409, content_type="application/json", body='{"error":"overview_dataset_updated"}'
        ),
    )
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    page.wait_for_selector("#detail-dataset-updated")
    assert page.locator("#kpi-cohorts").inner_text().strip() == "6"
    assert page.locator("#observations-table").count() == 0
    assert page.locator("#reload-details").is_visible()


def test_corrupt_details_expose_no_partial_details(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC22: a corrupt observation body exposes no partial table and keeps the summary."""
    page = open_page(chromium_browser)
    page.route(
        "**/overview/observations*",
        lambda route: route.fulfill(
            status=200, content_type="application/json", body='{"observation_version":1}'
        ),
    )
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    page.wait_for_selector("#observations-unavailable")
    assert page.locator("#observations-table").count() == 0
    assert page.locator("#kpi-cohorts").is_visible()
    page.unroute("**/overview/observations*")


def _mutated_summary(route: Any, mutate: Any) -> None:
    response = route.fetch()
    body = response.json()
    mutate(body)
    route.fulfill(status=200, content_type="application/json", body=json.dumps(body))


def _mutated_details(route: Any, mutate: Any) -> None:
    response = route.fetch()
    body = response.json()
    mutate(body)
    route.fulfill(status=200, content_type="application/json", body=json.dumps(body))


def _details_route(mutation: Any) -> Any:
    """Return a two-argument Playwright route handler applying one mutation."""

    def handler(route: Any, request: Any = None) -> None:
        _mutated_details(route, mutation)

    return handler


def test_untyped_422_is_unavailable_not_an_invalid_filter(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC21/AC22: a 422 without the typed error is a failure, not a category verdict."""
    page = open_page(chromium_browser)
    page.route(
        "**/overview/data*",
        lambda route: route.fulfill(
            status=422, content_type="application/json", body='{"fields":["route"]}'
        ),
    )
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#overview-unavailable")
    assert page.locator("#invalid-filters").count() == 0
    assert page.locator("#summary-retry").is_visible()
    page.unroute("**/overview/data*")


def test_malformed_summary_is_unavailable_not_a_dataset_update(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC21: an incomplete summary or a version/route mismatch is a contract failure."""
    page = open_page(chromium_browser)
    page.route(
        "**/overview/data*",
        lambda route: route.fulfill(
            status=200, content_type="application/json", body='{"view_version":2}'
        ),
    )
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#overview-unavailable")
    assert page.locator("#dataset-updated").count() == 0
    assert page.locator("#overview-content").count() == 0
    page.unroute("**/overview/data*")

    mismatched = open_page(chromium_browser)
    mismatched.route(
        "**/overview/data*",
        lambda route: _mutated_summary(
            route, lambda body: body.__setitem__("dataset_version", body["dataset_version"] + "-x")
        ),
    )
    mismatched.goto(f"{overview_server}/overview", wait_until="load")
    mismatched.wait_for_selector("#overview-unavailable")
    assert mismatched.locator("#dataset-updated").count() == 0
    mismatched.unroute("**/overview/data*")


def test_valid_new_dataset_summary_keeps_the_same_reload_address(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC21: a valid later summary latches an update whose reload keeps the query."""
    page = open_page(chromium_browser)
    calls = {"n": 0}

    def second_version(route: Any) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            route.continue_()
            return

        def mutate(body: dict[str, Any]) -> None:
            body["dataset_version"] = body["dataset_version"] + "-next"
            body["observations_url"] = (
                "/overview/observations?dataset_version=" + body["dataset_version"]
            )

        _mutated_summary(route, mutate)

    page.route("**/overview/data*", second_version)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    page.select_option("#filter-route", "Subcutaneous")
    page.click("#apply-overview-filters")
    page.wait_for_selector("#dataset-updated")
    assert page.locator("#overview-content").count() == 0
    assert page.locator("#reload-overview").get_attribute("href") == (
        "/overview?route=Subcutaneous#overview-active-filters"
    )
    page.unroute("**/overview/data*")


def test_empty_summary_version_conflict_reloads_a_genuine_empty_b(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC21: an empty later summary latches an update and reloads a real empty B.

    The B body is a genuine empty summary produced by Python for the committed
    query, not a nonempty A body relabelled as empty. No automatic request may
    follow the conflict; only the same-query reload may continue.
    """
    page = open_page(chromium_browser)
    committed = "ada_bin=10-20&baseline=1&hide_small=1"
    empty_a = page.request.get(f"{overview_server}/overview/data?{committed}").json()
    assert empty_a["state"] == "empty", empty_a
    assert empty_a["panels"]["c1"]["cohorts"] == 0, empty_a
    assert empty_a["panels"]["c7"]["baseline"]["cohorts"] == 2, empty_a
    empty_b = json.loads(json.dumps(empty_a))
    empty_b["dataset_version"] = "B"
    empty_b["observations_url"] = "/overview/observations?dataset_version=B"
    counts = {"data": 0, "details": 0}
    stored: dict[str, Any] = {}

    def data(route: Any) -> None:
        counts["data"] += 1
        if counts["data"] == 1:
            route.continue_()
            return
        route.fulfill(status=200, content_type="application/json", body=json.dumps(empty_b))

    def details(route: Any) -> None:
        counts["details"] += 1
        if "dataset_version=B" in route.request.url:
            body = json.loads(json.dumps(stored["body"]))
            body["dataset_version"] = "B"
            route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
            return
        stored["body"] = route.fetch().json()
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(stored["body"]),
        )

    page.route("**/overview/data*", data)
    page.route("**/overview/observations*", details)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    wait_details(page)
    page.select_option("#filter-ada-bin", "10-20")
    page.check("#filter-baseline")
    page.check("#filter-hide-small")
    page.click("#apply-overview-filters")
    page.wait_for_selector("#dataset-updated")
    assert page.locator("#invalid-filters").count() == 0
    assert page.locator("#overview-content").count() == 0
    assert page.locator("#reload-overview").get_attribute("href") == (
        "/overview?ada_bin=10-20&baseline=1&hide_small=1#overview-active-filters"
    )
    # No automatic reload or detail request follows the summary conflict.
    page.wait_for_function(
        "() => new Promise((resolve) => requestAnimationFrame("
        "() => requestAnimationFrame(resolve)))"
    )
    assert counts == {"data": 2, "details": 1}, counts
    assert page.locator("#dataset-updated").is_visible()
    # The actual same-query reload serves the genuine empty B summary and its
    # observation lifecycle, not A data relabelled as B or a detail conflict.
    with page.expect_navigation():
        page.click("#reload-overview")
    page.wait_for_selector("#overview-empty")
    page.wait_for_selector("#baseline-data-empty", state="attached")
    open_chart_data(page, "baseline-data-empty")
    page.wait_for_selector("#baseline-table-empty")
    assert counts == {"data": 3, "details": 2}, counts
    assert "dataset_version=B" in page.evaluate(
        "() => performance.getEntriesByType('resource')"
        ".filter((entry) => entry.name.includes('/overview/observations'))"
        ".map((entry) => entry.name).pop()"
    )
    assert page.locator("#baseline-table-empty tbody tr").count() == 2
    assert page.locator("#loading-empty-observations").count() == 0
    assert page.locator("#empty-observations-unavailable").count() == 0
    assert page.locator("#empty-detail-dataset-updated").count() == 0
    assert page.locator("#dataset-updated").count() == 0
    page.unroute("**/overview/data*")
    page.unroute("**/overview/observations*")


def test_nested_malformed_summary_is_unavailable_and_retries_the_same_request(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC21: a null C3 spelling variant fails the shape guard before rendering."""
    page = open_page(chromium_browser)
    page.route(
        "**/overview/data*",
        lambda route: _mutated_summary(
            route,
            lambda body: body["panels"]["c3"]["facets"][0].__setitem__("spelling_variants", [None]),
        ),
    )
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#overview-unavailable")
    assert page.locator("#overview-content").count() == 0
    assert page.locator("#dataset-updated").count() == 0
    page.unroute("**/overview/data*")
    with page.expect_request("**/overview/data*") as request_info:
        page.click("#summary-retry")
    assert request_info.value.url.endswith("/overview/data")
    wait_ready(page)
    assert page.locator("#kpi-cohorts").inner_text().strip() == "6"


def test_noncanonical_query_or_missing_source_row_fails_closed_and_retries(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC15/AC17/AC22: a malformed real summary never commits or fetches details.

    Both mutations are applied to the genuine 200 `?route=Intravenous` response:
    the canonical query object becomes an array, and only the `missing_ada_n`
    source-row counter is removed. Neither may render a partial or stale view,
    start an observation request, or lose the requested filter; the ordinary
    same-query Retry must recover the full accepted view.
    """

    def replace_query(body: dict[str, Any]) -> None:
        body["query"] = []

    def drop_source_row(body: dict[str, Any]) -> None:
        del body["panels"]["c6"]["source_rows"]["missing_ada_n"]

    for mutate in (replace_query, drop_source_row):
        page = open_page(chromium_browser)
        observation_requests: list[str] = []

        def record(request: Any, sink: list[str] = observation_requests) -> None:
            if "/overview/observations" in request.url:
                sink.append(request.url)

        def malformed(route: Any, request: Any = None, mutate: Any = mutate) -> None:
            # The pinned runner passes (route, request); bind the mutation
            # explicitly so it is not shadowed by the request argument.
            _mutated_summary(route, mutate)

        page.on("request", record)
        page.route("**/overview/data*", malformed)
        page.goto(f"{overview_server}/overview?route=Intravenous", wait_until="load")
        page.wait_for_selector("#overview-unavailable")
        assert page.evaluate("() => location.search") == "?route=Intravenous"
        assert page.locator("#overview-content").count() == 0
        assert page.locator("#dataset-updated").count() == 0
        assert page.locator("#loading-overview").count() == 0
        assert observation_requests == []
        page.unroute("**/overview/data*")
        with page.expect_request("**/overview/data*") as request_info:
            page.click("#summary-retry")
        assert request_info.value.url.endswith("/overview/data?route=Intravenous")
        wait_ready(page)
        assert page.locator("#filter-route").input_value() == "Intravenous"
        assert page.locator("#c6-source-rows div").count() == 5
        wait_details(page)
        assert page.locator("#observations-table tbody tr").count() == 2
        page.close()


def test_mismatched_canonical_query_echo_fails_closed_and_retries_the_request(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC13/AC15/AC17/AC22: the response query must describe the request.

    Both one-field mutations start from the genuine 200 `?route=Intravenous`
    response: an emptied query object and a query naming a different route.
    Neither may commit a summary, show a filter that contradicts the URL, or
    start an observation request; the ordinary same-query Retry recovers.
    """

    def empty_query(body: dict[str, Any]) -> None:
        body["query"] = {}

    def other_route(body: dict[str, Any]) -> None:
        body["query"] = {"route": "Subcutaneous"}

    for mutate in (empty_query, other_route):
        page = open_page(chromium_browser)
        observation_requests: list[str] = []

        def record(request: Any, sink: list[str] = observation_requests) -> None:
            if "/overview/observations" in request.url:
                sink.append(request.url)

        def mismatched(route: Any, request: Any = None, mutate: Any = mutate) -> None:
            _mutated_summary(route, mutate)

        page.on("request", record)
        page.route("**/overview/data*", mismatched)
        page.goto(f"{overview_server}/overview?route=Intravenous", wait_until="load")
        page.wait_for_selector("#overview-unavailable")
        assert page.evaluate("() => location.search") == "?route=Intravenous"
        assert page.locator("#overview-content").count() == 0
        assert page.locator("#filter-route").count() == 0
        assert page.locator("#dataset-updated").count() == 0
        assert page.locator("#loading-overview").count() == 0
        assert observation_requests == []
        page.unroute("**/overview/data*")
        with page.expect_request("**/overview/data*") as request_info:
            page.click("#summary-retry")
        assert request_info.value.url.endswith("/overview/data?route=Intravenous")
        wait_ready(page)
        assert page.locator("#filter-route").input_value() == "Intravenous"
        assert page.locator("#c6-source-rows div").count() == 5
        wait_details(page)
        assert page.locator("#observations-table tbody tr").count() == 2
        page.close()


def test_equivalent_encoding_and_default_parameters_keep_the_query(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC13/AC22: a default-valued or reordered request is still accepted.

    `scale=linear` is the default and is canonicalised away in the response
    query, and the parameter order differs from the canonical order. The
    semantic comparison must accept this request unchanged.
    """
    page = open_page(chromium_browser)
    page.goto(f"{overview_server}/overview?scale=linear&route=Intravenous", wait_until="load")
    wait_ready(page)
    assert page.evaluate("() => location.search") == "?scale=linear&route=Intravenous"
    assert page.locator("#filter-route").input_value() == "Intravenous"
    assert page.locator("#c6-source-rows div").count() == 5
    wait_details(page)
    assert page.locator("#observations-table tbody tr").count() == 2


def test_untyped_409_is_unavailable_not_a_dataset_update(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC21: a detail 409 without the typed error is a retryable failure."""
    page = open_page(chromium_browser)
    page.route(
        "**/overview/observations*",
        lambda route: route.fulfill(
            status=409,
            content_type="application/json",
            body='{"error":"some_other_conflict"}',
        ),
    )
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    page.wait_for_selector("#observations-unavailable")
    assert page.locator("#detail-dataset-updated").count() == 0
    assert page.locator("#observations-retry").is_visible()
    assert page.locator("#kpi-cohorts").inner_text().strip() == "6"
    page.unroute("**/overview/observations*")


def test_detail_conflict_in_empty_state_keeps_reload_and_reloads_b(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC21: an empty accepted summary keeps the reload action and reuses the query."""
    page = open_page(chromium_browser)
    counts = {"data": 0, "details": 0}
    stored: dict[str, Any] = {}

    def data(route: Any) -> None:
        counts["data"] += 1
        if counts["data"] == 1:
            route.continue_()
            return

        def mutate(body: dict[str, Any]) -> None:
            body["dataset_version"] = "B"
            body["observations_url"] = "/overview/observations?dataset_version=B"

        _mutated_summary(route, mutate)

    def details(route: Any) -> None:
        counts["details"] += 1
        if counts["details"] == 1:
            # Capture the valid A body without re-requesting the nonexistent B.
            stored["body"] = route.fetch().json()
            route.fulfill(
                status=409,
                content_type="application/json",
                body='{"error":"overview_dataset_updated"}',
            )
            return
        body = dict(stored["body"])
        body["dataset_version"] = "B"
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    page.route("**/overview/data*", data)
    page.route("**/overview/observations*", details)
    page.goto(f"{overview_server}/overview?route=Intravenous&year=2002", wait_until="load")
    page.wait_for_selector("#overview-empty")
    page.wait_for_selector("#empty-detail-dataset-updated")
    assert page.locator("#reload-details").get_attribute("href") == (
        "/overview?route=Intravenous&year=2002"
    )
    # No automatic reload happened.
    assert counts == {"data": 1, "details": 1}
    with page.expect_request("**/overview/observations*") as request_info:
        page.click("#reload-details")
    page.wait_for_selector("#overview-empty")
    page.wait_for_function(
        "() => !document.querySelector('#empty-detail-dataset-updated')"
        " && !document.querySelector('#dataset-updated')"
        " && !document.querySelector('#loading-empty-observations')"
        " && !document.querySelector('#empty-observations-unavailable')"
    )
    assert "dataset_version=B" in request_info.value.url
    assert counts == {"data": 2, "details": 2}
    assert page.locator("#overview-content").count() == 0


def test_ready_detail_conflict_reloads_the_same_query_to_version_b(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC21: a ready view exposes same-query reload and then serves valid B details."""
    page = open_page(chromium_browser)
    counts = {"data": 0, "details": 0}
    stored: dict[str, Any] = {}

    def data(route: Any) -> None:
        counts["data"] += 1
        if counts["data"] == 1:
            route.continue_()
            return

        def mutate(body: dict[str, Any]) -> None:
            body["dataset_version"] = "B"
            body["observations_url"] = "/overview/observations?dataset_version=B"

        _mutated_summary(route, mutate)

    def details(route: Any) -> None:
        counts["details"] += 1
        if "dataset_version=B" in route.request.url:
            body = dict(stored["body"])
            body["dataset_version"] = "B"
            route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
            return
        stored["body"] = route.fetch().json()
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(stored["body"]),
        )

    page.route("**/overview/data*", data)
    page.route("**/overview/observations*", details)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    wait_details(page)
    page.select_option("#filter-route", "Subcutaneous")
    page.click("#apply-overview-filters")
    page.wait_for_selector("#dataset-updated")
    assert page.locator("#reload-overview").get_attribute("href") == (
        "/overview?route=Subcutaneous#overview-active-filters"
    )
    assert counts["data"] == 2
    with page.expect_request("**/overview/observations*") as request_info:
        page.click("#reload-overview")
    wait_ready(page)
    wait_details(page)
    assert "dataset_version=B" in request_info.value.url
    assert page.locator("#kpi-cohorts").inner_text().strip() == "4"
    assert page.locator("#observations-table tbody tr").count() == 4
    assert counts["data"] == 3
    assert counts["details"] == 2


def test_dangling_duplicate_and_dictionary_index_details_fail_closed(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC22: missing coverage, duplicate indexes and bad dictionary cells fail closed."""
    mutations = {
        "dangling": lambda body: (
            body.__setitem__("rows", 0),
            [body["columns"][name].clear() for name in body["columns"]],
        ),
        "duplicate": lambda body: body["columns"]["source_index"].__setitem__(
            1, body["columns"]["source_index"][0]
        ),
        "dictionary": lambda body: body["columns"]["trial_id"].__setitem__(0, 9999),
    }
    for name, mutate in mutations.items():
        page = open_page(chromium_browser)
        page.route("**/overview/observations*", _details_route(mutate))
        page.goto(f"{overview_server}/overview", wait_until="load")
        wait_ready(page)
        page.wait_for_selector("#observations-unavailable")
        assert page.locator("#observations-table").count() == 0, name
        assert page.locator("#kpi-cohorts").inner_text().strip() == "6", name
        assert page.locator("#observations-retry").is_visible(), name
        page.unroute("**/overview/observations*")
        page.context.close()


def test_missing_coverage_is_a_retryable_failure_not_endless_loading(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC22: a snapshot that misses a referenced rung exposes Retry, never a partial table."""
    page = open_page(chromium_browser)
    page.route(
        "**/overview/observations*",
        _details_route(
            lambda body: (
                body.__setitem__("rows", 0),
                [body["columns"][name].clear() for name in body["columns"]],
            )
        ),
    )
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    page.wait_for_selector("#observations-unavailable")
    assert page.locator("#loading-observations").count() == 0
    assert page.locator("#observations-table").count() == 0
    page.unroute("**/overview/observations*")
    with page.expect_request("**/overview/observations*"):
        page.click("#observations-retry")
    wait_details(page)
    assert page.locator("#observations-table tbody tr").count() == 6


def test_repeated_explicit_retry_never_starts_a_second_request(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC22: two rapid Retry activations share one request; membership is exact."""
    page = open_page(chromium_browser)
    page.add_init_script(
        """(() => {
            window.__detailRequests = 0;
            const original = window.fetch;
            window.fetch = (...args) => {
                if (String(args[0]).includes('/overview/observations'))
                    window.__detailRequests += 1;
                return original(...args);
            };
        })();"""
    )
    page.route("**/overview/observations*", lambda route: route.abort("failed"))
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    page.wait_for_selector("#observations-retry")
    page.unroute("**/overview/observations*")
    page.evaluate(
        """() => {
            const button = document.querySelector('#observations-retry');
            button.click();
            button.click();
        }"""
    )
    wait_details(page)
    assert page.evaluate("() => window.__detailRequests") == 2
    assert page.locator("#observations-table tbody tr").count() == 6


# ---------------------------------------------------------------------------
# Source links, disclosures, history and theme
# ---------------------------------------------------------------------------


CUE = "(opens in a new tab)"
NCT_URL = "https://clinicaltrials.gov/study/NCT00611208"
EU_URL = "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2004-001236-23"
DOI_URL = "https://doi.org/10.1002/example%28A%29%2BB"
SOURCE_DESTINATIONS = {
    "NCT00611208": NCT_URL,
    "2004-001236-23": EU_URL,
    "10.1002/example(A)+B": DOI_URL,
}

#: Exact expected source per rendered cohort, keyed by the row's observation
#: label (`trial · arm · ADA target`). Each value is
#: `(source_type, identifier, href)`; `href is None` means the identifier is
#: displayed literally and must not become an anchor.
OBSERVATION_SOURCES: dict[str, tuple[str | None, str | None, str | None]] = {
    "CT1001 · A1 · Anti-Alpha Antibodies": ("Clinicaltrials.gov", "NCT00611208", NCT_URL),
    "CT1002 · A1 · Anti-Alpha Antibodies": (
        "Journal Article",
        "10.1002/example(A)+B",
        DOI_URL,
    ),
    "CT1001 · A2 · Anti-Alpha Antibodies": (
        "EU Clinical Trials Register",
        "2004-001236-23",
        EU_URL,
    ),
    "CT1003 · A1 · Anti-Alpha Antibodies": (None, None, None),
    "CT1004 · A1 · Anti-Alpha Antibodies": ("FDA Label", "NCT00611208", None),
    "CT1005 · A1 · Anti-Alpha Antibodies": ("Journal Article", "<b>x</b>", None),
    "CT1006 · A1 · Anti-Alpha Antibodies": ("Clinicaltrials.gov", "NCT00611208", NCT_URL),
    "CT1007 · A1 · Anti-Alpha Antibodies": ("Journal Article", "<b>x</b>", None),
}

EXPOSED_LABELS = [
    "CT1001 · A1 · Anti-Alpha Antibodies",
    "CT1002 · A1 · Anti-Alpha Antibodies",
    "CT1001 · A2 · Anti-Alpha Antibodies",
    "CT1003 · A1 · Anti-Alpha Antibodies",
    "CT1004 · A1 · Anti-Alpha Antibodies",
    "CT1005 · A1 · Anti-Alpha Antibodies",
]
BASELINE_LABELS = [
    "CT1006 · A1 · Anti-Alpha Antibodies",
    "CT1007 · A1 · Anti-Alpha Antibodies",
]


def _anchor_report(node_text: str, anchors: list[dict[str, Any]]) -> dict[str, Any]:
    return {"text": node_text, "anchors": anchors}


def assert_source_cell(
    entry: dict[str, Any], label: str, surface: str, arm: str | None = None
) -> None:
    """Assert one rendered source cell against the exact expectation for its label.

    The expectation is chosen by the exact cohort label, never by substring, so
    a link on the wrong arm (SC swapped with IV) cannot satisfy another row.
    When ``arm`` is given, the rendered arm ID must match it as well, so an
    incorrect arm label paired with the expected URL cannot pass.
    """
    try:
        source_type, identifier, href = OBSERVATION_SOURCES[label]
    except KeyError:  # pragma: no cover - guards fixture drift, not product behaviour
        raise AssertionError(f"{surface}: unexpected observation row {label!r}") from None
    anchors = entry["anchors"]
    text = entry["text"]
    if arm is not None:
        assert text.startswith(f"{arm} · "), (
            f"{surface}: {label} arm mismatch, expected {arm}: {text!r}"
        )
    if href is None:
        assert anchors == [], f"{surface}: {label} must not link: {anchors}"
        if identifier is None:
            assert "Not reported" in text, f"{surface}: {label} missing literal: {text}"
        else:
            assert identifier in text, f"{surface}: {label} missing literal: {text}"
        return
    assert [anchor["href"] for anchor in anchors] == [href], (
        f"{surface}: {label} link mismatch: {anchors}"
    )
    anchor = anchors[0]
    assert anchor["target"] == "_blank", f"{surface}: {label} target {anchor['target']}"
    rel = anchor["rel"] or ""
    assert "noopener" in rel and "noreferrer" in rel, f"{surface}: {label} rel {rel}"
    # The visible cue is required on every applicable anchor; only the optional
    # whitespace before it is normalised.
    assert re.fullmatch(
        re.escape(identifier or "") + r"\s*\(opens in a new tab\)", anchor["text"]
    ), f"{surface}: {label} cue mismatch: {anchor['text']!r}"


def _data_rows(page: Any, table: str) -> list[dict[str, Any]]:
    return page.locator(f"{table} tbody tr").evaluate_all(
        """(rows) => rows.map((row) => ({
            header: row.querySelector('th') ? row.querySelector('th').textContent.trim() : '',
            cells: [...row.querySelectorAll('td')].map((cell) => ({
                text: cell.textContent,
                anchors: [...cell.querySelectorAll('a')].map((anchor) => ({
                    href: anchor.getAttribute('href'),
                    target: anchor.target,
                    rel: anchor.rel,
                    text: anchor.textContent,
                })),
            })),
        }))"""
    )


def _c3_groups(page: Any, facet: str) -> dict[str, list[dict[str, Any]]]:
    rows = page.locator(f"#c3-table-{facet} tbody tr").evaluate_all(
        """(rows) => rows.map((row) => ({
            group: row.querySelector('th') ? row.querySelector('th').textContent.trim() : '',
            units: [...row.querySelectorAll('li')].map((item) => ({
                text: item.textContent,
                anchors: [...item.querySelectorAll('a')].map((anchor) => ({
                    href: anchor.getAttribute('href'),
                    target: anchor.target,
                    rel: anchor.rel,
                    text: anchor.textContent,
                })),
            })),
        }))"""
    )
    return {row["group"]: row["units"] for row in rows}


def _unit_label(text: str, surface: str) -> str:
    label, sep, _ = text.partition(": ")
    assert sep and label in OBSERVATION_SOURCES, f"{surface}: unknown unit {text!r}"
    return label


def test_source_links_use_only_fixed_destinations(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC19: exact per-surface/per-cohort links; literal non-matching sources.

    Each rendered surface is checked on its own, including the baseline table,
    so a correct link on one surface can never mask a wrong or missing link on
    another.
    """
    page = open_page(chromium_browser)
    page.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
    wait_details(page)
    expand_disclosures(page)

    # Observations: exact label list and exact source cell per label.
    observations = _data_rows(page, "#observations-table")
    assert [row["header"] for row in observations] == EXPOSED_LABELS
    for row in observations:
        assert_source_cell(row["cells"][-1], row["header"], "#observations-table")

    # Ready baseline branch: both naive rows, including the nonlinkable one.
    baseline = _data_rows(page, "#baseline-table")
    assert [row["header"] for row in baseline] == BASELINE_LABELS
    for row in baseline:
        assert_source_cell(row["cells"][-1], row["header"], "#baseline-table")

    # Across-studies: exact per arm and label, so a swapped SC/IV destination
    # cannot be masked by a set comparison over the whole row or table.
    across = _data_rows(page, "#c4-across-studies-table")
    assert [(row["header"], row["cells"][0]["text"].strip()) for row in across] == [
        ("SC", EXPOSED_LABELS[0]),
        ("SC", EXPOSED_LABELS[1]),
        ("SC", EXPOSED_LABELS[4]),
        ("SC", EXPOSED_LABELS[5]),
        ("IV", EXPOSED_LABELS[2]),
        ("IV", EXPOSED_LABELS[3]),
    ]
    for row in across:
        assert_source_cell(
            row["cells"][-1], row["cells"][0]["text"].strip(), "#c4-across-studies-table"
        )

    # The known nonempty contrast must render, with SC and IV on their own
    # sides of the row.
    assert page.locator("#c4-contrasts-table").count() == 1, "known contrast missing"
    contrasts = _data_rows(page, "#c4-contrasts-table")
    assert len(contrasts) == 1, contrasts
    contrast = contrasts[0]
    assert contrast["header"] == "CT1001"
    assert contrast["cells"][0]["text"].strip() == "Alpha"
    assert contrast["cells"][1]["text"].strip() == "Anti-Alpha Antibodies"
    assert_source_cell(contrast["cells"][2], EXPOSED_LABELS[0], "#c4-contrasts-table SC", arm="A1")
    assert_source_cell(contrast["cells"][3], EXPOSED_LABELS[2], "#c4-contrasts-table IV", arm="A2")

    # C3: exact group membership and per-observation source on every facet.
    expected_groups = {
        "indication": {"Disease A": EXPOSED_LABELS},
        "route": {
            "Intravenous": [EXPOSED_LABELS[2], EXPOSED_LABELS[3]],
            "Subcutaneous": [
                EXPOSED_LABELS[0],
                EXPOSED_LABELS[1],
                EXPOSED_LABELS[4],
                EXPOSED_LABELS[5],
            ],
        },
        "modality": {"Protein": EXPOSED_LABELS},
        "species": {"Human": EXPOSED_LABELS},
    }
    for facet, groups in expected_groups.items():
        surface = f"#c3-table-{facet}"
        assert page.locator(surface).count() == 1, surface
        rendered = _c3_groups(page, facet)
        assert set(rendered) == set(groups), (facet, sorted(rendered))
        for group, labels in groups.items():
            units = rendered[group]
            assert [_unit_label(unit["text"], surface) for unit in units] == labels, (
                facet,
                group,
            )
            for unit in units:
                assert_source_cell(unit, _unit_label(unit["text"], surface), f"{surface} {group}")

    # Empty-view baseline branch: the same exact destinations and the same
    # nonlinkable row are rendered by `#baseline-table-empty`.
    empty = open_page(chromium_browser)
    empty.goto(
        f"{overview_server}/overview?ada_bin=10-20&baseline=1&hide_small=1",
        wait_until="load",
    )
    empty.wait_for_selector("#overview-empty")
    empty.wait_for_selector("#baseline-data-empty", state="attached")
    open_chart_data(empty, "baseline-data-empty")
    empty.wait_for_selector("#baseline-table-empty")
    empty_rows = _data_rows(empty, "#baseline-table-empty")
    assert [row["header"] for row in empty_rows] == BASELINE_LABELS
    for row in empty_rows:
        assert_source_cell(row["cells"][-1], row["header"], "#baseline-table-empty")
    empty.context.close()


def test_source_probe_rejects_swapped_missing_cue_and_wrong_empty_link() -> None:
    """Negative controls fail through the same per-row source probe.

    Every other gate value is a valid accepted-looking cell; only the named
    defect is substituted.
    """
    anchor = {
        "href": NCT_URL,
        "target": "_blank",
        "rel": "noopener noreferrer",
        "text": f"NCT00611208 {CUE}",
    }
    valid = _anchor_report(f"Clinicaltrials.gov: NCT00611208 {CUE}", [dict(anchor)])
    assert_source_cell(valid, EXPOSED_LABELS[0], "control")

    # Contrast arm: the rendered arm ID is part of the expectation.
    valid_contrast = _anchor_report(f"A1 · Clinicaltrials.gov: NCT00611208 {CUE}", [dict(anchor)])
    assert_source_cell(valid_contrast, EXPOSED_LABELS[0], "control", arm="A1")
    wrong_arm = _anchor_report(f"A2 · Clinicaltrials.gov: NCT00611208 {CUE}", [dict(anchor)])
    with pytest.raises(AssertionError, match="arm mismatch"):
        assert_source_cell(wrong_arm, EXPOSED_LABELS[0], "control", arm="A1")

    swapped = _anchor_report(f"Clinicaltrials.gov: NCT00611208 {CUE}", [dict(anchor, href=EU_URL)])
    with pytest.raises(AssertionError, match="link mismatch"):
        assert_source_cell(swapped, EXPOSED_LABELS[0], "control")

    missing_cue = _anchor_report(
        "Clinicaltrials.gov: NCT00611208", [dict(anchor, text="NCT00611208")]
    )
    with pytest.raises(AssertionError, match="cue mismatch"):
        assert_source_cell(missing_cue, EXPOSED_LABELS[0], "control")

    wrong_empty_link = _anchor_report(f"Journal Article: <b>x</b> {CUE}", [dict(anchor)])
    with pytest.raises(AssertionError, match="must not link"):
        assert_source_cell(wrong_empty_link, BASELINE_LABELS[1], "control")

    # Empty baseline branch: changing only the linked CT1006 destination must
    # fail through the same exact-destination probe.
    empty_linked = _anchor_report(f"Clinicaltrials.gov: NCT00611208 {CUE}", [dict(anchor)])
    assert_source_cell(empty_linked, BASELINE_LABELS[0], "control")
    wrong_empty_destination = _anchor_report(
        f"Clinicaltrials.gov: NCT00611208 {CUE}", [dict(anchor, href=EU_URL)]
    )
    with pytest.raises(AssertionError, match="link mismatch"):
        assert_source_cell(wrong_empty_destination, BASELINE_LABELS[0], "control")

    literal = _anchor_report("Journal Article: <b>x</b>", [])
    assert_source_cell(literal, BASELINE_LABELS[1], "control")


def test_c3_source_fields_and_methods_bibliography_are_fixed(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC19/AC20: C3 detail rows and Methods references carry fixed destinations."""
    page = open_page(chromium_browser)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_details(page)
    expand_disclosures(page)
    links = page.locator("#panel-c3 table a").evaluate_all(
        """(nodes) => nodes.map((node) => ({
            href: node.getAttribute('href'),
            target: node.target,
            rel: node.rel,
            text: node.textContent,
        }))"""
    )
    assert links, "C3 detail rows expose no source links"

    def cue_text(value: str) -> str:
        return re.sub(r"\s*\(opens in a new tab\)", " (opens in a new tab)", value).strip()

    destinations = {entry["href"]: entry for entry in links}
    assert cue_text(destinations["https://clinicaltrials.gov/study/NCT00611208"]["text"]) == (
        "NCT00611208 (opens in a new tab)"
    )
    assert (
        cue_text(
            destinations[
                "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2004-001236-23"
            ]["text"]
        )
        == "2004-001236-23 (opens in a new tab)"
    )
    assert (
        cue_text(destinations["https://doi.org/10.1002/example%28A%29%2BB"]["text"])
        == "10.1002/example(A)+B (opens in a new tab)"
    )
    for entry in links:
        assert entry["target"] == "_blank"
        assert "noopener" in (entry["rel"] or "") and "noreferrer" in (entry["rel"] or "")

    items = page.locator("#panel-c3 table li").evaluate_all(
        """(nodes) => nodes.map((item) => ({
            text: item.textContent,
            anchors: [...item.querySelectorAll('a')].map((a) => a.getAttribute('href')),
        }))"""
    )
    fda_items = [item for item in items if "CT1004" in item["text"] and "FDA Label" in item["text"]]
    assert fda_items and all(item["anchors"] == [] for item in fda_items)
    markup_items = [item for item in items if "<b>x</b>" in item["text"]]
    assert markup_items and all(item["anchors"] == [] for item in markup_items)

    urls = collectors(page)["requests"]
    page.goto(f"{overview_server}/about/methods", wait_until="load")
    page.wait_for_selector("#methods-title")
    page.evaluate("() => document.fonts.ready.then(() => true)")
    bibliography = page.locator("#bibliography a")
    assert bibliography.count() == 9
    entries = bibliography.evaluate_all(
        """(nodes) => nodes.map((node) => ({
            href: node.getAttribute('href'),
            target: node.target,
            rel: node.rel,
            text: node.textContent,
        }))"""
    )
    for entry in entries:
        assert "(opens in a new tab)" in entry["text"]
        assert entry["target"] == "_blank"
        assert "noopener" in (entry["rel"] or "") and "noreferrer" in (entry["rel"] or "")
    for index in range(bibliography.count()):
        bibliography.nth(index).focus()
        assert bibliography.nth(index).evaluate("(node) => document.activeElement === node")
    assert external_requests(urls, overview_server) == []


def test_every_why_disclosure_is_keyboard_readable(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC20: each C1–C7 note expands by keyboard and cites a local anchor."""
    page = open_page(chromium_browser)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    disclosures = page.locator("details.why")
    assert disclosures.count() == 10
    for index in range(disclosures.count()):
        summary = disclosures.nth(index).locator("summary")
        summary.focus()
        page.keyboard.press("Enter")
        assert disclosures.nth(index).get_attribute("open") is not None
        links = disclosures.nth(index).locator('a[href^="/about/methods#ref-"]')
        assert links.count() >= 1
        assert links.first.get_attribute("href").startswith("/about/methods#ref-")


def test_history_restores_the_committed_query(chromium_browser: Any, overview_server: str) -> None:
    """AC13: one canonical push per commit; Back/Forward restore it without a new push."""
    page = open_page(chromium_browser)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    page.select_option("#filter-indication", "Disease A")
    page.click("#apply-overview-filters")
    page.wait_for_function("() => location.search.includes('indication=Disease')")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 1")
    assert page.locator("#filter-chips li").count() == 1
    assert page.locator("#exploratory-banner").is_visible()
    page.go_back()
    page.wait_for_function("() => location.search === ''")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 0")
    page.go_forward()
    page.wait_for_function("() => location.search.includes('indication=Disease')")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 1")


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_system_theme_is_followed_without_a_control(
    chromium_browser: Any, overview_server: str, scheme: str
) -> None:
    """AC15: the mounted dashboard follows the OS scheme; no control or stored theme."""
    page = open_page(chromium_browser, scheme=scheme)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    report = page.evaluate(
        """() => ({
            scheme: matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light',
            colorScheme: getComputedStyle(document.documentElement).colorScheme,
            canvas: getComputedStyle(document.body).backgroundColor,
            themeControls: document.querySelectorAll(
                'input[name="theme"], #theme, [data-theme-switch]').length,
            stored: Object.keys(localStorage).length + Object.keys(sessionStorage).length,
        })"""
    )
    assert report["scheme"] == scheme
    assert report["colorScheme"] == scheme
    assert report["canvas"] == (DARK_CANVAS if scheme == "dark" else LIGHT_CANVAS)
    assert report["themeControls"] == 0
    assert report["stored"] == 0


# ---------------------------------------------------------------------------
# Chart controls, automatic requests and in-place theme
# ---------------------------------------------------------------------------


def test_source_links_activate_only_the_fixed_stubbed_destinations(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC19/AC20: every template and every bibliography entry activates exactly."""
    page = open_page(chromium_browser)
    opened: list[str] = []

    def stub(route: Any) -> None:
        opened.append(route.request.url)
        route.fulfill(status=200, content_type="text/html", body="<p>stub</p>")

    hosts = (
        "clinicaltrials.gov",
        "www.clinicaltrialsregister.eu",
        "doi.org",
        "public-pages-files-2025.frontiersin.org",
        "www.fda.gov",
        "www.ema.europa.eu",
        "pmc.ncbi.nlm.nih.gov",
        "projecteuclid.org",
    )
    for host in hosts:
        page.context.route(f"https://{host}/**", stub)
    try:
        page.goto(f"{overview_server}/overview", wait_until="load")
        wait_details(page)
        expand_disclosures(page)
        for surface in (
            "#observations-table a",
            "#c4-across-studies-table a",
            "#c4-contrasts-table a",
            "#c3-table-indication a",
        ):
            for index in range(page.locator(surface).count()):
                anchor = page.locator(surface).nth(index)
                href = anchor.get_attribute("href")
                if "inn-evidence-link" in (anchor.get_attribute("class") or ""):
                    # Spec 005 slice 3: the INN itself is a canonical internal
                    # evidence link, not an external source destination. It must
                    # not present as a new-tab/external anchor.
                    assert href == "/therapeutics/alpha", href
                    assert anchor.get_attribute("target") in (None, ""), href
                    assert anchor.get_attribute("rel") in (None, ""), href
                    continue
                assert href in SOURCE_DESTINATIONS.values(), href
                with page.expect_popup() as popup_info:
                    anchor.click()
                popup = popup_info.value
                popup.wait_for_load_state()
                assert opened[-1] == href, (opened[-1], href)
                popup.close()
        assert set(opened) == set(SOURCE_DESTINATIONS.values()), opened

        opened.clear()
        page.goto(f"{overview_server}/about/methods", wait_until="load")
        page.wait_for_selector("#methods-title")
        bibliography = page.locator("#bibliography a")
        assert bibliography.count() == 9
        expected = bibliography.evaluate_all(
            "(nodes) => nodes.map((node) => node.getAttribute('href'))"
        )
        for index in range(bibliography.count()):
            anchor = bibliography.nth(index)
            with page.expect_popup() as popup_info:
                anchor.click()
            popup = popup_info.value
            popup.wait_for_load_state()
            assert opened[-1] == expected[index], (opened[-1], expected[index])
            popup.close()
        assert opened == expected, (opened, expected)
    finally:
        for host in hosts:
            page.context.unroute(f"https://{host}/**")


def assert_local_hints(page: Any, origin: str) -> None:
    """No view may carry a remote resource hint, independently of requests."""
    hints = page.evaluate(
        """() => [...document.querySelectorAll(
            'link[rel="preconnect"], link[rel="dns-prefetch"], link[rel="prefetch"],'
            + ' link[rel="preload"], link[rel="modulepreload"]'
        )].map((node) => ({rel: node.rel, href: node.href}))"""
    )
    for hint in hints:
        assert hint["href"].startswith(origin), hint


def test_automatic_requests_stay_on_the_origin_with_js_and_methods(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC15/AC20: default, filtered and Methods windows make only same-origin requests."""
    page = open_page(chromium_browser)
    urls = collectors(page)["requests"]
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    wait_details(page)
    page.evaluate("() => document.fonts.ready.then(() => true)")
    expand_disclosures(page)
    focus_and_activate(page, ".why summary")
    assert external_requests(urls, overview_server) == []
    assert any("/overview/data" in url for url in urls)
    assert any("/overview/observations" in url for url in urls)
    assert_local_hints(page, overview_server)
    page.context.close()

    filtered = open_page(chromium_browser)
    filtered_urls = collectors(filtered)["requests"]
    filtered.goto(f"{overview_server}/overview?route=Subcutaneous", wait_until="load")
    wait_ready(filtered)
    wait_details(filtered)
    filtered.evaluate("() => document.fonts.ready.then(() => true)")
    expand_disclosures(filtered)
    focus_and_activate(filtered, ".why summary")
    assert external_requests(filtered_urls, overview_server) == []
    assert any("route=Subcutaneous" in url and "/overview/data" in url for url in filtered_urls)
    assert any("/overview/observations" in url for url in filtered_urls)
    assert_local_hints(filtered, overview_server)
    filtered.context.close()

    methods = open_page(chromium_browser)
    methods_urls = collectors(methods)["requests"]
    methods.goto(f"{overview_server}/about/methods", wait_until="load")
    methods.wait_for_selector("#methods-title")
    methods.evaluate("() => document.fonts.ready.then(() => true)")
    for index in range(methods.locator("#bibliography a").count()):
        methods.locator("#bibliography a").nth(index).focus()
    assert external_requests(methods_urls, overview_server) == []
    assert not [
        url for url in methods_urls if "/overview/data" in url or "/overview/observations" in url
    ]
    assert_local_hints(methods, overview_server)
    methods.context.close()


def test_mounted_charts_follow_an_in_place_theme_change(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC14/AC15: a mounted chart repaints from the system theme without a reload."""
    page = open_page(chromium_browser, scheme="light")
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    page.wait_for_selector("#c2-chart svg text")
    before = page.locator("#c2-chart svg text").first.evaluate(
        "(node) => getComputedStyle(node).fill"
    )
    page.emulate_media(color_scheme="dark")
    page.wait_for_function(
        """(before) => {
            const node = document.querySelector('#c2-chart svg text');
            return node && getComputedStyle(node).fill !== before;
        }""",
        arg=before,
    )
    expected = page.evaluate(
        """() => {
            const value = getComputedStyle(document.documentElement)
                .getPropertyValue('--text-secondary').trim();
            const probe = document.createElement('span');
            probe.style.color = value;
            document.body.appendChild(probe);
            const color = getComputedStyle(probe).color;
            probe.remove();
            return color;
        }"""
    )
    after = page.locator("#c2-chart svg text").first.evaluate(
        "(node) => getComputedStyle(node).fill"
    )
    assert after == expected
    assert page.locator("#overview").get_attribute("data-scheme") == "dark"
    page.context.close()


def test_table_filter_actions_replace_and_clear_their_own_facet(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC13/AC14: accessible C2/C3/C5 actions apply exactly their own facet."""
    page = open_page(chromium_browser)
    page.goto(f"{overview_server}/overview?modality=Protein", wait_until="load")
    wait_ready(page)
    first_bin = _summary_payload(overview_server, "?modality=Protein")["panels"]["c2"]["bins"][0][
        "key"
    ]

    def rendered_bins(search: str) -> list[dict[str, Any]]:
        expected = _summary_payload(overview_server, search)["panels"]["c2"]["bins"]
        rendered = page.locator("#c2-table tbody tr").evaluate_all(
            """(rows) => rows.map((row) => ({
                key: row.querySelector('th').textContent.trim(),
                cohorts: row.querySelectorAll('td')[0].textContent.trim(),
                small: row.querySelectorAll('td')[1].textContent.trim(),
            }))"""
        )
        assert rendered == [
            {
                "key": bin["key"],
                "cohorts": str(bin["cohorts"]),
                "small": str(bin["small_cohorts"]),
            }
            for bin in expected
        ], rendered
        return rendered

    # Labels read the committed query, not an unsubmitted same-facet draft.
    history_length = page.evaluate("() => history.length")
    page.select_option("#filter-route", "Intravenous")
    page.select_option("#filter-ada-bin", first_bin)
    action = page.locator("#c2-table .chart-action").first
    assert action.inner_text().strip() == "Filter"
    assert action.get_attribute("aria-label") == f"Filter ADA frequency class {first_bin}"
    action.click()
    page.wait_for_function("() => location.search.includes('ada_bin=')")
    expected_search = f"?modality=Protein&ada_bin={first_bin}"
    page.wait_for_function(f"() => location.search === {json.dumps(expected_search)}")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 2")
    assert page.evaluate("() => history.length") == history_length + 1
    assert page.locator("#filter-chips li").count() == 2
    expected_summary = _summary_payload(overview_server, expected_search)
    page.wait_for_function(
        "() => document.querySelector('#kpi-cohorts')?.textContent.trim()"
        f" === {json.dumps(str(expected_summary['panels']['c1']['cohorts']))}"
    )
    assert page.locator("#kpi-cohorts").inner_text().strip() == str(
        expected_summary["panels"]["c1"]["cohorts"]
    )
    assert_table_membership(page, overview_server, expected_search)
    open_chart_data(page, "c2-data")
    assert rendered_bins(expected_search)
    action = page.locator("#c2-table .chart-action").first
    assert action.inner_text().strip() == "Clear"
    assert action.get_attribute("aria-label") == f"Clear ADA frequency class {first_bin}"

    # An unrelated draft stays out of the query and does not change the label.
    page.select_option("#filter-route", "Intravenous")
    page.select_option("#filter-ada-bin", "")
    action = page.locator("#c2-table .chart-action").first
    assert action.inner_text().strip() == "Clear", "a clear action was labelled Filter"
    action.click()
    page.wait_for_function("() => location.search === '?modality=Protein'")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 1")
    assert page.evaluate("() => history.length") == history_length + 2
    assert page.locator("#filter-chips li").count() == 1
    restored = _summary_payload(overview_server, "?modality=Protein")
    page.wait_for_function(
        "() => document.querySelector('#kpi-cohorts')?.textContent.trim()"
        f" === {json.dumps(str(restored['panels']['c1']['cohorts']))}"
    )
    assert page.locator("#kpi-cohorts").inner_text().strip() == str(
        restored["panels"]["c1"]["cohorts"]
    )
    assert_table_membership(page, overview_server, "?modality=Protein")
    open_chart_data(page, "c2-data")
    assert rendered_bins("?modality=Protein")
    assert page.locator("#c2-table .chart-action").first.inner_text().strip() == "Filter"

    # The same holds for chip removal: a staged draft stays out of the query.
    page.select_option("#filter-route", "Intravenous")
    chip_label = _summary_payload(overview_server, "?modality=Protein")["panels"]["c7"]["chips"][0][
        "label"
    ]
    assert page.locator("#filter-chips button").first.get_attribute("aria-label") == (
        f"Remove {chip_label}"
    )
    page.locator("#filter-chips button").first.click()
    page.wait_for_function("() => location.search === ''")
    assert page.evaluate("() => history.length") == history_length + 3
    assert page.locator("#filter-chips li").count() == 0
    unfiltered = _summary_payload(overview_server, "")
    page.wait_for_function(
        "() => document.querySelector('#kpi-cohorts')?.textContent.trim()"
        f" === {json.dumps(str(unfiltered['panels']['c1']['cohorts']))}"
    )
    assert page.locator("#kpi-cohorts").inner_text().strip() == "6"
    assert_table_membership(page, overview_server, "")
    open_chart_data(page, "c2-data")
    assert rendered_bins("")

    page.locator("#c2-table .chart-action").first.click()
    page.wait_for_function("() => location.search.includes('ada_bin=zero')")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 1")
    assert page.locator("#filter-chips li").count() == 1
    open_chart_data(page, "c2-data")
    page.locator("#c2-table .chart-action").first.click()
    page.wait_for_function("() => location.search === ''")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 0")

    open_chart_data(page, "c5-data")
    page.locator("#c5-table .chart-action").first.click()
    page.wait_for_function("() => location.search.includes('year=')")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 1")
    assert page.locator("#filter-chips li").count() == 1
    open_chart_data(page, "c5-data")
    page.locator("#c5-table .chart-action").first.click()
    page.wait_for_function("() => location.search === ''")
    page.context.close()


def test_table_membership_rejects_same_count_substitution(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC13/AC14: a schema-valid same-count wrong-member view fails membership.

    The positive control renders the normal filtered ready summary and details
    and passes the exact membership assertion. The negative control replaces one
    selected reference of a filtered view with a distinct eligible reference of
    the same exposure that is not already selected. The replacement keeps its
    own projected rate/small tuple, every panel ref is updated consistently,
    and the three parallel arrays stay ascending and aligned. The row count and
    the accepted summary stay valid, the details reach ready, and only the
    membership assertion rejects the substituted view. A separate malformed
    out-of-order summary must fail closed instead of rendering partial details.
    """
    # A filtered query so a distinct eligible reference exists outside the
    # current selection while the shared observation snapshot still covers it.
    search = "?route=Subcutaneous"
    summary = _summary_payload(overview_server, search)
    selected = list(summary["plot_points"]["ref"])
    full_summary = _summary_payload(overview_server)
    full_refs = list(full_summary["plot_points"]["ref"])
    full_index = {
        ref: (rate, small)
        for ref, rate, small in zip(
            full_refs,
            full_summary["plot_points"]["rate_pct"],
            full_summary["plot_points"]["small"],
            strict=True,
        )
    }
    observations = _observation_rows(overview_server)
    removed = selected[0]
    exposure = observations[removed]["exposure"]
    candidates = [
        ref
        for ref in full_refs
        if ref not in selected and observations[ref]["exposure"] == exposure
    ]
    assert candidates, (selected, full_refs)
    replacement = candidates[0]
    expected = _expected_table_labels(overview_server, search)
    assert len(expected) == len(selected) >= 2
    expected_refs = sorted([ref for ref in selected if ref != removed] + [replacement])
    assert len(expected_refs) == len(selected)
    assert len(set(expected_refs)) == len(expected_refs)
    removed_label = _observation_label(observations[removed])
    replacement_label = _observation_label(observations[replacement])
    assert removed_label != replacement_label

    positive = open_page(chromium_browser)
    positive.goto(f"{overview_server}/overview{search}", wait_until="load")
    wait_details(positive)
    assert_table_membership(positive, overview_server, search)
    positive.context.close()

    captured: dict[str, Any] = {}

    def substitute_member(route: Any) -> None:
        def mutate(body: dict[str, Any]) -> None:
            points = body["plot_points"]
            triples = list(zip(points["ref"], points["rate_pct"], points["small"], strict=True))
            # Keep every member distinct, the count unchanged, and give the
            # replacement its own real projected tuple rather than the removed
            # member's values.
            triples = [triple for triple in triples if triple[0] != removed]
            triples.append((replacement, *full_index[replacement]))
            triples.sort(key=lambda triple: triple[0])
            points["ref"] = [triple[0] for triple in triples]
            points["rate_pct"] = [triple[1] for triple in triples]
            points["small"] = [triple[2] for triple in triples]

            def swap(sequence: list[int]) -> None:
                for position, value in enumerate(sequence):
                    if value == removed:
                        sequence[position] = replacement

            for panel_bin in body["panels"]["c2"]["bins"]:
                swap(panel_bin["observations"])
            for facet in body["panels"]["c3"]["facets"]:
                for group in facet["groups"]:
                    swap(group["observations"])
            for arm in ("sc", "iv"):
                swap(body["panels"]["c4"]["across_studies"][arm])
            for contrast in body["panels"]["c4"]["contrasts"]:
                swap(contrast["sc"])
                swap(contrast["iv"])
            for year in body["panels"]["c5"]["years"]:
                swap(year["observations"])
            captured["body"] = json.loads(json.dumps(body))

        _mutated_summary(route, mutate)

    page = open_page(chromium_browser)
    page.route("**/overview/data*", substitute_member)
    page.goto(f"{overview_server}/overview{search}", wait_until="load")
    wait_details(page)
    assert page.locator("#kpi-cohorts").inner_text().strip() == str(
        summary["panels"]["c1"]["cohorts"]
    )
    served = captured["body"]
    served_points = served["plot_points"]
    assert served_points["ref"] == expected_refs, served_points["ref"]
    assert served_points["ref"] == sorted(served_points["ref"])
    assert len(served_points["rate_pct"]) == len(served_points["ref"])
    assert len(served_points["small"]) == len(served_points["ref"])
    for ref, rate, small in zip(
        served_points["ref"],
        served_points["rate_pct"],
        served_points["small"],
        strict=True,
    ):
        assert (rate, small) == full_index[ref], (ref, rate, small)
    members = set(served_points["ref"])
    for panel_bin in served["panels"]["c2"]["bins"]:
        assert set(panel_bin["observations"]) <= members
    for facet in served["panels"]["c3"]["facets"]:
        for group in facet["groups"]:
            assert set(group["observations"]) <= members
    for arm in ("sc", "iv"):
        assert set(served["panels"]["c4"]["across_studies"][arm]) <= members
    for contrast in served["panels"]["c4"]["contrasts"]:
        assert set(contrast["sc"]) <= members and set(contrast["iv"]) <= members
    for year in served["panels"]["c5"]["years"]:
        assert set(year["observations"]) <= members

    rendered = [
        text.strip() for text in page.locator("#observations-table tbody th").all_inner_texts()
    ]
    assert len(rendered) == len(expected), (rendered, expected)
    assert len(set(rendered)) == len(rendered), rendered
    assert set(rendered) != set(expected), "the substitution did not change the member set"
    assert removed_label not in rendered, rendered
    assert replacement_label in rendered, rendered
    with pytest.raises(AssertionError, match="table membership mismatch"):
        assert_table_membership(page, overview_server, search)
    page.context.close()

    def out_of_order(route: Any) -> None:
        def mutate(body: dict[str, Any]) -> None:
            points = body["plot_points"]
            # Reversed but parallel-aligned: the member set is unchanged and
            # every array length still matches, so only the frozen ascending
            # order can reject this summary.
            points["ref"] = list(reversed(points["ref"]))
            points["rate_pct"] = list(reversed(points["rate_pct"]))
            points["small"] = list(reversed(points["small"]))

        _mutated_summary(route, mutate)

    malformed = open_page(chromium_browser)
    malformed.route("**/overview/data*", out_of_order)
    malformed.goto(f"{overview_server}/overview{search}", wait_until="load")
    malformed.wait_for_selector("#overview-unavailable")
    assert malformed.locator("#observations-table").count() == 0
    assert malformed.locator("#summary-retry").count() == 1
    malformed.context.close()


def test_c4_groups_are_keyed_by_full_trial_inn_target_tuple(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC13/AC14: two valid groups in one trial stay distinct on every surface.

    Both groups are real observation rows relabelled into one shared trial with
    their own matching SC/IV arms. The chart assertion reads the categories and
    point coordinates back from the *applied* ECharts option, so plotting by
    trial id (both groups share it) or by a colliding label fails. The same
    integrated chart-and-table assertion rejects a dropped group.
    """
    summary = _summary_payload(overview_server)
    base = json.loads(json.dumps(summary["panels"]["c4"]["contrasts"][0]))
    payload = _observation_payload(overview_server)
    rows = _payload_rows(payload)
    rate = dict(zip(summary["plot_points"]["ref"], summary["plot_points"]["rate_pct"], strict=True))
    small = dict(zip(summary["plot_points"]["ref"], summary["plot_points"]["small"], strict=True))
    across = summary["panels"]["c4"]["across_studies"]
    sc_ref = next(ref for ref in across["sc"] if rows[ref]["inn"] == "Beta")
    iv_ref = next(ref for ref in across["iv"] if rows[ref]["inn"] == "Beta")
    trial = base["trial_id"]

    def relabel_group(body: dict[str, Any]) -> None:
        # The two Beta rows come from different fixture trials; move both into
        # the shared trial and give each its own matching arm id. Counts, rates,
        # Wilson bounds and sources stay the rows' own real values.
        _set_payload_text(body, sc_ref, "trial_id", trial)
        _set_payload_text(body, sc_ref, "arm_id", f"{trial}_B1_001")
        _set_payload_text(body, iv_ref, "trial_id", trial)
        _set_payload_text(body, iv_ref, "arm_id", f"{trial}_B2_001")

    relabel_group(payload)
    rows = _payload_rows(payload)
    twin = {
        "trial_id": trial,  # same trial as the first group
        "inn": "Beta",
        "ada_target": base["ada_target"],
        "sc": [sc_ref],
        "iv": [iv_ref],
        "sc_median_pct": rate[sc_ref],
        "iv_median_pct": rate[iv_ref],
        "difference_pp": rate[sc_ref] - rate[iv_ref],
        "all_small": small[sc_ref] or small[iv_ref],
    }
    assert twin["sc"] != base["sc"] and twin["iv"] != base["iv"]
    assert rows[sc_ref]["trial_id"] == rows[iv_ref]["trial_id"] == trial
    assert rows[sc_ref]["inn"] == rows[iv_ref]["inn"] == "Beta"
    assert {base["inn"], twin["inn"]} == {base["inn"], "Beta"}
    assert base["inn"] != twin["inn"]
    mutated = [base, twin]

    def open_with(contrasts: list[dict[str, Any]], relabel: bool) -> Any:
        page = open_page(chromium_browser)

        def summary_handler(route: Any) -> None:
            def mutate(body: dict[str, Any]) -> None:
                body["panels"]["c4"]["contrasts"] = json.loads(json.dumps(contrasts))

            _mutated_summary(route, mutate)

        page.route("**/overview/data*", summary_handler)
        if relabel:
            page.route(
                "**/overview/observations*",
                lambda route: _mutated_details(route, relabel_group),
            )
        page.goto(f"{overview_server}/overview", wait_until="load")
        return page

    page = open_with(mutated, relabel=True)
    wait_details(page)
    assert_c4_groups_and_plot(page, mutated, rows)

    # The same integrated assertion rejects a dropped group.
    page.context.close()
    dropped = open_with([base], relabel=True)
    wait_details(dropped)
    with pytest.raises(AssertionError, match="contrast group missing or merged"):
        assert_c4_groups_and_plot(dropped, mutated, rows)
    dropped.context.close()

    # A separator inside a tuple part must not merge two distinct groups: the
    # readable labels coincide while the applied categories still differ.
    collision = [
        {**base, "inn": "Alpha · Beta", "ada_target": "Anti-X"},
        {**twin, "inn": "Alpha", "ada_target": "Beta · Anti-X"},
    ]
    labels = [
        f"{contrast['trial_id']} · {contrast['inn']} · {contrast['ada_target']}"
        for contrast in collision
    ]
    assert labels[0] == labels[1], labels
    collide_page = open_with(collision, relabel=False)
    wait_ready(collide_page)
    categories, points = _applied_difference_plot(collide_page)
    assert len(set(categories)) == 2, categories
    assert {point["label"] for point in points} == {labels[0]}
    assert_c4_difference_plot(categories, points, collision)

    # Trial-only categories collapse both shared-trial groups; the same
    # assertion must reject the regression.
    collapsed_categories = [contrast["trial_id"] for contrast in mutated]
    with pytest.raises(AssertionError, match="duplicate category"):
        assert_c4_difference_plot(
            collapsed_categories,
            [
                {
                    "category": collapsed_categories[index],
                    "label": (
                        f"{contrast['trial_id']} · {contrast['inn']} · {contrast['ada_target']}"
                    ),
                    "trial_id": contrast["trial_id"],
                    "inn": contrast["inn"],
                    "ada_target": contrast["ada_target"],
                    "difference": contrast["difference_pp"],
                }
                for index, contrast in enumerate(mutated)
            ],
            mutated,
        )
    collide_page.context.close()


def test_c4_contrast_chart_does_not_send_an_inn_as_a_filter(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC13/AC14: the contrast categories are trials; no unrelated facet is applied."""
    page = open_page(chromium_browser)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    page.wait_for_selector("#c4-difference-chart svg path", state="attached")
    page.locator("#c4-difference-chart svg path").last.dispatch_event("click")
    assert page.evaluate("() => location.search") == ""
    assert page.locator("#filter-chips li").count() == 0
    page.context.close()


def test_c5_median_segments_only_bridge_adjacent_eligible_years(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC18: segments exist only between adjacent eligible years; gaps stay open."""
    page = open_page(chromium_browser)

    def patch_c5(route: Any) -> None:
        def mutate(body: dict[str, Any]) -> None:
            body["panels"]["c5"]["years"] = [
                {"year": "2001", "cohorts": 12, "median_pct": 30.0, "observations": []},
                {"year": "2002", "cohorts": 11, "median_pct": 40.0, "observations": []},
                {"year": "2003", "cohorts": 9, "median_pct": None, "observations": []},
                {"year": "2004", "cohorts": 12, "median_pct": 50.0, "observations": []},
            ]

        _mutated_summary(route, mutate)

    page.route("**/overview/data*", patch_c5)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    page.wait_for_function(
        "() => document.querySelector('svg.chart-overlay')"
        "?.getAttribute('data-segments') === '2001–2002'"
    )
    overlay = page.locator("svg.chart-overlay")
    assert overlay.get_attribute("data-segments") == "2001–2002"
    assert overlay.locator("line").count() == 1
    assert "Too few cohorts" in page.locator("#c5-table").inner_text()
    page.unroute("**/overview/data*")
    page.context.close()


def rows_unknown_last(rows: Any) -> bool:
    """The unknown-year row is rendered last, never inside the time axis."""
    years = [row.get_attribute("data-year") for row in rows.all()]
    return "~missing" not in years or years[-1] == "~missing"


def test_c5_renders_the_server_projected_frequency_distribution(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC13/AC14: C5 shows each year's cohort frequency distribution.

    The distribution is read from the server-projected plot coordinates of the
    year's ordered observation references, so no client rate is recalculated.
    Two synthetic years keep identical counts and medians while carrying
    different reference distributions; the rendered values must follow the
    references, not the summary statistics. The unknown-year row keeps its own
    presentation and distribution.
    """
    summary = _summary_payload(overview_server)
    rate = dict(zip(summary["plot_points"]["ref"], summary["plot_points"]["rate_pct"], strict=True))
    small = dict(zip(summary["plot_points"]["ref"], summary["plot_points"]["small"], strict=True))
    refs = list(summary["plot_points"]["ref"])
    assert len(refs) >= 4

    def expected_rates(ref_list: list[int]) -> list[str]:
        return [
            f"#{ref}: {rate[ref]:.2f}%" + (" · small cohort (n < 10)" if small[ref] else "")
            for ref in ref_list
        ]

    # While observations are pending each year disclosure carries the plotted
    # coordinates only; a closed year mounts no individual values.
    page = open_page(chromium_browser)
    held: list[Any] = []
    page.route("**/overview/observations*", _hold_routes(held))
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    for year in summary["panels"]["c5"]["years"]:
        row = (
            page.locator("#c5-table tbody tr")
            .filter(
                has=page.locator(
                    "th", has_text="Unknown year" if year["year"] == "~missing" else year["year"]
                )
            )
            .first
        )
        year_details = row.locator(".c5-year-details")
        assert year_details.locator(".c5-rate-values li").count() == 0
        year_details.locator(":scope > summary").click()
        note = year_details.locator(".c5-plot-note")
        # The native disclosure flips `open` before Svelte mounts this year's
        # pending content, so wait on the scoped note rather than on any
        # already-open neighbour's values.
        note.wait_for(state="visible")
        assert note.is_visible()
        assert "plotted cohort coordinates" in note.inner_text().lower()
        rendered = [
            item.strip() for item in year_details.locator(".c5-rate-values li").all_inner_texts()
        ]
        assert rendered == expected_rates(year["observations"]), (year, rendered)
    assert page.locator("#c5-table").inner_text().count("Unknown year") >= 1
    assert rows_unknown_last(page.locator("#c5-table tbody tr"))
    page.context.close()

    # Once observations are ready the same year disclosure carries the complete
    # R4/source detail instead, still only for the year the user opened.
    ready_page = open_page(chromium_browser)
    ready_page.goto(f"{overview_server}/overview", wait_until="load")
    wait_details(ready_page)
    observations = _observation_rows(overview_server)
    years = summary["panels"]["c5"]["years"]
    year_rows = ready_page.locator("#c5-table tbody tr")
    assert year_rows.count() == len(years)
    for index, year in enumerate(years):
        row = year_rows.nth(index)
        assert row.get_attribute("data-year") == year["year"]
        cells = row.locator(":scope > td")
        assert cells.nth(0).inner_text().strip() == str(year["cohorts"])
        if year["median_pct"] is None:
            assert cells.nth(1).inner_text().strip() == "Not available"
            if year["year"] != "~missing":
                assert cells.nth(2).inner_text().strip() == "Too few cohorts"
        else:
            assert cells.nth(1).inner_text().strip() == f"{year['median_pct']:.2f}%"
            assert cells.nth(2).inner_text().strip() == ""
    assert rows_unknown_last(year_rows)
    for year in years:
        row = (
            ready_page.locator("#c5-table tbody tr")
            .filter(
                has=ready_page.locator(
                    "th", has_text="Unknown year" if year["year"] == "~missing" else year["year"]
                )
            )
            .first
        )
        row.locator(".c5-year-details > summary").click()
        items = row.locator(".c5-rate-values li")
        items.first.wait_for()
        assert [int(item.get_attribute("data-ref")) for item in items.all()] == year[
            "observations"
        ], year
        for item, ref in zip(items.all(), year["observations"], strict=True):
            observation = observations[ref]
            text = item.inner_text()
            assert f"{observation['x']}/{observation['n']}" in text, (text, observation)
            assert f"{observation['rate_pct']:.2f}%" in text, (text, observation)
            assert f"{observation['wilson_lo_pct']:.2f}%" in text, (text, observation)
            assert f"{observation['wilson_hi_pct']:.2f}%" in text, (text, observation)
            assert (observation["source_type"] or "Source not reported") in text, (
                text,
                observation,
            )
            if observation["source_rate_pct"] is None:
                # A null projected pair is benign: either the source reported
                # exactly the count-derived rate (CT1002 reports 12.5 for 1/8)
                # or the comparison is unavailable. The view must omit the
                # comparison rather than claim the source rate is unreported.
                assert "Source rate" not in text, (ref, text)
                assert "Source-reported ADA frequency" not in text, (ref, text)
            else:
                assert (
                    "Source-reported ADA frequency: "
                    f"{observation['source_rate_pct']:.2f}% "
                    f"({_number_text(observation['discrepancy_pp'])} pp)"
                ) in text, (ref, text)
            anchor = item.locator("a")
            if observation["source_href"]:
                assert anchor.count() == 1
                assert anchor.get_attribute("href") == observation["source_href"]
                assert anchor.get_attribute("target") == "_blank"
                assert anchor.get_attribute("rel") == "noopener noreferrer"
                anchor_text = (anchor.text_content() or "").strip()
                assert anchor_text.startswith(observation["source_identifier"] or "Not reported"), (
                    anchor_text,
                    observation,
                )
                assert anchor_text.endswith("(opens in a new tab)"), (anchor_text, observation)
            else:
                assert anchor.count() == 0
    # The year Filter is operable by keyboard and commits exactly that year.
    filter_year = next(year for year in years if year["year"] != "~missing")
    button = (
        ready_page.locator("#c5-table tbody tr")
        .filter(has=ready_page.locator("th", has_text=filter_year["year"]))
        .first.locator(".chart-action")
    )
    button.focus()
    ready_page.keyboard.press("Enter")
    ready_page.wait_for_function(
        "(year) => new URLSearchParams(window.location.search).get('year') === year",
        arg=filter_year["year"],
    )
    assert ready_page.input_value("#filter-year") == filter_year["year"]
    ready_page.context.close()

    # Flagged control: a source-reported rate that differs from the counts must
    # carry the specified comparison label and values; the same fixture row is
    # unflagged in the accepted payload because its reported rate matches.
    flagged_ref = next(
        ref for ref, observation in observations.items() if observation["trial_id"] == "CT1002"
    )
    assert observations[flagged_ref]["source_rate_pct"] is None

    def flag_c5_source(body: dict[str, Any]) -> None:
        index = body["columns"]["source_index"].index(flagged_ref)
        body["columns"]["source_rate_pct"][index] = 16.0
        body["columns"]["discrepancy_pp"][index] = 3.5

    flagged_page = open_page(chromium_browser)
    flagged_page.route(
        "**/overview/observations*",
        _served_details_json(overview_server, "", flag_c5_source),
    )
    flagged_page.goto(f"{overview_server}/overview", wait_until="load")
    wait_details(flagged_page)
    flagged_year = next(year for year in years if flagged_ref in year["observations"])
    flagged_row = flagged_page.locator(f"#c5-table tbody tr[data-year='{flagged_year['year']}']")
    flagged_row.locator(".c5-year-details > summary").click()
    flagged_item = flagged_row.locator(f"li[data-ref='{flagged_ref}']")
    flagged_item.first.wait_for()
    flagged_text = flagged_item.inner_text()
    assert "Source-reported ADA frequency: 16.00% (3.50 pp)" in flagged_text, flagged_text
    assert "Source rate" not in flagged_text, flagged_text
    flagged_page.context.close()

    split = [refs[0], refs[1]]
    other = [refs[2], refs[3]]

    def patch_c5(route: Any) -> None:
        def mutate(body: dict[str, Any]) -> None:
            body["panels"]["c5"]["years"] = [
                {"year": "2001", "cohorts": 10, "median_pct": 30.0, "observations": split},
                {"year": "2002", "cohorts": 10, "median_pct": 30.0, "observations": other},
            ]

        _mutated_summary(route, mutate)

    mutated = open_page(chromium_browser)
    held_mutated: list[Any] = []
    mutated.route("**/overview/observations*", _hold_routes(held_mutated))
    mutated.route("**/overview/data*", patch_c5)
    mutated.goto(f"{overview_server}/overview", wait_until="load")
    # `wait_ready` opens the outer C5 data disclosure, mounting the year rows
    # exactly as a user reading the table would.
    wait_ready(mutated)
    rows = mutated.locator("#c5-table tbody tr")
    assert rows.count() == 2
    # While the details are held, each opened year must render the exact
    # ordered plotted coordinates for its own references, small-cohort notes
    # included. Equal counts and medians must not collapse the two synthetic
    # years into one distribution.
    for index, ref_list in enumerate((split, other)):
        row = rows.nth(index)
        assert row.locator("th").inner_text().strip() == ("2001" if index == 0 else "2002")
        assert row.locator("td").nth(0).inner_text().strip() == "10"
        assert row.locator("td").nth(1).inner_text().strip() == "30.00%"
        assert row.locator("td").nth(2).inner_text().strip() == ""
        year_details = row.locator(".c5-year-details")
        assert year_details.locator(".c5-rate-values li").count() == 0
        year_details.locator(":scope > summary").click()
        note = year_details.locator(".c5-plot-note")
        note.wait_for(state="visible")
        assert "plotted cohort coordinates" in note.inner_text().lower()
        rendered = [
            item.strip() for item in year_details.locator(".c5-rate-values li").all_inner_texts()
        ]
        assert rendered == expected_rates(ref_list), (index, rendered)
    assert expected_rates(split) != expected_rates(other)
    # Once the held details arrive the same year disclosures carry the ordered
    # observation references behind those coordinates.
    for route in held_mutated:
        route.continue_()
    mutated.wait_for_selector("#c5-year-2001-status:has-text('ready')")
    for index, ref_list in enumerate((split, other)):
        row = mutated.locator("#c5-table tbody tr").nth(index)
        row.locator(".c5-rate-values li").first.wait_for()
        items = row.locator(".c5-rate-values li")
        assert [int(item.get_attribute("data-ref")) for item in items.all()] == ref_list, index
        for item, ref in zip(items.all(), ref_list, strict=True):
            assert f"{rate[ref]:.2f}%" in item.inner_text(), (ref, item.inner_text())
    mutated.context.close()


def test_c5_opened_year_stays_open_and_focused_as_details_arrive(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC23: an opened year disclosure keeps focus and its open state when
    details arrive, while every other year stays closed."""
    summary = _summary_payload(overview_server)
    years = [year for year in summary["panels"]["c5"]["years"]]
    assert len(years) >= 2
    page = open_page(chromium_browser)
    held: list[Any] = []
    page.route("**/overview/observations*", _hold_routes(held))
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    year_details = page.locator("#c5-table .c5-year-details")
    assert year_details.count() == len(years)
    first = year_details.first
    first.locator(":scope > summary").focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("#c5-table .c5-year-details[open] .c5-rate-values")
    assert first.get_attribute("open") is not None
    assert page.evaluate(
        "() => document.activeElement === document.querySelector("
        "'#c5-table .c5-year-details > summary')"
    )
    assert page.locator("#c5-table .c5-year-details[open]").count() == 1
    for route in held:
        route.continue_()
    page.wait_for_selector("#c5-table .c5-year-details[open] .c5-rate-values a")
    assert first.get_attribute("open") is not None
    assert page.locator("#c5-table .c5-year-details[open]").count() == 1
    assert page.evaluate(
        "() => document.activeElement === document.querySelector("
        "'#c5-table .c5-year-details > summary')"
    )
    assert page.locator("#c5-table .c5-year-details .c5-plot-note").count() == 0
    page.context.close()


def _first_c3_facet_id(page: Any) -> str:
    """Return the first C3 facet disclosure element id on the accepted page."""
    return page.evaluate("() => document.querySelector(\"details[id^='c3-'][id$='-data']\").id")


def test_c3_disclosures_carry_scoped_status_and_shared_recovery(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC23: each C3 facet disclosure has scoped live status and recovery.

    A pending, failed or version-mismatched observation snapshot is reported
    inside the open facet disclosure with the shared Retry/Reload control, and
    the open disclosure with focus on its summary survives detail arrival.
    """
    page = open_page(chromium_browser)
    held: list[Any] = []
    page.route("**/overview/observations*", _hold_routes(held))
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#c2-chart[data-c2-state='ready']")
    page.wait_for_selector("#loading-observations")
    facet_id = _first_c3_facet_id(page)
    facet_key = facet_id[len("c3-") : -len("-data")]
    disclosure = page.locator(f"#{facet_id}")
    other_ids = page.evaluate(
        """(facetId) => [...document.querySelectorAll("details[id^='c3-'][id$='-data']")]
            .map((node) => node.id).filter((id) => id !== facetId)""",
        facet_id,
    )
    assert other_ids, "the fixture must render more than one C3 facet"
    disclosure.locator(":scope > summary").focus()
    page.keyboard.press("Enter")
    page.wait_for_selector(f"#{facet_id}[open] #c3-{facet_key}-status")
    assert "loading" in page.locator(f"#c3-{facet_key}-status").inner_text().lower()
    for other_id in other_ids:
        assert page.locator(f"#{other_id}").get_attribute("open") is None, other_id
    for route in held:
        route.continue_()
    page.wait_for_function(
        """(selector) => (document.querySelector(selector)?.textContent || '')
            .toLowerCase().includes('ready')""",
        arg=f"#c3-{facet_key}-status",
    )
    assert page.locator(f"#{facet_id}").get_attribute("open") is not None
    assert page.evaluate(
        """(selector) => document.activeElement
            === document.querySelector(selector + ' > summary')""",
        f"#{facet_id}",
    )
    page.context.close()

    # Failure inside the open facet disclosure, with the shared retry control
    # recovering in place while the disclosure stays open.
    failed = open_page(chromium_browser)
    failed.route("**/overview/observations*", lambda route: route.abort("failed"))
    failed.goto(f"{overview_server}/overview", wait_until="load")
    failed.wait_for_selector("#c2-chart[data-c2-state='ready']")
    failed.wait_for_selector("#observations-retry")
    failed.locator(f"#{facet_id} > summary").click()
    failed.wait_for_selector(f"#c3-{facet_key}-unavailable")
    assert failed.locator(f"#c3-{facet_key}-retry").is_visible()
    failed.unroute("**/overview/observations*")
    failed.locator(f"#c3-{facet_key}-retry").click()
    failed.wait_for_selector(f"#c3-table-{facet_key} .group-details")
    failed.wait_for_function(
        """(selector) => (document.querySelector(selector)?.textContent || '')
            .toLowerCase().includes('ready')""",
        arg=f"#c3-{facet_key}-status",
    )
    assert failed.locator(f"#{facet_id}").get_attribute("open") is not None
    failed.context.close()

    # Version mismatch stays inside the open facet disclosure and points at
    # the existing shared reload recovery.
    versioned = open_page(chromium_browser)
    versioned.route(
        "**/overview/observations*",
        _details_route(
            lambda body: body.__setitem__("dataset_version", body["dataset_version"] + "-x")
        ),
    )
    versioned.goto(f"{overview_server}/overview", wait_until="load")
    versioned.wait_for_selector("#c2-chart[data-c2-state='ready']")
    versioned.locator(f"#{facet_id} > summary").click()
    versioned.wait_for_selector(f"#c3-{facet_key}-updated")
    reload_link = versioned.locator(f"#c3-{facet_key}-reload")
    assert reload_link.is_visible()
    assert "reload" in reload_link.inner_text().lower()
    assert versioned.locator(f"#{facet_id}").get_attribute("open") is not None
    for other_id in other_ids:
        assert versioned.locator(f"#{other_id}").get_attribute("open") is None, other_id
    versioned.context.close()


def test_c5_year_disclosures_carry_scoped_status_and_shared_recovery(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC23/AC25: a C5 year disclosure reports loading, failure and version
    state in place, keeps its plotted values labelled while pending, and
    recovers through the shared Retry/Reload without losing its open state.
    """
    summary = _summary_payload(overview_server)
    year = str(summary["panels"]["c5"]["years"][0]["year"])
    page_id = f"c5-year-{year}"

    page = open_page(chromium_browser)
    held: list[Any] = []
    page.route("**/overview/observations*", _hold_routes(held))
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#c2-chart[data-c2-state='ready']")
    page.wait_for_selector("#loading-observations")
    open_chart_data(page, "c5-data")
    page.wait_for_selector(f"#{page_id}-details")
    details = page.locator(f"#{page_id}-details")
    details.locator(":scope > summary").focus()
    page.keyboard.press("Enter")
    page.wait_for_selector(f"#{page_id}-status")
    assert "loading" in page.locator(f"#{page_id}-status").inner_text().lower()
    # Pending plotted coordinates remain explicitly labelled as such.
    assert page.locator(f"#{page_id}-details .c5-plot-note").count() == 1
    assert details.get_attribute("open") is not None
    for route in held:
        route.continue_()
    page.wait_for_function(
        """(selector) => (document.querySelector(selector)?.textContent || '')
            .toLowerCase().includes('ready')""",
        arg=f"#{page_id}-status",
    )
    assert details.get_attribute("open") is not None
    assert page.evaluate(
        """(selector) => document.activeElement
            === document.querySelector(selector + ' > summary')""",
        f"#{page_id}-details",
    )
    assert page.locator(f"#{page_id}-details .c5-rate-values li").count() > 0
    page.context.close()

    # Failure: scoped alert and the shared retry, recovering in place.
    failed = open_page(chromium_browser)
    failed.route("**/overview/observations*", lambda route: route.abort("failed"))
    failed.goto(f"{overview_server}/overview", wait_until="load")
    failed.wait_for_selector("#c2-chart[data-c2-state='ready']")
    failed.wait_for_selector("#observations-retry")
    open_chart_data(failed, "c5-data")
    failed.wait_for_selector(f"#{page_id}-details")
    failed.locator(f".c5-year-details[data-year='{year}'] > summary").click()
    failed.wait_for_selector(f"#{page_id}-unavailable")
    assert failed.locator(f"#{page_id}-retry").is_visible()
    unavailable_note = failed.locator(
        f".c5-year-details[data-year='{year}'] .c5-plot-note"
    ).inner_text()
    assert "unavailable" in unavailable_note.lower(), unavailable_note
    assert "load" not in unavailable_note.lower(), unavailable_note
    assert failed.locator(f"#{page_id}-details .c5-rate-values li").count() > 0
    failed.unroute("**/overview/observations*")
    failed.locator(f"#{page_id}-retry").click()
    failed.wait_for_selector(f"#{page_id}-details .c5-rate-values a")
    failed.wait_for_function(
        """(selector) => (document.querySelector(selector)?.textContent || '')
            .toLowerCase().includes('ready')""",
        arg=f"#{page_id}-status",
    )
    assert failed.locator(f".c5-year-details[data-year='{year}']").get_attribute("open") is not None
    failed.context.close()

    # Version mismatch: scoped alert and a link to the shared reload recovery.
    versioned = open_page(chromium_browser)
    versioned.route(
        "**/overview/observations*",
        _details_route(
            lambda body: body.__setitem__("dataset_version", body["dataset_version"] + "-x")
        ),
    )
    versioned.goto(f"{overview_server}/overview", wait_until="load")
    versioned.wait_for_selector("#c2-chart[data-c2-state='ready']")
    open_chart_data(versioned, "c5-data")
    versioned.wait_for_selector(f"#{page_id}-details")
    versioned.locator(f".c5-year-details[data-year='{year}'] > summary").click()
    versioned.wait_for_selector(f"#{page_id}-updated")
    updated_note = versioned.locator(
        f".c5-year-details[data-year='{year}'] .c5-plot-note"
    ).inner_text()
    assert "version" in updated_note.lower(), updated_note
    assert "load" not in updated_note.lower(), updated_note
    assert versioned.locator(f"#{page_id}-details .c5-rate-values li").count() > 0
    reload_link = versioned.locator(f"#{page_id}-reload")
    assert reload_link.is_visible()
    assert "reload" in reload_link.inner_text().lower()
    versioned.context.close()


def test_c6_names_the_uncaptured_fields(chromium_browser: Any, overview_server: str) -> None:
    """AC13: C6 renders explicit, readable limitations for uncaptured fields."""
    page = open_page(chromium_browser)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    text = page.locator("#c6-limitations").inner_text().lower()
    for required in (
        "assay sensitivity",
        "tolerance",
        "cut-point",
        "drug concentrations",
        "patient-level persistence",
        "hla",
        "product quality",
    ):
        assert required in text, (required, text)
    page.context.close()


def _summary_payload(origin: str, search: str = "") -> dict[str, Any]:
    """Fetch the real summary JSON the page under test receives."""
    with urllib.request.urlopen(f"{origin}/overview/data{search}", timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def _c4_expected(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Build the exact SC/IV coordinate rows from the accepted summary."""
    rate = dict(zip(payload["plot_points"]["ref"], payload["plot_points"]["rate_pct"], strict=True))
    small = dict(zip(payload["plot_points"]["ref"], payload["plot_points"]["small"], strict=True))
    rows = []
    for arm, refs in (
        ("SC", payload["panels"]["c4"]["across_studies"]["sc"]),
        ("IV", payload["panels"]["c4"]["across_studies"]["iv"]),
    ):
        for ref in refs:
            rows.append({"arm": arm, "ref": ref, "rate": rate[ref], "small": small[ref]})
    return rows


def _contrast_selector(contrast: dict[str, Any]) -> str:
    """Address one contrast row by its full trial/INN/ADA-target tuple."""
    return (
        "#c4-contrasts-table tbody tr"
        f"[data-trial={json.dumps(contrast['trial_id'])}]"
        f"[data-inn={json.dumps(contrast['inn'])}]"
        f"[data-ada-target={json.dumps(contrast['ada_target'])}]"
    )


def assert_c4_contrast_groups(page: Any, contrasts: list[dict[str, Any]]) -> None:
    """Require every full tuple exactly once; a missing or merged group fails."""
    rows = page.locator("#c4-contrasts-table tbody tr")
    assert rows.count() == len(contrasts), (
        "contrast group missing or merged",
        rows.count(),
        len(contrasts),
    )
    for contrast in contrasts:
        selector = _contrast_selector(contrast)
        assert page.locator(selector).count() == 1, (
            "contrast group missing or merged",
            contrast["trial_id"],
            contrast["inn"],
            contrast["ada_target"],
        )


def _applied_difference_plot(page: Any) -> tuple[list[str], list[dict[str, Any]]]:
    """Read the categories and coordinates the ECharts instance actually kept."""
    page.wait_for_function(
        "() => document.querySelector('#c4-difference-chart')?.dataset.differenceCategories"
    )
    host = page.locator("#c4-difference-chart")
    categories = json.loads(host.get_attribute("data-difference-categories") or "[]")
    points = json.loads(host.get_attribute("data-difference-coordinates") or "[]")
    return categories, points


def assert_c4_difference_plot(
    categories: list[str], points: list[dict[str, Any]], contrasts: list[dict[str, Any]]
) -> None:
    """Require every group on its own applied category and point coordinate.

    Two groups that share a trial therefore need distinct categories, and a
    category list derived from the trial id (or from a colliding label) is
    rejected. The point list is the applied series data, so plotting the
    difference against the wrong key fails here too.
    """
    assert len(categories) == len(contrasts), ("category count", categories, len(contrasts))
    assert len(set(categories)) == len(categories), ("duplicate category", categories)
    assert len(points) == len(categories), ("point count", len(points), len(categories))
    assert [point["category"] for point in points] == categories, (points, categories)
    for index, contrast in enumerate(contrasts):
        point = points[index]
        label = f"{contrast['trial_id']} · {contrast['inn']} · {contrast['ada_target']}"
        assert point["label"] == label, ("point label", point, label)
        assert point["trial_id"] == contrast["trial_id"], (point, contrast)
        assert point["inn"] == contrast["inn"], (point, contrast)
        assert point["ada_target"] == contrast["ada_target"], (point, contrast)
        assert point["difference"] == contrast["difference_pp"], (point, contrast)


def _assert_arm_cell(cell: Any, observation: dict[str, Any], other_arm_ids: list[str]) -> None:
    """Require one contrast cell to carry that arm's own complete context."""
    text = cell.inner_text()
    assert observation["arm_id"] in text, (observation["arm_id"], text)
    assert f"{observation['x']}/{observation['n']}" in text, text
    assert f"{observation['rate_pct']:.2f}%" in text, text
    assert (
        f"95% Wilson {observation['wilson_lo_pct']:.2f}% – {observation['wilson_hi_pct']:.2f}%"
    ) in text, text
    if observation["small"]:
        assert "n < 10" in text, text
    source_rate = observation["source_rate_pct"]
    if source_rate is None:
        assert "Source rate: Not reported" in text, text
    else:
        assert f"Source rate: {source_rate:.2f}% (" in text, text
        assert f"{_number_text(observation['discrepancy_pp'])} pp" in text, text
    assert (observation["source_type"] or "Source not reported") in text, text
    assert (observation["source_identifier"] or "Not reported") in text, text
    anchors = cell.locator("a")
    if observation["source_href"]:
        assert anchors.count() == 1, (observation["source_href"], text)
        assert anchors.get_attribute("href") == observation["source_href"]
        assert anchors.get_attribute("target") == "_blank"
        assert "noopener" in (anchors.get_attribute("rel") or "")
    else:
        assert anchors.count() == 0, (observation["source_identifier"], text)
    for other in other_arm_ids:
        assert other not in text, (other, text)


def assert_c4_groups_and_plot(
    page: Any, contrasts: list[dict[str, Any]], observations: dict[int, dict[str, Any]]
) -> None:
    """Integrated table + applied-chart assertion for every contrast group."""
    assert_c4_contrast_groups(page, contrasts)
    for contrast in contrasts:
        row = page.locator(_contrast_selector(contrast))
        assert row.count() == 1, ("contrast group missing or merged", contrast)
        assert row.locator("th").inner_text().strip() == contrast["trial_id"]
        cells = row.locator("td")
        assert cells.nth(0).inner_text().strip() == contrast["inn"]
        assert cells.nth(1).inner_text().strip() == contrast["ada_target"]
        sc_cell = cells.nth(2)
        iv_cell = cells.nth(3)
        iv_ids = [observations[ref]["arm_id"] for ref in contrast["iv"]]
        sc_ids = [observations[ref]["arm_id"] for ref in contrast["sc"]]
        assert contrast["sc"], contrast
        assert contrast["iv"], contrast
        for ref in contrast["sc"]:
            _assert_arm_cell(sc_cell, observations[ref], iv_ids)
        for ref in contrast["iv"]:
            _assert_arm_cell(iv_cell, observations[ref], sc_ids)
    categories, points = _applied_difference_plot(page)
    assert_c4_difference_plot(categories, points, contrasts)


def assert_c4_rendered_series(series: list[dict[str, Any]], expected: list[dict[str, Any]]) -> None:
    """Require the rendered ECharts series to carry every exact route/small point."""
    by_series = {}
    for entry in series:
        by_series[(entry["name"], entry["symbol"])] = entry["data"]
    wanted = {}
    for row in expected:
        name = f"{row['arm']} across studies"
        symbol = "triangle" if row["small"] else "circle"
        wanted.setdefault((name, symbol), []).append(row["rate"])
    assert set(wanted) <= set(by_series), (by_series, wanted)
    for key, data in by_series.items():
        if data:
            assert key in wanted, (key, data)
    for key, rates in wanted.items():
        values = [value[0] for value in by_series[key]]
        assert sorted(values) == sorted(rates), (key, values, rates)


def _hold_routes(routes: list[Any]) -> Any:
    """Return a one-argument route handler that keeps the request pending."""

    def handler(route: Any) -> None:
        routes.append(route)

    return handler


def assert_c4_coordinate_mapping(
    coordinates: list[dict[str, Any]], expected: list[dict[str, Any]]
) -> None:
    """Require every plotted point under its own exact SC/IV route category.

    ``coordinates`` is the chart's declared series/category/rate inventory, not
    a re-derived payload, so exchanging the two route bins changes the declared
    category and fails here.
    """
    wanted = [
        {
            "series": f"{row['arm']} across studies",
            "category": f"{row['arm']} across studies",
            "rate": row["rate"],
            "ref": row["ref"],
            "small": row["small"],
            "symbol": "triangle" if row["small"] else "circle",
        }
        for row in expected
    ]
    assert len(coordinates) == len(wanted), (coordinates, wanted)
    for point, want in zip(
        sorted(coordinates, key=lambda p: (p.get("series"), p.get("ref"))),
        sorted(wanted, key=lambda p: (p["series"], p["ref"])),
        strict=True,
    ):
        for name in ("series", "category", "rate", "ref", "small", "symbol"):
            assert point.get(name) == want[name], (point, want)
        assert point["series"] == point["category"], point


def test_c4_chart_and_summary_table_map_routes_while_details_are_pending_and_failed(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC13/AC22: exact C4 route coordinates before observations resolve."""
    expected = _c4_expected(_summary_payload(overview_server))
    assert expected, "the controlled fixture must render C4 coordinates"
    sc_rates = [row["rate"] for row in expected if row["arm"] == "SC"]
    iv_rates = [row["rate"] for row in expected if row["arm"] == "IV"]
    # Asymmetric route rates: exchanging the SC and IV bins is observable.
    assert sc_rates != iv_rates, (sc_rates, iv_rates)

    for mode in ("held", "failed"):
        page = open_page(chromium_browser)
        held: list[Any] = []
        if mode == "held":
            page.route("**/overview/observations*", _hold_routes(held))
        else:
            page.route("**/overview/observations*", lambda route: route.abort("failed"))
        page.goto(f"{overview_server}/overview", wait_until="load")
        wait_ready(page)
        page.wait_for_selector("#loading-observations" if mode == "held" else "#observations-retry")
        # The observation-dependent table is absent; the semantic summary
        # equivalent is present without x/n, Wilson bounds or source anchors.
        assert page.locator("#c4-across-studies-table").count() == 0
        assert page.locator("#c4-across-studies-summary-table").count() == 1
        rendered = page.locator("#c4-across-studies-summary-table tbody tr").evaluate_all(
            """(rows) => rows.map((row) => ({
                arm: row.querySelector('th').textContent.trim(),
                ref: row.querySelectorAll('td')[0].textContent.trim(),
                rate: row.querySelectorAll('td')[1].textContent.trim(),
                small: row.querySelectorAll('td')[2].textContent.trim(),
                anchors: row.querySelectorAll('a').length,
            }))"""
        )
        assert rendered == [
            {
                "arm": row["arm"],
                "ref": str(row["ref"]),
                "rate": f"{row['rate']:.2f}%",
                "small": "n < 10" if row["small"] else "",
                "anchors": 0,
            }
            for row in expected
        ], rendered
        table_text = page.locator("#c4-across-studies-summary-table").inner_text()
        assert "x/n" not in table_text and "Wilson" not in table_text, table_text

        page.wait_for_function("() => document.querySelector('#c4-chart')?.dataset.coordinates")
        coordinates = json.loads(
            page.locator("#c4-chart").get_attribute("data-coordinates") or "[]"
        )
        assert_c4_coordinate_mapping(coordinates, expected)
        series = json.loads(page.locator("#c4-chart").get_attribute("data-series") or "[]")
        assert_c4_rendered_series(series, expected)
        # Negative controls through the same assertions: a swapped route
        # category or a discarded small symbol must fail.
        swapped = [dict(point) for point in coordinates]
        swapped[0]["category"] = "IV across studies"
        with pytest.raises(AssertionError):
            assert_c4_coordinate_mapping(swapped, expected)
        demoted = [dict(entry) for entry in series]
        demoted[0]["symbol"] = "circle" if demoted[0]["symbol"] == "triangle" else "triangle"
        with pytest.raises(AssertionError):
            assert_c4_rendered_series(demoted, expected)

        if mode == "held":
            for route in held:
                route.abort()
        page.context.close()


def test_c4_disclosures_are_independent_with_scoped_live_detail_status(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC23: C4 chart sides have separate native disclosures and scoped live
    detail status; focus and the closed neighbour survive detail arrival."""
    page = open_page(chromium_browser)
    held: list[Any] = []
    page.route("**/overview/observations*", _hold_routes(held))
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#c2-chart[data-c2-state='ready']")
    page.wait_for_selector("#loading-observations")
    across = page.locator("#c4-across-data")
    contrasts = page.locator("#c4-contrasts-data")
    assert across.get_attribute("open") is None
    assert contrasts.get_attribute("open") is None
    # The summaries name the two chart sides distinctly.
    assert "across-studies" in across.locator(":scope > summary").inner_text().lower()
    assert "within-trial" in contrasts.locator(":scope > summary").inner_text().lower()

    # Keyboard opens only the across-studies disclosure; the within-trial
    # neighbour stays closed and the scoped loading status appears inside.
    across.locator(":scope > summary").focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("#c4-across-status")
    assert "loading" in page.locator("#c4-across-status").inner_text().lower()
    assert contrasts.get_attribute("open") is None
    assert page.locator("#c4-contrasts-table").count() == 0
    assert page.locator("#c4-across-studies-summary-table").count() == 1
    assert page.locator("#c4-across-studies-summary-table a").count() == 0

    # Details arrive while focus sits on the summary: the disclosure stays
    # open and focused, the neighbour remains closed, and the scoped status
    # turns into the ready state without moving membership.
    observed = page.evaluate(
        "() => document.activeElement === document.querySelector('#c4-across-data > summary')"
    )
    assert observed is True
    for route in held:
        route.continue_()
    page.wait_for_selector("#c4-across-studies-table")
    page.wait_for_function(
        "() => (document.querySelector('#c4-across-status')?.textContent || '')"
        ".toLowerCase().includes('ready')"
    )
    assert across.get_attribute("open") is not None
    assert contrasts.get_attribute("open") is None
    assert (
        page.evaluate(
            "() => document.activeElement === document.querySelector('#c4-across-data > summary')"
        )
        is True
    )
    expected = _c4_expected(_summary_payload(overview_server))
    assert page.locator("#c4-across-studies-table tbody tr").count() == len(expected)
    page.context.close()


def test_c4_scoped_failure_recovery_version_and_no_contrast(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC23: open C4 disclosures carry their own failure, explicit recovery,
    version information and the unchanged no-contrast message."""
    expected = _c4_expected(_summary_payload(overview_server))
    page = open_page(chromium_browser)
    page.route("**/overview/observations*", lambda route: route.abort("failed"))
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#c2-chart[data-c2-state='ready']")
    page.wait_for_selector("#observations-retry")
    page.locator("#c4-across-data > summary").click()
    page.wait_for_selector("#c4-across-unavailable")
    assert page.locator("#c4-contrasts-data").get_attribute("open") is None
    assert page.locator("#c4-across-retry").is_visible()
    page.unroute("**/overview/observations*")
    page.locator("#c4-across-retry").click()
    page.wait_for_selector("#c4-across-studies-table")
    assert page.locator("#c4-across-studies-table tbody tr").count() == len(expected)
    assert page.locator("#c4-across-data").get_attribute("open") is not None
    page.context.close()

    # Version mismatch stays within the open disclosure and points at the
    # existing shared reload recovery.
    versioned = open_page(chromium_browser)
    versioned.route(
        "**/overview/observations*",
        _details_route(
            lambda body: body.__setitem__("dataset_version", body["dataset_version"] + "-x")
        ),
    )
    versioned.goto(f"{overview_server}/overview", wait_until="load")
    versioned.wait_for_selector("#c2-chart[data-c2-state='ready']")
    versioned.locator("#c4-contrasts-data > summary").click()
    versioned.wait_for_selector("#c4-contrast-updated")
    reload_link = versioned.locator("#c4-contrast-reload")
    assert reload_link.is_visible()
    assert "reload" in reload_link.inner_text().lower()
    assert versioned.locator("#c4-across-data").get_attribute("open") is None
    versioned.context.close()

    # The existing no-contrast message is preserved as a visible, scoped
    # explanation in place of the empty contrast axes; no disclosure
    # advertises contrast data that does not exist.
    def drop_contrasts(route: Any) -> None:
        def mutate(body: dict[str, Any]) -> None:
            body["panels"]["c4"]["contrasts"] = []
            body["panels"]["c4"]["matched_trials"] = 0
            body["panels"]["c4"]["matched_inns"] = 0
            body["panels"]["c4"]["excluded_conflicting_arms"] = 0

        _mutated_summary(route, mutate)

    no_contrast = open_page(chromium_browser)
    no_contrast.route("**/overview/data*", drop_contrasts)
    no_contrast.goto(f"{overview_server}/overview", wait_until="load")
    no_contrast.wait_for_selector("#c2-chart[data-c2-state='ready']")
    message = no_contrast.locator("#c4-no-contrasts")
    message.wait_for()
    assert message.is_visible()
    assert "no eligible within-trial contrasts" in message.inner_text().lower()
    assert no_contrast.locator("#c4-contrast-empty-title").is_visible()
    assert no_contrast.locator("#c4-contrasts-data").count() == 0
    assert no_contrast.locator("#c4-contrasts-table").count() == 0
    assert no_contrast.locator("#c4-difference-chart").count() == 0
    assert "0 matching trials" in no_contrast.locator("#c4-totals").inner_text()
    no_contrast.context.close()


def _serve_payload(page: Any, payload: dict[str, Any], mutate: Any) -> None:
    """Fulfil every summary request with one mutated copy of ``payload``."""

    def handler(route: Any) -> None:
        body = json.loads(json.dumps(payload))
        mutate(body)
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    page.route("**/overview/data*", handler)


def _summary_mutation(page: Any, mutate: Any) -> None:
    """Fulfil the summary with the real response body, then mutate it."""

    def handler(route: Any) -> None:
        _mutated_summary(route, mutate)

    page.route("**/overview/data*", handler)


def _ensure_open(page: Any, selector: str) -> None:
    """Open a native disclosure only when it is not already open."""
    node = page.locator(selector)
    if node.get_attribute("open") is None:
        node.locator(":scope > summary").click()


def _c4_axis_labels(page: Any, expected: list[str]) -> list[str]:
    """Read the applied category axis from the rendered SVG, not a data attribute.

    ECharts renders y-axis category labels as end-anchored SVG ``text`` nodes.
    Reading those nodes observes the axis the chart actually applied, so an
    extra empty route tick is visible even when it carries no plotted point.
    """
    page.wait_for_function(
        """({selector, expected}) => {
            const actual = [...document.querySelectorAll(selector)]
                .map((node) => node.textContent.trim());
            return actual.length === expected.length
                && actual.every((label, index) => label === expected[index]);
        }""",
        arg={"selector": '#c4-chart svg text[text-anchor="end"]', "expected": expected},
    )
    return page.locator('#c4-chart svg text[text-anchor="end"]').evaluate_all(
        "nodes => nodes.map((node) => node.textContent.trim())"
    )


def _wait_ready_view(page: Any) -> None:
    """Wait for the accepted summary and its observation snapshot."""
    page.wait_for_selector("#observations-table")


def _open_filter_form(page: Any) -> None:
    node = page.locator("#phone-filters")
    if node.count() and node.get_attribute("open") is None:
        page.locator("#phone-filters-summary").click()


def _apply_route(page: Any, route_value: str, *, expected_search: str | None = None) -> None:
    """Apply one route filter through the real form, as a user would."""
    _open_filter_form(page)
    page.select_option("#filter-route", route_value)
    page.click("#apply-overview-filters")
    search = expected_search or f"?route={route_value}"
    page.wait_for_function("(q) => window.location.search === q", arg=search)
    page.wait_for_selector("#c4-across-missing-route")
    _wait_ready_view(page)


def test_c4_route_filter_retains_one_route_and_explains_missing_contrast(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC28: an SC-only or IV-only filter removes the true pair by construction.

    Each case starts from the genuine pair, applies the exact filter through the
    form, then checks the applied axis, exact retained series and table
    membership, the visible contrast explanation, zero totals and the copy.
    """
    reasons: list[str] = []
    for route_filter, present_arm, missing_route, absent_arm in (
        ("Subcutaneous", "SC", "Intravenous", "IV"),
        ("Intravenous", "IV", "Subcutaneous", "SC"),
    ):
        page = open_page(chromium_browser)
        page.goto(f"{overview_server}/overview", wait_until="load")
        _wait_ready_view(page)
        # The true match exists before the filter: one SC/IV pair, one contrast.
        page.wait_for_selector("#c4-difference-chart")
        assert _c4_axis_labels(page, ["SC across studies", "IV across studies"]) == [
            "SC across studies",
            "IV across studies",
        ]
        assert page.locator("#c4-no-contrasts").count() == 0
        assert page.locator("#c4-contrast-empty").count() == 0
        assert page.locator("#c4-contrasts-data").count() == 1
        assert page.locator("#c4-contrasts-table").count() == 0

        _apply_route(page, route_filter)

        payload = _summary_payload(overview_server, f"?route={route_filter}")
        c4 = payload["panels"]["c4"]
        assert payload["state"] == "ready", payload["state"]
        assert c4["contrasts"] == [], c4["contrasts"]
        assert c4["matched_trials"] == 0 and c4["matched_inns"] == 0, c4
        assert c4["across_studies"][present_arm.lower()], c4["across_studies"]
        assert c4["across_studies"][absent_arm.lower()] == [], c4["across_studies"]
        expected = _c4_expected(payload)
        assert expected and all(row["arm"] == present_arm for row in expected)

        coordinates = json.loads(
            page.locator("#c4-chart").get_attribute("data-coordinates") or "[]"
        )
        assert_c4_coordinate_mapping(coordinates, expected)
        series = json.loads(page.locator("#c4-chart").get_attribute("data-series") or "[]")
        assert_c4_rendered_series(series, expected)
        # The applied axis carries only the retained route; no empty tick.
        assert _c4_axis_labels(page, [f"{present_arm} across studies"]) == [
            f"{present_arm} across studies"
        ]

        # Exact retained across-studies table membership, reached by opening
        # only the populated disclosure.
        _ensure_open(page, "#c4-across-data")
        page.wait_for_selector("#c4-across-studies-table")
        rendered_rows = page.locator("#c4-across-studies-table tbody tr").evaluate_all(
            """(rows) => rows.map((row) => ({
                arm: row.querySelector('th').textContent.trim(),
                cohort: row.querySelectorAll('td')[0].textContent.trim(),
            }))"""
        )
        observations = _observation_rows(overview_server, f"?route={route_filter}")
        assert [(row["arm"], row["cohort"]) for row in rendered_rows] == [
            (row["arm"], _observation_label(observations[row["ref"]])) for row in expected
        ]

        note = page.locator("#c4-across-missing-route")
        assert note.is_visible()
        assert missing_route in note.inner_text()
        totals = page.locator("#c4-totals").inner_text()
        assert "0 matching trials" in totals and "0 matching INNs" in totals, totals

        # The empty contrast axes and their data equivalent are replaced by a
        # visible, scoped explanation. Nothing advertises hidden contrast data.
        assert page.locator("#c4-difference-chart").count() == 0
        assert page.locator("#c4-contrasts-data").count() == 0
        assert page.locator("#c4-contrasts-table").count() == 0
        assert page.locator("#c4-contrast-empty-title").is_visible()
        message = page.locator("#c4-no-contrasts")
        assert message.is_visible()
        text = message.inner_text()
        assert "No eligible within-trial contrasts" in text
        assert route_filter in text
        assert "both SC and IV arms" in text
        lowered = text.lower()
        assert "reset" not in lowered and "clear" not in lowered and "guarantee" not in lowered
        reasons.append(text)
        page.context.close()

    assert reasons[0] != reasons[1], reasons


def test_c4_both_routes_without_eligible_pair_is_coherent(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC28: both routes exposed, no eligible pair, zero match totals."""
    search = "?ada_bin=20-30"
    payload = _summary_payload(overview_server, search)
    c4 = payload["panels"]["c4"]
    assert payload["state"] == "ready", payload["state"]
    assert c4["across_studies"]["sc"] and c4["across_studies"]["iv"], c4["across_studies"]
    assert c4["contrasts"] == [], c4["contrasts"]
    assert c4["matched_trials"] == 0 and c4["matched_inns"] == 0, c4
    expected = _c4_expected(payload)

    page = open_page(chromium_browser)
    page.goto(f"{overview_server}/overview{search}", wait_until="load")
    _wait_ready_view(page)
    assert _c4_axis_labels(page, ["SC across studies", "IV across studies"]) == [
        "SC across studies",
        "IV across studies",
    ]
    coordinates = json.loads(page.locator("#c4-chart").get_attribute("data-coordinates") or "[]")
    assert_c4_coordinate_mapping(coordinates, expected)
    series = json.loads(page.locator("#c4-chart").get_attribute("data-series") or "[]")
    assert_c4_rendered_series(series, expected)

    assert page.locator("#c4-across-missing-route").count() == 0
    assert page.locator("#c4-across-empty").count() == 0
    assert page.locator("#c4-difference-chart").count() == 0
    assert page.locator("#c4-contrasts-data").count() == 0
    totals = page.locator("#c4-totals").inner_text()
    assert "0 matching trials" in totals and "0 matching INNs" in totals, totals
    message = page.locator("#c4-no-contrasts")
    assert message.is_visible()
    text = message.inner_text()
    assert "same trial" in text and "distinct arms" in text
    lowered = text.lower()
    assert "reset" not in lowered and "clear" not in lowered and "guarantee" not in lowered
    page.context.close()


def test_c4_nonmatching_route_replaces_axes_with_exact_route_reason(
    chromium_browser: Any, overview_server: str, tmp_path: Path
) -> None:
    """AC28: a supported non-exact route exposes rows but no SC/IV C4 side."""
    rows = [dict(row) for row in _rows()]
    for row in rows:
        if row["IDC Row identifier"] == "CT1003_A1_001":
            row["Therapeutic Route of Administration"] = "Oral"
    with _scoped_dataset(tmp_path, rows):
        page = open_page(chromium_browser)
        page.goto(f"{overview_server}/overview?route=Oral", wait_until="load")
        _wait_ready_view(page)
        payload = _summary_payload(overview_server, "?route=Oral")
        c4 = payload["panels"]["c4"]
        assert payload["state"] == "ready", payload["state"]
        assert c4["across_studies"]["sc"] == [] and c4["across_studies"]["iv"] == [], c4
        assert c4["contrasts"] == [], c4["contrasts"]
        assert c4["matched_trials"] == 0 and c4["matched_inns"] == 0, c4
        # Other exposed results remain: this is not an empty overview.
        assert page.locator("#kpi-cohorts").inner_text().strip() == "1"
        assert page.locator("#observations-table tbody tr").count() == 1

        assert page.locator("#c4-chart").count() == 0
        assert page.locator("#c4-difference-chart").count() == 0
        assert page.locator("#c4-contrasts-data").count() == 0
        empty = page.locator("#c4-across-empty")
        assert empty.is_visible()
        assert "No eligible Subcutaneous or Intravenous cohorts" in empty.inner_text()
        message = page.locator("#c4-no-contrasts")
        assert message.is_visible()
        assert "exact Subcutaneous and Intravenous routes" in message.inner_text()
        totals = page.locator("#c4-totals").inner_text()
        assert "0 matching trials" in totals and "0 matching INNs" in totals, totals
        page.context.close()


def test_c4_neither_route_with_other_exposed_results_hides_empty_axes(
    chromium_browser: Any, overview_server: str, tmp_path: Path
) -> None:
    """AC28: no SC/IV arm anywhere hides both empty axes and explains why."""
    rows = [dict(row) for row in _rows()]
    for row in rows:
        row["Therapeutic Route of Administration"] = "Oral"
    with _scoped_dataset(tmp_path, rows):
        page = open_page(chromium_browser)
        page.goto(f"{overview_server}/overview", wait_until="load")
        _wait_ready_view(page)
        payload = _summary_payload(overview_server)
        c4 = payload["panels"]["c4"]
        assert payload["state"] == "ready", payload["state"]
        assert c4["across_studies"]["sc"] == [] and c4["across_studies"]["iv"] == [], c4
        assert c4["contrasts"] == [], c4["contrasts"]
        assert c4["matched_trials"] == 0 and c4["matched_inns"] == 0, c4
        assert int(page.locator("#kpi-cohorts").inner_text().strip()) > 0
        assert page.locator("#observations-table tbody tr").count() > 0

        assert page.locator("#c4-chart").count() == 0
        assert page.locator("#c4-difference-chart").count() == 0
        assert page.locator("#c4-contrasts-data").count() == 0
        empty = page.locator("#c4-across-empty")
        assert empty.is_visible()
        assert "No eligible Subcutaneous or Intravenous cohorts" in empty.inner_text()
        message = page.locator("#c4-no-contrasts")
        assert message.is_visible()
        assert "same trial" in message.inner_text()
        totals = page.locator("#c4-totals").inner_text()
        assert "0 matching trials" in totals and "0 matching INNs" in totals, totals
        page.context.close()


def test_c4_populated_summary_keeps_contrast_axes_when_observations_are_held_or_failed(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC28: pending or failed observations never become a scientific no-match."""
    for mode in ("held", "failed"):
        page = open_page(chromium_browser)
        held: list[Any] = []
        if mode == "held":
            page.route("**/overview/observations*", _hold_routes(held))
        else:
            page.route("**/overview/observations*", lambda route: route.abort())
        page.goto(f"{overview_server}/overview", wait_until="load")
        page.wait_for_selector("#c2-chart[data-c2-state='ready']")
        page.wait_for_selector("#c4-difference-chart")
        assert page.locator("#c4-no-contrasts").count() == 0, mode
        assert page.locator("#c4-contrast-empty").count() == 0, mode
        assert page.locator("#c4-contrasts-data").count() == 1, mode
        assert page.locator("#c4-across-missing-route").count() == 0, mode
        assert _c4_axis_labels(page, ["SC across studies", "IV across studies"]) == [
            "SC across studies",
            "IV across studies",
        ], mode
        if mode == "held":
            assert page.locator("#loading-observations").count() == 1
            for route in held:
                route.abort()
        else:
            page.wait_for_selector("#observations-unavailable")
        # The terminal detail state still does not fabricate a C4 no-match.
        assert page.locator("#c4-no-contrasts").count() == 0, mode
        assert page.locator("#c4-difference-chart").count() == 1, mode
        page.context.close()


def test_c4_true_match_keeps_contrast_axes_and_exact_group(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC28: the unchanged true match renders its contrast axes and group."""
    payload = _summary_payload(overview_server)
    c4 = payload["panels"]["c4"]
    assert c4["contrasts"], "the controlled fixture must keep a true pair"
    assert c4["matched_trials"] > 0 and c4["matched_inns"] > 0
    expected = _c4_expected(payload)

    page = open_page(chromium_browser)
    page.goto(f"{overview_server}/overview", wait_until="load")
    _wait_ready_view(page)
    page.wait_for_selector("#c4-difference-chart")
    assert _c4_axis_labels(page, ["SC across studies", "IV across studies"]) == [
        "SC across studies",
        "IV across studies",
    ]
    coordinates = json.loads(page.locator("#c4-chart").get_attribute("data-coordinates") or "[]")
    assert_c4_coordinate_mapping(coordinates, expected)
    series = json.loads(page.locator("#c4-chart").get_attribute("data-series") or "[]")
    assert_c4_rendered_series(series, expected)
    assert page.locator("#c4-contrast-empty").count() == 0
    assert page.locator("#c4-no-contrasts").count() == 0
    assert page.locator("#c4-across-missing-route").count() == 0
    totals = page.locator("#c4-totals").inner_text()
    assert f"{c4['matched_trials']} matching trials" in totals
    assert "0 matching trials" not in totals
    _ensure_open(page, "#c4-contrasts-data")
    page.wait_for_selector("#c4-contrasts-table")
    assert_c4_contrast_groups(page, c4["contrasts"])
    page.context.close()


def test_integrated_desktop_journeys_across_engines_and_themes(
    all_browsers: dict[str, Any], overview_server: str
) -> None:
    """AC29: disclosure, Apply, C4 empty state and history parity on desktop."""
    for engine_name, engine in all_browsers.items():
        for scheme in ("light", "dark"):
            page = open_page(engine, scheme=scheme)
            page.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
            _wait_ready_view(page)

            # Keyboard opens the populated native disclosure and keeps focus.
            summary = page.locator("#c4-contrasts-data > summary")
            summary.focus()
            page.keyboard.press("Enter")
            page.wait_for_selector("#c4-contrasts-table")
            assert page.locator("#c4-contrasts-table tbody tr").count() == 1, (
                engine_name,
                scheme,
            )
            assert (
                page.evaluate(
                    "() => document.activeElement === "
                    "document.querySelector('#c4-contrasts-data > summary')"
                )
                is True
            ), (engine_name, scheme)

            # Real Apply through the form keeps the accepted chip group focused.
            page.select_option("#filter-route", "Intravenous")
            page.click("#apply-overview-filters")
            page.wait_for_function(
                "() => window.location.search === '?route=Intravenous&baseline=1'"
            )
            page.wait_for_selector("#c4-across-missing-route")
            _wait_ready_view(page)
            assert page.evaluate("() => document.activeElement.id") == (
                "overview-active-filters"
            ), (engine_name, scheme)
            assert page.locator("#c4-no-contrasts").is_visible(), (engine_name, scheme)
            assert page.locator("#c4-contrast-empty-title").is_visible(), (engine_name, scheme)
            assert page.locator("#c4-difference-chart").count() == 0, (engine_name, scheme)
            assert page.locator("#c4-contrasts-data").count() == 0, (engine_name, scheme)
            assert _c4_axis_labels(page, ["IV across studies"]) == ["IV across studies"], (
                engine_name,
                scheme,
            )
            assert "0 matching trials" in page.locator("#c4-totals").inner_text()

            report = layout_offenders(page)
            assert report["offenders"] == [], (engine_name, scheme, report["offenders"])
            assert report["intrinsic"] == [], (engine_name, scheme, report["intrinsic"])

            # Back restores the genuine pair and its axes from history.
            page.go_back()
            page.wait_for_function("() => window.location.search === '?baseline=1'")
            page.wait_for_selector("#c4-difference-chart")
            _wait_ready_view(page)
            assert _c4_axis_labels(page, ["SC across studies", "IV across studies"]) == [
                "SC across studies",
                "IV across studies",
            ], (
                engine_name,
                scheme,
            )
            assert page.locator("#c4-no-contrasts").count() == 0, (engine_name, scheme)
            page.context.close()


def test_integrated_phone_journeys_across_profiles_and_themes(
    playwright_instance: Any,
    chromium_browser: Any,
    webkit_browser: Any,
    overview_server: str,
) -> None:
    """AC29: closed filters, dirty close, Apply, C4 reason and touch targets."""
    for name, engine in (("chromium", chromium_browser), ("webkit", webkit_browser)):
        for scheme in ("light", "dark"):
            page = phone_page(playwright_instance, engine, name, scheme=scheme)
            page.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
            _wait_ready_view(page)
            filters = page.locator("#phone-filters")
            assert filters.get_attribute("open") is None, (name, scheme)
            chips = page.locator("#filter-chips li").count()
            assert page.locator("#phone-filters-summary").inner_text().strip() == (
                f"Filters ({chips} active)"
            ), (name, scheme)

            # Tap opens the form; an edit without Apply plus a close attempt
            # keeps the form and hint visible and leaves the chips unchanged.
            page.locator("#phone-filters-summary").tap()
            assert filters.get_attribute("open") is not None, (name, scheme)
            page.select_option("#filter-route", "Intravenous")
            page.wait_for_function(
                "() => document.querySelector('#filters-pending-change')"
                "?.textContent.trim() === 'Changes not applied'"
            )
            page.locator("#phone-filters-summary").tap()
            page.wait_for_function("() => document.querySelector('#phone-filters')?.open === true")
            assert page.locator("#phone-filters-summary").inner_text().strip() == (
                f"Filters ({chips} active)"
            ), (name, scheme)

            page.click("#apply-overview-filters")
            page.wait_for_function(
                "() => window.location.search === '?route=Intravenous&baseline=1'"
            )
            page.wait_for_selector("#c4-across-missing-route")
            _wait_ready_view(page)
            page.wait_for_function("() => document.activeElement?.id === 'overview-active-filters'")
            page.wait_for_function(
                "(n) => document.querySelectorAll('#filter-chips li').length === n",
                arg=chips + 1,
            )
            assert page.locator("#phone-filters-summary").inner_text().strip() == (
                f"Filters ({chips + 1} active)"
            ), (name, scheme)

            # Touch the C4 section link: the visible empty contrast explanation
            # arrives without opening any disclosure.
            page.locator("#overview-sections a[href='#panel-c4']").tap()
            page.wait_for_function("() => document.activeElement.id === 'panel-c4-title'")
            assert page.locator("#c4-contrast-empty-title").is_visible(), (name, scheme)
            assert page.locator("#c4-no-contrasts").is_visible(), (name, scheme)
            assert page.locator("#c4-difference-chart").count() == 0, (name, scheme)
            assert page.locator("#c4-contrasts-data").count() == 0, (name, scheme)
            assert _c4_axis_labels(page, ["IV across studies"]) == ["IV across studies"], (
                name,
                scheme,
            )

            report = layout_offenders(page)
            assert report["offenders"] == [], (name, scheme, report["offenders"])
            assert report["intrinsic"] == [], (name, scheme, report["intrinsic"])
            assert_phone_state(page, {"filters": PHONE_FILTER_FORM})
            page.context.close()


def test_c4_exposed_empty_view_explains_both_routes(
    playwright_instance: Any, chromium_browser: Any, overview_server: str
) -> None:
    """AC28: a valid exposed-empty C4 view names both absent routes and reasons.

    Reproduces the real controlled fixture at the measured 390 CSS px Pixel 7
    Chromium profile and reaches C4 through its real section link, not a
    prefilled fragment, so the panel a user lands on is what is asserted.
    """
    page = phone_page(playwright_instance, chromium_browser, "chromium")
    page.goto(f"{overview_server}/overview?route=Intravenous&year=2002", wait_until="load")
    page.wait_for_selector("#overview-empty")
    page.locator("#overview-sections a[href='#panel-c4']").tap()
    page.wait_for_function("() => document.activeElement?.id === 'panel-c4-title'")

    across = page.locator("#c4-across-empty")
    assert across.is_visible()
    assert across.inner_text().strip() == (
        "No eligible Subcutaneous or Intravenous cohorts match the current filters."
    )
    totals = page.locator("#c4-totals").inner_text()
    assert "0 matching trials" in totals
    assert "0 matching INNs" in totals
    assert "0 excluded conflicting arms" in totals

    assert page.locator("#c4-contrast-empty-title").is_visible()
    message = page.locator("#c4-no-contrasts")
    assert message.is_visible()
    reason = message.inner_text().strip()
    assert reason.startswith("No eligible within-trial contrasts.")
    assert "only permits Intravenous" in reason
    assert "both SC and IV arms" in reason
    assert "reset" not in reason.lower() and "clear" not in reason.lower()

    # No empty axes or plot hosts, and accepted emptiness never claims that a
    # filter change will produce a pair.
    assert page.locator("#c4-chart").count() == 0
    assert page.locator("#c4-difference-chart").count() == 0
    assert page.locator("#c4-across-data").count() == 0
    assert page.locator("#c4-contrasts-data").count() == 0

    # The keyboard/touch filter form and Reset path stay usable in this state.
    assert_phone_state(page, {"c4-recovery": ("#apply-overview-filters", "#reset-overview")})
    page.context.close()


def _assert_pager_rows(page: Any, refs: list[int]) -> None:
    """Require the exact ordered exposed membership for one pager page."""
    rows = page.locator("#observations-table tbody tr")
    assert rows.count() == len(refs), (refs, rows.count())
    for row, ref in zip(rows.all(), refs, strict=True):
        assert row.get_attribute("data-ref") == str(ref), ref
        assert row.locator("th").inner_text().strip() == _controlled_key(ref)


def _assert_pager_step(
    page: Any,
    refs: list[int],
    announcement: str,
    *,
    engine_name: str,
    scheme: str,
    expected_url: str,
    history_length: int,
    api_count: int,
    requests: Sequence[str],
) -> None:
    """Assert one pager destination: rows, range, focus and unchanged history.

    The focus announcement is the focused status itself; it must stay below
    the sticky section row and inside the viewport, so a keyboard or touch
    user is never left on an obscured target.
    """
    page.wait_for_function(
        "(text) => document.querySelector('#observations-page-status')?.textContent === text",
        arg=announcement,
    )
    _assert_pager_rows(page, refs)
    status = page.locator("#observations-page-status")
    assert status.inner_text().strip() == announcement, (engine_name, scheme)
    focus = page.evaluate(
        """() => {
            const status = document.getElementById('observations-page-status');
            const nav = document.getElementById('overview-sections');
            const s = status.getBoundingClientRect();
            const n = nav.getBoundingClientRect();
            return {
                active: document.activeElement?.id || '',
                top: s.top,
                bottom: s.bottom,
                navBottom: n.bottom,
                viewport: window.innerHeight,
            };
        }"""
    )
    assert focus["active"] == "observations-page-status", (engine_name, scheme, focus)
    assert focus["top"] >= focus["navBottom"] - 1, (engine_name, scheme, focus)
    assert focus["bottom"] <= focus["viewport"] + 1, (engine_name, scheme, focus)
    assert page.url == expected_url, (engine_name, scheme, page.url, expected_url)
    assert page.evaluate("() => history.length") == history_length, (engine_name, scheme)
    assert len(_api_urls(requests)) == api_count, (engine_name, scheme, _api_urls(requests))


def test_pager_membership_focus_and_history_parity_desktop(
    all_browsers: dict[str, Any], overview_server: str
) -> None:
    """AC29: the 51-ref pager keeps exact rows and focus in every engine."""
    for engine_name, engine in all_browsers.items():
        for scheme in ("light", "dark"):
            page = open_page(engine, scheme=scheme)
            _install_fifty_one_routes(page, overview_server)
            requests: list[str] = []
            page.on("request", lambda request, sink=requests: sink.append(request.url))
            page.goto(f"{overview_server}/overview", wait_until="load")
            page.wait_for_selector("#observations-pager")
            expected_url = page.url
            history_length = page.evaluate("() => history.length")
            page.wait_for_function(
                "() => document.querySelector('#observations-page-status')"
                "?.textContent === 'Showing cohorts 1–25 of 51. Page 1 of 3.'"
            )
            _assert_pager_rows(page, FIFTY_ONE_REFS[:25])
            api_count = len(_api_urls(requests))

            page.locator("#observations-next").focus()
            page.keyboard.press("Enter")
            _assert_pager_step(
                page,
                FIFTY_ONE_REFS[25:50],
                "Showing cohorts 26–50 of 51. Page 2 of 3.",
                engine_name=engine_name,
                scheme=scheme,
                expected_url=expected_url,
                history_length=history_length,
                api_count=api_count,
                requests=requests,
            )

            page.locator("#observations-next").focus()
            page.keyboard.press("Enter")
            _assert_pager_step(
                page,
                FIFTY_ONE_REFS[50:],
                "Showing cohorts 51–51 of 51. Page 3 of 3.",
                engine_name=engine_name,
                scheme=scheme,
                expected_url=expected_url,
                history_length=history_length,
                api_count=api_count,
                requests=requests,
            )
            assert page.locator("#observations-next").is_disabled(), (engine_name, scheme)

            page.locator("#observations-prev").focus()
            page.keyboard.press("Enter")
            _assert_pager_step(
                page,
                FIFTY_ONE_REFS[25:50],
                "Showing cohorts 26–50 of 51. Page 2 of 3.",
                engine_name=engine_name,
                scheme=scheme,
                expected_url=expected_url,
                history_length=history_length,
                api_count=api_count,
                requests=requests,
            )

            page.locator("#observations-prev").click()
            _assert_pager_step(
                page,
                FIFTY_ONE_REFS[:25],
                "Showing cohorts 1–25 of 51. Page 1 of 3.",
                engine_name=engine_name,
                scheme=scheme,
                expected_url=expected_url,
                history_length=history_length,
                api_count=api_count,
                requests=requests,
            )
            assert page.locator("#observations-prev").is_disabled(), (engine_name, scheme)
            report = layout_offenders(page)
            assert report["offenders"] == [], (engine_name, scheme, report["offenders"])
            assert report["intrinsic"] == [], (engine_name, scheme, report["intrinsic"])
            page.context.close()


def test_pager_membership_focus_and_history_parity_phone(
    playwright_instance: Any,
    chromium_browser: Any,
    webkit_browser: Any,
    overview_server: str,
) -> None:
    """AC29: the 51-ref pager keeps exact rows, focus and targets on phones."""
    for name, engine in (("chromium", chromium_browser), ("webkit", webkit_browser)):
        for scheme in ("light", "dark"):
            page = phone_page(playwright_instance, engine, name, scheme=scheme)
            _install_fifty_one_routes(page, overview_server)
            requests: list[str] = []
            page.on("request", lambda request, sink=requests: sink.append(request.url))
            page.goto(f"{overview_server}/overview", wait_until="load")
            page.wait_for_selector("#observations-pager")
            expected_url = page.url
            history_length = page.evaluate("() => history.length")
            page.wait_for_function(
                "() => document.querySelector('#observations-page-status')"
                "?.textContent === 'Showing cohorts 1–25 of 51. Page 1 of 3.'"
            )
            _assert_pager_rows(page, FIFTY_ONE_REFS[:25])
            api_count = len(_api_urls(requests))

            page.locator("#observations-next").tap()
            _assert_pager_step(
                page,
                FIFTY_ONE_REFS[25:50],
                "Showing cohorts 26–50 of 51. Page 2 of 3.",
                engine_name=name,
                scheme=scheme,
                expected_url=expected_url,
                history_length=history_length,
                api_count=api_count,
                requests=requests,
            )
            for selector in ("#observations-prev", "#observations-next"):
                report = _control_probe(page, selector)
                assert report["count"] == 1, (name, scheme, selector, report)
                assert not report["undersized"] and not report["occluded"], (
                    name,
                    scheme,
                    selector,
                    report,
                )

            page.locator("#observations-next").tap()
            _assert_pager_step(
                page,
                FIFTY_ONE_REFS[50:],
                "Showing cohorts 51–51 of 51. Page 3 of 3.",
                engine_name=name,
                scheme=scheme,
                expected_url=expected_url,
                history_length=history_length,
                api_count=api_count,
                requests=requests,
            )
            assert page.locator("#observations-next").is_disabled(), (name, scheme)

            page.locator("#observations-prev").tap()
            _assert_pager_step(
                page,
                FIFTY_ONE_REFS[25:50],
                "Showing cohorts 26–50 of 51. Page 2 of 3.",
                engine_name=name,
                scheme=scheme,
                expected_url=expected_url,
                history_length=history_length,
                api_count=api_count,
                requests=requests,
            )

            page.locator("#observations-prev").tap()
            _assert_pager_step(
                page,
                FIFTY_ONE_REFS[:25],
                "Showing cohorts 1–25 of 51. Page 1 of 3.",
                engine_name=name,
                scheme=scheme,
                expected_url=expected_url,
                history_length=history_length,
                api_count=api_count,
                requests=requests,
            )
            assert page.locator("#observations-prev").is_disabled(), (name, scheme)
            report = layout_offenders(page)
            assert report["offenders"] == [], (name, scheme, report["offenders"])
            assert report["intrinsic"] == [], (name, scheme, report["intrinsic"])
            page.context.close()


def _observation_payload(origin: str, search: str = "") -> dict[str, Any]:
    """Fetch the raw observation snapshot served for a query."""
    summary = _summary_payload(origin, search)
    with urllib.request.urlopen(origin + summary["observations_url"], timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def _payload_rows(payload: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """Decode observation columns into rows keyed by source index."""
    rows = {}
    for index in range(payload["rows"]):
        row: dict[str, Any] = {}
        for name, column in payload["columns"].items():
            cell = column[index]
            if name in payload["dictionaries"] and cell is not None:
                row[name] = payload["dictionaries"][name][cell]
            else:
                row[name] = cell
        rows[row["source_index"]] = row
    return rows


def _set_payload_text(payload: dict[str, Any], ref: int, field: str, value: str) -> None:
    """Replace one textual observation cell, keeping the dictionary coherent."""
    index = payload["columns"]["source_index"].index(ref)
    dictionary = payload["dictionaries"][field]
    if value not in dictionary:
        dictionary.append(value)
    payload["columns"][field][index] = dictionary.index(value)


def _observation_rows(origin: str, search: str = "") -> dict[int, dict[str, Any]]:
    """Decode the real observation payload into rows keyed by source index."""
    return _payload_rows(_observation_payload(origin, search))


def _observation_label(observation: dict[str, Any]) -> str:
    """Render one observation's membership label exactly like the table row."""
    return " · ".join(
        part
        for part in (
            observation["trial_id"],
            observation["arm_id"],
            observation["ada_target"],
        )
        if part
    )


def _expected_table_labels(origin: str, search: str = "") -> list[str]:
    """Independent cohort membership for a query, derived from the wire only.

    The expected labels come from the summary coordinates and the observation
    dictionary payload, never from the rendered dashboard, so a substitution
    that keeps the same row count still changes the expectation.
    """
    summary = _summary_payload(origin, search)
    observations = _observation_rows(origin, search)
    return [_observation_label(observations[ref]) for ref in summary["plot_points"]["ref"]]


def assert_table_membership(page: Any, origin: str, search: str) -> None:
    """Require the exposed table keys to equal the independent fixture membership."""
    expected = _expected_table_labels(origin, search)
    summary = _summary_payload(origin, search)
    page.wait_for_selector("#observations-table")
    page.wait_for_function(
        "(wanted) => document.querySelector('#kpi-cohorts')?.textContent.trim()"
        " === wanted.cohorts"
        " && document.querySelectorAll('#observations-table tbody th').length"
        " === wanted.rows",
        arg={"cohorts": str(summary["panels"]["c1"]["cohorts"]), "rows": len(expected)},
    )
    rendered = [
        text.strip() for text in page.locator("#observations-table tbody th").all_inner_texts()
    ]
    assert rendered == expected, (
        f"table membership mismatch: {rendered!r} != {expected!r} ({search})"
    )


def _number_text(value: float) -> str:
    """Mirror the view's integer-or-two-decimal number formatting."""
    return str(int(value)) if float(value).is_integer() else f"{value:.2f}"


def _expected_c3_rates(summary: dict[str, Any]) -> dict[str, dict[str, list[dict[str, Any]]]]:
    rate = dict(zip(summary["plot_points"]["ref"], summary["plot_points"]["rate_pct"], strict=True))
    small = dict(zip(summary["plot_points"]["ref"], summary["plot_points"]["small"], strict=True))
    return {
        facet["key"]: {
            group["value"]: [
                {"ref": ref, "rate": rate[ref], "small": small[ref]}
                for ref in group["observations"]
            ]
            for group in facet["groups"]
        }
        for facet in summary["panels"]["c3"]["facets"]
    }


def test_c3_first_response_rates_and_c4_ready_detail_context(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC13/AC14/AC22: C3 rates exist before details; C4 keeps small/Wilson."""
    summary = _summary_payload(overview_server)
    expected = _expected_c3_rates(summary)
    assert expected and any(points for facet in expected.values() for points in facet.values())

    for mode in ("held", "failed"):
        page = open_page(chromium_browser)
        held: list[Any] = []
        if mode == "held":
            page.route("**/overview/observations*", _hold_routes(held))
        else:
            page.route("**/overview/observations*", lambda route: route.abort("failed"))
        page.goto(f"{overview_server}/overview", wait_until="load")
        wait_ready(page)
        page.wait_for_selector("#loading-observations" if mode == "held" else "#observations-retry")
        assert page.locator("#observations-table").count() == 0
        for facet, groups in expected.items():
            rendered = page.locator(f"#c3-table-{facet} tbody tr").evaluate_all(
                """(rows) => rows.map((row) => ({
                    group: row.querySelector('th').textContent.trim(),
                    rates: [...row.querySelectorAll('.c3-rate-values li')].map(
                        (item) => item.textContent.trim()),
                }))"""
            )
            # Completeness: every server group is rendered exactly once, so a
            # missing table group cannot pass because only existing rows are
            # inspected.
            assert len(rendered) == len(groups), (facet, rendered, list(groups))
            rendered_refs = [
                int(item.split(":")[0].lstrip("#")) for row in rendered for item in row["rates"]
            ]
            expected_refs = [point["ref"] for points in groups.values() for point in points]
            assert sorted(rendered_refs) == sorted(expected_refs), (facet, rendered_refs)
            for row in rendered:
                wanted = groups[row["group"]]
                assert row["rates"] == [
                    f"#{point['ref']}: {point['rate']:.2f}%"
                    + (" · small cohort (n < 10)" if point["small"] else "")
                    for point in wanted
                ], (facet, row)
            points = json.loads(
                page.locator(f"#c3-chart-{facet}").get_attribute("data-points") or "[]"
            )
            assert len(points) == sum(len(entries) for entries in groups.values())
            summary_points = {
                ref: (rate, small)
                for ref, rate, small in zip(
                    summary["plot_points"]["ref"],
                    summary["plot_points"]["rate_pct"],
                    summary["plot_points"]["small"],
                    strict=True,
                )
            }
            for point in points:
                rate, small = summary_points[point["ref"]]
                assert point["rate"] == rate, point
                assert point["small"] is small, point
                assert point["symbol"] == ("triangle" if small else "circle"), point
            series = json.loads(
                page.locator(f"#c3-chart-{facet}").get_attribute("data-series") or "[]"
            )
            rendered_series = {(entry["name"], entry["symbol"]): entry["data"] for entry in series}
            assert set(rendered_series) == {
                ("Cohort", "circle"),
                ("Small cohort (n < 10)", "triangle"),
            }, rendered_series
            rendered_rates = {
                "Cohort": sorted(value[0] for value in rendered_series[("Cohort", "circle")]),
                "Small cohort (n < 10)": sorted(
                    value[0] for value in rendered_series[("Small cohort (n < 10)", "triangle")]
                ),
            }
            assert rendered_rates == {
                "Cohort": sorted(point["rate"] for point in points if not point["small"]),
                "Small cohort (n < 10)": sorted(
                    point["rate"] for point in points if point["small"]
                ),
            }, rendered_rates
        if mode == "held":
            for route in held:
                route.abort()
        page.context.close()

    # Ready C4 rows keep the small mark and add Wilson bounds and the source-rate
    # comparison that only the observation snapshot can supply.
    observations = _observation_rows(overview_server)
    page = open_page(chromium_browser)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_details(page)
    expected_rows = []
    for arm, refs in (
        ("SC", summary["panels"]["c4"]["across_studies"]["sc"]),
        ("IV", summary["panels"]["c4"]["across_studies"]["iv"]),
    ):
        for ref in refs:
            observation = observations[ref]
            expected_rows.append(
                {
                    "arm": arm,
                    "cohort": " · ".join(
                        part
                        for part in (
                            observation["trial_id"],
                            observation["arm_id"],
                            observation["ada_target"],
                        )
                        if part
                    ),
                    "xn": f"{observation['x']}/{observation['n']}",
                    "rate": f"{observation['rate_pct']:.2f}%",
                    "wilson": (
                        f"{observation['wilson_lo_pct']:.2f}% – {observation['wilson_hi_pct']:.2f}%"
                    ),
                    "source_rate": (
                        "Not reported"
                        if observation["source_rate_pct"] is None
                        else f"{observation['source_rate_pct']:.2f}% "
                        f"({_number_text(observation['discrepancy_pp'])} pp)"
                    ),
                    "small": "n < 10" if observation["small"] else "",
                }
            )
    rendered_rows = page.locator("#c4-across-studies-table tbody tr").evaluate_all(
        """(rows) => rows.map((row) => ({
            arm: row.querySelector('th').textContent.trim(),
            cells: [...row.querySelectorAll('td')].map((cell) => cell.textContent.trim()),
        }))"""
    )
    assert len(rendered_rows) == len(expected_rows), rendered_rows
    for rendered, wanted in zip(rendered_rows, expected_rows, strict=True):
        assert rendered["arm"] == wanted["arm"]
        assert rendered["cells"][0] == wanted["cohort"], rendered
        assert rendered["cells"][1] == wanted["xn"], rendered
        assert rendered["cells"][2] == wanted["rate"], rendered
        assert rendered["cells"][3] == wanted["wilson"], rendered
        assert rendered["cells"][4] == wanted["source_rate"], rendered
        assert rendered["cells"][5] == wanted["small"], rendered
    # Every expected contrast group is rendered by trial/INN/target, and each
    # arm carries its complete x/n, rate, Wilson interval and source-rate
    # comparison. Missing contrast rows are a failure, not a silent skip.
    contrasts = summary["panels"]["c4"]["contrasts"]
    assert page.locator("#c4-contrasts-table tbody tr").count() == len(contrasts)
    for contrast in contrasts:
        row = page.locator(_contrast_selector(contrast))
        assert row.count() == 1, (contrast["trial_id"], contrast["inn"], contrast["ada_target"])
        cells = [text.strip() for text in row.locator("td").all_inner_texts()]
        assert cells[0] == contrast["inn"], cells
        assert cells[1] == contrast["ada_target"], cells
        for cell_index, refs in ((2, contrast["sc"]), (3, contrast["iv"])):
            rendered_arms = [
                " ".join(text.split())
                for text in row.locator("td").nth(cell_index).locator("div").all_inner_texts()
            ]
            wanted_arms = []
            for ref in refs:
                observation = observations[ref]
                cue = " (opens in a new tab)" if observation["source_href"] else ""
                source_rate = (
                    "Not reported"
                    if observation["source_rate_pct"] is None
                    else f"{observation['source_rate_pct']:.2f}% "
                    f"({_number_text(observation['discrepancy_pp'])} pp)"
                )
                wanted_arms.append(
                    f"{observation['arm_id']} · {observation['x']}/{observation['n']} · "
                    f"{observation['rate_pct']:.2f}% · "
                    f"95% Wilson {observation['wilson_lo_pct']:.2f}% – "
                    f"{observation['wilson_hi_pct']:.2f}%"
                    + (" · n < 10" if observation["small"] else "")
                    + f" · Source rate: {source_rate} · "
                    f"{observation['source_type'] or 'Source not reported'}: "
                    f"{observation['source_identifier'] or 'Not reported'}{cue}"
                )
            assert rendered_arms == wanted_arms, (contrast["trial_id"], rendered_arms)
        assert cells[4] == f"{contrast['sc_median_pct']:.2f}%"
        assert cells[5] == f"{contrast['iv_median_pct']:.2f}%"
        assert cells[6] == _number_text(contrast["difference_pp"])
        # The median and difference are point estimates with no interval.
        assert "–" not in cells[4] and "–" not in cells[5] and "–" not in cells[6], cells

    # Flagged control: a source-reported rate that differs from the counts must
    # appear in the rendered contrast arm, not be silently omitted.
    flagged_ref = contrasts[0]["sc"][0]
    flagged_observation = observations[flagged_ref]

    def flag_source(body: dict[str, Any]) -> None:
        index = body["columns"]["source_index"].index(flagged_ref)
        body["columns"]["source_rate_pct"][index] = 41.5
        body["columns"]["discrepancy_pp"][index] = 3.25

    flagged_page = open_page(chromium_browser)
    flagged_page.route(
        "**/overview/observations*",
        _served_details_json(overview_server, "", flag_source),
    )
    flagged_page.goto(f"{overview_server}/overview", wait_until="load")
    wait_details(flagged_page)
    flagged_row = flagged_page.locator(_contrast_selector(contrasts[0]))
    sc_cell = " ".join(flagged_row.locator("td").nth(2).locator("div").first.inner_text().split())
    assert "Source rate: 41.50% (3.25 pp)" in sc_cell, sc_cell
    assert flagged_observation["source_rate_pct"] is None  # the baseline is unflagged
    flagged_page.context.close()
    # C3 ready rows mark small cohorts and expose the flagged source-rate
    # comparison for every observation, flagged or not.
    small_refs = [
        ref
        for ref, flag in zip(
            summary["plot_points"]["ref"], summary["plot_points"]["small"], strict=True
        )
        if flag
    ]
    if small_refs:
        marks = page.locator("#panel-c3 li", has_text="small cohort (n < 10)").count()
        assert marks >= len(small_refs), marks
    c3_groups = [
        (facet["key"], group)
        for facet in summary["panels"]["c3"]["facets"]
        for group in facet["groups"]
    ]
    detail_items = page.locator("#panel-c3 .group-details li").evaluate_all(
        """(items) => items.map((item) => ({
            ref: Number(item.getAttribute('data-ref')),
            text: item.textContent.replace(/\\s+/g, ' ').trim(),
        }))"""
    )
    assert len(detail_items) == sum(len(group["observations"]) for _, group in c3_groups), (
        len(detail_items),
        c3_groups,
    )
    flagged_states = set()
    seen = 0
    for facet_key, group in c3_groups:
        row = page.locator(f"#c3-table-{facet_key} tbody tr").filter(
            has=page.locator("th", has_text=group["label"])
        )
        rendered_refs = row.locator(".group-details li").evaluate_all(
            "(items) => items.map((item) => Number(item.getAttribute('data-ref')))"
        )
        assert rendered_refs == group["observations"], (facet_key, group["label"])
        for ref in group["observations"]:
            observation = observations[ref]
            source_rate = (
                "Not reported"
                if observation["source_rate_pct"] is None
                else f"{observation['source_rate_pct']:.2f}% "
                f"({_number_text(observation['discrepancy_pp'])} pp)"
            )
            flagged_states.add(observation["source_rate_pct"] is None)
            cue = "(opens in a new tab)" if observation["source_href"] else ""
            label = " · ".join(
                str(observation[name])
                for name in ("trial_id", "arm_id", "ada_target")
                if observation[name]
            )
            expected_text = (
                f"{label}: {observation['x']}/{observation['n']} "
                f"({observation['rate_pct']:.2f}%, 95% Wilson "
                f"{observation['wilson_lo_pct']:.2f}% – {observation['wilson_hi_pct']:.2f}%)"
                + (" · small cohort (n < 10)" if observation["small"] else "")
                + f" · Source rate: {source_rate} · "
                f"{observation['source_type'] or 'Source not reported'}: "
                f"{observation['source_identifier'] or 'Not reported'}{cue}"
            )
            assert detail_items[seen]["ref"] == ref, detail_items[seen]
            assert detail_items[seen]["text"] == expected_text, detail_items[seen]
            seen += 1
    assert seen == len(detail_items)
    assert flagged_states, "the C3 detail must expose the source-rate field"
    page.context.close()

    # Asymmetric mutation: a single small flag and a distinctive rate on the
    # first response must both appear in the semantic C3 list.
    def mutate(body: dict[str, Any]) -> None:
        body["plot_points"]["small"][0] = True
        body["plot_points"]["rate_pct"][0] = 12.34

    page = open_page(chromium_browser)
    page.route("**/overview/data*", lambda route: _mutated_summary(route, mutate))
    page.route("**/overview/observations*", _hold_routes([]))
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    page.wait_for_selector("#loading-observations")
    ref = summary["plot_points"]["ref"][0]
    entry = page.locator(f"#panel-c3 li[data-ref='{ref}']")
    assert entry.count() >= 1
    assert entry.first.inner_text().strip() == f"#{ref}: 12.34% · small cohort (n < 10)"
    page.context.close()


# ---------------------------------------------------------------------------
# Methods, navigation and no-script shell
# ---------------------------------------------------------------------------


def test_c3_source_rate_context_covers_flagged_and_unflagged_rows(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC13/AC14: the ready C3 detail shows flagged source rates and nulls."""
    summary = _summary_payload(overview_server)
    refs = [
        ref
        for facet in summary["panels"]["c3"]["facets"]
        for group in facet["groups"]
        for ref in group["observations"]
    ]
    raw, _first_x, _first_n = _details_text(overview_server)
    payload = json.loads(raw)
    flagged_ref = refs[0]
    flagged_index = payload["columns"]["source_index"].index(flagged_ref)
    rate = payload["columns"]["rate_pct"][flagged_index]
    payload["columns"]["source_rate_pct"][flagged_index] = rate
    payload["columns"]["discrepancy_pp"][flagged_index] = 0
    unflagged_ref = next(
        ref
        for ref in refs
        if payload["columns"]["source_rate_pct"][payload["columns"]["source_index"].index(ref)]
        is None
    )
    body = json.dumps(payload)

    page = open_page(chromium_browser)
    page.route(
        "**/overview/observations*",
        lambda route: route.fulfill(status=200, content_type="application/json", body=body),
    )
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_details(page)
    expand_disclosures(page)
    flagged = page.locator(f"#panel-c3 li[data-ref='{flagged_ref}']").first.text_content() or ""
    flagged = " ".join(flagged.split())
    assert f" · Source rate: {rate:.2f}% (0 pp) · " in flagged, flagged
    unflagged = page.locator(f"#panel-c3 li[data-ref='{unflagged_ref}']").first.text_content() or ""
    unflagged = " ".join(unflagged.split())
    assert " · Source rate: Not reported · " in unflagged, unflagged
    page.context.close()

    # A source rate without its paired discrepancy fails closed instead of
    # showing a misleading partial comparison; the summary stays visible.
    payload["columns"]["discrepancy_pp"][flagged_index] = None
    page = open_page(chromium_browser)
    page.route(
        "**/overview/observations*",
        lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(payload)
        ),
    )
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#observations-retry")
    assert page.locator("#observations-table").count() == 0
    assert page.locator("#kpi-cohorts").count() == 1
    page.context.close()


def test_methods_and_navigation_work_on_every_desktop_engine(
    all_browsers: dict[str, Any], overview_server: str
) -> None:
    """AC13/AC20: Methods is reachable from Overview and Cohorts on three engines."""
    for name, engine in all_browsers.items():
        page = open_page(engine)
        page.goto(f"{overview_server}/overview", wait_until="load")
        current = page.locator('#primary-navigation a[aria-current="page"]')
        assert current.inner_text().strip() == "Overview", name
        page.click('#primary-navigation a[href="/about/methods"]')
        page.wait_for_selector("#methods-title")
        assert page.locator('#primary-navigation a[aria-current="page"]').inner_text().strip() == (
            "Methods"
        )
        assert page.locator("section#methods-selection").is_visible()
        assert page.locator("#bibliography li").count() == 9
        page.reload(wait_until="load")
        assert page.locator("#bibliography li").count() == 9
        page.click('#primary-navigation a[href="/cohorts"]')
        page.wait_for_selector("#cohorts")
        assert page.locator('#primary-navigation a[aria-current="page"]').inner_text().strip() == (
            "Cohorts"
        )
        assert page.locator("#cohorts tbody tr").count() >= 1
        context = page.context
        context.close()


def test_no_script_shell_makes_no_dashboard_requests(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC15/AC20: without JS only the notice and operable links appear; no data request."""
    page = open_page(chromium_browser, javascript=False)
    urls = collectors(page)["requests"]
    page.goto(f"{overview_server}/overview?route=Subcutaneous", wait_until="load")
    page.wait_for_selector("#no-script-notice")
    assert page.locator("#no-script-notice").is_visible()
    assert "requires JavaScript" in page.locator("#no-script-notice").inner_text()
    assert page.locator("#cohort-table-link").get_attribute("href") == "/cohorts"
    assert page.locator("#dataset-download-link").get_attribute("href") == (
        "https://codeload.github.com/Immunogenicity-Database-Collaborative/IDC-DB/zip/f5a381206c37585b1fd2f120d9b188c86360534a"
    )
    # The shell's own CSS and fonts are same-origin; no A/C data route is requested.
    assert not [url for url in urls if "/overview/data" in url or "/overview/observations" in url]
    assert not [url for url in urls if "/assets/overview/" in url and url.endswith(".js")]
    assert external_requests(urls, overview_server) == []
    page.context.close()


def test_no_script_notice_carries_no_jinja_dashboard(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC15: no server-rendered dashboard table or KPI leaks into the no-JS shell."""
    page = open_page(chromium_browser, javascript=False)
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#no-script-notice")
    assert page.locator("#kpi-cohorts").count() == 0
    assert page.locator("#overview-content").count() == 0
    assert page.locator("#overview-dashboard table").count() == 0
    page.context.close()


# ---------------------------------------------------------------------------
# Responsive phone profiles
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_phone_profile_has_no_clipping_and_forty_four_pixel_controls(
    playwright_instance: Any,
    request: pytest.FixtureRequest,
    overview_server: str,
    profile: str,
    scheme: str,
) -> None:
    """AC14: 390 CSS px iPhone/Android, both themes, 44 px controls, no clipping."""
    engine = request.getfixturevalue(
        "chromium_browser" if profile == "chromium" else "webkit_browser"
    )
    page = phone_page(playwright_instance, engine, profile, scheme)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    wait_details(page)
    exact_initial_rows = _expected_table_labels(overview_server, "")
    assert [
        text.strip() for text in page.locator("#observations-table tbody th").all_inner_texts()
    ] == (exact_initial_rows), exact_initial_rows
    assert len(exact_initial_rows) == 6, exact_initial_rows
    expand_disclosures(page)

    report = layout_offenders(page)
    assert report["viewport"] == 390
    assert report["meta"] == "width=device-width, initial-scale=1"
    assert report["document"] <= report["viewport"], report["offenders"]
    assert report["offenders"] == []
    assert report["intrinsic"] == []

    boxes = control_boxes(page, PHONE_CONTROLS)
    assert "#apply-overview-filters" in boxes
    for selector, box in boxes.items():
        assert box["width"] >= 44 and box["height"] >= 44, f"{selector}: {box}"
    # Every applicable control, including every table source link and the
    # disclosure summaries themselves, must expose a real 44 x 44 hit area.
    assert page.locator("#observations-table a").count() >= 1
    assert page.locator("#c4-across-studies-table a").count() >= 1
    assert page.locator("#panel-c3 table a").count() >= 1
    small = undersized_controls(page, PHONE_HIT_AREAS)
    assert small == [], small
    # A bounding box alone is not enough: the control must actually be the hit
    # target at its center and inset edges, not an overlapping element.
    offenders = hit_test_offenders(page, PHONE_HIT_AREAS)
    assert offenders == [], offenders

    # The year Filter inside the C5 table is a real touch target; both
    # directions commit the canonical year query.
    open_chart_data(page, "c5-data")
    page.wait_for_selector("#c5-table")

    def touch_year_filter() -> None:
        open_chart_data(page, "c5-data")
        page.wait_for_selector("#c5-table .chart-action")
        # Actionability/hit-target proof instead of a fixed delay: the control
        # itself must own its inset and centre points before the touch lands.
        offenders = hit_test_offenders(page, ["#c5-table .chart-action"])
        assert offenders == [], offenders
        touch_edge_activate(page, "#c5-table .chart-action")

    touch_year_filter()
    page.wait_for_function("() => location.search.includes('year=')")
    page.wait_for_selector("#observations-table")
    expand_disclosures(page)
    touch_year_filter()
    page.wait_for_function("() => !location.search.includes('year=')")
    page.wait_for_selector("#observations-table")
    expand_disclosures(page)

    # Table semantics and associations survive the phone layout.
    for table_id in ("#observations-table", "#panel-c3 table", "#c4-across-studies-table"):
        table = page.locator(table_id).first
        assert table.count() == 1 and table.get_attribute("id") is not None, table_id
        assert table.locator("caption").count() == 1, table_id
        header_count = table.locator("thead th").count()
        assert header_count >= 1, table_id
        body_rows = table.locator("tbody tr")
        for index in range(body_rows.count()):
            assert body_rows.nth(index).locator('th[scope="row"]').count() == 1, table_id

    # Disclosures are keyboard reachable on the phone profile too.
    page.evaluate(
        "() => document.querySelectorAll('details.why, details.group-details')"
        ".forEach((node) => { node.open = false; })"
    )
    first_summary = page.locator(".why summary").first
    first_summary.focus()
    assert page.evaluate("() => document.activeElement === document.querySelector('.why summary')")
    page.keyboard.press("Enter")
    assert page.locator("details.why").first.get_attribute("open") is not None
    group_summary = page.locator(".group-details > summary").first
    group_summary.focus()
    assert page.evaluate(
        "() => document.activeElement === document.querySelector('.group-details > summary')"
    )
    page.keyboard.press("Enter")
    assert page.locator("details.group-details").first.get_attribute("open") is not None
    expand_disclosures(page)

    # A phone action with a real filter chip.
    page.select_option("#filter-route", "Subcutaneous")
    page.click("#apply-overview-filters")
    page.wait_for_selector("#filter-chips button")
    page.wait_for_function(
        "() => document.querySelectorAll('#observations-table tbody tr').length === 4"
    )
    expand_disclosures(page)
    assert_phone_state(
        page,
        {
            "shell": PHONE_SHELL,
            "filters": PHONE_FILTER_FORM,
            "reset": PHONE_RESETS,
            "chips": ("#filter-chips button",),
        },
    )
    chip = page.locator("#filter-chips button").first.bounding_box()
    assert chip is not None and chip["width"] >= 44 and chip["height"] >= 44
    assert undersized_controls(page, PHONE_HIT_AREAS) == []
    assert layout_offenders(page)["intrinsic"] == []

    # A real toggle, scale change and Reset, activated by touch or keyboard.
    toggle = "#c2-table .chart-action"
    touch_edge_activate(page, toggle)
    page.wait_for_function("() => location.search.includes('ada_bin=')")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 2")
    page.wait_for_selector("#observations-table")
    expand_disclosures(page)
    touch_edge_activate(page, toggle)
    page.wait_for_function("() => !location.search.includes('ada_bin=')")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 1")
    page.wait_for_selector("#observations-table")
    expand_disclosures(page)
    page.wait_for_selector("#observations-table")
    expand_disclosures(page)
    page.select_option("#filter-scale", "log")
    focus_and_activate(page, "#apply-overview-filters")
    page.wait_for_function("() => location.search.includes('scale=log')")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 1")
    page.wait_for_function(
        "() => document.querySelectorAll('#observations-table tbody tr').length === 4"
    )
    exact_filtered_rows = _expected_table_labels(overview_server, "?route=Subcutaneous&scale=log")
    assert page.evaluate("() => location.pathname + location.search") == (
        "/overview?route=Subcutaneous&scale=log"
    )
    assert [
        text.strip() for text in page.locator("#observations-table tbody th").all_inner_texts()
    ] == (exact_filtered_rows), exact_filtered_rows
    focus_and_activate(page, "#reset-overview")
    page.wait_for_function("() => location.search === ''")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 0")

    # Phone Back/Forward repeats AC13: URL-backed history restores the exact
    # canonical query and the exact fixture cohort identities, not just counts.
    page.go_back()
    page.wait_for_function("() => location.search.includes('scale=log')")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 1")
    assert page.evaluate("() => location.pathname + location.search") == (
        "/overview?route=Subcutaneous&scale=log"
    )
    page.wait_for_function(
        "() => document.querySelectorAll('#observations-table tbody tr').length === 4"
    )
    assert page.locator("#observations-table tbody th").all_inner_texts() == exact_filtered_rows
    assert_phone_state(page, {"shell": PHONE_SHELL, "filters": PHONE_FILTER_FORM})
    page.go_forward()
    page.wait_for_function("() => location.search === ''")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 0")
    assert page.evaluate("() => location.pathname + location.search") == "/overview"
    page.wait_for_function(
        "() => document.querySelectorAll('#observations-table tbody tr').length === 6"
    )
    assert page.locator("#observations-table tbody th").all_inner_texts() == exact_initial_rows

    # Detail-failure and summary-failure recovery: the Retry control is really
    # activated (touch and keyboard) and recovers, not merely sized.
    detail_failure = page.context.new_page()
    detail_failure.route("**/overview/observations*", lambda route: route.abort("failed"))
    detail_failure.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(detail_failure)
    detail_failure.wait_for_selector("#observations-retry")
    expand_disclosures(detail_failure)
    assert_phone_state(
        detail_failure,
        {
            "shell": PHONE_SHELL,
            "filters": PHONE_FILTER_FORM,
            "chart actions": PHONE_CHART_ACTIONS,
            "disclosures": PHONE_DISCLOSURES,
            "recovery": ("#observations-retry",) + PHONE_RESETS,
        },
    )
    assert keyboard_focus_ring_visible(detail_failure, "#observations-retry")
    detail_failure.unroute("**/overview/observations*")
    touch_edge_activate(detail_failure, "#observations-retry")
    wait_details(detail_failure)
    assert detail_failure.locator("#observations-table tbody tr").count() == 6
    detail_failure.close()

    summary_failure = page.context.new_page()
    summary_failure.route("**/overview/data*", lambda route: route.abort("failed"))
    summary_failure.goto(f"{overview_server}/overview", wait_until="load")
    summary_failure.wait_for_selector("#overview-unavailable")
    assert_phone_state(
        summary_failure,
        {
            "shell": PHONE_SHELL,
            "recovery": (
                "#summary-retry",
                "#unavailable-cohort-link",
                "#unavailable-download-link",
            ),
        },
    )
    assert keyboard_focus_ring_visible(summary_failure, "#summary-retry")
    assert summary_failure.locator("#unavailable-cohort-link").get_attribute("href") == "/cohorts"
    summary_failure.unroute("**/overview/data*")
    focus_and_activate(summary_failure, "#summary-retry")
    wait_ready(summary_failure)
    assert summary_failure.locator("#kpi-trials").inner_text().strip() == "5"
    summary_failure.close()

    # Baseline-enabled ready state: the separate naive table and every
    # applicable control are present, sized and usable at 390 CSS px.
    baseline_page = page.context.new_page()
    baseline_page.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
    wait_ready(baseline_page)
    wait_details(baseline_page)
    baseline_page.wait_for_selector("#baseline-table")
    assert baseline_page.locator("#baseline-table tbody tr").count() == 2
    expand_disclosures(baseline_page)
    assert_phone_state(
        baseline_page,
        {
            "shell": PHONE_SHELL,
            "filters": PHONE_FILTER_FORM,
            "chart actions": PHONE_CHART_ACTIONS,
            "disclosures": PHONE_DISCLOSURES + PHONE_DETAIL_DISCLOSURES,
            "sources": PHONE_SOURCE_LINKS,
            "chips": ("#filter-chips button",),
            "reset": PHONE_RESETS,
        },
    )
    assert keyboard_focus_ring_visible(baseline_page, "#apply-overview-filters")
    assert keyboard_focus_ring_visible(baseline_page, ".why summary")
    baseline_page.evaluate(
        "() => document.querySelectorAll('details.why').forEach((node) => { node.open = false; })"
    )
    touch_edge_activate(baseline_page, ".why summary")
    assert baseline_page.locator("details.why").first.get_attribute("open") is not None
    for table_id in ("#baseline-table", "#observations-table"):
        table = baseline_page.locator(table_id)
        assert table.locator("caption").count() == 1, table_id
        assert table.locator('tbody th[scope="row"]').count() >= 1, table_id
    baseline_page.close()

    # Valid empty/no-match state with the separate naive baseline: controls are
    # present, sized and associated, and the layout still does not overflow.
    empty_page = page.context.new_page()
    empty_page.goto(
        f"{overview_server}/overview?ada_bin=10-20&baseline=1&hide_small=1",
        wait_until="load",
    )
    empty_page.wait_for_selector("#overview-empty")
    empty_page.wait_for_selector("#baseline-data-empty", state="attached")
    open_chart_data(empty_page, "baseline-data-empty")
    empty_page.wait_for_selector("#baseline-table-empty", state="attached")
    assert empty_page.locator("#baseline-table-empty tbody tr").count() == 2
    assert empty_page.locator("#c6-table-empty").count() == 1
    assert_phone_state(
        empty_page,
        {
            "shell": PHONE_SHELL,
            "filters": PHONE_FILTER_FORM,
            "chips": ("#filter-chips button",),
            "sources": ("#baseline-table-empty a",),
            "recovery": ("#empty-reset", "#reset-overview"),
        },
    )
    assert keyboard_focus_ring_visible(empty_page, "#empty-reset")
    for table_id in ("#baseline-table-empty", "#c6-table-empty"):
        table = empty_page.locator(table_id)
        assert table.locator("caption").count() == 1, table_id
        assert table.locator('tbody th[scope="row"]').count() >= 1, table_id
    focus_and_activate(empty_page, "#empty-reset")
    wait_ready(empty_page)
    assert empty_page.locator("#kpi-trials").inner_text().strip() == "5"
    empty_page.close()

    # Summary loading state: the controlled request is held open, the loading
    # status and shell controls stay visible, and the page does not overflow.
    loading_page = page.context.new_page()
    held: list[Any] = []
    loading_page.route("**/overview/data*", lambda route: held.append(route))
    loading_page.goto(f"{overview_server}/overview", wait_until="load")
    loading_page.wait_for_selector("#loading-overview")
    assert loading_page.locator("#loading-overview").is_visible()
    assert loading_page.locator("#primary-navigation a").count() == 5
    assert_phone_state(loading_page, {"shell": PHONE_SHELL})
    assert keyboard_focus_ring_visible(loading_page, '#primary-navigation a[href="/cohorts"]')
    assert held, "the held summary request was never issued"
    for route in held:
        route.abort()
    loading_page.close()

    # Held-open *detail* loading: the summary is accepted, so the whole filter
    # shell stays usable while the observation request is pending.
    detail_loading = page.context.new_page()
    held_details: list[Any] = []
    detail_loading.route("**/overview/observations*", lambda route: held_details.append(route))
    detail_loading.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(detail_loading)
    detail_loading.wait_for_selector("#loading-observations")
    assert detail_loading.locator("#loading-observations").is_visible()
    assert_phone_state(
        detail_loading,
        {
            "shell": PHONE_SHELL,
            "filters": PHONE_FILTER_FORM,
            "chart actions": PHONE_CHART_ACTIONS,
            "disclosures": PHONE_DISCLOSURES,
            "reset": PHONE_RESETS,
        },
    )
    assert keyboard_focus_ring_visible(detail_loading, "#apply-overview-filters")
    detail_loading.select_option("#filter-route", "Intravenous")
    focus_and_activate(detail_loading, "#apply-overview-filters")
    detail_loading.wait_for_function("() => location.search.includes('route=Intravenous')")
    detail_loading.wait_for_function(
        "() => document.querySelectorAll('#filter-chips li').length === 1"
    )
    # The controls that become visible only after the filter commits while the
    # detail request is still held must pass the same state probe.
    assert_phone_state(
        detail_loading,
        {
            "shell": PHONE_SHELL,
            "filters": PHONE_FILTER_FORM,
            "chart actions": PHONE_CHART_ACTIONS,
            "disclosures": PHONE_DISCLOSURES,
            "chips": ("#filter-chips button",),
            "reset": PHONE_RESETS,
        },
    )
    assert layout_offenders(detail_loading)["intrinsic"] == []
    assert held_details, "the held detail request was never issued"
    for route in held_details:
        route.abort()
    detail_loading.close()

    # No-script shell on the same 390 CSS px profile: the notice and both
    # fallback links exist, expose real targets and stay inside the viewport.
    nojs_options = dict(playwright_instance.devices[PHONE_DEVICES[profile]])
    nojs_options.pop("default_browser_type", None)
    nojs_options["viewport"] = dict(PHONE_VIEWPORT)
    nojs_options["color_scheme"] = scheme
    nojs_options["java_script_enabled"] = False
    nojs_context = engine.new_context(**nojs_options)
    nojs = nojs_context.new_page()
    nojs.goto(f"{overview_server}/overview?route=Subcutaneous", wait_until="load")
    nojs.wait_for_selector("#no-script-notice")
    assert_phone_state(
        nojs,
        {
            "shell": PHONE_SHELL,
            "fallback": ("#cohort-table-link", "#dataset-download-link"),
        },
    )
    assert keyboard_focus_ring_visible(nojs, "#cohort-table-link")
    assert keyboard_focus_ring_visible(nojs, "#dataset-download-link")
    touch_edge_activate(nojs, "#cohort-table-link")
    nojs.wait_for_url(f"{overview_server}/cohorts")
    assert nojs.locator("#cohorts tbody tr").count() >= 1
    nojs_context.close()
    page.context.close()


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
def test_phone_hit_probe_rejects_an_unusable_or_occluded_control(
    playwright_instance: Any,
    request: pytest.FixtureRequest,
    overview_server: str,
    profile: str,
) -> None:
    """AC14 negative control: a shrunken or covered control fails the same probe."""
    engine = request.getfixturevalue(
        "chromium_browser" if profile == "chromium" else "webkit_browser"
    )
    page = phone_page(playwright_instance, engine, profile, "light")
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    wait_details(page)
    assert undersized_controls(page, ["#apply-overview-filters"]) == []
    assert hit_test_offenders(page, ["#reset-overview"]) == []

    page.add_style_tag(
        content=(
            "#apply-overview-filters { width: 1px !important; height: 1px !important;"
            " min-width: 0 !important; min-height: 0 !important;"
            " padding: 0 !important; border: 0 !important; overflow: hidden !important; }"
        )
    )
    assert undersized_controls(page, ["#apply-overview-filters"]) != []
    page.close()

    page = phone_page(playwright_instance, engine, profile, "light")
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    wait_details(page)
    assert_phone_state(page, {"reset": PHONE_RESETS})
    page.add_style_tag(
        content=(
            "#c7-reset { width: 1px !important; height: 1px !important;"
            " min-width: 0 !important; min-height: 0 !important;"
            " padding: 0 !important; border: 0 !important; overflow: hidden !important; }"
        )
    )
    with pytest.raises(AssertionError, match="undersized"):
        assert_phone_state(page, {"reset": PHONE_RESETS})
    page.close()

    occluded = phone_page(playwright_instance, engine, profile, "light")
    occluded.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(occluded)
    wait_details(occluded)
    assert hit_test_offenders(occluded, ["#reset-overview"]) == []
    occluded.evaluate(
        """() => {
            const box = document.querySelector('#reset-overview').getBoundingClientRect();
            const cover = document.createElement('div');
            cover.id = 'occluder';
            cover.style.cssText = `position: fixed; left: ${box.left - 2}px;`
                + ` top: ${box.top - 2}px; width: ${box.width + 4}px;`
                + ` height: ${box.height + 4}px; z-index: 99999;`
                + ' background: rgba(0, 0, 0, 0.01);';
            document.body.appendChild(cover);
        }"""
    )
    assert hit_test_offenders(occluded, ["#reset-overview"]) != []
    occluded.close()

    # Negative control: a chart action shrunk only while the detail request is
    # held open must fail the same per-state action probe.
    chart_loading = phone_page(playwright_instance, engine, profile, "light")
    held: list[Any] = []
    chart_loading.route("**/overview/observations*", lambda route: held.append(route))
    chart_loading.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(chart_loading)
    chart_loading.wait_for_selector("#loading-observations")
    assert_phone_state(chart_loading, [".chart-action"])
    chart_loading.add_style_tag(
        content=(
            ".chart-action { width: 1px !important; height: 1px !important;"
            " min-width: 0 !important; min-height: 0 !important;"
            " padding: 0 !important; border: 0 !important; overflow: hidden !important; }"
        )
    )
    with pytest.raises(AssertionError):
        assert_phone_state(chart_loading, [".chart-action"])
    for route in held:
        route.abort()
    chart_loading.close()

    # Negative control: an unusable form control in the empty-with-baseline
    # state must fail the same probe.
    empty_negative = phone_page(playwright_instance, engine, profile, "light")
    empty_negative.goto(
        f"{overview_server}/overview?ada_bin=10-20&baseline=1&hide_small=1",
        wait_until="load",
    )
    empty_negative.wait_for_selector("#overview-empty")
    assert_phone_state(empty_negative, {"filters": PHONE_FILTER_FORM})
    empty_negative.add_style_tag(
        content=(
            "#apply-overview-filters { width: 1px !important; height: 1px !important;"
            " min-width: 0 !important; min-height: 0 !important;"
            " padding: 0 !important; border: 0 !important; overflow: hidden !important; }"
        )
    )
    with pytest.raises(AssertionError):
        assert_phone_state(empty_negative, {"filters": PHONE_FILTER_FORM})
    empty_negative.close()

    # Negative control: a shrunken previously omitted select (modality) in the
    # held-open detail-loading state must fail through the same group probe.
    omitted_loading = phone_page(playwright_instance, engine, profile, "light")
    omitted_held: list[Any] = []
    omitted_loading.route("**/overview/observations*", lambda route: omitted_held.append(route))
    omitted_loading.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(omitted_loading)
    omitted_loading.wait_for_selector("#loading-observations")
    assert_phone_state(omitted_loading, {"filters": PHONE_FILTER_FORM})
    omitted_loading.add_style_tag(
        content=(
            "#filter-modality { width: 1px !important; height: 1px !important;"
            " min-width: 0 !important; min-height: 0 !important;"
            " padding: 0 !important; border: 0 !important; }"
        )
    )
    with pytest.raises(AssertionError):
        assert_phone_state(omitted_loading, {"filters": PHONE_FILTER_FORM})
    for route in omitted_held:
        route.abort()
    omitted_loading.close()

    # Negative control: a hidden sibling among several matching controls must
    # be reported as hidden, not skipped because the first match is usable.
    hidden_sibling = phone_page(playwright_instance, engine, profile, "light")
    hidden_sibling.goto(
        f"{overview_server}/overview?ada_bin=10-20&baseline=1&hide_small=1",
        wait_until="load",
    )
    hidden_sibling.wait_for_selector("#overview-empty")
    hidden_sibling.wait_for_selector("#filter-chips button")
    assert_phone_state(hidden_sibling, {"chips": ("#filter-chips button",)})
    hidden_sibling.add_style_tag(
        content="#filter-chips li:nth-child(2) button { display: none !important; }"
    )
    with pytest.raises(AssertionError, match="hidden"):
        assert_phone_state(hidden_sibling, {"chips": ("#filter-chips button",)})
    hidden_sibling.close()

    # Negative control: a shrunken expanded local citation anchor must fail the
    # same disclosure probe.
    citation_negative = phone_page(playwright_instance, engine, profile, "light")
    citation_negative.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(citation_negative)
    assert_phone_state(citation_negative, {"disclosures": PHONE_DISCLOSURES})
    citation_negative.add_style_tag(
        content=(
            "details.why a { width: 1px !important; height: 1px !important;"
            " min-width: 0 !important; min-height: 0 !important;"
            " padding: 0 !important; border: 0 !important; overflow: hidden !important; }"
        )
    )
    with pytest.raises(AssertionError):
        assert_phone_state(citation_negative, {"disclosures": PHONE_DISCLOSURES})
    citation_negative.close()

    # Negative control: the ready-with-baseline chip is part of the expected
    # action group, so shrinking it in that state fails the normal probe.
    baseline_chip = phone_page(playwright_instance, engine, profile, "light")
    baseline_chip.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
    wait_ready(baseline_chip)
    wait_details(baseline_chip)
    baseline_chip.wait_for_selector("#filter-chips button")
    assert_phone_state(baseline_chip, {"chips": ("#filter-chips button",)})
    baseline_chip.add_style_tag(
        content=(
            "#filter-chips button { width: 1px !important; height: 1px !important;"
            " min-width: 0 !important; min-height: 0 !important;"
            " padding: 0 !important; border: 0 !important; overflow: hidden !important; }"
        )
    )
    with pytest.raises(AssertionError, match="undersized"):
        assert_phone_state(baseline_chip, {"chips": ("#filter-chips button",)})
    baseline_chip.close()


def _details_text(origin: str, search: str = "") -> tuple[str, int, int]:
    """Return the raw observation JSON text and the first row's x/n values."""
    summary = _summary_payload(origin, search)
    with urllib.request.urlopen(origin + summary["observations_url"], timeout=10) as response:
        text = response.read().decode("utf-8")
    payload = json.loads(text)
    return text, payload["columns"]["x"][0], payload["columns"]["n"][0]


def _served_details(origin: str, transform: Any) -> Any:
    """Return a route handler that rewrites the real observation JSON text."""
    text, _first_x, _first_n = _details_text(origin)

    def handler(route: Any) -> None:
        route.fulfill(status=200, content_type="application/json", body=transform(text))

    return handler


def _served_details_json(origin: str, search: str, mutate: Any) -> Any:
    """Return a route handler that rewrites the parsed observation payload."""
    text, _first_x, _first_n = _details_text(origin, search)
    body = json.loads(text)
    mutate(body)
    served = json.dumps(body)

    def handler(route: Any) -> None:
        route.fulfill(status=200, content_type="application/json", body=served)

    return handler


def test_unsafe_integer_counts_are_preserved_exactly(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC17: valid integer tokens above the safe range keep their digits."""
    big_x = "9007199254740993"  # 2**53 + 1
    big_n = "9007199254740995"
    raw, first_x, first_n = _details_text(overview_server)
    assert f'"x":[{first_x},' in raw and f'"n":[{first_n},' in raw

    def shorten(payload: Any) -> Any:
        return payload.replace(f'"x":[{first_x},', f'"x":[{big_x},', 1).replace(
            f'"n":[{first_n},', f'"n":[{big_n},', 1
        )

    page = open_page(chromium_browser)
    page.route("**/overview/observations*", _served_details(overview_server, shorten))
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_details(page)
    first_cell = page.locator("#observations-table tbody tr").first.locator("td").first.inner_text()
    assert first_cell.strip() == f"{big_x}/{big_n}", first_cell
    assert page.locator("#kpi-cohorts").count() == 1
    page.context.close()

    # A literal JSON string is not an integer cell: no partial details appear.
    def stringify(payload: Any) -> Any:
        return payload.replace(f'"x":[{first_x},', f'"x":["{first_x}",', 1)

    page = open_page(chromium_browser)
    page.route("**/overview/observations*", _served_details(overview_server, stringify))
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#observations-retry")
    assert page.locator("#observations-table").count() == 0
    assert page.locator("#kpi-cohorts").inner_text().strip() == "6"
    page.context.close()

    # A marker-like JSON string cannot impersonate the private integer token
    # provenance even when it contains the exact digits.
    def marker_string(payload: Any) -> Any:
        marker = "__ida_unsafe_integer__:" + big_x
        return payload.replace(f'"x":[{first_x},', f'"x":["{marker}",', 1)

    page = open_page(chromium_browser)
    page.route("**/overview/observations*", _served_details(overview_server, marker_string))
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#observations-retry")
    assert page.locator("#observations-table").count() == 0
    assert page.locator("#kpi-cohorts").inner_text().strip() == "6"
    page.context.close()

    # Invalid integer syntax (a forbidden leading zero) must fail the whole
    # payload closed instead of being normalized into a valid string token.
    # The exact reviewer counterexample is a large leading-zero token, not a
    # small one: the grammar check must run before any unsafe-integer rewrite.
    def leading_zero(payload: Any) -> Any:
        return payload.replace(f'"x":[{first_x},', '"x":[09007199254740993,', 1)

    page = open_page(chromium_browser)
    page.route("**/overview/observations*", _served_details(overview_server, leading_zero))
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#observations-retry")
    assert page.locator("#observations-table").count() == 0
    assert page.locator("#kpi-cohorts").inner_text().strip() == "6"
    page.context.close()

    # A literal JSON object that copies the old marker shape cannot impersonate
    # the decoder's integer provenance, because provenance is branded with a
    # Symbol that parsed wire objects cannot carry.
    def marker_object(payload: Any) -> Any:
        marker = '{"__ida_unsafe_integer__":"9007199254740993"}'
        return payload.replace(f'"x":[{first_x},', f'"x":[{marker},', 1)

    page = open_page(chromium_browser)
    page.route("**/overview/observations*", _served_details(overview_server, marker_object))
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#observations-retry")
    assert page.locator("#observations-table").count() == 0
    assert page.locator("#kpi-cohorts").inner_text().strip() == "6"
    page.context.close()

    # Counts outside 0 <= x <= n fail closed without hiding the valid summary,
    # including when both tokens are outside the safe integer range.
    def x_above_n(payload: Any) -> Any:
        return payload.replace(f'"x":[{first_x},', '"x":[9007199254740995,', 1).replace(
            f'"n":[{first_n},', '"n":[9007199254740993,', 1
        )

    page = open_page(chromium_browser)
    page.route("**/overview/observations*", _served_details(overview_server, x_above_n))
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#observations-retry")
    assert page.locator("#observations-table").count() == 0
    assert page.locator("#kpi-cohorts").inner_text().strip() == "6"
    page.context.close()

    # Non-integer JSON numbers whose value collapses to an integer before
    # validation must not become integer counts: the exact original token is
    # validated, so a long fraction and an underflowing exponent both fail
    # closed while the accepted summary stays visible.
    def fractional_count(payload: Any) -> Any:
        return payload.replace(f'"x":[{first_x},', '"x":[1.00000000000000001,', 1).replace(
            f'"n":[{first_n},', '"n":[1,', 1
        )

    page = open_page(chromium_browser)
    page.route("**/overview/observations*", _served_details(overview_server, fractional_count))
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#observations-retry")
    assert page.locator("#observations-table").count() == 0
    assert page.locator("#kpi-cohorts").inner_text().strip() == "6"
    page.context.close()

    def underflowing_count(payload: Any) -> Any:
        return payload.replace(f'"x":[{first_x},', '"x":[1e-400,', 1).replace(
            f'"n":[{first_n},', '"n":[1,', 1
        )

    page = open_page(chromium_browser)
    page.route("**/overview/observations*", _served_details(overview_server, underflowing_count))
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#observations-retry")
    assert page.locator("#observations-table").count() == 0
    assert page.locator("#kpi-cohorts").inner_text().strip() == "6"
    page.context.close()


def test_xn_and_wilson_details_are_complete(chromium_browser: Any, overview_server: str) -> None:
    page = open_page(chromium_browser)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_details(page)
    row = page.locator("#observations-table tbody tr").first
    cells = row.locator("td").all_inner_texts()
    assert re.fullmatch(r"\d+/\d+", cells[0]), cells
    assert re.fullmatch(r"\d+\.\d{2}%", cells[1]), cells
    assert re.fullmatch(r"\d+\.\d{2}% – \d+\.\d{2}%", cells[2]), cells
    # The small cohort is labelled, not faded or hidden.
    small_rows = page.locator("#observations-table tbody tr.small")
    assert small_rows.count() >= 1
    assert "small cohort" in page.locator("#observations-table").inner_text().lower()
    page.context.close()


# ---------------------------------------------------------------------------
# First-view timing budget
# ---------------------------------------------------------------------------

FIRST_VIEW_BUDGET_MS = 2500
FIRST_VIEW_SAMPLES = 20


def _nearest_rank_p95(values: Sequence[float]) -> float:
    """Return the nearest-rank 95th percentile of the recorded samples."""
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(len(ordered) * 0.95 + 0.999999) - 1))
    return ordered[index]


def _fresh_phone_context(playwright: Any, browser: Any) -> Any:
    """Return a fresh 390 x 844 Android Chromium context with no stored cache."""
    options = dict(playwright.devices[PHONE_DEVICES["chromium"]])
    options.pop("default_browser_type", None)
    options["viewport"] = dict(PHONE_VIEWPORT)
    options["color_scheme"] = "light"
    return browser.new_context(**options)


def first_view_order_failure(trace: dict[str, Any]) -> str | None:
    """Return the first failing clause, or ``None`` for an accepted trace.

    The production mark carries the two frame timestamps it awaited and each
    callback is tagged with its readiness phase. The predicate requires those
    exact tagged callbacks, visible content at both, an independent frame
    witness in which the two frames are consecutive (no intervening animation
    frame), and the mark/observation request after them. An unrelated visible
    callback substituted for either readiness callback, an inserted frame, or
    hidden-but-populated DOM therefore fails through the same clauses.
    """
    snapshot = trace.get("snapshot")
    if not snapshot or not snapshot.get("ok"):
        return "visible-snapshot"
    mark = trace.get("mark")
    if mark is None:
        return "missing-mark"
    if not trace.get("observations"):
        return "missing-observations"
    if any(start < mark for start in trace["observations"]):
        return "observations-before-mark"
    readiness = snapshot.get("readinessFrames")
    if not isinstance(readiness, list) or len(readiness) != 2:
        return "readiness-length"
    first_time, second_time = readiness
    if not isinstance(first_time, (int, float)) or not isinstance(second_time, (int, float)):
        return "readiness-types"
    if second_time <= first_time:
        return "readiness-order"
    if mark < second_time:
        return "mark-before-second-frame"
    frames = trace.get("frames") or []
    firsts = [
        frame
        for frame in frames
        if frame.get("phase") == "ready-first" and frame["frameTime"] == first_time
    ]
    seconds = [
        frame
        for frame in frames
        if frame.get("phase") == "ready-second" and frame["frameTime"] == second_time
    ]
    if not firsts or not seconds:
        return "readiness-callback-identity"
    first_callback = firsts[-1]
    second_callback = seconds[-1]
    if not (first_callback["visible"] and second_callback["visible"]):
        return "readiness-callback-hidden"
    # The accepted frames alone are not enough: the identified callbacks must
    # really have executed, in order, before the mark. A callback whose recorded
    # execution time is missing, out of order, or after the mark cannot have
    # produced the view the mark claims.
    executed = [first_callback.get("executedAt"), second_callback.get("executedAt")]
    if not all(isinstance(value, (int, float)) for value in executed):
        return "readiness-execution-missing"
    first_executed, second_executed = executed
    if second_executed < first_executed:
        return "readiness-execution-order"
    if second_executed > mark:
        return "readiness-callback-after-mark"
    # The fetch invocation itself must start after the mark, not merely the
    # resource entry that the browser recorded for it.
    requests = trace.get("observationRequests") or []
    if not requests:
        return "missing-observation-request"
    if any(request < mark for request in requests):
        return "observation-request-before-mark"
    # No other readiness-phase callback may sit between the accepted frames.
    if any(
        frame.get("phase") and first_time < frame["frameTime"] < second_time for frame in frames
    ):
        return "intervening-readiness-frame"
    witness = trace.get("witness") or []
    if first_time not in witness or second_time not in witness:
        return "witness-missing-frame"
    first_index = witness.index(first_time)
    if first_index + 1 >= len(witness) or witness[first_index + 1] != second_time:
        return "witness-intervening-frame"
    return None


def first_view_order_ok(trace: dict[str, Any]) -> bool:
    """Whether the visible C1/C2 view preceded its two *readiness* frames."""
    return first_view_order_failure(trace) is None


#: Init script that exposes the public first-view predicate for tests.
FIRST_VIEW_PROBE_SCRIPT = """(() => {
                window.__overviewEvents = [];
                window.__markSnapshot = null;
                window.__valuesVisibleAt = null;
                const visible = (node) => {
                    if (!node) return false;
                    if (node.checkVisibility && !node.checkVisibility({
                        checkOpacity: true, checkVisibilityCSS: true,
                    })) return false;
                    const style = getComputedStyle(node);
                    if (style.visibility === 'hidden' || style.display === 'none'
                        || Number(style.opacity) === 0) return false;
                    const rect = node.getBoundingClientRect();
                    return rect.width > 0 && rect.height > 0;
                };
                const exactKpis = {trials: '5', inns: '3', cohorts: '6', patients: '85'};
                const kpiIds = {
                    trials: '#kpi-trials', inns: '#kpi-inns',
                    cohorts: '#kpi-cohorts', patients: '#kpi-patients',
                };
                const expectedLabels = [
                    'zero', '0-10', '10-20', '20-30', '30-40', '40-50',
                    '50-60', '60-70', '70-80', '80-90', '90-100',
                ];
                const expectedCounts = [1, 0, 1, 2, 0, 0, 1, 0, 0, 0, 1];
                const expectedNonZero = expectedCounts.filter((count) => count > 0).length;
                const expectedBins = expectedLabels.map(
                    (key, index) => ({label: key, count: String(expectedCounts[index])})
                );
                const binsMatch = (entries) => entries.length === expectedBins.length
                    && entries.every((entry, index) => entry.visible
                        && entry.label === expectedBins[index].label
                        && entry.count === expectedBins[index].count);
                const textVisible = (root) => [...root.querySelectorAll('text')]
                    .filter(visible)
                    .map((node) => (node.textContent || '').trim());
                // A drawn mark can legitimately be zero-height (a log axis
                // minimum), so mark visibility ignores the element's pixel
                // height while still rejecting hidden or unpainted marks.
                const markVisible = (node) => {
                    if (!node) return false;
                    if (node.checkVisibility && !node.checkVisibility({
                        checkOpacity: true, checkVisibilityCSS: true,
                    })) return false;
                    const style = getComputedStyle(node);
                    return style.visibility !== 'hidden' && style.display !== 'none'
                        && Number(style.opacity) !== 0;
                };
                // Effective painted SVG fill: resolved fill alpha plus the
                // product of the element's own and ancestor
                // fill-opacity/opacity. Chromium resolves SVG
                // `fill="transparent"` to a zero-alpha colour, so the resolved
                // alpha is parsed rather than the literal spelling.
                const colorAlpha = (value) => {
                    const text = (value || '').trim().toLowerCase();
                    if (!text || text === 'none' || text === 'transparent') return 0;
                    const match = text.match(/^(?:rgba?|hsla?)\\(([^)]*)\\)$/);
                    if (!match) return 1;
                    const parts = match[1].split(/[,\\s/]+/).filter(Boolean);
                    if (parts.length >= 4) {
                        const parsed = parseFloat(parts[3]);
                        return Number.isFinite(parsed) ? parsed : 1;
                    }
                    return 1;
                };
                const paintedFillVisible = (node) => {
                    const style = getComputedStyle(node);
                    const fill = (style.fill || node.getAttribute('fill') || '')
                        .trim().toLowerCase();
                    const fillAlpha = colorAlpha(fill);
                    if (fillAlpha <= 0) return false;
                    let alpha = fillAlpha;
                    let current = node;
                    const svg = node.ownerSVGElement;
                    while (current && current !== svg) {
                        const computed = getComputedStyle(current);
                        const fillOpacity = parseFloat(computed.fillOpacity);
                        if (Number.isFinite(fillOpacity)) alpha *= fillOpacity;
                        const opacity = parseFloat(computed.opacity);
                        if (Number.isFinite(opacity)) alpha *= opacity;
                        current = current.parentElement;
                    }
                    return alpha > 0;
                };
                const drawnBars = (root) => [...root.querySelectorAll('path')]
                    .filter((node) => visible(node) && paintedFillVisible(node)
                        && /z/i.test(node.getAttribute('d') || ''));
                window.__viewState = () => {
                    const kpis = {};
                    let kpisOk = true;
                    for (const [key, id] of Object.entries(kpiIds)) {
                        const node = document.querySelector(id);
                        const text = node ? node.textContent.trim() : null;
                        kpis[key] = text;
                        if (!visible(node) || text !== exactKpis[key]) kpisOk = false;
                    }
                    // Exact accepted C2 bin evidence: a populated, visible
                    // chart whose own text carries every exact class label and
                    // whose drawn bars cover every non-zero class, or the
                    // visible compact fallback list with exact labels/counts.
                    const chart = document.querySelector('#c2-chart');
                    const svg = chart ? chart.querySelector('svg') : null;
                    let evidence = [];
                    let chartPopulated = false;
                    if (chart && visible(chart) && chart.clientWidth > 0 && svg
                        && visible(svg) && chart.dataset.c2State === 'ready') {
                        try {
                            evidence = JSON.parse(chart.dataset.c2Bins || '[]')
                                .map((entry) => ({
                                    label: String(entry.key),
                                    count: String(entry.cohorts),
                                    visible: visible(chart),
                                }));
                        } catch (error) {
                            evidence = [];
                        }
                        const labels = textVisible(svg);
                        const labelsOk = expectedLabels.every(
                            (label) => labels.includes(label)
                        );
                        // Exact rendered-bin geometry: every drawable accepted
                        // bin must have its own visible bar at the palette
                        // position and height-derived top edge recorded at
                        // render time. Labels, attributes and other metadata
                        // alone never qualify, so repeated or displaced marks
                        // fail even when the labels stay exact.
                        let geometryOk = false;
                        try {
                            const geometry = JSON.parse(chart.dataset.c2Geometry || 'null');
                            geometryOk = Array.isArray(geometry)
                                && geometry.length === expectedBins.length
                                && geometry.every((entry, index) => entry
                                    && entry.key === expectedBins[index].label
                                    && String(entry.cohorts) === expectedBins[index].count);
                            if (geometryOk) {
                                const chartRect = chart.getBoundingClientRect();
                                const bars = [...svg.querySelectorAll('path')]
                                    .filter((node) => markVisible(node)
                                        && paintedFillVisible(node)
                                        && /z/i.test(node.getAttribute('d') || ''))
                                    .map((node) => {
                                        const rect = node.getBoundingClientRect();
                                        return {
                                            left: rect.left - chartRect.left,
                                            right: rect.right - chartRect.left,
                                            top: rect.top - chartRect.top,
                                            bottom: rect.bottom - chartRect.top,
                                            width: rect.width,
                                            height: rect.height,
                                        };
                                    });
                                const used = new Set();
                                let matched = 0;
                                for (const entry of geometry) {
                                    if (typeof entry.x !== 'number') continue;
                                    if (String(entry.cohorts) === '0') {
                                        // A positive rendered mark on an
                                        // accepted-zero bin is not evidence,
                                        // in either scale; the category centre
                                        // stays available even without a log y
                                        // coordinate.
                                        if (bars.some((bar) => bar.height > 2
                                            && Math.abs((bar.left + bar.right) / 2
                                                - entry.x) <= 2.5)) {
                                            geometryOk = false;
                                            break;
                                        }
                                        continue;
                                    }
                                    if (typeof entry.y !== 'number') {
                                        geometryOk = false;
                                        break;
                                    }
                                    const match = bars.findIndex((bar, index) =>
                                        !used.has(index) && bar.width > 0
                                        && bar.height >= 0
                                        && Math.abs((bar.left + bar.right) / 2
                                            - entry.x) <= 2.5
                                        && Math.abs(bar.top - entry.y) <= 2.5
                                        && (typeof entry.base !== 'number'
                                            || Math.abs(bar.bottom - entry.base) <= 2.5));
                                    if (match < 0) { geometryOk = false; break; }
                                    used.add(match);
                                    matched += 1;
                                }
                                geometryOk = geometryOk && matched === expectedNonZero;
                            }
                        } catch (error) {
                            geometryOk = false;
                        }
                        chartPopulated = binsMatch(evidence) && labelsOk && geometryOk;
                    }
                    let fallbackVisible = false;
                    if (!chartPopulated) {
                        const fallback = document.querySelector('#c2-fallback');
                        if (fallback && visible(fallback)) {
                            evidence = [...fallback.querySelectorAll('[data-c2-bin]')]
                                .map((node) => ({
                                    label: node.getAttribute('data-c2-bin'),
                                    count: node.getAttribute('data-c2-count'),
                                    text: (node.textContent || '').trim(),
                                    visible: visible(node),
                                }));
                            fallbackVisible = binsMatch(evidence)
                                && evidence.every((entry, index) =>
                                    entry.text === expectedBins[index].label
                                        + ': ' + expectedBins[index].count + ' cohorts');
                        }
                    }
                    return {
                        ok: kpisOk && (chartPopulated || fallbackVisible),
                        kpis,
                        bins: evidence,
                        chartPopulated,
                        fallbackVisible,
                    };
                };
                const raf = window.requestAnimationFrame.bind(window);
                // An independent frame witness runs on every animation frame,
                // even frames on which no wrapped callback is scheduled, so an
                // intervening frame between the readiness callbacks is visible.
                window.__witness = [];
                const witness = (time) => {
                    window.__witness.push(time);
                    // Sample at the end of the frame's task queue, after every
                    // frame callback (including chart renderers) and layout,
                    // so a mid-frame transient cannot decide visibility.
                    setTimeout(() => {
                        if (window.__valuesVisibleAt === null && window.__viewState().ok)
                            window.__valuesVisibleAt = performance.now();
                    }, 0);
                    raf(witness);
                };
                raf(witness);
                window.__frameSeq = 0;
                window.requestAnimationFrame = (callback) => raf((time) => {
                    const seq = ++window.__frameSeq;
                    const state = window.__viewState();
                    const event = {
                        type: 'frame',
                        at: performance.now(),
                        frameTime: time,
                        seq,
                        visible: state.ok,
                        phase: callback.__overviewPhase || null,
                    };
                    window.__overviewEvents.push(event);
                    callback(time);
                    // The time the identified callback actually finished
                    // executing, not its scheduled frame timestamp, is what
                    // proves it ran before the mark.
                    event.executedAt = performance.now();
                });
                const mark = performance.mark.bind(performance);
                performance.mark = (name, options) => {
                    if (name === 'overview-first-meaningful-view') {
                        const detail = options && options.detail ? options.detail : null;
                        window.__markSnapshot = {
                            ...window.__viewState(),
                            at: performance.now(),
                            readinessFrames: detail && Array.isArray(detail.readinessFrames)
                                ? detail.readinessFrames : null,
                        };
                        window.__overviewEvents.push({type: 'mark', at: performance.now()});
                    }
                    return mark(name, options);
                };
                const checkValues = () => {
                    if (window.__valuesVisibleAt !== null) return;
                    if (!window.__viewState().ok) return;
                    window.__valuesVisibleAt = performance.now();
                };
                new MutationObserver(checkValues).observe(document, {
                    subtree: true,
                    childList: true,
                    characterData: true,
                });
                const fetchOriginal = window.fetch;
                window.fetch = (...args) => {
                    const url = String(args[0]);
                    if (url.includes('/overview/observations'))
                        window.__overviewEvents.push({
                            type: 'observation-request',
                            at: performance.now(),
                        });
                    const promise = fetchOriginal(...args);
                    if (url.includes('/overview/data'))
                        promise.then(() => window.__overviewEvents.push(
                            { type: 'summary-response', at: performance.now() }));
                    return promise;
                };
            })();"""


def _measure_first_view(
    browser: Any,
    playwright: Any,
    origin: str,
    profile: str,
    *,
    force_fallback: bool = False,
    expect_fallback: bool = False,
    search: str = "",
) -> float:
    """Measure navigation start to the first meaningful view mark once."""
    if profile == "desktop-chromium":
        context = browser.new_context(
            viewport=DESKTOP_VIEWPORT, color_scheme="light", java_script_enabled=True
        )
    else:
        context = _fresh_phone_context(playwright, browser)
    try:
        page = context.new_page()
        page.add_init_script(FIRST_VIEW_PROBE_SCRIPT)
        if force_fallback:
            page.add_init_script(
                """(() => {
                    const append = Node.prototype.appendChild;
                    Node.prototype.appendChild = function (node) {
                        if (this instanceof Element && this.closest
                            && this.closest('#c2-chart')) {
                            throw new Error('forced C2 chart initialisation failure');
                        }
                        return append.call(this, node);
                    };
                })();"""
            )
        page.goto(f"{origin}/overview{search}", wait_until="load")
        page.wait_for_selector("#overview-content")
        page.wait_for_function(
            "() => performance.getEntriesByName('overview-first-meaningful-view').length === 1"
        )
        page.wait_for_function(
            "() => performance.getEntriesByType('resource')"
            ".some((entry) => entry.name.includes('/overview/observations'))"
        )
        snapshot = page.evaluate("() => window.__markSnapshot")
        assert snapshot is not None, "the first-view mark recorded no visible snapshot"
        assert snapshot["kpis"] == {
            "trials": "5",
            "inns": "3",
            "cohorts": "6",
            "patients": "85",
        }, snapshot
        assert [row["label"] for row in snapshot["bins"]] == [
            "zero",
            "0-10",
            "10-20",
            "20-30",
            "30-40",
            "40-50",
            "50-60",
            "60-70",
            "70-80",
            "80-90",
            "90-100",
        ], snapshot
        assert [row["count"] for row in snapshot["bins"]] == [
            "1",
            "0",
            "1",
            "2",
            "0",
            "0",
            "1",
            "0",
            "0",
            "0",
            "1",
        ], snapshot
        assert all(row["visible"] for row in snapshot["bins"]), snapshot
        assert snapshot["ok"] is True, snapshot
        assert snapshot["chartPopulated"] or snapshot["fallbackVisible"], snapshot
        trace = page.evaluate(
            """() => {
                const mark = performance.getEntriesByName('overview-first-meaningful-view')[0];
                const observations = performance.getEntriesByType('resource')
                    .filter((entry) => entry.name.includes('/overview/observations'));
                const events = window.__overviewEvents;
                return {
                    mark: mark ? mark.startTime : null,
                    values_visible_at: window.__valuesVisibleAt,
                    snapshot: window.__markSnapshot,
                    frames: events.filter((entry) => entry.type === 'frame'),
                    witness: window.__witness,
                    observations: observations.map((entry) => entry.startTime),
                    observationRequests: events
                        .filter((entry) => entry.type === 'observation-request')
                        .map((entry) => entry.at),
                    summaryResponseAt: (events.find(
                        (entry) => entry.type === 'summary-response') || {}).at ?? null,
                };
            }"""
        )
        assert trace["values_visible_at"] is not None, trace
        assert trace["summaryResponseAt"] is not None, trace
        assert trace["values_visible_at"] >= trace["summaryResponseAt"], trace
        order_evidence = {
            "mark": trace["mark"],
            "values_visible_at": trace["values_visible_at"],
            "readiness": trace["snapshot"].get("readinessFrames"),
            "frames": [
                (frame["seq"], frame["frameTime"], frame.get("phase"), frame["visible"])
                for frame in trace["frames"]
            ],
            "witness_tail": trace["witness"][-8:],
            "phased": [
                (frame["seq"], frame["frameTime"], frame.get("phase"))
                for frame in trace["frames"]
                if frame.get("phase")
            ],
        }
        readiness_pair = trace["snapshot"].get("readinessFrames") or [None, None]
        order_evidence["witness_between"] = [
            time
            for time in trace["witness"]
            if readiness_pair[0] is not None and readiness_pair[0] <= time <= readiness_pair[1]
        ]
        reason = first_view_order_failure(trace)
        assert reason is None, (reason, order_evidence)
        # Negative control: a mark that fires before the readiness frames fails
        # the same predicate used for the accepted sample.
        premature = dict(trace)
        premature["mark"] = readiness_pair[0]
        premature["observations"] = [readiness_pair[0]]
        assert first_view_order_failure(premature) == "mark-before-second-frame", premature
        # Negative control: one outstanding readiness frame only.
        single = dict(trace)
        readiness = trace["snapshot"]["readinessFrames"]
        single["snapshot"] = dict(trace["snapshot"], readinessFrames=readiness[:1])
        assert first_view_order_failure(single) == "readiness-length", single
        # Negative control: visible data and ordering stay valid, but each
        # readiness callback is substituted by a visible unrelated callback.
        unrelated = dict(trace)
        unrelated["frames"] = [
            dict(frame, phase=None) if frame.get("phase") else frame for frame in trace["frames"]
        ]
        assert first_view_order_failure(unrelated) == "readiness-callback-identity", unrelated
        # Negative control: identical frame timestamps, phase tags, adjacency
        # and visible values, but the identified second callback actually
        # executes after the mark. Frame timestamps alone must not pass it.
        late_callback = dict(trace)
        late_callback["frames"] = [
            dict(frame, executedAt=trace["mark"] + 1)
            if frame.get("phase") == "ready-second" and frame["frameTime"] == readiness[1]
            else dict(frame)
            for frame in trace["frames"]
        ]
        assert first_view_order_failure(late_callback) == "readiness-callback-after-mark", (
            late_callback
        )
        # Negative control: the fetch call itself starts before the mark while
        # Resource Timing still reports a post-mark entry.
        early_request = dict(trace)
        early_request["observationRequests"] = [trace["mark"] - 1]
        assert first_view_order_failure(early_request) == "observation-request-before-mark", (
            early_request
        )
        # Negative control: an intervening animation frame between the two
        # readiness frames, seen only through the independent witness.
        first_time, second_time = readiness
        witness = list(trace["witness"])
        first_index = witness.index(first_time)
        intervening = dict(trace)
        intervening["witness"] = (
            witness[: first_index + 1]
            + [(first_time + second_time) / 2]
            + witness[first_index + 1 :]
        )
        assert first_view_order_failure(intervening) == "witness-intervening-frame", intervening
        # Negative control: the exact accepted-looking DOM is hidden, so the
        # visible-snapshot predicate fails through the production state check.
        hidden = page.evaluate(
            """() => {
                for (const id of ['#kpi-trials', '#kpi-inns', '#kpi-cohorts',
                    '#kpi-patients'])
                    document.querySelector(id).style.visibility = 'hidden';
                const chart = document.querySelector('#c2-chart');
                if (chart) chart.style.visibility = 'hidden';
                return window.__viewState();
            }"""
        )
        assert hidden["ok"] is False, hidden
        assert not first_view_order_ok(dict(trace, snapshot=hidden)), hidden
        # Negative control: the chart host and its metadata stay visible, but
        # the SVG itself is hidden. A visible host around hidden marks is not
        # evidence.
        hidden_svg = page.evaluate(
            """() => {
                for (const id of ['#kpi-trials', '#kpi-inns', '#kpi-cohorts',
                    '#kpi-patients'])
                    document.querySelector(id).style.visibility = '';
                const chart = document.querySelector('#c2-chart');
                if (chart) {
                    chart.style.visibility = '';
                    const svg = chart.querySelector('svg');
                    if (svg) svg.style.visibility = 'hidden';
                }
                return window.__viewState();
            }"""
        )
        assert hidden_svg["ok"] is False or expect_fallback, hidden_svg
        assert not first_view_order_ok(dict(trace, snapshot=hidden_svg)) or expect_fallback, (
            hidden_svg
        )
        # Negative control: with the chart intact, substitute rendered marks
        # while leaving every label and the exact bin metadata untouched.
        # All bars replaced by one repeated rectangle, and one bar with a
        # wrong count/height, must both fail the accepted-summary predicate.
        geometry_controls = page.evaluate(
            """() => {
                const chart = document.querySelector('#c2-chart');
                const svg = chart ? chart.querySelector('svg') : null;
                if (svg) svg.style.visibility = '';
                const restored = window.__viewState();
                const bars = chart ? [...chart.querySelectorAll('svg path')]
                    .filter((node) => /z/i.test(node.getAttribute('d') || '')
                        && (node.getAttribute('fill') || '').toLowerCase() !== 'none')
                    : [];
                if (bars.length < 2) {
                    return {restored, bars: bars.length,
                        repeated: restored, wrongCount: restored};
                }
                const originals = bars.map((node) => node.getAttribute('d'));
                const repeatedD = originals[0];
                bars.forEach((node) => node.setAttribute('d', repeatedD));
                const repeated = window.__viewState();
                bars.forEach((node, index) => node.setAttribute('d', originals[index]));
                const sorted = [...bars].sort(
                    (a, b) => a.getBBox().height - b.getBBox().height
                );
                const small = sorted[0].getAttribute('d');
                const tall = sorted[sorted.length - 1];
                const tallOriginal = tall.getAttribute('d');
                tall.setAttribute('d', small);
                const wrongCount = window.__viewState();
                tall.setAttribute('d', tallOriginal);
                // Independent position-only control: translate one positive
                // bar horizontally by 38 CSS px. Path data, class labels and
                // the accepted bin metadata stay exact.
                const positiveBars = bars.filter(
                    (node) => node.getBoundingClientRect().height > 2
                );
                let wrongPosition = null;
                let wrongHeight = null;
                let zeroBinMark = null;
                let zeroBinApplicable = false;
                if (positiveBars.length) {
                    const moved = positiveBars[positiveBars.length - 1];
                    const movedOriginal = moved.getAttribute('transform');
                    moved.setAttribute(
                        'transform',
                        (movedOriginal ? movedOriginal + ' ' : '') + 'translate(38 0)'
                    );
                    wrongPosition = window.__viewState();
                    if (movedOriginal === null) moved.removeAttribute('transform');
                    else moved.setAttribute('transform', movedOriginal);
                    // Independent height-only control: scale the same bar
                    // vertically about its top edge. Position and extent stay
                    // put, the rendered height halves.
                    moved.style.transformBox = 'fill-box';
                    moved.style.transformOrigin = 'top';
                    moved.style.transform = 'scaleY(0.5)';
                    wrongHeight = window.__viewState();
                    moved.style.transform = '';
                    moved.style.transformBox = '';
                    moved.style.transformOrigin = '';
                    // An unexpected positive mark on an accepted-zero bin.
                    let geometryEntries = [];
                    try {
                        geometryEntries = JSON.parse(chart.dataset.c2Geometry || '[]');
                    } catch (error) {
                        geometryEntries = [];
                    }
                    const zeroEntry = geometryEntries.find(
                        (entry) => String(entry.cohorts) === '0'
                            && typeof entry.x === 'number'
                    );
                    if (zeroEntry) {
                        zeroBinApplicable = true;
                        const chartRect = chart.getBoundingClientRect();
                        const source = positiveBars[0];
                        const sourceRect = source.getBoundingClientRect();
                        const centre = sourceRect.left + sourceRect.width / 2
                            - chartRect.left;
                        const clone = source.cloneNode(true);
                        clone.setAttribute(
                            'transform', 'translate(' + (zeroEntry.x - centre) + ' 0)'
                        );
                        source.parentNode.appendChild(clone);
                        zeroBinMark = window.__viewState();
                        clone.remove();
                    }
                }
                return {restored, bars: bars.length, repeated, wrongCount,
                    wrongPosition, wrongHeight, zeroBinMark, zeroBinApplicable};
            }"""
        )
        if not expect_fallback:
            assert geometry_controls["bars"] >= 2, geometry_controls
            assert geometry_controls["restored"]["ok"] is True, geometry_controls["restored"]
            assert geometry_controls["repeated"]["ok"] is False, geometry_controls["repeated"]
            assert geometry_controls["wrongCount"]["ok"] is False, geometry_controls["wrongCount"]
            # Position-only, height-only and an unexpected positive mark on an
            # accepted-zero bin are independent rejects with the exact labels
            # and metadata still in place.
            assert geometry_controls["wrongPosition"] is not None, geometry_controls
            assert geometry_controls["wrongPosition"]["ok"] is False, geometry_controls[
                "wrongPosition"
            ]
            assert geometry_controls["wrongHeight"] is not None, geometry_controls
            assert geometry_controls["wrongHeight"]["ok"] is False, geometry_controls["wrongHeight"]
            if geometry_controls["zeroBinApplicable"]:
                assert geometry_controls["zeroBinMark"] is not None, geometry_controls
                assert geometry_controls["zeroBinMark"]["ok"] is False, geometry_controls[
                    "zeroBinMark"
                ]
        # Negative control: only axes remain. The visible class labels survive
        # but no drawn bar does, so the populated-chart predicate fails.
        axes_only = page.evaluate(
            """() => {
                const chart = document.querySelector('#c2-chart');
                if (chart) {
                    const svg = chart.querySelector('svg');
                    if (svg) svg.style.visibility = '';
                    chart.querySelectorAll('svg path').forEach((node) => {
                        const d = node.getAttribute('d') || '';
                        if (/z/i.test(d)) node.remove();
                    });
                }
                return window.__viewState();
            }"""
        )
        assert axes_only["ok"] is False or expect_fallback, axes_only
        assert not first_view_order_ok(dict(trace, snapshot=axes_only)) or expect_fallback, (
            axes_only
        )
        # Negative control: one visible class label is wrong.
        wrong_label = page.evaluate(
            """() => {
                const chart = document.querySelector('#c2-chart');
                if (chart) {
                    const label = [...chart.querySelectorAll('svg text')]
                        .find((node) => (node.textContent || '').trim() === 'zero');
                    if (label) label.textContent = 'not-a-bin';
                }
                return window.__viewState();
            }"""
        )
        assert wrong_label["ok"] is False or expect_fallback, wrong_label
        assert not first_view_order_ok(dict(trace, snapshot=wrong_label)) or expect_fallback, (
            wrong_label
        )
        if expect_fallback:
            assert snapshot["fallbackVisible"] is True, snapshot
            assert snapshot["chartPopulated"] is False, snapshot
            # The failed chart's empty image host is removed, not left as an
            # invisible or empty role=img under the fallback list.
            assert page.locator("#c2-chart").count() == 0, "failed chart host remained mounted"
            exact = page.locator("#c2-fallback [data-c2-bin]").evaluate_all(
                """(nodes) => nodes.map((node) => (node.textContent || '').trim())"""
            )
            assert exact == [
                f"{label}: {count} cohorts"
                for label, count in zip(
                    (
                        "zero",
                        "0-10",
                        "10-20",
                        "20-30",
                        "30-40",
                        "40-50",
                        "50-60",
                        "60-70",
                        "70-80",
                        "80-90",
                        "90-100",
                    ),
                    ("1", "0", "1", "2", "0", "0", "1", "0", "0", "0", "1"),
                    strict=True,
                )
            ], exact
            # Negative controls under the fallback branch: wrong visible label,
            # empty visible text and a hidden fallback all fail the same state.
            fallback_controls = page.evaluate(
                """() => {
                    const fallback = document.querySelector('#c2-fallback');
                    const first = fallback.querySelector('[data-c2-bin]');
                    const original = first.textContent;
                    const states = {};
                    first.textContent = 'zero: 9 cohorts';
                    states.wrong = window.__viewState();
                    first.textContent = '';
                    states.empty = window.__viewState();
                    first.textContent = original;
                    fallback.style.display = 'none';
                    states.hidden = window.__viewState();
                    fallback.style.display = '';
                    return states;
                }"""
            )
            for name, state in fallback_controls.items():
                assert state["ok"] is False, (name, state)
                assert not first_view_order_ok(dict(trace, snapshot=state)), (name, state)
        return float(trace["mark"])
    finally:
        context.close()


def test_failed_readiness_chain_never_marks_or_starts_details(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC15/AC22: without two distinct frames the mark and details never start."""
    page = open_page(chromium_browser)
    page.add_init_script(
        """(() => {
            // Force every animation frame to report the same timestamp, so no
            // readiness chain can ever observe two distinct frames.
            const native = window.requestAnimationFrame.bind(window);
            window.__forcedFrames = 0;
            window.requestAnimationFrame = (callback) => native(() => {
                window.__forcedFrames += 1;
                callback(1.5);
            });
        })();"""
    )
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#overview-content")
    page.wait_for_function("() => window.__forcedFrames >= 8")
    report = page.evaluate(
        """() => ({
            marks: performance.getEntriesByName('overview-first-meaningful-view').length,
            details: performance.getEntriesByType('resource')
                .filter((entry) => entry.name.includes('/overview/observations')).length,
        })"""
    )
    assert report["marks"] == 0, report
    assert report["details"] == 0, report
    page.context.close()


def test_superseded_readiness_chain_never_marks_or_starts_details(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC15/AC22: a query committed during the readiness chain supersedes it.

    The first accepted summary starts a readiness chain. After its first
    readiness callback executes, the test commits a real filter change and
    holds the newer summary response. The stale chain must not emit the mark or
    start details for the newer view while it is still being accepted; once the
    newer response arrives, exactly one mark and one detail request belong to
    the new view.
    """
    page = open_page(chromium_browser)
    page.add_init_script(
        """(() => {
            window.__dataRequests = 0;
            window.__observationRequests = 0;
            window.__filterCommitted = false;
            window.__readyFirstRan = false;
            window.__readySecondRan = false;
            const original = window.fetch;
            window.fetch = (...args) => {
                const url = String(args[0]);
                if (url.includes('/overview/data')) window.__dataRequests += 1;
                if (url.includes('/overview/observations')) window.__observationRequests += 1;
                return original(...args);
            };
            const raf = window.requestAnimationFrame.bind(window);
            window.requestAnimationFrame = (callback) => raf((time) => {
                const phase = callback.__overviewPhase;
                callback(time);
                if (phase === 'ready-first') {
                    window.__readyFirstRan = true;
                    if (!window.__filterCommitted) {
                        window.__filterCommitted = true;
                        const select = document.querySelector('#filter-route');
                        select.value = 'Subcutaneous';
                        select.dispatchEvent(new Event('change', { bubbles: true }));
                        const form = document.querySelector('#overview-filters');
                        form.dispatchEvent(new Event('submit', {
                            bubbles: true, cancelable: true,
                        }));
                    }
                }
                if (phase === 'ready-second') window.__readySecondRan = true;
            });
        })();"""
    )
    held: list[Any] = []
    data_requests: list[str] = []

    def hold_second_summary(route: Any) -> None:
        data_requests.append(route.request.url)
        if len(data_requests) == 1:
            route.continue_()
        else:
            held.append(route)

    page.route("**/overview/data*", hold_second_summary)
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_function("() => window.__filterCommitted === true")
    page.wait_for_function("() => window.__dataRequests >= 2")
    page.wait_for_function("() => document.querySelector('#loading-overview') !== null")
    assert held, "the superseded chain issued no superseding summary request"
    # While the newer summary is held, the superseded chain must stay silent:
    # no mark and no observation request for the newer, not-yet-accepted view.
    held_report = page.evaluate(
        """() => ({
            marks: performance.getEntriesByName('overview-first-meaningful-view').length,
            observations: window.__observationRequests,
            readySecond: window.__readySecondRan,
        })"""
    )
    assert held_report["marks"] == 0, held_report
    assert held_report["observations"] == 0, held_report
    assert held_report["readySecond"] is False, held_report
    # Accept the newer summary; its own chain now legitimately marks and fetches.
    for route in held:
        route.continue_()
    page.wait_for_function(
        "() => performance.getEntriesByName('overview-first-meaningful-view').length === 1"
    )
    wait_details(page)
    page.wait_for_function(
        "() => document.querySelectorAll('#observations-table tbody tr').length === 4"
    )
    final = page.evaluate(
        """() => ({
            marks: performance.getEntriesByName('overview-first-meaningful-view').length,
            observations: window.__observationRequests,
            search: location.search,
        })"""
    )
    assert final["marks"] == 1, final
    assert final["observations"] == 1, final
    assert "route=Subcutaneous" in final["search"], final
    page.context.close()


def test_repeated_c2_bar_geometry_never_marks_or_starts_details(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC22: rendered geometry, not labels or metadata, proves the C2 view.

    The reviewer's counterexample replaces every drawn bar with one repeated
    rectangle while the exact class labels and the exact bin metadata stay
    untouched. The production readiness chain must therefore never emit the
    first-view mark and never start the observation request for that page.
    """
    page = open_page(chromium_browser)
    page.add_init_script(
        """(() => {
            const repeated = 'M 10 10 L 40 10 L 40 40 L 10 40 Z';
            let rewriting = false;
            const rewrite = () => {
                const chart = document.querySelector('#c2-chart');
                if (!chart) return;
                for (const node of chart.querySelectorAll('svg path')) {
                    const d = node.getAttribute('d');
                    if (d && /z/i.test(d) && d !== repeated) {
                        rewriting = true;
                        node.setAttribute('d', repeated);
                        rewriting = false;
                    }
                }
            };
            new MutationObserver(() => {
                if (rewriting) return;
                rewrite();
            }).observe(document, {
                childList: true,
                subtree: true,
                attributes: true,
                attributeFilter: ['d'],
            });
            window.__frames = 0;
            window.__observationRequests = 0;
            const fetchOriginal = window.fetch;
            window.fetch = (...args) => {
                if (String(args[0]).includes('/overview/observations'))
                    window.__observationRequests += 1;
                return fetchOriginal(...args);
            };
            const raf = window.requestAnimationFrame.bind(window);
            const tick = () => { window.__frames += 1; raf(tick); };
            raf(tick);
        })();"""
    )
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#c2-chart[data-c2-state='ready']")
    # The readiness chain gives up after 60 bounded attempts; well past that,
    # no mark and no detail request may exist.
    page.wait_for_function("() => window.__frames >= 90")
    report = page.evaluate(
        """() => {
            const chart = document.querySelector('#c2-chart');
            const bins = JSON.parse(chart.dataset.c2Bins || '[]');
            const bars = [...chart.querySelectorAll('svg path')].filter((node) =>
                /z/i.test(node.getAttribute('d') || '')
                && (node.getAttribute('fill') || '').toLowerCase() !== 'none');
            const labels = [...chart.querySelectorAll('svg text')]
                .map((node) => (node.textContent || '').trim());
            return {
                marks: performance.getEntriesByName('overview-first-meaningful-view').length,
                observations: window.__observationRequests,
                frames: window.__frames,
                bins,
                labels,
                bars: bars.length,
                identical: bars.length > 1
                    && new Set(bars.map((node) => node.getAttribute('d'))).size === 1,
            };
        }"""
    )
    assert report["marks"] == 0, report
    assert report["observations"] == 0, report
    assert report["bins"], report
    assert [entry["cohorts"] for entry in report["bins"]] == [
        1,
        0,
        1,
        2,
        0,
        0,
        1,
        0,
        0,
        0,
        1,
    ], report
    assert "zero" in report["labels"] and "90-100" in report["labels"], report
    assert report["bars"] >= 2 and report["identical"] is True, report
    page.context.close()


def test_wrong_count_c2_bar_geometry_never_marks_or_starts_details(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC22: a bar at another bin's height cannot prove its own bin.

    The labels and the exact bin metadata stay untouched while the tallest
    drawn bar takes the geometry of the shortest one. The production readiness
    chain must compare each rendered mark with its accepted bin value, so the
    wrong count can neither emit the first-view mark nor start the detail
    request.
    """
    page = open_page(chromium_browser)
    page.add_init_script(
        """(() => {
            let applied = false;
            const mutate = () => {
                if (applied) return;
                const chart = document.querySelector('#c2-chart');
                if (!chart) return;
                const bars = [...chart.querySelectorAll('svg path')].filter((node) => {
                    const d = node.getAttribute('d') || '';
                    const fill = (node.getAttribute('fill') || '').toLowerCase();
                    return /z/i.test(d) && fill !== 'none';
                });
                if (bars.length < 2) return;
                bars.sort((a, b) => a.getBBox().height - b.getBBox().height);
                const shortest = bars[0];
                const tallest = bars[bars.length - 1];
                const from = tallest.getBBox().height;
                const to = shortest.getBBox().height;
                if (!(from > to)) return;
                applied = true;
                window.__wrongCount = {from, to};
                tallest.setAttribute('d', shortest.getAttribute('d'));
            };
            new MutationObserver(mutate).observe(document, {
                childList: true,
                subtree: true,
                attributes: true,
                attributeFilter: ['d'],
            });
            window.__frames = 0;
            window.__observationRequests = 0;
            const fetchOriginal = window.fetch;
            window.fetch = (...args) => {
                if (String(args[0]).includes('/overview/observations'))
                    window.__observationRequests += 1;
                return fetchOriginal(...args);
            };
            const raf = window.requestAnimationFrame.bind(window);
            const tick = () => { window.__frames += 1; raf(tick); };
            raf(tick);
        })();"""
    )
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#c2-chart[data-c2-state='ready']")
    page.wait_for_function("() => window.__frames >= 90")
    report = page.evaluate(
        """() => {
            const chart = document.querySelector('#c2-chart');
            const bars = [...chart.querySelectorAll('svg path')]
                .filter((node) => {
                    const d = node.getAttribute('d') || '';
                    const fill = (node.getAttribute('fill') || '').toLowerCase();
                    return /z/i.test(d) && fill !== 'none';
                })
                .map((node) => node.getBBox().height);
            return {
                marks: performance.getEntriesByName('overview-first-meaningful-view').length,
                observations: window.__observationRequests,
                frames: window.__frames,
                bins: JSON.parse(chart.dataset.c2Bins || '[]'),
                labels: [...chart.querySelectorAll('svg text')]
                    .map((node) => (node.textContent || '').trim()),
                wrongCount: window.__wrongCount || null,
                maxHeight: bars.length ? Math.max(...bars) : null,
            };
        }"""
    )
    assert report["marks"] == 0, report
    assert report["observations"] == 0, report
    assert report["wrongCount"] is not None, report
    assert report["maxHeight"] < report["wrongCount"]["from"] - 1, report
    assert [entry["cohorts"] for entry in report["bins"]] == [
        1,
        0,
        1,
        2,
        0,
        0,
        1,
        0,
        0,
        0,
        1,
    ], report
    assert "zero" in report["labels"] and "90-100" in report["labels"], report
    page.context.close()


C2_GEOMETRY_PROBE_SCRIPT = """(() => {
  const mode = '__MODE__';
  window.__mutationReport = null;
  window.__observationRequests = 0;
  const fetchOriginal = window.fetch;
  window.fetch = (...args) => {
    if (String(args[0]).includes('/overview/observations'))
      window.__observationRequests += 1;
    return fetchOriginal(...args);
  };
  window.__frames = 0;
  const tick = () => { window.__frames += 1; requestAnimationFrame(tick); };
  requestAnimationFrame(tick);
  let applied = false;
  const snapshot = (bar) => {
    const rect = bar.getBoundingClientRect();
    return {left: rect.left, top: rect.top, width: rect.width, height: rect.height};
  };
  const attempt = () => {
    if (applied) return;
    const chart = document.querySelector('#c2-chart');
    if (!chart || !chart.dataset.c2Geometry) return;
    const svg = chart.querySelector('svg');
    if (!svg) return;
    const bars = [...svg.querySelectorAll('path')].filter((node) => {
      const d = node.getAttribute('d') || '';
      return /z/i.test(d) && (node.getAttribute('fill') || '').toLowerCase() !== 'none';
    });
    if (!bars.length) return;
    const positive = bars.filter((bar) => bar.getBoundingClientRect().height > 2);
    let report = null;
    if (mode === 'control' || mode === 'log-control') {
      report = {mode};
    } else if (mode === 'position') {
      if (!positive.length) return;
      const bar = positive[positive.length - 1];
      const before = snapshot(bar);
      const original = bar.getAttribute('transform');
      bar.setAttribute('transform',
        (original ? original + ' ' : '') + 'translate(38 0)');
      report = {mode, before, after: snapshot(bar)};
    } else if (mode === 'height') {
      if (!positive.length) return;
      const bar = positive[0];
      const before = snapshot(bar);
      bar.style.transformBox = 'fill-box';
      bar.style.transformOrigin = 'top';
      bar.style.transform = 'scaleY(0.5)';
      report = {mode, before, after: snapshot(bar)};
    } else if (mode === 'zero') {
      const geometry = JSON.parse(chart.dataset.c2Geometry || '[]');
      const zero = geometry.find((entry) => String(entry.cohorts) === '0'
        && typeof entry.x === 'number');
      if (!zero || !positive.length) return;
      const chartRect = chart.getBoundingClientRect();
      const source = positive[0];
      const rect = source.getBoundingClientRect();
      const centre = rect.left + rect.width / 2 - chartRect.left;
      const clone = source.cloneNode(true);
      clone.setAttribute('transform', 'translate(' + (zero.x - centre) + ' 0)');
      source.parentNode.appendChild(clone);
      const after = clone.getBoundingClientRect();
      report = {mode, zeroX: zero.x,
        markLeft: after.left - chartRect.left,
        markCentre: after.left + after.width / 2 - chartRect.left,
        markHeight: after.height};
    } else if (mode === 'fill-opacity') {
      if (!positive.length) return;
      const before = positive.map((bar) => {
        const style = getComputedStyle(bar);
        return {attr: bar.getAttribute('fill-opacity'), opacity: style.fillOpacity};
      });
      for (const bar of positive) bar.setAttribute('fill-opacity', '0');
      const after = positive.map((bar) => getComputedStyle(bar).fillOpacity);
      report = {mode, before, after, count: positive.length};
    } else if (mode === 'transparent-fill') {
      // Only the solid paint spelling changes: geometry, labels, accepted
      // metadata and KPIs stay untouched. Chromium resolves SVG
      // `fill="transparent"` to a zero-alpha colour, not the literal keyword.
      if (!positive.length) return;
      const before = positive.map((bar) => getComputedStyle(bar).fill);
      for (const bar of positive) bar.setAttribute('fill', 'transparent');
      const after = positive.map((bar) => getComputedStyle(bar).fill);
      report = {mode, before, after, count: positive.length};
    } else if (mode === 'log-zero') {
      const geometry = JSON.parse(chart.dataset.c2Geometry || '[]');
      const zeroIndex = geometry.findIndex((entry) => String(entry.cohorts) === '0');
      if (zeroIndex < 0 || !positive.length) return;
      const zero = geometry[zeroIndex];
      // The pinned pre-fix geometry may omit the log-zero x coordinate; the
      // category centres are evenly spaced, so interpolate it from the nearest
      // numeric neighbours to place the mark on the real accepted-zero class.
      let zeroX = typeof zero.x === 'number' ? zero.x : null;
      if (zeroX === null) {
        let before = null;
        let after = null;
        geometry.forEach((entry, index) => {
          if (typeof entry.x !== 'number') return;
          if (index < zeroIndex && (before === null
            || index > geometry.indexOf(before))) before = entry;
          if (index > zeroIndex && (after === null
            || index < geometry.indexOf(after))) after = entry;
        });
        if (before && after) {
          const span = geometry.indexOf(after) - geometry.indexOf(before);
          zeroX = before.x + (after.x - before.x) * (zeroIndex - geometry.indexOf(before)) / span;
        }
      }
      if (zeroX === null) return;
      const chartRect = chart.getBoundingClientRect();
      const source = positive[0];
      const rect = source.getBoundingClientRect();
      const centre = rect.left + rect.width / 2 - chartRect.left;
      const clone = source.cloneNode(true);
      clone.setAttribute('transform', 'translate(' + (zeroX - centre) + ' 0)');
      source.parentNode.appendChild(clone);
      const after = clone.getBoundingClientRect();
      report = {mode, zeroX,
        markLeft: after.left - chartRect.left,
        markCentre: after.left + after.width / 2 - chartRect.left,
        markHeight: after.height};
    }
    if (!report) return;
    applied = true;
    window.__mutationReport = report;
  };
  new MutationObserver(attempt).observe(document, {
    childList: true, subtree: true, attributes: true,
  });
  window.__tryMutation = attempt;
})();"""


def _run_c2_geometry_probe(browser: Any, origin: str, mode: str) -> dict[str, Any]:
    """Apply one C2 chart mutation before readiness and report the outcome."""
    context = browser.new_context(
        viewport=DESKTOP_VIEWPORT, color_scheme="light", java_script_enabled=True
    )
    page = context.new_page()
    page.add_init_script(FIRST_VIEW_PROBE_SCRIPT)
    page.add_init_script(C2_GEOMETRY_PROBE_SCRIPT.replace("__MODE__", mode))
    try:
        suffix = "?scale=log" if mode in ("log-zero", "log-control") else ""
        page.goto(f"{origin}/overview{suffix}", wait_until="load")
        page.wait_for_selector("#overview-content")
        page.wait_for_function("() => window.__mutationReport !== null", timeout=15000)
        page.evaluate("() => window.__tryMutation()")
        page.wait_for_function("() => window.__frames >= 120", timeout=20000)
        return page.evaluate(
            """() => {
                const chart = document.querySelector('#c2-chart');
                return {
                    report: window.__mutationReport,
                    marks: performance.getEntriesByName(
                        'overview-first-meaningful-view').length,
                    observations: window.__observationRequests,
                    state: window.__viewState(),
                    bins: JSON.parse((chart && chart.dataset.c2Bins) || '[]'),
                    labels: chart ? [...chart.querySelectorAll('svg text')]
                        .map((node) => (node.textContent || '').trim()) : [],
                };
            }"""
        )
    finally:
        context.close()


@pytest.mark.parametrize("mode", ["position", "height", "zero"])
def test_rendered_c2_geometry_rejects_displacement_height_and_zero_marks(
    chromium_browser: Any, overview_server: str, mode: str
) -> None:
    """AC22: the runtime mark/request and the public first-view predicate both
    compare each accepted bin with the *rendered* chart-relative bar position.

    The untouched control marks and requests once. A bar translated 38 CSS px,
    a bar whose height is halved about its top edge, and an unexpected positive
    mark on an accepted-zero bin each keep the path, labels and accepted bin
    metadata intact yet must neither mark nor start the detail request, and the
    public predicate must report the accepted chart as not populated.
    """
    control = _run_c2_geometry_probe(chromium_browser, overview_server, "control")
    assert control["marks"] == 1, control
    assert control["observations"] == 1, control
    assert control["state"]["ok"] is True, control["state"]
    assert control["state"]["chartPopulated"] is True, control["state"]

    mutated = _run_c2_geometry_probe(chromium_browser, overview_server, mode)
    report = mutated["report"]
    assert report["mode"] == mode, report
    if mode == "position":
        shift = report["after"]["left"] - report["before"]["left"]
        assert abs(shift - 38) <= 1.5, report
    elif mode == "height":
        assert abs(report["after"]["top"] - report["before"]["top"]) <= 1.5, report
        assert report["after"]["height"] <= report["before"]["height"] * 0.75, report
        assert (
            abs(
                (report["after"]["left"] + report["after"]["width"] / 2)
                - (report["before"]["left"] + report["before"]["width"] / 2)
            )
            <= 1.5
        ), report
    else:
        assert abs(report["markCentre"] - report["zeroX"]) <= 2.5, report
        assert report["markHeight"] > 2, report
    assert mutated["marks"] == 0, mutated
    assert mutated["observations"] == 0, mutated
    assert mutated["state"]["ok"] is False, mutated["state"]
    assert mutated["state"]["chartPopulated"] is False, mutated["state"]
    assert [entry["cohorts"] for entry in mutated["bins"]] == [
        1,
        0,
        1,
        2,
        0,
        0,
        1,
        0,
        0,
        0,
        1,
    ], mutated["bins"]
    assert "zero" in mutated["labels"] and "90-100" in mutated["labels"], mutated["labels"]


def _resolved_color_alpha(value: str) -> float:
    """Alpha channel of a resolved CSS colour, or 0 for none/transparent."""
    text = (value or "").strip().lower()
    if not text or text in {"none", "transparent"}:
        return 0.0
    match = re.match(r"^(?:rgba?|hsla?)\(([^)]*)\)$", text)
    if not match:
        return 1.0
    parts = [part for part in re.split(r"[,\s/]+", match.group(1).strip()) if part]
    if len(parts) >= 4:
        try:
            return float(parts[3])
        except ValueError:
            return 1.0
    return 1.0


@pytest.mark.parametrize("mode", ["fill-opacity", "transparent-fill", "log-zero"])
def test_c2_readiness_rejects_unpainted_bars_and_log_zero_marks(
    chromium_browser: Any, overview_server: str, mode: str
) -> None:
    """AC22: readiness requires effectively painted bars and rejects a positive
    mark on an accepted-zero class on a log axis.

    For `fill-opacity` every positive bar keeps its exact geometry but is made
    transparent; for `transparent-fill` only the solid paint spelling changes to
    an SVG `transparent` fill that Chromium resolves to a zero-alpha colour; for
    `log-zero` a visible positive bar is centred on the accepted-zero `0-10`
    category at `?scale=log`. None may produce a first-view mark or an
    observation request, and the public predicate must report the chart as not
    populated.
    """
    control_mode = "log-control" if mode == "log-zero" else "control"
    control = _run_c2_geometry_probe(chromium_browser, overview_server, control_mode)
    assert control["marks"] == 1, control
    assert control["observations"] == 1, control
    assert control["state"]["ok"] is True, control["state"]
    assert control["state"]["chartPopulated"] is True, control["state"]

    mutated = _run_c2_geometry_probe(chromium_browser, overview_server, mode)
    report = mutated["report"]
    assert report["mode"] == mode, report
    if mode == "fill-opacity":
        assert report["count"] >= 4, report
        assert all(float(opacity) == 0 for opacity in report["after"]), report
    elif mode == "transparent-fill":
        assert report["count"] >= 4, report
        # The mutation kept the resolved fill a solid colour but with zero
        # alpha; the branching must be on that resolved alpha, not a literal
        # `transparent` spelling.
        assert all(_resolved_color_alpha(value) == 0 for value in report["after"]), report
    else:
        assert abs(report["markCentre"] - report["zeroX"]) <= 2.5, report
        assert report["markHeight"] > 2, report
    assert mutated["marks"] == 0, mutated
    assert mutated["observations"] == 0, mutated
    assert mutated["state"]["ok"] is False, mutated["state"]
    assert mutated["state"]["chartPopulated"] is False, mutated["state"]


def test_log_scale_first_view_accepts_zero_and_minimum_bins(
    playwright_instance: Any, chromium_browser: Any, overview_server: str
) -> None:
    """AC22: a log C2 axis passes on its real marks, including zero classes.

    Zero-count classes have no drawable value on a log axis and must not be
    required as bars, while every non-zero class still needs its own matching
    rendered bar before the mark and the detail request.
    """
    elapsed = _measure_first_view(
        chromium_browser,
        playwright_instance,
        overview_server,
        "desktop-chromium",
        search="?scale=log",
    )
    assert elapsed > 0


@pytest.mark.parametrize("profile", ["desktop-chromium", "android-chromium"])
def test_first_view_p95_stays_within_the_profiles_budget(
    playwright_instance: Any, chromium_browser: Any, overview_server: str, profile: str
) -> None:
    """AC22: 20 fresh-context samples per profile, nearest-rank p95 <= 2.5 s."""
    # One unrecorded warm navigation; the first cold run is diagnostic only.
    _measure_first_view(chromium_browser, playwright_instance, overview_server, profile)
    samples = [
        _measure_first_view(chromium_browser, playwright_instance, overview_server, profile)
        for _ in range(FIRST_VIEW_SAMPLES)
    ]
    p95 = _nearest_rank_p95(samples)
    evidence = {
        "profile": profile,
        "samples": len(samples),
        "p95_ms": round(p95, 1),
        "max_ms": round(max(samples), 1),
        "budget_ms": FIRST_VIEW_BUDGET_MS,
    }
    # `pytest -q` captures stdout on pass, so the numeric per-profile evidence
    # is also emitted as a warning summary line that the pinned CI log keeps.
    warnings.warn("FIRST-VIEW p95 " + json.dumps(evidence, sort_keys=True), stacklevel=1)
    assert p95 <= FIRST_VIEW_BUDGET_MS, f"{profile} first-view p95 {p95:.1f} ms"


# ---------------------------------------------------------------------------
# Spec 004 revision 5, slice 1: disclosures, C2 fallback and cohort paging
# ---------------------------------------------------------------------------


FIFTY_ONE_REFS = list(range(1, 52))
CONTROLLED_BASELINE_REFS = [101, 102]


def _controlled_key(ref: int) -> str:
    """One controlled, independently defined cohort label."""
    return f"CTRL-{ref:03d} · ARM-{ref:03d} · TARGET-{ref:03d}"


def _canonical_search(**params: str) -> str:
    """The app's canonical query spelling for the accepted parameters."""
    order = [
        "indication",
        "route",
        "modality",
        "species",
        "randomized",
        "year",
        "ada_bin",
        "baseline",
        "has_assay",
        "hide_small",
        "scale",
    ]
    defaults = {"baseline": "0", "has_assay": "", "hide_small": "0", "scale": "linear"}
    pairs = [
        (name, params[name])
        for name in order
        if name in params and params[name] and params[name] != defaults.get(name, "")
    ]
    return f"?{urlencode(pairs)}" if pairs else ""


def _controlled_href(ref: int) -> str:
    return f"https://example.test/source/{ref}"


def _fifty_one_summary_body(summary: dict[str, Any], refs: list[int]) -> dict[str, Any]:
    """Rewrite one summary body to expose the controlled ordered references."""
    refs = list(refs)
    summary["state"] = "ready"
    summary["plot_points"] = {
        "ref": refs,
        "rate_pct": [float(10 + (ref % 41)) for ref in refs],
        "small": [False for _ in refs],
    }
    if summary["panels"]["c7"]["baseline"] is not None:
        summary["panels"]["c7"]["baseline"] = {
            "cohorts": len(CONTROLLED_BASELINE_REFS),
            "observations": list(CONTROLLED_BASELINE_REFS),
        }
    summary["panels"]["c1"]["cohorts"] = len(refs)
    return summary


def _fifty_one_observations(origin: str) -> dict[str, Any]:
    """Return distinct, ordered controlled observation rows.

    Every exposed reference gets its own trial/arm/target identity and source
    destination, and the two naive baseline references live in the same
    snapshot but never in the exposed membership.
    """
    template = _observation_payload(origin)
    refs = [*FIFTY_ONE_REFS, *CONTROLLED_BASELINE_REFS]
    rate = {ref: float(10 + (ref % 41)) for ref in refs}
    values: list[dict[str, Any]] = []
    for ref in refs:
        values.append(
            {
                "source_index": ref,
                "x": 10 + (ref % 20),
                "n": 100 + ref,
                "trial_id": f"CTRL-{ref:03d}",
                "arm_id": f"ARM-{ref:03d}",
                "ada_target": f"TARGET-{ref:03d}",
                "inn": f"INN-{ref % 3}",
                "source_type": "Journal Article",
                "source_identifier": f"SRC-{ref:03d}",
                "source_href": _controlled_href(ref),
                "exposure": "naive" if ref in CONTROLLED_BASELINE_REFS else "exposed",
                "rate_pct": rate[ref],
                "wilson_lo_pct": max(0.0, rate[ref] - 5.0),
                "wilson_hi_pct": min(100.0, rate[ref] + 5.0),
                "source_rate_pct": None,
                "discrepancy_pp": None,
                "small": False,
            }
        )
    columns: dict[str, list[Any]] = {}
    dictionaries: dict[str, list[str]] = {}
    for name in template["columns"]:
        if name in template["dictionaries"]:
            texts = [value[name] for value in values]
            dictionary = sorted(set(texts))
            index = {text: position for position, text in enumerate(dictionary)}
            dictionaries[name] = dictionary
            columns[name] = [index[text] for text in texts]
        else:
            columns[name] = [value[name] for value in values]
    return {
        "observation_version": template["observation_version"],
        "dataset_version": template["dataset_version"],
        "rows": len(values),
        "dictionaries": dictionaries,
        "columns": columns,
    }


#: Distinct, known membership per ADA frequency class for the chart contract.
#: Every exercised bin accepts its own disjoint exposed cohorts, so a Filter or
#: Clear that keeps the right chip and URL but returns the wrong rows cannot
#: pass the assertion.
CHART_BIN_MEMBERS: dict[str, list[int]] = {
    "zero": [3, 7, 11],
    "0-10": [12, 18, 24],
    "10-20": [31, 37, 43],
    "20-30": [5, 9, 15],
    "30-40": [21, 27, 33],
    "40-50": [2, 8, 14],
    "50-60": [26, 32, 38],
    "60-70": [4, 10, 16],
    "70-80": [22, 28, 34],
    "80-90": [6, 13, 19],
    "90-100": [23, 29, 35],
}


def _install_fifty_one_routes(
    page: Any, origin: str, bin_members: dict[str, list[int]] | None = None
) -> None:
    served_observations = json.dumps(_fifty_one_observations(origin))

    def summary_handler(route: Any) -> None:
        # Rewrite the real response for this exact request so the canonical
        # query echo keeps matching a changed query in the reset scenario. A
        # narrowed ada_bin=zero request gets a smaller result from the same
        # controlled snapshot, which is still large enough to page. When
        # `bin_members` is supplied, every class accepts only its own known
        # cohorts so Filter and Clear have observable membership.
        response = route.fetch()
        body = response.json()
        query = urlsplit(route.request.url).query
        params = parse_qs(query)
        selected = (params.get("ada_bin") or [None])[0]
        if bin_members is not None:
            refs = bin_members.get(selected, FIFTY_ONE_REFS) if selected else FIFTY_ONE_REFS
        else:
            refs = [3, 7, 11] if selected == "zero" else FIFTY_ONE_REFS
        body = _fifty_one_summary_body(body, refs)
        if bin_members is not None:
            body["panels"]["c2"]["bins"] = [
                {
                    **bin_entry,
                    "observations": list(bin_members.get(bin_entry["key"], [])),
                    "cohorts": len(bin_members.get(bin_entry["key"], [])),
                }
                for bin_entry in body["panels"]["c2"]["bins"]
            ]
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    def observations_handler(route: Any) -> None:
        route.fulfill(status=200, content_type="application/json", body=served_observations)

    page.route("**/overview/data*", summary_handler)
    page.route("**/overview/observations*", observations_handler)


def test_chart_data_disclosures_start_closed_and_reveal_tables(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC23: chart-data disclosures start closed and mount no hidden rows."""
    page = open_page(chromium_browser)
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#overview-content", state="attached")
    page.wait_for_selector("#c2-chart[data-c2-state='ready']")
    # Every chart-data disclosure is closed and therefore hosts no rows at all.
    assert page.locator("details.chart-data[open]").count() == 0
    assert page.locator("#c2-table").count() == 0
    assert page.locator("#panel-c3 table").count() == 0
    assert page.locator("#c4-across-data table").count() == 0
    assert page.locator("#c4-contrasts-data table").count() == 0
    assert page.locator("#c5-table").count() == 0
    assert page.locator("#c2-data button").count() == 0
    assert page.locator("#c5-table").count() == 0
    # The chart itself is the visible evidence while the disclosure is closed.
    assert page.locator("#c2-chart[data-c2-bins]").count() == 1

    # Keyboard activation opens the native disclosure and mounts its exact rows.
    page.locator("#c2-data > summary").focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("#c2-table")
    assert page.locator("#c2-data").get_attribute("open") is not None
    assert page.locator("#c2-table caption").count() == 1
    assert page.locator('#c2-table thead th[scope="col"]').count() == 4
    assert page.locator("#c2-table tbody tr").count() == 11
    assert page.locator("#c2-table tbody th[scope='row']").count() == 11

    # Closing it again removes the rows, not just their visibility.
    page.locator("#c2-data > summary").click()
    page.wait_for_selector("#c2-table", state="detached")
    assert page.locator("#c2-table").count() == 0
    page.context.close()


def test_chart_data_disclosure_opens_by_touch(
    playwright_instance: Any, chromium_browser: Any, overview_server: str
) -> None:
    """AC23: a native chart-data disclosure is reachable by touch on a phone."""
    page = phone_page(playwright_instance, chromium_browser, "chromium")
    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#overview-content", state="attached")
    page.wait_for_selector("#c2-chart[data-c2-state='ready']")
    assert page.locator("#c2-table").count() == 0
    touch_edge_activate(page, "#c2-data > summary")
    page.wait_for_selector("#c2-table")
    assert page.locator("#c2-data").get_attribute("open") is not None
    assert page.locator("#c2-table tbody tr").count() == 11
    page.context.close()


def test_c2_chart_failure_shows_exact_visible_bin_list_without_disclosure(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC22/AC23: a failed C2 chart falls back to exact visible bin evidence."""
    summary = _summary_payload(overview_server)
    bins = summary["panels"]["c2"]["bins"]
    page = open_page(chromium_browser)
    page.add_init_script(
        """(() => {
            const native = Node.prototype.appendChild;
            Node.prototype.appendChild = function (child) {
                if (this instanceof Element && this.closest
                    && this.closest('#c2-chart')) {
                    throw new Error('forced C2 chart initialisation failure');
                }
                return native.call(this, child);
            };
        })();"""
    )
    page.goto(f"{overview_server}/overview", wait_until="load")
    fallback = page.locator("#c2-fallback")
    fallback.wait_for()
    items = fallback.locator("li")
    assert items.count() == len(bins)
    assert [item.get_attribute("data-c2-bin") for item in items.all()] == [
        bin_entry["key"] for bin_entry in bins
    ]
    assert [item.get_attribute("data-c2-count") for item in items.all()] == [
        str(bin_entry["cohorts"]) for bin_entry in bins
    ]
    assert [item.inner_text().strip() for item in items.all()] == [
        f"{bin_entry['key']}: {bin_entry['cohorts']} cohorts" for bin_entry in bins
    ]
    assert all(item.is_visible() for item in items.all())
    # The failed chart's empty image host is removed, and no hidden table
    # evidence is left behind.
    assert page.locator("#c2-chart").count() == 0
    assert page.locator("#c2-data[open]").count() == 0
    assert page.locator("#c2-table").count() == 0
    # The inherited two-stage mark and detail request still start from the
    # visible fallback, with no disclosure interaction.
    page.wait_for_function(
        "() => performance.getEntriesByName('overview-first-meaningful-view').length === 1"
    )
    page.wait_for_selector("#observations-table")
    page.context.close()


def test_c2_fallback_passes_the_same_first_view_protocol(
    playwright_instance: Any, chromium_browser: Any, overview_server: str
) -> None:
    """AC22/AC23: the visible fallback is proven by the same generation,
    adjacent-frame and fetch-order protocol as the populated chart, including
    wrong/empty/hidden fallback negative controls."""
    elapsed = _measure_first_view(
        chromium_browser,
        playwright_instance,
        overview_server,
        "desktop-chromium",
        force_fallback=True,
        expect_fallback=True,
    )
    assert elapsed > 0, elapsed


def test_observations_pager_shows_exact_25_25_1_without_extra_requests(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC24: distinct ordered cohorts page 25/25/1 locally with an exact
    announcement, focus continuity, no history and no extra requests."""
    page = open_page(chromium_browser)
    starts: list[str] = []
    page.on("request", lambda request: starts.append(request.url))
    _install_fifty_one_routes(page, overview_server)
    page.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
    # Do not use the helper that opens every disclosure: the baseline must be
    # observed closed before any interaction.
    page.wait_for_selector("#observations-table")
    page.wait_for_selector("#observations-pager")
    status = page.locator("#observations-page-status")
    assert page.locator("#baseline-data").get_attribute("open") is None
    assert page.locator("#baseline-table").count() == 0

    def assert_rows(refs: list[int]) -> None:
        rows = page.locator("#observations-table tbody tr")
        assert rows.count() == len(refs), (refs, rows.count())
        for row, ref in zip(rows.all(), refs, strict=True):
            assert row.get_attribute("data-ref") == str(ref)
            assert row.locator("th").inner_text().strip() == _controlled_key(ref)
            anchor = row.locator("a")
            assert anchor.count() == 1
            assert anchor.get_attribute("href") == _controlled_href(ref)
            assert anchor.get_attribute("target") == "_blank"

    assert_rows(FIFTY_ONE_REFS[:25])
    assert status.inner_text() == "Showing cohorts 1–25 of 51. Page 1 of 3."
    assert "Exposed cohort details" in page.locator("#panel-details").inner_text()
    assert page.locator("#observations-prev").is_disabled()
    assert not page.locator("#observations-next").is_disabled()
    history_length = page.evaluate("() => history.length")
    url_before = page.url
    assert len([url for url in starts if "/overview/data" in url]) == 1
    assert len([url for url in starts if "/overview/observations" in url]) == 1

    page.locator("#observations-next").click()
    page.wait_for_function(
        "() => document.querySelectorAll('#observations-table tbody tr').length === 25"
    )
    assert_rows(FIFTY_ONE_REFS[25:50])
    assert status.inner_text() == "Showing cohorts 26–50 of 51. Page 2 of 3."
    assert page.evaluate("() => document.activeElement.id") == "observations-page-status"
    assert not page.locator("#observations-prev").is_disabled()

    page.locator("#observations-next").click()
    page.wait_for_function(
        "() => document.querySelectorAll('#observations-table tbody tr').length === 1"
    )
    assert_rows(FIFTY_ONE_REFS[50:])
    assert status.inner_text() == "Showing cohorts 51–51 of 51. Page 3 of 3."
    assert page.locator("#observations-next").is_disabled()
    assert not page.locator("#observations-prev").is_disabled()

    # The backward direction keeps the same exact identities and destinations.
    page.locator("#observations-prev").click()
    page.wait_for_function(
        "() => document.querySelectorAll('#observations-table tbody tr').length === 25"
    )
    assert_rows(FIFTY_ONE_REFS[25:50])
    assert status.inner_text() == "Showing cohorts 26–50 of 51. Page 2 of 3."
    page.locator("#observations-prev").click()
    page.wait_for_function(
        "() => document.querySelectorAll('#observations-table tbody tr').length === 25"
    )
    assert_rows(FIFTY_ONE_REFS[:25])
    assert status.inner_text() == "Showing cohorts 1–25 of 51. Page 1 of 3."
    assert "Exposed cohort details" in page.locator("#panel-details").inner_text()

    # Paging is local: no extra summary or observation request and no history.
    assert len([url for url in starts if "/overview/data" in url]) == 1
    assert len([url for url in starts if "/overview/observations" in url]) == 1
    assert page.evaluate("() => history.length") == history_length
    assert page.url == url_before

    # A separately closed naive baseline is not part of the exposed pager and
    # carries its own exact identities and fixed source destinations.
    page.locator("#baseline-data > summary").focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("#baseline-table")
    baseline_rows = page.locator("#baseline-table tbody tr")
    assert baseline_rows.count() == len(CONTROLLED_BASELINE_REFS)
    for row, ref in zip(baseline_rows.all(), CONTROLLED_BASELINE_REFS, strict=True):
        assert row.locator("th").inner_text().strip() == _controlled_key(ref)
        assert row.locator("a").get_attribute("href") == _controlled_href(ref)
    assert page.locator("#observations-table tbody tr").count() == 25

    # A narrowed same-snapshot result is a single page with exact membership.
    page.select_option("#filter-ada-bin", "zero")
    page.click("#apply-overview-filters")
    page.wait_for_function("() => window.location.search.includes('ada_bin=zero')")
    page.wait_for_selector("#observations-table")
    assert_rows([3, 7, 11])
    assert page.locator("#observations-page-status").inner_text() == (
        "Showing cohorts 1–3 of 3. Page 1 of 1."
    )
    assert page.locator("#observations-pager").count() == 0
    assert len([url for url in starts if "/overview/data" in url]) == 2
    assert len([url for url in starts if "/overview/observations" in url]) == 1
    page.context.close()

    # Pending and failed detail states expose no pager or page status, so the
    # local page cannot claim a range before membership is known.
    for mode in ("pending", "failed"):
        other = open_page(chromium_browser)
        held: list[Any] = []
        _install_fifty_one_routes(other, overview_server)
        if mode == "pending":
            other.route("**/overview/observations*", _hold_routes(held))
        else:
            other.route("**/overview/observations*", lambda route: route.abort("failed"))
        other.goto(f"{overview_server}/overview", wait_until="load")
        other.wait_for_selector(
            "#loading-observations" if mode == "pending" else "#observations-retry"
        )
        assert other.locator("#observations-table").count() == 0
        assert other.locator("#observations-page-status").count() == 0
        assert other.locator("#observations-pager").count() == 0
        assert other.locator("#baseline-data").count() == 0
        other.context.close()


def test_phone_pager_hit_targets_with_fifty_one_rows(
    playwright_instance: Any, chromium_browser: Any, overview_server: str
) -> None:
    """AC24: at a measured 390 CSS px, both enabled pager controls are real
    44 x 44 hit targets, not just names in a selector list.

    The default fixture renders six rows and therefore no pager at all; this
    exercises the 51-ref fixture on the phone profile on page two, where both
    the previous and next controls are rendered and enabled.
    """
    page = phone_page(playwright_instance, chromium_browser, "chromium")
    assert page.viewport_size == PHONE_VIEWPORT, page.viewport_size
    _install_fifty_one_routes(page, overview_server)
    page.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
    page.wait_for_selector("#observations-pager")
    page.locator("#observations-next").click()
    page.wait_for_function(
        """() => document.querySelectorAll('#observations-table tbody tr').length === 25
            && (document.querySelector('#observations-page-status')?.textContent || '')
                .includes('Page 2 of 3')"""
    )
    previous = page.locator("#observations-prev")
    following = page.locator("#observations-next")
    assert previous.is_visible() and following.is_visible()
    assert not previous.is_disabled() and not following.is_disabled()
    small = undersized_controls(page, ("#observations-prev", "#observations-next"))
    assert small == [], small
    offenders = hit_test_offenders(page, ("#observations-prev", "#observations-next"))
    assert offenders == [], offenders
    # Both inset edges page the local view in each direction.
    touch_edge_activate(page, "#observations-next")
    page.wait_for_function(
        """() => (document.querySelector('#observations-page-status')?.textContent || '')
            .includes('Page 3 of 3')"""
    )
    touch_edge_activate(page, "#observations-prev")
    page.wait_for_function(
        """() => (document.querySelector('#observations-page-status')?.textContent || '')
            .includes('Page 2 of 3')"""
    )
    page.context.close()


def test_phone_pager_brings_heading_and_range_back_into_view(
    playwright_instance: Any, chromium_browser: Any, overview_server: str
) -> None:
    """AC24: paging keeps the table heading and the new range in view, with
    focus still on the live status.

    On the 51-ref fixture at 390 CSS px the pager and status can be visible
    while the `Exposed cohort details` heading is above the viewport. Tapping
    Next must bring the heading back, keep it and the range in view, and leave
    focus on the status so the new range is announced once. Paging stays local:
    no request and no history entry.
    """
    page = phone_page(playwright_instance, chromium_browser, "chromium")
    assert page.viewport_size == PHONE_VIEWPORT, page.viewport_size
    _install_fifty_one_routes(page, overview_server)
    page.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
    page.wait_for_selector("#observations-pager")
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    page.evaluate(
        """() => {
            const heading = document.querySelector('#observations-heading');
            const rect = heading.getBoundingClientRect();
            const top = window.scrollY + rect.bottom + 15;
            window.scrollTo(0, top);
        }"""
    )
    before = page.evaluate(
        """() => {
            const box = (selector) => {
                const rect = document.querySelector(selector).getBoundingClientRect();
                return {top: rect.top, bottom: rect.bottom};
            };
            return {
                height: window.innerHeight,
                heading: box('#observations-heading'),
                status: box('#observations-page-status'),
                next: box('#observations-next'),
                history: history.length,
                href: window.location.href,
            };
        }"""
    )
    # Precondition: the range and Next are visible while the heading is above.
    assert before["heading"]["bottom"] <= 0, before
    assert 0 <= before["status"]["top"] < before["height"], before
    assert 0 <= before["next"]["top"] < before["next"]["bottom"] <= before["height"], before
    box = page.locator("#observations-next").bounding_box()
    assert box is not None
    page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.wait_for_function(
        """() => (document.querySelector('#observations-page-status')?.textContent || '')
            .includes('Page 2 of 3')"""
    )
    after = page.evaluate(
        """() => {
            const box = (selector) => {
                const rect = document.querySelector(selector).getBoundingClientRect();
                return {top: rect.top, bottom: rect.bottom};
            };
            return {
                height: window.innerHeight,
                heading: box('#observations-heading'),
                status: box('#observations-page-status'),
                active: document.activeElement ? document.activeElement.id : null,
                statusText: document.querySelector('#observations-page-status').textContent,
                statusCount: document.querySelectorAll('#observations-page-status').length,
                history: history.length,
                href: window.location.href,
                rows: document.querySelectorAll('#observations-table tbody tr').length,
            };
        }"""
    )
    assert after["heading"]["top"] >= -1, after
    assert after["heading"]["bottom"] <= after["height"], after
    assert 0 <= after["status"]["top"] < after["height"], after
    assert after["active"] == "observations-page-status", after
    assert after["rows"] == 25, after
    assert "Showing cohorts 26–50 of 51" in after["statusText"], after
    assert after["statusText"].strip().count("Page 2 of 3") == 1, after
    assert after["statusCount"] == 1, after
    assert after["history"] == before["history"], (before, after)
    assert after["href"] == before["href"], (before, after)
    assert requests == [], requests
    page.context.close()


def test_observation_page_reset_only_for_committed_navigation(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC23/AC24: disclosures close only for a changed committed query; the
    local page survives anchor-only movement and fragment traversal."""
    page = open_page(chromium_browser)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    _install_fifty_one_routes(page, overview_server)
    page.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
    page.wait_for_selector("#observations-table")
    page.wait_for_selector("#observations-pager")
    page.locator("#observations-next").click()
    page.wait_for_function(
        "() => document.querySelectorAll('#observations-table tbody tr').length === 25"
    )
    assert "Page 2 of 3" in page.locator("#observations-page-status").inner_text()

    # Open every disclosure family the changed-query boundary must close.
    for selector in (
        "#c2-data > summary",
        "#c4-across-data > summary",
        "#c4-contrasts-data > summary",
        "#c5-data > summary",
        "#c5-table .c5-year-details > summary",
        "#baseline-data > summary",
    ):
        page.locator(selector).first.click()
    page.wait_for_selector("#c2-table")
    page.wait_for_selector("#baseline-table")
    page.wait_for_selector("#c5-table .c5-year-details[open]")
    assert page.locator("#c4-across-data[open]").count() == 1
    assert page.locator("#c4-contrasts-data[open]").count() == 1

    # Anchor-only address movement does not commit a new query: the page and
    # the open disclosures are retained. A real native fragment navigation
    # fires popstate with an unchanged search and must not fetch or reset.
    page.evaluate("() => { window.location.hash = 'panel-c5'; }")
    page.wait_for_function("() => window.location.hash === '#panel-c5'")
    assert "Page 2 of 3" in page.locator("#observations-page-status").inner_text()
    assert page.locator("#c2-data[open]").count() == 1
    assert page.locator("#baseline-data[open]").count() == 1
    assert page.locator("#c5-table .c5-year-details[open]").count() == 1

    # Traversal between fragment entries of the same query keeps the same
    # state; the route handlers may fetch neither summary nor observations.
    data_before = len([url for url in requests if "/overview/data" in url])
    observations_before = len([url for url in requests if "/overview/observations" in url])
    page.go_back()
    page.wait_for_function("() => window.location.hash === ''")
    assert "Page 2 of 3" in page.locator("#observations-page-status").inner_text()
    assert page.locator("#c2-data[open]").count() == 1
    page.go_forward()
    page.wait_for_function("() => window.location.hash === '#panel-c5'")
    assert "Page 2 of 3" in page.locator("#observations-page-status").inner_text()
    assert page.locator("#baseline-data[open]").count() == 1
    assert len([url for url in requests if "/overview/data" in url]) == data_before
    assert len([url for url in requests if "/overview/observations" in url]) == (
        observations_before
    )

    # A draft filter edit is not committed either.
    page.select_option("#filter-scale", "log")
    assert "Page 2 of 3" in page.locator("#observations-page-status").inner_text()

    # Applying a changed query commits it, closes every disclosure and starts
    # the local pager again on page one.
    page.click("#apply-overview-filters")
    page.wait_for_function(
        "() => new URLSearchParams(window.location.search).get('scale') === 'log'"
    )
    page.wait_for_selector("#c2-chart[data-c2-state='ready']")
    assert page.locator("details.chart-data[open]").count() == 0
    assert page.locator(".c5-year-details[open]").count() == 0
    page.wait_for_selector("#observations-pager")
    assert "Page 1 of 3" in page.locator("#observations-page-status").inner_text()

    # Paging again, then traversing query history, resets to the first page.
    page.locator("#observations-next").click()
    page.wait_for_function(
        "() => document.querySelectorAll('#observations-table tbody tr').length === 25"
    )
    assert "Page 2 of 3" in page.locator("#observations-page-status").inner_text()
    page.go_back()
    page.wait_for_selector("#observations-pager")
    assert "Page 1 of 3" in page.locator("#observations-page-status").inner_text()

    # A reload returns to the first page as well.
    page.locator("#observations-next").click()
    page.wait_for_function(
        "() => document.querySelectorAll('#observations-table tbody tr').length === 25"
    )
    page.reload(wait_until="load")
    wait_details(page)
    page.wait_for_selector("#observations-pager")
    assert "Page 1 of 3" in page.locator("#observations-page-status").inner_text()
    page.context.close()


def test_one_page_hides_the_pager_but_keeps_the_status(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC24: a single local page has no pager controls and an exact status."""
    page = open_page(chromium_browser)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_details(page)
    assert page.locator("#observations-pager").count() == 0
    status = page.locator("#observations-page-status").inner_text()
    assert status == "Showing cohorts 1–6 of 6. Page 1 of 1."
    assert page.locator("#observations-table tbody tr").count() == 6
    page.context.close()


def test_empty_and_ready_baseline_disclosures_both_start_closed(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC23/AC24: both baseline disclosure variants begin closed with no rows
    and reveal the separate naive baseline only on request."""
    page = open_page(chromium_browser)
    page.goto(f"{overview_server}/overview?baseline=1&ada_bin=10-20&year=2001", wait_until="load")
    page.wait_for_selector("#overview-empty")
    page.wait_for_selector("#baseline-data-empty")
    assert page.locator("#baseline-data-empty").get_attribute("open") is None
    assert page.locator("#baseline-table-empty").count() == 0
    page.locator("#baseline-data-empty > summary").focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("#baseline-table-empty")
    assert page.locator("#baseline-table-empty tbody tr").count() > 0
    page.context.close()


# ---------------------------------------------------------------------------
# Spec 004 revision 5, slice 2: sticky section navigation and filter drafts
# ---------------------------------------------------------------------------


SECTION_IDS = [f"panel-c{i}" for i in range(1, 8)]
SECTION_LABELS = [
    "C1 Scope",
    "C2 ADA",
    "C3 Context",
    "C4 Comparisons",
    "C5 Year",
    "C6 Gaps",
    "C7 Filters",
]


def _rect(page: Any, selector: str) -> dict[str, Any]:
    box = page.locator(selector).first.bounding_box()
    assert box is not None, selector
    return box


def _api_urls(requests: Sequence[str]) -> list[str]:
    return [url for url in requests if "/overview/data" in url or "/overview/observations" in url]


def _summary_requests(requests: Sequence[str]) -> list[str]:
    return [url for url in requests if "/overview/data" in url]


def _active_element_id(page: Any) -> str:
    return page.evaluate("() => document.activeElement?.id || ''")


def _hint_text(page: Any) -> str:
    """Return the polite pending-change text of the always-mounted status region.

    AC27 keeps one role=status node mounted from the moment the form is shown,
    so an edit updates an established live region instead of inserting a new
    one. The node is empty exactly when the canonical draft matches the
    committed query.
    """
    hint = page.locator("#filters-pending-change")
    assert hint.count() == 1, "the pending-change status region must stay mounted"
    assert hint.get_attribute("role") == "status"
    return hint.inner_text().strip()


def _wait_hint(page: Any, text: str = "Changes not applied") -> None:
    """Wait until the established status region shows exactly `text`."""
    page.wait_for_function(
        "(text) => document.querySelector('#filters-pending-change')?.textContent === text",
        arg=text,
    )


def _heading_below_sticky_row(page: Any, heading_id: str) -> dict[str, Any]:
    report = page.evaluate(
        """(id) => {
            const heading = document.getElementById(id);
            const nav = document.getElementById('overview-sections');
            if (!heading || !nav) return null;
            const h = heading.getBoundingClientRect();
            const n = nav.getBoundingClientRect();
            return {
                top: h.top,
                navBottom: n.bottom,
                inView: h.top >= n.bottom - 1 && h.top < window.innerHeight - 8,
            };
        }""",
        heading_id,
    )
    assert report is not None, heading_id
    return report


def _pager_rows(page: Any) -> list[str]:
    return [text.strip() for text in page.locator("#observations-table tbody th").all_inner_texts()]


def _all_observation_refs(page: Any) -> list[int]:
    """Return the exact ordered exposed membership across every pager page.

    Reads the public table by driving the real pager controls, so a wrong
    accepted cohort list cannot pass just because the totals look right.
    """
    page.wait_for_selector("#observations-table")
    page.wait_for_function(
        "() => document.querySelectorAll('#observations-table tbody tr').length > 0"
    )

    def current_refs() -> list[int]:
        return [
            int(value)
            for value in page.locator("#observations-table tbody tr").evaluate_all(
                "rows => rows.map((row) => row.dataset.ref)"
            )
        ]

    def status_text() -> str:
        return page.evaluate(
            "() => document.querySelector('#observations-page-status')?.textContent ?? ''"
        )

    # Normalise to the first page.
    while True:
        previous = page.locator("#observations-prev")
        if previous.count() == 0 or previous.is_disabled():
            break
        before = status_text()
        previous.click()
        page.wait_for_function(
            "(before) => document.getElementById('observations-page-status')"
            "?.textContent !== before",
            arg=before,
        )
    refs: list[int] = []
    while True:
        refs.extend(current_refs())
        following = page.locator("#observations-next")
        if following.count() == 0 or following.is_disabled():
            break
        before = status_text()
        following.click()
        page.wait_for_function(
            "(before) => document.getElementById('observations-page-status')"
            "?.textContent !== before",
            arg=before,
        )
    return refs


def _page_two_rows() -> list[str]:
    """Exact ordered membership of the second 25-row observation page."""
    return [_controlled_key(ref) for ref in FIFTY_ONE_REFS[25:50]]


def sized_page(
    engine: Any, width: int, height: int = 844, scheme: str = "light", **kwargs: Any
) -> Any:
    context = engine.new_context(
        viewport={"width": width, "height": height}, color_scheme=scheme, **kwargs
    )
    return context.new_page()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_section_row_is_sticky_labeled_anchors(
    chromium_browser: Any, overview_server: str, scheme: str
) -> None:
    """AC26/AC29: labeled sticky native anchors, no scroll tracking."""
    page = open_page(chromium_browser, scheme=scheme)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    nav = page.locator("#overview-sections")
    assert nav.count() == 1
    assert nav.get_attribute("aria-label") == "Overview sections"
    links = nav.locator("a")
    assert links.count() == 7
    assert [links.nth(index).get_attribute("href") for index in range(7)] == [
        f"#{section}" for section in SECTION_IDS
    ]
    assert [links.nth(index).inner_text().strip() for index in range(7)] == SECTION_LABELS
    assert page.locator("#overview-sections a[aria-current]").count() == 0
    assert page.locator("#overview-sections a[aria-selected]").count() == 0
    assert (
        page.evaluate(
            "() => getComputedStyle(document.querySelector('#overview-sections')).position"
        )
        == "sticky"
    )
    for section in SECTION_IDS:
        assert page.locator(f"#{section}").count() == 1
        assert page.locator(f"#{section}-title").count() == 1
    assert _rect(page, "#overview-sections")["y"] < _rect(page, "#panel-c1")["y"]
    # Scrolling never marks a section: there is no scroll tracking.
    page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
    page.wait_for_function("() => window.scrollY > 300")
    assert page.locator("#overview-sections a[aria-current]").count() == 0
    assert abs(_rect(page, "#overview-sections")["y"]) <= 1
    page.context.close()


def test_section_jump_keeps_membership_page_disclosure_and_draft(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC26: section-only movement keeps exact membership, page and local state."""
    page = open_page(chromium_browser)
    _install_fifty_one_routes(page, overview_server)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(f"{overview_server}/overview?modality=Protein", wait_until="load")
    wait_ready(page)
    wait_details(page)
    page.click("#observations-next")
    page.wait_for_function(
        "() => document.querySelector('#observations-page-status')?.textContent.includes('Page 2')"
    )
    assert _pager_rows(page)[0] == _controlled_key(FIFTY_ONE_REFS[25])
    open_chart_data(page, "c2-data")
    page.wait_for_selector("#c2-table")
    before_requests = len(requests)
    before_history = page.evaluate("() => history.length")
    page.select_option("#filter-route", "Intravenous")

    page.locator("#overview-sections a[href='#panel-c5']").focus()
    page.keyboard.press("Enter")
    page.wait_for_function("() => location.hash === '#panel-c5'")
    page.wait_for_function("() => document.activeElement?.id === 'panel-c5-title'")
    assert page.evaluate("() => history.length") == before_history + 1
    assert len(requests) == before_requests, _api_urls(requests[before_requests:])
    assert _pager_rows(page)[0] == _controlled_key(FIFTY_ONE_REFS[25])
    assert page.locator("#c2-data").get_attribute("open") is not None
    assert page.locator("#filter-route").input_value() == "Intravenous"
    assert _heading_below_sticky_row(page, "panel-c5-title")["inView"]

    # Back and Forward traverse only the section entry: no request, same state.
    page.go_back()
    page.wait_for_function("() => location.hash === ''")
    assert len(requests) == before_requests
    assert _pager_rows(page)[0] == _controlled_key(FIFTY_ONE_REFS[25])
    assert page.locator("#filter-route").input_value() == "Intravenous"
    page.go_forward()
    page.wait_for_function("() => location.hash === '#panel-c5'")
    assert _heading_below_sticky_row(page, "panel-c5-title")["inView"]
    assert len(requests) == before_requests
    page.context.close()


def test_direct_load_and_reload_restore_the_fragment(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC26: deep links and version reloads keep a valid target after rendering."""
    page = open_page(chromium_browser)
    _install_fifty_one_routes(page, overview_server)
    page.goto(f"{overview_server}/overview?modality=Protein#panel-c5", wait_until="load")
    wait_ready(page)
    wait_details(page)
    page.wait_for_function("() => window.scrollY > 100")
    assert page.evaluate("() => location.hash") == "#panel-c5"
    assert _heading_below_sticky_row(page, "panel-c5-title")["inView"]
    # A direct load never auto-focuses a chip or a remembered panel.
    assert _active_element_id(page) == ""
    page.reload(wait_until="load")
    wait_ready(page)
    wait_details(page)
    page.wait_for_function("() => window.scrollY > 100")
    assert page.evaluate("() => location.hash") == "#panel-c5"
    assert _heading_below_sticky_row(page, "panel-c5-title")["inView"]
    page.context.close()

    plain = open_page(chromium_browser)
    plain.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(plain)
    assert plain.evaluate("() => window.scrollY") == 0
    plain.context.close()

    empty = open_page(chromium_browser)
    empty.goto(
        f"{overview_server}/overview?route=Intravenous&year=2002#panel-c6", wait_until="load"
    )
    empty.wait_for_selector("#overview-empty")
    empty.wait_for_function("() => window.scrollY > 100")
    for section in SECTION_IDS:
        assert empty.locator(f"#{section}").count() == 1
    assert _heading_below_sticky_row(empty, "panel-c6-title")["inView"]
    empty.context.close()


def test_unknown_fragment_is_inert(chromium_browser: Any, overview_server: str) -> None:
    """AC26: an unknown fragment moves nothing and never reaches the API."""
    page = open_page(chromium_browser)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(f"{overview_server}/overview#panel-z9", wait_until="load")
    wait_ready(page)
    assert page.evaluate("() => location.hash") == "#panel-z9"
    assert _active_element_id(page) == ""
    assert page.evaluate("() => window.scrollY") == 0
    assert page.locator("#panel-z9").count() == 0
    assert not [url for url in requests if "panel-z9" in url]
    page.context.close()


def test_row_action_focuses_its_source_heading_after_commit(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC26/AC27: a row Filter/Clear commits one facet and returns to its heading."""
    page = open_page(chromium_browser)
    _install_fifty_one_routes(page, overview_server)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(f"{overview_server}/overview?modality=Protein", wait_until="load")
    wait_ready(page)
    wait_details(page)
    open_chart_data(page, "c2-data")
    page.wait_for_selector("#c2-table .chart-action")
    before_requests = len(_api_urls(requests))
    before_history = page.evaluate("() => history.length")
    action = page.locator("#c2-table .chart-action").first
    assert action.inner_text().strip() == "Filter"
    handle = action.element_handle()
    bin_key = page.locator("#c2-table tbody th").first.inner_text().strip()
    action.click()
    expected = f"?modality=Protein&ada_bin={bin_key}"
    page.wait_for_function(f"() => location.search === {json.dumps(expected)}")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 2")
    page.wait_for_function("() => document.activeElement?.id === 'panel-c2-title'")
    assert page.evaluate("() => location.hash") == "#panel-c2"
    assert _heading_below_sticky_row(page, "panel-c2-title")["inView"]
    assert page.evaluate("(node) => !node.isConnected", handle)
    assert page.evaluate("() => history.length") == before_history + 1
    assert len(_api_urls(requests)) == before_requests + 1

    # Clearing the facet destroys the Clear row and still returns focus.
    open_chart_data(page, "c2-data")
    clear = page.locator("#c2-table .chart-action").first
    assert clear.inner_text().strip() == "Clear"
    clear.click()
    page.wait_for_function("() => location.search === '?modality=Protein'")
    page.wait_for_function("() => document.activeElement?.id === 'panel-c2-title'")
    assert len(_api_urls(requests)) == before_requests + 2

    # Chip removal uses the committed query and targets the filters group.
    page.locator("#filter-chips button").first.click()
    page.wait_for_function("() => location.search === ''")
    page.wait_for_function("() => document.activeElement?.id === 'overview-active-filters'")
    assert page.evaluate("() => location.hash") == "#overview-active-filters"
    assert page.locator("#no-active-filters").is_visible()
    page.context.close()


def test_apply_focuses_active_filters_without_a_new_request_when_unchanged(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC26: Apply and Enter focus the active-filters group, including no filters."""
    page = open_page(chromium_browser)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    wait_details(page)
    before_requests = len(_api_urls(requests))
    before_history = page.evaluate("() => history.length")
    page.click("#apply-overview-filters")
    page.wait_for_function("() => document.activeElement?.id === 'overview-active-filters'")
    assert page.evaluate("() => history.length") == before_history
    assert len(_api_urls(requests)) == before_requests
    assert page.evaluate("() => location.hash") == "#overview-active-filters"
    assert page.locator("#no-active-filters").is_visible()
    page.locator("#filter-indication").focus()
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.activeElement?.id === 'overview-active-filters'")
    assert page.evaluate("() => history.length") == before_history
    assert len(_api_urls(requests)) == before_requests
    page.context.close()


def test_changes_not_applied_hint_tracks_the_draft_exactly(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC27: the hint mirrors the canonical draft difference without side effects."""
    page = open_page(chromium_browser)
    _install_fifty_one_routes(page, overview_server)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(f"{overview_server}/overview?modality=Protein", wait_until="load")
    wait_ready(page)
    wait_details(page)
    hint = page.locator("#filters-pending-change")
    hint_handle = hint.element_handle()
    assert hint_handle is not None
    chips = page.locator("#filter-chips li")
    accepted_cohorts = page.locator("#kpi-cohorts").inner_text().strip()
    assert _hint_text(page) == ""
    assert chips.count() == 1 and "Protein" in chips.first.inner_text()
    before_requests = len(_api_urls(requests))
    before_history = page.evaluate("() => history.length")

    def assert_draft_only() -> None:
        assert hint.is_visible()
        assert hint.inner_text().strip() == "Changes not applied"
        assert hint.get_attribute("role") == "status"
        # The one established live region stays the same node; editing must not
        # replace it with a fresh element carrying the same id.
        assert page.evaluate(
            "(node) => node.isConnected"
            " && node === document.querySelector('#filters-pending-change')",
            hint_handle,
        )
        assert chips.count() == 1 and "Protein" in chips.first.inner_text()
        assert page.locator("#kpi-cohorts").inner_text().strip() == accepted_cohorts
        assert len(_api_urls(requests)) == before_requests
        assert page.evaluate("() => history.length") == before_history
        assert page.evaluate("() => location.search") == "?modality=Protein"

    page.select_option("#filter-route", "Intravenous")
    assert_draft_only()
    page.select_option("#filter-route", "")
    assert _hint_text(page) == ""

    page.check("#filter-baseline")
    assert_draft_only()
    page.uncheck("#filter-baseline")
    assert _hint_text(page) == ""

    page.select_option("#filter-scale", "log")
    assert_draft_only()
    page.select_option("#filter-scale", "linear")
    assert _hint_text(page) == ""

    # Commit a route chip, then edit that same facet and an unrelated one.
    page.select_option("#filter-route", "Subcutaneous")
    assert_draft_only()
    page.click("#apply-overview-filters")
    page.wait_for_function("() => location.search === '?route=Subcutaneous&modality=Protein'")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 2")
    assert _hint_text(page) == ""
    committed_chips = page.locator("#filter-chips li")
    assert any("Subcutaneous" in text for text in committed_chips.all_inner_texts())
    assert len(_api_urls(requests)) == before_requests + 1
    assert page.evaluate("() => history.length") == before_history + 1

    page.select_option("#filter-route", "Intravenous")
    assert hint.is_visible()
    assert committed_chips.count() == 2
    assert any("Subcutaneous" in text for text in committed_chips.all_inner_texts())
    page.select_option("#filter-route", "Subcutaneous")
    assert _hint_text(page) == ""

    bins = page.locator("#filter-ada-bin option").evaluate_all(
        "(nodes) => nodes.map((node) => node.value).filter(Boolean)"
    )
    page.select_option("#filter-ada-bin", bins[0])
    assert hint.is_visible()
    assert page.evaluate("() => location.search") == "?route=Subcutaneous&modality=Protein"
    page.select_option("#filter-ada-bin", "")
    assert _hint_text(page) == ""

    # A changed-query history traversal uses the committed destination, resyncs
    # the form and clears a dirty draft instead of carrying it across entries.
    bins = page.locator("#filter-ada-bin option").evaluate_all(
        "(nodes) => nodes.map((node) => node.value).filter(Boolean)"
    )
    page.select_option("#filter-ada-bin", bins[0])
    assert _hint_text(page) == "Changes not applied"
    dirty_before = len(_api_urls(requests))
    page.go_back()
    page.wait_for_function("() => location.search === '?modality=Protein'")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 1")
    assert page.locator("#filter-ada-bin").input_value() == ""
    assert page.locator("#filter-route").input_value() == ""
    assert _hint_text(page) == ""
    assert len(_api_urls(requests)) == dirty_before + 1
    page.context.close()


def test_row_action_resyncs_the_form_and_hides_stale_results(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC27: row actions use committed state; recovery hides stale results."""
    page = open_page(chromium_browser)
    _install_fifty_one_routes(page, overview_server)
    held: list[Any] = []
    page.goto(f"{overview_server}/overview?modality=Protein", wait_until="load")
    wait_ready(page)
    wait_details(page)
    open_chart_data(page, "c2-data")
    page.wait_for_selector("#c2-table .chart-action")
    page.select_option("#filter-route", "Intravenous")
    assert page.locator("#filters-pending-change").is_visible()
    page.route("**/overview/data*", lambda route: held.append(route))
    page.locator("#c2-table .chart-action").first.click()
    page.wait_for_selector("#loading-overview")
    assert page.locator("#overview-content").count() == 0
    assert page.locator("#filters-pending-change").count() == 0
    assert page.locator("#overview-active-filters").count() == 0
    held[0].continue_()
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 2")
    # The unsubmitted route draft did not enter the query and the form resynced.
    assert page.evaluate("() => location.search.includes('route=')") is False
    assert page.locator("#filter-route").input_value() == ""
    assert _hint_text(page) == ""
    page.context.close()


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_phone_filters_disclosure_and_compact_navigation(
    playwright_instance: Any,
    request: pytest.FixtureRequest,
    overview_server: str,
    profile: str,
    scheme: str,
) -> None:
    """AC29: closed native Filters (N active) and one compact sticky row at 390 px."""
    engine = request.getfixturevalue(
        "chromium_browser" if profile == "chromium" else "webkit_browser"
    )
    page = phone_page(playwright_instance, engine, profile, scheme)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    details = page.locator("#phone-filters")
    assert details.count() == 1
    assert details.get_attribute("open") is None
    assert page.locator("#phone-filters-summary").inner_text().strip() == "Filters (0 active)"
    assert page.evaluate(
        "() => !document.querySelector('#phone-filters').contains("
        "document.querySelector('#overview-active-filters'))"
    )
    assert page.locator("#no-active-filters").is_visible()
    # The populated first view shows data before the form is opened.
    assert page.locator("#kpi-cohorts").is_visible()
    assert page.locator("#kpi-cohorts").bounding_box()["y"] < 844

    page.goto(f"{overview_server}/overview?modality=Protein", wait_until="load")
    wait_ready(page)
    assert page.locator("#phone-filters-summary").inner_text().strip() == "Filters (1 active)"
    assert page.locator("#phone-filters").get_attribute("open") is None
    assert page.locator("#filter-chips li").count() == 1
    assert page.evaluate(
        "() => !document.querySelector('#phone-filters').contains("
        "document.querySelector('#filter-chips'))"
    )
    # A fresh one-filter load is closed and still shows data in the first screen.
    assert page.locator("#kpi-trials").bounding_box()["y"] < 844

    # Keyboard opens the native disclosure.
    page.locator("#phone-filters-summary").focus()
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.querySelector('#phone-filters')?.open === true")
    page.wait_for_selector("#filter-route")

    # An attempted close while the draft is dirty stays open.
    page.select_option("#filter-route", "Subcutaneous")
    _wait_hint(page)
    page.locator("#phone-filters-summary").click()
    page.wait_for_function("() => document.querySelector('#phone-filters')?.open === true")

    # Apply accepts the query, clears the hint and focuses the accepted group.
    page.click("#apply-overview-filters")
    page.wait_for_function("() => location.search.includes('route=Subcutaneous')")
    page.wait_for_function("() => document.activeElement?.id === 'overview-active-filters'")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 2")
    assert _hint_text(page) == ""
    assert page.locator("#phone-filters-summary").inner_text().strip() == "Filters (2 active)"
    # Once applied, closing is allowed again; touch taps use the same native
    # disclosure semantics as the keyboard.
    page.locator("#phone-filters-summary").click()
    page.wait_for_function("() => document.querySelector('#phone-filters')?.open !== true")
    page.tap("#phone-filters-summary")
    page.wait_for_function("() => document.querySelector('#phone-filters')?.open === true")
    page.tap("#phone-filters-summary")
    page.wait_for_function("() => document.querySelector('#phone-filters')?.open !== true")

    # Revert a dirty edit: the hint clears and closing is allowed again.
    page.tap("#phone-filters-summary")
    page.wait_for_function("() => document.querySelector('#phone-filters')?.open === true")
    page.select_option("#filter-route", "Intravenous")
    _wait_hint(page)
    page.select_option("#filter-route", "Subcutaneous")
    page.wait_for_function(
        "() => document.querySelector('#filters-pending-change')?.textContent.trim() === ''"
    )
    page.tap("#phone-filters-summary")
    page.wait_for_function("() => document.querySelector('#phone-filters')?.open !== true")
    assert page.locator("#phone-filters-summary").inner_text().strip() == "Filters (2 active)"
    assert page.locator("#filter-chips li").count() == 2

    # Clear one committed chip through its real touch target; the form resyncs
    # and the now matching disclosure can be closed.
    page.tap("#phone-filters-summary")
    page.wait_for_function("() => document.querySelector('#phone-filters')?.open === true")
    page.locator("#filter-chips button[aria-label*='Subcutaneous']").tap()
    page.wait_for_function("() => location.search === '?modality=Protein'")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 1")
    page.wait_for_function("() => (document.querySelector('#filter-route')?.value ?? '') === ''")
    assert _hint_text(page) == ""
    page.tap("#phone-filters-summary")
    page.wait_for_function("() => document.querySelector('#phone-filters')?.open !== true")
    assert page.locator("#phone-filters-summary").inner_text().strip() == "Filters (1 active)"

    # One compact, non-wrapping sticky row with confined horizontal scrolling.
    assert page.locator("#overview-sections a").count() == 7
    metrics = page.evaluate(
        """() => {
            const nav = document.querySelector('#overview-sections');
            const navRect = nav.getBoundingClientRect();
            const links = [...nav.querySelectorAll('a')];
            return {
                position: getComputedStyle(nav).position,
                nowrap: getComputedStyle(nav).flexWrap,
                scrolls: nav.scrollWidth > nav.clientWidth,
                docOverflow: document.documentElement.scrollWidth > window.innerWidth,
                navRight: navRect.right,
                viewport: window.innerWidth,
                rows: new Set(links.map((l) => Math.round(l.getBoundingClientRect().top))).size,
                undersized: links.filter((l) => {
                    const r = l.getBoundingClientRect();
                    return r.width < 44 || r.height < 44;
                }).length,
            };
        }"""
    )
    assert metrics["position"] == "sticky"
    assert metrics["nowrap"] == "nowrap"
    assert metrics["scrolls"] is True
    assert metrics["docOverflow"] is False
    assert metrics["navRight"] <= metrics["viewport"] + 0.5
    assert metrics["rows"] == 1
    assert metrics["undersized"] == 0
    # A real trusted touch swipe scrolls only the row, never the page. The
    # iPhone profile proves confinement through real keyboard focus moves
    # instead: Playwright's mobile WebKit exposes no touch-drag input, and
    # emulated keyboard evidence is reported separately from physical iOS
    # touch, which remains open release evidence.
    assert (
        page.evaluate(
            "() => getComputedStyle(document.querySelector('#overview-sections'))"
            ".overscrollBehaviorX"
        )
        == "contain"
    )
    nav_box = _rect(page, "#overview-sections")
    assert nav_box["x"] >= -0.5
    assert nav_box["x"] + nav_box["width"] <= metrics["viewport"] + 0.5
    if profile == "chromium":
        scroll_y = page.evaluate("() => window.scrollY")
        touch_swipe(
            page,
            nav_box["x"] + nav_box["width"] / 2,
            nav_box["y"] + nav_box["height"] / 2,
            -160,
        )
        page.wait_for_function("() => document.querySelector('#overview-sections').scrollLeft > 0")
        assert page.evaluate("() => window.scrollX") == 0
        assert page.evaluate("() => window.scrollY") == scroll_y
        assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
    else:
        page.locator("#overview-sections a").first.focus()
        for _ in range(6):
            page.keyboard.press("Tab")
        page.wait_for_function("() => document.querySelector('#overview-sections').scrollLeft > 0")
        assert page.evaluate("() => window.scrollX") == 0
        assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
    # The focus outline (2px at a 3px offset) stays inside the scrollport at
    # the first, left-aligned link instead of being clipped by the row.
    page.locator("#overview-sections a").first.focus()
    focus_report = page.evaluate(
        """() => {
            const nav = document.querySelector('#overview-sections');
            const link = document.activeElement;
            const n = nav.getBoundingClientRect();
            const l = link.getBoundingClientRect();
            const style = getComputedStyle(link);
            const offset = parseFloat(style.outlineOffset) || 0;
            const width = parseFloat(style.outlineWidth) || 0;
            return {
                style: style.outlineStyle,
                width,
                inside: l.left - width - offset >= n.left - 0.5
                    && l.right + width + offset <= n.right + 0.5,
            };
        }"""
    )
    assert focus_report["style"] != "none"
    assert focus_report["width"] >= 2
    assert focus_report["inside"], focus_report

    # Tab reaches all seven links, including each offscreen one; every link
    # exposes a real 44 x 44 hit area whose center reaches the link, and its
    # focus outline stays inside the row's scrollport.
    page.locator("#overview-sections a").first.focus()
    for index, section in enumerate(SECTION_IDS):
        if index:
            page.keyboard.press("Tab")
        assert page.evaluate("() => document.activeElement?.getAttribute('href')") == f"#{section}"
        link_report = dict(
            page.evaluate(
                """(href) => {
                const link = document.querySelector(`#overview-sections a[href="${href}"]`);
                const nav = document.querySelector('#overview-sections');
                const l = link.getBoundingClientRect();
                const n = nav.getBoundingClientRect();
                const style = getComputedStyle(link);
                const offset = parseFloat(style.outlineOffset) || 0;
                const outline = parseFloat(style.outlineWidth) || 0;
                const hit = document.elementFromPoint(
                    l.left + l.width / 2, l.top + l.height / 2);
                return {
                    width: l.width,
                    height: l.height,
                    insideScrollport: l.left >= n.left - 1 && l.right <= n.right + 1,
                    hit: hit === link || link.contains(hit),
                    outlineInside: l.left - outline - offset >= n.left - 0.5
                        && l.right + outline + offset <= n.right + 0.5,
                };
            }""",
                f"#{section}",
            ),
        )
        assert link_report["width"] >= 44 and link_report["height"] >= 44, (section, link_report)
        assert link_report["insideScrollport"], (section, link_report)
        assert link_report["hit"], (section, link_report)
        assert link_report["outlineInside"], (section, link_report)
    page.keyboard.press("Enter")
    page.wait_for_function("() => location.hash === '#panel-c7'")
    page.wait_for_function("() => document.activeElement?.id === 'panel-c7-title'")
    assert _heading_below_sticky_row(page, "panel-c7-title")["inView"]
    assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
    page.context.close()


def test_phone_filter_disclosure_boundary_at_768(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC29: 767 px is the closed phone form, 768 px is the visible desktop form."""
    phone = sized_page(chromium_browser, 767, height=900)
    phone.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(phone)
    assert phone.locator("#phone-filters-summary").is_visible()
    assert phone.locator("#phone-filters").get_attribute("open") is None
    assert phone.locator("#overview-filters").is_visible() is False
    phone.context.close()

    desk = sized_page(chromium_browser, 768, height=900)
    desk.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(desk)
    assert desk.locator("#phone-filters").get_attribute("open") is not None
    assert desk.locator("#phone-filters-summary").is_visible() is False
    assert desk.locator("#overview-filters").is_visible()
    assert desk.evaluate(
        "() => { const nav = document.querySelector('#overview-sections');"
        " return nav.scrollWidth <= nav.clientWidth + 1; }"
    )
    assert (
        desk.evaluate(
            "() => getComputedStyle(document.querySelector('.filter-grid')).gridTemplateColumns"
        )
        != "none"
    )
    desk.context.close()


def test_phone_navigation_states_empty_and_error(
    playwright_instance: Any, chromium_browser: Any, overview_server: str
) -> None:
    """AC26/AC29: seven targets in a valid empty view; recovery stays unclipped."""
    empty = phone_page(playwright_instance, chromium_browser, "chromium")
    empty.goto(f"{overview_server}/overview?route=Intravenous&year=2002", wait_until="load")
    empty.wait_for_selector("#overview-empty")
    assert empty.locator("#phone-filters-summary").inner_text().strip() == (
        f"Filters ({empty.locator('#filter-chips li').count()} active)"
    )
    for section in SECTION_IDS:
        assert empty.locator(f"#{section}").count() == 1
        assert empty.locator(f"#{section}-title").count() == 1
    report = layout_offenders(empty)
    assert report["offenders"] == [], report["offenders"]
    assert report["intrinsic"] == [], report["intrinsic"]
    empty.context.close()

    context = chromium_browser.new_context(viewport=PHONE_VIEWPORT)
    error = context.new_page()
    error.route(
        "**/overview/data*",
        lambda route: route.fulfill(
            status=503,
            content_type="application/json",
            body='{"error":"overview_unavailable"}',
        ),
    )
    error.goto(f"{overview_server}/overview", wait_until="load")
    error.wait_for_selector("#overview-unavailable")
    report = layout_offenders(error)
    assert report["offenders"] == [], report["offenders"]
    assert report["intrinsic"] == [], report["intrinsic"]
    assert undersized_controls(error, ["#summary-retry"]) == []
    context.close()


def test_pending_focus_precedence_retry_reset_and_section_override(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC26: failure/Retry focus, section precedence and Reset to bare /overview."""
    page = open_page(chromium_browser)
    _install_fifty_one_routes(page, overview_server)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    wait_details(page)
    assert all("#" not in url for url in _api_urls(requests))

    # A user-initiated failure focuses its recovery heading; Retry reuses the
    # destination of the accepted query.
    fail_next = [True]

    def summary_route(route: Any) -> None:
        if fail_next:
            fail_next.pop()
            route.fulfill(
                status=503,
                content_type="application/json",
                body='{"error":"overview_unavailable"}',
            )
        else:
            route.continue_()

    page.route("**/overview/data*", summary_route)
    page.select_option("#filter-route", "Subcutaneous")
    page.click("#apply-overview-filters")
    page.wait_for_selector("#overview-unavailable")
    page.wait_for_function("() => document.activeElement?.id === 'overview-unavailable'")
    page.click("#summary-retry")
    page.wait_for_function("() => location.search === '?route=Subcutaneous'")
    page.wait_for_function("() => document.activeElement?.id === 'overview-active-filters'")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 1")
    page.unroute("**/overview/data*", summary_route)

    # An explicit section jump while a request is pending outranks its earlier
    # destination and never starts a second request.
    held: list[Any] = []
    page.route("**/overview/data*", lambda route: held.append(route))
    before = len(_api_urls(requests))
    bins = page.locator("#filter-ada-bin option").evaluate_all(
        "(nodes) => nodes.map((node) => node.value).filter(Boolean)"
    )
    page.select_option("#filter-ada-bin", bins[0])
    page.click("#apply-overview-filters")
    page.wait_for_selector("#loading-overview")
    page.locator("#overview-sections a[href='#panel-c6']").click()
    page.wait_for_function("() => location.hash === '#panel-c6'")
    # While the accepted request is still pending the content (and therefore
    # the heading) is absent by design, so the earlier Apply destination must
    # never be applied; the section jump wins when the request resolves.
    assert page.evaluate("() => document.activeElement?.id") not in {"overview-active-filters"}
    assert len(_api_urls(requests)) == before + 1
    held[0].continue_()
    page.wait_for_function("() => document.querySelector('#panel-c6') !== null")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 2")
    page.wait_for_function("() => document.activeElement?.id === 'panel-c6-title'")
    assert len(_api_urls(requests)) == before + 1
    assert page.evaluate("() => document.activeElement?.id") == "panel-c6-title"
    assert page.evaluate("() => location.hash") == "#panel-c6"
    page.unroute("**/overview/data*")

    # Reset targets the bare /overview address and clears the draft hint.
    page.select_option("#filter-scale", "log")
    _wait_hint(page)
    page.click("#reset-overview")
    page.wait_for_function(
        "() => location.pathname === '/overview' && location.search === '' && location.hash === ''"
    )
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 0")
    page.wait_for_function(
        "() => document.querySelector('#filters-pending-change')?.textContent.trim() === ''"
    )
    assert _hint_text(page) == ""
    page.context.close()


def test_malformed_fragments_are_inert_on_load_and_reload(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC26: an undecodable fragment never fails or moves a valid summary."""
    page = open_page(chromium_browser)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    for fragment in ("%", "%FF", "panel-c5%"):
        requests.clear()
        page.goto("about:blank")
        page.goto(f"{overview_server}/overview#{fragment}", wait_until="load")
        wait_ready(page)
        assert page.locator("#overview-unavailable").count() == 0
        assert page.locator("#invalid-filters").count() == 0
        assert page.evaluate("() => window.scrollY") == 0
        assert _active_element_id(page) == ""
        assert page.evaluate("() => location.hash") == f"#{fragment}"
        api = _api_urls(requests)
        assert len(api) >= 1
        assert all("#" not in url for url in api), api
        assert not [url for url in api if "panel" in url or "%" in url], api
        page.reload(wait_until="load")
        wait_ready(page)
        assert page.locator("#overview-unavailable").count() == 0
        assert page.evaluate("() => window.scrollY") == 0
    page.context.close()


@pytest.mark.parametrize("search", ["?unknown=1", "?scale=linear&scale=log"])
def test_reset_recovers_from_invalid_queries(
    chromium_browser: Any, overview_server: str, search: str
) -> None:
    """AC26/AC27: Reset from a rejected query actually recovers."""
    page = open_page(chromium_browser)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(f"{overview_server}/overview{search}#panel-c3", wait_until="load")
    page.wait_for_selector("#invalid-filters")
    assert page.evaluate("() => location.hash") == "#panel-c3"
    before = len(_api_urls(requests))
    page.click("#invalid-retry")
    page.wait_for_selector("#overview-content")
    wait_ready(page)
    page.wait_for_function(
        "() => location.pathname === '/overview' && location.search === '' && location.hash === ''"
    )
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 0")
    assert page.locator("#invalid-filters").count() == 0
    assert page.locator("#no-active-filters").is_visible()
    fresh = _api_urls(requests)[before:]
    summaries = [url for url in fresh if "/overview/data" in url]
    assert len(summaries) == 1, fresh
    assert summaries[0].endswith("/overview/data"), fresh
    assert not [url for url in fresh if "unknown" in url or "scale=log" in url], fresh
    page.context.close()


def test_valid_unchanged_reset_strips_the_fragment_without_a_request(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC26: Reset on an equivalent valid unfiltered address only cleans up."""
    page = open_page(chromium_browser)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(f"{overview_server}/overview?scale=linear#panel-c3", wait_until="load")
    wait_ready(page)
    before = len(_api_urls(requests))
    history_before = page.evaluate("() => history.length")
    page.click("#reset-overview")
    page.wait_for_function(
        "() => location.pathname === '/overview' && location.search === '' && location.hash === ''"
    )
    assert page.evaluate("() => history.length") == history_before
    assert len(_api_urls(requests)) == before
    assert page.locator("#overview-content").count() == 1
    page.context.close()


def test_section_traversal_of_equivalent_query_keeps_state(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC26: section-only Back/Forward never refetches or resets local state.

    A default-spelled address such as `?scale=linear` is the same committed
    query as the bare address, but a rejected query such as `?unknown=1` is
    not: traversal must not conflate them.
    """
    page = open_page(chromium_browser)
    _install_fifty_one_routes(page, overview_server)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(f"{overview_server}/overview?scale=linear", wait_until="load")
    wait_ready(page)
    wait_details(page)
    page.click("#observations-next")
    page.wait_for_function(
        "() => document.querySelector('#observations-page-status')?.textContent.includes('Page 2')"
    )
    assert page.locator("#c2-data").get_attribute("open") is not None
    page.select_option("#filter-route", "Intravenous")
    _wait_hint(page)
    before = len(_api_urls(requests))
    history_before = page.evaluate("() => history.length")

    page.locator("#overview-sections a[href='#panel-c2']").focus()
    page.keyboard.press("Enter")
    page.wait_for_function("() => location.hash === '#panel-c2'")
    page.wait_for_function("() => document.activeElement?.id === 'panel-c2-title'")
    assert page.evaluate("() => history.length") == history_before + 1
    assert len(_api_urls(requests)) == before
    assert _pager_rows(page) == _page_two_rows()
    assert page.locator("#c2-data").get_attribute("open") is not None
    assert page.locator("#filter-route").input_value() == "Intravenous"

    page.go_back()
    page.wait_for_function("() => location.search === '?scale=linear' && location.hash === ''")
    assert len(_api_urls(requests)) == before
    assert _hint_text(page) == "Changes not applied"
    assert _pager_rows(page) == _page_two_rows()
    assert page.locator("#c2-data").get_attribute("open") is not None
    assert page.locator("#filter-route").input_value() == "Intravenous"

    page.go_forward()
    page.wait_for_function("() => location.hash === '#panel-c2'")
    assert len(_api_urls(requests)) == before
    assert _pager_rows(page) == _page_two_rows()

    # A rejected query is a different committed query: traversing onto it must
    # fetch and show the invalid-filter recovery, not silently keep state.
    page.unroute("**/overview/data*")
    page.unroute("**/overview/observations*")
    page.evaluate("() => history.pushState({}, '', '/overview?unknown=1')")
    page.go_back()
    page.wait_for_function("() => location.hash === '#panel-c2'")
    rejected_before = len(_api_urls(requests))
    page.go_forward()
    page.wait_for_function("() => location.search === '?unknown=1'")
    page.wait_for_selector("#invalid-filters")
    assert len(_api_urls(requests)) == rejected_before + 1
    page.context.close()


def test_all_seven_section_links_activate_and_traverse_in_order(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC26: real anchors activate all seven targets; traversal keeps state."""
    page = open_page(chromium_browser)
    _install_fifty_one_routes(page, overview_server)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(f"{overview_server}/overview?modality=Protein", wait_until="load")
    wait_ready(page)
    wait_details(page)
    page.click("#observations-next")
    page.wait_for_function(
        "() => document.querySelector('#observations-page-status')?.textContent.includes('Page 2')"
    )
    assert page.locator("#c2-data").get_attribute("open") is not None
    page.select_option("#filter-route", "Intravenous")
    _wait_hint(page)
    before = len(_api_urls(requests))
    history_before = page.evaluate("() => history.length")

    labels = page.locator("#overview-sections a").all_inner_texts()
    assert [text.strip() for text in labels] == SECTION_LABELS
    for section in SECTION_IDS:
        link = page.locator(f"#overview-sections a[href='#{section}']")
        assert link.count() == 1
        link.focus()
        page.keyboard.press("Enter")
        page.wait_for_function(f"() => location.hash === '#{section}'")
        page.wait_for_function(f"() => document.activeElement?.id === '{section}-title'")
        report = _heading_below_sticky_row(page, f"{section}-title")
        assert report["inView"], (section, report)
        assert page.evaluate("() => window.scrollY") >= 0
        assert _pager_rows(page) == _page_two_rows()
        assert page.locator("#c2-data").get_attribute("open") is not None
        assert page.locator("#filter-route").input_value() == "Intravenous"
        assert len(_api_urls(requests)) == before
    assert page.evaluate("() => history.length") == history_before + 7

    def assert_local_state() -> None:
        assert _pager_rows(page) == _page_two_rows()
        assert page.locator("#c2-data").get_attribute("open") is not None
        assert page.locator("#filter-route").input_value() == "Intravenous"
        assert _hint_text(page) == "Changes not applied"
        assert len(_api_urls(requests)) == before

    # Back through the seven real entries in exact reverse order; every step
    # keeps full ordered membership, local page, disclosure and draft state with
    # no request and without acquiring action focus.
    expected = [f"#{section}" for section in reversed(SECTION_IDS[:-1])] + [""]
    page.evaluate("() => document.activeElement?.blur?.()")
    assert _active_element_id(page) == ""
    observed = []
    for _ in expected:
        page.go_back()
        page.wait_for_function("() => new Promise((resolve) => setTimeout(() => resolve(true), 0))")
        observed.append(page.evaluate("() => location.hash"))
        assert_local_state()
        assert _active_element_id(page) == ""
    assert observed == expected, observed

    # Forward through the same seven entries: the full ordered state survives
    # and passive traversal still owns no focus.
    for section in SECTION_IDS:
        page.go_forward()
        page.wait_for_function(f"() => location.hash === '#{section}'")
        assert_local_state()
        assert _active_element_id(page) == ""
        page.wait_for_function(
            """(id) => {
                const heading = document.getElementById(id);
                const nav = document.getElementById('overview-sections');
                if (!heading || !nav) return false;
                const h = heading.getBoundingClientRect();
                const n = nav.getBoundingClientRect();
                return h.top >= n.bottom - 1 && h.top < window.innerHeight - 8;
            }""",
            arg=f"{section}-title",
        )
        assert _heading_below_sticky_row(page, f"{section}-title")["inView"]
    assert page.evaluate("() => history.length") == history_before + 7
    page.context.close()


def test_focus_and_retry_survive_traversal_and_failure(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC26: destination, focus and Retry stay consistent with the address."""
    page = open_page(chromium_browser)
    _install_fifty_one_routes(page, overview_server)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(f"{overview_server}/overview?modality=Protein", wait_until="load")
    wait_ready(page)
    wait_details(page)

    # 1. A Back during a held section jump retargets the pending focus to the
    # address the user landed on, not the abandoned section jump.
    held: list[Any] = []
    page.route("**/overview/data*", lambda route: held.append(route))
    page.select_option("#filter-species", "Human")
    page.click("#apply-overview-filters")
    page.wait_for_selector("#loading-overview")
    page.locator("#overview-sections a[href='#panel-c6']").click()
    page.wait_for_function("() => location.hash === '#panel-c6'")
    page.go_back()
    page.wait_for_function("() => location.hash === '#overview-active-filters'")
    held[0].continue_()
    page.wait_for_function("() => document.querySelector('#panel-c6') !== null")
    page.wait_for_function("() => document.activeElement?.id === 'overview-active-filters'")
    assert page.evaluate("() => location.hash") == "#overview-active-filters"
    page.unroute("**/overview/data*")

    # 2. A failed jump focuses recovery, and Retry keeps the jumped destination
    # instead of restoring the earlier Apply intent.
    failing: list[Any] = []
    page.route("**/overview/data*", lambda route: failing.append(route))
    page.select_option("#filter-year", "2001")
    page.click("#apply-overview-filters")
    page.wait_for_selector("#loading-overview")
    page.locator("#overview-sections a[href='#panel-c6']").click()
    page.wait_for_function("() => location.hash === '#panel-c6'")
    failing[0].fulfill(
        status=503,
        content_type="application/json",
        body='{"error": "overview_unavailable"}',
    )
    page.wait_for_selector("#overview-unavailable")
    page.wait_for_function("() => document.activeElement?.id === 'overview-unavailable'")
    assert page.evaluate("() => location.hash") == "#panel-c6"
    page.unroute("**/overview/data*")
    retry_before = len(_api_urls(requests))
    page.click("#summary-retry")
    page.wait_for_function("() => document.querySelector('#panel-c6') !== null")
    page.wait_for_function("() => document.activeElement?.id === 'panel-c6-title'")
    assert page.evaluate("() => location.hash") == "#panel-c6"
    fresh = _api_urls(requests)[retry_before:]
    assert len(fresh) == 1, fresh

    # 3. A failed Reset focuses recovery and Retry recovers the bare address.
    failing.clear()
    page.route("**/overview/data*", lambda route: failing.append(route))
    reset_before = len(_api_urls(requests))
    page.click("#reset-overview")
    page.wait_for_selector("#loading-overview")
    failing[0].fulfill(
        status=503,
        content_type="application/json",
        body='{"error": "overview_unavailable"}',
    )
    page.wait_for_selector("#overview-unavailable")
    page.wait_for_function("() => document.activeElement?.id === 'overview-unavailable'")
    assert page.evaluate("() => location.pathname + location.search + location.hash") == "/overview"
    page.unroute("**/overview/data*")
    page.click("#summary-retry")
    wait_ready(page)
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 0")
    assert page.evaluate("() => location.pathname + location.search + location.hash") == "/overview"
    assert len(_api_urls(requests)) == reset_before + 2
    page.context.close()


def test_anchor_only_journeys_preserve_query_and_recovery(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC26: anchor-only action/traversal preserves the query, recovery and destination."""
    page = open_page(chromium_browser)
    _install_fifty_one_routes(page, overview_server)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    wait_details(page)

    def unavailable(route: Any) -> None:
        route.fulfill(
            status=503,
            content_type="application/json",
            body='{"error":"overview_unavailable"}',
        )

    # (a) Apply fails, then an explicit section jump while the recovery view is
    # visible, then Retry. The jumped section stays the address and the Retry
    # destination instead of reverting to the earlier Apply intent.
    page.route("**/overview/data*", unavailable)
    page.select_option("#filter-route", "Subcutaneous")
    page.click("#apply-overview-filters")
    page.wait_for_selector("#overview-unavailable")
    page.wait_for_function("() => document.activeElement?.id === 'overview-unavailable'")
    before = len(_api_urls(requests))
    page.locator("#overview-sections a[href='#panel-c6']").click()
    page.wait_for_function("() => location.hash === '#panel-c6'")
    page.wait_for_function("() => document.activeElement?.id === 'overview-unavailable'")
    assert page.evaluate("() => location.search") == "?route=Subcutaneous"
    assert page.locator("#overview-unavailable").count() == 1
    assert page.locator("#invalid-filters").count() == 0
    assert len(_api_urls(requests)) == before
    page.unroute("**/overview/data*")
    retry_before = len(_api_urls(requests))
    page.click("#summary-retry")
    page.wait_for_function("() => document.querySelector('#panel-c6') !== null")
    page.wait_for_function("() => document.activeElement?.id === 'panel-c6-title'")
    assert page.evaluate("() => location.search + location.hash") == "?route=Subcutaneous#panel-c6"
    assert page.locator("#filter-chips li").count() == 1
    assert len(_api_urls(requests)) == retry_before + 1

    # (b) A jump while the committed request is pending, then that request
    # fails, then Back. The anchor-only traversal keeps the recovery view and
    # starts no request; focus is not handed to a stale destination.
    held: list[Any] = []
    page.route("**/overview/data*", lambda route: held.append(route))
    page.select_option("#filter-route", "Intravenous")
    page.click("#apply-overview-filters")
    page.wait_for_selector("#loading-overview")
    page.locator("#overview-sections a[href='#panel-c6']").click()
    page.wait_for_function("() => location.hash === '#panel-c6'")
    held[0].fulfill(
        status=503,
        content_type="application/json",
        body='{"error":"overview_unavailable"}',
    )
    page.wait_for_selector("#overview-unavailable")
    page.wait_for_function("() => document.activeElement?.id === 'overview-unavailable'")
    before = len(_api_urls(requests))
    page.unroute("**/overview/data*")
    page.go_back()
    page.wait_for_function(
        "() => location.search === '?route=Intravenous'"
        " && location.hash === '#overview-active-filters'"
    )
    page.wait_for_selector("#overview-unavailable")
    assert page.locator("#invalid-filters").count() == 0
    assert len(_api_urls(requests)) == before
    assert page.evaluate("() => document.activeElement?.id") == "overview-unavailable"

    # (c) A section jump while the initial direct load is pending is a
    # user-initiated journey: its failure focuses recovery instead of leaving
    # focus on the navigation link.
    direct: list[Any] = []
    page.route("**/overview/data*", lambda route: direct.append(route))
    page.goto(f"{overview_server}/overview?modality=Protein", wait_until="domcontentloaded")
    page.wait_for_selector("#loading-overview")
    page.locator("#overview-sections a[href='#panel-c6']").click()
    page.wait_for_function("() => location.hash === '#panel-c6'")
    direct[0].fulfill(
        status=503,
        content_type="application/json",
        body='{"error":"overview_unavailable"}',
    )
    page.wait_for_selector("#overview-unavailable")
    page.wait_for_function("() => document.activeElement?.id === 'overview-unavailable'")
    page.unroute("**/overview/data*")

    # (d) A section jump from a rejected query preserves that exact query and
    # its invalid-filter recovery instead of rewriting the address.
    page.goto(f"{overview_server}/overview?unknown=1", wait_until="load")
    page.wait_for_selector("#invalid-filters")
    before = len(_api_urls(requests))
    page.locator("#overview-sections a[href='#panel-c6']").click()
    page.wait_for_function("() => location.hash === '#panel-c6'")
    page.wait_for_function("() => document.activeElement?.id === 'invalid-filters'")
    assert page.evaluate("() => location.pathname + location.search") == "/overview?unknown=1"
    assert page.locator("#invalid-filters").count() == 1
    assert page.locator("#overview-unavailable").count() == 0
    assert len(_api_urls(requests)) == before

    # A newer explicit jump supersedes the earlier destination of the same
    # pending request: one request, latest heading focused, no stale focus.
    page.goto(f"{overview_server}/overview?modality=Protein", wait_until="load")
    wait_ready(page)
    held.clear()
    page.route("**/overview/data*", lambda route: held.append(route))
    before = len(_api_urls(requests))
    page.select_option("#filter-route", "Subcutaneous")
    page.click("#apply-overview-filters")
    page.wait_for_selector("#loading-overview")
    page.locator("#overview-sections a[href='#panel-c6']").click()
    page.wait_for_function("() => location.hash === '#panel-c6'")
    page.locator("#overview-sections a[href='#panel-c3']").click()
    page.wait_for_function("() => location.hash === '#panel-c3'")
    assert len(held) == 1
    held[0].continue_()
    page.wait_for_function("() => document.activeElement?.id === 'panel-c3-title'")
    assert page.evaluate("() => location.hash") == "#panel-c3"
    assert len(_api_urls(requests)) == before + 1
    page.unroute("**/overview/data*")
    page.context.close()


# ---------------------------------------------------------------------------
# Review round 3: focus provenance, native modified activation and the named
# AC26/AC27/AC29 outcome gaps.
# ---------------------------------------------------------------------------


def test_history_started_summary_never_acquires_action_focus(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC26: passive Back/Forward restores scroll without action focus.

    The sequence is the reviewer's ordinary-input counterexample: Apply SC,
    follow C6, Apply IV, hold the history-started SC summary, Back again to the
    SC Active filters entry, and release. The only actions that own focus are
    the two Apply clicks; ordinary traversal must not focus chips or a heading.
    """
    page = open_page(chromium_browser)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(f"{overview_server}/overview?modality=Protein", wait_until="load")
    page.wait_for_selector("#overview-content", state="attached")
    page.wait_for_selector("#c2-chart[data-c2-state='ready']")

    # Apply SC to completion so the form is still usable on C6.
    sc_search = _canonical_search(route="Subcutaneous", modality="Protein")
    page.select_option("#filter-route", "Subcutaneous")
    page.click("#apply-overview-filters")
    page.wait_for_function(
        "(expected) => location.pathname + location.search === expected",
        arg=f"/overview{sc_search}",
    )
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 2")
    # Follow C6 with a real click; its source heading takes focus.
    page.locator("#overview-sections a[href='#panel-c6']").click()
    page.wait_for_function("() => document.activeElement?.id === 'panel-c6-title'")

    # Hold every later summary request.
    held: list[Any] = []
    page.route("**/overview/data*", lambda route: held.append(route))
    started = len(_api_urls(requests))
    history_entries = page.evaluate("() => history.length")

    # Apply IV: an explicit action whose pending request is held (generation 1).
    page.select_option("#filter-route", "Intravenous")
    page.click("#apply-overview-filters")
    page.wait_for_selector("#loading-overview")
    assert len(held) == 1

    # Back to the C6 entry is a changed-query traversal: it starts the SC
    # summary (generation 2) and is held too.
    page.go_back()
    page.wait_for_function("() => location.hash === '#panel-c6'")
    page.wait_for_selector("#loading-overview")
    assert len(held) == 2
    after_history_request = len(_api_urls(requests))
    assert after_history_request == started + 2

    # Back again lands on the SC Active filters entry; it is the same committed
    # query, so it must not start another request.
    page.go_back()
    page.wait_for_function("() => location.hash === '#overview-active-filters'")
    assert len(held) == 2
    assert len(_api_urls(requests)) == after_history_request
    assert page.evaluate("() => location.pathname + location.search") == (f"/overview{sc_search}")

    # Release the history-started SC summary: passive traversal owns no focus.
    held[1].continue_()
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 2")
    page.wait_for_selector("#overview-content", state="attached")
    active = page.evaluate("() => document.activeElement?.id ?? ''")
    assert active != "overview-active-filters", active
    assert not active.endswith("-title"), active
    assert page.evaluate("() => location.hash") == "#overview-active-filters"
    chips_rect = _rect(page, "#overview-active-filters")
    assert chips_rect["y"] < 844 and chips_rect["y"] + chips_rect["height"] > 0
    assert page.locator("#filter-route").input_value() == "Subcutaneous"
    assert page.evaluate("() => history.length") == history_entries + 1
    assert len(_api_urls(requests)) == after_history_request

    # The superseded generation cannot apply a destination after the fact.
    with contextlib.suppress(Exception):
        held[0].continue_()
    assert page.evaluate("() => location.pathname + location.search") == (f"/overview{sc_search}")
    assert page.evaluate("() => document.activeElement?.id ?? ''") == active
    page.unroute("**/overview/data*")
    page.context.close()


def test_modified_section_activation_keeps_native_link_behaviour(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC26: only ordinary activation is intercepted; Ctrl-click stays native."""
    page = open_page(chromium_browser)
    page.goto(f"{overview_server}/overview?modality=Protein", wait_until="load")
    page.wait_for_selector("#observations-table")
    original_url = page.url
    history_entries = page.evaluate("() => history.length")
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))

    link = page.locator("#overview-sections a[href='#panel-c6']")
    link.scroll_into_view_if_needed()
    with page.context.expect_page() as opened:
        link.click(modifiers=["Control"])
    new_page = opened.value
    # A modified click first opens about:blank, then navigates; wait for the
    # destination rather than the initial empty document's load state.
    new_page.wait_for_url(re.compile(r"#panel-c6$"))
    new_page.wait_for_load_state("load")
    assert new_page.url.endswith("#panel-c6"), new_page.url
    new_page.close()

    # The current tab did not move, add an entry, or acquire focus, and no
    # dashboard request started from the native activation.
    assert page.url == original_url
    assert page.evaluate("() => location.pathname + location.search + location.hash") == (
        "/overview?modality=Protein"
    )
    assert page.evaluate("() => history.length") == history_entries
    assert _api_urls(requests) == []
    assert page.evaluate("() => document.activeElement?.id ?? ''") != "panel-c6-title"

    # Ordinary activation still intercepts and restores the intended heading.
    link.click()
    page.wait_for_function("() => location.hash === '#panel-c6'")
    page.wait_for_function("() => document.activeElement?.id === 'panel-c6-title'")
    page.context.close()


def test_plotted_chart_filter_uses_committed_state_with_dirty_drafts(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC27: a real plotted chart action commits only its facet."""
    page = open_page(chromium_browser)
    _install_fifty_one_routes(page, overview_server, CHART_BIN_MEMBERS)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(f"{overview_server}/overview?modality=Protein", wait_until="load")
    wait_ready(page)
    page.wait_for_selector("#c2-chart[data-c2-state='ready']")
    page.locator("#c2-chart").scroll_into_view_if_needed()

    geometry = json.loads(page.locator("#c2-chart").get_attribute("data-c2-geometry") or "[]")
    bins = json.loads(page.locator("#c2-chart").get_attribute("data-c2-bins") or "[]")
    assert bins and geometry
    target = next(item for item in geometry if item["cohorts"] > 0 and item["y"] is not None)
    distinct = next(bin_entry["key"] for bin_entry in bins if bin_entry["key"] != target["key"])

    # Same-facet and unrelated drafts stay uncommitted.
    page.select_option("#filter-ada-bin", distinct)
    page.select_option("#filter-route", "Intravenous")
    _wait_hint(page)
    assert page.locator("#filter-chips li").count() == 1
    before_requests = len(_api_urls(requests))
    before_history = page.evaluate("() => history.length")
    assert page.evaluate("() => location.search") == "?modality=Protein"

    def click_mark(key: str) -> None:
        # Dismiss any tooltip left under the cursor by the previous activation;
        # its overlay would otherwise receive the next real click.
        page.mouse.move(2, 2)
        page.locator("#c2-chart").scroll_into_view_if_needed()
        # Wait for the bar's rendered geometry to match the accepted bin, so a
        # mid-animation frame cannot swallow the activation.
        page.wait_for_function(
            """(key) => {
                const chart = document.querySelector('#c2-chart');
                if (!chart || !chart.dataset.c2Geometry) return false;
                const bin = JSON.parse(chart.dataset.c2Geometry).find((item) => item.key === key);
                if (!bin || bin.y === null) return false;
                const base = chart.getBoundingClientRect();
                return [...chart.querySelectorAll('svg path')].some((path) => {
                    const rect = path.getBoundingClientRect();
                    if (rect.width <= 0 || rect.height <= 0) return false;
                    const left = rect.left - base.left;
                    const right = rect.right - base.left;
                    const top = rect.top - base.top;
                    return Math.abs((left + right) / 2 - bin.x) <= 2.5
                        && Math.abs(top - bin.y) <= 2.5;
                });
            }""",
            arg=key,
        )
        chart = _rect(page, "#c2-chart")
        hit = page.evaluate(
            """(key) => {
                const chart = document.querySelector('#c2-chart');
                const bin = JSON.parse(chart.dataset.c2Geometry).find((item) => item.key === key);
                const base = chart.getBoundingClientRect();
                for (const path of chart.querySelectorAll('svg path')) {
                    const rect = path.getBoundingClientRect();
                    if (rect.width <= 0 || rect.height <= 0) continue;
                    const left = rect.left - base.left;
                    const right = rect.right - base.left;
                    if (Math.abs((left + right) / 2 - bin.x) <= 2.5
                        && Math.abs((rect.top - base.top) - bin.y) <= 2.5) {
                        return {x: (left + right) / 2, y: rect.top - base.top + rect.height / 2};
                    }
                }
                return null;
            }""",
            key,
        )
        assert hit is not None, key
        page.mouse.click(chart["x"] + hit["x"], chart["y"] + hit["y"])

    committed = f"?modality=Protein&ada_bin={target['key']}"
    click_mark(target["key"])
    page.wait_for_function("(expected) => location.search === expected", arg=committed)
    page.wait_for_function("() => (document.querySelector('#filter-ada-bin')?.value ?? '') !== ''")
    page.wait_for_function("() => (document.querySelector('#filter-route')?.value ?? '') === ''")
    page.wait_for_function("() => document.activeElement?.id === 'panel-c2-title'")
    assert _hint_text(page) == ""
    assert page.locator("#filter-chips li").count() == 2
    assert page.evaluate("() => history.length") == before_history + 1
    assert len(_api_urls(requests)) == before_requests + 1
    assert page.evaluate("() => location.hash") == "#panel-c2"
    assert _heading_below_sticky_row(page, "panel-c2-title")["inView"]
    # Exact accepted rows belong to this bin's controlled membership, not the
    # full reference list.
    assert _all_observation_refs(page) == CHART_BIN_MEMBERS[target["key"]]

    # The same plotted mark clears its committed facet on a second activation.
    click_mark(target["key"])
    page.wait_for_function("() => location.search === '?modality=Protein'")
    page.wait_for_function("() => document.activeElement?.id === 'panel-c2-title'")
    assert page.locator("#filter-chips li").count() == 1
    assert _hint_text(page) == ""
    assert page.evaluate("() => history.length") == before_history + 2
    assert len(_api_urls(requests)) == before_requests + 2
    # Clearing restores exactly the unfiltered exposed membership.
    assert _all_observation_refs(page) == FIFTY_ONE_REFS

    # A mark that matches only the draft Filters its own committed facet: the
    # committed query has no ada_bin, so the plotted activation accepts it and
    # the draft resyncs to the accepted state.
    draft_bin = next(
        item["key"]
        for item in geometry
        if item["cohorts"] > 0 and item["y"] is not None and item["key"] != target["key"]
    )
    page.select_option("#filter-ada-bin", draft_bin)
    _wait_hint(page)
    assert page.evaluate("() => location.search") == "?modality=Protein"
    draft_requests = len(_api_urls(requests))
    draft_history = page.evaluate("() => history.length")
    click_mark(draft_bin)
    page.wait_for_function(
        "(expected) => location.search === expected",
        arg=f"?modality=Protein&ada_bin={draft_bin}",
    )
    page.wait_for_function("() => document.activeElement?.id === 'panel-c2-title'")
    assert page.locator("#filter-chips li").count() == 2
    assert _hint_text(page) == ""
    assert len(_api_urls(requests)) == draft_requests + 1
    assert page.evaluate("() => history.length") == draft_history + 1
    # The draft-matching mark accepts exactly that bin's controlled members.
    assert _all_observation_refs(page) == CHART_BIN_MEMBERS[draft_bin]

    # Clearing a committed bin while a different bin is drafted uses the
    # committed facet, not the draft, and discards the unrelated draft.
    page.select_option("#filter-ada-bin", target["key"])
    _wait_hint(page)
    assert page.evaluate("() => location.search") == f"?modality=Protein&ada_bin={draft_bin}"
    clear_requests = len(_api_urls(requests))
    clear_history = page.evaluate("() => history.length")
    click_mark(draft_bin)
    page.wait_for_function("() => location.search === '?modality=Protein'")
    page.wait_for_function("() => document.activeElement?.id === 'panel-c2-title'")
    assert page.evaluate("() => (document.querySelector('#filter-ada-bin')?.value ?? '')") == ""
    assert page.locator("#filter-chips li").count() == 1
    assert _hint_text(page) == ""
    assert len(_api_urls(requests)) == clear_requests + 1
    assert page.evaluate("() => history.length") == clear_history + 1
    assert _all_observation_refs(page) == FIFTY_ONE_REFS
    page.context.close()


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
def test_phone_row_and_apply_focus_by_keyboard(
    playwright_instance: Any, request: Any, overview_server: str, profile: str
) -> None:
    """AC29: keyboard row Filter/Clear and Apply focus on a measured phone."""
    browser = request.getfixturevalue(f"{profile}_browser")
    page = phone_page(playwright_instance, browser, profile)
    page.goto(f"{overview_server}/overview?modality=Protein", wait_until="load")
    wait_ready(page)

    # Keyboard opens the phone filters; the chart-data table is already mounted
    # from the ready view, so the row action runs from C2.
    page.locator("#phone-filters-summary").focus()
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.querySelector('#phone-filters')?.open === true")
    page.wait_for_selector("#c2-table")
    bin_key = page.locator("#c2-table tbody th").first.inner_text().strip()
    page.locator("#c2-table .chart-action").first.focus()
    page.keyboard.press("Enter")
    page.wait_for_function("() => (document.querySelector('#filter-ada-bin')?.value ?? '') !== ''")
    expected = f"?modality=Protein&ada_bin={bin_key}"
    page.wait_for_function("(value) => location.search === value", arg=expected)
    page.wait_for_function("() => document.activeElement?.id === 'panel-c2-title'")
    assert page.evaluate("() => location.hash") == "#panel-c2"
    assert _heading_below_sticky_row(page, "panel-c2-title")["inView"]

    # Keyboard Clear through the same plotted-data row.
    page.locator("#c2-data > summary").focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("#c2-table")
    page.locator("#c2-table .chart-action").first.focus()
    page.keyboard.press("Enter")
    page.wait_for_function("() => location.search === '?modality=Protein'")
    page.wait_for_function("() => document.activeElement?.id === 'panel-c2-title'")
    assert page.locator("#filter-chips li").count() == 1

    # Keyboard Apply commits the draft and focuses the accepted chips.
    if page.locator("#phone-filters").get_attribute("open") is None:
        page.locator("#phone-filters-summary").focus()
        page.keyboard.press("Enter")
        page.wait_for_function("() => document.querySelector('#phone-filters')?.open === true")
    page.select_option("#filter-route", "Intravenous")
    _wait_hint(page)
    page.locator("#apply-overview-filters").focus()
    page.keyboard.press("Enter")
    page.wait_for_function(
        "(value) => location.search === value",
        arg=_canonical_search(modality="Protein", route="Intravenous"),
    )
    page.wait_for_function("() => document.activeElement?.id === 'overview-active-filters'")
    assert page.locator("#filter-chips li").count() == 2
    assert _hint_text(page) == ""
    page.context.close()


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
def test_phone_touch_filter_clear_and_apply_focus(
    playwright_instance: Any,
    request: pytest.FixtureRequest,
    overview_server: str,
    profile: str,
) -> None:
    """AC29: real phone taps for row Filter/Clear and Apply focus outcomes."""
    browser = request.getfixturevalue(f"{profile}_browser")
    page = phone_page(playwright_instance, browser, profile)
    page.goto(f"{overview_server}/overview?modality=Protein", wait_until="load")
    wait_ready(page)
    touch_edge_activate(page, "#phone-filters-summary")
    page.wait_for_function("() => document.querySelector('#phone-filters')?.open === true")
    # The ready view already mounted the chart-data table.
    page.wait_for_selector("#c2-table")
    bin_key = page.locator("#c2-table tbody th").first.inner_text().strip()
    page.locator("#c2-table .chart-action").first.tap()
    page.wait_for_function(
        "(value) => location.search === value",
        arg=f"?modality=Protein&ada_bin={bin_key}",
    )
    page.wait_for_function("() => document.activeElement?.id === 'panel-c2-title'")
    assert page.evaluate("() => location.hash") == "#panel-c2"
    assert _heading_below_sticky_row(page, "panel-c2-title")["inView"]
    assert page.evaluate("() => location.pathname + location.search + location.hash") == (
        f"/overview?modality=Protein&ada_bin={bin_key}#panel-c2"
    )

    touch_edge_activate(page, "#c2-data > summary")
    page.wait_for_selector("#c2-table")
    page.locator("#c2-table .chart-action").first.tap()
    page.wait_for_function("() => location.search === '?modality=Protein'")
    page.wait_for_function("() => document.activeElement?.id === 'panel-c2-title'")
    # Clear keeps the section destination visible below the sticky row.
    assert page.evaluate("() => location.pathname + location.search + location.hash") == (
        "/overview?modality=Protein#panel-c2"
    )
    assert _heading_below_sticky_row(page, "panel-c2-title")["inView"]

    if page.locator("#phone-filters").get_attribute("open") is None:
        touch_edge_activate(page, "#phone-filters-summary")
        page.wait_for_function("() => document.querySelector('#phone-filters')?.open === true")
    page.select_option("#filter-route", "Intravenous")
    _wait_hint(page)
    touch_edge_activate(page, "#apply-overview-filters")
    page.wait_for_function(
        "(value) => location.search === value",
        arg=_canonical_search(modality="Protein", route="Intravenous"),
    )
    page.wait_for_function("() => document.activeElement?.id === 'overview-active-filters'")
    assert page.locator("#filter-chips li").count() == 2
    assert _hint_text(page) == ""
    # Apply commits the exact accepted address with its destination fragment,
    # and the focused chips group sits below the sticky row, not behind it.
    assert page.evaluate("() => location.pathname + location.search + location.hash") == (
        f"/overview{_canonical_search(modality='Protein', route='Intravenous')}"
        "#overview-active-filters"
    )
    assert _heading_below_sticky_row(page, "overview-active-filters")["inView"]
    page.context.close()


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
def test_phone_section_activation_by_touch(
    playwright_instance: Any,
    request: pytest.FixtureRequest,
    overview_server: str,
    profile: str,
) -> None:
    """AC29: real phone taps activate section targets, including a scrolled one."""
    browser = request.getfixturevalue(f"{profile}_browser")
    page = phone_page(playwright_instance, browser, profile)
    page.goto(f"{overview_server}/overview?modality=Protein", wait_until="load")
    wait_ready(page)
    # A fresh one-filter phone load starts closed and still shows data in the
    # first screen, with the accepted chips group outside the disclosure.
    assert page.locator("#phone-filters").get_attribute("open") is None
    assert page.locator("#phone-filters-summary").inner_text().strip() == "Filters (1 active)"
    assert page.locator("#filter-chips li").count() == 1
    assert page.locator("#kpi-trials").bounding_box()["y"] < 844

    # C7 sits at the end of the compact scrollable row: activating it requires
    # scrolling the row, and both profiles must still reach and focus it.
    for section in ("panel-c7", "panel-c2", "panel-c1"):
        link = page.locator(f"#overview-sections a[href='#{section}']")
        link.scroll_into_view_if_needed()
        link.tap()
        page.wait_for_function("(hash) => location.hash === hash", arg=f"#{section}")
        page.wait_for_function("(id) => document.activeElement?.id === id", arg=f"{section}-title")
        assert _heading_below_sticky_row(page, f"{section}-title")["inView"]
        # A section tap changes only the fragment; the committed query stays.
        assert page.evaluate("() => location.pathname + location.search + location.hash") == (
            f"/overview?modality=Protein#{section}"
        )
        # A section jump never overflows the document horizontally.
        assert page.evaluate(
            "() => document.documentElement.scrollWidth <= window.innerWidth + 0.5"
        )
    assert page.locator("#filter-chips li").count() == 1
    page.context.close()


def test_navigation_intent_follows_the_active_history_entry(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC26: an abandoned jump expires; focus and Retry follow the live entry.

    Three initial-load variants (bare direct, C5 deep link and bare Reset) jump
    to C6 and then return to their own entry while the summary is held. On
    acceptance the address of the entry the user is on is restored and the
    abandoned C6 focus is gone. The explicit-Apply return keeps its own
    active-filters intent, and its failure makes Retry return there.
    """
    page = open_page(chromium_browser)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))

    def held_back(direct_url: str, expected_hash: str) -> None:
        held: list[Any] = []
        page.route("**/overview/data*", lambda route: held.append(route))
        page.goto(f"{overview_server}{direct_url}", wait_until="domcontentloaded")
        page.wait_for_selector("#loading-overview")
        page.locator("#overview-sections a[href='#panel-c6']").click()
        page.wait_for_function("() => location.hash === '#panel-c6'")
        page.go_back()
        page.wait_for_function("(hash) => location.hash === hash", arg=expected_hash)
        assert len(held) == 1
        before = _summary_requests(requests)
        held[0].continue_()
        page.wait_for_selector("#overview-content", state="attached")
        page.wait_for_function("() => document.querySelector('#c2-chart') !== null")
        # The jump and its removal start no additional summary request.
        assert _summary_requests(requests) == before
        active = _active_element_id(page)
        assert active != "panel-c6-title", active
        assert active != "overview-active-filters", active
        assert page.evaluate("() => location.hash") == expected_hash
        page.unroute("**/overview/data*")

    # (a1) Bare direct load: the abandoned C6 intent does not survive Back.
    held_back("/overview", "")
    assert page.evaluate("() => window.scrollY") == 0

    # (a2) C5 deep link: the entry's own heading is restored, not C6.
    held_back("/overview?modality=Protein#panel-c5", "#panel-c5")
    assert _heading_below_sticky_row(page, "panel-c5-title")["inView"]
    assert page.evaluate("() => location.hash") == "#panel-c5"

    # (a3) Bare Reset entry: the jump intent expires when returning to it.
    page.goto(f"{overview_server}/overview?modality=Protein", wait_until="load")
    wait_ready(page)
    page.wait_for_selector("#observations-table")
    held = []
    page.route("**/overview/data*", lambda route: held.append(route))
    before_reset = len(_summary_requests(requests))
    page.click("#reset-overview")
    page.wait_for_selector("#loading-overview")
    # Reset starts exactly one summary request; the jump and Back add none.
    assert len(_summary_requests(requests)) == before_reset + 1
    page.locator("#overview-sections a[href='#panel-c6']").click()
    page.wait_for_function("() => location.hash === '#panel-c6'")
    page.go_back()
    page.wait_for_function("() => location.hash === ''")
    assert len(_summary_requests(requests)) == before_reset + 1
    # Back restores the entry's own scroll position instead of the abandoned
    # C6 heading, and acceptance must keep it there.
    assert page.evaluate("() => window.scrollY") == 0
    held[0].continue_()
    page.wait_for_selector("#overview-content", state="attached")
    assert page.evaluate("() => location.pathname + location.search + location.hash") == "/overview"
    assert len(_summary_requests(requests)) == before_reset + 1
    assert page.evaluate("() => window.scrollY") == 0
    active = _active_element_id(page)
    assert active != "panel-c6-title", active
    assert active != "overview-active-filters", active
    page.unroute("**/overview/data*")

    # (b) Apply SC, jump C6, Back to the still-pending Apply entry. The
    # request's own action owns active-filters, so acceptance focuses it and a
    # failure Retries the active entry rather than the abandoned C6.
    page.goto(f"{overview_server}/overview?modality=Protein", wait_until="load")
    wait_ready(page)
    page.wait_for_selector("#observations-table")
    failing: list[Any] = []
    page.route("**/overview/data*", lambda route: failing.append(route))
    page.select_option("#filter-route", "Subcutaneous")
    page.click("#apply-overview-filters")
    page.wait_for_selector("#loading-overview")
    page.locator("#overview-sections a[href='#panel-c6']").click()
    page.wait_for_function("() => location.hash === '#panel-c6'")
    page.go_back()
    page.wait_for_function("() => location.hash === '#overview-active-filters'")
    failing[0].fulfill(
        status=503,
        content_type="application/json",
        body='{"error": "overview_unavailable"}',
    )
    page.wait_for_selector("#overview-unavailable")
    page.wait_for_function("() => document.activeElement?.id === 'overview-unavailable'")
    assert page.evaluate("() => location.search + location.hash") == (
        "?route=Subcutaneous&modality=Protein#overview-active-filters"
    )
    page.unroute("**/overview/data*")
    retry_before = _summary_requests(requests)
    page.click("#summary-retry")
    page.wait_for_selector("#overview-content", state="attached")
    page.wait_for_function("() => document.activeElement?.id === 'overview-active-filters'")
    assert page.evaluate("() => location.search + location.hash") == (
        "?route=Subcutaneous&modality=Protein#overview-active-filters"
    )
    assert len(_summary_requests(requests)) == len(retry_before) + 1
    page.context.close()


def test_passive_navigation_after_reload_keeps_scroll_not_action_focus(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC26 / owner property (b): pre-reload history cannot assign action focus.

    Both directions use real Forward/Back navigation and a real reload. The
    page-local entry counter restarts on reload while older entries keep their
    ids, so only intent recorded by the current document may focus a
    destination. A history-started summary restores the visible destination and
    leaves focus alone, without an extra request.
    """
    sc_search = _canonical_search(route="Subcutaneous")

    # (1) Forward after reload: bare, Apply SC, C6, Back twice, reload, then
    # Forward to the SC Apply entry (held) and Forward to C6.
    page = open_page(chromium_browser)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    page.wait_for_selector("#observations-table")
    page.select_option("#filter-route", "Subcutaneous")
    page.click("#apply-overview-filters")
    page.wait_for_function("() => document.activeElement?.id === 'overview-active-filters'")
    page.wait_for_function("(value) => location.search === value", arg=sc_search)
    page.locator("#overview-sections a[href='#panel-c6']").click()
    page.wait_for_function("() => location.hash === '#panel-c6'")
    page.go_back()
    page.wait_for_function("() => location.hash === '#overview-active-filters'")
    page.go_back()
    page.wait_for_function(
        "() => location.pathname + location.search + location.hash === '/overview'"
    )
    page.reload(wait_until="load")
    wait_ready(page)
    page.wait_for_selector("#observations-table")

    held: list[Any] = []
    page.route("**/overview/data*", lambda route: held.append(route))
    page.go_forward()
    page.wait_for_function("(value) => location.search === value", arg=sc_search)
    page.wait_for_selector("#loading-overview")
    assert len(held) == 1
    page.go_forward()
    page.wait_for_function("() => location.hash === '#panel-c6'")
    # The C6 entry belongs to the previous document: it starts no request.
    assert len(held) == 1
    before_release = _summary_requests(requests)
    held[0].continue_()
    page.wait_for_selector("#overview-content", state="attached")
    page.wait_for_function("() => document.querySelector('#c2-chart') !== null")
    assert page.evaluate("() => location.pathname + location.search + location.hash") == (
        f"/overview{sc_search}#panel-c6"
    )
    assert _heading_below_sticky_row(page, "panel-c6-title")["inView"]
    assert _active_element_id(page) != "panel-c6-title"
    assert not _active_element_id(page).endswith("-title")
    assert _active_element_id(page) != "overview-active-filters"
    assert _summary_requests(requests) == before_release
    page.unroute("**/overview/data*")
    page.context.close()

    # (2) Back after reload: bare, C5, C6, reload at C6 with the initial
    # summary held, then Back to C5 and release.
    page = open_page(chromium_browser)
    requests = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    page.wait_for_selector("#observations-table")
    page.locator("#overview-sections a[href='#panel-c5']").click()
    page.wait_for_function("() => location.hash === '#panel-c5'")
    page.wait_for_function("() => document.activeElement?.id === 'panel-c5-title'")
    page.locator("#overview-sections a[href='#panel-c6']").click()
    page.wait_for_function("() => location.hash === '#panel-c6'")
    page.wait_for_function("() => document.activeElement?.id === 'panel-c6-title'")

    held = []
    page.route("**/overview/data*", lambda route: held.append(route))
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("#loading-overview")
    assert len(held) == 1
    before_release = len(_summary_requests(requests))
    page.go_back()
    page.wait_for_function("() => location.hash === '#panel-c5'")
    assert len(_summary_requests(requests)) == before_release
    assert len(held) == 1
    held[0].continue_()
    page.wait_for_selector("#overview-content", state="attached")
    page.wait_for_function("() => document.querySelector('#c2-chart') !== null")
    assert page.evaluate("() => location.pathname + location.search + location.hash") == (
        "/overview#panel-c5"
    )
    assert _heading_below_sticky_row(page, "panel-c5-title")["inView"]
    assert _active_element_id(page) != "panel-c5-title"
    assert not _active_element_id(page).endswith("-title")
    assert _active_element_id(page) != "overview-active-filters"
    assert len(_summary_requests(requests)) == before_release
    page.unroute("**/overview/data*")
    page.context.close()


# ---------------------------------------------------------------------------
# Spec 004 revision 5 acceptance: C7 active-filters group and C3 FDA caveat
# ---------------------------------------------------------------------------


def _assert_active_filters_group(page: Any) -> Any:
    """Resolve the browser-computed group by name and return its locator."""
    group = page.get_by_role("group", name="Active filters", exact=True)
    assert group.count() == 1, "exactly one visible group must carry the name"
    assert group.get_attribute("id") == "overview-active-filters"
    assert group.get_attribute("aria-labelledby") == "active-filters-label"
    label = page.locator("#active-filters-label")
    assert label.inner_text().strip() == "Active filters"
    assert group.is_visible()
    assert not page.locator("#overview-active-filters[aria-label]").count(), (
        "the name must come from the labelling relationship"
    )
    return group


def test_active_filters_is_a_named_group_in_empty_committed_and_phone_views(
    playwright_instance: Any,
    chromium_browser: Any,
    overview_server: str,
    loopback_guard: Any,
) -> None:
    """AC27: the active-filters container is a labeled group with exact name."""
    page = open_page(chromium_browser)
    loopback_guard.install(page.context)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    _assert_active_filters_group(page)
    assert page.locator("#no-active-filters").is_visible()

    # Applying a filter keeps the same named group and the existing focus and
    # destination behaviour.
    page.select_option("#filter-route", "Subcutaneous")
    page.click("#apply-overview-filters")
    page.wait_for_function("() => location.search === '?route=Subcutaneous'")
    page.wait_for_function("() => document.activeElement?.id === 'overview-active-filters'")
    assert page.evaluate("() => location.hash") == "#overview-active-filters"
    _assert_active_filters_group(page)
    assert page.locator("#filter-chips li").count() == 1
    assert loopback_guard.blocked == []
    page.context.close()

    # At 390 CSS px the group stays visible outside the closed filter disclosure.
    phone = phone_page(playwright_instance, chromium_browser, "chromium")
    loopback_guard.install(phone.context)
    phone.goto(f"{overview_server}/overview?route=Subcutaneous", wait_until="load")
    wait_ready(phone)
    assert phone.viewport_size == PHONE_VIEWPORT, phone.viewport_size
    assert phone.locator("#phone-filters").get_attribute("open") is None
    assert phone.evaluate(
        "() => !document.querySelector('#phone-filters').contains("
        "document.querySelector('#overview-active-filters'))"
    )
    group = _assert_active_filters_group(phone)
    assert phone.locator("#filter-chips li").count() == 1
    assert phone.locator("#filter-chips").is_visible()
    box = group.bounding_box()
    assert box is not None
    assert box["x"] >= 0 and box["x"] + box["width"] <= PHONE_VIEWPORT["width"] + 0.5
    phone.context.close()


def _assert_c3_comparison_caveat(page: Any) -> None:
    """Assert the C3 cross-product caveat carries its own FDA attribution."""
    c3 = page.locator("#panel-c3")
    assert c3.count() == 1
    # The tier is visually uppercased by CSS; the accessible text is the label.
    tier = c3.locator(".tier")
    assert tier.count() == 1
    assert tier.inner_text().strip().lower() == "descriptive across products"
    assert tier.is_visible(), "the C3 comparison tier must be visibly rendered"
    caveat = c3.locator(".caveat")
    assert caveat.count() == 1
    assert caveat.is_visible(), "the C3 comparison warning must be visibly rendered"
    text = " ".join(caveat.inner_text().split())
    assert "Differences in assay methods preclude meaningful comparisons across products." in text
    assert "FDA draft labeling guidance" in text
    # The attribution is tied to the warning: exactly one link, inside the C3
    # caveat, pointing at the exact Methods reference fragment.
    links = c3.locator("a[href='/about/methods#ref-5']")
    assert links.count() == 1
    link = caveat.locator("a[href='/about/methods#ref-5']")
    assert link.count() == 1
    assert link.is_visible(), "the C3 FDA citation link must be visibly rendered"
    assert link.inner_text().strip() == "[5]"
    href = link.get_attribute("href")
    assert href is not None
    parsed = urlsplit(href)
    assert parsed.path == "/about/methods"
    assert parsed.fragment == "ref-5"
    # A citation elsewhere (C4, or the Methods document itself) is not C3
    # evidence: C3 owns exactly this one link, and the C4 sides carry their own.
    assert c3.locator("a[href='/about/methods#ref-5']").count() == 1
    for side in page.locator("#panel-c4 .c4-side[data-c4-side]").all():
        assert side.locator(".caveat a[href='/about/methods#ref-5']").count() == 1


def test_c3_comparison_caveat_attributes_the_fda_guidance_when_viewed_filtered(
    chromium_browser: Any, overview_server: str, loopback_guard: Any
) -> None:
    """R10: the C3 warning is visibly attributed to the FDA guidance in both views."""
    page = open_page(chromium_browser)
    loopback_guard.install(page.context)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    _assert_c3_comparison_caveat(page)

    # The filtered view must carry exactly the accepted filter, not merely a
    # filtered-looking URL, before the same scoped warning is asserted.
    page.goto(f"{overview_server}/overview?modality=Protein", wait_until="load")
    wait_ready(page)
    chip_label = _summary_payload(overview_server, "?modality=Protein")["panels"]["c7"]["chips"][0][
        "label"
    ]
    chips = page.locator("#filter-chips li")
    assert chips.count() == 1
    assert chips.first.is_visible()
    chip_text = page.locator("#filter-chips li span")
    assert chip_text.count() == 1
    assert chip_text.inner_text().strip() == chip_label
    _assert_c3_comparison_caveat(page)
    assert loopback_guard.blocked == []
    page.context.close()


# ---------------------------------------------------------------------------
# Revision 5 owner-reported iPhone display defects
# ---------------------------------------------------------------------------


def _svg_text_report(page: Any, selector: str) -> dict[str, Any]:
    """Painted SVG text bounds of one chart host, in CSS pixels."""
    report = page.evaluate(
        """(sel) => {
            const host = document.querySelector(sel);
            if (!host) return null;
            const box = host.getBoundingClientRect();
            const texts = [...host.querySelectorAll('svg text')].map((node) => {
                const r = node.getBoundingClientRect();
                return {
                    text: node.textContent.trim(),
                    x: r.x, y: r.y, width: r.width, height: r.height,
                    transform: node.getAttribute('transform'),
                };
            });
            return {box: {x: box.x, y: box.y, width: box.width, height: box.height}, texts};
        }""",
        selector,
    )
    assert report is not None, selector
    return report


def _assert_c4_side_caveats(page: Any, context: Any) -> None:
    """R10/A1: each C4 side owns the FDA-attributed assay-method caveat.

    The assertion is scoped to each visible side so a citation attached to the
    other side (or to a different claim) cannot satisfy it, and the within side
    must additionally keep its dose/schedule limitation.
    """
    sides = page.locator("#panel-c4 .c4-side[data-c4-side]")
    assert sides.count() == 2, context
    for side in sides.all():
        assert side.locator(".tier").is_visible(), context
        caveats = side.locator(".caveat")
        assert caveats.count() == 1, context
        caveat = caveats.first
        assert caveat.is_visible(), context
        text = " ".join(caveat.inner_text().split())
        assert (
            "Differences in assay methods preclude meaningful comparisons across products." in text
        ), (context, text)
        assert "FDA draft labeling guidance" in text, (context, text)
        link = caveat.locator("a[href='/about/methods#ref-5']")
        assert link.count() == 1 and link.is_visible(), context
        assert link.inner_text().strip() == "[5]", context
    within_text = " ".join(
        page.locator("#panel-c4 .c4-side[data-c4-side='within-trial']")
        .locator(".caveat")
        .inner_text()
        .split()
    )
    assert "dose and schedule" in within_text.lower(), (context, within_text)


def test_c4_each_side_attributes_the_fda_guidance(
    chromium_browser: Any, overview_server: str, loopback_guard: Any
) -> None:
    """R10/AC14: both C4 sides carry a visible, panel-scoped FDA citation."""
    page = open_page(chromium_browser)
    loopback_guard.install(page.context)
    page.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
    wait_ready(page)
    sides = page.locator("#panel-c4 .c4-side[data-c4-side]")
    assert sides.count() == 2
    for side in sides.all():
        assert side.locator(".tier").is_visible()
        caveat = side.locator(".caveat")
        assert caveat.is_visible()
        text = " ".join(caveat.inner_text().split())
        assert "FDA draft labeling guidance" in text
        link = caveat.locator("a[href='/about/methods#ref-5']")
        assert link.count() == 1 and link.is_visible()
        assert link.inner_text().strip() == "[5]"
    across = page.locator("#panel-c4 .c4-side[data-c4-side='across-studies']")
    assert (
        "Differences in assay methods preclude meaningful comparisons across products."
        in " ".join(across.locator(".caveat").inner_text().split())
    )
    within = page.locator("#panel-c4 .c4-side[data-c4-side='within-trial']")
    assert "dose and schedule" in " ".join(within.inner_text().lower().split())
    assert "matching trials" in page.locator("#c4-totals").inner_text()
    _assert_c4_side_caveats(page, "populated")

    # The single-route view keeps the across-studies side and its citation even
    # though no within-trial contrast remains; the within-trial side must keep
    # its own visible tier, dose/schedule limitation and attribution.
    page.goto(f"{overview_server}/overview?route=Intravenous&baseline=1", wait_until="load")
    wait_ready(page)
    sides = page.locator("#panel-c4 .c4-side[data-c4-side]")
    assert sides.count() == 2
    for side in sides.all():
        assert side.locator(".tier").is_visible()
        caveat = side.locator(".caveat")
        assert caveat.is_visible()
        assert "FDA draft labeling guidance" in " ".join(caveat.inner_text().split())
        assert caveat.locator("a[href='/about/methods#ref-5']").count() == 1
    assert page.locator("#c4-contrast-empty").is_visible()
    assert page.locator("#c4-no-contrasts").is_visible()
    assert "matching trials" in page.locator("#c4-totals").inner_text()
    _assert_c4_side_caveats(page, "single-route")

    # The exposed-empty view keeps the reasons, counts and both attributed
    # sides; a bare caveat without the local FDA citation is a regression.
    page.goto(f"{overview_server}/overview?route=Intravenous&year=2002", wait_until="load")
    page.wait_for_selector("#panel-c4")
    assert page.locator("#overview-empty").count() == 1
    sides = page.locator("#panel-c4 .c4-side[data-c4-side]")
    assert sides.count() == 2
    for side in sides.all():
        assert side.locator(".tier").is_visible()
        caveat = side.locator(".caveat")
        assert caveat.is_visible()
        assert "FDA draft labeling guidance" in " ".join(caveat.inner_text().split())
        link = caveat.locator("a[href='/about/methods#ref-5']")
        assert link.count() == 1 and link.is_visible()
        assert link.inner_text().strip() == "[5]"
    assert page.locator("#c4-across-empty").is_visible()
    assert page.locator("#c4-contrast-empty").is_visible()
    assert page.locator("#c4-no-contrasts").is_visible()
    assert "matching trials" in page.locator("#c4-totals").inner_text()
    _assert_c4_side_caveats(page, "exposed-empty")
    assert loopback_guard.blocked == []
    page.context.close()


def _assert_svg_text_inside(report: dict[str, Any], context: Any) -> None:
    """Require every painted SVG text box to sit inside the chart host."""
    box = report["box"]
    assert report["texts"], context
    for entry in report["texts"]:
        assert entry["width"] > 0 and entry["height"] > 0, (context, entry)
        assert entry["x"] >= box["x"] - 1, (context, entry, box)
        assert entry["y"] >= box["y"] - 1, (context, entry, box)
        assert entry["x"] + entry["width"] <= box["x"] + box["width"] + 1, (context, entry, box)
        assert entry["y"] + entry["height"] <= box["y"] + box["height"] + 1, (context, entry, box)


def _assert_svg_text_disjoint(report: dict[str, Any], context: Any) -> None:
    """Require painted text rectangles not to overlap each other.

    WebKit reports a 14 px line box for a 10 px font on a 12 px line step, so
    adjacent wrapped lines touch by up to two pixels without their glyphs
    colliding. The check therefore only treats a real intersection as overlap.
    """
    entries = [entry for entry in report["texts"] if entry["width"] and entry["height"]]
    for index, first in enumerate(entries):
        for second in entries[index + 1 :]:
            horizontal = min(first["x"] + first["width"], second["x"] + second["width"]) - max(
                first["x"], second["x"]
            )
            vertical = min(first["y"] + first["height"], second["y"] + second["height"]) - max(
                first["y"], second["y"]
            )
            assert not (horizontal > 2 and vertical > 2.5), (
                context,
                first,
                second,
                horizontal,
                vertical,
            )


def _painted_marks(page: Any, selector: str) -> list[dict[str, Any]]:
    """Return the actually painted symbol paths of one rendered chart."""
    marks = page.evaluate(
        """(sel) => [...document.querySelectorAll(sel + ' svg path')].map((path) => {
            const rect = path.getBoundingClientRect();
            return {
                d: path.getAttribute('d') || '',
                fill: path.getAttribute('fill'),
                stroke: path.getAttribute('stroke'),
                x: rect.x, y: rect.y, width: rect.width, height: rect.height,
                cx: rect.x + rect.width / 2, cy: rect.y + rect.height / 2,
            };
        })""",
        selector,
    )
    return [mark for mark in marks if mark["fill"] not in (None, "none") and mark["width"] > 0]


def _painted_shape(mark: dict[str, Any]) -> str:
    """Name the painted ECharts symbol of one strip-plot path."""
    if "A" in mark["d"]:
        return "circle"
    if "Z" in mark["d"]:
        return "triangle"
    return ""


def _c4_strip_shape_assignment(page: Any, context: Any) -> None:
    """Prove every painted C4 mark sits at its datum's rate with its own symbol.

    The value-axis tick labels give the pixel mapping, the category labels give
    each route's row, and the small cohort flag in the exposed coordinates gives
    the required triangle/circle. A mark assigned to the wrong datum or drawn
    with the wrong symbol therefore fails at its own point, not only in a count.
    """
    coordinates = json.loads(page.locator("#c4-chart").get_attribute("data-coordinates") or "[]")
    assert coordinates, (*context, "no c4 coordinates")
    report = _svg_text_report(page, "#c4-chart")
    texts = report["texts"]
    ticks = [
        (float(entry["text"]), entry["x"] + entry["width"] / 2)
        for entry in texts
        if re.fullmatch(r"\d+(?:\.\d+)?", entry["text"])
    ]
    assert len(ticks) >= 2, (*context, ticks)
    count = len(ticks)
    sum_v = sum(value for value, _ in ticks)
    sum_x = sum(x for _, x in ticks)
    sum_vv = sum(value * value for value, _ in ticks)
    sum_vx = sum(value * x for value, x in ticks)
    denominator = count * sum_vv - sum_v * sum_v
    assert denominator != 0, (*context, ticks)
    slope = (count * sum_vx - sum_v * sum_x) / denominator
    intercept = (sum_x - slope * sum_v) / count
    assert slope > 0, (*context, ticks)

    marks = _painted_marks(page, "#c4-chart")
    assert marks, (*context, "no c4 marks")
    rows: list[list[dict[str, Any]]] = []
    for mark in sorted(marks, key=lambda entry: entry["cy"]):
        for row in rows:
            if abs(row[0]["cy"] - mark["cy"]) <= 1.0:
                row.append(mark)
                break
        else:
            rows.append([mark])

    used: set[int] = set()
    categories = sorted({point["category"] for point in coordinates})
    assert len(rows) == len(categories), (*context, len(rows), categories, marks)
    for category in categories:
        label = [entry for entry in texts if entry["text"] == category]
        assert len(label) == 1, (
            *context,
            category,
            sorted({entry["text"] for entry in texts if "across" in entry["text"]}),
        )
        label_y = label[0]["y"] + label[0]["height"] / 2
        row = min(rows, key=lambda entry: abs(sum(m["cy"] for m in entry) / len(entry) - label_y))
        row_center = sum(m["cy"] for m in row) / len(row)
        assert abs(row_center - label_y) <= 8, (*context, category, row_center, label_y)
        # Group the data by rendered x position so coincident rates compare as a
        # symbol multiset, while every distinct rate gets its own painted marks.
        positions: dict[float, list[dict[str, Any]]] = {}
        for point in (entry for entry in coordinates if entry["category"] == category):
            key = round((slope * point["rate"] + intercept) * 2) / 2
            positions.setdefault(key, []).append(point)
        for expected_x, points in sorted(positions.items()):
            nearby = [
                mark for mark in row if id(mark) not in used and abs(mark["cx"] - expected_x) <= 3.0
            ]
            assert len(nearby) == len(points), (
                *context,
                category,
                expected_x,
                points,
                nearby,
            )
            assert sorted(_painted_shape(mark) for mark in nearby) == sorted(
                point["symbol"] for point in points
            ), (*context, category, expected_x, points, nearby)
            for mark in nearby:
                used.add(id(mark))
        assert all(id(mark) in used for mark in row), (*context, category, row)
    assert len(used) == len(marks), (*context, len(used), len(marks))


def test_phone_charts_paint_axis_units_bounds_and_series_keys(
    playwright_instance: Any,
    chromium_browser: Any,
    webkit_browser: Any,
    overview_server: str,
    loopback_guard: Any,
) -> None:
    """R4/R6/AC14: painted axes, units, bounds, keys and rendered marks."""
    for name, engine in (("chromium", chromium_browser), ("webkit", webkit_browser)):
        for scheme in ("light", "dark"):
            page = phone_page(playwright_instance, engine, name, scheme=scheme)
            loopback_guard.install(page.context)
            page.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
            wait_ready(page)
            page.evaluate("() => document.fonts.ready")
            context = (name, scheme)

            diff = _svg_text_report(page, "#c4-difference-chart")
            _assert_svg_text_inside(diff, ("diff bounds", *context))
            _assert_svg_text_disjoint(diff, ("diff overlap", *context))
            title = [t for t in diff["texts"] if t["text"] == "SC minus IV difference (pp)"]
            assert len(title) == 1, (*context, diff["texts"])
            ticks = [t for t in diff["texts"] if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", t["text"])]
            assert len(ticks) >= 2, (*context, diff["texts"])
            for first_index, first in enumerate(ticks):
                for second in ticks[first_index + 1 :]:
                    assert (
                        first["x"] + first["width"] <= second["x"] + 0.5
                        or second["x"] + second["width"] <= first["x"] + 0.5
                    ), (*context, first, second)

            strip = _svg_text_report(page, "#c4-chart")
            _assert_svg_text_inside(strip, ("strip bounds", *context))
            _assert_svg_text_disjoint(strip, ("strip overlap", *context))
            unit = [t for t in strip["texts"] if t["text"] == "ADA frequency at a timepoint (%)"]
            assert len(unit) == 1, (*context, strip["texts"])
            coordinates = json.loads(
                page.locator("#c4-chart").get_attribute("data-coordinates") or "[]"
            )
            shapes = _painted_marks(page, "#c4-chart")
            triangles = [mark for mark in shapes if "Z" in mark["d"] and "A" not in mark["d"]]
            circles = [mark for mark in shapes if "A" in mark["d"]]
            expected_small = sum(1 for point in coordinates if point["small"])
            expected_other = len(coordinates) - expected_small
            assert len(triangles) == expected_small and len(circles) == expected_other, (
                *context,
                len(triangles),
                expected_small,
                len(circles),
                expected_other,
            )
            assert expected_small >= 1 and expected_other >= 1, (*context, coordinates)
            for mark in triangles + circles:
                assert mark["width"] <= 12 and mark["height"] <= 12, (*context, mark)
            key = page.locator("#c4-shape-key")
            assert key.is_visible(), (*context,)
            key_text = " ".join(key.inner_text().split())
            assert "Small cohort (n < 10)" in key_text and "Other cohort" in key_text
            for shape in (key.locator("svg.key-triangle"), key.locator("svg.key-circle")):
                assert shape.is_visible(), (*context,)
                box = shape.bounding_box()
                assert box is not None and box["width"] > 0 and box["height"] > 0, (*context, box)
            _c4_strip_shape_assignment(page, ("strip assignment", *context))

            c5 = _svg_text_report(page, "#c5-chart")
            _assert_svg_text_inside(c5, ("c5 bounds", *context))
            _assert_svg_text_disjoint(c5, ("c5 overlap", *context))
            painted = {t["text"] for t in c5["texts"] if t["width"] > 0}
            assert "Cohort count" in painted, (*context, painted)
            assert "Median ADA frequency at a timepoint (%)" in painted, (*context, painted)
            c5_marks = _painted_marks(page, "#c5-chart")
            bars = [mark for mark in c5_marks if "Z" in mark["d"] and mark["width"] > 10]
            assert len(bars) == 3, (*context, len(bars))
            c5_key = page.locator("#c5-series-key")
            assert c5_key.is_visible(), (*context,)
            c5_text = " ".join(c5_key.inner_text().split())
            assert "Cohort count (bars, left axis)" in c5_text, (*context, c5_text)
            assert "Median ADA frequency (points, right axis)" in c5_text, (*context, c5_text)
            for swatch in (c5_key.locator(".key-bar"), c5_key.locator(".key-dot")):
                assert swatch.is_visible(), (*context,)
                box = swatch.bounding_box()
                assert box is not None and box["width"] > 0 and box["height"] > 0, (*context, box)
            assert "* Too few cohorts" in page.locator("#c5-sparse-note").inner_text()
            assert page.evaluate(
                "() => document.documentElement.scrollWidth <= window.innerWidth + 1"
            )

            # The selected single-route view keeps the across-studies strip, its
            # unit, shape key and per-point shapes for the one surviving route.
            page.goto(
                f"{overview_server}/overview?route=Intravenous&baseline=1",
                wait_until="load",
            )
            wait_ready(page)
            page.evaluate("() => document.fonts.ready")
            assert page.locator("#c4-chart").count() == 1, (*context, "single route chart")
            single = _svg_text_report(page, "#c4-chart")
            _assert_svg_text_inside(single, ("single bounds", *context))
            _assert_svg_text_disjoint(single, ("single overlap", *context))
            single_names = {entry["text"] for entry in single["texts"]}
            assert "ADA frequency at a timepoint (%)" in single_names, (*context, single_names)
            assert "IV across studies" in single_names, (*context, single_names)
            assert "SC across studies" not in single_names, (*context, single_names)
            single_key = page.locator("#c4-shape-key")
            assert single_key.is_visible(), (*context,)
            single_key_text = " ".join(single_key.inner_text().split())
            assert "Small cohort (n < 10)" in single_key_text, (*context, single_key_text)
            assert "Other cohort" in single_key_text, (*context, single_key_text)
            for shape in (
                single_key.locator("svg.key-triangle"),
                single_key.locator("svg.key-circle"),
            ):
                assert shape.is_visible(), (*context,)
                box = shape.bounding_box()
                assert box is not None and box["width"] > 0 and box["height"] > 0, (*context, box)
            single_coordinates = json.loads(
                page.locator("#c4-chart").get_attribute("data-coordinates") or "[]"
            )
            assert single_coordinates and {point["category"] for point in single_coordinates} == {
                "IV across studies"
            }, (*context, single_coordinates)
            _c4_strip_shape_assignment(page, ("single assignment", *context))
            page.context.close()

    # Desktop keeps the same painted axis names and units.
    page = open_page(chromium_browser)
    loopback_guard.install(page.context)
    page.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
    wait_ready(page)
    page.evaluate("() => document.fonts.ready")
    for selector, texts in (
        ("#c4-chart", {"ADA frequency at a timepoint (%)"}),
        ("#c4-difference-chart", {"SC minus IV difference (pp)"}),
        ("#c5-chart", {"Cohort count", "Median ADA frequency at a timepoint (%)"}),
    ):
        report = _svg_text_report(page, selector)
        _assert_svg_text_inside(report, ("desktop bounds", selector))
        _assert_svg_text_disjoint(report, ("desktop overlap", selector))
        assert texts <= {t["text"] for t in report["texts"]}, (selector, report["texts"])
    assert loopback_guard.blocked == []
    page.context.close()


def test_phone_c4_difference_chart_paints_long_signed_categories(
    playwright_instance: Any,
    chromium_browser: Any,
    webkit_browser: Any,
    overview_server: str,
    loopback_guard: Any,
) -> None:
    """R4/AC14/AC28-29: long contrast labels and both signs stay readable."""
    summary = _summary_payload(overview_server)
    template = dict(summary["panels"]["c4"]["contrasts"][0])
    longs = [
        (
            "CT2001-LONG-ENROLLMENT-2024",
            "A long nonproprietary active substance name",
            "Anti-Drug Antibodies Against The Long Target",
            12.0,
        ),
        (
            "CT2002-NEGATIVE-CONTRAST",
            "Another long active substance name",
            "Anti-Target Antibodies With A Long Label",
            -8.0,
        ),
    ]
    for name, engine in (("chromium", chromium_browser), ("webkit", webkit_browser)):
        for scheme in ("light", "dark"):
            page = phone_page(playwright_instance, engine, name, scheme=scheme)
            loopback_guard.install(page.context)

            def mutate(body: dict[str, Any]) -> None:
                contrasts = []
                for trial, inn, target, difference in longs:
                    contrasts.append(
                        {
                            **template,
                            "trial_id": trial,
                            "inn": inn,
                            "ada_target": target,
                            "sc_median_pct": max(0.0, difference + 20.0),
                            "iv_median_pct": 20.0,
                            "difference_pp": difference,
                        }
                    )
                body["panels"]["c4"]["contrasts"] = contrasts
                body["panels"]["c4"]["matched_trials"] = len(contrasts)
                body["panels"]["c4"]["matched_inns"] = len(contrasts)

            page.route("**/overview/data*", lambda route: _mutated_summary(route, mutate))
            page.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
            wait_ready(page)
            page.evaluate("() => document.fonts.ready")
            context = (name, scheme)
            report = _svg_text_report(page, "#c4-difference-chart")
            _assert_svg_text_inside(report, ("long bounds", *context))
            _assert_svg_text_disjoint(report, ("long overlap", *context))
            title = [t for t in report["texts"] if t["text"] == "SC minus IV difference (pp)"]
            assert len(title) == 1, (*context, report["texts"])
            painted_text = "".join(entry["text"] for entry in report["texts"])
            for trial, inn, target, _ in longs:
                for token in (trial, inn, target):
                    assert re.sub(r"\s+", "", token) in re.sub(r"\s+", "", painted_text), (
                        *context,
                        token,
                        painted_text,
                    )
            ticks = [t for t in report["texts"] if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", t["text"])]
            assert any(tick["text"].startswith("+") for tick in ticks), (*context, ticks)
            assert any(tick["text"].startswith("-") for tick in ticks), (*context, ticks)
            for first_index, first in enumerate(ticks):
                for second in ticks[first_index + 1 :]:
                    assert (
                        first["x"] + first["width"] <= second["x"] + 0.5
                        or second["x"] + second["width"] <= first["x"] + 0.5
                    ), (*context, first, second)
            categories = json.loads(
                page.locator("#c4-difference-chart").get_attribute("data-difference-categories")
                or "[]"
            )
            assert categories == ["c4-0", "c4-1"], (*context, categories)
            zeros = [tick for tick in ticks if tick["text"] == "0"]
            assert len(zeros) == 1, (*context, ticks)
            zero_x = zeros[0]["x"] + zeros[0]["width"] / 2
            marks = _painted_marks(page, "#c4-difference-chart")
            assert len(marks) == 2, (*context, marks)
            centres = sorted(mark["cx"] for mark in marks)
            assert centres[0] < zero_x < centres[1], (*context, centres, zero_x, marks)
            assert page.evaluate(
                "() => document.documentElement.scrollWidth <= window.innerWidth + 1"
            )
            page.context.close()


def test_c5_paints_count_bars_and_median_points_against_both_axes(
    playwright_instance: Any,
    chromium_browser: Any,
    webkit_browser: Any,
    overview_server: str,
    loopback_guard: Any,
) -> None:
    """AC14/AC18/AC25: rendered bars and median points follow their axes."""
    for name, engine in (("chromium", chromium_browser), ("webkit", webkit_browser)):
        for scheme in ("light", "dark"):
            page = phone_page(playwright_instance, engine, name, scheme=scheme)
            loopback_guard.install(page.context)

            def mutate(body: dict[str, Any]) -> None:
                years = body["panels"]["c5"]["years"]
                assert len(years) >= 3
                years[0]["median_pct"] = 42.0

            page.route("**/overview/data*", lambda route: _mutated_summary(route, mutate))
            page.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
            wait_ready(page)
            page.evaluate("() => document.fonts.ready")
            context = (name, scheme)
            report = _svg_text_report(page, "#c5-chart")
            _assert_svg_text_inside(report, ("c5 mark bounds", *context))
            _assert_svg_text_disjoint(report, ("c5 mark overlap", *context))
            texts = report["texts"]
            names = {t["text"] for t in texts}
            assert "Cohort count" in names
            assert "Median ADA frequency at a timepoint (%)" in names
            marks = _painted_marks(page, "#c5-chart")
            bars = [mark for mark in marks if "Z" in mark["d"] and mark["width"] > 10]
            points = [mark for mark in marks if "A" in mark["d"]]
            assert len(bars) == 3, (*context, marks)
            assert len(points) == 1, (*context, marks)
            heights = [round(mark["height"]) for mark in bars]
            assert heights[0] > heights[1] == heights[2], (*context, heights)
            for bar in bars:
                assert bar["height"] > 0 and bar["width"] < report["box"]["width"], (*context, bar)
            tick40 = [t for t in texts if t["text"] == "40"]
            tick60 = [t for t in texts if t["text"] == "60"]
            assert len(tick40) == 1 and len(tick60) == 1, (*context, texts)
            upper = tick40[0]["y"] + tick40[0]["height"] / 2
            lower = tick60[0]["y"] + tick60[0]["height"] / 2
            assert lower < points[0]["cy"] < upper, (*context, points[0], upper, lower)
            c5_key = page.locator("#c5-series-key")
            assert c5_key.is_visible()
            assert c5_key.locator(".key-bar").is_visible()
            assert c5_key.locator(".key-dot").is_visible()
            page.context.close()


def _install_long_observation_rows(page: Any, origin: str) -> None:
    """Serve the controlled 51 rows with long late-row fields and mixed markers."""
    observations = _fifty_one_observations(origin)
    columns = observations["columns"]
    dictionaries = observations["dictionaries"]
    refs = [*FIFTY_ONE_REFS, *CONTROLLED_BASELINE_REFS]
    position = {ref: index for index, ref in enumerate(refs)}

    def set_dictionary(field: str, ref: int, text: str) -> None:
        dictionary = dictionaries[field]
        dictionary.append(text)
        columns[field][position[ref]] = len(dictionary) - 1

    set_dictionary("trial_id", 1, "CT-LONG-TRIAL-IDENTIFIER-WITH-MANY-CHARACTERS")
    set_dictionary("inn", 1, "A deliberately long nonproprietary active substance name")
    set_dictionary("ada_target", 1, "Anti-Drug Antibodies Against A Long ADA Target")
    set_dictionary("trial_id", 50, "CT-LATER-PAGE-TRIAL-WITH-A-LONG-IDENTIFIER")
    set_dictionary("ada_target", 50, "Anti-Later-Page-Target Antibodies With A Long Label")
    columns["source_rate_pct"][position[2]] = 37.5
    columns["discrepancy_pp"][position[2]] = 2.5
    columns["small"][position[4]] = True

    served = json.dumps(observations)
    page.route(
        "**/overview/observations*",
        lambda route: route.fulfill(status=200, content_type="application/json", body=served),
    )


def test_phone_observations_stack_with_readable_markers(
    playwright_instance: Any,
    chromium_browser: Any,
    webkit_browser: Any,
    overview_server: str,
    loopback_guard: Any,
) -> None:
    """AC14/AC24/AC29: stacked painted labels, long/later rows, markers, pager."""
    labels = [
        "Cohort",
        "x/n",
        "ADA frequency",
        "95% Wilson interval",
        "Source-reported ADA frequency",
        "Small cohort",
        "Source",
    ]

    def row_report(page: Any) -> list[dict[str, Any]]:
        return page.evaluate(
            """() => [...document.querySelectorAll('#observations-table tbody tr')].map(
                (tr) => {
                    const box = tr.getBoundingClientRect();
                    return {
                        ref: tr.dataset.ref,
                        top: box.top,
                        bottom: box.bottom,
                        cells: [...tr.querySelectorAll('th, td')].map((cell) => {
                            const r = cell.getBoundingClientRect();
                            const pseudo = getComputedStyle(cell, '::before');
                            // The painted range of the first real text node proves that
                            // the value is visible and whether a short token was split
                            // across lines by the stacked layout.
                            const walker = document.createTreeWalker(
                                cell, NodeFilter.SHOW_TEXT
                            );
                            let value = null;
                            while (walker.nextNode()) {
                                if (walker.currentNode.textContent.trim()) {
                                    const range = document.createRange();
                                    range.selectNodeContents(walker.currentNode);
                                    const rects = [...range.getClientRects()];
                                    if (rects.length) {
                                        value = {
                                            text: range.toString().trim(),
                                            fragments: rects.length,
                                            left: Math.min(...rects.map((q) => q.left)),
                                            right: Math.max(...rects.map((q) => q.right)),
                                            top: Math.min(...rects.map((q) => q.top)),
                                            bottom: Math.max(...rects.map((q) => q.bottom)),
                                            width: Math.max(...rects.map((q) => q.right))
                                                - Math.min(...rects.map((q) => q.left)),
                                            height: Math.max(...rects.map((q) => q.bottom))
                                                - Math.min(...rects.map((q) => q.top)),
                                        };
                                    }
                                    break;
                                }
                            }
                            return {
                                label: pseudo.content,
                                labelDisplay: pseudo.display,
                                labelVisibility: pseudo.visibility,
                                labelOpacity: pseudo.opacity,
                                labelFontSize: pseudo.fontSize,
                                labelColor: pseudo.color,
                                top: r.top, bottom: r.bottom,
                                left: r.left, right: r.right,
                                width: r.width, height: r.height,
                                scrollWidth: cell.scrollWidth,
                                clientWidth: cell.clientWidth,
                                scrollHeight: cell.scrollHeight,
                                clientHeight: cell.clientHeight,
                                text: cell.innerText.trim(),
                                value,
                            };
                        }),
                    };
                }
            )"""
        )

    def assert_rows(rows: list[dict[str, Any]], context: Any) -> None:
        for index, row in enumerate(rows):
            if index:
                assert row["top"] >= rows[index - 1]["bottom"] - 0.5, (context, row)
            for cell_index, cell in enumerate(row["cells"]):
                assert cell["label"].strip('"') == labels[cell_index], (
                    context,
                    cell_index,
                    cell,
                )
                # The generated label must actually paint above the value, not
                # merely exist in computed style: a collapsed/edge pseudo label
                # leaves the value at the top of the cell.
                assert cell["labelDisplay"] != "none", (context, cell)
                assert cell["labelVisibility"] != "hidden", (context, cell)
                assert float(cell["labelOpacity"] or 0) > 0, (context, cell)
                assert re.fullmatch(r"[\d.]+px", cell["labelFontSize"] or ""), (context, cell)
                assert cell["labelColor"] not in ("", "transparent", "rgba(0, 0, 0, 0)"), (
                    context,
                    cell,
                )
                value = cell["value"]
                assert value is not None and value["width"] > 0 and value["height"] > 0, (
                    context,
                    cell_index,
                    cell,
                )
                assert value["top"] - cell["top"] >= 6, (context, cell_index, cell, value)
                assert value["bottom"] <= cell["bottom"] + 0.5, (context, cell_index, cell, value)
                assert cell["width"] > 0 and cell["height"] > 0, (context, cell)
                assert cell["left"] >= row["cells"][0]["left"] - 0.5, (context, cell)
                assert cell["right"] <= row["cells"][0]["right"] + 0.5, (context, cell)
                assert cell["scrollWidth"] <= cell["clientWidth"] + 1, (context, cell)
                assert cell["scrollHeight"] <= cell["clientHeight"] + 1, (context, cell)
            # Every field keeps its own band: stacked rows must never let one
            # cell's text overlap the next field's label or value.
            for first_index, first in enumerate(row["cells"]):
                for second in row["cells"][first_index + 1 :]:
                    separated = (
                        first["bottom"] <= second["top"] + 0.5
                        or second["bottom"] <= first["top"] + 0.5
                        or first["right"] <= second["left"] + 0.5
                        or second["right"] <= first["left"] + 0.5
                    )
                    assert separated, (context, first, second)
            count_cell = row["cells"][1]
            assert re.fullmatch(r"\d+/\d+", count_cell["text"]), (context, count_cell)
            rate_cell = row["cells"][2]
            assert re.fullmatch(r"\d+\.\d{2}%", rate_cell["text"]), (context, rate_cell)
            # A short x/n or percentage token must stay on one painted line;
            # a split token means the phone user sees a broken count or rate.
            for cell_index in (1, 2):
                value = row["cells"][cell_index]["value"]
                assert value is not None and value["fragments"] == 1, (
                    context,
                    cell_index,
                    value,
                )
                assert value["text"] == row["cells"][cell_index]["text"], (
                    context,
                    cell_index,
                    value,
                )
            assert count_cell["top"] != rate_cell["top"], (context, row)

    for name, engine in (("chromium", chromium_browser), ("webkit", webkit_browser)):
        for scheme in ("light", "dark"):
            page = phone_page(playwright_instance, engine, name, scheme=scheme)
            loopback_guard.install(page.context)
            page.context.route(
                "https://example.test/**",
                lambda route: route.fulfill(
                    status=200, content_type="text/html", body="<title>Source</title>"
                ),
            )
            _install_fifty_one_routes(page, overview_server)
            _install_long_observation_rows(page, overview_server)
            page.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
            wait_ready(page)
            wait_details(page)
            context = (name, scheme)
            assert page.viewport_size == PHONE_VIEWPORT, context
            assert page.locator("#observations-table").count() == 1
            assert page.evaluate(
                """() => {
                    let node = document.querySelector('#observations-table');
                    while (node) {
                        if (node.scrollWidth > node.clientWidth + 1
                            && getComputedStyle(node).overflowX !== 'visible') return false;
                        node = node.parentElement;
                    }
                    return document.documentElement.scrollWidth <= window.innerWidth + 1;
                }"""
            ), context
            headers = page.locator("#observations-table thead th")
            assert headers.count() == 7, context
            for index, header in enumerate(headers.all()):
                assert header.get_attribute("scope") == "col"
                assert header.inner_text().strip() == labels[index]

            page1 = row_report(page)
            assert len(page1) == 25, context
            assert [row["ref"] for row in page1] == [str(ref) for ref in FIFTY_ONE_REFS[:25]]
            assert_rows(page1, context)
            first = {int(row["ref"]): row for row in page1}
            assert "37.50%" in first[2]["cells"][4]["text"], context
            assert "No flagged comparison" in first[3]["cells"][4]["text"], context
            assert "Small cohort (n < 10)" in first[4]["cells"][5]["text"], context
            assert "Not a small cohort" in first[5]["cells"][5]["text"], context
            long_first = first[1]["cells"][0]["text"]
            for token in (
                "CT-LONG-TRIAL-IDENTIFIER-WITH-MANY-CHARACTERS",
                "Anti-Drug Antibodies Against A Long ADA Target",
            ):
                assert token in long_first, (context, token, long_first)
            assert first[1]["cells"][0]["height"] > 18, (context, first[1])

            pager = page.locator("#observations-next")
            if name == "chromium":
                pager.tap()
            else:
                pager.focus()
                page.keyboard.press("Enter")
            page.wait_for_function(
                "() => document.querySelector('#observations-page-status')"
                ".textContent.includes('Page 2')"
            )
            assert page.evaluate(
                "() => document.activeElement?.id === 'observations-page-status'"
            ), context
            page2 = row_report(page)
            assert page2[0]["ref"] == "26" and page2[-1]["ref"] == "50", (context, page2)
            assert_rows(page2, context)
            late = page2[-1]
            for token in (
                "CT-LATER-PAGE-TRIAL-WITH-A-LONG-IDENTIFIER",
                "Anti-Later-Page-Target Antibodies With A Long Label",
            ):
                assert token in late["cells"][0]["text"], (context, token, late)
            assert late["cells"][0]["height"] > 18, (context, late)

            link = page.locator("#observations-table tbody tr td:last-child a").last
            link.scroll_into_view_if_needed()
            assert link.get_attribute("href") == _controlled_href(50), context
            assert link.get_attribute("target") == "_blank"
            assert link.get_attribute("rel") == "noopener noreferrer"
            with page.context.expect_page() as popup_info:
                if name == "chromium":
                    link.tap()
                else:
                    link.focus()
                    page.keyboard.press("Enter")
            popup = popup_info.value
            popup.wait_for_load_state()
            assert popup.url == _controlled_href(50), (context, popup.url)
            popup.close()
            assert loopback_guard.blocked == [], (context, loopback_guard.blocked)
            page.context.close()

    # Desktop keeps the semantic table and does not clip a long later row.
    page = open_page(chromium_browser)
    loopback_guard.install(page.context)
    _install_fifty_one_routes(page, overview_server)
    _install_long_observation_rows(page, overview_server)
    page.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
    wait_ready(page)
    wait_details(page)
    headers = page.locator("#observations-table thead th")
    assert headers.count() == 7
    assert page.locator("#observations-table tbody tr").count() == 25
    assert page.evaluate(
        """() => {
            const table = document.querySelector('#observations-table');
            const box = table.getBoundingClientRect();
            return box.x >= -0.5 && box.right <= window.innerWidth + 0.5
                && document.documentElement.scrollWidth <= window.innerWidth + 1;
        }"""
    )
    page.context.close()


def test_observation_header_exemption_covers_only_the_clipped_phone_head(
    playwright_instance: Any,
    chromium_browser: Any,
    overview_server: str,
    loopback_guard: Any,
) -> None:
    """AC14/A2: only the genuinely clipped stacked head escapes the overflow gate.

    The inherited layout probe used to exempt every descendant of the
    observation header unconditionally. The exemption is now conditional on
    the head actually being visually clipped, so the same overflowing node is
    ignored while the phone head is hidden and flagged as soon as the head is
    exposed; desktop headers are never exempt.
    """
    probe_js = """() => {
        const cell = document.querySelector('#observations-table thead th:last-child');
        const probe = document.createElement('div');
        probe.id = 'overflow-probe';
        probe.style.width = '2000px';
        probe.style.height = '12px';
        cell.appendChild(probe);
    }"""

    desktop = open_page(chromium_browser)
    loopback_guard.install(desktop.context)
    desktop.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
    wait_ready(desktop)
    wait_details(desktop)
    desktop.evaluate(probe_js)
    report = layout_offenders(desktop)
    assert any("overflow-probe" in name for name in report["offenders"]), report
    desktop.context.close()

    page = phone_page(playwright_instance, chromium_browser, "chromium")
    loopback_guard.install(page.context)
    page.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
    wait_ready(page)
    wait_details(page)
    head = page.evaluate(
        """() => {
            const node = document.querySelector('#observations-table thead');
            const style = getComputedStyle(node);
            const box = node.getBoundingClientRect();
            return {
                position: style.position,
                clip: style.clip,
                overflow: style.overflow,
                width: box.width,
                height: box.height,
            };
        }"""
    )
    assert head["position"] == "absolute", head
    assert head["clip"] != "auto", head
    assert head["width"] <= 1.5 and head["height"] <= 1.5, head
    page.evaluate(probe_js)
    report = layout_offenders(page)
    assert not any("overflow-probe" in name for name in report["offenders"]), report

    # A later style change that exposes the phone head must put its subtree
    # back under the inherited geometry check.
    page.add_style_tag(
        content="""
        #observations-table thead {
            position: static !important;
            width: auto !important;
            height: auto !important;
            margin: 0 !important;
            padding: 0 !important;
            overflow: visible !important;
            clip: auto !important;
            white-space: normal !important;
        }
        """
    )
    exposed = page.evaluate(
        """() => {
            const node = document.querySelector('#observations-table thead');
            const style = getComputedStyle(node);
            const box = node.getBoundingClientRect();
            return {
                position: style.position,
                clip: style.clip,
                overflow: style.overflow,
                width: box.width,
                height: box.height,
            };
        }"""
    )
    assert exposed["position"] == "static", exposed
    assert exposed["clip"] == "auto", exposed
    report = layout_offenders(page)
    assert any("overflow-probe" in name for name in report["offenders"]), report
    assert loopback_guard.blocked == []
    page.context.close()


def test_phone_section_row_cue_appears_and_clears_at_the_end(
    playwright_instance: Any,
    chromium_browser: Any,
    webkit_browser: Any,
    overview_server: str,
    loopback_guard: Any,
) -> None:
    """AC26/AC29: a visible affordance names offscreen sections and retreats."""
    for name, engine in (("chromium", chromium_browser), ("webkit", webkit_browser)):
        for scheme in ("light", "dark"):
            page = phone_page(playwright_instance, engine, name, scheme=scheme)
            loopback_guard.install(page.context)
            requests: list[str] = []
            page.on("request", lambda request, sink=requests: sink.append(request.url))
            page.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
            wait_ready(page)
            context = (name, scheme)
            history_before = page.evaluate("() => history.length")
            data_requests_before = len([url for url in requests if "/overview/data" in url])
            metrics = page.evaluate(
                """() => {
                    const n = document.getElementById('overview-sections');
                    return {scrollWidth: n.scrollWidth, clientWidth: n.clientWidth,
                            overflowing: n.dataset.overflowing};
                }"""
            )
            assert metrics["scrollWidth"] > metrics["clientWidth"], (context, metrics)
            assert metrics["overflowing"] == "true", (context, metrics)
            cue = page.locator("#section-scroll-cue")
            assert cue.is_visible(), context
            assert cue.get_attribute("aria-hidden") == "true"
            assert page.locator("#overview-sections a[aria-current]").count() == 0
            assert page.locator("#overview-sections a[aria-selected]").count() == 0
            nav_box = page.locator("#overview-sections").bounding_box()
            cue_box = cue.bounding_box()
            assert nav_box is not None and cue_box is not None
            assert nav_box["x"] + nav_box["width"] <= PHONE_VIEWPORT["width"] + 0.5
            assert cue_box["x"] >= nav_box["x"] + nav_box["width"] - 0.5, (
                context,
                cue_box,
                nav_box,
            )

            def focus_report(current: Any = page) -> dict[str, Any]:
                return current.evaluate(
                    """() => {
                        const nav = document.querySelector('#overview-sections');
                        const link = document.activeElement;
                        const rect = link.getBoundingClientRect();
                        const row = nav.getBoundingClientRect();
                        const style = getComputedStyle(link);
                        const outline = parseFloat(style.outlineWidth) || 0;
                        const offset = parseFloat(style.outlineOffset) || 0;
                        const centre = document.elementFromPoint(
                            rect.left + rect.width / 2, rect.top + rect.height / 2);
                        return {
                            id: link.getAttribute('href'),
                            inside: rect.left - outline - offset >= row.left - 0.5
                                && rect.right + outline + offset <= row.right + 0.5,
                            painted: centre === link || link.contains(centre),
                            left: rect.left, right: rect.right,
                        };
                    }"""
                )

            page.locator("#overview-sections a[href='#panel-c3']").focus()
            page.keyboard.press("Tab")
            report = focus_report()
            assert report["id"] == "#panel-c4", (context, report)
            assert report["inside"] and report["painted"], (context, report)

            # Cue stays visible while intermediate links take focus and never
            # covers them, their focus outline or their touch target.
            for section in ("#panel-c4", "#panel-c5", "#panel-c6"):
                page.locator(f"#overview-sections a[href='{section}']").focus()
                report = focus_report()
                assert report["inside"] and report["painted"], (context, report)
                cue_box = cue.bounding_box()
                assert cue_box is not None
                assert cue_box["x"] >= report["right"] - 0.5, (context, cue_box, report)

            link = page.locator("#overview-sections a[href='#panel-c7']")
            link.focus()
            assert focus_report()["inside"], context
            page.keyboard.press("Enter")
            page.wait_for_function("() => document.activeElement.id === 'panel-c7-title'")
            assert page.evaluate("() => location.hash") == "#panel-c7"
            assert page.evaluate("() => history.length") == history_before + 1
            assert page.locator("#overview-sections a[aria-current]").count() == 0
            # Touch reaches another offscreen section and lands on its heading.
            if name == "chromium":
                page.locator("#overview-sections a[href='#panel-c5']").tap()
                page.wait_for_function("() => document.activeElement.id === 'panel-c5-title'")
                assert page.evaluate("() => location.hash") == "#panel-c5"
                assert page.evaluate("() => history.length") == history_before + 2
            assert page.evaluate(
                "() => document.documentElement.scrollWidth <= window.innerWidth + 1"
            ), context
            assert (
                len([url for url in requests if "/overview/data" in url]) == data_requests_before
            ), (
                context,
                requests,
            )

            # Scrolling the row to its end removes the affordance and keeps
            # every link reachable, without touching the page position.
            scroll_y = page.evaluate("() => window.scrollY")
            page.evaluate(
                """() => {
                    const n = document.getElementById('overview-sections');
                    n.scrollLeft = n.scrollWidth;
                    n.dispatchEvent(new Event('scroll'));
                }"""
            )
            page.wait_for_function(
                "() => document.querySelector('#overview-sections').dataset.overflowing === 'false'"
            )
            assert not cue.is_visible(), (context, "the cue must retreat at the scroll end")
            assert page.evaluate("() => window.scrollY") == scroll_y, context
            for section in ("#panel-c1", "#panel-c7"):
                page.locator(f"#overview-sections a[href='{section}']").focus()
                assert focus_report()["inside"], (context, section)
            last = page.locator("#overview-sections a").last
            last.focus()
            page.keyboard.press("Enter")
            page.wait_for_function("() => document.activeElement.id === 'panel-c7-title'")
            assert loopback_guard.blocked == [], (context, loopback_guard.blocked)
            page.context.close()


def test_overview_external_links_paint_a_local_new_tab_cue(
    chromium_browser: Any, overview_server: str, loopback_guard: Any
) -> None:
    """AC19: visible decorative icon, hidden wording, computed accessible name."""
    page = open_page(chromium_browser)
    loopback_guard.install(page.context)
    page.goto(f"{overview_server}/overview?baseline=1", wait_until="load")
    wait_details(page)
    anchors = page.locator("#panel-c4 a[target='_blank']")
    assert anchors.count() >= 1
    for index in range(anchors.count()):
        anchor = anchors.nth(index)
        assert anchor.get_attribute("target") == "_blank", index
        assert anchor.get_attribute("rel") == "noopener noreferrer", index
        href = anchor.get_attribute("href")
        assert href is not None and urlsplit(href).scheme in ("http", "https"), index
        icon = anchor.locator("svg.new-tab-icon")
        assert icon.count() == 1, index
        assert icon.is_visible(), index
        assert icon.get_attribute("aria-hidden") == "true", index
        assert icon.get_attribute("focusable") == "false", index
        hint = anchor.locator("span.visually-hidden")
        assert hint.count() == 1, index
        box = hint.bounding_box()
        assert box is not None and box["width"] <= 1 and box["height"] <= 1, (index, box)
        assert "opens in a new tab" in hint.inner_text()
        visible = " ".join(anchor.inner_text().split())
        assert visible.endswith("(opens in a new tab)"), (index, visible)
        assert visible != "(opens in a new tab)", index
        assert anchor.evaluate("(node) => node.contains(node.querySelector('svg'))")
        snapshot = anchor.aria_snapshot()
        assert "opens in a new tab" in snapshot, (index, snapshot)
        assert visible.removesuffix("(opens in a new tab)").strip() in snapshot, (
            index,
            snapshot,
        )
    named = page.get_by_role("link", name=re.compile(r"\(opens in a new tab\)$"))
    assert named.count() >= 1
    assert loopback_guard.blocked == []
    page.context.close()


# ---------------------------------------------------------------------------
# Spec 005 slice 3: canonical INN evidence links and the shared C4 label
# ---------------------------------------------------------------------------


def test_c4_inn_evidence_links_and_all_arms_small_label(
    chromium_browser: Any,
    overview_server: str,
    tmp_path: Path,
) -> None:
    """C4 links each known INN from the server map and marks all-small groups."""
    directory = tmp_path / "c4-links"
    directory.mkdir()
    rows = [
        _clinical(
            **{
                "Trial ID": "CT3001",
                "IDC Row identifier": "CT3001_A1_001",
                "Number of Patients analyzed for ADA": "9",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "11.1",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT3001",
                "IDC Row identifier": "CT3001_A2_001",
                "Therapeutic Route of Administration": "Intravenous",
                "Number of Patients analyzed for ADA": "8",
                "Number of ADA+ patients": "2",
                "Frequency of ADA+ patients": "25",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT3002",
                "IDC Row identifier": "CT3002_A1_001",
                "Number of Patients analyzed for ADA": "20",
                "Number of ADA+ patients": "10",
                "Frequency of ADA+ patients": "50",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT3002",
                "IDC Row identifier": "CT3002_A2_001",
                "Therapeutic Route of Administration": "Intravenous",
                "Number of Patients analyzed for ADA": "9",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "11.1",
            }
        ),
    ]
    with _scoped_dataset(directory, rows):
        page = open_page(chromium_browser)
        page.set_viewport_size(PHONE_VIEWPORT)
        collected = collectors(page)
        page.goto(f"{overview_server}/overview", wait_until="load")
        wait_ready(page)
        open_chart_data(page, "c4-contrasts-data")
        page.wait_for_selector("#c4-contrasts-table")

        links = page.locator("#c4-contrasts-table a.inn-evidence-link")
        assert links.count() == 2
        assert [text.strip() for text in links.all_inner_texts()] == ["Alpha", "Alpha"]
        for index in range(links.count()):
            assert links.nth(index).get_attribute("href") == "/therapeutics/alpha"
            assert links.nth(index).get_attribute("aria-label") == "Alpha — therapeutic evidence"

        notes = [
            text.strip()
            for text in page.locator("#c4-contrasts-table .c4-group-note").all_inner_texts()
        ]
        assert notes == [
            "Small cohorts (all arms n < 10)",
            "Not all arms below 10 patients",
        ]
        label = page.locator("#c4-contrasts-table .small-group-label")
        assert label.count() == 1
        assert label.inner_text().strip() == "Small cohorts (all arms n < 10)"

        # The embedded link map adds no request: the only overview traffic is
        # the existing summary and observation stages.
        therapeutics_requests = [url for url in collected["requests"] if "/therapeutics" in url]
        assert therapeutics_requests == []

        with page.expect_navigation(wait_until="load"):
            links.first.click()
        assert page.url.endswith("/therapeutics/alpha")


# ---------------------------------------------------------------------------
# Failed-summary cohort fallback activation
# ---------------------------------------------------------------------------


def test_failed_summary_cohort_fallback_really_reaches_the_cohorts_surface(
    chromium_browser: Any, overview_server: str, loopback_guard: Any
) -> None:
    """AC3: activating the failed-summary fallback navigates straight to /cohorts.

    The earlier failed-summary regression only reads the fallback ``href``.
    This test treats the reader's activation as the contract: with JavaScript
    enabled and the summary failing, a real click on ``#unavailable-cohort-link``
    must produce exactly one main-frame navigation, straight to the same-origin
    ``/cohorts`` surface with no redirect and a rendered cohort table, while
    every request stays on the exact loopback origin from the first navigation
    onward.
    """
    expected_url = f"{overview_server}/cohorts"
    page = open_page(chromium_browser)
    page.route("**/overview/data*", lambda route: route.abort("failed"))
    loopback_guard.install(page.context)

    main_frames: list[str] = []
    page.on(
        "framenavigated",
        lambda frame: main_frames.append(frame.url) if frame is page.main_frame else None,
    )
    seen: list[tuple[str, str]] = []
    page.on("request", lambda request: seen.append((request.url, request.resource_type)))

    page.goto(f"{overview_server}/overview", wait_until="load")
    page.wait_for_selector("#overview-unavailable")
    link = page.locator("#unavailable-cohort-link")
    assert link.is_visible()
    assert link.get_attribute("href") == "/cohorts"

    # Nothing before the reader's activation has left the exact local origin.
    assert external_requests([url for url, _kind in seen], overview_server) == []
    assert loopback_guard.blocked == []
    assert set(main_frames) == {f"{overview_server}/overview"}
    start = len(seen)
    settled_frames = len(main_frames)

    with page.expect_navigation(wait_until="load") as navigation:
        link.click()
    response = navigation.value

    # The first main-frame navigation is the fallback itself: no redirect, no
    # intermediate document and no other path.
    assert response is not None
    assert response.status == 200
    assert response.request.redirected_from is None
    assert response.url == expected_url
    assert page.url == expected_url
    assert urlsplit(page.url).path == "/cohorts"
    assert urlsplit(page.url).query == ""
    assert urlsplit(page.url).fragment == ""
    assert main_frames[settled_frames:] == [expected_url]
    assert [url for url, kind in seen[start:] if kind == "document"] == [expected_url]
    assert external_requests([url for url, _kind in seen], overview_server) == []
    assert loopback_guard.blocked == []

    # The landing really renders the cohort table, not a shell or an error.
    page.wait_for_selector("#cohorts")
    assert page.locator("#cohorts").is_visible()
    assert (
        page.locator('#primary-navigation a[aria-current="page"]').inner_text().strip() == "Cohorts"
    )
    assert re.fullmatch(r"\d+ results", page.locator("#total").inner_text().strip())
    assert page.locator("#cohorts tbody tr").count() >= 1
    assert page.locator("#cohorts thead th").count() == 11
    page.context.close()


# ---------------------------------------------------------------------------
# Spec 006 R4 / AC6: sparse C5 year copy and the single state indicator
# ---------------------------------------------------------------------------

#: The controlled sparse-year scenario: ten, nine and ten eligible cohorts on
#: consecutive known years plus a separate unknown-year record. Every cohort is
#: a real observation reference appended below to the versioned observation
#: snapshot, so the year disclosures render actual detail rows and the counts,
#: medians and references agree with each other.
SPARSE_C5_STARTS = {
    "2001": 9001,
    "2002": 9011,
    "2003": 9020,
    "~missing": 9030,
}
SPARSE_C5_COUNTS = {"2001": 10, "2002": 9, "2003": 10, "~missing": 3}

#: Observation columns the synthetic scenario rows must fill, mirroring the
#: wire contract of `/overview/observations`.
_C5_OBSERVATION_TEXT_COLUMNS = (
    "trial_id",
    "arm_id",
    "ada_target",
    "inn",
    "source_type",
    "source_identifier",
    "source_href",
    "exposure",
)
_C5_OBSERVATION_NUMERIC_COLUMNS = (
    "source_index",
    "x",
    "n",
    "rate_pct",
    "wilson_lo_pct",
    "wilson_hi_pct",
    "source_rate_pct",
    "discrepancy_pp",
    "small",
)
_C5_NULLABLE_TEXT = {"inn", "source_type", "source_identifier", "source_href"}


def _wilson_interval(x: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Return the 95% Wilson score interval in percent for x of n."""
    p = x / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return round(max(0.0, centre - half) * 100, 2), round(min(1.0, centre + half) * 100, 2)


def _synthetic_c5_observation(ref: int) -> dict[str, Any]:
    """Build one deterministic, count-consistent observation for a scenario ref."""
    n = 20
    x = ((ref * 7) % 20) + 1
    lo, hi = _wilson_interval(x, n)
    return {
        "source_index": ref,
        "x": x,
        "n": n,
        "rate_pct": round(x / n * 100, 2),
        "wilson_lo_pct": lo,
        "wilson_hi_pct": hi,
        "source_rate_pct": None,
        "discrepancy_pp": None,
        "small": n < 10,
        "trial_id": f"CT{ref}",
        "arm_id": "A1",
        "ada_target": "Anti-Alpha Antibodies",
        "inn": "Alpha",
        "source_type": "Journal Article",
        "source_identifier": f"10.9000/c5.{ref}",
        "source_href": None,
        "exposure": "exposed",
    }


def _sparse_c5_years() -> list[dict[str, Any]]:
    """Return the scenario years whose medians follow their own references."""
    years: list[dict[str, Any]] = []
    for label, count in SPARSE_C5_COUNTS.items():
        start = SPARSE_C5_STARTS[label]
        refs = list(range(start, start + count))
        median: float | None = None
        if label != "~missing" and count >= 10:
            median = round(
                statistics.median(_synthetic_c5_observation(ref)["rate_pct"] for ref in refs),
                2,
            )
        years.append({"year": label, "cohorts": count, "median_pct": median, "observations": refs})
    return years


def _append_c5_observations(payload: dict[str, Any]) -> None:
    """Append the scenario's real observation rows to a served snapshot.

    The rows keep the wire contract: dictionaries stay coherent, the nullable
    text columns keep `None` as a null cell, and `source_index` stays strictly
    ascending after the pinned fixture's own rows.
    """
    for year in _sparse_c5_years():
        for ref in year["observations"]:
            row = _synthetic_c5_observation(ref)
            for name in _C5_OBSERVATION_TEXT_COLUMNS:
                column = payload["columns"][name]
                value = row[name]
                if value is None:
                    assert name in _C5_NULLABLE_TEXT, name
                    column.append(None)
                    continue
                dictionary = payload["dictionaries"][name]
                if value not in dictionary:
                    dictionary.append(value)
                column.append(dictionary.index(value))
            for name in _C5_OBSERVATION_NUMERIC_COLUMNS:
                payload["columns"][name].append(row[name])
            payload["rows"] += 1


def _sparse_c5_routes(page: Any, years: Sequence[dict[str, Any]] | None = None) -> None:
    """Serve the controlled scenario from the real payloads of this app.

    The summary override keeps the year rows internally consistent (cohorts
    equal the number of references, the sparse known year has no median, the
    unknown record stays separate) and follows an activated `year` filter so
    the result of the filter is observable. The observation snapshot keeps every
    pinned fixture row and adds the scenario's references as real detail rows.
    """
    scenario = list(_sparse_c5_years() if years is None else years)
    scenario_refs = {ref for year in _sparse_c5_years() for ref in year["observations"]}
    requested_refs = {ref for year in scenario for ref in year["observations"]}
    assert requested_refs <= scenario_refs, requested_refs - scenario_refs

    def data_handler(route: Any) -> None:
        body = route.fetch().json()
        query = parse_qs(urlsplit(route.request.url).query)
        selected = (query.get("year") or [""])[0]
        shown = scenario
        if selected:
            shown = [year for year in scenario if year["year"] == selected]
        body["panels"]["c5"]["years"] = [dict(year) for year in shown]
        # Keep the scope tiles consistent with the scenario that is on screen.
        body["panels"]["c1"]["cohorts"] = sum(year["cohorts"] for year in shown)
        body["panels"]["c1"]["inns"] = 1
        body["panels"]["c1"]["trials"] = sum(year["cohorts"] for year in shown)
        body["panels"]["c1"]["patients_analyzed"] = sum(
            _synthetic_c5_observation(ref)["n"] for year in shown for ref in year["observations"]
        )
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    def observations_handler(route: Any) -> None:
        body = route.fetch().json()
        _append_c5_observations(body)
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    page.route("**/overview/data*", data_handler)
    page.route("**/overview/observations*", observations_handler)


def _wait_c5_scenario_ready(page: Any) -> None:
    """Wait until the summary and its C5 segment pass have rendered."""
    page.wait_for_selector("#overview-content", state="attached")
    page.wait_for_selector("#c5-chart svg path", state="attached")
    # `renderC5Segments` writes the overlay width in the same pass that sets
    # `data-segments`, so a non-zero width proves the segment pass has run.
    page.wait_for_function(
        "() => Number(document.querySelector('svg.chart-overlay')?.getAttribute('width') ?? 0) > 0"
    )


def _open_sparse_c5(
    page: Any, overview_server: str, years: Sequence[dict[str, Any]] | None = None
) -> None:
    _sparse_c5_routes(page, years)
    page.goto(f"{overview_server}/overview", wait_until="load")
    _wait_c5_scenario_ready(page)


def _activate(page: Any, selector: str, *, touch: bool) -> None:
    """Activate one control with trusted input appropriate to the profile."""
    if touch:
        touch_edge_activate(page, selector)
    else:
        page.locator(selector).first.click()


def _open_c5_table(page: Any, *, touch: bool) -> None:
    """Open the outer C5 data disclosure through real user input."""
    if page.evaluate("() => document.querySelector('#c5-data')?.open === true"):
        page.wait_for_selector("#c5-table")
        return
    _activate(page, "#c5-data > summary", touch=touch)
    page.wait_for_selector("#c5-table")


def _year_details_selector(year: str) -> str:
    return f".c5-year-details[data-year={json.dumps(year)}]"


def _open_year_details(page: Any, year: str, *, touch: bool) -> Any:
    """Open one year disclosure and wait for its real detail rows."""
    details = page.locator(_year_details_selector(year))
    details.wait_for(state="attached")
    if details.get_attribute("open") is None:
        _activate(page, f"{_year_details_selector(year)} > summary", touch=touch)
    details.locator(":scope > .detail-scope-status [role='status']").wait_for(state="visible")
    details.locator(".c5-rate-values li").first.wait_for(state="visible")
    return details


def _c5_indicator_evidence(page: Any) -> dict[str, Any]:
    """Return every state cue the outer C5 summary would paint, and measure it.

    The custom `::before` arrow, any `::after` content and a native disclosure
    marker all count. A native marker only exists while the summary keeps a
    disclosure list style and its marker pseudo-element is displayed. Beyond
    the computed content, the report carries the properties a visibly painted
    in-flow cue must have (display, visibility, opacity, colour alpha, font
    size, clip-path) and the measured label box, so a cue that is hidden,
    clipped, transparent, zero-size or placed after the label is detectable.
    """
    return page.evaluate(
        """() => {
            const details = document.querySelector('#c5-data');
            const summary = details.querySelector(':scope > summary');
            const visible = (content) => Boolean(content)
                && content !== 'none' && content !== 'normal' && content !== '""';
            const before = getComputedStyle(summary, '::before');
            const after = getComputedStyle(summary, '::after');
            const style = getComputedStyle(summary);
            const marker = getComputedStyle(summary, '::-webkit-details-marker');
            const indicators = [];
            if (before.display !== 'none' && visible(before.content)) indicators.push('before');
            if (after.display !== 'none' && visible(after.content)) indicators.push('after');
            const disclosure = style.listStyleType === 'disclosure-closed'
                || style.listStyleType === 'disclosure-open';
            // Chromium does not expose `::-webkit-details-marker`; it echoes the
            // element's own display. Only a differing marker style proves a
            // native marker would be painted (WebKit, and Chromium's ::marker
            // path while the summary is still a list item).
            const markerDiffers = marker.display !== style.display;
            if (disclosure && (style.display === 'list-item' || markerDiffers)) {
                indicators.push('native');
            }
            const labelBox = () => {
                const walker = document.createTreeWalker(summary, NodeFilter.SHOW_TEXT);
                for (let node = walker.nextNode(); node; node = walker.nextNode()) {
                    if ((node.textContent || '').trim().length === 0) continue;
                    const range = document.createRange();
                    range.selectNodeContents(node);
                    const box = range.getBoundingClientRect();
                    if (box.width > 0 && box.height > 0) {
                        return {
                            left: box.left,
                            top: box.top,
                            right: box.right,
                            bottom: box.bottom,
                        };
                    }
                }
                return null;
            };
            const rect = summary.getBoundingClientRect();
            const paddingLeft = parseFloat(style.paddingLeft) || 0;
            const borderLeft = parseFloat(style.borderLeftWidth) || 0;
            const label = labelBox();
            return {
                open: details.open,
                indicators,
                beforeContent: before.content,
                beforeDisplay: before.display,
                beforeVisibility: before.visibility,
                beforeOpacity: Number(before.opacity),
                beforeColor: before.color,
                beforeFontSize: parseFloat(before.fontSize) || 0,
                beforeClipPath: before.clipPath,
                beforeOrder: before.order,
                beforeTransform: before.transform,
                beforeWidth: before.width,
                afterContent: after.content,
                listStyleType: style.listStyleType,
                markerDisplay: marker.display,
                ownerDisplay: style.display,
                opacity: Number(style.opacity),
                name: summary.textContent.trim(),
                ariaLabel: summary.getAttribute('aria-label'),
                focused: document.activeElement === summary,
                focusVisible: summary.matches(':focus-visible'),
                outlineStyle: style.outlineStyle,
                contentLeft: rect.left + borderLeft + paddingLeft,
                labelLeft: label === null ? null : label.left,
                labelBox: label,
                summaryBox: {
                    left: rect.left,
                    top: rect.top,
                    right: rect.right,
                    bottom: rect.bottom,
                },
                scrollX: window.scrollX,
                scrollY: window.scrollY,
                innerWidth: window.innerWidth,
                innerHeight: window.innerHeight,
                devicePixelRatio: window.devicePixelRatio,
                visualScale: window.visualViewport ? window.visualViewport.scale : 1,
                width: rect.width,
                height: rect.height,
            };
        }"""
    )


def _css_alpha(color: str) -> float:
    """Return the alpha channel of a computed `rgb()`/`rgba()` colour."""
    match = re.fullmatch(r"rgba?\(([^)]*)\)", color.strip())
    if match is None:
        return 0.0
    parts = [part.strip() for part in match.group(1).split(",")]
    if len(parts) < 4:
        return 1.0 if len(parts) == 3 else 0.0
    alpha = parts[3]
    if alpha.endswith("%"):
        return float(alpha[:-1]) / 100
    return float(alpha)


def _c5_transform_matrix(value: str) -> list[float] | None:
    """Return the six components of a computed `matrix()` transform, if any."""
    match = re.fullmatch(r"matrix\(([^)]*)\)", value.strip())
    if match is None:
        return None
    try:
        return [float(part) for part in match.group(1).split(",")]
    except ValueError:
        return None


def _c5_mutation_holds(evidence: dict[str, Any], effect: str) -> bool:
    """Return whether one injected paint/position mutation really took effect.

    The negative controls are only evidence of the oracle when the injected
    style actually reached the live pseudo element; otherwise a rejected
    control could be a no-op stylesheet.
    """
    matrix = _c5_transform_matrix(evidence["beforeTransform"])
    if effect == "scaled to nothing":
        return (
            matrix is not None and len(matrix) == 6 and max(abs(matrix[0]), abs(matrix[3])) <= 0.01
        )
    if effect == "translated above the summary":
        return matrix is not None and len(matrix) == 6 and matrix[5] <= -1000
    if effect == "collapsed to zero width":
        return float(evidence["beforeWidth"].removesuffix("px") or 0) == 0
    if effect == "translated right of the label":
        return matrix is not None and len(matrix) == 6 and matrix[4] >= 399
    raise AssertionError(f"unknown mutation effect {effect!r}")


#: Channel difference above which two captured pixels count as different paint.
C5_PAINT_DELTA = 24
#: Device pixels the cue must paint inside the band before its label.
C5_PAINT_MIN_PIXELS = 4
#: CSS px of room a cue needs between the summary content edge and its label.
C5_PAINT_MIN_BAND = 2.0


def _c5_painted_pixels(
    page: Any,
    painted: bytes,
    unpainted: bytes,
    viewport_width: float,
    regions: Sequence[dict[str, float]],
) -> dict[str, Any]:
    """Count changed pixels per region of two screenshots, in CSS coordinates.

    The screenshots are decoded in the page against an offscreen canvas, so the
    comparison needs no image library. Each region is a box in viewport CSS
    pixels; the returned count and the bounding box of the changed pixels are
    expressed in the same coordinate space as the measured label, so paint can
    be located relative to the label without assuming where it was drawn.
    """

    def data_url(blob: bytes) -> str:
        return "data:image/png;base64," + base64.b64encode(blob).decode("ascii")

    return page.evaluate(
        """async (payload) => {
            const load = (src) => new Promise((resolve, reject) => {
                const image = new Image();
                image.onload = () => resolve(image);
                image.onerror = () => reject(
                    new Error('the C5 paint probe could not decode a capture')
                );
                image.src = src;
            });
            const [painted, unpainted] = await Promise.all([
                load(payload.painted),
                load(payload.unpainted),
            ]);
            if (painted.width !== unpainted.width || painted.height !== unpainted.height) {
                return {error: 'the two captures differ in size'};
            }
            const canvas = document.createElement('canvas');
            canvas.width = painted.width;
            canvas.height = painted.height;
            const context = canvas.getContext('2d', {willReadFrequently: true});
            context.drawImage(painted, 0, 0);
            const first = context.getImageData(0, 0, canvas.width, canvas.height);
            context.clearRect(0, 0, canvas.width, canvas.height);
            context.drawImage(unpainted, 0, 0);
            const second = context.getImageData(0, 0, canvas.width, canvas.height);
            const scale = painted.width / payload.width;
            const regions = payload.regions.map((region) => {
                const left = Math.max(0, Math.floor(region.left * scale));
                const top = Math.max(0, Math.floor(region.top * scale));
                const right = Math.min(canvas.width, Math.ceil(region.right * scale));
                const bottom = Math.min(canvas.height, Math.ceil(region.bottom * scale));
                let count = 0;
                let minX = null;
                let minY = null;
                let maxX = null;
                let maxY = null;
                for (let y = top; y < bottom; y += 1) {
                    for (let x = left; x < right; x += 1) {
                        const index = (y * canvas.width + x) * 4;
                        const delta = Math.max(
                            Math.abs(first.data[index] - second.data[index]),
                            Math.abs(first.data[index + 1] - second.data[index + 1]),
                            Math.abs(first.data[index + 2] - second.data[index + 2]),
                            Math.abs(first.data[index + 3] - second.data[index + 3]),
                        );
                        if (delta <= payload.delta) continue;
                        count += 1;
                        minX = minX === null ? x : Math.min(minX, x);
                        maxX = maxX === null ? x : Math.max(maxX, x);
                        minY = minY === null ? y : Math.min(minY, y);
                        maxY = maxY === null ? y : Math.max(maxY, y);
                    }
                }
                return {
                    count,
                    box: minX === null
                        ? null
                        : {
                            left: minX / scale,
                            top: minY / scale,
                            right: (maxX + 1) / scale,
                            bottom: (maxY + 1) / scale,
                        },
                };
            });
            return {regions};
        }""",
        {
            "painted": data_url(painted),
            "unpainted": data_url(unpainted),
            "width": viewport_width,
            "delta": C5_PAINT_DELTA,
            "regions": list(regions),
        },
    )


def _c5_scroll_summary_into_view(page: Any) -> None:
    """Centre the summary in the viewport so no sticky bar covers its pixels."""
    page.evaluate(
        """() => document.querySelector('#c5-data > summary')
            .scrollIntoView({block: 'center', inline: 'nearest'})"""
    )
    page.wait_for_function(
        """() => {
            const rect = document.querySelector('#c5-data > summary').getBoundingClientRect();
            return rect.top >= 8 && rect.bottom <= window.innerHeight - 4
                && rect.left >= 0 && rect.right <= window.innerWidth;
        }"""
    )


def _c5_indicator_visibility(page: Any, context: Any) -> dict[str, Any]:
    """Measure whether the one cue really paints, before the label, as pixels.

    The cue is isolated from label movement instead of inferred from it: the
    summary is centred, one capture is taken, and then *only* the pseudo
    element's paint is suppressed with `color: transparent`, which keeps the
    layout identical. The two captures must keep the same measured label box,
    scroll offsets, viewport size, device-pixel ratio and visual scale, so any
    difference inside the band from the summary's content edge to the label is
    the cue's own paint, and the band bounds prove that paint precedes the
    label. Any changed pixels to the right of the label are reported as
    misplaced paint, so a cue that merely stopped painting is distinguished
    from one that moved after its label.
    """
    _c5_scroll_summary_into_view(page)
    before = _c5_indicator_evidence(page)
    painted = page.screenshot(animations="disabled")
    style = page.add_style_tag(
        content="#c5-data > summary::before { color: transparent !important; }"
    )
    try:
        suppressed = _c5_indicator_evidence(page)
        unpainted = page.screenshot(animations="disabled")
    finally:
        style.evaluate("(node) => node.remove()")
    restored = _c5_indicator_evidence(page)
    assert restored["beforeContent"] == before["beforeContent"], context
    assert restored["labelBox"] == before["labelBox"], context

    # Paint suppression may remove pixels; it may never reflow, rescale or
    # scroll the page, otherwise the captures could not isolate the cue.
    for field in (
        "labelBox",
        "summaryBox",
        "contentLeft",
        "scrollX",
        "scrollY",
        "innerWidth",
        "innerHeight",
        "devicePixelRatio",
        "visualScale",
    ):
        assert suppressed[field] == before[field], (
            context,
            f"paint suppression changed {field}",
            before[field],
            suppressed[field],
        )

    problems: list[str] = []
    content = before["beforeContent"]
    if content in ("", "none", "normal", '""'):
        problems.append(f"generated content {content!r} paints nothing")
    if before["beforeDisplay"] == "none":
        problems.append("display: none")
    if before["beforeVisibility"] != "visible":
        problems.append(f"visibility: {before['beforeVisibility']}")
    if before["beforeOpacity"] <= 0.05 or before["opacity"] <= 0.05:
        problems.append("transparent opacity")
    if _css_alpha(before["beforeColor"]) <= 0.05:
        problems.append(f"transparent colour {before['beforeColor']}")
    if before["beforeFontSize"] <= 0.5:
        problems.append("zero font size")
    if before["beforeClipPath"] not in ("none", ""):
        problems.append(f"clipped by {before['beforeClipPath']}")

    label = before["labelBox"]
    band_left = max(before["contentLeft"], before["summaryBox"]["left"], 0.0)
    band_top = max(before["summaryBox"]["top"], 0.0)
    band_bottom = min(before["summaryBox"]["bottom"], before["innerHeight"])
    cue: dict[str, Any] = {"count": 0, "box": None}
    elsewhere: dict[str, Any] = {"count": 0, "box": None}
    band: dict[str, float] | None = None
    if label is None:
        problems.append("the cue has no measured label to precede")
    else:
        band = {
            "left": band_left,
            "top": band_top,
            "right": label["left"],
            "bottom": band_bottom,
        }
        after_label = {
            "left": label["left"],
            "top": band_top,
            "right": min(before["summaryBox"]["right"], before["innerWidth"]),
            "bottom": band_bottom,
        }
        diff = _c5_painted_pixels(
            page, painted, unpainted, before["innerWidth"], (band, after_label)
        )
        if "error" in diff:
            raise AssertionError((context, diff["error"]))
        cue, elsewhere = diff["regions"]
        if band["right"] - band["left"] < C5_PAINT_MIN_BAND:
            problems.append(
                "no room between the summary content edge and the label for the cue "
                f"({band['right'] - band['left']:.2f} CSS px)"
            )
        if cue["count"] < C5_PAINT_MIN_PIXELS:
            if elsewhere["count"] >= C5_PAINT_MIN_PIXELS:
                problems.append(
                    "the cue's paint is not before the label: "
                    f"{elsewhere['count']} changed pixels right of it"
                )
            else:
                problems.append("the cue paints no pixels before the label")
        elif cue["box"] is not None and cue["box"]["right"] > label["left"] + 1:
            problems.append("the cue's painted pixels reach past the label")
        if label["left"] <= before["contentLeft"] + 0.5:
            problems.append("the label does not start after the summary content edge")

    return {
        "problems": problems,
        "cue_pixels": cue["count"],
        "cue_box": cue["box"],
        "other_pixels": elsewhere["count"],
        "other_box": elsewhere["box"],
        "band": band,
        "label": label,
        "open": before["open"],
    }


def _assert_one_c5_indicator(page: Any, context: Any, *, arrow: str) -> dict[str, Any]:
    """Assert exactly one visibly painted indicator before the unchanged label."""
    evidence = _c5_indicator_evidence(page)
    assert evidence["indicators"] == ["before"], (context, evidence)
    assert evidence["beforeContent"] == f'"{arrow}"', (context, evidence)
    assert evidence["beforeDisplay"] != "none", (context, evidence)
    assert evidence["listStyleType"] == "none", (context, evidence)
    assert evidence["name"] == "View C5 trial start year data", (context, evidence)
    assert evidence["ariaLabel"] is None, (context, evidence)
    assert evidence["height"] >= 44, (context, evidence)
    assert evidence["width"] >= 44, (context, evidence)
    visibility = _c5_indicator_visibility(page, context)
    assert visibility["problems"] == [], (context, visibility)
    return evidence


def _assert_c5_indicator_rejected(
    page: Any, context: Any, *, arrow: str, reason: str
) -> dict[str, Any]:
    """Prove the indicator assertion rejects one injected failure class."""
    with pytest.raises(AssertionError):
        _assert_one_c5_indicator(page, context, arrow=arrow)
    report = _c5_indicator_visibility(page, context)
    assert report["problems"], (context, report)
    assert any(reason in problem for problem in report["problems"]), (context, report)
    return report


def _c5_without_horizontal_overflow(page: Any) -> bool:
    """Page and C5 table stay inside the viewport without a local scroll box."""
    return page.evaluate(
        """() => {
            if (document.documentElement.scrollWidth > window.innerWidth + 1) return false;
            let node = document.querySelector('#c5-table');
            while (node) {
                if (node.scrollWidth > node.clientWidth + 1
                    && getComputedStyle(node).overflowX !== 'visible') return false;
                node = node.parentElement;
            }
            return true;
        }"""
    )


def _assert_c5_sparse_note(page: Any, context: Any) -> None:
    note = page.locator("#c5-sparse-note")
    assert note.is_visible(), context
    note_text = note.inner_text()
    assert "* Too few cohorts" in note_text, (context, note_text)
    assert "fewer than 10 cohorts" in note_text, (context, note_text)
    assert "zu wenige Kohorten" not in note_text, (context, note_text)


def _assert_c5_scenario_chart(page: Any, years: Sequence[dict[str, Any]], context: Any) -> None:
    """Assert the scenario's bars, median points, gap and separate unknown year."""
    overlay = page.locator("svg.chart-overlay")
    assert overlay.get_attribute("data-segments") == "", context
    assert overlay.locator("line").count() == 0, context

    known = [year for year in years if year["year"] != "~missing"]
    marks = _painted_marks(page, "#c5-chart")
    bars = [mark for mark in marks if "Z" in mark["d"] and mark["width"] > 10]
    points = [mark for mark in marks if "A" in mark["d"]]
    assert len(bars) == len(known), (context, marks)
    bar_by_year = dict(zip([year["year"] for year in known], bars, strict=True))
    heights = [round(bar_by_year[year["year"]]["height"]) for year in known]
    sparse = [index for index, year in enumerate(known) if year["median_pct"] is None]
    assert sparse, (context, known)
    assert all(
        heights[index] > heights[sparse[0]] for index in range(len(known)) if index != sparse[0]
    ), (context, heights)
    assert abs(heights[0] - heights[2]) <= 1, (context, heights)
    assert [mark["cx"] for mark in bars] == sorted(mark["cx"] for mark in bars), context

    with_median = [year for year in known if year["median_pct"] is not None]
    assert len(points) == len(with_median), (context, marks)
    for point, year in zip(points, with_median, strict=True):
        assert abs(point["cx"] - bar_by_year[year["year"]]["cx"]) <= 1, (
            context,
            year,
            points,
            bars,
        )
    if len(points) == 2:
        # A higher median paints above (smaller cy) the lower one.
        assert with_median[0]["median_pct"] > with_median[1]["median_pct"], context
        assert points[0]["cy"] < points[1]["cy"], (context, points)

    unknown = [year for year in years if year["year"] == "~missing"]
    unknown_marks = [
        mark
        for mark in _painted_marks(page, "#c5-unknown-chart")
        if "Z" in mark["d"] and mark["width"] > 10
    ]
    assert len(unknown_marks) == len(unknown), (context, unknown_marks)
    assert "Unknown year" not in page.locator("#c5-chart").inner_text(), context


def _assert_c5_scenario_rows(page: Any, years: Sequence[dict[str, Any]], context: Any) -> Any:
    """Assert the served year rows' counts, medians and sparse labels."""
    rows = page.locator("#c5-table tbody tr")
    assert rows.count() == len(years), (context, rows.count(), years)
    assert [row.get_attribute("data-year") for row in rows.all()] == [
        year["year"] for year in years
    ], context
    for row, year in zip(rows.all(), years, strict=True):
        cells = row.locator(":scope > td")
        assert cells.nth(0).inner_text().strip() == str(year["cohorts"]), (context, year)
        if year["median_pct"] is None:
            median = "Not available"
            note = "" if year["year"] == "~missing" else "Too few cohorts"
        else:
            median = f"{year['median_pct']:.2f}%"
            note = ""
        assert cells.nth(1).inner_text().strip() == median, (context, year)
        assert cells.nth(2).inner_text().strip() == note, (context, year)
        heading = row.locator("th").inner_text().strip()
        assert heading == ("Unknown year" if year["year"] == "~missing" else year["year"]), (
            context,
            year,
        )
    assert page.locator("#c5-table button").count() == len(years), context
    return rows


def _assert_year_detail_rows(details: Any, year: dict[str, Any], context: Any) -> None:
    """Assert the opened year disclosure renders its own real observation rows."""
    items = details.locator(".c5-rate-values li")
    assert items.count() == len(year["observations"]), (context, year["year"])
    refs = [int(item.get_attribute("data-ref")) for item in items.all()]
    assert refs == year["observations"], (context, year["year"], refs)
    for item, ref in zip(items.all(), year["observations"], strict=True):
        observation = _synthetic_c5_observation(ref)
        text = item.inner_text()
        assert f"{observation['x']}/{observation['n']}" in text, (context, ref, text)
        assert f"{observation['rate_pct']:.2f}%" in text, (context, ref, text)
        assert f"{observation['wilson_lo_pct']:.2f}%" in text, (context, ref, text)
        assert f"{observation['wilson_hi_pct']:.2f}%" in text, (context, ref, text)
        assert observation["source_type"] in text, (context, ref, text)
        assert observation["source_identifier"] in text, (context, ref, text)
        assert observation["trial_id"] in text, (context, ref, text)
        assert item.locator("a").count() == 0, (context, ref, text)


def _activate_c5_year_filter(page: Any, year: str, *, touch: bool, context: Any) -> None:
    """Activate one per-year filter control with trusted pointer or touch."""
    selector = f"#c5-table tbody tr[data-year={json.dumps(year)}] button.chart-action"
    button = page.locator(selector)
    button.wait_for(state="visible")
    shown = "Unknown year" if year == "~missing" else year
    label = button.get_attribute("aria-label")
    assert label in (
        f"Filter trial start year {shown}",
        f"Clear trial start year {shown}",
    ), (context, label)
    _activate(page, selector, touch=touch)


def _remove_c5_filter(page: Any, label: str, *, touch: bool) -> None:
    """Remove one committed filter chip with trusted pointer or touch."""
    selector = f"#filter-chips button[aria-label={json.dumps('Remove ' + label)}]"
    if not touch:
        page.locator(selector).first.click()
        return
    # A real tap on the chip's centre: the chip row sits under the collapsed
    # phone filter disclosure, so its inset corner is not a reliable target.
    control = page.locator(selector).first
    control.scroll_into_view_if_needed()
    box = control.bounding_box()
    assert box is not None, selector
    page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)


def _wait_c5_refetch(page: Any, cohorts: int) -> None:
    """Wait until a filtered summary has really replaced the previous view."""
    page.wait_for_function(
        "(wanted) => document.querySelector('#overview-content') !== null"
        " && document.querySelector('#kpi-cohorts')?.textContent.trim() === wanted",
        arg=str(cohorts),
    )


def test_c5_sparse_year_scenario_keeps_bars_gap_and_details_on_every_profile(
    playwright_instance: Any,
    chromium_browser: Any,
    webkit_browser: Any,
    overview_server: str,
    loopback_guard: Any,
) -> None:
    """AC6/AC7: the 10/9/10 scenario renders and filters on every profile.

    Each year's cohort count equals its own real observation references and
    each median equals the median of those references, so counts, bars,
    positions, the missing median, the absent connecting segment and the detail
    rows describe one internally consistent scenario. Desktop Chromium and the
    measured 390 CSS-px phone profiles are checked in both system themes.
    """
    years = _sparse_c5_years()
    assert [year["cohorts"] for year in years] == [10, 9, 10, 3], years
    assert [year["median_pct"] is None for year in years] == [False, True, False, True]
    assert all(len(year["observations"]) == year["cohorts"] for year in years), years
    profiles = (
        ("desktop-chromium", chromium_browser, "desktop"),
        ("phone-chromium", chromium_browser, "phone"),
        ("phone-webkit", webkit_browser, "phone"),
    )
    for name, engine, kind in profiles:
        for scheme in ("light", "dark"):
            touch = kind == "phone"
            if touch:
                page = phone_page(playwright_instance, engine, name.split("-")[1], scheme=scheme)
            else:
                page = open_page(engine, scheme=scheme)
            loopback_guard.install(page.context)
            context = (name, scheme)
            _open_sparse_c5(page, overview_server)
            assert page.evaluate("() => window.innerWidth") == (
                PHONE_VIEWPORT["width"] if touch else DESKTOP_VIEWPORT["width"]
            ), context
            if touch:
                assert (
                    page.evaluate("() => document.documentElement.clientWidth")
                    <= PHONE_VIEWPORT["width"]
                ), context

            _assert_c5_scenario_chart(page, years, context)
            _assert_c5_sparse_note(page, context)

            _open_c5_table(page, touch=touch)
            _assert_c5_scenario_rows(page, years, context)
            labels = [
                action.get_attribute("aria-label")
                for action in page.locator("#c5-table button").all()
            ]
            assert labels == [
                "Filter trial start year 2001",
                "Filter trial start year 2002",
                "Filter trial start year 2003",
                "Filter trial start year Unknown year",
            ], (context, labels)

            # The sparse known year and an eligible year render real detail rows.
            sparse_details = _open_year_details(page, years[1]["year"], touch=touch)
            _assert_year_detail_rows(sparse_details, years[1], context)
            assert "Too few cohorts" not in sparse_details.inner_text(), context
            eligible_details = _open_year_details(page, years[0]["year"], touch=touch)
            _assert_year_detail_rows(eligible_details, years[0], context)
            unknown_details = _open_year_details(page, years[3]["year"], touch=touch)
            _assert_year_detail_rows(unknown_details, years[3], context)
            assert "Too few cohorts" not in unknown_details.inner_text(), context

            # Activate the sparse year's filter: the committed chip, the form
            # value and the returned result must all describe the same year.
            _activate_c5_year_filter(page, "2002", touch=touch, context=context)
            page.wait_for_function(
                "() => new URLSearchParams(window.location.search).get('year') === '2002'"
            )
            _wait_c5_refetch(page, 9)
            assert page.input_value("#filter-year") == "2002", context
            assert "Trial start year: 2002" in page.locator("#filter-chips").inner_text(), context
            _open_c5_table(page, touch=touch)
            _assert_c5_scenario_rows(page, [years[1]], context)
            filtered_action = page.locator(
                '#c5-table tbody tr[data-year="2002"] button.chart-action'
            )
            assert filtered_action.get_attribute("aria-label") == ("Clear trial start year 2002"), (
                context
            )
            assert _c5_without_horizontal_overflow(page), context

            _remove_c5_filter(page, "Trial start year: 2002", touch=touch)
            page.wait_for_function("() => !new URLSearchParams(window.location.search).get('year')")
            _wait_c5_refetch(page, 32)
            _open_c5_table(page, touch=touch)
            _assert_c5_scenario_rows(page, years, context)

            # The separate unknown-year record also filters and returns itself.
            _activate_c5_year_filter(page, "~missing", touch=touch, context=context)
            page.wait_for_function(
                "() => new URLSearchParams(window.location.search).get('year') === '~missing'"
            )
            _wait_c5_refetch(page, 3)
            _open_c5_table(page, touch=touch)
            _assert_c5_scenario_rows(page, [years[3]], context)
            assert "Unknown year" in page.locator("#c5-table").inner_text(), context

            _remove_c5_filter(page, "Trial start year: Unknown", touch=touch)
            page.wait_for_function("() => !new URLSearchParams(window.location.search).get('year')")
            _wait_c5_refetch(page, 32)
            _open_c5_table(page, touch=touch)
            _assert_c5_scenario_rows(page, years, context)
            assert _c5_without_horizontal_overflow(page), context
            assert loopback_guard.blocked == [], (context, loopback_guard.blocked)
            page.context.close()


def test_c5_sparse_label_follows_the_missing_median_not_the_row(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC6: the label tracks the median gap, never a row index or cohort count.

    The same real references are reused while the medians move, so a label that
    follows a row index, the cohort count or the unknown-year position instead
    of the missing median cannot pass.
    """
    scenario = _sparse_c5_years()
    years: tuple[dict[str, Any], ...] = (
        dict(scenario[0], median_pct=None),
        dict(scenario[1], median_pct=40.0),
        dict(scenario[3], median_pct=None),
    )
    page = open_page(chromium_browser)
    _open_sparse_c5(page, overview_server, years)
    _open_c5_table(page, touch=False)
    rows = page.locator("#c5-table tbody tr")
    notes = [row.locator(":scope > td").nth(2).inner_text().strip() for row in rows.all()]
    # A sparse known year with a median keeps no label; the unknown-year record
    # stays distinct even when its median is absent.
    assert notes == ["Too few cohorts", "", ""], notes
    details = _open_year_details(page, years[1]["year"], touch=False)
    _assert_year_detail_rows(details, years[1], ("label-follows",))
    page.context.close()


def test_c5_sparse_summary_has_one_indicator_on_every_profile(
    playwright_instance: Any,
    chromium_browser: Any,
    webkit_browser: Any,
    overview_server: str,
    loopback_guard: Any,
) -> None:
    """AC6/AC7: one indicator, unchanged name, focus, keyboard and touch."""
    profiles = (
        ("desktop-chromium", chromium_browser, "desktop"),
        ("phone-chromium", chromium_browser, "phone"),
        ("phone-webkit", webkit_browser, "phone"),
    )
    for name, engine, kind in profiles:
        for scheme in ("light", "dark"):
            if kind == "desktop":
                page = open_page(engine, scheme=scheme)
            else:
                page = phone_page(playwright_instance, engine, name.split("-")[1], scheme=scheme)
            loopback_guard.install(page.context)
            context = (name, scheme)
            _open_sparse_c5(page, overview_server)

            closed = _assert_one_c5_indicator(page, (*context, "closed"), arrow="▸")
            assert closed["open"] is False, (context, closed)

            if kind == "desktop":
                # A real keyboard path: Tab until the summary owns focus.
                page.evaluate("() => document.activeElement?.blur()")
                focused = False
                for _ in range(400):
                    page.keyboard.press("Tab")
                    if page.evaluate(
                        "() => document.activeElement === "
                        "document.querySelector('#c5-data > summary')"
                    ):
                        focused = True
                        break
                assert focused, (context, "the C5 summary is unreachable by Tab")
                focused_report = _c5_indicator_evidence(page)
                assert focused_report["focusVisible"], (context, focused_report)
                assert focused_report["outlineStyle"] not in ("none", ""), (
                    context,
                    focused_report,
                )
                page.keyboard.press("Enter")
                page.wait_for_selector("#c5-table")
                _assert_one_c5_indicator(page, (*context, "open-keyboard"), arrow="▾")
                page.keyboard.press("Space")
                page.wait_for_function("() => document.querySelector('#c5-data').open === false")
                _assert_one_c5_indicator(page, (*context, "reclosed-keyboard"), arrow="▸")

                # Real pointer activation, trusted mouse input. The desktop
                # contexts have no touch support, so it is mouse, not tap.
                page.locator("#c5-data > summary").click()
                page.wait_for_selector("#c5-table")
                _assert_one_c5_indicator(page, (*context, "open-pointer"), arrow="▾")
                table_text = page.locator("#c5-table").inner_text()
                assert "Too few cohorts" in table_text, (context, table_text)
                assert "zu wenige Kohorten" not in table_text, (context, table_text)
                assert _c5_without_horizontal_overflow(page), context
                page.locator("#c5-data > summary").click()
                page.wait_for_function("() => document.querySelector('#c5-data').open === false")
                _assert_one_c5_indicator(page, (*context, "reclosed-pointer"), arrow="▸")
            else:
                # Real touch where the profile supports it (hasTouch is set):
                # tap the inset edge, then the same edge again.
                touch_edge_activate(page, "#c5-data > summary")
                page.wait_for_selector("#c5-table")
                _assert_one_c5_indicator(page, (*context, "open-touch"), arrow="▾")
                table_text = page.locator("#c5-table").inner_text()
                assert "Too few cohorts" in table_text, (context, table_text)
                assert "zu wenige Kohorten" not in table_text, (context, table_text)
                assert _c5_without_horizontal_overflow(page), context
                touch_edge_activate(page, "#c5-data > summary")
                page.wait_for_function("() => document.querySelector('#c5-data').open === false")
                _assert_one_c5_indicator(page, (*context, "reclosed-touch"), arrow="▸")

            # Isolated, uncommitted negative controls: each failure class the
            # reviewer named must be rejected for its own reason, not only via
            # a duplicate indicator or an unrelated guard. The four paint and
            # position mutations of the review replay are confirmed to have
            # taken effect before the rejection is asserted.
            for failure, css, reason, effect in (
                (
                    "hidden",
                    "#c5-data > summary::before { display: none !important; }",
                    "display: none",
                    None,
                ),
                (
                    "clipped",
                    "#c5-data > summary::before { clip-path: inset(50%) !important; }",
                    "clipped",
                    None,
                ),
                (
                    "transparent",
                    "#c5-data > summary::before { color: transparent !important; }",
                    "transparent colour",
                    None,
                ),
                (
                    "zero-size",
                    "#c5-data > summary::before { font-size: 0 !important; }",
                    "zero font size",
                    None,
                ),
                (
                    "misplaced",
                    "#c5-data > summary::before { order: 1 !important; }",
                    "before the label",
                    None,
                ),
                (
                    "scaled-away",
                    "#c5-data > summary::before { transform: scale(0) !important; }",
                    "paints no pixels before the label",
                    "scaled to nothing",
                ),
                (
                    "translated-off-box",
                    "#c5-data > summary::before { transform: translateY(-10000px) !important; }",
                    "paints no pixels before the label",
                    "translated above the summary",
                ),
                (
                    "collapsed",
                    "#c5-data > summary::before { flex: 0 0 0 !important;"
                    " width: 0 !important; overflow: hidden !important; }",
                    "paints no pixels before the label",
                    "collapsed to zero width",
                ),
                (
                    "painted-after",
                    "#c5-data > summary::before { transform: translateX(400px) !important; }",
                    "before the label",
                    "translated right of the label",
                ),
            ):
                style = page.add_style_tag(content=css)
                try:
                    if effect is not None:
                        assert _c5_mutation_holds(_c5_indicator_evidence(page), effect), (
                            (*context, failure),
                            effect,
                            _c5_indicator_evidence(page),
                        )
                    _assert_c5_indicator_rejected(
                        page, (*context, failure), arrow="▸", reason=reason
                    )
                finally:
                    style.evaluate("(node) => node.remove()")
                _assert_one_c5_indicator(page, (*context, f"{failure}-restored"), arrow="▸")

            # Retained duplicate control: a second indicator must be detected.
            style = page.add_style_tag(content="#c5-data > summary::after { content: '▸'; }")
            try:
                assert _c5_indicator_evidence(page)["indicators"] == [
                    "before",
                    "after",
                ], context
                with pytest.raises(AssertionError):
                    _assert_one_c5_indicator(page, (*context, "duplicate"), arrow="▸")
            finally:
                style.evaluate("(node) => node.remove()")
            _assert_one_c5_indicator(page, (*context, "duplicate-restored"), arrow="▸")
            page.context.close()
