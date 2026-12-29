"""Public browser coverage for the Spec 006 slice 1 Home and its navigation.

These tests cover the server-rendered Home at `/`, the exact five navigation
destinations, the no-script delivery, the legacy-query arrival at the canonical
cohort surface and the checkpoint-2 citation targets, wrapping, artwork paints
and recorded document heights.

The pinned Chromium runner serves the controlled cohorts through the shared
`tests/frontend/conftest.py` fixtures; every request stays on the exact loopback
origin.
"""

from __future__ import annotations

import csv
import hashlib
import io
import math
import re
import threading
import time
import urllib.request
from collections.abc import Callable, Iterator, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import pytest
from conftest import LoopbackGuard, is_exact_loopback, phone_context, unavailable_page

import ida.api_v2 as api_v2
import ida.data_v2 as data_v2
from ida.idc_manifest import V2_RUNTIME_FILES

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


def _route_closed(error: Exception) -> bool:
    """Return whether a route failed only because its context was closing."""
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


class ExactOriginGuard:
    """Fail closed on every browser request outside one exact loopback origin.

    Chromium and Playwright do not run the route handler for the request that
    follows a redirect the handler delivered: neither `route.continue_()` nor
    an explicit `route.fulfill(status=3xx)` is intercepted again, so a redirect
    target can leave the origin unguarded. A response that merely *looked*
    safe when one response was fetched is therefore not enough either, because
    the browser then fetches that target again and a state-dependent redirect
    could point off-origin. This guard resolves every redirect hop itself with
    redirect following disabled, refuses a hop whose target leaves the exact
    origin before it is fetched, records the chain, and never delivers a
    redirect to the browser. The caller navigates to the resolved target,
    which is an ordinary guarded request again. Every other browser request is
    checked against the exact origin before it can be sent.

    `requests` records every browser request in order, `redirects` every
    resolved hop and `blocked` every request, redirect or withheld redirect
    response that was aborted before the browser could act on it.
    """

    #: How many redirect hops are resolved before the chain is refused.
    MAX_HOPS = 5

    def __init__(self, origin: str) -> None:
        self.origin = origin
        self.requests: list[dict[str, str]] = []
        self.redirects: list[dict[str, str]] = []
        self.blocked: list[dict[str, str]] = []

    def install(self, context: Any) -> None:
        """Guard every request of `context` before its first navigation."""
        context.route("**/*", self.handle)

    def _abort(self, route: Any, entry: dict[str, str]) -> None:
        """Record and abort one request before it can leave the browser."""
        self.blocked.append(entry)
        try:
            route.abort("blockedbyclient")
        except Exception as error:
            if not _route_closed(error):
                raise

    def handle(self, route: Any) -> None:
        """Resolve every hop on the exact origin, then answer the browser."""
        request = route.request
        self.requests.append({"url": request.url, "type": request.resource_type})
        if not is_exact_loopback(request.url, self.origin):
            self._abort(
                route,
                {
                    "url": request.url,
                    "type": request.resource_type,
                    "reason": "redirect" if request.redirected_from is not None else "origin",
                },
            )
            return
        hops: list[dict[str, str]] = []
        current_url = request.url
        try:
            received = route.fetch(max_redirects=0)
            current = received
            while 300 <= current.status < 400:
                location = current.headers.get("location", "")
                target = urljoin(current_url, location) if location else ""
                if not target or not is_exact_loopback(target, self.origin):
                    # The redirect destination is refused before it is fetched.
                    self._abort(
                        route,
                        {"url": current_url, "type": request.resource_type, "reason": "redirect"},
                    )
                    return
                if len(hops) >= self.MAX_HOPS:
                    self._abort(
                        route,
                        {
                            "url": current_url,
                            "type": request.resource_type,
                            "reason": "redirect chain",
                        },
                    )
                    return
                hops.append(
                    {
                        "from": current_url,
                        "to": target,
                        "status": str(current.status),
                        "location": location,
                    }
                )
                current = route.fetch(url=target, max_redirects=0)
                current_url = target
        except Exception as error:
            if _route_closed(error):
                return
            self._abort(
                route,
                {"url": request.url, "type": request.resource_type, "reason": f"error: {error}"},
            )
            return
        if hops:
            # The redirect response never reaches the browser: Chromium would
            # follow it without another routing call, so its target could not
            # be checked again. The caller navigates to the recorded target.
            self.redirects.extend(hops)
            self._abort(
                route,
                {"url": request.url, "type": request.resource_type, "reason": "redirect withheld"},
            )
            return
        try:
            route.fulfill(response=current)
        except Exception as error:
            if not _route_closed(error):
                raise


def _start_local_origin(
    routes: dict[
        str, tuple[int, dict[str, str], bytes] | Callable[[], tuple[int, dict[str, str], bytes]]
    ],
    seen: list[str],
) -> tuple[ThreadingHTTPServer, str]:
    """Start an in-process HTTP origin for the isolated negative control."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler protocol
            seen.append(self.path)
            handled = routes.get(self.path, (404, {}, b""))
            if isinstance(handled, tuple):
                status, headers, body = handled
            else:
                status, headers, body = handled()
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - protocol name
            """Keep the test output free of per-request log lines."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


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
    assert (
        page.locator('.home-task-list a[href="#ada"]').text_content().strip()
        == "Understand anti-drug antibodies (ADA)"
    )
    assert (
        page.get_by_role("link", name="Understand anti-drug antibodies (ADA)", exact=True).count()
        == 1
    )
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
    """A legacy root query is transported to `/cohorts` with its state intact.

    The context is guarded to the exact loopback origin before its first
    request. The guard resolves every redirect hop itself, so the real 307 and
    its exact `Location` are asserted while an off-origin destination is never
    fetched. The redirect response never reaches the browser, because Chromium
    would follow it without another routing call; the test therefore navigates
    to the validated target, which the guard checks again. The isolated local
    negative controls at the end prove the subresource, the direct redirect and
    a redirect whose target only changes on a later request all stay local.
    """
    guard = ExactOriginGuard(live_server)
    context = browser.new_context(  # type: ignore[attr-defined]
        color_scheme="light", viewport={"width": 1440, "height": 900}
    )
    guard.install(context)
    legacy_url = f"{live_server}/?inn=deliberately&page=2"
    canonical_url = f"{live_server}/cohorts?inn=deliberately&page=2"
    try:
        page = context.new_page()
        from playwright.sync_api import Error as PlaywrightError

        with pytest.raises(PlaywrightError):
            page.goto(legacy_url, wait_until="load")

        assert guard.redirects == [
            {
                "from": legacy_url,
                "to": canonical_url,
                "status": "307",
                "location": "/cohorts?inn=deliberately&page=2",
            }
        ]
        assert guard.blocked == [
            {"url": legacy_url, "type": "document", "reason": "redirect withheld"}
        ]

        # A fresh page in the same guarded context: the aborted navigation
        # leaves an error page behind that must not interrupt this one.
        page.close()
        page = context.new_page()
        page.goto(canonical_url, wait_until="load")
        assert page.url == canonical_url
        assert page.locator("#inn").input_value() == "deliberately"
        assert page.locator("#cohorts tbody tr").count() == 10
        assert_exact_navigation(page, "legacy query on cohorts", "Cohorts")
        # Only the exact loopback origin was ever requested by the browser.
        assert [entry["url"] for entry in guard.requests[:2]] == [legacy_url, canonical_url]
        assert all(entry["url"].startswith(live_server) for entry in guard.requests)
        # The withheld redirect stays the only aborted request: nothing else
        # was refused and no off-origin request was attempted.
        assert [entry["reason"] for entry in guard.blocked] == ["redirect withheld"]
    finally:
        context.close()

    # Isolated negative control: a second local origin stands in for the
    # external network. It must never be reached, neither through a subresource
    # nor through a redirect issued by the guarded origin.
    destination_seen: list[str] = []
    destination, destination_origin = _start_local_origin(
        {
            "/subresource.png": (200, {"Content-Type": "image/png"}, b""),
            "/destination": (
                200,
                {"Content-Type": "text/html; charset=utf-8"},
                b"<p>destination</p>",
            ),
        },
        destination_seen,
    )
    source_seen: list[str] = []
    source, source_origin = _start_local_origin(
        {
            "/": (
                200,
                {"Content-Type": "text/html; charset=utf-8"},
                f'<img src="{destination_origin}/subresource.png" alt="">'.encode(),
            ),
            "/hop": (307, {"Location": f"{destination_origin}/destination"}, b""),
        },
        source_seen,
    )
    control_guard = ExactOriginGuard(source_origin)
    control_context = browser.new_context(  # type: ignore[attr-defined]
        color_scheme="light", viewport={"width": 1440, "height": 900}
    )
    control_guard.install(control_context)
    try:
        control_page = control_context.new_page()
        control_page.goto(f"{source_origin}/", wait_until="load")

        assert destination_seen == []
        assert [entry["reason"] for entry in control_guard.blocked] == ["origin"]
        assert control_guard.blocked[0]["url"] == f"{destination_origin}/subresource.png"
        assert control_guard.blocked[0]["type"] == "image"
        assert control_page.evaluate("() => document.images[0].naturalWidth") == 0

        from playwright.sync_api import Error as PlaywrightError

        control_guard.blocked.clear()
        with pytest.raises(PlaywrightError) as aborted:
            control_page.goto(f"{source_origin}/hop", wait_until="load")
        assert "ERR_" in str(aborted.value)
        assert destination_seen == []
        assert control_guard.blocked[-1] == {
            "url": f"{source_origin}/hop",
            "type": "document",
            "reason": "redirect",
        }
        assert control_page.url == f"{source_origin}/"
    finally:
        control_context.close()
        source.shutdown()
        source.server_close()
        destination.shutdown()
        destination.server_close()

    # Review-395 regression: the second request to an approved same-origin
    # redirect target answers 307 to a different loopback origin. A guard that
    # only resolved one response and then let the browser fetch it again would
    # reach that second origin; the guard under test must not, because it never
    # lets a redirect response reach the browser.
    changing_destination_seen: list[str] = []
    changing_destination, changing_origin = _start_local_origin(
        {"/reached": (200, {"Content-Type": "text/html; charset=utf-8"}, b"<p>reached</p>")},
        changing_destination_seen,
    )
    changing_calls: list[str] = []

    def changing_response() -> tuple[int, dict[str, str], bytes]:
        """Answer 200 once, then 307 to the second loopback origin."""
        changing_calls.append("changing")
        if len(changing_calls) == 1:
            return 200, {"Content-Type": "text/html; charset=utf-8"}, b"<p>first</p>"
        return 307, {"Location": f"{changing_origin}/reached"}, b""

    changing_source_seen: list[str] = []
    changing_source, changing_source_origin = _start_local_origin(
        {
            "/start": (307, {"Location": "/changing"}, b""),
            "/changing": changing_response,
        },
        changing_source_seen,
    )
    changing_guard = ExactOriginGuard(changing_source_origin)
    changing_context = browser.new_context(  # type: ignore[attr-defined]
        color_scheme="light", viewport={"width": 1440, "height": 900}
    )
    changing_guard.install(changing_context)
    try:
        from playwright.sync_api import Error as PlaywrightError

        changing_page = changing_context.new_page()
        with pytest.raises(PlaywrightError):
            changing_page.goto(f"{changing_source_origin}/start", wait_until="load")

        assert changing_destination_seen == []
        assert changing_calls == ["changing"]
        assert changing_guard.blocked == [
            {
                "url": f"{changing_source_origin}/start",
                "type": "document",
                "reason": "redirect withheld",
            }
        ]
        assert [hop["to"] for hop in changing_guard.redirects] == [
            f"{changing_source_origin}/changing"
        ]
        assert changing_page.url == "about:blank"
    finally:
        changing_context.close()
        changing_source.shutdown()
        changing_source.server_close()
        changing_destination.shutdown()
        changing_destination.server_close()


# --- Checkpoint 2: artwork, targets and phone navigation ---------------------

FIGURE_STATE_SCRIPT = r"""() => {
    const box = (element) => {
        const rect = element.getBoundingClientRect();
        return {left: rect.left, top: rect.top, right: rect.right,
                bottom: rect.bottom, width: rect.width, height: rect.height};
    };
    const visible = (element) => element.getClientRects().length > 0
        && getComputedStyle(element).display !== 'none';
    return {
        figures: [...document.querySelectorAll('.illus')].map((element) => ({
            classes: element.className,
            visible: visible(element),
        })),
        svgs: [...document.querySelectorAll('.illus')].filter(visible).map((element) => {
            const svg = element.querySelector('svg');
            const labelled = svg.getAttribute('aria-labelledby') || '';
            const tokens = labelled.split(/\s+/).filter(Boolean);
            const rect = svg.querySelector('rect');
            const blank = (colour) => !colour
                || colour === 'rgba(0, 0, 0, 0)' || colour === 'transparent';
            let background = rect ? getComputedStyle(rect).fill : '';
            let ancestor = svg.parentElement;
            while (blank(background)) {
                if (!ancestor || ancestor === document.body) break;
                background = getComputedStyle(ancestor).backgroundColor;
                ancestor = ancestor.parentElement;
            }
            const texts = [...svg.querySelectorAll('text, text tspan')].map((node) => ({
                text: node.textContent.trim(),
                fill: getComputedStyle(node).fill,
            }));
            return {
                classes: String(element.className),
                labelledBy: tokens,
                resolved: tokens.every((token) => svg.querySelector('#' + token) !== null),
                background: background,
                textFills: texts.filter((entry) => entry.text).map((entry) => entry.fill),
                box: box(svg),
            };
        }),
        mechanismVariants: [...document.querySelectorAll('#mechanism-figure .illus')].map(
            (element) => {
                const svg = element.querySelector('svg');
                return {
                    classes: String(element.className),
                    text: svg
                        ? svg.textContent.replace(/\s+/g, ' ').trim()
                        : '',
                };
            }),
        mechanismAlternative: (() => {
            const node = document.querySelector('#mechanism-alt');
            return node ? node.textContent.replace(/\s+/g, ' ').trim() : '';
        })(),
        mechanismEffects: (() => {
            const node = document.querySelector('#mechanism-figure .possible');
            return node ? node.textContent.replace(/\s+/g, ' ').trim() : '';
        })(),
        mechanismCaveat: (() => {
            const node = document.querySelector('#mechanism-figure figcaption');
            return node ? node.textContent.replace(/\s+/g, ' ').trim() : '';
        })(),
        viewportWidth: window.innerWidth,
        scrollWidth: document.documentElement.scrollWidth,
        clientWidth: document.documentElement.clientWidth,
    };
}"""

CLAIM_TARGETS_SCRIPT = """() => {
    const box = (element) => {
        const rect = element.getBoundingClientRect();
        return {left: rect.left, top: rect.top, right: rect.right,
                bottom: rect.bottom, width: rect.width, height: rect.height};
    };
    const footer = [...document.querySelectorAll('#footer a')];
    return {
        groupContainers: document.querySelectorAll('.home-source-groups').length,
        legacyLinks: document.querySelectorAll('a[href^="#sources-"]').length,
        aliases: [...document.querySelectorAll('.home-source-alias')].map((alias) => ({
            id: alias.id,
            tag: alias.tagName,
            tabIndex: alias.tabIndex,
            href: alias.getAttribute('href'),
            owner: alias.closest('li') ? alias.closest('li').id : null,
            display: getComputedStyle(alias).display,
            visibility: getComputedStyle(alias).visibility,
        })),
        bibliography: [...document.querySelectorAll(
            'ol.home-source-list > li[id^="source-"] > a')].map(box),
        footer: footer.map(box),
        viewportWidth: window.innerWidth,
        scrollWidth: document.documentElement.scrollWidth,
        clientWidth: document.documentElement.clientWidth,
    };
}"""

NAV_LINE_SCRIPT = """() => {
    const box = (element) => {
        const rect = element.getBoundingClientRect();
        return {left: rect.left, top: rect.top, right: rect.right,
                bottom: rect.bottom, width: rect.width, height: rect.height};
    };
    return {
        links: [...document.querySelectorAll('#primary-navigation a')].map((link) => ({
            text: link.textContent.trim(),
            href: link.getAttribute('href'),
            box: box(link),
        })),
        viewportWidth: window.innerWidth,
        scrollWidth: document.documentElement.scrollWidth,
        clientWidth: document.documentElement.clientWidth,
    };
}"""


def parse_colour(value: str) -> tuple[float, float, float, float]:
    """Return an `rgb()`/`rgba()` value as sRGB channels in 0..1 plus alpha."""
    match = re.fullmatch(r"rgba?\(([^)]+)\)", value.strip())
    assert match is not None, value
    parts = [part.strip() for part in match.group(1).split(",")]
    assert len(parts) in (3, 4), value
    channels = [float(part) / 255 for part in parts[:3]]
    alpha = float(parts[3]) if len(parts) == 4 else 1.0
    return channels[0], channels[1], channels[2], alpha


def relative_luminance(colour: tuple[float, float, float, float]) -> float:
    """Return WCAG relative luminance of an sRGB colour."""

    def linear(channel: float) -> float:
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

    red, green, blue, _ = colour
    return 0.2126 * linear(red) + 0.7152 * linear(green) + 0.0722 * linear(blue)


def contrast_ratio(foreground: str, background: str) -> float:
    """Return the WCAG contrast ratio of two opaque colours."""
    front = relative_luminance(parse_colour(foreground))
    back = relative_luminance(parse_colour(background))
    lighter, darker = max(front, back), min(front, back)
    return (lighter + 0.05) / (darker + 0.05)


def _engine(request: pytest.FixtureRequest, profile: str) -> Any:
    return request.getfixturevalue("browser" if profile == "chromium" else "webkit_browser")


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [390, 1440])
def test_home_paints_exactly_one_variant_of_each_figure(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    loopback_guard: Any,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """AC1a: one correct week-24 and one mechanism variant per theme and width."""
    engine = _engine(request, profile)
    if width == 390:
        options = phone_context(playwright_session, profile, scheme)
    else:
        options = {"viewport": {"width": width, "height": 900}, "color_scheme": scheme}
    page = open_page(engine, **options)
    page.goto(f"{live_server}/", wait_until="load")

    state = page.evaluate(FIGURE_STATE_SCRIPT)
    visible = [figure["classes"] for figure in state["figures"] if figure["visible"]]
    theme = f"illus-{scheme}"
    other = f"illus-{'dark' if scheme == 'light' else 'light'}"
    week24 = [name for name in visible if "home-art-week24" in name]
    mechanism = [name for name in visible if name.endswith(("home-art-wide", "home-art-signals"))]

    assert len(week24) == 1, visible
    assert theme in week24[0] and other not in week24[0]
    assert len(mechanism) == 1, visible
    # The mechanism picture is one theme-aware SVG per layout, not duplicated
    # light/dark DOM nodes.
    assert "illus-light" not in mechanism[0] and "illus-dark" not in mechanism[0]
    expected = "home-art-signals" if width < 851 else "home-art-wide"
    assert mechanism[0].endswith(expected), mechanism[0]

    assert len(state["svgs"]) == 2
    for svg in state["svgs"]:
        assert svg["resolved"] is True, svg["labelledBy"]
        assert svg["box"]["width"] > 0 and svg["box"]["height"] > 0
        assert svg["box"]["left"] >= -0.5, svg["box"]
        assert svg["box"]["right"] <= state["viewportWidth"] + 1, svg["box"]
    active = [svg for svg in state["svgs"] if svg["classes"] == mechanism[0]]
    assert len(active) == 1, state["svgs"]
    text_paint = {"light": "rgb(23, 40, 58)", "dark": "rgb(237, 245, 252)"}
    muted_paint = {"light": "rgb(69, 94, 113)", "dark": "rgb(180, 200, 216)"}
    assert text_paint[scheme] in active[0]["textFills"], active[0]["textFills"]
    assert muted_paint[scheme] in active[0]["textFills"], active[0]["textFills"]

    # Both mechanism layouts, the paired accessible alternative and the shared
    # conditional effects carry the frozen five steps and both signals.
    variants = {variant["classes"]: variant["text"] for variant in state["mechanismVariants"]}
    assert len(variants) == 2, state["mechanismVariants"]
    wide = [text for name, text in variants.items() if name.endswith("home-art-wide")]
    stacked = [text for name, text in variants.items() if name.endswith("home-art-signals")]
    assert len(wide) == 1 and len(stacked) == 1
    for picture in (wide[0], stacked[0]):
        for number in range(1, 6):
            assert f"{number} ·" in picture, (number, picture)
        assert "Signal 1" in picture and "Signal 2" in picture
        assert picture.index("Signal 1") < picture.index("4 · B cell") < picture.index("Signal 2")
        for label in (
            "Protein drug",
            "APC",
            "Helper T cell",
            "B cell",
            "Plasma cell",
            "Memory B cell",
            "CD40L–CD40 contact",
            "Cytokines",
        ):
            assert label in picture, (label, picture)
    effects = (
        "Anti-drug antibodies may reduce the drug’s activity, speed up its removal, "
        "or be associated with allergic-type reactions."
    )
    assert "Possible effects" in state["mechanismEffects"]
    assert effects in state["mechanismEffects"]
    assert effects in state["mechanismAlternative"]
    assert "Not every therapeutic or individual follows this path." in state["mechanismCaveat"]
    assert state["scrollWidth"] <= state["clientWidth"] + 1
    assert loopback_guard.blocked == [], loopback_guard.blocked


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_home_visible_figure_text_is_legible_against_its_background(
    browser: object,
    open_page: Any,
    live_server: str,
    scheme: str,
) -> None:
    """AC1a: every visible figure label has a real, readable local paint."""
    page = open_page(
        browser,
        viewport={"width": 1440, "height": 900},
        color_scheme=scheme,
    )
    page.goto(f"{live_server}/", wait_until="load")

    state = page.evaluate(FIGURE_STATE_SCRIPT)
    assert len(state["svgs"]) == 2
    for svg in state["svgs"]:
        assert svg["resolved"] is True
        background = parse_colour(svg["background"])
        assert background[3] == 1.0, svg["background"]
        assert svg["textFills"], "figure exposes no painted text"
        for fill in svg["textFills"]:
            colour = parse_colour(fill)
            assert colour[3] > 0.5, fill
            ratio = contrast_ratio(fill, svg["background"])
            assert ratio >= 4.5, f"{fill} on {svg['background']} is {ratio:.2f}:1"


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_home_source_targets_are_44px_and_do_not_overlap(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
) -> None:
    """AC7a: bibliography and footer targets are at least 44 x 44 px."""
    page = open_page(
        _engine(request, profile),
        **phone_context(playwright_session, profile, scheme),
    )
    page.goto(f"{live_server}/", wait_until="load")

    state = page.evaluate(CLAIM_TARGETS_SCRIPT)
    # The numbered bibliography replaced the visible group block; legacy group
    # fragments stay as eight non-interactive in-flow aliases.
    assert state["groupContainers"] == 0
    assert state["legacyLinks"] == 0
    aliases = state["aliases"]
    assert [alias["id"] for alias in aliases] == list(CITATION_ALIASES), aliases
    for alias in aliases:
        assert alias["tag"] == "SPAN", alias
        assert alias["tabIndex"] == -1, alias
        assert alias["href"] is None, alias
        assert alias["owner"] == CITATION_ALIASES[alias["id"]], alias
        assert alias["display"] != "none", alias
        assert alias["visibility"] not in ("hidden", "collapse"), alias
    assert len(state["bibliography"]) == 18
    assert len(state["footer"]) == 1
    for selector in ("bibliography", "footer"):
        for box in state[selector]:
            assert box["width"] >= 44, (selector, box)
            assert box["height"] >= 44, (selector, box)
            assert box["left"] >= 0 and box["right"] <= state["viewportWidth"] + 1, box
    targets = state["bibliography"] + state["footer"]
    for index, first in enumerate(targets):
        for second in targets[index + 1 :]:
            overlap = first["left"] < second["right"] and second["left"] < first["right"]
            vertical = first["top"] < second["bottom"] and second["top"] < first["bottom"]
            assert not (overlap and vertical), (first, second)
    assert state["scrollWidth"] <= state["clientWidth"] + 1


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_home_phone_navigation_stays_on_one_line_at_390(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
) -> None:
    """Owner addition: five r11 links, one line, 44 px high, no clipping or scroll."""
    engine = _engine(request, profile)
    page = open_page(engine, **phone_context(playwright_session, profile, scheme))
    page.goto(f"{live_server}/", wait_until="load")

    state = page.evaluate(NAV_LINE_SCRIPT)
    assert [(link["text"], link["href"]) for link in state["links"]] == EXPECTED_NAV
    tops = [link["box"]["top"] for link in state["links"]]
    assert max(tops) - min(tops) <= 1, tops
    for link in state["links"]:
        box = link["box"]
        assert box["height"] >= 44, (link["text"], box)
        assert box["left"] >= 0 and box["right"] <= state["viewportWidth"] + 1, (link["text"], box)
    assert state["scrollWidth"] <= state["clientWidth"] + 1

    # Keyboard focus is visible on the Home link.
    page.keyboard.press("Tab")
    page.keyboard.press("Tab")
    focused = page.evaluate(
        """() => {
            const element = document.activeElement;
            const style = getComputedStyle(element);
            return {text: element.textContent.trim(),
                    outlineStyle: style.outlineStyle,
                    outlineWidth: style.outlineWidth,
                    current: element.getAttribute('aria-current')};
        }"""
    )
    assert focused["text"] == "Home"
    assert focused["current"] == "page"
    assert focused["outlineStyle"] != "none"
    assert float(focused["outlineWidth"].removesuffix("px")) > 0


def _fragment_outline(page: Any, element_id: str) -> dict[str, str]:
    """Return the computed landing outline of one bibliography row."""
    return page.evaluate(
        """id => {
            const element = document.getElementById(id);
            const style = getComputedStyle(element);
            return {outlineStyle: style.outlineStyle, outlineWidth: style.outlineWidth};
        }""",
        element_id,
    )


def test_home_no_script_fragment_history_walks_back_and_forward(
    browser: object,
    open_page: Any,
    live_server: str,
) -> None:
    """AC7a: native fragment navigation and Back/Forward work without JavaScript."""
    page = open_page(
        browser,
        java_script_enabled=False,
        color_scheme="light",
        viewport={"width": 390, "height": 844},
    )
    page.goto(f"{live_server}/", wait_until="load")

    page.locator('.home-task-list a[href="#ada"]').click()
    page.wait_for_url(f"{live_server}/#ada")
    assert page.url.endswith("/#ada")
    assert page.locator("#ada").bounding_box() is not None

    # A direct [1] in the claim that used to render the grouped [1,3] marker.
    claim = page.locator('.home-question .cite-tail a.cite[href="#source-1"]').first
    claim.click()
    page.wait_for_url(f"{live_server}/#source-1")
    assert page.url.endswith("/#source-1")
    assert page.locator("#source-1").bounding_box() is not None

    page.go_back()
    page.wait_for_url(f"{live_server}/#ada")
    assert page.url.endswith("/#ada")
    page.go_forward()
    page.wait_for_url(f"{live_server}/#source-1")
    assert page.url.endswith("/#source-1")

    # Every former group fragment still lands on its owning numbered row, with
    # no visible group row and no extra tab stop.
    for alias, owner in CITATION_ALIASES.items():
        page.goto(f"{live_server}/#{alias}", wait_until="load")
        assert page.url.endswith(f"/#{alias}")
        assert page.locator(f"#{alias}").count() == 1
        assert page.locator(f"#{alias}").get_attribute("tabindex") == "-1"
        landed = _fragment_outline(page, owner)
        assert landed == {"outlineStyle": "solid", "outlineWidth": "2px"}, (alias, landed)
        other = "source-2" if owner != "source-2" else "source-3"
        assert _fragment_outline(page, other)["outlineStyle"] == "none", alias
        assert page.locator(".home-source-groups").count() == 0
        assert page.locator("#home-bibliography li").count() == 18
        assert page.locator("#home-bibliography a[href]").count() == 18


def test_home_no_script_citation_marker_arrives_and_keeps_history(
    browser: object,
    open_page: Any,
    live_server: str,
) -> None:
    """AC7a: claim markers, not only fragments, work natively with JS off."""
    page = open_page(
        browser,
        java_script_enabled=False,
        color_scheme="light",
        viewport={"width": 390, "height": 844},
    )
    page.goto(f"{live_server}/", wait_until="load")

    page.locator('.home-task-list a[href="#ada"]').click()
    page.wait_for_url(f"{live_server}/#ada")
    assert page.url.endswith("/#ada")

    page.locator('.home-question .cite-tail a.cite[href="#source-1"]').first.click()
    page.wait_for_url(f"{live_server}/#source-1")
    assert page.url.endswith("/#source-1")

    # The step-1 tail carries [4] and [5] as separate links; each one is a real
    # fragment destination on its own, with visible focus and history entries.
    for number, previous in ((4, "#source-1"), (5, "#source-4")):
        marker = page.locator(f'.home-mechanism-copy li a.cite[href="#source-{number}"]').first
        marker.scroll_into_view_if_needed()
        box = marker.bounding_box()
        assert box is not None
        viewport = page.evaluate("() => ({width: window.innerWidth, height: window.innerHeight})")
        assert box["y"] >= 0 and box["y"] + box["height"] <= viewport["height"], (number, box)
        # The inline marker itself shows visible keyboard focus before it is
        # activated. The bibliography rows keep `tabindex="-1"` (approved
        # layout), so after activation the browser moves focus to the exact
        # target entry, which carries the landing outline.
        page.keyboard.press("Tab")
        marker.focus()
        before = page.evaluate(
            """() => {
                const element = document.activeElement;
                const style = getComputedStyle(element);
                return {href: element.getAttribute('href'),
                        outlineStyle: style.outlineStyle,
                        outlineWidth: style.outlineWidth};
            }"""
        )
        assert before["href"] == f"#source-{number}", (number, before)
        assert before["outlineStyle"] != "none" and before["outlineWidth"] != "0px", (
            number,
            before,
        )
        marker.click()
        page.wait_for_url(f"{live_server}/#source-{number}")
        assert page.url.endswith(f"/#source-{number}")
        assert page.locator(f"#source-{number}").bounding_box() is not None
        focus = page.evaluate(
            """() => {
                const element = document.activeElement;
                const style = getComputedStyle(element);
                return {id: element.id,
                        tag: element.tagName,
                        outlineStyle: style.outlineStyle,
                        outlineWidth: style.outlineWidth};
            }"""
        )
        assert focus["tag"] == "LI" and focus["id"] == f"source-{number}", (number, focus)
        assert focus["outlineStyle"] != "none" and focus["outlineWidth"] != "0px", focus
        page.go_back()
        page.wait_for_url(f"{live_server}/{previous}")
        assert page.url.endswith(previous)
        page.go_forward()
        page.wait_for_url(f"{live_server}/#source-{number}")
        assert page.url.endswith(f"/#source-{number}")


# --- Checkpoint 2 repair: citation target clearance and wrapping -------------

#: Every Home citation tail in document order: the exact links each claim owns.
#: The rendered page has 38 individual `a.cite` anchors in these 22 tails.
CITATION_TAILS = [
    ["#source-1"],
    ["#source-1", "#source-3"],
    ["#source-1", "#source-3"],
    ["#source-1", "#source-2", "#source-3"],
    ["#source-9"],
    ["#source-4", "#source-5"],
    ["#source-4", "#source-5"],
    ["#source-4", "#source-5"],
    ["#source-4", "#source-5"],
    ["#source-4", "#source-5"],
    ["#source-1"],
    ["#source-16"],
    ["#source-8", "#source-10"],
    ["#source-1"],
    ["#source-12"],
    ["#source-8", "#source-13", "#source-14"],
    ["#source-8", "#source-9", "#source-15"],
    ["#source-8", "#source-17", "#source-18"],
    ["#source-7"],
    ["#source-6"],
    ["#source-11"],
    ["#source-8"],
]

#: The ordered individual anchors all tails own together: 22 tails, 38 links.
CITATION_LINKS = [href for tail in CITATION_TAILS for href in tail]

#: Eight in-flow, non-interactive legacy fragment aliases and their owning rows.
CITATION_ALIASES = {
    "sources-1-3": "source-1",
    "sources-1-2-3": "source-1",
    "sources-4-5": "source-4",
    "sources-8-10": "source-8",
    "sources-8-12-13": "source-8",
    "sources-8-13-14": "source-8",
    "sources-8-9-15": "source-8",
    "sources-8-17-18": "source-8",
}


def citation_name(href: str) -> str:
    """Return the exact accessible name of an individual citation anchor."""
    return "Source " + href.removeprefix("#source-")


#: The exact outbound destinations of the 18 numbered Home references, in order.
HOME_REFERENCE_URLS = (
    "https://doi.org/10.3389/fimmu.2026.1816949",
    "https://doi.org/10.1002/psp4.70184",
    "https://github.com/schinto/immunogenicity-explorer/blob/"
    "79785be59b2b8f15c2b540ee0ea4faa43c2ac1a2/docs/research/"
    "lessons_for_immunogenicity_explorer.md",
    "https://www.ncbi.nlm.nih.gov/sites/books/NBK26926/",
    "https://www.ncbi.nlm.nih.gov/sites/books/NBK27142/",
    "https://doi.org/10.26508/lsa.202302095",
    "https://doi.org/10.3389/fimmu.2023.1215939",
    "https://www.fda.gov/regulatory-information/search-fda-guidance-documents/"
    "immunogenicity-testing-therapeutic-protein-products-developing-and-validating-"
    "assays-anti-drug",
    "https://www.hhs.gov/guidance/sites/default/files/hhs-guidance-documents/FDA/"
    "Immunogenicity-Assessment-for-Therapeutic-Protein-Products.pdf",
    "https://doi.org/10.3389/fimmu.2024.1457993",
    "https://doi.org/10.3389/fimmu.2017.00500",
    "https://doi.org/10.3389/fimmu.2026.1751717",
    "https://doi.org/10.1080/17576180.2026.2677736",
    "https://doi.org/10.1080/17576180.2026.2672455",
    "https://doi.org/10.1080/17576180.2026.2667854",
    "https://www.ncbi.nlm.nih.gov/books/NBK338448/",
    "https://database.ich.org/sites/default/files/M10_Guideline_Step4_2022_0524.pdf#page=7",
    "https://www.fda.gov/regulatory-information/search-fda-guidance-documents/"
    "bioanalytical-method-validation-biomarkers",
)

#: The exact visible author/organisation, year and short title of each reference.
HOME_REFERENCE_TEXTS = (
    "Agnihotri et al. (2026), IDC dataset paper",
    "Tascedda et al. (2026), Immunogenicity publication bias",
    "Immunogenicity Explorer (2026), Lessons for the Immunogenicity Explorer",
    "Alberts et al. (2002), T cells and MHC proteins",
    "Janeway et al. (2001), B-cell activation by helper T cells",
    "Di Ianni et al. (2024), MAPPs and immunogenicity potential",
    "De Groot et al. (2023), Human homology and non-antibody scaffolds",
    "FDA (2019), Anti-drug antibody testing",
    "FDA (2014), Immunogenicity assessment",
    "Tourdot et al. (2025), Adalimumab ADA and adverse events",
    "Hamze et al. (2017), CD4 T-cell epitopes in infliximab and rituximab",
    "Valentine et al. (2026), Vidutolimod immunogenicity assessment",
    "Stevenson (2026), Immunogenicity assays are biomarker assays",
    "Stevenson (2026), From tiers to truth",
    "Mehta et al. (2026), PK/PD and pre-existing ADA",
    "FDA–NIH Biomarker Working Group (2016–), BEST glossary",
    "ICH (2022), Scope, §1.3",
    "FDA (April 2026), Biomarker method validation",
)


#: The review-402/405 wrapping counterexamples, per viewport width, keyed by the
#: ordered tail and the actual final word of the claim text before its links.
COUNTEREXAMPLE_TAILS = {
    320: [
        (["#source-1"], "(ADAs)."),
        (["#source-1", "#source-2", "#source-3"], "studies."),
    ],
    360: [(["#source-7"], "ADAs.")],
    390: [
        (["#source-4", "#source-5"], "MHC-II)."),
        (["#source-8", "#source-13", "#source-14"], "comparable."),
    ],
}

#: Center plus the four points one CSS px inside a centered 44 x 44 region.
HIT_REGION_SCRIPT = """marker => {
    const rect = marker.getBoundingClientRect();
    const cx = (rect.left + rect.right) / 2;
    const cy = (rect.top + rect.bottom) / 2;
    const points = {
        center: [cx, cy],
        upper_left: [cx - 21, cy - 21],
        upper_right: [cx + 21, cy - 21],
        lower_left: [cx - 21, cy + 21],
        lower_right: [cx + 21, cy + 21],
    };
    const observed = {};
    for (const [name, [x, y]] of Object.entries(points)) {
        const hit = document.elementFromPoint(x, y);
        observed[name] = {
            x, y,
            inside: hit === marker || marker.contains(hit),
            hit: hit ? hit.tagName + '.' + String(hit.className || '') : null,
        };
    }
    return {points: observed, width: rect.width, height: rect.height};
}"""

#: Every rendered text box of one cluster member, sampled for real hit ownership.
CLUSTER_HIT_SCRIPT = """member => {
    const decoration = getComputedStyle(member, '::after');
    return {
        fragments: [...member.getClientRects()]
            .filter((rect) => rect.width > 0.5 && rect.height > 0.5)
            .map((rect) => ({left: rect.left, top: rect.top, right: rect.right,
                             bottom: rect.bottom, width: rect.width, height: rect.height})),
        borderWidths: [getComputedStyle(member).borderLeftWidth,
                       getComputedStyle(member).borderRightWidth],
        afterContent: decoration.content,
        afterWidth: decoration.width,
    };
}"""

#: The review-405 actual-word split detector: the final word of the claim text
#: before each marker, its punctuation and the marker must share one rendered
#: line. The word comes from the preceding claim text, never from `.cite-tail`,
#: so a tail that starts after the word cannot hide a split.
CITATION_WRAP_SCRIPT = """() => {
    const characters = (nodes) => {
        const stream = [];
        for (const node of nodes) {
            for (let i = 0; i < node.textContent.length; i += 1) {
                stream.push({node, offset: i, char: node.textContent[i]});
            }
        }
        return stream;
    };
    const textOf = (items) => items.map((item) => item.char).join('');
    const rectOf = (items) => {
        const first = items[0];
        const last = items[items.length - 1];
        const range = document.createRange();
        range.setStart(first.node, first.offset);
        range.setEnd(last.node, last.offset + 1);
        const rect = range.getBoundingClientRect();
        return {top: rect.top, bottom: rect.bottom, left: rect.left, right: rect.right};
    };
    const sameLine = (a, b) => a.top < b.bottom && b.top < a.bottom;
    const tails = [];
    for (const tail of document.querySelectorAll('.cite-tail')) {
        const members = [...tail.querySelectorAll('a.cite')];
        const entry = {
            hrefs: members.map((member) => member.getAttribute('href')),
            error: null,
        };
        const block = tail.closest('p, li, dd, dt');
        if (!block) {
            entry.error = 'citation has no text block';
            tails.push(entry);
            continue;
        }
        if (!members.length) {
            entry.error = 'citation tail has no link';
            tails.push(entry);
            continue;
        }
        const first = members[0];
        const last = members[members.length - 1];
        const before = [];
        const after = [];
        const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT);
        let node;
        while ((node = walker.nextNode())) {
            const parent = node.parentElement;
            if (parent !== null && parent.closest('a.cite') !== null) continue;
            if (first.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_PRECEDING) {
                before.push(node);
            } else if (last.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING) {
                after.push(node);
            }
        }
        const leading = characters(before);
        let end = leading.length;
        while (end > 0 && /\\s/.test(leading[end - 1].char)) end -= 1;
        let anchor = -1;
        for (let i = end - 1; i >= 0; i -= 1) {
            if (/[A-Za-z0-9]/.test(leading[i].char)) { anchor = i; break; }
        }
        if (anchor < 0) {
            entry.error = 'no claim word before the citation';
            tails.push(entry);
            continue;
        }
        let wordStart = anchor;
        while (wordStart > 0 && !/\\s/.test(leading[wordStart - 1].char)) wordStart -= 1;
        let wordEnd = anchor + 1;
        while (wordEnd < end && !/\\s/.test(leading[wordEnd].char)) wordEnd += 1;
        entry.word = textOf(leading.slice(wordStart, wordEnd));
        const wordRect = rectOf(leading.slice(wordStart, wordEnd));
        const punctuation = leading.slice(wordEnd, end);
        let punctStart = 0;
        while (punctStart < punctuation.length && /\\s/.test(punctuation[punctStart].char)) {
            punctStart += 1;
        }
        const punctItems = punctuation.slice(punctStart);
        entry.punct = textOf(punctItems);
        const trailing = characters(after);
        let start = 0;
        while (start < trailing.length && /\\s/.test(trailing[start].char)) start += 1;
        let stop = start;
        while (stop < trailing.length && !/\\s/.test(trailing[stop].char)) stop += 1;
        const afterPunctuation = trailing.slice(start, stop);
        if (afterPunctuation.length) {
            if (punctItems.length) entry.error = 'punctuation on both sides of the marker';
            for (const item of afterPunctuation) {
                if (/[A-Za-z0-9]/.test(item.char)) entry.error = 'marker is not final';
            }
            entry.punct += textOf(afterPunctuation);
        }
        let rest = stop;
        while (rest < trailing.length && /\\s/.test(trailing[rest].char)) rest += 1;
        if (rest < trailing.length) entry.error = 'text after the citation';
        const memberRects = members.map((member) => {
            const rect = member.getBoundingClientRect();
            return {left: rect.left, right: rect.right, top: rect.top, bottom: rect.bottom};
        });
        const markerRect = memberRects[0];
        const punctRect = punctItems.length ? rectOf(punctItems) : null;
        const afterRect = afterPunctuation.length ? rectOf(afterPunctuation) : null;
        entry.wordTop = wordRect.top;
        entry.markerTop = markerRect.top;
        entry.markerLeft = Math.min(...memberRects.map((rect) => rect.left));
        entry.markerRight = Math.max(...memberRects.map((rect) => rect.right));
        // Every member of one cluster must stay on its own single line. A
        // multi-source cluster may move to the next line as a whole, but the
        // final word and its punctuation never separate from each other, and a
        // singleton marker always keeps them on its own line.
        const singleton = memberRects.length === 1;
        entry.split = (punctRect !== null && !sameLine(punctRect, wordRect))
            || (afterRect !== null && !sameLine(afterRect, wordRect))
            || memberRects.some((rect) => !sameLine(rect, markerRect))
            || (singleton && !sameLine(wordRect, markerRect));
        tails.push(entry);
    }
    return {
        tails,
        viewportWidth: document.documentElement.clientWidth,
        scrollWidth: document.documentElement.scrollWidth,
    };
}"""

#: Hit-region clearance and line-box geometry for every citation.
CITATION_CLEARANCE_SCRIPT = """() => {
    const box = (element) => {
        const r = element.getBoundingClientRect();
        return {left: r.left, top: r.top, right: r.right, bottom: r.bottom,
                width: r.width, height: r.height};
    };
    const blockOf = (marker) => marker.closest('p, li, dd, dt');
    const interactive = [...document.querySelectorAll(
        'a[href], button, summary, input, select, textarea')];
    const overlaps = (a, b) => !(b.right <= a.left || b.left >= a.right
                              || b.bottom <= a.top || b.top >= a.bottom);
    const lineGaps = (block) => {
        const range = document.createRange();
        range.selectNodeContents(block);
        const tops = [...new Set([...range.getClientRects()]
            .map((rect) => Math.round(rect.top * 10) / 10))].sort((a, b) => a - b);
        const gaps = [];
        for (let i = 1; i < tops.length; i += 1) {
            const gap = tops[i] - tops[i - 1];
            if (gap > 1) gaps.push(Math.round(gap * 10) / 10);
        }
        return gaps;
    };
    const report = [];
    for (const tail of document.querySelectorAll('.cite-tail')) {
        const members = [...tail.querySelectorAll('a.cite')];
        if (!members.length) continue;
        const block = blockOf(tail);
        const rowGroup = block && ['DD', 'DT'].includes(block.tagName)
            ? block.parentElement : block;
        const next = rowGroup && rowGroup.nextElementSibling;
        const previous = rowGroup && rowGroup.previousElementSibling;
        const regions = members.map((member) => {
            const rect = box(member);
            if (members.length === 1) {
                return {left: (rect.left + rect.right) / 2 - 22,
                        top: (rect.top + rect.bottom) / 2 - 22,
                        right: (rect.left + rect.right) / 2 + 22,
                        bottom: (rect.top + rect.bottom) / 2 + 22};
            }
            return rect;
        });
        const region = {
            left: Math.min(...regions.map((item) => item.left)),
            top: Math.min(...regions.map((item) => item.top)),
            right: Math.max(...regions.map((item) => item.right)),
            bottom: Math.max(...regions.map((item) => item.bottom)),
        };
        const hit = interactive.filter((element) => !members.some((member) => element === member
                || member.contains(element) || element.contains(member)))
            .filter((element) => regions.some((item) => overlaps(item, box(element))))
            .map((element) => element.getAttribute('href') || element.tagName);
        const styles = members.map((member) => getComputedStyle(member));
        const memberBoxes = members.map(box);
        const lineHeight = parseFloat(getComputedStyle(block).lineHeight);
        const withGaps = lineGaps(block);
        const display = tail.style.display;
        tail.style.display = 'none';
        const withoutGaps = lineGaps(block);
        tail.style.display = display;
        report.push({
            hrefs: members.map((member) => member.getAttribute('href')),
            labels: members.map((member) => member.getAttribute('aria-label')),
            regions,
            region,
            blockTag: block ? block.tagName : null,
            next: next ? box(next) : null,
            previous: previous ? box(previous) : null,
            previousTag: previous ? previous.tagName : null,
            overlaps: hit,
            lineHeight,
            markerHeight: Math.max(...memberBoxes.map((item) => item.height)),
            padding: styles.map((style) => [style.paddingTop, style.paddingRight,
                      style.paddingBottom, style.paddingLeft]),
            margin: styles.map((style) => [style.marginTop, style.marginRight,
                     style.marginBottom, style.marginLeft]),
            withGaps, withoutGaps,
            inTail: true,
            viewportWidth: document.documentElement.clientWidth,
            scrollWidth: document.documentElement.scrollWidth,
        });
    }
    return report;
}"""

#: Visible artwork paints, text contrast and local reference resolution.
ARTWORK_SCRIPT = """() => {
    const visible = (element) => element.getClientRects().length > 0
        && getComputedStyle(element).display !== 'none';
    const parse = (value) => {
        const match = /^rgba?\\(([^)]+)\\)$/.exec(String(value).trim());
        if (!match) return null;
        const parts = match[1].split(',').map((item) => parseFloat(item));
        return parts;
    };
    const luminance = (channels) => {
        const linear = (channel) => {
            const value = channel / 255;
            return value <= 0.04045 ? value / 12.92
                : Math.pow((value + 0.055) / 1.055, 2.4);
        };
        return 0.2126 * linear(channels[0]) + 0.7152 * linear(channels[1])
            + 0.0722 * linear(channels[2]);
    };
    const svgs = [];
    for (const figure of document.querySelectorAll('.illus')) {
        if (!visible(figure)) continue;
        const svg = figure.querySelector('svg');
        const background = svg.querySelector('rect');
        const blank = (colour) => !colour
            || colour === 'rgba(0, 0, 0, 0)' || colour === 'transparent';
        let backdrop = background ? getComputedStyle(background).fill : '';
        let ancestor = svg.parentElement;
        while (blank(backdrop)) {
            if (!ancestor || ancestor === document.body) break;
            backdrop = getComputedStyle(ancestor).backgroundColor;
            ancestor = ancestor.parentElement;
        }
        const fills = [];
        for (const text of svg.querySelectorAll('text')) {
            const style = getComputedStyle(text);
            if (text.getClientRects().length === 0) continue;
            fills.push({text: text.textContent.trim().slice(0, 40),
                        fill: style.fill});
        }
        const missing = [];
        const references = [];
        for (const element of svg.querySelectorAll('*')) {
            for (const attribute of ['marker-end', 'marker-start', 'clip-path',
                                     'filter', 'fill', 'stroke']) {
                const value = element.getAttribute(attribute);
                if (!value || !value.includes('url(')) continue;
                const id = value.slice(value.indexOf('url(') + 4, value.indexOf(')'))
                    .replace(/['"]/g, '').replace('#', '');
                references.push(id);
                if (!svg.querySelector('#' + CSS.escape(id))
                    && !document.getElementById(id)) missing.push(id);
            }
            if (element.tagName.toLowerCase() === 'use') {
                const href = element.getAttribute('href')
                    || element.getAttribute('xlink:href') || '';
                if (href.startsWith('#')) {
                    const id = href.slice(1);
                    references.push(id);
                    if (!svg.querySelector('#' + CSS.escape(id))
                        && !document.getElementById(id)) missing.push(id);
                }
            }
        }
        svgs.push({
            classes: figure.className,
            background: backdrop || null,
            fills, references, missing,
            connectors: svg.querySelectorAll(
                'path[marker-end], path[marker-start], use, polyline, line').length,
        });
    }
    return svgs;
}"""


def _home_page(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    base: str,
    profile: str,
    scheme: str,
    width: int,
    **extra: Any,
) -> Any:
    """Open `/` in one named profile and theme at `width` CSS px."""
    engine = _engine(request, profile)
    if width == 390:
        options = phone_context(playwright_session, profile, scheme, **extra)
    else:
        options = {"viewport": {"width": width, "height": 900}, "color_scheme": scheme}
        options.update(extra)
    page = open_page(engine, **options)
    page.goto(f"{base}/", wait_until="load")
    page.evaluate("document.fonts.ready")
    return page


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [390, 1440])
def test_home_citations_activate_across_their_full_hit_region(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    loopback_guard: Any,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """AC7a: every citation's center and inset edges hit and activate its anchor."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    tails = page.locator(".cite-tail")
    assert tails.count() == 22

    inventory: list[list[str]] = []
    for tail_index in range(tails.count()):
        members = tails.nth(tail_index).locator("a.cite")
        hrefs = [members.nth(index).get_attribute("href") for index in range(members.count())]
        labels = [
            members.nth(index).get_attribute("aria-label") for index in range(members.count())
        ]
        for href, label in zip(hrefs, labels, strict=True):
            assert label == citation_name(href), (href, label)
        inventory.append(hrefs)
    assert inventory == CITATION_TAILS, inventory
    assert page.locator("a.cite").count() == 38

    def reset() -> None:
        """Return to a neutral hash without scrolling the document."""
        page.evaluate("() => { history.replaceState(null, '', '#claim-probe'); }")

    def activate(marker: Any, point: dict[str, float], destination: str) -> None:
        hit = marker.evaluate(
            "(element, point) => {"
            " const node = document.elementFromPoint(point[0], point[1]);"
            " return node === element || element.contains(node);"
            "}",
            [point["x"], point["y"]],
        )
        assert hit, (destination, point)
        page.mouse.click(point["x"], point["y"])
        page.wait_for_url(f"{live_server}/{destination}")
        assert page.url.endswith(destination), (destination, page.url)
        assert page.locator(destination).count() == 1, destination

    for tail_index in range(tails.count()):
        members = tails.nth(tail_index).locator("a.cite")
        for member_index in range(members.count()):
            marker = members.nth(member_index)
            destination = marker.get_attribute("href")
            assert page.locator(destination).count() == 1, destination
            # Re-scroll and re-measure before every click: a fragment jump
            # moves the page, so earlier viewport coordinates are stale.
            reset()
            marker.evaluate("element => element.scrollIntoView({block: 'center'})")
            if members.count() == 1:
                geometry = marker.evaluate(HIT_REGION_SCRIPT)
                assert geometry["height"] <= 23, geometry
                for point_name, point in geometry["points"].items():
                    assert point["inside"], (destination, point_name, point)
                for name in ("center", "lower_left"):
                    reset()
                    marker.evaluate("element => element.scrollIntoView({block: 'center'})")
                    fresh = marker.evaluate(HIT_REGION_SCRIPT)
                    activate(marker, fresh["points"][name], destination)
            else:
                geometry = marker.evaluate(CLUSTER_HIT_SCRIPT)
                assert geometry["fragments"], (destination, geometry)
                assert geometry["borderWidths"] == ["0px", "0px"], (destination, geometry)
                assert geometry["afterContent"] in ("none", "normal"), (destination, geometry)
                samples = []
                for fragment in geometry["fragments"]:
                    centre = (
                        (fragment["left"] + fragment["right"]) / 2,
                        (fragment["top"] + fragment["bottom"]) / 2,
                    )
                    inset = 1.5
                    samples.extend(
                        [
                            centre,
                            (fragment["left"] + inset, fragment["top"] + inset),
                            (fragment["right"] - inset, fragment["top"] + inset),
                            (fragment["left"] + inset, fragment["bottom"] - inset),
                            (fragment["right"] - inset, fragment["bottom"] - inset),
                        ]
                    )
                for x, y in samples:
                    hit = marker.evaluate(
                        "(element, point) => {"
                        " const node = document.elementFromPoint(point[0], point[1]);"
                        " return node === element || element.contains(node);"
                        "}",
                        [x, y],
                    )
                    assert hit, (destination, x, y)
                reset()
                marker.evaluate("element => element.scrollIntoView({block: 'center'})")
                fresh = marker.evaluate(CLUSTER_HIT_SCRIPT)
                fragment = fresh["fragments"][0]
                point = {
                    "x": (fragment["left"] + fragment["right"]) / 2,
                    "y": (fragment["top"] + fragment["bottom"]) / 2,
                }
                activate(marker, point, destination)

    width_state = page.evaluate(
        "() => ({scrollWidth: document.documentElement.scrollWidth,"
        " clientWidth: document.documentElement.clientWidth})"
    )
    assert width_state["scrollWidth"] <= width_state["clientWidth"] + 1, width_state
    assert loopback_guard.blocked == [], loopback_guard.blocked


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [320, 360, 390, 720, 1440])
def test_home_citation_tails_keep_word_punctuation_and_marker_together(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """AC7a: the final word, punctuation and marker share one line, without overflow."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    state = page.evaluate(CITATION_WRAP_SCRIPT)
    tails = state["tails"]
    assert len(tails) == 22, tails
    assert [tail["hrefs"] for tail in tails] == CITATION_TAILS, tails
    for tail in tails:
        assert tail["error"] is None, (width, scheme, tail)
        assert all(href is not None for href in tail["hrefs"]), tail
        assert tail["word"], tail
        assert not tail["split"], (width, scheme, tail)
        assert tail["markerLeft"] >= -0.5, (width, tail)
        assert tail["markerRight"] <= state["viewportWidth"] + 1, (width, tail)
    assert state["scrollWidth"] <= state["viewportWidth"] + 1, state

    observed = {(tuple(tail["hrefs"]), tail["word"]) for tail in tails}
    for hrefs, word in COUNTEREXAMPLE_TAILS.get(width, []):
        assert (tuple(hrefs), word) in observed, (width, hrefs, word, observed)


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [390, 1440])
def test_home_citation_regions_clear_neighbours_and_keep_line_boxes(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """AC7a: no collision or clipping, and the marker does not grow the line box."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    report = page.evaluate(CITATION_CLEARANCE_SCRIPT)
    assert len(report) == 22, len(report)

    seen = []
    for entry in report:
        label = (entry["hrefs"], entry["labels"])
        seen.append(entry["hrefs"])
        assert [citation_name(href) for href in entry["hrefs"]] == entry["labels"], label
        assert entry["inTail"], label
        assert entry["overlaps"] == [], (width, scheme, label, entry["overlaps"])
        assert entry["padding"] == [["0px"] * 4] * len(entry["hrefs"]), label
        assert entry["margin"] == [["0px"] * 4] * len(entry["hrefs"]), label
        assert entry["markerHeight"] <= entry["lineHeight"] + 0.5, (
            label,
            entry["markerHeight"],
            entry["lineHeight"],
        )
        for gaps in (entry["withGaps"], entry["withoutGaps"]):
            for gap in gaps:
                assert gap <= entry["lineHeight"] + 0.5, (label, gap, entry["lineHeight"])
        for region in entry["regions"]:
            assert region["left"] >= -0.5, (label, region)
            assert region["right"] <= entry["viewportWidth"] + 1, (label, region)
        if entry["next"]:
            # No hit region reaches into the following row.
            assert entry["region"]["bottom"] <= entry["next"]["top"] + 0.5, (
                label,
                entry["region"],
                entry["next"],
            )
        if entry["previous"] and entry["blockTag"] not in ("DD", "DT"):
            assert entry["region"]["top"] >= entry["previous"]["bottom"] - 0.5, (
                label,
                entry["region"],
                entry["previous"],
            )
    assert seen == CITATION_TAILS, seen
    assert report[0]["scrollWidth"] <= report[0]["viewportWidth"] + 1

    # The gap between two cluster members stays inactive: neither member's hit
    # area reaches into it.
    for tail_index, hrefs in enumerate(CITATION_TAILS):
        for member_index in range(len(hrefs) - 1):
            gap = page.evaluate(
                """([tailIndex, memberIndex]) => {
                    const tails = [...document.querySelectorAll('.cite-tail')];
                    tails[tailIndex].scrollIntoView({block: 'center'});
                    const members = [...tails[tailIndex].querySelectorAll('a.cite')];
                    const first = members[memberIndex].getBoundingClientRect();
                    const second = members[memberIndex + 1].getBoundingClientRect();
                    const x = (first.right + second.left) / 2;
                    const y = (first.top + first.bottom) / 2;
                    const hit = document.elementFromPoint(x, y);
                    return {x, y, citation: hit !== null && hit.closest('a.cite') !== null};
                }""",
                [tail_index, member_index],
            )
            assert gap["x"] >= 0, (tail_index, hrefs, gap)
            assert not gap["citation"], (tail_index, hrefs, member_index, gap)


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_home_citation_text_selection_and_keyboard_focus_are_unobstructed(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
) -> None:
    """AC7a: neighbouring text stays selectable and every marker shows focus."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, 390)
    start_url = page.url

    # Drag across the first line of the second mechanism step. The Home
    # document is far taller than the 390 x 844 phone viewport, so the row must
    # be scrolled into view before the drag: WebKit hit-tests mouse events in
    # viewport coordinates, and a drag whose points lie outside the viewport
    # selects nothing. Scroll, re-measure and require both drag points to be
    # inside the visible viewport, then drag with intermediate moves.
    following = page.locator(".home-mechanism-copy li").nth(1)
    following.evaluate("element => element.scrollIntoView({block: 'center'})")
    box = following.bounding_box()
    assert box is not None
    viewport = page.evaluate("() => ({width: window.innerWidth, height: window.innerHeight})")
    phrase = page.evaluate(
        """() => {
            const li = document.querySelectorAll('.home-mechanism-copy li')[1];
            const walker = document.createTreeWalker(li, NodeFilter.SHOW_TEXT);
            let node;
            while ((node = walker.nextNode())) {
                const offset = node.textContent.indexOf('A cell that recognizes');
                if (offset < 0) continue;
                const range = document.createRange();
                range.setStart(node, offset);
                range.setEnd(node, offset + 1);
                const rect = range.getBoundingClientRect();
                return {x: rect.left + 1, y: (rect.top + rect.bottom) / 2,
                        lineHeight: parseFloat(getComputedStyle(li).lineHeight)};
            }
            return null;
        }"""
    )
    assert phrase is not None
    start = (phrase["x"], phrase["y"])
    end = (box["x"] + box["width"] - 4, phrase["y"] + phrase["lineHeight"])
    for point in (start, end):
        assert 0 <= point[0] <= viewport["width"], (point, viewport)
        assert 0 <= point[1] <= viewport["height"], (point, viewport)
    page.mouse.move(*start)
    page.mouse.down()
    page.mouse.move(*end, steps=10)
    page.mouse.up()
    selection = " ".join(page.evaluate("() => window.getSelection().toString()").split())
    assert "A cell that recognizes the displayed pieces" in selection, selection
    assert page.url == start_url

    # Keyboard-only: every one of the 38 citations is reachable in document
    # order and shows a visible outline. Reload first so sequential focus
    # starts at the top of the document instead of the dragged paragraph.
    page.goto(f"{live_server}/", wait_until="load")
    page.evaluate("document.fonts.ready")
    focused: list[dict[str, Any]] = []
    for _ in range(240):
        page.keyboard.press("Tab")
        state = page.evaluate(
            """() => {
                const element = document.activeElement;
                if (!element) return null;
                const style = getComputedStyle(element);
                const rect = element.getBoundingClientRect();
                return {
                    href: element.getAttribute && element.getAttribute('href'),
                    cite: element.matches && element.matches('a.cite'),
                    outlineStyle: style.outlineStyle,
                    outlineWidth: style.outlineWidth,
                    left: rect.left,
                    right: rect.right,
                };
            }"""
        )
        assert state is not None
        if state["cite"]:
            focused.append(state)
        if len(focused) == len(CITATION_LINKS):
            break

    assert [state["href"] for state in focused] == CITATION_LINKS, [s["href"] for s in focused]
    for state in focused:
        assert state["outlineStyle"] != "none", state
        assert float(state["outlineWidth"].removesuffix("px")) > 0, state
        assert state["left"] >= -0.5 and state["right"] <= 390 + 1, state


#: Review round 1 blocker: locate the last visible character of the text that
#: precedes a citation and prove the 44 x 44 citation target does not sit over
#: it. Returns the drag points and whether the pointer over that glyph already
#: resolves to the citation's anchor.
CITATION_NEIGHBOUR_SCRIPT = """(marker) => {
    const block = marker.closest('p, li, dd, dt');
    if (!block) return {error: 'citation has no text block'};
    marker.scrollIntoView({block: 'center'});
    const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT);
    const preceding = [];
    let node;
    while ((node = walker.nextNode())) {
        const parent = node.parentElement;
        if (parent !== null && parent.closest('a.cite') !== null) continue;
        if (marker.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_PRECEDING) {
            preceding.push(node);
        }
    }
    // Walk the rendered text backwards so a punctuation element of its own
    // still yields the immediate visible character before the citation.
    let previous = null;
    let charIndex = -1;
    for (let index = preceding.length - 1; index >= 0 && previous === null; index -= 1) {
        const candidate = preceding[index];
        let last = candidate.textContent.length - 1;
        while (last >= 0 && /\\s/.test(candidate.textContent[last])) last -= 1;
        if (last >= 0) {
            previous = candidate;
            charIndex = last;
        }
    }
    if (!previous) return {error: 'no visible character before the citation'};
    const range = document.createRange();
    range.setStart(previous, charIndex);
    range.setEnd(previous, charIndex + 1);
    const charRect = range.getBoundingClientRect();
    const markerRect = marker.getBoundingClientRect();
    const x = (charRect.left + charRect.right) / 2;
    const y = (charRect.top + charRect.bottom) / 2;
    const hit = document.elementFromPoint(x, y);
    return {
        href: marker.getAttribute('href'),
        char: previous.textContent[charIndex],
        start: {x, y},
        end: {x: Math.max(2, x - 55), y},
        hitIsCitation: hit !== null && hit.closest('a.cite') !== null,
        charRect: {left: charRect.left, right: charRect.right,
                   top: charRect.top, bottom: charRect.bottom},
        markerRect: {left: markerRect.left, right: markerRect.right,
                     top: markerRect.top, bottom: markerRect.bottom},
        viewport: {width: window.innerWidth, height: window.innerHeight},
    };
}"""


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [390, 1440])
def test_home_citation_targets_leave_preceding_text_selectable(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """AC7a: the 44 x 44 citation target never intercepts neighbouring text."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    start_url = page.url
    markers = page.locator("a.cite")
    assert markers.count() == 38
    assert [markers.nth(index).get_attribute("href") for index in range(38)] == CITATION_LINKS

    for index in range(markers.count()):
        state = markers.nth(index).evaluate(CITATION_NEIGHBOUR_SCRIPT)
        assert "error" not in state, (index, state)
        assert state["char"] not in " ", state
        assert not state["hitIsCitation"], (state["href"], state)
        for point in (state["start"], state["end"]):
            assert 0 <= point["x"] <= state["viewport"]["width"], (state, point)
            assert 0 <= point["y"] <= state["viewport"]["height"], (state, point)

        page.mouse.move(state["start"]["x"], state["start"]["y"])
        page.mouse.down()
        page.mouse.move(state["end"]["x"], state["end"]["y"], steps=10)
        page.mouse.up()
        selection = page.evaluate("() => window.getSelection().toString()")
        assert selection.strip(), (state["href"], state, selection)
        assert page.url == start_url, (state["href"], page.url)


#: Owner round 3: the approved copy moves the sentence period in front of the
#: `[12]` marker, which advances that anchor three CSS px along its line. The
#: 44 x 44 hit region must keep the footprint it had while the period followed
#: the marker, so no point on the preceding visual line that was free for text
#: selection becomes intercepted. The script measures the region and the hit
#: state of a fine sample grid over that line in the approved copy and in the
#: pre-change copy restored in place, then restores the approved copy.
CITATION_FOOTPRINT_SCRIPT = """(index) => {
    const marker = [...document.querySelectorAll('a.cite')][index];
    const block = marker.closest('p, li, dd, dt');
    const hit = (x, y) => {
        const element = document.elementFromPoint(x, y);
        return element === marker || (element !== null && marker.contains(element));
    };
    const region = () => {
        const rect = marker.getBoundingClientRect();
        const yProbe = rect.top - 4;
        let left = null;
        let right = null;
        for (let x = Math.floor(rect.left) - 80; x <= Math.ceil(rect.right) + 80; x += 1) {
            if (hit(x, yProbe)) { if (left === null) left = x; right = x; }
        }
        if (left === null) return null;
        const regionLeft = bisect(left - 1.5, left + 0.5, (x) => hit(x, yProbe));
        const regionRight = bisect(right + 1.5, right - 0.5, (x) => hit(x, yProbe));
        const cx = (regionLeft + regionRight) / 2;
        let top = null;
        let bottom = null;
        for (let y = Math.floor(rect.top) - 40; y <= Math.ceil(rect.bottom) + 40; y += 1) {
            if (hit(cx, y)) { if (top === null) top = y; bottom = y; }
        }
        const regionTop = bisect(top - 1.5, top + 0.5, (y) => hit(cx, y));
        const regionBottom = bisect(bottom + 1.5, bottom - 0.5, (y) => hit(cx, y));
        return {left: regionLeft, right: regionRight,
                top: regionTop, bottom: regionBottom};
    };
    const bisect = (outside, inside, contains) => {
        for (let step = 0; step < 20; step += 1) {
            const middle = (outside + inside) / 2;
            if (contains(middle)) inside = middle; else outside = middle;
        }
        return (outside + inside) / 2;
    };
    const characters = () => {
        const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT);
        const found = [];
        let node;
        let nodeIndex = -1;
        while ((node = walker.nextNode())) {
            nodeIndex += 1;
            const text = node.textContent;
            for (let offset = 0; offset < text.length; offset += 1) {
                if (/\\s/.test(text[offset])) continue;
                const range = document.createRange();
                range.setStart(node, offset);
                range.setEnd(node, offset + 1);
                const rect = range.getBoundingClientRect();
                if (rect.width === 0 && rect.height === 0) continue;
                found.push({
                    char: text[offset],
                    key: `${nodeIndex}:${offset}`,
                    inMarker: marker.contains(node),
                    left: rect.left, right: rect.right,
                    top: rect.top, bottom: rect.bottom,
                });
            }
        }
        return found;
    };
    const measure = () => {
        const rect = marker.getBoundingClientRect();
        const hitRegion = region();
        const chars = characters();
        const ownLine = chars.filter((item) => !item.inMarker
            && item.top < rect.bottom && item.bottom > rect.top);
        const lineTop = Math.min(...ownLine.map((item) => item.top));
        const above = chars.filter((item) => !item.inMarker
            && item.bottom <= lineTop + 0.5);
        const lowest = Math.max(...above.map((item) => item.bottom), -Infinity);
        const previousLine = above.filter((item) => item.bottom > lowest - 1);
        const sampled = {};
        const free = [];
        for (const item of previousLine) {
            for (let step = 1; step <= 19; step += 1) {
                const fx = step / 20;
                const x = item.left + (item.right - item.left) * fx;
                for (const fy of [0.15, 0.5, 0.85]) {
                    const y = item.top + (item.bottom - item.top) * fy;
                    const key = `${item.key}@${fx.toFixed(2)},${fy}`;
                    const inside = hit(x, y);
                    sampled[key] = inside;
                    if (!inside) free.push({key, x, y});
                }
            }
        }
        const sameLineFree = ownLine.every((item) => [0.5, 0.85].every((fy) => {
            const x = (item.left + item.right) / 2;
            return !hit(x, item.top + (item.bottom - item.top) * fy);
        }));
        return {
            region: hitRegion,
            previousLineText: previousLine.map((item) => item.char).join(''),
            sampled, free, sameLineFree,
        };
    };
    marker.scrollIntoView({block: 'center'});
    const approved = measure();
    // The pre-change state is the pre-change copy with the base `.cite`
    // geometry: dropping the zero-advance period and putting the period after
    // the marker restores the copy the comparison head served.
    const period = block.querySelector('.cite-period');
    const periodParent = period.parentNode;
    const periodNext = period.nextSibling;
    period.remove();
    const dot = document.createTextNode('.');
    marker.after(dot);
    const previous = measure();
    dot.remove();
    periodParent.insertBefore(period, periodNext);
    return {
        href: marker.getAttribute('href'),
        approved, previous,
        viewport: {width: window.innerWidth, height: window.innerHeight},
    };
}"""


def _citation_index(page: Any, href: str) -> int:
    """Return the document-order index of the first citation with `href`."""
    markers = page.locator("a.cite")
    destinations = [markers.nth(index).get_attribute("href") for index in range(markers.count())]
    return destinations.index(href)


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [390, 1440])
def test_home_source_12_hit_region_keeps_its_pre_change_footprint(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """AC7a: the [12] marker intercepts no text point it did not intercept before."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    state = page.evaluate(CITATION_FOOTPRINT_SCRIPT, _citation_index(page, "#source-12"))
    assert state["href"] == "#source-12"
    approved = state["approved"]
    previous = state["previous"]
    assert approved["region"] is not None and previous["region"] is not None
    assert approved["previousLineText"] == previous["previousLineText"]
    assert approved["previousLineText"], state

    # Still a fully usable 44 x 44 region (one device px of hit-test rounding is
    # allowed), and never larger than the pre-change footprint it stays inside.
    assert 43.5 <= approved["region"]["right"] - approved["region"]["left"] <= 45.5, approved
    assert 43.5 <= approved["region"]["bottom"] - approved["region"]["top"] <= 45.5, approved
    assert approved["region"]["right"] <= previous["region"]["right"] + 0.1, (
        approved["region"],
        previous["region"],
    )
    assert approved["region"]["left"] >= previous["region"]["left"] - 0.1, (
        approved["region"],
        previous["region"],
    )

    # Every sampled point of the preceding visual line that was free with the
    # pre-change copy must still be free with the approved copy.
    assert set(approved["sampled"]) == set(previous["sampled"])
    newly = sorted(
        key
        for key, intercepted in approved["sampled"].items()
        if intercepted and not previous["sampled"][key]
    )
    assert newly == [], (width, scheme, newly)
    # The waived pre-change overlap exists, so the comparison is not vacuous.
    assert any(previous["sampled"].values()), (width, scheme)
    # The word directly before the marker stays free in both copies.
    assert previous["sameLineFree"], (width, scheme, state)
    assert approved["sameLineFree"], (width, scheme, state)


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [390, 1440])
def test_home_source_12_preceding_line_text_stays_selectable_and_inactive(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """AC7a: text points free before the [12] period move select and stay inert."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    start_url = page.url
    state = page.evaluate(CITATION_FOOTPRINT_SCRIPT, _citation_index(page, "#source-12"))
    viewport = state["viewport"]
    # Text points just past the region's right edge are the ones a region that
    # shifted along with the moved period would newly obscure; the pre-change
    # copy leaves each of them free for text selection.
    right = state["previous"]["region"]["right"]
    points = sorted(
        (point for point in state["previous"]["free"] if right + 0.4 <= point["x"] <= right + 2.9),
        key=lambda point: point["x"],
    )[:3]
    assert points, (width, scheme, state["previous"]["region"])

    for point in points:
        assert 0 <= point["x"] <= viewport["width"], (point, viewport)
        assert 0 <= point["y"] <= viewport["height"], (point, viewport)
        page.mouse.move(point["x"], point["y"])
        page.mouse.down()
        page.mouse.move(max(2.0, point["x"] - 45), point["y"], steps=10)
        page.mouse.up()
        selection = page.evaluate("() => window.getSelection().toString()")
        assert selection.strip(), (width, scheme, point, selection)
        assert page.url == start_url, (width, scheme, point, page.url)

    for point in points:
        page.mouse.click(point["x"], point["y"])
        assert page.url == start_url, (width, scheme, point, page.url)


#: Reviewer run 441 counterexample: at 1440 CSS px the `l` of the preceding visual
#: line's word `baseline` sat just past the [12] region's right edge, and after the
#: approved period move a region that followed the marker there intercepted it.
#: The point at 60% of the character's width and 85% of its height was free to
#: select and did not activate the citation. This replays that exact point.
CITATION_COUNTEREXAMPLE_SCRIPT = """(index) => {
    const marker = [...document.querySelectorAll('a.cite')][index];
    marker.scrollIntoView({block: 'center'});
    const block = marker.closest('p, li, dd, dt');
    const rect = marker.getBoundingClientRect();
    const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT);
    const chars = [];
    let node;
    while ((node = walker.nextNode())) {
        if (marker.contains(node)) continue;
        const text = node.textContent;
        for (let offset = 0; offset < text.length; offset += 1) {
            if (/\\s/.test(text[offset])) continue;
            const range = document.createRange();
            range.setStart(node, offset);
            range.setEnd(node, offset + 1);
            const r = range.getBoundingClientRect();
            if (r.width === 0 && r.height === 0) continue;
            chars.push({char: text[offset], r});
        }
    }
    const ownLine = chars.filter((c) => c.r.top < rect.bottom && c.r.bottom > rect.top);
    const lineTop = Math.min(...ownLine.map((c) => c.r.top));
    const above = chars.filter((c) => c.r.bottom <= lineTop + 0.5);
    const lowest = Math.max(...above.map((c) => c.r.bottom), -Infinity);
    const previous = above.filter((c) => c.r.bottom > lowest - 1);
    const text = previous.map((c) => c.char).join('');
    let start = -1;
    for (let i = 0; i + 8 <= text.length; i += 1) {
        if (text.slice(i, i + 8) === 'baseline') { start = i; break; }
    }
    if (start < 0) return {error: 'baseline is not on the preceding line', text};
    const target = previous[start + 4];
    if (target.char !== 'l') return {error: 'unexpected character', char: target.char, text};
    const x = target.r.left + (target.r.right - target.r.left) * 0.6;
    const y = target.r.top + (target.r.bottom - target.r.top) * 0.85;
    const element = document.elementFromPoint(x, y);
    return {
        href: marker.getAttribute('href'),
        text,
        point: {x, y},
        char: target.char,
        rect: {left: target.r.left, right: target.r.right,
               top: target.r.top, bottom: target.r.bottom},
        hit: element === marker || (element !== null && marker.contains(element)),
        viewport: {width: window.innerWidth, height: window.innerHeight},
    };
}"""


@pytest.mark.parametrize("profile", ["chromium"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1440])
def test_home_source_12_reviewer_counterexample_point_stays_free(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """AC7a: the reviewer's preceding-line point stays selectable and inert."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    start_url = page.url
    state = page.evaluate(CITATION_COUNTEREXAMPLE_SCRIPT, _citation_index(page, "#source-12"))
    assert state.get("error") is None, (width, scheme, state)
    assert state["href"] == "#source-12"
    assert state["char"] == "l"
    assert not state["hit"], (width, scheme, state)
    point = state["point"]
    viewport = state["viewport"]
    assert 0 <= point["x"] <= viewport["width"] and 0 <= point["y"] <= viewport["height"]

    page.mouse.move(point["x"], point["y"])
    page.mouse.down()
    page.mouse.move(point["x"] - 45, point["y"], steps=10)
    page.mouse.up()
    selection = page.evaluate("() => window.getSelection().toString()")
    assert selection.strip(), (width, scheme, point, selection)
    assert page.url == start_url, (width, scheme, point, page.url)

    page.mouse.click(point["x"], point["y"])
    assert page.url == start_url, (width, scheme, point, page.url)


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [390, 1440])
def test_home_visible_artwork_paints_and_connectors_are_local(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """AC7a: both visible variants use their own local paints and connector IDs."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    svgs = page.evaluate(ARTWORK_SCRIPT)
    assert len(svgs) == 2, svgs
    for svg in svgs:
        assert svg["missing"] == [], (svg["classes"], svg["missing"])
        assert svg["fills"], svg["classes"]
        if "home-art-week24" not in svg["classes"]:
            # The mechanism figure's wires and cell groups reference local IDs.
            assert svg["connectors"] >= 1, svg["classes"]
            assert svg["references"], svg["classes"]
        assert svg["background"], svg["classes"]
        background = parse_colour(svg["background"])
        assert background[3] > 0.99, svg["background"]
        for fill in svg["fills"]:
            colour = parse_colour(fill["fill"])
            assert colour[3] > 0.5, fill
            ratio = contrast_ratio(fill["fill"], svg["background"])
            assert ratio >= 4.5, (svg["classes"], fill["text"], fill["fill"], ratio)


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_home_and_methods_document_heights_through_footer_are_recorded(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
) -> None:
    """AC7a: record Home and Methods heights through the footer at 1440 x 900."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, 1440)
    recorded: dict[str, float] = {}
    for path in ("/", "/about/methods"):
        if path != "/":
            page.goto(f"{live_server}{path}", wait_until="load")
            page.evaluate("document.fonts.ready")
        state = page.evaluate(
            """() => ({
                height: document.documentElement.scrollHeight,
                footerBottom: document.querySelector('#footer').getBoundingClientRect().bottom
                    + window.scrollY,
            })"""
        )
        assert abs(state["height"] - state["footerBottom"]) <= 1, state
        assert state["height"] > 1000, state
        recorded[path] = state["height"]
        print(f"RECORD height {profile} {scheme} {path} = {state['height']}")
    assert set(recorded) == {"/", "/about/methods"}


# --- AC5: Methods recount, C6 link and responsive evidence -------------------

#: The pinned project-notes destination reused from Home `[3]`.
METHODS_NOTES_URL = (
    "https://github.com/schinto/immunogenicity-explorer/blob/"
    "79785be59b2b8f15c2b540ee0ea4faa43c2ac1a2/docs/research/"
    "lessons_for_immunogenicity_explorer.md"
)

#: The verified counts every profile must expose as text.
METHODS_COUNTS = (
    "3,334",
    "3,281",
    "2,705",
    "629",
    "726",
    "139",
    "79",
    "111",
    "1,974",
    "1,791",
    "74",
    "67",
)

METHODS_SECTIONS = (
    "#methods-selection",
    "#methods-xn",
    "#methods-terms",
    "#methods-limits",
    "#methods-counts",
    "#methods-validation",
    "#methods-discrepancies",
    "#methods-eligibility",
    "#methods-references",
)

BRANCHES_SCRIPT = """() => [...document.querySelectorAll('.eligibility-branches > li')]
    .map((item) => {
        const box = item.getBoundingClientRect();
        return {left: box.left, right: box.right, top: box.top, bottom: box.bottom};
    })"""

EVIDENCE_LINKS_SCRIPT = """() => [...document.querySelectorAll('.methods-evidence-link')]
    .map((link) => {
        const box = link.getBoundingClientRect();
        return {
            href: link.getAttribute('href'),
            width: box.width,
            height: box.height,
            left: box.left,
            right: box.right,
        };
    })"""


def _clinical_row(**overrides: str) -> dict[str, str]:
    """Build one controlled clinical record for the pinned-source fixture."""
    values = dict.fromkeys(data_v2.CLINICAL_FIELDS, "")
    values.update(
        {
            "Trial ID": "CT9001",
            "IDC Row identifier": "CT9001_A1_001",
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
        }
    )
    values.update(overrides)
    return values


def _csv_bytes(fields: Sequence[str], records: list[dict[str, str]]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(fields)
    writer.writerows([[record[field] for field in fields] for record in records])
    return buffer.getvalue().encode("utf-8")


def _write_c6_dataset(directory: Path) -> None:
    """Write the four verified files with rows that fill the C6 diagnostics."""
    directory.mkdir(parents=True, exist_ok=True)
    clinical = [
        _clinical_row(),
        _clinical_row(
            **{
                "IDC Row identifier": "CT9001_A2_001",
                "Number of Patients analyzed for ADA": "8",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "12",
            }
        ),
        _clinical_row(
            **{
                "Trial ID": "CT9002",
                "IDC Row identifier": "CT9002_A1_001",
                "Number of Patients analyzed for ADA": "6",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "20",
            }
        ),
        _clinical_row(
            **{
                "Trial ID": "CT9003",
                "IDC Row identifier": "CT9003_A1_001",
                "Molecule Assessed for ADA INN Name": "Beta",
                "Therapeutic Assessed for ADA ID": "T2",
                "Therapeutic Exposure Status": "Therapeutic Naive",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "10",
            }
        ),
        _clinical_row(
            **{
                "Trial ID": "CT9004",
                "IDC Row identifier": "CT9004_A1_001",
                "Number of Patients analyzed for ADA": "",
                "Number of ADA+ patients": "",
                "Frequency of ADA+ patients": "95",
            }
        ),
    ]
    therapeutics = [
        {
            **dict.fromkeys(data_v2.THERAPEUTIC_FIELDS, ""),
            "Therapeutic ID": "T1",
            "Protein Modality": "Protein",
            "Species": "Human",
        },
        {
            **dict.fromkeys(data_v2.THERAPEUTIC_FIELDS, ""),
            "Therapeutic ID": "T2",
            "Protein Modality": "Protein",
            "Species": "Human",
        },
    ]
    controlled = [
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
    ]
    variables = [
        {"Table": "clinical_trials", "Column Header": "Trial ID", "Explanation": "Trial."},
        {"Table": "therapeutics", "Column Header": "Therapeutic ID", "Explanation": "Product."},
    ]
    (directory / "clinical_trials.csv").write_bytes(_csv_bytes(data_v2.CLINICAL_FIELDS, clinical))
    (directory / "therapeutics.csv").write_bytes(
        _csv_bytes(data_v2.THERAPEUTIC_FIELDS, therapeutics)
    )
    (directory / "controlled_language.csv").write_bytes(
        _csv_bytes(["Table", "Column Header", "Allowed Value", "Value Order"], controlled)
    )
    (directory / "variables_explained.csv").write_bytes(
        _csv_bytes(["Table", "Column Header", "Explanation"], variables)
    )


@pytest.fixture
def c6_dataset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Serve a controlled pinned source so the real C6 panel can render."""
    directory = tmp_path / "methods-c6-data"
    _write_c6_dataset(directory)
    digests = {
        name: hashlib.sha256((directory / name).read_bytes()).hexdigest()
        for name in V2_RUNTIME_FILES
    }
    original_files = data_v2.FILES
    data_v2.FILES = {**original_files, **digests}
    monkeypatch.setenv("IDA_DATA_DIR", str(directory))
    api_v2.reset_v2_cache()
    try:
        yield directory
    finally:
        data_v2.FILES = original_files
        api_v2.reset_v2_cache()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_methods_documents_the_recount_without_script(
    browser: object,
    open_page: Any,
    live_server: str,
    loopback_guard: Any,
    scheme: str,
) -> None:
    """AC5: Methods is complete HTML without JavaScript in both themes."""
    page = open_page(
        browser,
        java_script_enabled=False,
        color_scheme=scheme,
        viewport={"width": 1440, "height": 900},
    )
    response = page.goto(f"{live_server}/about/methods", wait_until="load")

    assert response is not None and response.status == 200
    assert page.locator("h1").inner_text().strip() == "Methods"
    assert page.locator("script").count() == 0
    assert page.locator("#unavailable").count() == 0
    for selector in METHODS_SECTIONS:
        assert page.locator(selector).count() == 1, selector

    prose = " ".join(page.locator("main").inner_text().split())
    for token in METHODS_COUNTS:
        assert token in prose, token
    assert "reported by the paper; not reconstructed from this data release" in prose

    links = page.eval_on_selector_all(".methods-evidence-link", EVIDENCE_LINKS_SCRIPT)
    assert [link["href"] for link in links] == [
        METHODS_NOTES_URL,
        METHODS_NOTES_URL,
        "/overview#panel-c6",
    ]
    assert_exact_navigation(page, "Methods no script", "Methods")

    # Where space permits the two eligibility branches sit side by side.
    branches = page.eval_on_selector_all(".eligibility-branches > li", BRANCHES_SCRIPT)
    assert len(branches) == 2
    assert abs(branches[0]["top"] - branches[1]["top"]) <= 2, branches
    assert branches[0]["right"] <= branches[1]["left"] + 1, branches
    state = page.evaluate(
        """() => ({
            scrollWidth: document.documentElement.scrollWidth,
            clientWidth: document.documentElement.clientWidth,
        })"""
    )
    assert state["scrollWidth"] <= state["clientWidth"] + 1
    assert loopback_guard.blocked == [], loopback_guard.blocked


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_methods_phone_targets_are_usable_and_branches_stack(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    loopback_guard: Any,
    profile: str,
    scheme: str,
) -> None:
    """AC7/AC7a: 390 px targets reach 44 px, the branches stack and nothing clips."""
    page = open_page(
        _engine(request, profile),
        **phone_context(playwright_session, profile, scheme),
    )
    page.goto(f"{live_server}/about/methods", wait_until="load")

    state = page.evaluate(
        """() => ({
            viewportWidth: window.innerWidth,
            scrollWidth: document.documentElement.scrollWidth,
            clientWidth: document.documentElement.clientWidth,
        })"""
    )
    assert state["scrollWidth"] <= state["clientWidth"] + 1

    links = page.eval_on_selector_all(".methods-evidence-link", EVIDENCE_LINKS_SCRIPT)
    assert len(links) == 3
    for link in links:
        assert link["height"] >= 44, link
        assert link["width"] >= 44, link
        assert link["left"] >= 0 and link["right"] <= state["viewportWidth"] + 1, link

    branches = page.eval_on_selector_all(".eligibility-branches > li", BRANCHES_SCRIPT)
    assert len(branches) == 2
    assert branches[1]["top"] >= branches[0]["bottom"] - 1, branches

    # The figure information is real text, not a CSS-only label.
    assert page.evaluate(
        """() => [...document.querySelectorAll('.eligibility-branches li')]
            .every((item) => item.innerText.trim().length > 0)"""
    )
    assert page.evaluate(
        """() => {
            const item = document.querySelector('.eligibility-branches li');
            const style = getComputedStyle(item, '::before');
            return style.content === 'none' || style.content === 'normal';
        }"""
    )

    # Keyboard traversal reaches the C6 link with a visible focus ring.
    focused: dict[str, Any] | None = None
    for _ in range(80):
        page.keyboard.press("Tab")
        candidate = page.evaluate(
            """() => {
                const element = document.activeElement;
                const style = getComputedStyle(element);
                return {
                    href: element.getAttribute('href'),
                    outlineStyle: style.outlineStyle,
                    outlineWidth: style.outlineWidth,
                };
            }"""
        )
        if candidate["href"] == "/overview#panel-c6":
            focused = candidate
            break
    assert focused is not None, "keyboard traversal never reached the C6 link"
    assert focused["outlineStyle"] != "none", focused
    assert float(focused["outlineWidth"].removesuffix("px")) > 0, focused
    assert loopback_guard.blocked == [], loopback_guard.blocked


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_methods_c6_link_reaches_the_visible_diagnostics_panel(
    browser: object,
    open_page: Any,
    live_server: str,
    loopback_guard: Any,
    c6_dataset: Path,
    scheme: str,
) -> None:
    """AC5: the real Methods link activates the real, visible C6 target."""
    page = open_page(browser, color_scheme=scheme, viewport={"width": 1440, "height": 900})
    page.goto(f"{live_server}/about/methods", wait_until="load")

    link = page.locator('a[href="/overview#panel-c6"]')
    assert link.count() == 1
    link.click()

    page.wait_for_url(f"{live_server}/overview#panel-c6")
    page.wait_for_selector("#panel-c6", state="attached")
    page.wait_for_function(
        """() => {
            const panel = document.querySelector('#panel-c6');
            if (!panel) return false;
            const box = panel.getBoundingClientRect();
            return box.height > 0 && box.top < window.innerHeight;
        }"""
    )
    assert page.locator("#panel-c6").is_visible()
    assert page.locator("#panel-c6-title").count() == 1
    assert page.evaluate("() => location.hash") == "#panel-c6"
    assert_exact_navigation(page, "Overview from Methods", "Overview")
    assert loopback_guard.blocked == [], loopback_guard.blocked


# --- Review round 1: real citation target and the phone C6 journey -----------

_COUNTS_TARGET_SCRIPT = """(element) => {
    element.scrollIntoView({block: 'center'});
    const rect = element.getBoundingClientRect();
    const cx = rect.left + rect.width / 2;
    const cy = rect.top + rect.height / 2;
    const offsets = [
        ['center', 0, 0],
        ['left', -21, 0],
        ['right', 21, 0],
        ['above', 0, -21],
        ['below', 0, 21],
    ];
    const points = {};
    for (const [name, dx, dy] of offsets) {
        const x = cx + dx;
        const y = cy + dy;
        points[name] = {x, y, hits: document.elementFromPoint(x, y) === element};
    }
    const collisions = [...document.querySelectorAll('#methods-counts a')]
        .filter((anchor) => anchor !== element)
        .filter((anchor) => {
            const other = anchor.getBoundingClientRect();
            return other.left < cx + 22 && other.right > cx - 22
                && other.top < cy + 22 && other.bottom > cy - 22;
        })
        .map((anchor) => anchor.getAttribute('href'));
    return {
        width: rect.width,
        height: rect.height,
        points,
        collisions,
        scrollWidth: document.documentElement.scrollWidth,
        clientWidth: document.documentElement.clientWidth,
    };
}"""


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_methods_counts_citation_target_hits_and_activates_on_phone(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    loopback_guard: Any,
    profile: str,
    scheme: str,
) -> None:
    """AC7: the new [1] paper citation has a real 44 x 44 target on both phones."""
    page = open_page(
        _engine(request, profile), **phone_context(playwright_session, profile, scheme)
    )
    page.goto(f"{live_server}/about/methods", wait_until="load")

    marker = page.locator('#methods-counts a[href="#ref-1"]')
    assert marker.count() == 1
    geometry = marker.evaluate(_COUNTS_TARGET_SCRIPT)

    assert geometry["height"] <= 23, geometry
    for name, point in geometry["points"].items():
        assert point["hits"], (profile, scheme, name, point)
    assert geometry["collisions"] == [], (profile, scheme, geometry["collisions"])
    assert geometry["scrollWidth"] <= geometry["clientWidth"] + 1, geometry

    # Activate at the left inset, 21 px from the centre, not on the text itself.
    point = geometry["points"]["left"]
    page.mouse.click(point["x"], point["y"])
    page.wait_for_url(f"{live_server}/about/methods#ref-1")
    assert page.evaluate("() => location.hash") == "#ref-1"
    assert page.locator("#ref-1").count() == 1
    assert page.locator("#ref-1").is_visible()
    assert loopback_guard.blocked == [], loopback_guard.blocked


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_methods_c6_link_reaches_the_visible_panel_on_phone_profiles(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    loopback_guard: Any,
    c6_dataset: Path,
    profile: str,
    scheme: str,
) -> None:
    """AC5/AC7: the real Methods-to-C6 journey works on both 390 px engines."""
    page = open_page(
        _engine(request, profile), **phone_context(playwright_session, profile, scheme)
    )
    page.goto(f"{live_server}/about/methods", wait_until="load")

    link = page.locator('a[href="/overview#panel-c6"]')
    assert link.count() == 1
    link.click()

    page.wait_for_url(f"{live_server}/overview#panel-c6")
    page.wait_for_selector("#panel-c6", state="attached")
    page.wait_for_function(
        """() => {
            const panel = document.querySelector('#panel-c6');
            if (!panel) return false;
            const box = panel.getBoundingClientRect();
            return box.height > 0 && box.top < window.innerHeight;
        }"""
    )
    assert page.locator("#panel-c6").is_visible()
    assert page.locator("#panel-c6-title").count() == 1
    assert page.evaluate("() => location.hash") == "#panel-c6"
    assert_exact_navigation(page, f"Overview from Methods {profile} {scheme}", "Overview")
    assert loopback_guard.blocked == [], loopback_guard.blocked


# --- Spec 006 r6 Home body layout restoration --------------------------------

#: The approved r6 Home body tokens, resolved to computed sRGB strings.
HOME_TEAL = {"light": "rgb(0, 107, 101)", "dark": "rgb(117, 214, 198)"}
HOME_BUTTON = {"light": "rgb(0, 99, 93)", "dark": "rgb(136, 223, 207)"}
HOME_ON_BUTTON = {"light": "rgb(255, 255, 255)", "dark": "rgb(15, 48, 46)"}
HOME_TINT = {"light": "rgb(226, 242, 239)", "dark": "rgb(35, 70, 64)"}
HOME_SHEET = {"light": "rgb(255, 255, 255)", "dark": "rgb(25, 43, 57)"}
HOME_LINE = {"light": "rgb(181, 198, 210)", "dark": "rgb(88, 114, 132)"}
HOME_FOCUS = {"light": "rgb(133, 64, 175)", "dark": "rgb(229, 172, 255)"}
HOME_MUTED = {"light": "rgb(70, 97, 117)", "dark": "rgb(182, 204, 217)"}
HOME_INK = {"light": "rgb(22, 48, 70)", "dark": "rgb(230, 240, 245)"}

#: Desktop Chromium at 1440 x 900 and the two existing 390 CSS px phone profiles.
HOME_LAYOUT_PROFILES = [
    pytest.param("chromium", "light", 1440, id="chromium-desktop-light"),
    pytest.param("chromium", "dark", 1440, id="chromium-desktop-dark"),
    pytest.param("chromium", "light", 390, id="chromium-phone-light"),
    pytest.param("chromium", "dark", 390, id="chromium-phone-dark"),
    pytest.param("webkit", "light", 390, id="webkit-phone-light"),
    pytest.param("webkit", "dark", 390, id="webkit-phone-dark"),
]

HOME_LAYOUT_SCRIPT = r"""() => {
    const box = (element) => {
        if (!element) return null;
        const r = element.getBoundingClientRect();
        return {left: r.left, top: r.top, right: r.right, bottom: r.bottom,
                width: r.width, height: r.height};
    };
    const info = (selector) => {
        const element = document.querySelector(selector);
        if (!element) return null;
        const s = getComputedStyle(element);
        return {
            box: box(element),
            display: s.display,
            fontSize: s.fontSize,
            fontWeight: s.fontWeight,
            lineHeight: s.lineHeight,
            color: s.color,
            backgroundColor: s.backgroundColor,
            borderTopWidth: s.borderTopWidth,
            borderTopStyle: s.borderTopStyle,
            borderTopColor: s.borderTopColor,
            borderBottomWidth: s.borderBottomWidth,
            borderBottomStyle: s.borderBottomStyle,
            borderBottomColor: s.borderBottomColor,
            borderRadius: s.borderRadius,
            padding: s.padding,
            paddingTop: s.paddingTop,
            paddingRight: s.paddingRight,
            paddingBottom: s.paddingBottom,
            paddingLeft: s.paddingLeft,
            maxWidth: s.maxWidth,
            fontFamily: s.fontFamily,
            textTransform: s.textTransform,
            letterSpacing: s.letterSpacing,
            gridTemplateColumns: s.gridTemplateColumns,
            gap: s.gap,
            justifyContent: s.justifyContent,
            textDecorationLine: s.textDecorationLine,
            whiteSpace: s.whiteSpace,
            outlineStyle: s.outlineStyle,
            outlineWidth: s.outlineWidth,
            outlineColor: s.outlineColor,
            text: element.textContent.trim(),
        };
    };
    const boxes = (selector) => [...document.querySelectorAll(selector)].map(box);
    const visible = (element) => getComputedStyle(element).display !== 'none'
        && element.getClientRects().length > 0;
    const taskLinks = [...document.querySelectorAll('.home-task-list a')].map((link) => {
        const arrow = link.querySelector('svg.home-task-arrow');
        return {
            text: link.textContent.trim(),
            href: link.getAttribute('href'),
            box: box(link),
            color: getComputedStyle(link).color,
            display: getComputedStyle(link).display,
            justifyContent: getComputedStyle(link).justifyContent,
            textDecorationLine: getComputedStyle(link).textDecorationLine,
            arrow: arrow ? {
                box: box(arrow),
                pathBox: box(arrow.querySelector('path')),
                ariaHidden: arrow.getAttribute('aria-hidden'),
                focusable: arrow.getAttribute('focusable'),
                strokeAttribute: arrow.getAttribute('stroke'),
                stroke: getComputedStyle(arrow).stroke,
                strokeWidth: getComputedStyle(arrow).strokeWidth,
                parentIsLink: arrow.parentElement === link,
            } : null,
        };
    });
    const taskItems = [...document.querySelectorAll('.home-task-list li')].map((item) => {
        const s = getComputedStyle(item);
        return {
            box: box(item),
            borderTopWidth: s.borderTopWidth,
            borderTopStyle: s.borderTopStyle,
            borderTopColor: s.borderTopColor,
            borderBottomWidth: s.borderBottomWidth,
            borderBottomStyle: s.borderBottomStyle,
            borderBottomColor: s.borderBottomColor,
        };
    });
    const questions = [...document.querySelectorAll('.home-question')].map((article) => {
        const s = getComputedStyle(article);
        const heading = article.querySelector('h3');
        return {
            box: box(article),
            heading: heading ? heading.textContent.trim() : null,
            headingBox: box(heading),
            borderTopWidth: s.borderTopWidth,
            borderTopStyle: s.borderTopStyle,
            borderTopColor: s.borderTopColor,
            paragraphs: [...article.querySelectorAll('p')]
                .filter((paragraph) => !paragraph.closest('.home-frequency'))
                .map((paragraph) => ({
                    box: box(paragraph),
                    maxWidth: getComputedStyle(paragraph).maxWidth,
                })),
        };
    });
    const frequencyBody = document.querySelector('.home-frequency-body');
    const frequencyChildren = frequencyBody
        ? [...frequencyBody.children]
            .filter((child) => getComputedStyle(child).display !== 'none'
                && child.getClientRects().length > 0)
            .map((child) => box(child))
        : [];
    const spectrum = [...document.querySelectorAll('#mechanism-figure .illus')]
        .filter(visible)
        .map((element) => {
            const svg = element.querySelector('svg');
            return {classes: String(element.className), box: box(element), svg: box(svg)};
        });
    const specialist = document.querySelector('.home-specialists');
    const specialistGrid = document.querySelector('.home-specialist-grid');
    const specialistChildren = specialistGrid
        ? [...specialistGrid.children].map((child) => {
            const s = getComputedStyle(child);
            return {
                box: box(child),
                borderTopWidth: s.borderTopWidth,
                borderTopStyle: s.borderTopStyle,
                borderTopColor: s.borderTopColor,
            };
        }) : [];
    const sourceItems = [...document.querySelectorAll(
        'ol.home-source-list > li[id^="source-"]')].map((item) => {
        const s = getComputedStyle(item);
        return {
            id: item.id,
            box: box(item),
            borderTopWidth: s.borderTopWidth,
            borderTopStyle: s.borderTopStyle,
            borderTopColor: s.borderTopColor,
            borderBottomWidth: s.borderBottomWidth,
        };
    });
    const sourceLinks = [...document.querySelectorAll(
        'ol.home-source-list > li[id^="source-"] > a')].map((link) => ({
        href: link.getAttribute('href'),
        box: box(link),
        display: getComputedStyle(link).display,
        color: getComputedStyle(link).color,
        height: link.getBoundingClientRect().height,
        width: link.getBoundingClientRect().width,
    }));
    const sourceMarkers = [...document.querySelectorAll(
        'ol.home-source-list > li[id^="source-"]')].map((item) => {
        const marker = getComputedStyle(item, '::marker');
        const anchor = item.querySelector(':scope > a');
        return {
            id: item.id,
            fontFamily: marker.fontFamily,
            fontSize: marker.fontSize,
            listStyleType: getComputedStyle(item.parentElement).listStyleType,
            listTag: item.parentElement.tagName,
            itemLeft: item.getBoundingClientRect().left,
            textLeft: anchor ? anchor.getBoundingClientRect().left : null,
        };
    });
    const legacyAliases = [...document.querySelectorAll('.home-source-alias')].map((alias) => ({
        id: alias.id,
        owner: alias.closest('li') ? alias.closest('li').id : null,
        tabIndex: alias.tabIndex,
        href: alias.getAttribute('href'),
        display: getComputedStyle(alias).display,
        visibility: getComputedStyle(alias).visibility,
    }));
    const splitCite = document.querySelector(
        '.home-question:nth-of-type(2) .cite-tail a.cite[href="#source-3"]');
    const citeLink = document.querySelector('.home-understand a.cite');
    const methodLink = document.querySelector('.home-method-link a');
    return {
        viewport: {width: window.innerWidth, height: window.innerHeight},
        overflow: {
            scrollWidth: document.documentElement.scrollWidth,
            clientWidth: document.documentElement.clientWidth,
        },
        hero: info('.home-hero'),
        heroMain: info('.home-hero-main'),
        heroTasks: info('.home-tasks'),
        h1: info('.home-hero h1'),
        lead: info('.home-lead'),
        actions: info('.home-actions'),
        primary: info('.home-action-primary'),
        secondary: info('.home-action-secondary'),
        taskTitle: info('.home-task-title'),
        taskItems,
        taskLinks,
        notice: info('.home-notice'),
        noticeStrong: info('.home-notice strong'),
        noticeParagraph: info('.home-notice p'),
        understand: info('.home-understand'),
        framing: info('.home-framing'),
        questions,
        citeColor: citeLink ? getComputedStyle(citeLink).color : null,
        methodLinkColor: methodLink ? getComputedStyle(methodLink).color : null,
        frequency: info('.home-frequency'),
        frequencyH4: info('.home-frequency h4'),
        frequencyCaption: info('.home-frequency figcaption p'),
        frequencyBody: info('.home-frequency-body'),
        frequencyChildren,
        frequencyIllus: box(document.querySelector('.home-frequency-body .illus')),
        equation: info('.home-equation'),
        frequencyItems: [...document.querySelectorAll('.home-frequency li')]
            .map((item) => item.textContent.trim()),
        mechanism: info('.home-mechanism'),
        mechanismKicker: info('.home-mechanism .home-kicker'),
        mechanismH2: info('.home-mechanism h2'),
        mechanismLayout: info('.home-mechanism-layout'),
        mechanismFigure: info('.home-mechanism-figure'),
        mechanismArt: spectrum,
        mechanismCopy: info('.home-mechanism-copy'),
        mechanismCaption: info('.home-mechanism-figure figcaption'),
        specialists: info('.home-specialists'),
        specialistsKicker: info('.home-specialists .home-kicker'),
        specialistsH2: info('.home-specialists h2'),
        specialistGrid: info('.home-specialist-grid'),
        specialistChildren,
        specialistParagraphs: [...document.querySelectorAll('.home-specialists p')].map((p) => ({
            box: box(p),
            maxWidth: getComputedStyle(p).maxWidth,
            width: p.getBoundingClientRect().width,
        })),
        specialistDefinitions: [...document.querySelectorAll('.home-specialists dd')].map((dd) => ({
            box: box(dd),
            maxWidth: getComputedStyle(dd).maxWidth,
            width: dd.getBoundingClientRect().width,
        })),
        context: info('.home-context'),
        bibliography: info('.home-bibliography'),
        bibliographyH2: info('.home-bibliography h2'),
        sourceList: info('.home-source-list'),
        sourceItems,
        sourceLinks,
        sourceMarkers,
        legacyAliases,
        groupContainers: document.querySelectorAll('.home-source-groups').length,
        splitCiteColor: splitCite ? getComputedStyle(splitCite).color : null,
        bibliographyDetails: document.querySelectorAll('.home-bibliography details').length,
    };
}"""


def _px(value: str) -> float:
    """Return a computed CSS pixel value as a float."""
    return float(value.removesuffix("px"))


def _track_pixels(value: str) -> list[float]:
    """Return the computed pixel track sizes of one CSS grid."""
    return [float(part.removesuffix("px")) for part in value.split() if part.endswith("px")]


def _layout_scale(width: int, minimum: float, preferred: float, maximum: float) -> float:
    """Return the expected clamp() value of the approved Home stylesheet."""
    return max(minimum, min(preferred, maximum))


def _home_focus_style(page: Any, selector: str, limit: int = 80) -> dict[str, Any]:
    """Tab to `selector` by keyboard and return its visible focus outline."""
    for _ in range(limit):
        page.keyboard.press("Tab")
        focused = page.evaluate(
            """sel => {
                const element = document.activeElement;
                if (!element || !element.matches(sel)) return null;
                const style = getComputedStyle(element);
                return {outlineStyle: style.outlineStyle, outlineWidth: style.outlineWidth,
                        outlineColor: style.outlineColor};
            }""",
            selector,
        )
        if focused is not None:
            return focused
    raise AssertionError(f"keyboard focus never reached {selector}")


def _assert_home_no_overflow(state: dict[str, Any], label: str) -> None:
    """Assert there is no horizontal page overflow in the measured page."""
    overflow = state["overflow"]
    assert overflow["scrollWidth"] <= overflow["clientWidth"] + 1, (label, overflow)


@pytest.mark.parametrize("profile,scheme,width", HOME_LAYOUT_PROFILES)
def test_home_hero_scale_split_and_teal_actions(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    loopback_guard: Any,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """Item 1: hero scale/spacing/columns and teal primary/secondary actions."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    state = page.evaluate(HOME_LAYOUT_SCRIPT)
    label = f"{profile}-{scheme}-{width}"
    _assert_home_no_overflow(state, label)

    hero = state["hero"]
    assert hero["display"] == "grid"
    assert hero["borderRadius"] == "5px"
    assert abs(_px(hero["paddingLeft"]) - _expected_hero_padding(width)) <= 0.6, hero["padding"]
    tracks = _track_pixels(hero["gridTemplateColumns"])
    if width >= 851:
        assert len(tracks) == 2, tracks
        assert 1.65 <= tracks[0] / tracks[1] <= 1.85, tracks
        assert state["heroMain"]["box"]["right"] < state["heroTasks"]["box"]["left"] - 40
        assert abs(state["heroMain"]["box"]["bottom"] - state["heroTasks"]["box"]["bottom"]) <= 1.5
    else:
        assert len(tracks) == 1, tracks
        assert state["heroMain"]["box"]["bottom"] <= state["heroTasks"]["box"]["top"]
        assert state["primary"]["box"]["bottom"] <= state["secondary"]["box"]["top"]

    h1 = state["h1"]
    expected_h1 = _layout_scale(width, 2.2 * 16, 0.042 * width, 3.8 * 16)
    assert abs(_px(h1["fontSize"]) - expected_h1) <= 0.5, (width, h1["fontSize"])
    assert int(h1["fontWeight"]) >= 650, h1["fontWeight"]
    assert float(h1["letterSpacing"].removesuffix("px")) < 0, h1["letterSpacing"]
    assert abs(_px(h1["lineHeight"]) / _px(h1["fontSize"]) - 1.04) <= 0.05
    lead = state["lead"]
    expected_lead = _layout_scale(width, 1.13 * 16, 0.02 * width, 1.37 * 16)
    assert abs(_px(lead["fontSize"]) - expected_lead) <= 0.5, (width, lead["fontSize"])
    assert lead["color"] == HOME_MUTED[scheme]

    teal = HOME_TEAL[scheme]
    primary = state["primary"]
    secondary = state["secondary"]
    assert primary["backgroundColor"] == HOME_BUTTON[scheme]
    assert primary["color"] == HOME_ON_BUTTON[scheme]
    assert secondary["color"] == teal
    assert secondary["borderTopColor"] == teal
    assert secondary["backgroundColor"] == "rgba(0, 0, 0, 0)"
    assert primary["backgroundColor"] != secondary["backgroundColor"]
    assert primary["color"] != secondary["color"]
    assert primary["borderRadius"] == "5px"
    assert primary["box"]["height"] >= 48
    assert secondary["box"]["height"] >= 48
    for link in state["taskLinks"]:
        assert link["color"] == teal
    assert state["citeColor"] == teal
    assert state["methodLinkColor"] == teal
    assert state["sourceLinks"][0]["color"] == teal
    # A named direct split citation in the measurement [1, 3] claim.
    assert state["splitCiteColor"] == teal
    assert contrast_ratio(primary["color"], primary["backgroundColor"]) >= 4.5
    assert contrast_ratio(secondary["color"], hero["backgroundColor"]) >= 4.5
    assert contrast_ratio(teal, hero["backgroundColor"]) >= 4.5
    assert contrast_ratio(state["notice"]["color"], state["notice"]["backgroundColor"]) >= 4.5

    focused = _home_focus_style(page, ".home-action-primary")
    assert focused["outlineStyle"] != "none"
    assert float(focused["outlineWidth"].removesuffix("px")) >= 2
    assert focused["outlineColor"] == HOME_FOCUS[scheme]
    assert loopback_guard.blocked == [], loopback_guard.blocked


def _expected_hero_padding(width: int) -> float:
    """Return the approved hero padding at a CSS width."""
    if width <= 520:
        return 20.0
    return max(24.0, min(0.042 * width, 60.0))


@pytest.mark.parametrize("profile,scheme,width", HOME_LAYOUT_PROFILES)
def test_home_task_links_render_as_separated_list_with_arrows(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """Item 2: the three exact task links form a ruled list with visible arrows."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    state = page.evaluate(HOME_LAYOUT_SCRIPT)
    _assert_home_no_overflow(state, f"{profile}-{scheme}-{width}")

    links = state["taskLinks"]
    assert [(link["text"], link["href"]) for link in links] == [
        ("Understand anti-drug antibodies (ADA)", "#ada"),
        ("Investigate cohorts", "/cohorts"),
        ("Review methods", "/about/methods"),
    ]
    assert len(state["taskItems"]) == 3
    line = HOME_LINE[scheme]
    for index, item in enumerate(state["taskItems"]):
        assert item["borderTopWidth"] == "1px"
        assert item["borderTopStyle"] == "solid"
        assert item["borderTopColor"] == line
        bottom = item["borderBottomWidth"] == "1px"
        assert bottom is (index == 2), (index, item)
        if bottom:
            assert item["borderBottomColor"] == line
        assert item["box"]["height"] >= 44
        if index:
            assert state["taskItems"][index - 1]["box"]["bottom"] <= item["box"]["top"] + 0.5
    for link in links:
        assert link["display"] == "flex"
        assert link["justifyContent"] == "space-between"
        assert link["color"] == HOME_TEAL[scheme]
        arrow = link["arrow"]
        assert arrow is not None, link["text"]
        assert arrow["parentIsLink"] is True
        assert arrow["ariaHidden"] == "true"
        assert arrow["focusable"] == "false"
        assert arrow["strokeAttribute"] == "currentColor"
        assert arrow["stroke"] == HOME_TEAL[scheme]
        assert _px(arrow["strokeWidth"]) > 0
        assert 16 <= arrow["box"]["width"] <= 20, arrow["box"]
        assert 16 <= arrow["box"]["height"] <= 20, arrow["box"]
        assert arrow["pathBox"]["width"] > 0 and arrow["pathBox"]["height"] > 0
        assert abs(arrow["box"]["right"] - link["box"]["right"]) <= 1.5
        assert arrow["box"]["left"] > link["box"]["left"] + link["box"]["width"] / 2
        centre = (arrow["box"]["top"] + arrow["box"]["bottom"]) / 2
        link_centre = (link["box"]["top"] + link["box"]["bottom"]) / 2
        assert abs(centre - link_centre) <= 2


@pytest.mark.parametrize("profile,scheme,width", HOME_LAYOUT_PROFILES)
def test_home_research_notice_is_exact_and_tinted(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """Item 3: the exact research notice sits in the approved tinted surface."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    state = page.evaluate(HOME_LAYOUT_SCRIPT)
    _assert_home_no_overflow(state, f"{profile}-{scheme}-{width}")

    notice = state["notice"]
    assert state["noticeStrong"]["text"] == "For research only"
    assert state["noticeParagraph"]["text"] == (
        "ADA rates of different therapeutics are not comparable without their clinical context. "
        "This page serves research only and makes no medical or regulatory statement."
    )
    assert notice["backgroundColor"] == HOME_TINT[scheme]
    assert notice["color"] == HOME_MUTED[scheme]
    assert state["noticeStrong"]["color"] == HOME_INK[scheme]
    assert notice["borderTopWidth"] == "0px"
    assert notice["borderRadius"] == "5px"
    assert notice["display"] == "grid"
    if width <= 520:
        assert len(_track_pixels(notice["gridTemplateColumns"])) == 1
        assert state["noticeStrong"]["box"]["bottom"] <= state["noticeParagraph"]["box"]["top"] + 1
    else:
        assert len(_track_pixels(notice["gridTemplateColumns"])) == 2
        assert state["noticeStrong"]["box"]["right"] <= state["noticeParagraph"]["box"]["left"]
    assert notice["box"]["height"] >= 44
    assert contrast_ratio(notice["color"], notice["backgroundColor"]) >= 4.5
    assert contrast_ratio(state["noticeStrong"]["color"], notice["backgroundColor"]) >= 4.5


@pytest.mark.parametrize("profile,scheme,width", HOME_LAYOUT_PROFILES)
def test_home_understand_ada_columns_separators_and_line_lengths(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """Item 4: desktop two-column explainer, narrow reading order, bounded lines."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    state = page.evaluate(HOME_LAYOUT_SCRIPT)
    _assert_home_no_overflow(state, f"{profile}-{scheme}-{width}")

    framing = state["framing"]
    questions = state["questions"]
    assert len(questions) == 4
    assert framing["text"] == "Understand anti-drug antibodies (ADA)"
    assert (
        page.locator("section.home-understand").get_attribute("aria-label")
        == "Understand anti-drug antibodies (ADA)"
    )
    assert [question["heading"] for question in questions] == [
        "What is immunogenicity?",
        "How is it measured?",
        "Why does it matter?",
        "What can this dataset show?",
    ]
    expected_framing = _layout_scale(width, 2.0 * 16, 0.032 * width, 2.9 * 16)
    assert abs(_px(framing["fontSize"]) - expected_framing) <= 0.5
    assert state["understand"]["display"] == "grid"
    tracks = _track_pixels(state["understand"]["gridTemplateColumns"])
    if width >= 851:
        assert len(tracks) == 2, tracks
        assert 1.95 <= tracks[1] / tracks[0] <= 2.25, tracks
        assert framing["box"]["right"] < questions[0]["box"]["left"] - 40
        assert abs(framing["box"]["top"] - questions[0]["box"]["top"]) <= 2
        assert abs(questions[0]["box"]["left"] - framing["box"]["right"] - 56) <= 3
    else:
        assert len(tracks) == 1, tracks
        assert framing["box"]["bottom"] <= questions[0]["box"]["top"]
        assert abs(framing["box"]["left"] - questions[0]["box"]["left"]) <= 1
        previous = framing["box"]
        for question in questions:
            assert question["box"]["top"] >= previous["bottom"] - 1
            assert abs(question["box"]["left"] - previous["left"]) <= 1
            previous = question["box"]
    line = HOME_LINE[scheme]
    for question in questions:
        assert question["borderTopWidth"] == "1px"
        assert question["borderTopStyle"] == "solid"
        assert question["borderTopColor"] == line
        assert question["box"]["width"] > 100
        for paragraph in question["paragraphs"]:
            assert paragraph["maxWidth"] != "none", paragraph
            maximum = _px(paragraph["maxWidth"])
            assert paragraph["box"]["width"] <= maximum + 1, paragraph
            if width >= 851:
                assert maximum < question["box"]["width"] - 40, (maximum, question["box"]["width"])
    if width >= 851:
        assert questions[0]["box"]["right"] > framing["box"]["right"] + 300
    assert abs(state["understand"]["box"]["top"] - framing["box"]["top"]) <= 20


@pytest.mark.parametrize("profile,scheme,width", HOME_LAYOUT_PROFILES)
def test_home_frequency_example_is_compact_card_with_large_teal_ui_equation(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """Item 5: compact worked-example card with exact large teal UI-font equation."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    state = page.evaluate(HOME_LAYOUT_SCRIPT)
    _assert_home_no_overflow(state, f"{profile}-{scheme}-{width}")

    card = state["frequency"]
    assert card["backgroundColor"] == HOME_SHEET[scheme]
    assert card["borderTopWidth"] == "1px"
    assert card["borderTopStyle"] == "solid"
    assert card["borderTopColor"] == HOME_LINE[scheme]
    assert card["borderRadius"] == "12px"
    assert _px(card["paddingLeft"]) == 18
    assert _px(card["paddingTop"]) == 16
    assert _px(card["paddingBottom"]) == 9
    assert card["maxWidth"] == "740px"
    assert card["box"]["width"] <= 741
    assert state["frequencyH4"]["text"] == "Reading one ADA frequency"
    assert state["frequencyCaption"]["text"] == "Week 24 · Illustrative example, not study data"
    assert state["frequencyCaption"]["color"] == HOME_MUTED[scheme]

    equation = state["equation"]
    assert equation["text"] == "4 / 16 = 25%"
    expected = _layout_scale(width, 1.75 * 16, 0.04 * width, 2.4 * 16)
    assert abs(_px(equation["fontSize"]) - expected) <= 0.5, (width, equation["fontSize"])
    assert _px(equation["fontSize"]) >= 28
    assert equation["color"] == HOME_TEAL[scheme]
    assert equation["fontFamily"].startswith("LedgerSans")
    assert "JetBrains" not in equation["fontFamily"]
    assert int(equation["fontWeight"]) >= 700
    assert equation["whiteSpace"] == "nowrap"
    assert abs(_px(equation["lineHeight"]) / _px(equation["fontSize"]) - 1.15) <= 0.05
    assert state["frequencyItems"] == [
        "Untested is not negative.",
        "This is not the share who ever tested positive.",
        "Different tests can give different results. Check the study context before comparing.",
    ]
    children = state["frequencyChildren"]
    assert len(children) == 2
    if width >= 601:
        assert children[0]["right"] < children[1]["left"]
        assert abs(children[0]["width"] - 248) <= 1
    else:
        assert children[0]["bottom"] <= children[1]["top"]


@pytest.mark.parametrize("profile,scheme,width", HOME_LAYOUT_PROFILES)
def test_home_mechanism_spans_width_with_steps_below_and_styled_kickers(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """Item 6: full-width desktop illustration, steps below, approved narrow layout."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    state = page.evaluate(HOME_LAYOUT_SCRIPT)
    _assert_home_no_overflow(state, f"{profile}-{scheme}-{width}")

    layout = state["mechanismLayout"]
    figure = state["mechanismFigure"]
    copy = state["mechanismCopy"]
    art = state["mechanismArt"]
    assert len(art) == 1, art
    if width >= 851:
        assert art[0]["classes"].endswith("home-art-wide"), art[0]["classes"]
        assert abs(figure["box"]["width"] - layout["box"]["width"]) <= 1
        assert abs(art[0]["svg"]["width"] - layout["box"]["width"]) <= 1.5
        assert abs(copy["box"]["width"] - (layout["box"]["width"] - 44) / 2) <= 2
    else:
        assert art[0]["classes"].endswith("home-art-signals"), art[0]["classes"]
        assert figure["box"]["width"] <= 460 + 1
        assert figure["box"]["width"] <= layout["box"]["width"] + 1
        assert abs(art[0]["svg"]["width"] - figure["box"]["width"]) <= 1.5
        assert copy["box"]["width"] <= layout["box"]["width"] + 1
    assert copy["box"]["top"] >= figure["box"]["bottom"] - 0.5
    assert copy["box"]["left"] <= figure["box"]["right"]

    for kicker, expected_text in (
        (state["mechanismKicker"], "ADA illustrated · Two signals meet"),
        (state["specialistsKicker"], "Dataset & methods"),
    ):
        assert kicker["text"] == expected_text
        assert kicker["textTransform"] == "uppercase"
        assert kicker["color"] == HOME_TEAL[scheme]
        assert int(kicker["fontWeight"]) >= 700
        assert abs(_px(kicker["fontSize"]) - 0.85 * 16) <= 0.3
        spacing = _px(kicker["letterSpacing"])
        assert 0.5 <= spacing <= 1.5, spacing
    assert state["mechanism"]["borderTopWidth"] == "1px"
    assert state["mechanism"]["borderTopColor"] == HOME_LINE[scheme]
    assert state["mechanismH2"]["text"] == "How anti-drug antibodies can form"


@pytest.mark.parametrize("profile,scheme,width", HOME_LAYOUT_PROFILES)
def test_home_specialists_is_bordered_area_with_bounded_lines(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """Item 7: separate bordered specialist area with bounded measure."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    state = page.evaluate(HOME_LAYOUT_SCRIPT)
    _assert_home_no_overflow(state, f"{profile}-{scheme}-{width}")

    specialists = state["specialists"]
    assert specialists["backgroundColor"] == HOME_SHEET[scheme]
    assert specialists["borderTopWidth"] == "1px"
    assert specialists["borderTopStyle"] == "solid"
    assert specialists["borderTopColor"] == HOME_LINE[scheme]
    assert specialists["borderRadius"] == "16px"
    expected_padding = _layout_scale(width, 20, 0.04 * width, 36)
    assert abs(_px(specialists["paddingLeft"]) - expected_padding) <= 0.6
    assert state["specialistsH2"]["text"] == "For specialists"
    assert state["context"]["backgroundColor"] == "rgba(0, 0, 0, 0)"
    assert _px(state["context"]["paddingLeft"]) == 0

    bounded = state["specialistParagraphs"] + state["specialistDefinitions"]
    assert bounded
    for item in bounded:
        assert item["maxWidth"] != "none", item
        assert item["width"] <= _px(item["maxWidth"]) + 1, item
        if width >= 851:
            assert _px(item["maxWidth"]) < specialists["box"]["width"] - 100

    children = state["specialistChildren"]
    assert len(children) == 4
    if width >= 851:
        assert abs(children[0]["box"]["top"] - children[1]["box"]["top"]) <= 1
        assert children[0]["box"]["right"] < children[1]["box"]["left"]
        for index in (2, 3):
            assert abs(children[index]["box"]["left"] - children[0]["box"]["left"]) <= 1
            assert abs(children[index]["box"]["right"] - children[1]["box"]["right"]) <= 1
            assert children[index]["borderTopWidth"] == "1px"
            assert children[index]["borderTopColor"] == HOME_LINE[scheme]
    else:
        for index in range(1, 4):
            assert children[index]["box"]["top"] >= children[index - 1]["box"]["bottom"] - 1
            assert abs(children[index]["box"]["left"] - children[index - 1]["box"]["left"]) <= 1


@pytest.mark.parametrize("profile,scheme,width", HOME_LAYOUT_PROFILES)
def test_home_bibliography_is_organized_quiet_and_fully_reachable(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """Item 8: coherent, quiet bibliography; every group and entry stays visible."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    state = page.evaluate(HOME_LAYOUT_SCRIPT)
    _assert_home_no_overflow(state, f"{profile}-{scheme}-{width}")

    assert state["bibliographyDetails"] == 0
    assert abs(_px(state["bibliography"]["fontSize"]) - 16) <= 0.1, state["bibliography"][
        "fontSize"
    ]
    assert state["bibliographyH2"]["text"] == "Sources and study references"
    # The visible group block is gone; eight non-interactive in-flow aliases
    # keep the old fragments landing on their numbered rows.
    assert state["groupContainers"] == 0
    aliases = state["legacyAliases"]
    assert [alias["id"] for alias in aliases] == list(CITATION_ALIASES), aliases
    for alias in aliases:
        assert alias["owner"] == CITATION_ALIASES[alias["id"]], alias
        assert alias["tabIndex"] == -1, alias
        assert alias["href"] is None, alias
        assert alias["display"] != "none", alias
        assert alias["visibility"] not in ("hidden", "collapse"), alias
    markers = state["sourceMarkers"]
    assert len(markers) == 18
    for marker in markers:
        assert marker["listTag"] == "OL", marker
        assert marker["listStyleType"] == "decimal", marker
        # The number keeps its own gutter outside the entry's text flow.
        assert marker["textLeft"] is not None and marker["textLeft"] > marker["itemLeft"] + 4, (
            marker
        )
        assert marker["fontFamily"].startswith("LedgerSans"), marker

    items = state["sourceItems"]
    assert len(items) == 18
    assert [item["id"] for item in items] == [f"source-{index}" for index in range(1, 19)]
    line = HOME_LINE[scheme]
    for index, item in enumerate(items):
        assert item["borderBottomWidth"] == "0px"
        if index:
            assert item["borderTopWidth"] == "1px", item
            assert item["borderTopStyle"] == "solid"
            assert item["borderTopColor"] == line
        else:
            assert item["borderTopWidth"] == "0px"
    assert [link["href"] for link in state["sourceLinks"]] == list(HOME_REFERENCE_URLS)
    for link in state["sourceLinks"]:
        assert link["display"] in ("flex", "inline-flex"), link
        assert link["href"].startswith("https://")
        assert link["height"] >= 44, link
        assert link["box"]["left"] >= -0.5, link
        assert link["box"]["right"] <= state["viewport"]["width"] + 1, link
        assert link["color"] == HOME_TEAL[scheme]
    # One decorative icon and one visually hidden new-tab cue per reference.
    anchors = page.locator('ol.home-source-list > li[id^="source-"] > a')
    assert anchors.count() == 18
    assert (
        page.locator('ol.home-source-list > li[id^="source-"] > a svg.new-tab-icon').count() == 18
    )
    assert (
        page.locator('ol.home-source-list > li[id^="source-"] > a .methods-new-tab').count() == 18
    )
    for index in range(anchors.count()):
        anchor = anchors.nth(index)
        assert anchor.get_attribute("target") == "_blank", index
        assert anchor.get_attribute("rel") == "noopener noreferrer", index
        icon = anchor.locator("svg.new-tab-icon")
        assert icon.get_attribute("aria-hidden") == "true", index
        hidden = anchor.locator(".methods-new-tab")
        cue_box = hidden.bounding_box()
        assert cue_box is not None and cue_box["width"] <= 1 and cue_box["height"] <= 1, (
            index,
            cue_box,
        )
    assert contrast_ratio(state["bibliography"]["color"], HOME_SHEET[scheme]) >= 4.5


def test_home_layout_predicates_reject_isolated_style_mutations(
    browser: object,
    open_page: Any,
    live_server: str,
    loopback_guard: Any,
) -> None:
    """Inherited subproperties that pass the base stay guarded against regressions."""
    page = open_page(
        browser,
        viewport={"width": 1440, "height": 900},
        color_scheme="light",
    )
    page.goto(f"{live_server}/", wait_until="load")
    page.evaluate("document.fonts.ready")

    # Exact task link order itself already passes the base; the predicate must
    # still fail when one destination is mutated in isolation.
    original = page.evaluate(
        "() => [...document.querySelectorAll('.home-task-list a')]"
        ".map((a) => [a.textContent.trim(), a.getAttribute('href')])"
    )
    assert original == [
        ["Understand anti-drug antibodies (ADA)", "#ada"],
        ["Investigate cohorts", "/cohorts"],
        ["Review methods", "/about/methods"],
    ]
    mutated = page.evaluate(
        """() => {
            const first = document.querySelector('.home-task-list a');
            const before = first.getAttribute('href');
            first.setAttribute('href', '/not-the-destination');
            const after = [...document.querySelectorAll('.home-task-list a')]
                .map((a) => [a.textContent.trim(), a.getAttribute('href')]);
            first.setAttribute('href', before);
            return after;
        }"""
    )
    assert mutated != original

    # Primary/secondary distinction already passes the base; prove the visual
    # predicate detects both a filled-state collision and a colour collision.
    primary = page.locator(".home-action-primary")
    secondary = page.locator(".home-action-secondary")
    assert primary.evaluate(
        "el => getComputedStyle(el).backgroundColor !== getComputedStyle("
        "document.querySelector('.home-action-secondary')).backgroundColor"
    )
    assert primary.evaluate(
        "el => getComputedStyle(el).color !== getComputedStyle("
        "document.querySelector('.home-action-secondary')).color"
    )
    collision = page.evaluate(
        """() => {
            const primary = document.querySelector('.home-action-primary');
            const secondary = document.querySelector('.home-action-secondary');
            const original = primary.getAttribute('style') || '';
            primary.style.background = getComputedStyle(secondary).backgroundColor;
            const sameBackground = getComputedStyle(primary).backgroundColor
                === getComputedStyle(secondary).backgroundColor;
            primary.style.background = '';
            primary.style.color = getComputedStyle(secondary).color;
            const sameColour = getComputedStyle(primary).color
                === getComputedStyle(secondary).color;
            primary.setAttribute('style', original);
            return {sameBackground, sameColour};
        }"""
    )
    assert collision == {"sameBackground": True, "sameColour": True}

    # Contrast already passes the base; a text/background collision must fail it.
    colours = primary.evaluate(
        "el => ({color: getComputedStyle(el).color, "
        "background: getComputedStyle(el).backgroundColor})"
    )
    assert contrast_ratio(colours["color"], colours["background"]) >= 4.5
    collapsed = page.evaluate(
        """() => {
            const primary = document.querySelector('.home-action-primary');
            const original = primary.getAttribute('style') || '';
            primary.style.color = getComputedStyle(primary).backgroundColor;
            const colour = getComputedStyle(primary).color;
            const background = getComputedStyle(primary).backgroundColor;
            primary.setAttribute('style', original);
            return {colour, background};
        }"""
    )
    assert contrast_ratio(collapsed["colour"], collapsed["background"]) < 4.5

    # Focus visibility already passes the base; removing the outline must fail.
    focused = _home_focus_style(page, ".home-action-primary")
    assert focused["outlineStyle"] != "none"
    assert float(focused["outlineWidth"].removesuffix("px")) > 0
    removed = page.evaluate(
        """() => {
            const element = document.activeElement;
            const original = element.getAttribute('style') || '';
            element.style.outline = 'none';
            const style = getComputedStyle(element);
            const result = {outlineStyle: style.outlineStyle, outlineWidth: style.outlineWidth};
            element.setAttribute('style', original);
            return result;
        }"""
    )
    assert removed["outlineStyle"] == "none"
    assert float(removed["outlineWidth"].removesuffix("px")) == 0
    assert secondary.is_visible()
    assert loopback_guard.blocked == [], loopback_guard.blocked


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [850, 851])
def test_home_layout_breakpoint_at_850_and_851(
    browser: object,
    open_page: Any,
    live_server: str,
    scheme: str,
    width: int,
) -> None:
    """Items 4 and 6 switch at the exact 850/851 CSS px boundary."""
    page = open_page(
        browser,
        viewport={"width": width, "height": 900},
        color_scheme=scheme,
    )
    page.goto(f"{live_server}/", wait_until="load")
    page.evaluate("document.fonts.ready")
    state = page.evaluate(HOME_LAYOUT_SCRIPT)
    _assert_home_no_overflow(state, f"chromium-{scheme}-{width}")

    framing = state["framing"]
    questions = state["questions"]
    understand_tracks = _track_pixels(state["understand"]["gridTemplateColumns"])
    art = state["mechanismArt"]
    assert len(art) == 1
    figure = state["mechanismFigure"]
    layout = state["mechanismLayout"]
    copy = state["mechanismCopy"]
    if width == 851:
        assert len(understand_tracks) == 2, understand_tracks
        assert framing["box"]["right"] < questions[0]["box"]["left"] - 40
        assert abs(framing["box"]["top"] - questions[0]["box"]["top"]) <= 2
        assert art[0]["classes"].endswith("home-art-wide"), art[0]["classes"]
        assert abs(figure["box"]["width"] - layout["box"]["width"]) <= 1
        assert abs(art[0]["svg"]["width"] - layout["box"]["width"]) <= 1.5
    else:
        assert len(understand_tracks) == 1, understand_tracks
        assert framing["box"]["bottom"] <= questions[0]["box"]["top"]
        assert abs(framing["box"]["left"] - questions[0]["box"]["left"]) <= 1
        assert art[0]["classes"].endswith("home-art-signals"), art[0]["classes"]
        assert figure["box"]["width"] <= 460 + 1
        assert abs(art[0]["svg"]["width"] - figure["box"]["width"]) <= 1.5
    assert copy["box"]["top"] >= figure["box"]["bottom"] - 0.5
    line = HOME_LINE[scheme]
    assert questions[0]["borderTopWidth"] == "1px"
    assert questions[0]["borderTopColor"] == line
    assert state["mechanismKicker"]["textTransform"] == "uppercase"
    assert state["mechanismKicker"]["color"] == HOME_TEAL[scheme]


# --- Spec 006 bibliography reading-order fix ---------------------------------

#: The numbered reference entries, measured from their visible text runs.
BIBLIOGRAPHY_FLOW_SCRIPT = r"""() => {
    const textFlow = (anchor) => {
        const walker = document.createTreeWalker(anchor, NodeFilter.SHOW_TEXT);
        const runs = [];
        const rects = [];
        let node;
        while ((node = walker.nextNode())) {
            const parent = node.parentElement;
            if (parent === null) continue;
            if (parent.closest('svg') !== null) continue;
            if (parent.closest('.methods-new-tab') !== null) continue;
            if (!node.textContent.trim()) continue;
            const range = document.createRange();
            range.selectNodeContents(node);
            const boxes = [...range.getClientRects()]
                .filter((rect) => rect.width > 0.5 && rect.height > 0.5);
            if (!boxes.length) continue;
            runs.push({
                text: node.textContent.trim(),
                firstTop: boxes[0].top,
                firstLeft: boxes[0].left,
                lastTop: boxes[boxes.length - 1].top,
            });
            for (const box of boxes) rects.push({top: box.top, left: box.left});
        }
        const lefts = new Map();
        for (const rect of rects) {
            const top = Math.round(rect.top * 100) / 100;
            const seen = lefts.get(top);
            if (seen === undefined || rect.left < seen) lefts.set(top, rect.left);
        }
        return {
            runs,
            lines: [...lefts.entries()].map(([top, left]) => ({top, left})),
        };
    };
    return [...document.querySelectorAll('ol.home-source-list > li[id^="source-"]')]
        .map((item) => {
            const anchor = item.querySelector(':scope > a');
            const style = getComputedStyle(anchor);
            const box = anchor.getBoundingClientRect();
            const itemBox = item.getBoundingClientRect();
            const marker = getComputedStyle(item, '::marker');
            const flow = textFlow(anchor);
            return {
                id: item.id,
                display: style.display,
                box: {left: box.left, right: box.right,
                      width: box.width, height: box.height},
                itemLeft: itemBox.left,
                markerFont: marker.fontFamily,
                // The number keeps its own gutter, outside the entry text.
                markerGutter: box.left - itemBox.left,
                contentLeft: flow.runs.length ? flow.runs[0].firstLeft : box.left,
                lines: flow.lines,
                runs: flow.runs,
                text: flow.runs.map((run) => run.text).join(' '),
                icons: anchor.querySelectorAll('svg.new-tab-icon').length,
                cues: anchor.querySelectorAll('.methods-new-tab').length,
            };
        });
}"""


@pytest.mark.parametrize("profile,scheme,width", HOME_LAYOUT_PROFILES)
def test_home_bibliography_entries_read_as_one_continuous_text_flow(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """Item 8: every reference reads as one continuous, ordered text flow.

    It is not enough that every part of the citation is present in the DOM:
    the visible text must occupy one continuous column, in reading order, with
    the number kept in its own gutter. Both properties below are measured on
    painted line boxes, so a purely structural test cannot pass while the
    reference is fragmented into side-by-side columns.
    """
    label = f"{profile}-{scheme}-{width}"
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    entries = {entry["id"]: entry for entry in page.evaluate(BIBLIOGRAPHY_FLOW_SCRIPT)}
    assert list(entries) == [f"source-{index}" for index in range(1, 19)]

    for index, entry in enumerate(entries.values()):
        assert entry["text"] == HOME_REFERENCE_TEXTS[index], (label, entry["id"], entry["text"])
        assert entry["display"] in ("flex", "inline-flex"), (label, entry["id"], entry["display"])
        assert entry["box"]["height"] >= 44, (label, entry["id"], entry["box"])
        assert entry["box"]["left"] >= -0.5, (label, entry["id"], entry["box"])
        assert entry["icons"] == 1, (label, entry["id"], entry["icons"])
        assert entry["cues"] == 1, (label, entry["id"], entry["cues"])
        # The number is a separate leading gutter, clear of the text column.
        assert entry["markerGutter"] >= 4, (label, entry["id"], entry["markerGutter"])

        # One continuous column: every painted line of the reference starts at
        # the entry's text edge instead of inside a side-by-side column.
        assert len(entry["lines"]) >= 1, (label, entry["id"])
        tops = [line["top"] for line in entry["lines"]]
        assert tops == sorted(tops), (label, entry["id"], entry["lines"])
        for line in entry["lines"]:
            assert abs(line["left"] - entry["contentLeft"]) <= 1.5, (
                label,
                entry["id"],
                entry["contentLeft"],
                entry["lines"],
            )

        # Reading order: a text run may continue the previous run's last line
        # or move below it, never start back up while the previous run is
        # still being laid out.
        assert len(entry["runs"]) >= 1, (label, entry["id"], entry["runs"])
        for previous, following in zip(entry["runs"], entry["runs"][1:], strict=False):
            assert following["firstTop"] >= previous["lastTop"] - 1.5, (
                label,
                entry["id"],
                previous,
                following,
            )
            assert following["firstLeft"] >= entry["contentLeft"] - 1.5, (
                label,
                entry["id"],
                previous,
                following,
            )


# --- Spec 006 r6 typography and spacing alignment ----------------------------

#: The exact worked-example sentence; it must stay literally unchanged.
FREQUENCY_EXAMPLE_TEXT = (
    "In the illustrative group, 20 people were studied: 4 tested positive, "
    "12 tested negative and 4 were not tested. Of the 16 tested, 4 were "
    "positive, so 4 / 16 = 25%. Untested people are not counted as negative, "
    "and this is not an over-study incidence."
)

#: The divisor gloss that now sits immediately under the equation.
FREQUENCY_DIVISOR_TEXT = "positive ÷ tested at that time point"

R6_TYPOGRAPHY_SCRIPT = r"""() => {
    const px = (value) => parseFloat(value);
    const style = (element) => getComputedStyle(element);
    const box = (element) => {
        const r = element.getBoundingClientRect();
        return {left: r.left, top: r.top, right: r.right, bottom: r.bottom,
                width: r.width, height: r.height};
    };
    const questions = [...document.querySelectorAll('.home-question')];
    const questionGaps = [];
    for (const article of questions) {
        const paragraphs = [...article.querySelectorAll(':scope > p')];
        for (let index = 1; index < paragraphs.length; index += 1) {
            questionGaps.push({
                heading: article.querySelector('h3').textContent.trim(),
                gap: box(paragraphs[index]).top - box(paragraphs[index - 1]).bottom,
            });
        }
    }
    const claims = [...document.querySelectorAll('.home-claims p')];
    const claimGaps = [];
    for (let index = 1; index < claims.length; index += 1) {
        claimGaps.push(box(claims[index]).top - box(claims[index - 1]).bottom);
    }
    const rowGaps = [];
    for (let index = 1; index < questions.length; index += 1) {
        rowGaps.push(box(questions[index]).top - box(questions[index - 1]).bottom);
    }
    const figure = document.querySelector('.home-frequency');
    const figureStyle = style(figure);
    const body = figure.querySelector('.home-frequency-body');
    const equation = body.querySelector('.home-equation');
    const note = [...body.querySelectorAll('div > p')]
        .find((paragraph) => !paragraph.classList.contains('home-equation')) || null;
    const example = figure.querySelector('.home-frequency-example');
    const boxOf = (element) => (element ? box(element) : null);
    const contentWidth = figure.clientWidth - px(figureStyle.paddingLeft)
        - px(figureStyle.paddingRight);
    const specialists = document.querySelector('.home-specialists');
    const intro = specialists.querySelector('h2 ~ p');
    const definition = specialists.querySelector('dd');
    const methodLink = document.querySelector('.home-method-link a');
    const arrow = methodLink.querySelector('.home-method-arrow');
    const cite = document.querySelector('.home-understand a.cite');
    const citeParagraph = cite.closest('p');
    const bibliography = {
        listLeft: box(document.querySelector('.home-source-list')).left,
        headingLeft: box(document.querySelector('.home-bibliography h2')).left,
        questionLeft: box(questions[0]).left,
        framingLeft: box(document.querySelector('.home-framing')).left,
    };
    return {
        main: {fontSize: style(document.querySelector('#main')).fontSize,
               lineHeight: style(document.querySelector('#main')).lineHeight},
        actionFontSize: style(document.querySelector('.home-action-primary')).fontSize,
        taskFontSize: style(document.querySelector('.home-task-list a')).fontSize,
        questionGaps,
        claimGaps,
        rowGaps,
        frequency: {
            noteIsNextSibling: note ? note.previousElementSibling === equation : null,
            equationBottom: boxOf(equation) ? boxOf(equation).bottom : null,
            noteTop: boxOf(note) ? boxOf(note).top : null,
            noteText: note ? note.textContent.trim() : null,
            exampleText: example ? example.textContent.trim() : null,
            exampleTop: boxOf(example) ? boxOf(example).top : null,
            bodyBottom: boxOf(body) ? boxOf(body).bottom : null,
            exampleWidth: boxOf(example) ? boxOf(example).width : null,
            contentWidth,
            exampleIsCardChild: example ? example.parentElement === figure : null,
            rowChildren: [...body.children]
                .filter((child) => style(child).display !== 'none').length,
        },
        specialists: {
            introColor: style(intro).color,
            headingGap: box(intro).top - box(specialists.querySelector('h2')).bottom,
            definitionIndent: style(definition).marginInlineStart,
        },
        methodLink: {
            text: methodLink.textContent.trim(),
            href: methodLink.getAttribute('href'),
            arrowText: arrow ? arrow.textContent.trim() : null,
            arrowAriaHidden: arrow ? arrow.getAttribute('aria-hidden') : null,
            arrowRight: arrow ? box(arrow).right : null,
            linkRight: box(methodLink).right,
        },
        cite: {
            fontSize: px(style(cite).fontSize),
            paragraphFontSize: px(style(citeParagraph).fontSize),
            fontWeight: style(cite).fontWeight,
            textDecorationLine: style(cite).textDecorationLine,
            href: cite.getAttribute('href'),
        },
        bibliography,
    };
}"""


@pytest.mark.parametrize("profile,scheme,width", HOME_LAYOUT_PROFILES)
def test_home_body_typography_matches_the_approved_r6_scale(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """Body copy, buttons and the task list are 17 px on a 1.48 line height.

    The unchanged base inherits the 15 px / 1.5 shell body; this measures the
    computed size on the rendered page instead of trusting the Home style block.
    """
    label = f"{profile}-{scheme}-{width}"
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    state = page.evaluate(R6_TYPOGRAPHY_SCRIPT)

    assert _px(state["main"]["fontSize"]) == pytest.approx(17, abs=0.1), (label, state["main"])
    ratio = _px(state["main"]["lineHeight"]) / _px(state["main"]["fontSize"])
    assert ratio == pytest.approx(1.48, abs=0.02), (label, state["main"], ratio)
    assert _px(state["actionFontSize"]) == pytest.approx(17, abs=0.1), (
        label,
        state["actionFontSize"],
    )
    assert _px(state["taskFontSize"]) == pytest.approx(17, abs=0.1), (label, state["taskFontSize"])


@pytest.mark.parametrize("profile,scheme,width", HOME_LAYOUT_PROFILES)
def test_home_paragraph_claim_and_question_spacing_match_the_r6_targets(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """Successive paragraphs sit 14 px apart, claims 22 px, question rows 0 px."""
    label = f"{profile}-{scheme}-{width}"
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    state = page.evaluate(R6_TYPOGRAPHY_SCRIPT)

    assert state["questionGaps"], "no question exposes successive paragraphs"
    for entry in state["questionGaps"]:
        assert entry["gap"] == pytest.approx(14, abs=0.6), (label, entry)
    assert len(state["claimGaps"]) == 3
    for gap in state["claimGaps"]:
        assert gap == pytest.approx(22, abs=0.6), (label, gap)
    # The four question rows carry their own rule and padding; the grid adds
    # no extra gap between them.
    assert len(state["rowGaps"]) == 3
    for gap in state["rowGaps"]:
        assert gap == pytest.approx(0, abs=0.6), (label, gap)


@pytest.mark.parametrize("profile,scheme,width", HOME_LAYOUT_PROFILES)
def test_home_frequency_example_places_the_divisor_gloss_and_full_width_paragraph(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """The gloss follows the formula; the worked example spans the card width."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    frequency = page.evaluate(R6_TYPOGRAPHY_SCRIPT)["frequency"]

    assert frequency["noteIsNextSibling"] is True, frequency
    assert frequency["noteText"] == FREQUENCY_DIVISOR_TEXT, frequency["noteText"]
    assert frequency["equationBottom"] <= frequency["noteTop"] + 0.5, frequency
    assert frequency["noteTop"] - frequency["equationBottom"] == pytest.approx(4.8, abs=1.0), (
        frequency
    )
    assert frequency["exampleText"] == FREQUENCY_EXAMPLE_TEXT, frequency["exampleText"]
    assert frequency["exampleIsCardChild"] is True, frequency
    assert frequency["exampleTop"] >= frequency["bodyBottom"] - 0.5, frequency
    assert frequency["exampleWidth"] == pytest.approx(frequency["contentWidth"], abs=1.0), frequency
    # The illustration/formula row keeps exactly its two children.
    assert frequency["rowChildren"] == 2, frequency


@pytest.mark.parametrize("profile,scheme,width", HOME_LAYOUT_PROFILES)
def test_home_specialists_use_text_colour_mockup_heading_spacing_and_no_phone_indent(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """The specialist introduction is body text, so it uses the normal ink."""
    label = f"{profile}-{scheme}-{width}"
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    specialists = page.evaluate(R6_TYPOGRAPHY_SCRIPT)["specialists"]

    assert specialists["introColor"] == HOME_INK[scheme], (label, specialists)
    assert specialists["headingGap"] == pytest.approx(10.4, abs=0.6), (label, specialists)
    if width <= 700:
        assert _px(specialists["definitionIndent"]) == 0, (label, specialists)


@pytest.mark.parametrize("profile,scheme,width", HOME_LAYOUT_PROFILES)
def test_home_inline_reference_style_and_method_arrow_are_visible_and_named(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """Inline markers are 0.81em / 720 / underlined; the Methods arrow is decorative."""
    label = f"{profile}-{scheme}-{width}"
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    state = page.evaluate(R6_TYPOGRAPHY_SCRIPT)

    cite = state["cite"]
    assert cite["fontSize"] == pytest.approx(cite["paragraphFontSize"] * 0.81, abs=0.05), (
        label,
        cite,
    )
    assert cite["fontWeight"] == "720", (label, cite)
    assert "underline" in cite["textDecorationLine"], (label, cite)

    link = state["methodLink"]
    assert link["href"] == "/about/methods", link
    assert link["text"] == "Read the Methods →", link
    assert link["arrowText"] == "→", link
    assert link["arrowAriaHidden"] == "true", link
    assert link["arrowRight"] == pytest.approx(link["linkRight"], abs=1.0), link
    # The arrow is excluded from the accessible name, which stays exact.
    assert page.get_by_role("link", name="Read the Methods", exact=True).count() == 1


@pytest.mark.parametrize("profile,scheme,width", HOME_LAYOUT_PROFILES)
def test_home_bibliography_list_aligns_with_the_understand_ada_content_column(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """The reference list sits in the right column with its heading on the left."""
    label = f"{profile}-{scheme}-{width}"
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    bibliography = page.evaluate(R6_TYPOGRAPHY_SCRIPT)["bibliography"]

    if width >= 851:
        assert bibliography["listLeft"] == pytest.approx(bibliography["questionLeft"], abs=1.0), (
            label,
            bibliography,
        )
        assert bibliography["headingLeft"] == pytest.approx(bibliography["framingLeft"], abs=1.0), (
            label,
            bibliography,
        )
        assert bibliography["headingLeft"] < bibliography["listLeft"]
    else:
        assert bibliography["listLeft"] == pytest.approx(bibliography["headingLeft"], abs=1.0), (
            label,
            bibliography,
        )


def test_home_context_of_use_adds_exactly_one_native_source_16_marker(
    browser: object, open_page: Any, live_server: str
) -> None:
    """The new marker is a native inline [16] that names and reaches source 16."""
    page = open_page(browser, color_scheme="light", viewport={"width": 1440, "height": 900})
    page.goto(f"{live_server}/", wait_until="load")

    context = page.locator(".home-context")
    assert context.inner_text().strip() == (
        "Context of use: The Explorer is for exploring reported immunogenicity data, not for "
        "individual patient decisions or choosing or ranking therapeutics. [16]"
    )
    markers = context.locator("a.cite")
    assert markers.count() == 1
    marker = markers.first
    assert marker.get_attribute("href") == "#source-16"
    assert marker.get_attribute("aria-label") == "Source 16"
    assert marker.inner_text().strip() == "[16]"
    assert marker.evaluate("element => element.closest('.cite-tail') !== null")
    assert page.locator("#source-16").count() == 1

    marker.click()
    page.wait_for_url(f"{live_server}/#source-16")
    assert page.evaluate("() => location.hash") == "#source-16"


# --- Round-2 owner corrections (four Home fixes) -----------------------------

#: The corrected sentence tail: the period sits before the marker.
INTERPRETING_PERIOD_SCRIPT = r"""() => {
    const paragraph = [...document.querySelectorAll('.home-claims p')]
        .find((p) => p.textContent.includes('population-wide estimate'));
    if (!paragraph) return null;
    const marker = paragraph.querySelector('a.cite');
    const tail = marker ? marker.closest('.cite-tail') : null;
    const box = (element) => {
        const r = element.getBoundingClientRect();
        return {left: r.left, right: r.right, top: r.top, bottom: r.bottom};
    };
    // The marker's visible glyphs are measured with a Range over the anchor's
    // text, because the anchor's border box also carries the transparent
    // leading border that preserves the 44 x 44 hit region's footprint. That
    // border is hit geometry, not paint: the glyphs start at the anchor's
    // content box, `border-left` further right.
    const glyphNodes = [...marker.childNodes].filter(
        (node) => node.nodeType === Node.TEXT_NODE && node.textContent.trim() !== ''
    );
    const glyphRange = glyphNodes.length ? document.createRange() : null;
    if (glyphRange) glyphRange.selectNodeContents(marker);
    const glyphs = glyphRange
        ? ((r) => ({left: r.left, right: r.right, top: r.top, bottom: r.bottom}))(
              glyphRange.getBoundingClientRect()
          )
        : null;
    const markerStyle = marker ? getComputedStyle(marker) : null;
    // The text before the marker is measured as its rendered stream, because
    // the repair sets the sentence period in its own zero-advance element.
    const stream = [];
    if (tail) {
        const walker = document.createTreeWalker(tail, NodeFilter.SHOW_TEXT);
        let node;
        while ((node = walker.nextNode())) {
            if (marker && marker.contains(node)) break;
            const text = node.textContent;
            for (let offset = 0; offset < text.length; offset += 1) {
                stream.push({node, offset, char: text[offset]});
            }
        }
    }
    const beforeText = stream.map((item) => item.char).join('');
    let period = null;
    let index = stream.length - 1;
    while (index >= 0 && /\s/.test(stream[index].char)) index -= 1;
    if (index >= 0) {
        const item = stream[index];
        const range = document.createRange();
        range.setStart(item.node, item.offset);
        range.setEnd(item.node, item.offset + 1);
        const rect = range.getBoundingClientRect();
        period = {char: item.char, left: rect.left, right: rect.right,
                  top: rect.top, bottom: rect.bottom};
    }
    return {
        paragraphText: paragraph.innerText,
        tailText: tail ? tail.textContent : null,
        markerText: marker ? marker.textContent.trim() : null,
        markerHref: marker ? marker.getAttribute('href') : null,
        markerLabel: marker ? marker.getAttribute('aria-label') : null,
        markerInTail: tail !== null,
        markerIsLastChild: tail ? tail.lastElementChild === marker : null,
        beforeText,
        period,
        marker: marker ? box(marker) : null,
        markerGlyphs: glyphs,
        markerBorderLeft: markerStyle ? markerStyle.borderLeftWidth : null,
        markerPaddingLeft: markerStyle ? markerStyle.paddingLeft : null,
    };
}"""


@pytest.mark.parametrize("profile,scheme,width", HOME_LAYOUT_PROFILES)
def test_home_interpreting_sentence_period_precedes_the_source_12_marker(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """Correction 1: `population-wide estimate. [12]`, period before the marker."""
    label = f"{profile}-{scheme}-{width}"
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    state = page.evaluate(INTERPRETING_PERIOD_SCRIPT)

    assert state is not None, label
    assert state["paragraphText"].endswith("not a population-wide estimate. [12]"), (label, state)
    assert "[12] ." not in state["paragraphText"], (label, state)
    assert state["tailText"] == "estimate. [12]", (label, state)
    assert state["markerText"] == "[12]", (label, state)
    assert state["markerHref"] == "#source-12", (label, state)
    assert state["markerLabel"] == "Source 12", (label, state)
    # The word, its sentence period and the marker still share one nowrap tail.
    assert state["markerInTail"] is True, (label, state)
    assert state["markerIsLastChild"] is True, (label, state)
    assert state["beforeText"].endswith("estimate. "), (label, state)
    # Real paint geometry: the period is painted to the left of the marker's
    # visible glyphs. The glyphs are measured with a Range over the anchor's
    # text, not with the anchor's border box: the anchor carries a transparent
    # 3px leading border that keeps the 44 x 44 hit region on its pre-change
    # footprint (`.cite[data-cite-offset]`), so its border box starts over the
    # preceding space and, in an engine with a narrower space advance, fractionally
    # before the period's right edge although no ink moves.
    period = state["period"]
    marker = state["marker"]
    glyphs = state["markerGlyphs"]
    assert period is not None and period["char"] == ".", (label, state)
    assert glyphs is not None, (label, state)
    assert period["right"] <= glyphs["left"] + 0.5, (label, period, glyphs)
    # What reaches back over the period is only the declared transparent leading
    # border: the period never enters the anchor's content box, where the glyphs
    # paint, and the glyph box starts at that content box.
    assert state["markerPaddingLeft"] == "0px", (label, state)
    border_left = float(state["markerBorderLeft"].removesuffix("px"))
    assert border_left > 0, (label, state)
    assert period["right"] <= marker["left"] + border_left, (label, period, marker)
    assert glyphs["left"] >= marker["left"] + border_left - 0.5, (
        label,
        glyphs,
        marker,
        border_left,
    )
    assert period["top"] < glyphs["bottom"] and glyphs["top"] < period["bottom"], (
        label,
        period,
        glyphs,
    )


SPECIALIST_HEADING_SCRIPT = r"""() => {
    const box = (element) => {
        const r = element.getBoundingClientRect();
        return {left: r.left, top: r.top, right: r.right, bottom: r.bottom,
                width: r.width, height: r.height};
    };
    return [...document.querySelectorAll('.home-specialists h3')].map((heading) => {
        const style = getComputedStyle(heading);
        const next = heading.nextElementSibling;
        const nested = next ? next.querySelector('p') : null;
        const following = next && next.tagName === 'P'
            ? next
            : (nested || next);
        return {
            text: heading.textContent.trim(),
            marginTop: style.marginTop,
            marginBottom: style.marginBottom,
            heading: box(heading),
            nextTag: next ? next.tagName : null,
            following: following ? box(following) : null,
            nextMarginTop: next ? getComputedStyle(next).marginTop : null,
            gap: following ? box(following).top - box(heading).bottom : null,
        };
    });
}"""


@pytest.mark.parametrize("profile,scheme,width", HOME_LAYOUT_PROFILES)
def test_home_specialists_heading_to_text_spacing_matches_the_mockup(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """Correction 2: no leftover UA heading margin; text follows the heading."""
    label = f"{profile}-{scheme}-{width}"
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    headings = page.evaluate(SPECIALIST_HEADING_SCRIPT)

    assert [heading["text"] for heading in headings] == [
        "How studies define a positive result",
        "Suggested dataset citation",
        "Interpreting ADA findings",
        "Lab methods behind the illustration",
    ], (label, headings)
    for heading in headings:
        assert heading["marginTop"] == "0px", (label, heading)
        assert heading["marginBottom"] == "0px", (label, heading)
        if heading["nextTag"] == "DL":
            # The reference leaves the definition list its own user-agent margin.
            assert heading["nextMarginTop"] == "17px", (label, heading)
            assert heading["gap"] == pytest.approx(17.0, abs=0.6), (label, heading)
        else:
            assert heading["gap"] == pytest.approx(0.0, abs=0.6), (label, heading)


METHOD_ARROW_SPACE_SCRIPT = r"""() => {
    const link = document.querySelector('.home-method-link a');
    const arrow = link.querySelector('.home-method-arrow');
    const before = arrow.previousSibling;
    let lastCharacter = null;
    if (before && before.nodeType === Node.TEXT_NODE) {
        const text = before.textContent;
        let index = text.length - 1;
        while (index >= 0 && /\s/.test(text[index])) index -= 1;
        if (index >= 0) {
            const range = document.createRange();
            range.setStart(before, index);
            range.setEnd(before, index + 1);
            const rect = range.getBoundingClientRect();
            lastCharacter = {char: text[index], right: rect.right,
                             top: rect.top, bottom: rect.bottom};
        }
    }
    const arrowRect = arrow.getBoundingClientRect();
    return {
        text: link.textContent.trim(),
        href: link.getAttribute('href'),
        beforeText: before ? before.textContent : null,
        lastCharacter,
        arrowLeft: arrowRect.left,
        arrowTop: arrowRect.top,
        arrowBottom: arrowRect.bottom,
        gap: lastCharacter ? arrowRect.left - lastCharacter.right : null,
    };
}"""


@pytest.mark.parametrize("profile,scheme,width", HOME_LAYOUT_PROFILES)
def test_home_method_arrow_is_separated_from_its_text(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """Correction 3: a perceptible space before the visible arrow."""
    label = f"{profile}-{scheme}-{width}"
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    state = page.evaluate(METHOD_ARROW_SPACE_SCRIPT)

    assert state["text"] == "Read the Methods →", (label, state)
    assert state["href"] == "/about/methods", (label, state)
    assert state["beforeText"].endswith("Methods"), (label, state)
    assert state["lastCharacter"]["char"] == "s", (label, state)
    # Perceptible, but still one label: roughly a third of an em and no more.
    assert state["gap"] >= 2.4, (label, state)
    assert state["gap"] <= 8.0, (label, state)
    assert state["lastCharacter"]["top"] < state["arrowBottom"], (label, state)
    assert state["arrowTop"] < state["lastCharacter"]["bottom"], (label, state)
    assert page.get_by_role("link", name="Read the Methods", exact=True).count() == 1


IMMUNE_STEPS_SCRIPT = r"""() => {
    const box = (element) => {
        const r = element.getBoundingClientRect();
        return {top: r.top, bottom: r.bottom, height: r.height};
    };
    const lineCount = (element) => {
        // Cluster painted character tops: the citation marker is set smaller and
        // sits on the same line, so exact tops differ by a fraction of a pixel.
        const tops = [];
        const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
        let node;
        while ((node = walker.nextNode())) {
            if (!node.textContent.trim()) continue;
            for (let i = 0; i < node.textContent.length; i += 1) {
                if (/\s/.test(node.textContent[i])) continue;
                const range = document.createRange();
                range.setStart(node, i);
                range.setEnd(node, i + 1);
                tops.push(range.getBoundingClientRect().top);
            }
        }
        tops.sort((a, b) => a - b);
        let lines = 0;
        let previous = null;
        for (const top of tops) {
            if (previous === null || top - previous > 5) lines += 1;
            previous = top;
        }
        return lines;
    };
    const items = [...document.querySelectorAll('.home-mechanism-copy li')];
    return items.map((item, index) => {
        const style = getComputedStyle(item);
        const next = items[index + 1];
        return {
            paddingTop: style.paddingTop,
            paddingBottom: style.paddingBottom,
            lineHeight: parseFloat(style.lineHeight),
            lines: lineCount(item),
            height: box(item).height,
            gap: next ? box(next).top - box(item).bottom : null,
        };
    });
}"""


@pytest.mark.parametrize("profile,scheme,width", HOME_LAYOUT_PROFILES)
def test_home_immune_steps_drop_the_inherited_item_padding(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """Correction 4: no extra item height; the 16px sibling gap stays."""
    label = f"{profile}-{scheme}-{width}"
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    steps = page.evaluate(IMMUNE_STEPS_SCRIPT)

    assert len(steps) == 5, (label, steps)
    for step in steps:
        assert step["paddingTop"] == "0px", (label, step)
        assert step["paddingBottom"] == "0px", (label, step)
        # The item is exactly its rendered lines: no inherited 12px of height.
        if profile == "webkit":
            # WebKit rounds every line box down to a whole pixel: measured
            # line-to-line spacing is floor(25.16) = 25 px in both themes, so
            # the item is either the exact or the floored line total.
            exact = step["lines"] * step["lineHeight"]
            rounded = step["lines"] * math.floor(step["lineHeight"])
            assert step["height"] == pytest.approx(exact, abs=1.0) or step[
                "height"
            ] == pytest.approx(rounded, abs=1.0), (label, step)
        else:
            assert step["height"] == pytest.approx(step["lines"] * step["lineHeight"], abs=1.0), (
                label,
                step,
            )
    for index in range(len(steps) - 1):
        assert steps[index]["gap"] == pytest.approx(16.0, abs=0.6), (label, steps[index])


# --- Spec 006 AC7a: the Home hero heading reflows while its webfont loads ----


class HoldingFontOrigin:
    """Serve the real app on loopback and hold one font response until released.

    The browser talks only to this proxy, so every request still stays on one
    exact loopback origin and can be guarded by the suite's `LoopbackGuard`.
    Every request is forwarded to the real application; the held webfont is
    fetched from the application but its response is withheld until the test
    releases it. `font_requested` therefore proves the browser asked for the
    real local heading font, and an empty `font_responses` proves that response
    had not been delivered when the pending layout was sampled.
    """

    def __init__(self, upstream: str, held_path: str) -> None:
        self.upstream = upstream.rstrip("/")
        self.held_path = held_path
        self.font_requested = threading.Event()
        self.font_release = threading.Event()
        self.requests: list[str] = []
        self.font_responses: list[tuple[str, int]] = []
        self.origin = ""

    def start(self) -> None:
        """Start the proxy on an ephemeral loopback port."""
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler protocol
                path = urlsplit(self.path).path
                owner.requests.append(path)
                held = path == owner.held_path
                if held:
                    owner.font_requested.set()
                    owner.font_release.wait(timeout=60)
                request = urllib.request.Request(
                    owner.upstream + self.path,
                    headers={"Accept": self.headers.get("Accept", "*/*")},
                )
                with urllib.request.urlopen(request, timeout=60) as response:
                    body = response.read()
                    status = response.status
                    headers = list(response.headers.items())
                if held:
                    owner.font_responses.append((path, status))
                self.send_response(status)
                for name, value in headers:
                    if name.lower() in {
                        "connection",
                        "keep-alive",
                        "transfer-encoding",
                        "content-length",
                    }:
                        continue
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                """Keep the test output free of proxy access logs."""

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        port = self.server.server_address[1]
        self.origin = f"http://127.0.0.1:{port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        """Release any waiter, stop the proxy and close its socket."""
        self.font_release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=30)


PENDING_HERO_SCRIPT = r"""() => {
    const h1 = document.querySelector('#page-title');
    const node = h1.firstChild;
    const range = document.createRange();
    range.selectNodeContents(h1);
    const rects = [...range.getClientRects()].map((rect) => ({
        left: rect.left, right: rect.right, top: rect.top, bottom: rect.bottom,
    }));
    const doc = document.documentElement;
    const h1Style = getComputedStyle(h1);
    const htmlStyle = getComputedStyle(doc);
    const bodyStyle = getComputedStyle(document.body);
    return {
        path: location.pathname,
        heading: h1.textContent.trim(),
        innerWidth: window.innerWidth,
        clientWidth: doc.clientWidth,
        scrollWidth: doc.scrollWidth,
        headingFamily: h1Style.fontFamily,
        headingRects: rects,
        htmlOverflowX: htmlStyle.overflowX,
        bodyOverflowX: bodyStyle.overflowX,
        h1OverflowX: h1Style.overflowX,
        fonts: [...document.fonts].map((face) => [face.family, face.style, face.status]),
    };
}"""


HEADING_LINES_SCRIPT = r"""() => {
    const h1 = document.querySelector('#page-title');
    const node = h1.firstChild;
    const text = node.data;
    const chars = [];
    for (let index = 0; index < text.length; index += 1) {
        const range = document.createRange();
        range.setStart(node, index);
        range.setEnd(node, index + 1);
        const rects = range.getClientRects();
        chars.push({ch: text[index], top: rects.length ? rects[0].top : null});
    }
    const lines = [];
    let current = null;
    let currentTop = null;
    for (const item of chars) {
        if (item.top === null) continue;
        if (currentTop === null || Math.abs(item.top - currentTop) > 0.5) {
            if (current !== null) lines.push(current.trim());
            current = item.ch;
            currentTop = item.top;
        } else {
            current += item.ch;
        }
    }
    if (current !== null) lines.push(current.trim());
    const doc = document.documentElement;
    return {
        heading: text.trim(),
        innerWidth: window.innerWidth,
        clientWidth: doc.clientWidth,
        scrollWidth: doc.scrollWidth,
        fontFamily: getComputedStyle(h1).fontFamily,
        fonts: [...document.fonts].map((face) => [face.family, face.style, face.status]),
        lines,
    };
}"""

#: Heading line membership measured from text-range geometry on the pinned
#: base d08ffe1 with the local heading webfont loaded and layout settled. The
#: base rows were recorded for Chromium at 320, 390 and 1440 CSS px in both
#: schemes (identical membership at every width), and the 320 CSS px WebKit 26
#: preflight row of the base agrees with the same membership. Only the
#: `overflow-wrap` declaration changes, so a correct fix must keep these splits.
BASE_HEADING_LINES = {
    320: ["Explore clinical", "immunogenicity", "evidence"],
    390: ["Explore clinical", "immunogenicity", "evidence"],
    1440: ["Explore clinical", "immunogenicity", "evidence"],
}


def _pending_font_status(state: dict[str, Any]) -> list[list[str]]:
    """Return the pending LedgerSans faces that the heading depends on."""
    return [face for face in state["fonts"] if face[0] == "LedgerSans" and face[1] == "normal"]


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_home_hero_heading_wraps_while_the_heading_font_is_pending(
    request: pytest.FixtureRequest,
    live_server: str,
    profile: str,
    scheme: str,
) -> None:
    """AC7a: at 320 CSS px the pending WebFont must not overflow the viewport."""
    engine = _engine(request, profile)
    held = HoldingFontOrigin(live_server, "/assets/source-sans-3.woff2")
    held.start()
    guard = LoopbackGuard(held.origin)
    context = engine.new_context(viewport={"width": 320, "height": 900}, color_scheme=scheme)
    guard.install(context)
    label = f"{profile}-{scheme}-320-pending"
    try:
        page = context.new_page()
        # Commit returns before subresources finish, so the pending state is
        # sampled without waiting for document load or `document.fonts.ready`.
        page.goto(held.origin + "/", wait_until="commit")
        page.wait_for_selector("#page-title", state="attached")
        page.wait_for_function(
            """() => {
                const h1 = document.querySelector('#page-title');
                return h1 !== null
                    && parseFloat(getComputedStyle(h1).fontSize) > 34
                    && h1.getBoundingClientRect().height > 0;
            }"""
        )
        # Wait for the proxy's evidence with the same 20 s deadline, but keep
        # the Playwright sync dispatcher running: every request of this context
        # is routed through `LoopbackGuard`, so a font request that arrives
        # after `goto` returned can only reach the proxy while a Playwright call
        # is dispatching. A blocking `Event.wait` stalls that dispatcher and
        # would turn a merely late request into a spurious timeout.
        deadline = time.monotonic() + 20.0
        while not held.font_requested.is_set():
            if time.monotonic() >= deadline:
                pytest.fail(
                    f"{label}: the held font request did not reach the proxy within "
                    f"20s; requests={held.requests!r} blocked={guard.blocked!r}",
                    pytrace=False,
                )
            page.wait_for_timeout(50)

        pending = page.evaluate(PENDING_HERO_SCRIPT)

        # The intended document and heading, at the actual CSS viewport.
        assert pending["path"] == "/", (label, pending["path"])
        assert pending["heading"] == "Explore clinical immunogenicity evidence", pending
        assert pending["innerWidth"] == 320, (label, pending["innerWidth"])
        assert pending["clientWidth"] == 320, (label, pending["clientWidth"])

        # The heading depends on the real local webfont, and that request was
        # made but not delivered while this layout was measured.
        assert pending["headingFamily"].split(",")[0].strip().strip('"') == "LedgerSans", (
            label,
            pending["headingFamily"],
        )
        faces = _pending_font_status(pending)
        # Chromium reports the withheld face as `loading`; the pinned WebKit 26
        # reports the same still-withheld face as `error` (the pinned base
        # preflight recorded both). The face must therefore still be listed and
        # must not be `loaded`; the delivery assertions below prove the request
        # was made and its response had not arrived while this layout was
        # measured, so this is neither a missing face nor a failed request.
        pending_status = "loading" if profile == "chromium" else "error"
        assert [face[2] for face in faces] == [pending_status], (label, faces)
        assert "/assets/source-sans-3.woff2" in held.requests, (label, held.requests)
        assert held.font_responses == [], (label, held.font_responses)

        # No horizontal document overflow and no heading text rectangle leaves
        # the viewport, with no clipping applied to conceal an overflow.
        assert pending["scrollWidth"] <= pending["clientWidth"] + 1, (label, pending)
        assert pending["headingRects"], (label, pending["headingRects"])
        for rect in pending["headingRects"]:
            assert rect["left"] >= -0.5, (label, rect)
            assert rect["right"] <= pending["innerWidth"] + 0.5, (label, rect)
        for key in ("htmlOverflowX", "bodyOverflowX", "h1OverflowX"):
            assert pending[key] not in {"hidden", "clip"}, (label, key, pending[key])

        # Then the withheld font is delivered and actually loads.
        held.font_release.set()
        page.wait_for_function(
            """() => [...document.fonts]
                .filter((face) => face.family === 'LedgerSans' && face.style === 'normal')
                .every((face) => face.status === 'loaded')""",
            timeout=30000,
        )
        page.evaluate("document.fonts.ready")
        settled = page.evaluate(PENDING_HERO_SCRIPT)
        assert held.font_responses == [("/assets/source-sans-3.woff2", 200)], (
            label,
            held.font_responses,
        )
        assert [face[2] for face in _pending_font_status(settled)] == ["loaded"], (
            label,
            settled["fonts"],
        )
        assert settled["scrollWidth"] <= settled["clientWidth"] + 1, (label, settled)
        assert guard.blocked == [], (label, guard.blocked)
        assert all(is_exact_loopback(f"{held.origin}{path}", held.origin) for path in held.requests)
    finally:
        held.stop()
        context.close()


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [320, 390, 1440])
def test_home_heading_line_membership_matches_the_pinned_base(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    loopback_guard: Any,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """AC7a: the loaded-font heading keeps the pinned base line breaks."""
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    state = page.evaluate(HEADING_LINES_SCRIPT)
    label = f"{profile}-{scheme}-{width}"

    assert state["innerWidth"] == width, (label, state["innerWidth"])
    faces = _pending_font_status(state)
    assert [face[2] for face in faces] == ["loaded"], (label, state["fonts"])
    assert state["fontFamily"].split(",")[0].strip().strip('"') == "LedgerSans", (
        label,
        state["fontFamily"],
    )

    # The lines come from per-character text-range geometry, and joining them
    # must reproduce the whole heading: membership, not a static string.
    assert " ".join(state["lines"]) == state["heading"], (label, state["lines"])
    assert state["lines"] == BASE_HEADING_LINES[width], (label, state["lines"])
    assert state["scrollWidth"] <= state["clientWidth"] + 1, (label, state)
    assert loopback_guard.blocked == [], (label, loopback_guard.blocked)


# --- Review comment 454: additive public coverage for AC1 fallback fonts, ---
# --- AC2 picture/alternative/copy agreement and AC8 200 % reflow. Every -----
# --- definition below is new; the checks above and their parameters stay ----
# --- byte-identical. --------------------------------------------------------

#: Fonts actually in use, the declared family and one fixed-width text probe.
FALLBACK_FONT_STATE_SCRIPT = r"""() => {
    const faces = [...document.fonts].map((face) => [face.family, face.style, face.status]);
    const first = document.querySelector('.home-mechanism-copy li');
    let probe = null;
    if (first) {
        const walker = document.createTreeWalker(first, NodeFilter.SHOW_TEXT);
        let node;
        while ((node = walker.nextNode())) {
            if (node.textContent.trim().length > 40) { probe = node; break; }
        }
    }
    let sampleWidth = null;
    if (probe) {
        const range = document.createRange();
        range.setStart(probe, 0);
        range.setEnd(probe, Math.min(40, probe.textContent.length));
        const rects = [...range.getClientRects()];
        sampleWidth = rects.length ? rects[0].width : null;
    }
    return {
        faces,
        loaded: faces.filter((face) => face[2] === 'loaded'),
        known: document.fonts.check('16px "LedgerSans"'),
        family: getComputedStyle(document.body).fontFamily,
        sampleWidth,
    };
}"""


#: Real hit ownership of every citation under the fallback font: every rendered
#: fragment centre and inset for a cluster member, and the 44 x 44 centre and
#: inset points of a single marker, each sampled with `elementFromPoint`.
CITATION_HIT_AUDIT_SCRIPT = r"""() => {
    const markers = [...document.querySelectorAll('a.cite')];
    const failures = [];
    for (const marker of markers) {
        marker.scrollIntoView({block: 'center'});
        const rects = [...marker.getClientRects()]
            .filter((rect) => rect.width > 0.5 && rect.height > 0.5);
        if (!rects.length) {
            failures.push([marker.getAttribute('href'), 'no fragments']);
            continue;
        }
        const cluster = marker.parentElement
            && marker.parentElement.querySelectorAll('a.cite').length > 1;
        const points = [];
        if (cluster) {
            for (const rect of rects) {
                points.push(
                    [(rect.left + rect.right) / 2, (rect.top + rect.bottom) / 2],
                    [rect.left + 1.5, rect.top + 1.5],
                    [rect.right - 1.5, rect.top + 1.5],
                    [rect.left + 1.5, rect.bottom - 1.5],
                    [rect.right - 1.5, rect.bottom - 1.5],
                );
            }
        } else {
            const rect = rects[0];
            const cx = (rect.left + rect.right) / 2;
            const cy = (rect.top + rect.bottom) / 2;
            points.push(
                [cx, cy],
                [cx - 21, cy - 21], [cx + 21, cy - 21],
                [cx - 21, cy + 21], [cx + 21, cy + 21],
            );
        }
        for (const [x, y] of points) {
            const hit = document.elementFromPoint(x, y);
            const inside = hit !== null && (hit === marker || marker.contains(hit));
            if (!inside) {
                failures.push([
                    marker.getAttribute('href'), Math.round(x), Math.round(y),
                    hit ? hit.tagName + '.' + String(hit.className || '') : null,
                ]);
            }
        }
    }
    return {
        count: markers.length,
        failures,
        viewportWidth: document.documentElement.clientWidth,
        scrollWidth: document.documentElement.scrollWidth,
    };
}"""


#: Geometry of the active mechanism picture, in screen pixels: cell disks,
#: receptor and flow paths sampled along their real geometry, text boxes and
#: free cytokine dots outside the two contacting cells.
MECHANISM_GEOMETRY_SCRIPT = r"""() => {
    const figure = document.querySelector('#mechanism-figure');
    if (!figure) return {error: 'no mechanism figure'};
    const visible = (element) => element.getClientRects().length > 0
        && getComputedStyle(element).display !== 'none';
    const wrapper = [...figure.querySelectorAll('.illus')].find((element) => visible(element)
        && /(?:^|\s)home-art-(wide|signals)(?:\s|$)/.test(String(element.className)));
    if (!wrapper) return {error: 'no active mechanism picture', classes:
        [...figure.querySelectorAll('.illus')].map((element) => String(element.className))};
    const svg = wrapper.querySelector('svg');
    const box = (element) => {
        const rect = element.getBoundingClientRect();
        return {left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom,
                width: rect.width, height: rect.height};
    };
    const sample = (element, count) => {
        const matrix = element.getScreenCTM();
        const length = element.getTotalLength();
        const points = [];
        for (let index = 0; index <= count; index += 1) {
            const point = element.getPointAtLength((length * index) / count)
                .matrixTransform(matrix);
            points.push({x: point.x, y: point.y});
        }
        return points;
    };
    const distance = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
    const cells = [...svg.querySelectorAll('g.art-cell')]
        .filter((cell) => cell.getClientRects().length > 0)
        .map((cell) => {
            const rect = box(cell);
            return {x: (rect.left + rect.right) / 2, y: (rect.top + rect.bottom) / 2,
                    radius: rect.width / 2, rect};
        });
    const texts = [...svg.querySelectorAll('text')].map((node) => ({
        text: node.textContent.replace(/\s+/g, ' ').trim(),
        rect: box(node),
        point: (() => { const rect = box(node);
            return {x: (rect.left + rect.right) / 2, y: (rect.top + rect.bottom) / 2}; })(),
    }));
    const receptors = [...svg.querySelectorAll('path.art-receptor')].map((node) => ({
        rect: box(node), points: sample(node, 24),
    }));
    const flows = [...svg.querySelectorAll('path.art-flow')].map((node) => ({
        marker: node.getAttribute('marker-end'),
        stroke: getComputedStyle(node).stroke,
        rect: box(node),
        points: sample(node, 48),
    }));
    const dots = [...svg.querySelectorAll('circle.granule')]
        .filter((node) => node.closest('g.art-cell') === null)
        .map((node) => { const rect = box(node);
            return {x: (rect.left + rect.right) / 2, y: (rect.top + rect.bottom) / 2}; });
    const drugs = [...svg.querySelectorAll('use.art-drug')].map((node) => box(node));
    return {
        classes: String(wrapper.className),
        cells, texts, receptors, flows, dots, drugs,
        alternate: (() => { const node = document.querySelector('#mechanism-alt');
            return node ? node.textContent.replace(/\s+/g, ' ').trim() : ''; })(),
        copy: [...document.querySelectorAll('.home-mechanism-copy li')]
            .map((node) => node.textContent.replace(/\s+/g, ' ').trim()),
        effects: (() => { const node = figure.querySelector('.possible');
            return node ? node.textContent.replace(/\s+/g, ' ').trim() : ''; })(),
        viewportWidth: document.documentElement.clientWidth,
        scrollWidth: document.documentElement.scrollWidth,
    };
}"""


#: Effective layout width, glyph size, control usability and clipping after a
#: real 200 % zoom of the document root.
ZOOM_STATE_SCRIPT = r"""() => {
    const doc = document.documentElement;
    const glyph = (() => {
        const block = document.querySelector('.home-mechanism-copy li')
            || document.querySelector('#methods-selection p')
            || [...document.querySelectorAll('main p, main li')]
                .find((node) => node.getClientRects().length > 0
                    && node.textContent.trim().length > 30);
        if (!block) return null;
        const fontSize = getComputedStyle(block).fontSize;
        const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT);
        let node;
        while ((node = walker.nextNode())) {
            for (let index = 0; index + 12 < node.textContent.length; index += 1) {
                if (/\s/.test(node.textContent[index])) continue;
                const range = document.createRange();
                range.setStart(node, index);
                range.setEnd(node, index + 1);
                const rect = range.getBoundingClientRect();
                if (rect.height > 0) return {height: rect.height, fontSize};
            }
        }
        return null;
    })();
    const controls = [];
    for (const node of document.querySelectorAll(
        'a[href], button, summary, input, select, textarea')) {
        if (!node.getClientRects().length) continue;
        const style = getComputedStyle(node);
        if (style.visibility === 'hidden') continue;
        node.scrollIntoView({block: 'center'});
        const rect = node.getBoundingClientRect();
        const onScreen = rect.width > 0 && rect.height > 0
            && rect.bottom > 0 && rect.top < doc.clientHeight
            && rect.right > 0 && rect.left < doc.clientWidth;
        const centre = onScreen ? document.elementFromPoint(
            Math.min(doc.clientWidth - 1, Math.max(0, (rect.left + rect.right) / 2)),
            Math.max(0, (rect.top + rect.bottom) / 2),
        ) : null;
        controls.push({
            tag: node.tagName,
            href: node.getAttribute('href'),
            text: node.textContent.replace(/\s+/g, ' ').trim().slice(0, 40),
            display: style.display,
            inline: style.display === 'inline',
            cite: node.matches('a.cite'),
            width: rect.width, height: rect.height,
            left: rect.left, right: rect.right,
            onScreen,
            centreHits: centre !== null
                && (centre === node || node.contains(centre)),
        });
    }
    const clipped = [...document.querySelectorAll('main *, header *, footer *')]
        .filter((node) => {
            if (!node.getClientRects().length) return false;
            const style = getComputedStyle(node);
            const local = ['hidden', 'clip', 'auto', 'scroll'].includes(style.overflowX);
            return local && node.scrollWidth > node.clientWidth + 1;
        })
        .map((node) => node.tagName + '.' + String(node.className || ''));
    const overflowing = [...document.querySelectorAll('main *, header *, footer *')]
        .filter((node) => node.getClientRects().length > 0)
        .filter((node) => node.getBoundingClientRect().right > doc.clientWidth + 1)
        .map((node) => [node.tagName, String(node.className || '')]);
    return {
        innerWidth: window.innerWidth,
        clientWidth: doc.clientWidth,
        scrollWidth: doc.scrollWidth,
        devicePixelRatio: window.devicePixelRatio,
        bodyFontSize: getComputedStyle(document.body).fontSize,
        glyph,
        controls, clipped, overflowing,
        documentHeight: doc.scrollHeight,
    };
}"""


#: Drag endpoints that select the claim word and punctuation just before a
#: citation, computed from real text ranges on the same rendered line.
NEIGHBOUR_SELECTION_SCRIPT = r"""(marker) => {
    const block = marker.closest('p, li, dd, dt');
    if (!block) return {error: 'citation has no text block'};
    marker.scrollIntoView({block: 'center'});
    const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT);
    const nodes = [];
    let node;
    while ((node = walker.nextNode())) {
        const parent = node.parentElement;
        if (parent !== null && parent.closest('a.cite') !== null) continue;
        if (marker.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_PRECEDING) {
            nodes.push(node);
        }
    }
    const items = [];
    for (const text of nodes) {
        for (let i = 0; i < text.textContent.length; i += 1) {
            items.push({node: text, offset: i, char: text.textContent[i]});
        }
    }
    let end = items.length;
    while (end > 0 && /\s/.test(items[end - 1].char)) end -= 1;
    let anchor = -1;
    for (let i = end - 1; i >= 0; i -= 1) {
        if (/[A-Za-z0-9]/.test(items[i].char)) { anchor = i; break; }
    }
    if (anchor < 0) return {error: 'no claim word before the citation'};
    let wordStart = anchor;
    while (wordStart > 0 && !/\s/.test(items[wordStart - 1].char)) wordStart -= 1;
    const rect = (first, last) => {
        const range = document.createRange();
        range.setStart(first.node, first.offset);
        range.setEnd(last.node, last.offset + 1);
        return range.getBoundingClientRect();
    };
    const firstRect = rect(items[wordStart], items[wordStart]);
    const lastRect = rect(items[end - 1], items[end - 1]);
    return {
        href: marker.getAttribute('href'),
        word: items.slice(wordStart, anchor + 1).map((item) => item.char).join(''),
        punct: items.slice(anchor + 1, end).map((item) => item.char).join(''),
        start: {x: (lastRect.left + lastRect.right) / 2,
                y: (lastRect.top + lastRect.bottom) / 2},
        end: {x: firstRect.left + 1, y: (firstRect.top + firstRect.bottom) / 2},
        viewport: {width: window.innerWidth, height: window.innerHeight},
    };
}"""


#: Number of rendered lines of the text block that holds each citation tail.
TAIL_LINES_SCRIPT = r"""() => [...document.querySelectorAll('.cite-tail')].map((tail) => {
    const block = tail.closest('p, li, dd, dt');
    const range = document.createRange();
    range.selectNodeContents(block);
    const tops = new Set([...range.getClientRects()]
        .map((rect) => Math.round(rect.top * 10) / 10));
    return tops.size;
})"""


def _fallback_font_page(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    base: str,
    profile: str,
    scheme: str,
    width: int,
) -> Any:
    """Open `/` with every local webfont request aborted before it is fetched."""
    engine = _engine(request, profile)
    if width == 390:
        options = phone_context(playwright_session, profile, scheme)
    else:
        options = {"viewport": {"width": width, "height": 900}, "color_scheme": scheme}
    page = open_page(engine, **options)
    page.route("**/*.woff2", lambda route: route.abort())
    page.goto(f"{base}/", wait_until="load")
    page.evaluate("document.fonts.ready")
    return page


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [320, 360, 390, 720, 1440])
def test_home_fallback_font_keeps_citations_intact_hittable_and_focusable(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """AC1: a real fallback font keeps every citation property the site font has."""
    label = f"{profile}-{scheme}-{width}"
    loaded = _home_page(request, playwright_session, open_page, live_server, profile, scheme, 390)
    loaded_state = loaded.evaluate(FALLBACK_FONT_STATE_SCRIPT)
    assert "LedgerSans" in loaded_state["family"], (label, loaded_state["family"])
    assert any(face[0] == "LedgerSans" and face[2] == "loaded" for face in loaded_state["faces"]), (
        label,
        loaded_state["faces"],
    )
    assert loaded_state["sampleWidth"] is not None, label

    page = _fallback_font_page(
        request, playwright_session, open_page, live_server, profile, scheme, width
    )
    state = page.evaluate(FALLBACK_FONT_STATE_SCRIPT)
    assert state["faces"], (label, state)
    assert state["loaded"] == [], (label, state["faces"])
    assert "LedgerSans" in state["family"], (label, state["family"])
    assert state["sampleWidth"] is not None, label
    # The glyph advance of the same text node differs under the fallback, so the
    # page really renders a different physical font, not merely a failed face.
    assert abs(state["sampleWidth"] - loaded_state["sampleWidth"]) > 0.5, (
        label,
        state["sampleWidth"],
        loaded_state["sampleWidth"],
    )

    wrap = page.evaluate(CITATION_WRAP_SCRIPT)
    assert len(wrap["tails"]) == 22, (label, wrap["tails"])
    assert [tail["hrefs"] for tail in wrap["tails"]] == CITATION_TAILS, label
    for tail in wrap["tails"]:
        assert tail["error"] is None, (label, tail)
        assert tail["split"] is False, (label, tail)
    assert wrap["scrollWidth"] <= wrap["viewportWidth"] + 1, (label, wrap)

    clearance = page.evaluate(CITATION_CLEARANCE_SCRIPT)
    assert len(clearance) == 22, (label, clearance)
    block_lines = page.evaluate(TAIL_LINES_SCRIPT)
    assert len(block_lines) == 22, (label, block_lines)
    for entry, lines in zip(clearance, block_lines, strict=True):
        assert entry["overlaps"] == [], (label, entry["hrefs"], entry["overlaps"])
        assert entry["lineHeight"] > 0, (label, entry)
        assert entry["padding"] == [["0px"] * 4] * len(entry["hrefs"]), (label, entry["hrefs"])
        assert entry["margin"] == [["0px"] * 4] * len(entry["hrefs"]), (label, entry["hrefs"])
        assert entry["markerHeight"] <= entry["lineHeight"] + 0.5, (
            label,
            entry["hrefs"],
            entry["markerHeight"],
            entry["lineHeight"],
        )
        for gaps in (entry["withGaps"], entry["withoutGaps"]):
            for gap in gaps:
                assert gap <= entry["lineHeight"] + 0.5, (label, entry["hrefs"], gap)
        if lines > 1:
            real_gaps = [gap for gap in entry["withGaps"] if gap > entry["lineHeight"] / 2]
            for gap in real_gaps:
                assert entry["lineHeight"] - 1.5 <= gap <= entry["lineHeight"] + 0.5, (
                    label,
                    entry["hrefs"],
                    entry["withGaps"],
                    entry["lineHeight"],
                )
        for region in entry["regions"]:
            assert region["left"] >= -0.5, (label, entry["hrefs"], region)
            assert region["right"] <= entry["viewportWidth"] + 1, (label, entry["hrefs"], region)
        if entry["next"]:
            assert entry["region"]["bottom"] <= entry["next"]["top"] + 0.5, (label, entry["hrefs"])
        if entry["previous"] and entry["blockTag"] not in ("DD", "DT"):
            assert entry["region"]["top"] >= entry["previous"]["bottom"] - 0.5, (
                label,
                entry["hrefs"],
            )
        assert entry["scrollWidth"] <= entry["viewportWidth"] + 1, (label, entry["hrefs"])

    hits = page.evaluate(CITATION_HIT_AUDIT_SCRIPT)
    assert hits["count"] == 38, (label, hits["count"])
    assert hits["failures"] == [], (label, hits["failures"][:6])
    assert hits["scrollWidth"] <= hits["viewportWidth"] + 1, (label, hits)

    markers = page.locator("a.cite")
    neighbours: list[dict[str, Any]] = []
    for index in range(markers.count()):
        neighbour = markers.nth(index).evaluate(CITATION_NEIGHBOUR_SCRIPT)
        assert "error" not in neighbour, (label, index, neighbour)
        assert neighbour["char"] not in " ", (label, index, neighbour)
        assert not neighbour["hitIsCitation"], (label, index, neighbour)
        neighbours.append(neighbour)

    # Real text selection over the inactive prose and punctuation that precedes
    # representative single markers and cluster members.
    for index in (0, 10, 11, 12, markers.count() - 1):
        fresh = markers.nth(index).evaluate(NEIGHBOUR_SELECTION_SCRIPT)
        assert "error" not in fresh, (label, fresh)
        assert fresh["word"], (label, fresh)
        for point in (fresh["start"], fresh["end"]):
            assert 0 <= point["x"] <= fresh["viewport"]["width"], (label, point)
            assert 0 <= point["y"] <= fresh["viewport"]["height"], (label, point)
        page.mouse.move(fresh["end"]["x"], fresh["end"]["y"])
        page.mouse.down()
        page.mouse.move(fresh["start"]["x"], fresh["start"]["y"], steps=10)
        page.mouse.up()
        selection = " ".join(page.evaluate("() => window.getSelection().toString()").split())
        assert selection.strip(), (label, fresh, selection)
        assert fresh["word"] in selection, (label, fresh, selection)
        assert page.url.endswith("/"), (label, page.url)

    if width == 390:
        # Sequential keyboard focus must still reach the same 38 citations, in
        # document order, with a visible outline inside the viewport.
        page.goto(f"{live_server}/", wait_until="load")
        page.evaluate("document.fonts.ready")
        focused: list[dict[str, Any]] = []
        for _ in range(240):
            page.keyboard.press("Tab")
            focused_state = page.evaluate(
                """() => {
                    const element = document.activeElement;
                    if (!element) return null;
                    const style = getComputedStyle(element);
                    const rect = element.getBoundingClientRect();
                    return {href: element.getAttribute && element.getAttribute('href'),
                            cite: element.matches && element.matches('a.cite'),
                            outlineStyle: style.outlineStyle,
                            outlineWidth: style.outlineWidth,
                            left: rect.left, right: rect.right};
                }"""
            )
            assert focused_state is not None, label
            if focused_state["cite"]:
                focused.append(focused_state)
            if len(focused) == len(CITATION_LINKS):
                break
        assert [item["href"] for item in focused] == CITATION_LINKS, (
            label,
            [item["href"] for item in focused],
        )
        for item in focused:
            assert item["outlineStyle"] != "none", (label, item)
            assert float(item["outlineWidth"].removesuffix("px")) > 0, (label, item)
            assert item["left"] >= -0.5 and item["right"] <= 390 + 1, (label, item)


#: The frozen five-step copy of HOME-COPY.md: each step title and the biological
#: claims that step and the two named B-cell signals must keep.
HOME_STEP_CLAIMS = (
    (
        "Show pieces of the drug.",
        ("antigen-presenting cell, APC", "major histocompatibility complex class II, MHC-II"),
    ),
    ("Recognize the pieces.", ("helper T cell, CD4",)),
    ("Bind the intact drug.", ("B-cell receptor, BCR", "Signal 1.")),
    (
        "Show pieces and get help.",
        ("CD40L on the T cell binds CD40 on the B cell", "cytokines", "Signal 2."),
    ),
    ("Make antibodies or remember.", ("plasma cells", "memory B cells")),
)


def _closest(points: Sequence[dict[str, float]], target: dict[str, float]) -> float:
    """Return the smallest distance between sampled points and a target point."""
    return min(math.hypot(point["x"] - target["x"], point["y"] - target["y"]) for point in points)


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [390, 1440])
def test_home_mechanism_picture_structure_and_copy_agree_in_both_layouts(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    width: int,
) -> None:
    """AC2: both pictures, the alternative and the copy keep the frozen mechanism."""
    label = f"{profile}-{scheme}-{width}"
    page = _home_page(request, playwright_session, open_page, live_server, profile, scheme, width)
    state = page.evaluate(MECHANISM_GEOMETRY_SCRIPT)
    assert "error" not in state, (label, state)
    assert state["scrollWidth"] <= state["viewportWidth"] + 1, (label, state)
    expected = "home-art-signals" if width < 851 else "home-art-wide"
    assert expected in state["classes"].split(), (label, state["classes"])

    texts = state["texts"]
    by_text = {entry["text"]: entry for entry in texts}

    def heading(number: int) -> list[dict[str, Any]]:
        matches = [entry for entry in texts if entry["text"].startswith(f"{number} ·")]
        expected = 2 if number == 5 else 1
        assert len(matches) == expected, (label, number, [entry["text"] for entry in texts])
        return matches

    def nearest_cell(target: dict[str, float], cells: Sequence[dict[str, Any]]) -> dict[str, Any]:
        return min(
            cells, key=lambda cell: math.hypot(cell["x"] - target["x"], cell["y"] - target["y"])
        )

    headings = {number: heading(number) for number in range(1, 6)}
    step3 = nearest_cell(headings[3][0]["point"], state["cells"])
    step4 = nearest_cell(headings[4][0]["point"], state["cells"])
    assert step3 is not step4, (label, step3, step4)

    # 1. The membrane-anchored BCR: exactly one receptor spans the step-3 B-cell
    # membrane, extends outward and sits at the intact drug it binds.
    crossing = []
    for item in state["receptors"]:
        distances = [
            math.hypot(point["x"] - step3["x"], point["y"] - step3["y"]) for point in item["points"]
        ]
        if min(distances) < step3["radius"] and max(distances) > step3["radius"]:
            crossing.append((item, min(distances), max(distances)))
    assert len(crossing) == 1, (label, "BCR does not span the membrane", len(crossing))
    receptor, inner, outer = crossing[0]
    assert inner >= step3["radius"] - 10, (
        label,
        "BCR is buried inside the cell",
        inner,
        step3["radius"],
    )
    assert outer >= step3["radius"] + 2, (
        label,
        "BCR does not extend outward",
        outer,
        step3["radius"],
    )
    assert outer <= step3["radius"] + 25, (
        label,
        "BCR is detached from the membrane",
        outer,
        step3["radius"],
    )
    drugs = state["drugs"]
    assert drugs, (label, "no protein drug marker")

    def drug_centre(drug: dict[str, float]) -> dict[str, float]:
        return {"x": (drug["left"] + drug["right"]) / 2, "y": (drug["top"] + drug["bottom"]) / 2}

    assert min(_closest(receptor["points"], drug_centre(drug)) for drug in drugs) <= 60, (
        label,
        "BCR is not at the intact drug",
    )
    signal1 = [entry for entry in texts if entry["text"].startswith("Signal 1")]
    assert len(signal1) == 1, (label, [entry["text"] for entry in texts])
    assert nearest_cell(signal1[0]["point"], state["cells"]) is step3, (
        label,
        "Signal 1 is not attached to the step-3 B cell",
        signal1[0]["text"],
    )
    assert _closest(receptor["points"], signal1[0]["point"]) <= 130, (
        label,
        "Signal 1 is not attached to the BCR",
        signal1[0]["text"],
    )

    # 2. The same helper contacts the B-cell membrane: one receptor touches both
    # membranes of an adjacent cell pair and carries the CD40L label.
    contact_label = by_text.get("CD40L–CD40 contact")
    assert contact_label is not None, (label, sorted(by_text))
    spanners: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for item in state["receptors"]:
        touched = [
            cell for cell in state["cells"] if _closest(item["points"], cell) <= cell["radius"] + 4
        ]
        if len(touched) >= 2:
            spanners.append((item, touched))
    assert len(spanners) == 1, (label, "no single receptor joins two membranes", len(spanners))
    contact, touched = spanners[0]
    cell_a, cell_b = touched[0], touched[1]
    gap = (
        math.hypot(cell_a["x"] - cell_b["x"], cell_a["y"] - cell_b["y"])
        - cell_a["radius"]
        - cell_b["radius"]
    )
    assert 0 <= gap <= 25, (label, "membranes are not in contact", gap)
    assert _closest(contact["points"], contact_label["point"]) <= 150, (label, contact_label)

    # 3. Cytokine dots are separate, unlabeled dots outside both membranes and
    # carry their own label.
    cytokines = by_text.get("Cytokines")
    assert cytokines is not None, (label, sorted(by_text))
    assert len(state["dots"]) >= 3, (label, "missing cytokine dots", state["dots"])
    for dot in state["dots"]:
        for cell in (cell_a, cell_b):
            assert math.hypot(dot["x"] - cell["x"], dot["y"] - cell["y"]) > cell["radius"] + 1, (
                label,
                "cytokine dot inside a cell",
                dot,
                cell,
            )
    dots_centre = {
        "x": sum(dot["x"] for dot in state["dots"]) / len(state["dots"]),
        "y": sum(dot["y"] for dot in state["dots"]) / len(state["dots"]),
    }
    assert (
        math.hypot(
            dots_centre["x"] - cytokines["point"]["x"], dots_centre["y"] - cytokines["point"]["y"]
        )
        <= 140
    ), (
        label,
        "cytokine label detached",
    )
    assert cytokines["point"]["y"] <= max(dot["y"] for dot in state["dots"]) + 30, (
        label,
        "cytokine label is not beside the dots",
    )

    # 4. The step 3 -> step 4 connector points at the step-4 B cell, starts at
    # the step-3 cell and its real geometry never runs through any text box, in
    # particular not the Signal 1 label.
    connector = min(
        state["flows"],
        key=lambda item: math.hypot(
            item["points"][-1]["x"] - step4["x"], item["points"][-1]["y"] - step4["y"]
        ),
    )
    end_distance = math.hypot(
        connector["points"][-1]["x"] - step4["x"], connector["points"][-1]["y"] - step4["y"]
    )
    start_distance = math.hypot(
        connector["points"][0]["x"] - step3["x"], connector["points"][0]["y"] - step3["y"]
    )
    assert end_distance <= step4["radius"] + 45, (label, "no arrow into step 4", end_distance)
    assert start_distance <= step3["radius"] + 45, (
        label,
        "arrow does not start at step 3",
        start_distance,
    )
    assert connector["marker"], (label, "step 3->4 connector has no arrowhead")
    assert connector["stroke"] not in ("none", ""), (label, connector["stroke"])

    def inside(rect: dict[str, float], point: dict[str, float], margin: float = 0.0) -> bool:
        return (
            rect["left"] + margin <= point["x"] <= rect["right"] - margin
            and rect["top"] + margin <= point["y"] <= rect["bottom"] - margin
        )

    for point in connector["points"]:
        for entry in texts:
            assert not inside(entry["rect"], point), (
                label,
                "connector runs through text",
                entry["text"],
            )
    assert not any(inside(signal1[0]["rect"], point) for point in connector["points"]), (
        label,
        "step 3->4 connector touches Signal 1",
    )

    # The protein drug carries its label next to the intact drug at step 3.
    assert "Protein drug" in by_text, (label, sorted(by_text))
    drugs = state["drugs"]
    assert drugs, (label, "no protein drug marker")
    assert (
        min(
            math.hypot(
                (drug["left"] + drug["right"]) / 2 - by_text["Protein drug"]["point"]["x"],
                (drug["top"] + drug["bottom"]) / 2 - by_text["Protein drug"]["point"]["y"],
            )
            for drug in drugs
        )
        <= 120
    ), (label, "protein drug label detached")

    # 5. The ordered copy keeps the frozen five steps, both signals in the right
    # B-cell steps and the conditional effects/caveat verbatim.
    copy = state["copy"]
    assert len(copy) == 5, (label, copy)
    for text, (title, claims) in zip(copy, HOME_STEP_CLAIMS, strict=True):
        assert title in text, (label, title, text)
        for claim in claims:
            assert claim in text, (label, title, claim, text)
    effects = (
        "Anti-drug antibodies may reduce the drug’s activity, speed up its removal, "
        "or be associated with allergic-type reactions."
    )
    assert effects in state["effects"], (label, state["effects"])
    assert (
        "Not every therapeutic or individual follows this path."
        in page.locator("#mechanism-figure figcaption").inner_text()
    ), label

    alternative = state["alternate"]
    positions = [
        alternative.index(f"{number}. {title}")
        for number, (title, _) in enumerate(HOME_STEP_CLAIMS, 1)
    ]
    assert positions == sorted(positions), (label, alternative)
    assert positions[2] < alternative.index("Signal 1") < positions[3], (label, alternative)
    assert positions[3] < alternative.index("Signal 2") < positions[4], (label, alternative)
    for claim in (
        "APC shows drug pieces in MHC-II",
        "Helper T cell recognizes a displayed piece",
        "B-cell receptor binds intact drug",
        "CD40L → CD40 contact plus cytokines",
        "Plasma cells can release antibodies",
        "memory B cells can help respond again",
    ):
        assert claim in alternative, (label, claim, alternative)
    assert effects in alternative, (label, alternative)

    # Both pictures and the alternative agree on the five steps and both signals
    # in the frozen order; the labels are attached to the right B-cell steps.
    picture_text = " ".join(entry["text"] for entry in texts)
    for number in range(1, 6):
        assert f"{number} ·" in picture_text, (label, number, picture_text)
    assert (
        picture_text.index("Signal 1") < picture_text.index("4 ·") < picture_text.index("Signal 2")
    ), (label, picture_text)
    for role in (
        "Protein drug",
        "APC",
        "Helper T cell",
        "B cell",
        "Plasma cell",
        "Memory B cell",
        "MHC-II",
        "CD40L–CD40 contact",
        "Cytokines",
    ):
        assert role in picture_text, (label, role, picture_text)

    assert (
        page.evaluate(
            "() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1"
        )
        is True
    ), label


def _reflow_page(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    base: str,
    profile: str,
    scheme: str,
    route: str,
) -> Any:
    """Open a route as a 1440-device-pixel window at 200 % zoom.

    At 200 % browser zoom one CSS pixel covers two device pixels, so the layout
    viewport of a 1440-device-pixel window is 720 CSS px wide and every glyph is
    drawn at twice its CSS size. The context below reproduces exactly that
    mapping: a 720 CSS px layout width at device scale factor 2 over 1440 device
    px, which is measured in the test rather than assumed from a small viewport.
    """
    engine = _engine(request, profile)
    page = open_page(
        engine,
        viewport={"width": 720, "height": 450},
        device_scale_factor=2,
        color_scheme=scheme,
    )
    page.goto(f"{base}{route}", wait_until="load")
    page.evaluate("document.fonts.ready")
    return page


@pytest.mark.parametrize("profile", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("route", ["/", "/about/methods"])
def test_home_and_methods_reflow_at_200_percent_zoom(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    open_page: Any,
    live_server: str,
    profile: str,
    scheme: str,
    route: str,
) -> None:
    """AC8: Home and Methods stay complete, unclipped and usable at 200 %."""
    label = f"{profile}-{scheme}-{route}"
    engine = _engine(request, profile)
    baseline = open_page(engine, viewport={"width": 1440, "height": 900}, color_scheme=scheme)
    baseline.goto(f"{live_server}{route}", wait_until="load")
    baseline.evaluate("document.fonts.ready")
    before = baseline.evaluate(ZOOM_STATE_SCRIPT)
    assert before["innerWidth"] == 1440, (label, before["innerWidth"])
    assert before["devicePixelRatio"] == 1, (label, before["devicePixelRatio"])
    assert before["glyph"] is not None, label

    page = _reflow_page(request, playwright_session, open_page, live_server, profile, scheme, route)
    after = page.evaluate(ZOOM_STATE_SCRIPT)

    # Effective 200 % zoom, demonstrated: the same 1440 device pixels now hold
    # 720 CSS px of layout, each CSS px is two device px, and the rendered glyph
    # is twice as tall while the CSS font size is unchanged.
    assert after["clientWidth"] == 720, (label, "layout did not reflow", after["clientWidth"])
    assert after["devicePixelRatio"] == 2, (label, after["devicePixelRatio"])
    assert after["innerWidth"] * after["devicePixelRatio"] == 1440, (
        label,
        after["innerWidth"],
        after["devicePixelRatio"],
    )
    assert after["bodyFontSize"] == before["bodyFontSize"], (
        label,
        before["bodyFontSize"],
        after["bodyFontSize"],
    )
    assert after["glyph"] is not None, label
    assert after["glyph"]["fontSize"] == before["glyph"]["fontSize"], (
        label,
        "the zoom changed the CSS font size",
        before["glyph"],
        after["glyph"],
    )
    device_before = before["glyph"]["height"] * before["devicePixelRatio"]
    device_after = after["glyph"]["height"] * after["devicePixelRatio"]
    assert device_after >= device_before * 1.8, (
        label,
        "text did not scale with the zoom",
        device_before,
        device_after,
    )

    # No document overflow, no local scrolling and no text clipped at either
    # edge of the effective viewport.
    assert after["scrollWidth"] <= after["clientWidth"] + 1, (label, after)
    assert after["clipped"] == [], (label, after["clipped"])
    assert after["overflowing"] == [], (label, after["overflowing"][:8])
    assert after["documentHeight"] > 0, label

    # Every control stays inside the effective layout width, keeps a real hit
    # area and, except AC1's inline citations, the project's 44 x 44 target.
    controls = after["controls"]
    assert controls, label
    for control in controls:
        if not control["onScreen"]:
            # A focus-revealed control (the skip link) is checked by keyboard
            # below; it is not a control clipped by the reflow.
            assert control["width"] > 0 and control["height"] > 0, (label, control)
            continue
        assert control["width"] > 0 and control["height"] > 0, (label, control)
        assert control["left"] >= -0.5, (label, control)
        assert control["right"] <= after["clientWidth"] + 1, (label, control)
        if control["cite"] or control["inline"]:
            continue
        assert control["width"] >= 44 and control["height"] >= 44, (label, control)
        assert control["centreHits"], (label, "control is not hittable", control)

    # The skip link must become visible, outlined and usable inside the
    # effective viewport when it receives keyboard focus.
    skip = page.locator('a[href="#main"]').first
    assert skip.count() == 1, label
    skip.evaluate("element => element.focus()")
    # WebKit scrolls the focused element into view asynchronously; wait until the
    # focus scroll has settled so the measurement below does not race it.
    page.wait_for_function(
        """() => {
            const element = document.activeElement;
            if (!element) return false;
            const rect = element.getBoundingClientRect();
            return rect.top >= -0.5 && rect.bottom <= window.innerHeight + 1;
        }""",
        timeout=5000,
    )
    revealed = page.evaluate(
        """() => {
            const element = document.activeElement;
            if (!element) return null;
            const style = getComputedStyle(element);
            const rect = element.getBoundingClientRect();
            return {tag: element.tagName, text: element.textContent.trim().slice(0, 40),
                    href: element.getAttribute('href'),
                    focusVisible: element.matches(':focus-visible'),
                    active: element === document.querySelector('a[href="#main"]'),
                    left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom,
                    outlineStyle: style.outlineStyle, outlineWidth: style.outlineWidth};
        }"""
    )
    assert revealed is not None, label
    assert revealed["active"] is True, (label, revealed)
    assert revealed["left"] >= -0.5 and revealed["right"] <= after["clientWidth"] + 1, (
        label,
        revealed,
    )
    assert revealed["top"] >= -0.5 and revealed["bottom"] <= 450 + 1, (label, revealed)
    assert revealed["outlineStyle"] != "none", (label, revealed)
    assert float(revealed["outlineWidth"].removesuffix("px")) > 0, (label, revealed)
    citations = [control for control in controls if control["cite"]]
    if route == "/":
        assert citations and all(
            control["right"] <= after["clientWidth"] + 1 for control in citations
        ), (label, citations[:3])
    assert (
        page.evaluate(
            "() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1"
        )
        is True
    ), label
