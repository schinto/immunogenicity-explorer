"""Browser coverage for the shared focus and vertical-viewport helper.

The helper `conftest.focus_and_wait_in_viewport` focuses one given element once
and then waits, with a 5,000 ms Playwright wait, until that same element is the
active element and its positive-height bounds lie entirely inside the vertical
viewport. WebKit performs the focus scroll asynchronously, so a measurement
taken right after `focus()` can race it.

Both cases below run on the real Chromium and WebKit of the pinned browser
matrix through the existing engine fixtures. The document of each case is
self-contained and served by `page.set_content`, so the tests make no external
request and need no product page.
"""

from __future__ import annotations

from typing import Any

import pytest
from conftest import engine_fixture, focus_and_wait_in_viewport

pytestmark = pytest.mark.browser

#: The two real engines of the pinned browser matrix.
ENGINES = ("chromium", "webkit")

#: Explicit viewport, so "inside the vertical viewport" has a known height.
VIEWPORT = {"width": 800, "height": 600}

POSITIVE_DOCUMENT = """<!doctype html>
<html lang="en">
  <head><title>Focus viewport fixture</title></head>
  <body style="margin: 0">
    <a id="top-link" href="#main">Top link</a>
    <div style="height: 2400px"></div>
    <div id="main">Main</div>
  </body>
</html>"""

NEGATIVE_DOCUMENT = """<!doctype html>
<html lang="en">
  <head><title>Focus viewport fixture</title></head>
  <body style="margin: 0">
    <a id="parked-link" href="#main"
       style="position: absolute; top: -200px; left: 0">Parked link</a>
    <div style="height: 400px"></div>
    <div id="main">Main</div>
  </body>
</html>"""

FOCUS_STATE_SCRIPT = """(element) => {
    const rect = element.getBoundingClientRect();
    return {
        focused: document.activeElement === element,
        id: element.id,
        top: rect.top,
        bottom: rect.bottom,
        height: rect.height,
        viewportHeight: window.innerHeight,
        scrollY: window.scrollY,
    };
}"""


def focus_state(element: Any) -> dict[str, Any]:
    """Return the focus identity and vertical bounds of one given DOM element."""
    return element.evaluate(FOCUS_STATE_SCRIPT)


@pytest.mark.parametrize("engine", ENGINES)
def test_focus_helper_reveals_the_same_link_inside_the_vertical_viewport(
    request: Any, open_page: Any, engine: str
) -> None:
    """A top link, focused from the page bottom, is the focused link inside the viewport."""
    engine_browser = engine_fixture(request, engine)
    page = open_page(engine_browser, viewport=dict(VIEWPORT))
    page.set_content(POSITIVE_DOCUMENT)

    # Test setup establishes the starting position: the document is scrolled to
    # its bottom, so the top link sits above the vertical viewport.
    page.evaluate("() => window.scrollTo(0, document.documentElement.scrollHeight)")
    page.wait_for_function(
        """() => {
            const link = document.querySelector('#top-link');
            return window.scrollY > 0 && link.getBoundingClientRect().bottom <= 0;
        }""",
        timeout=5000,
    )

    link = page.locator("#top-link")
    handle = link.element_handle()
    assert handle is not None, "the top link is not rendered"
    before = focus_state(handle)
    assert before["focused"] is False, before
    assert before["height"] > 0, before
    assert before["bottom"] <= 0, f"{engine}: the top link was already visible: {before}"

    focused = focus_and_wait_in_viewport(page, link)

    # Independently of the helper's wait, the very same node must be focused and
    # entirely inside the vertical viewport when the helper returns.
    after = focus_state(focused)
    assert after["id"] == "top-link", after
    assert after["focused"] is True, after
    active_id = page.evaluate("() => document.activeElement && document.activeElement.id")
    assert active_id == "top-link", f"{engine}: active element was {active_id!r}"
    assert after["height"] > 0, after
    assert after["top"] >= -0.5, after
    assert after["bottom"] <= after["viewportHeight"] + 0.5, after
    print(
        f"FOCUS VIEWPORT EVIDENCE {engine} browser={engine_browser.version} case=positive "
        f"before_bottom={before['bottom']:.1f} top={after['top']:.1f} "
        f"bottom={after['bottom']:.1f} viewport={after['viewportHeight']:.0f}"
    )


@pytest.mark.parametrize("engine", ENGINES)
def test_focus_helper_propagates_the_wait_timeout_for_a_link_outside_the_viewport(
    request: Any, open_page: Any, engine: str
) -> None:
    """A focused link parked outside the viewport keeps the helper waiting; it times out."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    engine_browser = engine_fixture(request, engine)
    page = open_page(engine_browser, viewport=dict(VIEWPORT))
    page.set_content(NEGATIVE_DOCUMENT)

    link = page.locator("#parked-link")
    handle = link.element_handle()
    assert handle is not None, "the parked link is not rendered"
    before = focus_state(handle)
    assert before["height"] > 0, before
    assert before["bottom"] <= 0, f"{engine}: the parked link was already visible: {before}"

    # The helper focuses once, cannot bring this link into the viewport (the
    # page cannot scroll above its origin) and must propagate its own wait
    # timeout instead of returning or retrying.
    with pytest.raises(PlaywrightTimeoutError) as excinfo:
        focus_and_wait_in_viewport(page, link)

    after = focus_state(handle)
    assert after["focused"] is True, after
    assert after["height"] > 0, after
    assert after["bottom"] <= 0, after
    assert after["scrollY"] == 0, after

    # The failure is the specific `wait_for_function` timeout of 5,000 ms, not a
    # locator or action timeout (Playwright's default action timeout is longer).
    message = str(excinfo.value)
    assert "Timeout 5000ms exceeded" in message, message
    assert "locator" not in message.lower(), message
    print(
        f"FOCUS VIEWPORT EVIDENCE {engine} browser={engine_browser.version} case=negative "
        f"focused={after['focused']} bottom={after['bottom']:.1f} scrollY={after['scrollY']}"
    )
