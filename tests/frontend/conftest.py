"""Fixtures for the spec 003 browser suites.

The pinned Playwright runner (spec 003, test gate placement) provides Chromium
and WebKit; these fixtures start the application on loopback with controlled
data only and open the profile viewports the suite needs. They are never
collected by the offline gate: `tests/frontend/` is outside default collection
and every test here is marked `browser`.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator

import pytest
import uvicorn

from ida.app import app, get_cohorts
from ida.models import Cohort

#: Values longer than a phone column, so reflow must wrap instead of clip.
LONG_INN = "An active substance with a deliberately long nonproprietary name"
LONG_INDICATION = "Inflammation and autoimmunity with a long clinical category label"
LONG_ROUTE = "Subcutaneous or intravenous administration over several treatment cycles"

#: Phone viewport of both emulated phone profiles.
PHONE_VIEWPORT = {"width": 390, "height": 844}

#: Emulated phone context options: a real touch surface is required for `.tap()`.
PHONE_CONTEXT = {
    "viewport": PHONE_VIEWPORT,
    "device_scale_factor": 3,
    "is_mobile": True,
    "has_touch": True,
}


def controlled_cohorts() -> list[Cohort]:
    """Return 60 measured cohorts; the first one has missing ADA values.

    Two pages are populated, so paging, a later empty page and the dash
    rendering of missing data are all reachable from the same controlled data.
    """
    cohorts = [
        Cohort(
            row_id="CT0000_A1_001",
            trial_id="CT0000",
            inn_name=LONG_INN,
            indication_category=LONG_INDICATION,
            route=LONG_ROUTE,
            n_analyzed=1234,
            n_ada_positive=None,
            ada_frequency_percent=None,
        )
    ]
    cohorts.extend(
        Cohort(
            row_id=f"CT{index:04d}_A1_001",
            trial_id=f"CT{index:04d}",
            inn_name=LONG_INN,
            indication_category=LONG_INDICATION,
            route=LONG_ROUTE,
            n_analyzed=1234,
            n_ada_positive=62.7,
            ada_frequency_percent=41.8,
        )
        for index in range(1, 60)
    )
    return cohorts


@pytest.fixture(scope="session")
def browser() -> Iterator[object]:
    """Launch the pinned Chromium once for the whole browser session."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        instance = playwright.chromium.launch()
        try:
            yield instance
        finally:
            instance.close()


@pytest.fixture(scope="session")
def live_server() -> Iterator[str]:
    """Serve the application on a loopback port with the controlled cohorts."""
    cohorts = controlled_cohorts()
    app.dependency_overrides[get_cohorts] = lambda: cohorts
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.01)
    assert server.started, "the loopback application did not start"
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=30)
        app.dependency_overrides.pop(get_cohorts, None)


@pytest.fixture
def phone_page(browser: object) -> Iterator[object]:
    """Return a touch-enabled page in the 390 x 844 phone profile, light scheme."""
    context = browser.new_context(**PHONE_CONTEXT)  # type: ignore[attr-defined]
    page = context.new_page()
    try:
        yield page
    finally:
        context.close()


@pytest.fixture
def phone_page_dark(browser: object) -> Iterator[object]:
    """Return a touch-enabled page in the 390 x 844 phone profile, dark scheme."""
    context = browser.new_context(  # type: ignore[attr-defined]
        **PHONE_CONTEXT,
        color_scheme="dark",
    )
    page = context.new_page()
    try:
        yield page
    finally:
        context.close()
