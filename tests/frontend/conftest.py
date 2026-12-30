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

import base64
import json
import re
import threading
import time
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit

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

#: The named device descriptors of the pinned matrix (spec 003 profile table).
PIXEL_7_DEVICE = "Pixel 7"
IPHONE_13_DEVICE = "iPhone 13"
PROFILE_DEVICES = {"chromium": PIXEL_7_DEVICE, "webkit": IPHONE_13_DEVICE}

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
    "Trial arm",
    "Timepoint",
    "Assessment through (days)",
    "Patients analyzed",
    "ADA+ patients",
    "ADA rate (%)",
    "Details",
)

#: Successful HTML states that the browser matrix assigns to every profile.
STATE_PATHS = {
    "default": "/cohorts",
    "filtered": "/cohorts?inn=deliberately",
    "paginated": "/cohorts?inn=deliberately&page=2",
    "empty-page-1": "/cohorts?inn=doesnotexist",
    "empty-later-page": "/cohorts?inn=deliberately&page=5",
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


def is_exact_loopback(url: str, origin: str) -> bool:
    """Return whether `url` has exactly the scheme, host and port of `origin`.

    A plain string prefix is not enough: `http://127.0.0.1:<port>@other-host`
    also starts with the origin string but addresses another origin, because
    the part before `@` is user information.
    """
    approved = urlsplit(origin)
    try:
        candidate = urlsplit(url)
        port = candidate.port
    except ValueError:
        return False
    return (
        candidate.scheme == approved.scheme
        and candidate.hostname == approved.hostname
        and port == approved.port
        and candidate.username is None
        and candidate.password is None
    )


def _route_is_closing(error: Exception) -> bool:
    """Return whether a route failed only because its page or context closed."""
    message = str(error).lower()
    return any(
        token in message
        for token in (
            "disposed",
            "target closed",
            "route is already handled",
            "browser has been closed",
        )
    )


def _abort_route(route: Any) -> None:
    """Abort a route, tolerating a page that closed while the handler ran."""
    try:
        route.abort("blockedbyclient")
    except Exception as error:
        if not _route_is_closing(error):
            raise


class LoopbackGuard:
    """Block every request outside one exact loopback origin before egress.

    Approved requests are fetched with redirect following disabled and only a
    non-redirect response is fulfilled. A routing handler that merely called
    `route.continue_()` would let the browser follow a loopback redirect to a
    second origin without invoking the handler again, so the redirect would
    already have left the browser before the inventory noticed it.
    """

    def __init__(self, origin: str) -> None:
        self.origin = origin
        self.blocked: list[dict[str, str]] = []

    def reset(self) -> None:
        """Forget earlier blocked requests before one test probes the guard."""
        self.blocked.clear()

    def install(self, context: Any) -> None:
        """Guard every request of `context`."""
        context.route("**/*", self.handle)

    def handle(self, route: Any) -> None:
        """Abort unapproved origins and redirects; fulfil approved responses."""
        request = route.request
        if not is_exact_loopback(request.url, self.origin):
            self.blocked.append(
                {"url": request.url, "type": request.resource_type, "reason": "origin"}
            )
            _abort_route(route)
            return
        try:
            response = route.fetch(max_redirects=0)
        except Exception as error:  # the guard must fail closed on a broken fetch
            if _route_is_closing(error):
                return
            self.blocked.append(
                {"url": request.url, "type": request.resource_type, "reason": f"error: {error}"}
            )
            _abort_route(route)
            return
        if 300 <= response.status < 400 or response.headers.get("location"):
            self.blocked.append(
                {"url": request.url, "type": request.resource_type, "reason": "redirect"}
            )
            _abort_route(route)
            return
        try:
            route.fulfill(response=response)
        except Exception as error:
            # A context may close while a late font request is still in flight;
            # that is teardown noise, not an unguarded request.
            if not _route_is_closing(error):
                self.blocked.append(
                    {"url": request.url, "type": request.resource_type, "reason": f"error: {error}"}
                )


@pytest.fixture
def loopback_guard(live_server: str) -> LoopbackGuard:
    """Return the exact-origin, redirect-refusing guard of the test contexts."""
    return LoopbackGuard(live_server)


@pytest.fixture
def open_page(live_server: str, loopback_guard: LoopbackGuard) -> Iterator[Any]:
    """Return a factory that opens pages and closes their contexts afterwards.

    Tests pass the engine fixture, the viewport, a colour scheme and, for the
    503 page, the unavailable header, so every profile is explicit per test.
    Every context is guarded to the exact loopback origin before any request.
    """
    contexts: list[Any] = []

    def factory(engine: Any, **context_kwargs: Any) -> Any:
        context = engine.new_context(**context_kwargs)
        loopback_guard.install(context)
        contexts.append(context)
        return context.new_page()

    try:
        yield factory
    finally:
        for context in contexts:
            context.close()


def phone_context(
    playwright: Any, engine: str, scheme: str = "light", **extra: Any
) -> dict[str, Any]:
    """Return the named device descriptor of `engine` at the pinned 390 x 844 viewport.

    The descriptor supplies the engine's real `Pixel 7` or `iPhone 13` user
    agent, device scale factor and touch support; the viewport is overridden to
    the 390 x 844 portrait size pinned by spec 003.
    """
    options = dict(playwright.devices[PROFILE_DEVICES[engine]])
    options.pop("default_browser_type", None)
    options["viewport"] = dict(PHONE_VIEWPORT)
    options["color_scheme"] = scheme
    options.update(extra)
    return options


def phone_page_for(
    engine: Any,
    playwright: Any,
    open_page: Any,
    engine_name: str,
    scheme: str = "light",
    unavailable: bool = False,
    **extra: Any,
) -> Any:
    """Open a named-profile phone page in a fresh context of `engine`."""
    options = phone_context(playwright, engine_name, scheme, **extra)
    if unavailable:
        options["extra_http_headers"] = {UNAVAILABLE_HEADER: "1"}
    return open_page(engine, **options)


def profile_report(page: Any, engine: str, browser_version: str, scheme: str) -> dict[str, Any]:
    """Return and print the actual browser, viewport and scheme of one profile page."""
    observed = page.evaluate(
        """() => ({
            userAgent: navigator.userAgent,
            width: window.innerWidth,
            height: window.innerHeight,
            mediaScheme: window.matchMedia('(prefers-color-scheme: dark)').matches
                ? 'dark' : 'light',
            cssColorScheme: getComputedStyle(document.documentElement).colorScheme,
            devicePixelRatio: window.devicePixelRatio,
        })"""
    )
    report = {
        "engine": engine,
        "device": PROFILE_DEVICES[engine],
        "browserVersion": browser_version,
        "requestedScheme": scheme,
        **observed,
    }
    print("PROFILE " + json.dumps(report, sort_keys=True))
    return report


@pytest.fixture
def phone_page(
    playwright_session: Any, browser: object, loopback_guard: LoopbackGuard
) -> Iterator[object]:
    """Return a named `Pixel 7` Chromium 390 x 844 page in the light scheme."""
    context = browser.new_context(  # type: ignore[attr-defined]
        **phone_context(playwright_session, "chromium", "light")
    )
    loopback_guard.install(context)
    page = context.new_page()
    try:
        yield page
    finally:
        context.close()


@pytest.fixture
def phone_page_dark(
    playwright_session: Any, browser: object, loopback_guard: LoopbackGuard
) -> Iterator[object]:
    """Return a named `Pixel 7` Chromium 390 x 844 page in the dark scheme."""
    context = browser.new_context(  # type: ignore[attr-defined]
        **phone_context(playwright_session, "chromium", "dark")
    )
    loopback_guard.install(context)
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
    """Return the seven DOM header ids and the resolved header labels of every row."""
    return page.evaluate(
        """() => {
            const headers = [...document.querySelectorAll('#cohorts thead th')]
                .map((header) => ({id: header.id, text: header.textContent.trim()}));
            const rows = [...document.querySelectorAll('#cohorts tbody tr')];
            const resolved = (row) => [...row.querySelectorAll('td')].map((cell) => {
                const header = document.getElementById(cell.getAttribute('headers'));
                return header ? header.textContent.trim() : null;
            });
            return {
                headers,
                cells: rows.length ? resolved(rows[0]) : [],
                rowCells: rows.map(resolved),
                rows: rows.length,
            };
        }"""
    )


def visible_labels(page: Any) -> list[list[dict[str, Any]]]:
    """Return each rendered row's decorative `::before` labels and render state.

    Computed `content` alone does not prove a label is painted: `display: none`
    or `visibility: hidden` leaves the computed text intact. Every label is
    therefore probed twice: its computed display/visibility/opacity, and
    whether removing it actually shrinks the cell box. The second probe forces
    the cell to its content height first (`align-self: start`), because as a
    grid item it would otherwise stretch to the tallest cell of its row and
    hide the difference.
    """
    return page.evaluate(
        """() => {
            const rows = [...document.querySelectorAll('#cohorts tbody tr')];
            const cells = rows.map((row) => [...row.querySelectorAll('td')]);
            const all = cells.flat();
            const style = document.createElement('style');
            style.textContent = `
                #cohorts tbody td.label-probe { align-self: start !important; }
                #cohorts tbody td.label-probe.label-probe-off::before {
                    content: none !important;
                    display: none !important;
                }`;
            document.head.appendChild(style);
            for (const cell of all) cell.classList.add('label-probe');
            const heights = () => cells.map((row) => row.map(
                (cell) => cell.getBoundingClientRect().height));
            const base = heights();
            for (const cell of all) cell.classList.add('label-probe-off');
            const without = heights();
            for (const cell of all) cell.classList.remove('label-probe', 'label-probe-off');
            document.head.removeChild(style);

            const parseContent = (content) => {
                const separator = content.indexOf(' / ');
                const visible = separator === -1 ? content : content.slice(0, separator);
                const alternative = separator === -1 ? null : content.slice(separator + 3);
                const unquote = (value) => value.replace(/^"|"$/g, '');
                return {
                    visible: unquote(visible),
                    alternative: alternative === null ? null : unquote(alternative),
                };
            };
            return cells.map((row, rowIndex) => row.map((cell, columnIndex) => {
                const pseudo = getComputedStyle(cell, '::before');
                const content = parseContent(pseudo.content);
                const styled = pseudo.content !== 'none' && pseudo.content !== 'normal'
                    && pseudo.display !== 'none' && pseudo.display !== 'contents'
                    && pseudo.visibility !== 'hidden' && pseudo.visibility !== 'collapse'
                    && parseFloat(pseudo.opacity || '1') > 0.01
                    && parseFloat(pseudo.fontSize) > 0;
                const heightDelta = base[rowIndex][columnIndex]
                    - without[rowIndex][columnIndex];
                return {
                    ...content,
                    display: pseudo.display,
                    visibility: pseudo.visibility,
                    heightDelta,
                    rendered: styled && heightDelta > 0.5,
                };
            }));
        }"""
    )


PAINT_BAND_HEIGHT = 800


def label_paint(page: Any) -> list[list[bool]]:
    """Return the per-field paint evidence of every rendered row's generated labels.

    Computed styles and height deltas cannot see a `clip-path` that clips a
    label to nothing while its box still occupies layout, and a per-row Boolean
    cannot see one clipped field next to six painted siblings. This probe
    therefore compares painted pixels per cell: one screenshot before and one
    after hiding every generated `::before` label with `visibility: hidden`,
    which removes the paint but keeps the layout identical. The difference is
    measured inside each cell's own box, so only a label that actually reaches
    the screen on that field counts.

    The page is captured in row-aligned bands of at most `PAINT_BAND_HEIGHT`
    CSS px, because a 50-row phone page at a device scale factor of 3 exceeds
    the engine's maximum screenshot dimension. The pixel comparison runs in the
    page against an offscreen canvas, so it needs no image library of its own.
    """
    probe = page.evaluate(
        """() => {
            const rows = [...document.querySelectorAll('#cohorts tbody tr')];
            window.scrollTo(0, 0);
            return {
                width: window.innerWidth,
                viewportHeight: window.innerHeight,
                scrollHeight: document.documentElement.scrollHeight,
                rows: rows.map((row) => {
                    const cells = [...row.querySelectorAll('td')].map((cell) => {
                        const rect = cell.getBoundingClientRect();
                        return {
                            x: rect.left + window.scrollX,
                            y: rect.top + window.scrollY,
                            width: rect.width,
                            height: rect.height,
                        };
                    });
                    return {
                        top: Math.min(...cells.map((cell) => cell.y)),
                        bottom: Math.max(...cells.map((cell) => cell.y + cell.height)),
                        cells,
                    };
                }),
            };
        }"""
    )
    if not probe["rows"]:
        return []
    bands: list[dict[str, Any]] = []
    for row in probe["rows"]:
        if bands and row["bottom"] - bands[-1]["top"] <= PAINT_BAND_HEIGHT:
            bands[-1]["bottom"] = max(bands[-1]["bottom"], row["bottom"])
            bands[-1]["rows"].append(row)
        else:
            bands.append({"top": row["top"], "bottom": row["bottom"], "rows": [row]})
    offsets = []
    for band in bands:
        scroll_height = probe["scrollHeight"]
        viewport_height = probe["viewportHeight"]
        limit = max(0, scroll_height - viewport_height)
        offsets.append(max(0, min(band["top"], limit)))

    def shot(offset: float) -> tuple[bytes, dict[str, float]]:
        page.evaluate("(top) => window.scrollTo(0, top)", offset)
        return page.screenshot(animations="disabled"), {
            "x": 0,
            "y": offset,
            "width": probe["width"],
            "height": probe["viewportHeight"],
        }

    before = [shot(offset) for offset in offsets]
    handle = page.add_style_tag(
        content="#cohorts tbody td::before { visibility: hidden !important; }"
    )
    try:
        after = [shot(offset) for offset in offsets]
    finally:
        handle.evaluate("(node) => node.remove()")
    painted: list[list[bool]] = []
    for band, (with_labels, viewport), (without_labels, _) in zip(
        bands, before, after, strict=True
    ):
        rects = [
            [
                {
                    "x": cell["x"] - viewport["x"],
                    "y": cell["y"] - viewport["y"],
                    "width": cell["width"],
                    "height": cell["height"],
                }
                for cell in row["cells"]
            ]
            for row in band["rows"]
        ]
        painted.extend(
            page.evaluate(
                """async (payload) => {
                    const load = (src) => new Promise((resolve, reject) => {
                        const image = new Image();
                        image.onload = () => resolve(image);
                        image.onerror = () => reject(
                            new Error('paint probe could not decode a screenshot')
                        );
                        image.src = src;
                    });
                    const [withLabels, withoutLabels] = await Promise.all([
                        load(payload.before),
                        load(payload.after),
                    ]);
                    const canvas = document.createElement('canvas');
                    canvas.width = withLabels.width;
                    canvas.height = withLabels.height;
                    const context = canvas.getContext('2d');
                    context.drawImage(withLabels, 0, 0);
                    const first = context.getImageData(0, 0, canvas.width, canvas.height);
                    context.clearRect(0, 0, canvas.width, canvas.height);
                    context.drawImage(withoutLabels, 0, 0);
                    const second = context.getImageData(0, 0, canvas.width, canvas.height);
                    const scale = withLabels.width / payload.width;
                    const changed = (rect) => {
                        const left = Math.max(0, Math.floor(rect.x * scale));
                        const top = Math.max(0, Math.floor(rect.y * scale));
                        const right = Math.min(
                            canvas.width, Math.ceil((rect.x + rect.width) * scale)
                        );
                        const bottom = Math.min(
                            canvas.height, Math.ceil((rect.y + rect.height) * scale)
                        );
                        let count = 0;
                        for (let y = top; y < bottom; y += 1) {
                            for (let x = left; x < right; x += 1) {
                                const index = (y * canvas.width + x) * 4;
                                const difference = Math.max(
                                    Math.abs(first.data[index] - second.data[index]),
                                    Math.abs(first.data[index + 1] - second.data[index + 1]),
                                    Math.abs(first.data[index + 2] - second.data[index + 2]),
                                );
                                if (difference > 24) count += 1;
                            }
                        }
                        return count > 20;
                    };
                    return payload.rects.map((row) => row.map((rect) => changed(rect)));
                }""",
                {
                    "before": "data:image/png;base64,"
                    + base64.b64encode(with_labels).decode("ascii"),
                    "after": "data:image/png;base64,"
                    + base64.b64encode(without_labels).decode("ascii"),
                    "rects": rects,
                    "width": viewport["width"],
                },
            )
        )
    return painted


def assert_rendered_labels(
    labels: list[list[dict[str, Any]]],
    label: str = "labels",
    painted: list[list[bool]] | None = None,
) -> None:
    """Assert every cell of every rendered row paints its generated field label.

    `painted`, when supplied, is the per-field paint evidence from
    `label_paint`: a field whose pixels are unchanged without its label is
    rejected even when computed content and layout contribution survive, and a
    painted sibling cannot mask it.
    """
    assert labels, f"{label}: no rendered rows were measured"
    if painted is not None:
        assert len(painted) == len(labels), (
            f"{label}: paint rows {len(painted)} do not match label rows {len(labels)}"
        )
    for row_index, row_labels in enumerate(labels, start=1):
        assert len(row_labels) == len(FIELD_LABELS), (
            f"{label} row {row_index}: expected {len(FIELD_LABELS)} cells, found {len(row_labels)}"
        )
        row_paint = painted[row_index - 1] if painted is not None else None
        if row_paint is not None:
            assert len(row_paint) == len(row_labels), (
                f"{label} row {row_index}: paint fields {len(row_paint)} "
                f"do not match label fields {len(row_labels)}"
            )
        for column_index, cell in enumerate(row_labels):
            if row_paint is not None:
                assert row_paint[column_index], (
                    f"{label} row {row_index} column {column_index + 1} label "
                    f"{cell['visible']!r} is not painted: {cell}"
                )
            assert cell["rendered"], (
                f"{label} row {row_index} column {column_index + 1} label "
                f"{cell['visible']!r} is not rendered: {cell}"
            )


def table_header_exposure(page: Any) -> dict[str, Any]:
    """Return the engine's accessibility snapshot of the header row and first data row.

    `aria_snapshot()` reads the browser's own accessibility tree, so the header
    and cell roles below are engine evidence, not a DOM re-implementation. The
    snapshot's `columnheader`/`cell` names are the resolved accessible names.
    """
    rows = page.locator("#cohorts tbody tr").count()
    return {
        "headers": page.locator("#cohorts thead tr").aria_snapshot(),
        "row": page.locator("#cohorts tbody tr").first.aria_snapshot() if rows else None,
        "rows": rows,
    }


def aria_names(snapshot: str) -> list[dict[str, str]]:
    """Return role/name pairs of the nodes of an ARIA snapshot in document order.

    Playwright's serializer single-quotes a node key that contains a colon
    followed by a space, so a link named `Project notes: ...` appears as
    `- 'link "Project notes: ..."'`. Only the surrounding YAML key quoting is
    removed here, with its `''` escape decoded, before the unchanged role/name
    pattern runs. Unquoted keys are read exactly as before, in the same order.
    """
    nodes = []
    for line in snapshot.splitlines():
        stripped = line.strip()
        if not stripped.startswith("- "):
            continue
        node = stripped[2:]
        if node.startswith("'"):
            unquoted: list[str] = []
            index = 1
            while index < len(node):
                character = node[index]
                if character == "'":
                    if node[index + 1 : index + 2] == "'":
                        unquoted.append("'")
                        index += 2
                        continue
                    node = "".join(unquoted) + node[index + 1 :]
                    break
                unquoted.append(character)
                index += 1
        match = re.match(r'^(?P<role>[a-z]+)(?: "(?P<name>[^"]*)")?', node)
        if match:
            nodes.append({"role": match.group("role"), "name": match.group("name") or ""})
    return nodes


def row_cell_geometry(page: Any) -> list[list[dict[str, Any]]]:
    """Return every rendered row's cell rectangles, row bounds and scroll overflow."""
    return page.evaluate(
        """() => [...document.querySelectorAll('#cohorts tbody tr')].map((row) => {
            const rowRect = row.getBoundingClientRect();
            return [...row.querySelectorAll('td')].map((cell) => {
                const rect = cell.getBoundingClientRect();
                return {
                    left: rect.left, right: rect.right, top: rect.top, bottom: rect.bottom,
                    width: rect.width, height: rect.height,
                    rowLeft: rowRect.left, rowRight: rowRect.right,
                    rowTop: rowRect.top, rowBottom: rowRect.bottom,
                    scrollWidth: cell.scrollWidth, clientWidth: cell.clientWidth,
                    scrollHeight: cell.scrollHeight, clientHeight: cell.clientHeight,
                };
            });
        })"""
    )


def assert_cells_inside_row_without_overlap(
    geometry: list[dict[str, Any]], label: str = "row"
) -> None:
    """Assert the seven cells of one row stay inside it and no two cells overlap."""
    assert len(geometry) == 11, f"{label}: expected eleven cells, found {len(geometry)}"
    for index, cell in enumerate(geometry):
        assert cell["left"] >= cell["rowLeft"] - 0.5, f"{label}: cell {index + 1} leaves its row"
        assert cell["right"] <= cell["rowRight"] + 0.5, f"{label}: cell {index + 1} leaves its row"
        assert cell["top"] >= cell["rowTop"] - 0.5, f"{label}: cell {index + 1} leaves its row"
        assert cell["bottom"] <= cell["rowBottom"] + 0.5, (
            f"{label}: cell {index + 1} leaves its row"
        )
        assert cell["scrollWidth"] <= cell["clientWidth"] + 1, (
            f"{label}: cell {index + 1} clips "
            f"{cell['scrollWidth']} px into {cell['clientWidth']} px"
        )
        assert cell["scrollHeight"] <= cell["clientHeight"] + 1, (
            f"{label}: cell {index + 1} clips "
            f"{cell['scrollHeight']} px into {cell['clientHeight']} px"
        )
    for first in range(len(geometry)):
        for second in range(first + 1, len(geometry)):
            a, b = geometry[first], geometry[second]
            overlap = (
                a["left"] < b["right"] - 0.5
                and b["left"] < a["right"] - 0.5
                and a["top"] < b["bottom"] - 0.5
                and b["top"] < a["bottom"] - 0.5
            )
            assert not overlap, f"{label}: cells {first + 1} and {second + 1} overlap: {a} {b}"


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


def focus_and_wait_in_viewport(page: Any, locator: Any) -> Any:
    """Focus `locator` once and wait until that same element is focused and in view.

    WebKit reveals the focused element with its own asynchronous scroll, so a
    measurement taken right after `focus()` races that scroll. This helper
    focuses exactly once and never scrolls, retries, sleeps or suppresses the
    timeout: it waits up to 5,000 ms until the given element itself is the
    active element (identity, not whatever happens to hold focus) and its
    positive-height bounds lie entirely inside the vertical viewport, and it
    lets a Playwright wait timeout propagate to the caller. Returns the focused
    element handle, so a test can assert the same node afterwards.
    """
    element = locator.element_handle()
    assert element is not None, f"{locator} has no DOM element to focus"
    element.evaluate("(node) => node.focus()")
    page.wait_for_function(
        """(element) => {
            if (document.activeElement !== element) return false;
            const rect = element.getBoundingClientRect();
            return rect.height > 0
                && rect.top >= -0.5
                && rect.bottom <= window.innerHeight + 0.5;
        }""",
        arg=element,
        timeout=5000,
    )
    return element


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
    "#filters select",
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
    '#cohorts td[headers="col-indication-category"]',
    '#cohorts td[headers="col-patients-analyzed"]',
    '#cohorts td[headers="col-ada-rate"]',
)


def colour_audit(page: Any) -> list[dict[str, Any]]:
    """Return foreground, effective background and type size of visible text.

    Placeholder samples use the computed `::placeholder` colour. WebKitGTK does
    not always resolve that pseudo-element, so the spec's computed
    `--text-placeholder` token is the fallback; the sample records which source
    produced the colour so the evidence stays explicit.
    """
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
                    let colourSource = 'text';
                    const style = getComputedStyle(element);
                    let colour = parse(style.color);
                    if (!text && (tag === 'input' || tag === 'textarea')) {
                        text = element.getAttribute('placeholder') || '';
                        if (text) {
                            let pseudo = null;
                            try {
                                pseudo = getComputedStyle(element, '::placeholder');
                            } catch (error) {
                                pseudo = null;
                            }
                            const placeholder = pseudo ? parse(pseudo.color) : null;
                            const sameAsElement = placeholder && colour
                                && placeholder.r === colour.r && placeholder.g === colour.g
                                && placeholder.b === colour.b;
                            if (placeholder && placeholder.a > 0.01 && !sameAsElement) {
                                colour = placeholder;
                                colourSource = 'placeholder-pseudo';
                            } else {
                                const token = getComputedStyle(document.documentElement)
                                    .getPropertyValue('--text-placeholder').trim();
                                const fallback = parse(token);
                                if (fallback) {
                                    colour = fallback;
                                    colourSource = 'placeholder-token';
                                }
                            }
                        }
                    }
                    if (!text || !colour) continue;
                    samples.push({
                        selector,
                        text: text.slice(0, 40),
                        foreground: colour,
                        background: effective(element),
                        fontSize: parseFloat(style.fontSize),
                        fontWeight: style.fontWeight,
                        colourSource,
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


def aria_node(page: Any, selector: str, index: int = 0) -> dict[str, str] | None:
    """Return the engine's role and accessible name for one element."""
    locator = page.locator(selector).nth(index)
    if locator.count() == 0:
        return None
    nodes = aria_names(locator.aria_snapshot())
    return nodes[0] if nodes else None


def accessible_names(page: Any) -> dict[str, Any]:
    """Return the engine-computed role and accessible name of each required control.

    This reads the browser's accessibility tree through `aria_snapshot()`, not
    ARIA attributes or label text in the DOM, so a name that is visually right
    but absent from the accessibility tree fails here.
    """
    names: dict[str, Any] = {
        "navigation": aria_node(page, '#primary-navigation a[href="/cohorts"]'),
        "inn": aria_node(page, '#filters input[name="inn"]'),
        "indication": aria_node(page, '#filters select[name="indication"]'),
        "route": aria_node(page, '#filters select[name="route"]'),
        "submit": aria_node(page, "#filters button"),
        "doi": aria_node(page, ".doi-link"),
        "reset": aria_node(page, "#reset-filters"),
        "pagination": [
            aria_node(page, "#pagination a", index)
            for index in range(page.locator("#pagination a").count())
        ],
    }
    return names


CONTROL_BOUNDARY_PROBES = (
    "#inn",
    "#indication",
    "#route",
    "#filters button",
    "#pagination a",
    "#reset-filters",
)


def control_boundaries(page: Any) -> list[dict[str, Any]]:
    """Return every unfocused control's boundary (or null) and the colour behind it.

    A control needs a visible boundary: its border when it has one, otherwise
    its own fill against the surrounding surface. The adjacent colour is the
    nearest opaque ancestor background, never the control's own fill. Every
    visible control is sampled, including one without any boundary, so a
    missing boundary fails the assertion instead of silently disappearing.
    """
    return page.evaluate(
        """(selectors) => {
            const parse = (value) => {
                const match = value.match(/rgba?\\(([^)]+)\\)/);
                if (!match) return null;
                const parts = match[1].split(',').map((part) => parseFloat(part.trim()));
                return {r: parts[0], g: parts[1], b: parts[2],
                        a: parts.length > 3 ? parts[3] : 1};
            };
            const adjacent = (element) => {
                let current = element.parentElement;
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
                    const style = getComputedStyle(element);
                    const borderWidth = parseFloat(style.borderTopWidth);
                    const border = parse(style.borderTopColor);
                    const fill = parse(style.backgroundColor);
                    let boundary = null;
                    let kind = null;
                    if (borderWidth >= 1 && border && border.a >= 0.99
                        && (!fill || border.r !== fill.r || border.g !== fill.g
                            || border.b !== fill.b)) {
                        boundary = border;
                        kind = 'border';
                    } else if (fill && fill.a >= 0.99) {
                        boundary = fill;
                        kind = 'fill';
                    }
                    samples.push({
                        selector,
                        boundary,
                        boundaryKind: kind,
                        background: adjacent(element),
                    });
                }
            }
            return samples;
        }""",
        list(CONTROL_BOUNDARY_PROBES),
    )


def assert_control_boundaries(samples: list[dict[str, Any]]) -> None:
    """Assert every unfocused control has a boundary that reaches 3:1 around it."""
    assert samples, "no control boundary was measured"
    missing = [sample["selector"] for sample in samples if sample["boundary"] is None]
    assert missing == [], "controls without a measured boundary: " + ", ".join(missing)
    failures = []
    for sample in samples:
        ratio = contrast_ratio(sample["boundary"], sample["background"])
        if ratio + 0.01 < 3.0:
            failures.append(
                f"{sample['selector']} {sample['boundaryKind']} is {ratio:.2f}:1 "
                f"against {sample['background']}"
            )
    assert failures == [], "control boundary contrast failures:\n" + "\n".join(failures)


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
