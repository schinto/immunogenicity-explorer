"""Public browser coverage for the Spec 006 slice 1 Home and its navigation.

These tests cover only behaviour that is implemented and in scope for
checkpoint 1: the server-rendered Home at `/`, the exact five navigation
destinations, the no-script delivery and the legacy-query arrival at the
canonical cohort surface. Artwork paint, citation targets and Overview bundle
evidence belong to the later checkpoints and are not asserted here.

The pinned Chromium runner serves the controlled cohorts through the shared
`tests/frontend/conftest.py` fixtures; every request stays on the exact loopback
origin.
"""

from __future__ import annotations

from typing import Any

import pytest
from conftest import unavailable_page

pytestmark = pytest.mark.browser

#: The exact R2 primary navigation pairs, in document order.
EXPECTED_NAV = [
    ("Home", "/"),
    ("Overview", "/overview"),
    ("Cohorts", "/cohorts"),
    ("Therapeutics", "/therapeutics"),
    ("Methods", "/about/methods"),
]

NAV_SCRIPT = """() => [...document.querySelectorAll('#primary-navigation a')]
    .map((link) => ({
        text: link.textContent.trim(),
        href: link.getAttribute('href'),
        current: link.getAttribute('aria-current'),
    }))"""


def navigation(page: Any) -> list[dict[str, Any]]:
    """Return every primary-navigation link as text, href and current state."""
    return page.evaluate(NAV_SCRIPT)


def assert_exact_navigation(page: Any, label: str, current: str) -> None:
    """Assert the exact five pairs and exactly one route-correct current link."""
    observed = navigation(page)
    assert [(item["text"], item["href"]) for item in observed] == EXPECTED_NAV, label
    assert [item["text"] for item in observed if item["current"] == "page"] == [current], label


def test_no_script_home_serves_the_static_page_and_exact_navigation(
    browser: object, open_page: Any, live_server: str, loopback_guard: Any
) -> None:
    """Home is complete without JavaScript and never requests third parties."""
    page = open_page(
        browser,
        java_script_enabled=False,
        color_scheme="light",
        viewport={"width": 1440, "height": 900},
    )
    response = page.goto(f"{live_server}/", wait_until="load")

    assert response is not None and response.status == 200
    assert page.locator("h1").inner_text().strip() == "Explore clinical immunogenicity evidence"
    assert page.locator("script").count() == 0
    assert page.locator("#unavailable").count() == 0
    # Home stays Home: no cohort table and no dashboard mount are rendered.
    assert page.locator("#cohorts").count() == 0
    assert page.locator("#overview-dashboard").count() == 0
    assert page.locator('link[rel="stylesheet"]').get_attribute("href") == "/assets/explorer.css"
    assert_exact_navigation(page, "no-script Home", "Home")
    assert loopback_guard.blocked == [], loopback_guard.blocked


def test_home_action_and_task_links_reach_their_destinations(
    browser: object, open_page: Any, live_server: str
) -> None:
    """Each Home action and task link lands on its documented destination."""
    page = open_page(browser, color_scheme="light", viewport={"width": 1440, "height": 900})

    page.goto(f"{live_server}/", wait_until="load")
    page.click(".home-action-primary")
    page.wait_for_url(f"{live_server}/therapeutics")
    # The directory's own data state (ready or unavailable recovery) is not part
    # of this checkpoint; the shared shell, exact arrival and current link are.
    assert page.locator("#site-header").is_visible()
    assert page.locator("#main").count() == 1
    assert_exact_navigation(page, "Home action primary", "Therapeutics")

    page.goto(f"{live_server}/", wait_until="load")
    page.click(".home-action-secondary")
    page.wait_for_url(f"{live_server}/overview")
    assert page.locator("#overview-dashboard").count() == 1
    assert_exact_navigation(page, "Home action secondary", "Overview")

    page.goto(f"{live_server}/", wait_until="load")
    page.click('.home-task-list a[href="#ada"]')
    assert page.evaluate("() => location.pathname") == "/"
    assert page.evaluate("() => location.hash") == "#ada"
    assert page.locator("#ada").count() == 1

    page.goto(f"{live_server}/", wait_until="load")
    page.click('.home-task-list a[href="/cohorts"]')
    page.wait_for_selector("#cohorts tbody tr")
    assert page.url == f"{live_server}/cohorts"
    assert page.locator("#cohorts tbody tr").count() == 50
    assert_exact_navigation(page, "Home task cohorts", "Cohorts")

    page.goto(f"{live_server}/", wait_until="load")
    page.click('.home-task-list a[href="/about/methods"]')
    page.wait_for_selector("#methods-title")
    assert page.url == f"{live_server}/about/methods"
    assert_exact_navigation(page, "Home task methods", "Methods")


def test_home_is_independent_of_cohort_data(
    browser: object, open_page: Any, live_server: str
) -> None:
    """An unavailable cohort dependency leaves Home fully served."""
    page = unavailable_page(
        browser,
        open_page,
        "light",
        viewport={"width": 1440, "height": 900},
    )
    response = page.goto(f"{live_server}/", wait_until="load")

    assert response is not None and response.status == 200
    assert page.locator("h1").inner_text().strip() == "Explore clinical immunogenicity evidence"
    assert page.locator("#unavailable").count() == 0
    assert_exact_navigation(page, "Home without data", "Home")


def test_legacy_query_arrives_at_the_canonical_cohort_surface(
    browser: object, live_server: str
) -> None:
    """A legacy root query is transported to `/cohorts` with its state intact."""
    # A local context without the redirect-refusing guard: this journey is the
    # one 307 hop to the same loopback origin, not an egress attempt.
    context = browser.new_context(  # type: ignore[attr-defined]
        color_scheme="light", viewport={"width": 1440, "height": 900}
    )
    try:
        page = context.new_page()
        page.goto(f"{live_server}/?inn=deliberately&page=2", wait_until="load")

        assert page.url == f"{live_server}/cohorts?inn=deliberately&page=2"
        assert page.locator("#inn").input_value() == "deliberately"
        assert page.locator("#cohorts tbody tr").count() == 10
        assert_exact_navigation(page, "legacy query on cohorts", "Cohorts")
    finally:
        context.close()
