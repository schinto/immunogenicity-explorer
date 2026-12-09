"""Browser evidence for spec 005 slice 1 (AC1 and the native AC8 portions).

The directory and identity pages are server-rendered Jinja without global
script. These scenarios use the controlled loopback application and the pinned
Chromium engine only; the full two-engine matrix stays in the CI browser job.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from conftest import (
    assert_no_horizontal_scroll,
    focus_by_keyboard,
    focus_outline,
    layout,
    page_for,
    profile_report,
)

import ida.app as app_module
from ida.data_v2 import CLINICAL_FIELDS, DataSnapshotError, ProjectedRow, Snapshot

pytestmark = pytest.mark.browser

PINNED_COMMIT = "f5a381206c37585b1fd2f120d9b188c86360534a"

EXPECTED_NAV = [
    "Overview",
    "Cohorts",
    "Therapeutics",
    "Methods",
]
EXPECTED_HREFS = ["/overview", "/", "/therapeutics", "/about/methods"]


def make_row(
    index: int,
    inn: str,
    product_id: str,
    trade_name: str,
    *,
    route: str = "Subcutaneous",
    start_date: str = "2020-01-01",
    x: int = 5,
    n: int = 100,
) -> ProjectedRow:
    """One projected source row with only the fields the E pages read."""
    clinical = dict.fromkeys(CLINICAL_FIELDS, "")
    clinical.update(
        {
            "Trial ID": f"CT{index:04d}",
            "Molecule Assessed for ADA INN Name": inn,
            "Therapeutic Assessed for ADA Trade name": trade_name,
            "Therapeutic Assessed for ADA ID": product_id,
            "IDC Row identifier": f"CT{index:04d}_A1_001",
            "Immunogenicity testing": "Anti-Testmab Antibodies",
            "Therapeutic Exposure Status": "Therapeutic Exposed",
            "Disease Indication Category": "Cancer and neoplasms",
            "Therapeutic Route of Administration": route,
            "Trial Start Date": start_date,
            "Number of Patients analyzed for ADA": str(n),
            "Number of ADA+ patients": str(x),
        }
    )
    derived: dict[str, object] = {
        "cohort_key": [f"CT{index:04d}", "A1", "Anti-Testmab Antibodies"],
        "selected_timepoint": True,
        "exposure": "exposed",
        "ada_n": n,
        "ada_x": x,
        "count_issue": None,
        "identity_issue": None,
    }
    return ProjectedRow(source_index=index, clinical=clinical, therapeutic=None, derived=derived)


def controlled_snapshot() -> Snapshot:
    """A three-INN snapshot in code-point order with two Adalimumab products."""
    return Snapshot(
        dataset_version="1.0.0",
        source_commit=PINNED_COMMIT,
        rows=(
            make_row(1, "Zeta", "PR_Z", "Zeta brand"),
            make_row(2, "Beta", "PR_B", "Beta brand"),
            make_row(3, "Adalimumab", "PR_0003", "HUMIRA"),
            make_row(4, "Adalimumab", "PR_0004", "humira", route="Intravenous"),
        ),
        controlled_values={},
        column_definitions={},
    )


@pytest.fixture
def snapshot(monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Serve the controlled verified snapshot through the real routes."""
    value = controlled_snapshot()
    monkeypatch.setattr(app_module, "_verified_v2_snapshot", lambda: value)
    return value


@pytest.fixture
def unavailable(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Make the shared snapshot lookup fail, exactly like an unreadable dataset."""

    def failing() -> Snapshot:
        raise DataSnapshotError("controlled failure")

    monkeypatch.setattr(app_module, "_verified_v2_snapshot", failing)
    yield


def _nav(page: Any) -> list[str]:
    return [text.strip() for text in page.locator("#primary-navigation a").all_inner_texts()]


def _nav_hrefs(page: Any) -> list[str]:
    return [
        page.locator("#primary-navigation a").nth(index).get_attribute("href") or ""
        for index in range(page.locator("#primary-navigation a").count())
    ]


def test_directory_is_server_rendered_and_keeps_one_current_nav_link(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """The 390 px directory lists linked INNs in order and keeps the shell."""
    page = page_for(browser, open_page, "light", viewport={"width": 390, "height": 844})
    response = page.goto(f"{live_server}/therapeutics", wait_until="load")
    assert response is not None and response.status == 200

    assert page.locator("#directory-results a").all_inner_texts() == [
        "Adalimumab",
        "Beta",
        "Zeta",
    ]
    assert _nav(page) == EXPECTED_NAV
    assert _nav_hrefs(page) == EXPECTED_HREFS
    assert page.locator('#primary-navigation a[aria-current="page"]').count() == 1
    assert (
        page.locator('#primary-navigation a[aria-current="page"]').inner_text().strip()
        == "Therapeutics"
    )

    links = page.locator("#directory-results a")
    assert links.count() == 3
    focus_by_keyboard(page, "#directory-results a:first-child")
    outline = focus_outline(page, "#directory-results a:first-child")
    assert outline["focusVisible"] is True
    assert outline["outlineStyle"] != "none"

    report = layout(page)
    assert report["viewport"] == 390, report
    assert_no_horizontal_scroll(report, "therapeutic directory")
    profile_report(page, "chromium", browser.version, "light")
    page.close()


def test_directory_search_follows_to_the_canonical_detail(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """Search is a real GET form; the canonical detail keeps its identity."""
    page = page_for(browser, open_page, "light", viewport={"width": 390, "height": 844})
    page.goto(f"{live_server}/therapeutics", wait_until="load")
    page.fill("#directory-q", " HUMIRA ")
    with page.expect_navigation(wait_until="load"):
        page.click("#directory-search button")
    submitted = page.evaluate(
        "() => Object.fromEntries(new URLSearchParams(window.location.search))"
    )
    assert submitted == {"q": " HUMIRA "}
    assert page.locator("#directory-results a").all_inner_texts() == ["Adalimumab"]

    with page.expect_navigation(wait_until="load"):
        page.click("#directory-results a")
    assert page.url.endswith("/therapeutics/adalimumab")
    assert page.locator("#therapeutic-name").inner_text().strip() == "Adalimumab"
    assert page.locator("#identity-labels li").all_inner_texts() == ["Adalimumab"]
    assert page.locator("#identity-products li").count() == 2
    assert page.locator('#primary-navigation a[aria-current="page"]').count() == 1
    assert page.locator("#evidence-pending").is_visible()
    assert "<script" not in page.content().lower()
    assert_no_horizontal_scroll(layout(page), "therapeutic detail")
    page.close()


def test_empty_state_resets_and_stays_on_the_same_identity(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """A valid empty year bound is 200 with Reset, never Retry or 404."""
    page = page_for(browser, open_page, "light", viewport={"width": 390, "height": 844})
    response = page.goto(f"{live_server}/therapeutics/adalimumab?year_to=2000", wait_until="load")
    assert response is not None and response.status == 200
    assert page.locator("#therapeutic-empty").is_visible()
    assert page.locator("#therapeutic-reset").is_visible()
    assert page.locator("#recovery-link").count() == 0
    assert "Retry" not in page.locator("main").inner_text()

    with page.expect_navigation(wait_until="load"):
        page.click("#therapeutic-reset")
    assert page.url.endswith("/therapeutics/adalimumab")
    assert page.locator("#therapeutic-ready").is_visible()
    page.close()


def test_native_404_422_and_503_states_expose_named_recovery(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """Unknown, invalid and unavailable states keep the shell and a recovery."""
    page = page_for(browser, open_page, "light", viewport={"width": 390, "height": 844})

    not_found = page.goto(f"{live_server}/therapeutics/unknown-molecule", wait_until="load")
    assert not_found is not None and not_found.status == 404
    assert page.locator("#recovery-link").inner_text().strip() == (
        "Back to the therapeutic directory"
    )
    assert page.locator("#context-notice").is_visible()
    assert_no_horizontal_scroll(layout(page), "therapeutic 404")

    invalid = page.goto(f"{live_server}/therapeutics/adalimumab?baseline=0", wait_until="load")
    assert invalid is not None and invalid.status == 422
    assert page.locator("#therapeutic-reset").inner_text().strip() == "Reset"
    assert page.locator('[data-invalid-field="baseline"]').count() == 1
    assert page.locator("#invalid-fields").inner_text().strip() == "baseline"
    page.close()


def test_unavailable_snapshot_renders_retry(
    browser: Any, open_page: Any, live_server: str, unavailable: None
) -> None:
    """A failed shared snapshot gives 503 with Retry on both HTML routes."""
    page = page_for(browser, open_page, "light", viewport={"width": 390, "height": 844})
    for path in ("/therapeutics", "/therapeutics/adalimumab"):
        response = page.goto(f"{live_server}{path}", wait_until="load")
        assert response is not None and response.status == 503, path
        assert page.locator("#recovery-link").inner_text().strip() == "Retry"
        assert page.locator("#context-notice").is_visible()
    page.close()


# ---------------------------------------------------------------------------
# Rework regressions: real 44 x 44 hit areas, keyboard and touch at 390 px
# ---------------------------------------------------------------------------

PHONE = {"width": 390, "height": 844}
MIN_TOUCH = 44.0 - 0.5  # tolerate device-pixel rounding of a real 44 px box


def _boxes(page: Any, selector: str) -> list[dict[str, Any]]:
    return page.evaluate(
        """(selector) => [...document.querySelectorAll(selector)].map((el) => {
            const rect = el.getBoundingClientRect();
            return {
                text: (el.textContent || '').trim().slice(0, 24),
                width: rect.width,
                height: rect.height,
            };
        })""",
        selector,
    )


def _assert_hit_areas(page: Any, selector: str) -> None:
    boxes = _boxes(page, selector)
    assert boxes, f"no rendered element for {selector}"
    for box in boxes:
        assert box["width"] >= MIN_TOUCH and box["height"] >= MIN_TOUCH, (
            selector,
            box,
        )


def test_every_phone_control_and_link_reaches_a_real_44_pixel_target(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """Directory controls, results, labels, chips and recovery are 44 x 44 at 390."""
    page = page_for(browser, open_page, "light", viewport=PHONE)

    page.goto(f"{live_server}/therapeutics", wait_until="load")
    for selector in (
        "#primary-navigation a",
        "#directory-search input",
        "#directory-search button",
        "#directory-clear",
        "#directory-results a",
    ):
        _assert_hit_areas(page, selector)
    assert_no_horizontal_scroll(layout(page), "directory 44 px targets")
    page.close()

    page = page_for(browser, open_page, "light", viewport=PHONE)
    page.goto(
        f"{live_server}/therapeutics/adalimumab"
        "?product=PR_0003&baseline=1&year_from=2019&year_to=2021",
        wait_until="load",
    )
    assert page.locator("#exploratory-banner").is_visible()
    for selector in (
        "#primary-navigation a",
        "#therapeutic-search input",
        "#therapeutic-search button",
        "#therapeutic-filters select",
        "#therapeutic-filters input[type=number]",
        "#therapeutic-filters button",
        ".filter-check label",
        "#active-filters .filter-chip",
        "#therapeutic-filters .reset-link",
    ):
        _assert_hit_areas(page, selector)
    assert_no_horizontal_scroll(layout(page), "detail 44 px targets")
    page.close()

    page = page_for(browser, open_page, "light", viewport=PHONE)
    page.goto(f"{live_server}/therapeutics/adalimumab?year_to=2000", wait_until="load")
    _assert_hit_areas(page, "#therapeutic-reset")
    assert page.locator("#exploratory-banner").is_visible()
    page.close()

    page = page_for(browser, open_page, "light", viewport=PHONE)
    not_found = page.goto(f"{live_server}/therapeutics/unknown-molecule", wait_until="load")
    assert not_found is not None and not_found.status == 404
    _assert_hit_areas(page, "#recovery-link")
    page.close()


def test_phone_keyboard_activates_a_directory_result(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """A keyboard user can Tab to a result and Enter follows it to the detail page."""
    page = page_for(browser, open_page, "light", viewport=PHONE)
    page.goto(f"{live_server}/therapeutics", wait_until="load")
    focus_by_keyboard(page, "#directory-results a:first-child")
    with page.expect_navigation(wait_until="load"):
        page.keyboard.press("Enter")
    assert page.url.endswith("/therapeutics/adalimumab")
    assert page.locator("#therapeutic-name").inner_text().strip() == "Adalimumab"
    page.close()


def test_phone_touch_removes_the_year_chip_and_clears_the_banner(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """A real touch tap on the range chip drops both bounds and the R11 banner."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/adalimumab?year_to=2021", wait_until="load")
    assert page.locator("#exploratory-banner").is_visible()
    chip = page.locator('#active-filters .filter-chip[data-filter="year"]')
    assert chip.count() == 1
    _assert_hit_areas(page, '#active-filters .filter-chip[data-filter="year"]')

    with page.expect_navigation(wait_until="load"):
        chip.tap()
    assert page.url.endswith("/therapeutics/adalimumab")
    assert page.locator("#exploratory-banner").count() == 0
    assert page.locator("#therapeutic-ready").is_visible()
    page.close()
