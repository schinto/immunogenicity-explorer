"""Fixtures and probes for the spec 003 browser suites.

The pinned Playwright runner (spec 003, test gate placement) provides Chromium
and WebKit. These fixtures start the application on loopback with controlled
data only and open the profile viewports the suite needs. They are never
collected by the offline gate: `tests/frontend/` is outside default collection
and every test here is marked `browser` or `image`.

The single loopback application is also the source of the HTML 503 page: a
request carrying the `x-ida-unavailable` header gets a dependency that raises
`DataUnavailableError`, exactly like an unreadable dataset. No product code is
changed for it, and browser contexts opt in through their own headers.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest
import uvicorn
from fastapi import Request

from ida.app import DataUnavailableError, app, get_cohorts
from ida.models import Cohort

#: Values longer than a phone column, so reflow must wrap instead of clip.
LONG_INN = "An active substance with a deliberately long nonproprietary name"
LONG_INDICATION = "Inflammation and autoimmunity with a long clinical category label"
LONG_ROUTE = "Subcutaneous or intravenous administration over several treatment cycles"

#: Pinned desktop profile of the spec 003 browser matrix.
DESKTOP_VIEWPORT = {"width": 1440, "height": 900}

#: Phone viewport of both emulated phone profiles.
PHONE_VIEWPORT = {"width": 390, "height": 844}

#: Emulated phone context options: a real touch surface is required for `.tap()`.
PHONE_CONTEXT = {
    "viewport": PHONE_VIEWPORT,
    "device_scale_factor": 3,
    "is_mobile": True,
    "has_touch": True,
}

#: Request header that turns the controlled dependency into an unavailable one.
UNAVAILABLE_HEADER = "x-ida-unavailable"

#: Every served asset of the manifest, in the order the stylesheet requests them.
MANIFEST_CSS = "/assets/explorer.css"
MANIFEST_FONTS = (
    "/assets/source-sans-3.woff2",
    "/assets/source-sans-3-italic.woff2",
    "/assets/jetbrains-mono-regular.woff2",
)
MANIFEST = (MANIFEST_CSS, *MANIFEST_FONTS)

#: The columns of the cohort table, in DOM order.
FIELD_LABELS = (
    "Trial ID",
    "Active substance",
    "Indication category",
    "Route",
    "Patients analyzed",
    "ADA+ patients",
    "ADA rate (%)",
)

#: Successful HTML states that the browser matrix assigns to every profile.
STATE_PATHS = {
    "default": "/",
    "filtered": "/?inn=deliberately",
    "paginated": "/?inn=deliberately&page=2",
    "empty-page-1": "/?inn=doesnotexist",
    "empty-later-page": "/?inn=deliberately&page=5",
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


def _controlled_dependency(request: Request) -> list[Cohort]:
    """Serve the controlled cohorts, or the unavailable state on request."""
    if request.headers.get(UNAVAILABLE_HEADER):
        raise DataUnavailableError("The cohort data is not available.")
    return controlled_cohorts()


@pytest.fixture(scope="session")
def playwright_session() -> Iterator[Any]:
    """Open one Playwright instance for both engines of the session.

    The sync API keeps its dispatcher loop running for as long as the context
    manager is open, so a second `sync_playwright()` in the same thread raises
    "It looks like you are using Playwright Sync API inside the asyncio loop".
    Chromium and WebKit must therefore share this single instance instead of
    nesting one context manager inside the other.
    """
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        yield playwright


@pytest.fixture(scope="session")
def browser(playwright_session: Any) -> Iterator[object]:
    """Launch the pinned Chromium once for the whole browser session."""
    instance = playwright_session.chromium.launch()
    try:
        yield instance
    finally:
        instance.close()


@pytest.fixture(scope="session")
def webkit_browser(playwright_session: Any) -> Iterator[object]:
    """Launch the pinned WebKit once; it serves the `iPhone 13` phone profile."""
    instance = playwright_session.webkit.launch()
    try:
        yield instance
    finally:
        instance.close()


@pytest.fixture(scope="session")
def live_server() -> Iterator[str]:
    """Serve the application on a loopback port with the controlled cohorts."""
    app.dependency_overrides[get_cohorts] = _controlled_dependency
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
def open_page() -> Iterator[Any]:
    """Return a factory that opens pages and closes their contexts afterwards.

    Tests pass the engine fixture, the viewport, a colour scheme and, for the
    503 page, the unavailable header, so every profile is explicit per test.
    """
    contexts: list[Any] = []

    def factory(engine: Any, **context_kwargs: Any) -> Any:
        context = engine.new_context(**context_kwargs)
        contexts.append(context)
        return context.new_page()

    try:
        yield factory
    finally:
        for context in contexts:
            context.close()


@pytest.fixture
def phone_page(browser: object) -> Iterator[object]:
    """Return a touch-enabled Chromium 390 x 844 phone page, light scheme."""
    context = browser.new_context(**PHONE_CONTEXT, color_scheme="light")  # type: ignore[attr-defined]
    page = context.new_page()
    try:
        yield page
    finally:
        context.close()


@pytest.fixture
def phone_page_dark(browser: object) -> Iterator[object]:
    """Return a touch-enabled Chromium 390 x 844 phone page, dark scheme."""
    context = browser.new_context(**PHONE_CONTEXT, color_scheme="dark")  # type: ignore[attr-defined]
    page = context.new_page()
    try:
        yield page
    finally:
        context.close()


def page_for(engine: Any, open_page: Any, scheme: str = "light", **extra: Any) -> Any:
    """Open one page in a fresh context of `engine` with the given scheme."""
    context_kwargs: dict[str, Any] = {"color_scheme": scheme}
    context_kwargs.update(extra)
    return open_page(engine, **context_kwargs)


def unavailable_page(engine: Any, open_page: Any, scheme: str = "light", **extra: Any) -> Any:
    """Open a page whose document request reaches the application's HTML 503 path."""
    context_kwargs: dict[str, Any] = {"extra_http_headers": {UNAVAILABLE_HEADER: "1"}}
    context_kwargs.update(extra)
    return page_for(engine, open_page, scheme, **context_kwargs)


# ---------------------------------------------------------------------------
# Layout and page probes
# ---------------------------------------------------------------------------


def goto(page: Any, url: str) -> None:
    """Navigate and wait for the load event."""
    page.goto(url, wait_until="load")


def wait_for_state(page: Any) -> None:
    """Wait until the server-rendered page has produced its table or empty state."""
    page.wait_for_function(
        """() => document.querySelector('#cohorts tbody tr')
            || document.querySelector('#empty')
            || document.querySelector('#unavailable')"""
    )


def query_params(page: Any) -> dict[str, str]:
    """Return the decoded query parameters of the current page URL."""
    return page.evaluate("() => Object.fromEntries(new URLSearchParams(window.location.search))")


LAYOUT_SCRIPT = """() => {
    const name = (element) => element.tagName.toLowerCase()
        + (element.id ? '#' + element.id : '');
    const clippedRoots = [];
    const head = document.querySelector('#cohorts thead');
    if (head) {
        const rect = head.getBoundingClientRect();
        const style = getComputedStyle(head);
        if (rect.width <= 1 && rect.height <= 1 && style.position === 'absolute'
            && (style.overflow === 'hidden' || style.clipPath !== 'none')) {
            clippedRoots.push(head);
        }
    }
    const inClipped = (element) => clippedRoots.some(
        (root) => element === root || root.contains(element));
    const offenders = [];
    const intrinsic = [];
    for (const element of document.body.querySelectorAll('*')) {
        const rect = element.getBoundingClientRect();
        if (rect.width === 0 && rect.height === 0) continue;
        if (inClipped(element)) continue;
        if (rect.right > window.innerWidth + 0.5 || rect.left < -0.5) {
            offenders.push(name(element));
        }
        if (element.clientWidth > 0 && element.scrollWidth > element.clientWidth + 1) {
            intrinsic.push(name(element));
        }
    }
    const meta = document.querySelector('meta[name="viewport"]');
    return {
        viewport: window.innerWidth,
        document: document.documentElement.scrollWidth,
        viewportTags: [...document.querySelectorAll('meta[name="viewport"]')]
            .map((tag) => tag.getAttribute('content')),
        meta: meta ? meta.getAttribute('content') : null,
        offenders,
        intrinsic,
        bodyBackground: getComputedStyle(document.body).backgroundColor,
        colorScheme: getComputedStyle(document.documentElement).colorScheme,
    };
}"""


def layout(page: Any) -> dict[str, Any]:
    """Return the actual viewport, document width and clipping/overflow offenders."""
    return page.evaluate(LAYOUT_SCRIPT)


SHELL_SELECTORS = (
    "#site-header",
    "#primary-navigation a",
    "#filters",
    "#inn",
    "#indication",
    "#route",
    "#filters button",
    "#total",
    "#context-notice",
    "#empty",
    "#empty-recovery",
    "#reset-filters",
    "#pagination",
    "#pagination a",
    "#footer",
    ".doi-link",
    "h1",
)


def shell_report(page: Any) -> dict[str, Any]:
    """Return viewport bounds and intrinsic overflow of the shell and controls only.

    At 320 CSS px the spec excludes table cells from the geometry gate, so this
    probe deliberately does not walk the `#cohorts` subtree.
    """
    return page.evaluate(
        """(selectors) => {
            const problems = [];
            for (const selector of selectors) {
                for (const element of document.querySelectorAll(selector)) {
                    const rect = element.getBoundingClientRect();
                    if (rect.width === 0 && rect.height === 0) continue;
                    if (rect.right > window.innerWidth + 0.5 || rect.left < -0.5) {
                        problems.push(selector + ': outside viewport');
                    }
                    if (element.clientWidth > 0
                        && element.scrollWidth > element.clientWidth + 1) {
                        problems.push(selector + ': intrinsic overflow');
                    }
                }
            }
            return {
                viewport: window.innerWidth,
                document: document.documentElement.scrollWidth,
                problems,
            };
        }""",
        list(SHELL_SELECTORS),
    )


def table_associations(page: Any) -> dict[str, Any]:
    """Return the seven DOM header ids and the resolved per-cell header labels."""
    return page.evaluate(
        """() => {
            const headers = [...document.querySelectorAll('#cohorts thead th')]
                .map((header) => ({id: header.id, text: header.textContent.trim()}));
            const rows = [...document.querySelectorAll('#cohorts tbody tr')];
            const cells = rows.length
                ? [...rows[0].querySelectorAll('td')].map((cell) => {
                    const header = document.getElementById(cell.getAttribute('headers'));
                    return header ? header.textContent.trim() : null;
                })
                : [];
            return {headers, cells, rows: rows.length};
        }"""
    )


def visible_labels(page: Any) -> list[dict[str, Any]]:
    """Return each first-row cell's computed decorative `::before` label."""
    return page.evaluate(
        """() => [...document.querySelectorAll('#cohorts tbody tr:first-child td')]
            .map((cell) => {
                const content = getComputedStyle(cell, '::before').content;
                const separator = content.indexOf(' / ');
                const visible = separator === -1 ? content : content.slice(0, separator);
                const alternative = separator === -1 ? null : content.slice(separator + 3);
                const unquote = (value) => value.replace(/^"|"$/g, '');
                return {
                    visible: unquote(visible),
                    alternative: alternative === null ? null : unquote(alternative),
                };
            })"""
    )


def focus_outline(page: Any, selector: str) -> dict[str, Any]:
    """Return the computed focus outline and the background behind its offset.

    A 2 px outline with a 3 px offset sits outside the control itself, so the
    adjacent colour is the effective background of the parent, not the
    control's own fill (a button filled with the accent colour has an accent
    outline, which is still visible against the surrounding panel).
    """
    return page.locator(selector).first.evaluate(
        """(element) => {
            const style = getComputedStyle(element);
            const parse = (value) => {
                const match = value.match(/rgba?\\(([^)]+)\\)/);
                if (!match) return null;
                const parts = match[1].split(',').map((part) => parseFloat(part.trim()));
                return {r: parts[0], g: parts[1], b: parts[2],
                        a: parts.length > 3 ? parts[3] : 1};
            };
            let current = element.parentElement;
            let background = {r: 255, g: 255, b: 255, a: 1};
            while (current) {
                const colour = parse(getComputedStyle(current).backgroundColor);
                if (colour && colour.a >= 0.99) {
                    background = colour;
                    break;
                }
                current = current.parentElement;
            }
            return {
                focusVisible: element.matches(':focus-visible'),
                outlineStyle: style.outlineStyle,
                outlineWidth: parseFloat(style.outlineWidth),
                outlineColor: style.outlineColor,
                background: `rgb(${background.r}, ${background.g}, ${background.b})`,
                fontSize: parseFloat(style.fontSize),
                fontWeight: style.fontWeight,
            };
        }"""
    )


def focus_by_keyboard(page: Any, selector: str, limit: int = 60) -> None:
    """Press Tab until the first match of `selector` holds focus."""
    for _ in range(limit):
        page.keyboard.press("Tab")
        matched = page.evaluate(
            """(selector) => {
                const element = document.activeElement;
                return Boolean(element && element.matches(selector));
            }""",
            selector,
        )
        if matched:
            return
    raise AssertionError(f"tab order never reached {selector}")


# ---------------------------------------------------------------------------
# Colour and contrast
# ---------------------------------------------------------------------------

TEXT_PROBES = (
    "h1",
    "#primary-navigation a",
    "#filters label",
    "#filters input",
    "#filters button",
    "#total",
    "#context-notice",
    "#footer p",
    ".doi-link",
    "#pagination a",
    "#reset-filters",
    "#empty",
    "#unavailable",
    "#cohorts th",
    "#cohorts td:nth-child(1)",
    "#cohorts td:nth-child(2)",
    "#cohorts td:nth-child(3)",
    "#cohorts td:nth-child(5)",
    "#cohorts td:nth-child(7)",
)


def colour_audit(page: Any) -> list[dict[str, Any]]:
    """Return foreground, effective background and type size of visible text."""
    return page.evaluate(
        """(selectors) => {
            const parse = (value) => {
                const match = value.match(/rgba?\\(([^)]+)\\)/);
                if (!match) return null;
                const parts = match[1].split(',').map((part) => parseFloat(part.trim()));
                return {r: parts[0], g: parts[1], b: parts[2],
                        a: parts.length > 3 ? parts[3] : 1};
            };
            const effective = (element) => {
                let current = element;
                while (current) {
                    const colour = parse(getComputedStyle(current).backgroundColor);
                    if (colour && colour.a >= 0.99) return colour;
                    current = current.parentElement;
                }
                return {r: 255, g: 255, b: 255, a: 1};
            };
            const samples = [];
            for (const selector of selectors) {
                for (const element of document.querySelectorAll(selector)) {
                    const rect = element.getBoundingClientRect();
                    if (rect.width === 0 || rect.height === 0) continue;
                    const tag = element.tagName.toLowerCase();
                    let text = (element.innerText || '').trim();
                    if (!text && (tag === 'input' || tag === 'textarea')) {
                        text = element.getAttribute('placeholder') || '';
                    }
                    if (!text) continue;
                    const style = getComputedStyle(element);
                    const colour = parse(style.color);
                    if (!colour) continue;
                    samples.push({
                        selector,
                        text: text.slice(0, 40),
                        foreground: colour,
                        background: effective(element),
                        fontSize: parseFloat(style.fontSize),
                        fontWeight: style.fontWeight,
                    });
                }
            }
            return samples;
        }""",
        list(TEXT_PROBES),
    )


def relative_luminance(colour: dict[str, float]) -> float:
    """Return WCAG relative luminance for an opaque sRGB colour."""

    def channel(value: float) -> float:
        value /= 255.0
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    return (
        0.2126 * channel(colour["r"])
        + 0.7152 * channel(colour["g"])
        + 0.0722 * channel(colour["b"])
    )


def contrast_ratio(first: dict[str, float], second: dict[str, float]) -> float:
    """Return the WCAG contrast ratio of two opaque sRGB colours."""
    lighter, darker = sorted((relative_luminance(first), relative_luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def is_large_text(sample: dict[str, Any]) -> bool:
    """Return whether WCAG treats the sample as large text."""
    size = sample["fontSize"]
    weight = int(sample["fontWeight"].split()[0]) if sample["fontWeight"] else 400
    return size >= 24 or (size >= 18.66 and weight >= 700)


def assert_text_contrast(samples: list[dict[str, Any]]) -> None:
    """Assert 4.5:1 for normal text and 3:1 for large text on every sample."""
    assert samples, "the colour audit found no visible text"
    failures = []
    for sample in samples:
        ratio = contrast_ratio(sample["foreground"], sample["background"])
        required = 3.0 if is_large_text(sample) else 4.5
        if ratio + 0.01 < required:
            failures.append(
                f"{sample['selector']} {sample['text']!r}: {ratio:.2f}:1 < {required}:1"
            )
    assert failures == [], "contrast failures:\n" + "\n".join(failures)


def assert_no_horizontal_scroll(report: dict[str, Any], label: str) -> None:
    """Assert the document and every content region stay inside the viewport."""
    assert report["document"] <= report["viewport"], (
        f"{label} scrolls horizontally: {report['offenders']}"
    )
    assert report["offenders"] == [], f"{label} puts elements outside the viewport"
    assert report["intrinsic"] == [], f"{label} clips a nested content region"


def assert_viewport_metadata(report: dict[str, Any], width: int) -> None:
    """Assert one non-limiting viewport tag and the expected layout width."""
    assert report["viewportTags"] == ["width=device-width, initial-scale=1"], (
        f"unexpected viewport metadata: {report['viewportTags']}"
    )
    assert report["viewport"] == width, (
        f"the profile renders {report['viewport']} CSS px, expected {width}"
    )


def accessible_names(page: Any) -> dict[str, str]:
    """Return the user-facing name of every required control."""
    return page.evaluate(
        """() => {
            const nameOf = (element) => {
                if (!element) return null;
                if (element.id && element.labels && element.labels.length) {
                    return [...element.labels].map((label) => label.textContent.trim()).join(' ');
                }
                return (element.getAttribute('aria-label')
                    || element.textContent || '').trim();
            };
            const pick = (selector) => nameOf(document.querySelector(selector));
            return {
                navigation: pick('#primary-navigation a'),
                inn: nameOf(document.querySelector('#filters input[name="inn"]')),
                indication: nameOf(document.querySelector('#filters input[name="indication"]')),
                route: nameOf(document.querySelector('#filters input[name="route"]')),
                submit: pick('#filters button'),
                doi: pick('.doi-link'),
                pagination: [...document.querySelectorAll('#pagination a')]
                    .map((link) => link.textContent.trim()),
                reset: pick('#reset-filters'),
            };
        }"""
    )


PHONE_PROFILES = {"chromium": "browser", "webkit": "webkit_browser"}


def engine_fixture(request: Any, engine: str) -> Any:
    """Return the session browser fixture for a matrix engine name."""
    return request.getfixturevalue(PHONE_PROFILES[engine])


def page_is_503(page: Any) -> bool:
    """Return whether the loaded document is the HTML 503 page."""
    return page.evaluate("() => Boolean(document.querySelector('#unavailable'))")


def url_pattern(suffix: str) -> re.Pattern[str]:
    """Return a loopback URL pattern for the given path and query."""
    return re.compile(r"^http://127\.0\.0\.1:\d+" + re.escape(suffix) + r"$")
