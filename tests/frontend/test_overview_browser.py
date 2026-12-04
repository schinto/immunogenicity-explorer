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

import csv
import hashlib
import io
import json
import re
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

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


def _write_dataset(directory: Path) -> None:
    therapeutics = [
        _therapeutic(),
        _therapeutic(**{"Therapeutic ID": "T2", "Protein Modality": "Monoclonal antibody"}),
        _therapeutic(**{"Therapeutic ID": "T3", "Protein Modality": "Monoclonal Antibody"}),
    ]
    (directory / "clinical_trials.csv").write_bytes(_csv_bytes(data_v2.CLINICAL_FIELDS, _rows()))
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


def wait_ready(page: Any) -> None:
    page.wait_for_selector("#overview-content", state="attached")
    page.wait_for_selector("#kpi-cohorts")


def wait_details(page: Any) -> None:
    page.wait_for_selector("#observations-table")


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
                const rect = element.getBoundingClientRect();
                if (rect.width === 0 && rect.height === 0) continue;
                const named = element.tagName.toLowerCase()
                    + (element.id ? '#' + element.id : '');
                if (rect.right > window.innerWidth + 0.5 || rect.left < -0.5) {
                    offenders.push(named);
                }
                if (element.clientWidth > 0 && element.scrollWidth > element.clientWidth + 1) {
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
    "#filter-chips button",
    "#reset-overview",
    ".why summary",
    "details.why",
)

#: Every table/action/control selector that must expose a 44 x 44 hit area.
PHONE_HIT_AREAS = PHONE_CONTROLS + (
    "#observations-table a",
    "#baseline-table a",
    "#c4-across-studies-table a",
    "#c4-contrasts-table a",
    ".chart-action",
    "#c5-table button",
    "#summary-retry",
    "#invalid-retry",
    "#observations-retry",
    "#empty-observations-retry",
    "#unavailable-cohort-link",
    "#unavailable-download-link",
    "#invalid-reset-link",
    "#empty-reset",
    "#reset-overview",
    "#reload-details",
    "#reload-overview",
)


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
        "/overview?route=Subcutaneous"
    )
    page.unroute("**/overview/data*")


def test_empty_valid_new_dataset_summary_keeps_the_same_reload_address(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC21: an empty valid later summary is a valid update, never a filter error."""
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
            body["state"] = "empty"
            body["panels"]["c1"]["cohorts"] = 0

        _mutated_summary(route, mutate)

    page.route("**/overview/data*", second_version)
    page.goto(f"{overview_server}/overview?route=Subcutaneous", wait_until="load")
    wait_ready(page)
    page.select_option("#filter-indication", "Disease A")
    page.click("#apply-overview-filters")
    page.wait_for_selector("#dataset-updated")
    assert page.locator("#invalid-filters").count() == 0
    assert page.locator("#reload-overview").get_attribute("href") == (
        "/overview?indication=Disease+A&route=Subcutaneous"
    )
    page.unroute("**/overview/data*")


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


def test_source_links_use_only_fixed_destinations(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC19: NCT, EudraCT and DOI rows link, non-matching sources stay text."""
    page = open_page(chromium_browser)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_details(page)
    hrefs = page.locator("#observations-table a").evaluate_all(
        """(nodes) => nodes.map((node) => ({
            href: node.getAttribute('href'),
            target: node.target,
            rel: node.rel,
            text: node.textContent,
        }))"""
    )
    by_text = {}
    for entry in hrefs:
        text = re.sub(r"\s*\(opens in a new tab\)", "", entry["text"]).strip()
        by_text[text] = entry
        if ": " in text:
            by_text[text.rsplit(": ", 1)[1]] = entry

    def linked(identifier: str) -> Any:
        for entry in hrefs:
            if identifier in entry["text"]:
                return entry
        raise AssertionError(f"{identifier} is not linked: {[e['text'] for e in hrefs]}")

    assert linked("NCT00611208")["href"] == "https://clinicaltrials.gov/study/NCT00611208"
    assert all("(opens in a new tab)" in entry["text"] for entry in hrefs)
    assert by_text["2004-001236-23"]["href"] == (
        "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2004-001236-23"
    )
    assert by_text["10.1002/example(A)+B"]["href"] == "https://doi.org/10.1002/example%28A%29%2BB"
    for entry in hrefs:
        assert entry["target"] == "_blank"
        assert "noopener" in (entry["rel"] or "") and "noreferrer" in (entry["rel"] or "")
    # The FDA Label row shares the NCT text but must not link.
    text_cells = page.locator("#observations-table tbody tr").evaluate_all(
        """(rows) => rows.map((row) => ({
            text: row.textContent,
            anchors: [...row.querySelectorAll('a')].map((a) => a.getAttribute('href')),
        }))"""
    )
    fda = [row for row in text_cells if "CT1004" in row["text"] and "FDA Label" in row["text"]]
    assert fda and all(row["anchors"] == [] for row in fda)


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
    """AC19: source activation reaches the exact fixed destination via a local stub."""
    page = open_page(chromium_browser)
    opened: list[str] = []

    def stub(route: Any) -> None:
        opened.append(route.request.url)
        route.fulfill(status=200, content_type="text/html", body="<p>stub</p>")

    page.context.route("https://clinicaltrials.gov/**", stub)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_details(page)
    with page.expect_popup() as popup_info:
        page.click('#observations-table a[href="https://clinicaltrials.gov/study/NCT00611208"]')
    popup = popup_info.value
    popup.wait_for_load_state()
    assert opened == ["https://clinicaltrials.gov/study/NCT00611208"]
    popup.close()
    page.context.unroute("https://clinicaltrials.gov/**")


def test_automatic_requests_stay_on_the_origin_with_js_and_methods(
    chromium_browser: Any, overview_server: str
) -> None:
    """AC15/AC20: JS on, no automatic cross-origin traffic; Methods requests no data."""
    page = open_page(chromium_browser)
    urls = collectors(page)["requests"]
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    wait_details(page)
    assert external_requests(urls, overview_server) == []
    assert any("/overview/data" in url for url in urls)
    assert any("/overview/observations" in url for url in urls)

    before_methods = len(urls)
    page.click('#primary-navigation a[href="/about/methods"]')
    page.wait_for_selector("#methods-title")
    after = urls[before_methods:]
    assert external_requests(after, overview_server) == []
    assert not [url for url in after if "/overview/data" in url or "/overview/observations" in url]
    page.context.close()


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
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    page.locator("#c2-table .chart-action").first.click()
    page.wait_for_function("() => location.search.includes('ada_bin=zero')")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 1")
    assert page.locator("#filter-chips li").count() == 1
    page.locator("#c2-table .chart-action").first.click()
    page.wait_for_function("() => location.search === ''")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 0")

    page.locator("#c5-table .chart-action").first.click()
    page.wait_for_function("() => location.search.includes('year=')")
    page.wait_for_function("() => document.querySelectorAll('#filter-chips li').length === 1")
    assert page.locator("#filter-chips li").count() == 1
    page.locator("#c5-table .chart-action").first.click()
    page.wait_for_function("() => location.search === ''")
    page.context.close()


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
    assert "zu wenige Kohorten" in page.locator("#c5-table").inner_text()
    page.unroute("**/overview/data*")
    page.context.close()


# ---------------------------------------------------------------------------
# Methods, navigation and no-script shell
# ---------------------------------------------------------------------------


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
        page.click('#primary-navigation a[href="/"]')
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
    assert page.locator("#cohort-table-link").get_attribute("href") == "/"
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
    chromium_browser: Any,
    webkit_browser: Any,
    overview_server: str,
    profile: str,
    scheme: str,
) -> None:
    """AC14: 390 CSS px iPhone/Android, both themes, 44 px controls, no clipping."""
    engine = chromium_browser if profile == "chromium" else webkit_browser
    page = phone_page(playwright_instance, engine, profile, scheme)
    page.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(page)
    wait_details(page)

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
    # Every applicable control, including every table source link actually
    # rendered in the detail state, must expose a real 44 x 44 hit area.
    assert page.locator("#observations-table a").count() >= 1
    assert page.locator("#c4-across-studies-table a").count() >= 1
    small = undersized_controls(page, PHONE_HIT_AREAS)
    assert small == [], small

    # A phone action with a real filter chip.
    page.select_option("#filter-route", "Subcutaneous")
    page.click("#apply-overview-filters")
    page.wait_for_selector("#filter-chips button")
    chip = page.locator("#filter-chips button").first.bounding_box()
    assert chip is not None and chip["width"] >= 44 and chip["height"] >= 44
    assert undersized_controls(page, PHONE_HIT_AREAS) == []
    assert layout_offenders(page)["intrinsic"] == []

    # Detail-failure and summary-failure recovery states keep the same target.
    detail_failure = page.context.new_page()
    detail_failure.route("**/overview/observations*", lambda route: route.abort("failed"))
    detail_failure.goto(f"{overview_server}/overview", wait_until="load")
    wait_ready(detail_failure)
    detail_failure.wait_for_selector("#observations-retry")
    assert undersized_controls(detail_failure, PHONE_HIT_AREAS) == []
    assert layout_offenders(detail_failure)["intrinsic"] == []
    detail_failure.close()

    summary_failure = page.context.new_page()
    summary_failure.route("**/overview/data*", lambda route: route.abort("failed"))
    summary_failure.goto(f"{overview_server}/overview", wait_until="load")
    summary_failure.wait_for_selector("#overview-unavailable")
    assert undersized_controls(summary_failure, PHONE_HIT_AREAS) == []
    assert layout_offenders(summary_failure)["intrinsic"] == []
    summary_failure.close()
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


def _measure_first_view(browser: Any, playwright: Any, origin: str, profile: str) -> float:
    """Measure navigation start to the first meaningful view mark once."""
    if profile == "desktop-chromium":
        context = browser.new_context(
            viewport=DESKTOP_VIEWPORT, color_scheme="light", java_script_enabled=True
        )
    else:
        context = _fresh_phone_context(playwright, browser)
    try:
        page = context.new_page()
        page.add_init_script(
            """(() => {
                window.__overviewEvents = [];
                const raf = window.requestAnimationFrame.bind(window);
                window.requestAnimationFrame = (callback) => raf((time) => {
                    window.__overviewEvents.push({ type: 'frame', at: performance.now() });
                    callback(time);
                });
                const mark = performance.mark.bind(performance);
                performance.mark = (name, options) => {
                    if (name === 'overview-first-meaningful-view')
                        window.__overviewEvents.push({ type: 'mark', at: performance.now() });
                    return mark(name, options);
                };
                const fetchOriginal = window.fetch;
                window.fetch = (...args) => {
                    const promise = fetchOriginal(...args);
                    if (String(args[0]).includes('/overview/data'))
                        promise.then(() => window.__overviewEvents.push(
                            { type: 'summary-response', at: performance.now() }));
                    return promise;
                };
            })();"""
        )
        page.goto(f"{origin}/overview", wait_until="load")
        page.wait_for_selector("#overview-content")
        # Deterministic fixture expectations: all four accepted KPIs, the C2
        # distribution rows and their exact cohort totals, not just non-emptiness.
        assert page.locator("#kpi-trials").inner_text().strip() == "5"
        assert page.locator("#kpi-inns").inner_text().strip() == "3"
        assert page.locator("#kpi-cohorts").inner_text().strip() == "6"
        assert page.locator("#kpi-patients").inner_text().strip() == "85"
        rows = page.locator("#c2-table tbody tr")
        assert rows.count() == 11
        labels = [
            rows.nth(index).locator("th").inner_text().strip() for index in range(rows.count())
        ]
        assert labels == [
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
        ]
        totals = [
            int(rows.nth(index).locator("td").first.inner_text().strip())
            for index in range(rows.count())
        ]
        assert totals == [1, 0, 1, 2, 0, 0, 1, 0, 0, 0, 1]
        assert page.locator("#c2-chart").is_visible()
        page.wait_for_function(
            "() => performance.getEntriesByName('overview-first-meaningful-view').length === 1"
        )
        page.wait_for_function(
            "() => performance.getEntriesByType('resource')"
            ".some((entry) => entry.name.includes('/overview/observations'))"
        )
        trace = page.evaluate(
            """() => {
                const mark = performance.getEntriesByName('overview-first-meaningful-view')[0];
                const observations = performance.getEntriesByType('resource')
                  .filter((entry) => entry.name.includes('/overview/observations'));
                const events = window.__overviewEvents;
                const response = events.findIndex((entry) => entry.type === 'summary-response');
                const marked = events.findIndex((entry) => entry.type === 'mark');
                return {
                    mark: mark.startTime,
                    observations: observations.map((e) => e.startTime),
                    framesAfterResponse: response < 0 ? -1 : events
                        .slice(response + 1, marked < 0 ? undefined : marked)
                        .filter((entry) => entry.type === 'frame').length,
                };
            }"""
        )
        # The observation request must start after the two-frame mark, not before.
        assert trace["observations"], "no observation request was traced"
        assert all(start >= trace["mark"] for start in trace["observations"]), trace
        # The mark is set only after two animation frames past the summary response.
        assert trace["framesAfterResponse"] >= 2, trace
        return float(trace["mark"])
    finally:
        context.close()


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
    print(
        "FIRST-VIEW p95 "
        + json.dumps(
            {
                "profile": profile,
                "samples": len(samples),
                "p95_ms": round(p95, 1),
                "max_ms": round(max(samples), 1),
                "budget_ms": FIRST_VIEW_BUDGET_MS,
            },
            sort_keys=True,
        )
    )
    assert p95 <= FIRST_VIEW_BUDGET_MS, f"{profile} first-view p95 {p95:.1f} ms"
