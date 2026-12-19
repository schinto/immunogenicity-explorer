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
import re
import threading
from collections.abc import Callable, Iterator, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import pytest
from conftest import is_exact_loopback, phone_context, unavailable_page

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
            const texts = [...svg.querySelectorAll('text')].map((node) => ({
                text: node.textContent.trim(),
                fill: getComputedStyle(node).fill,
            }));
            return {
                labelledBy: tokens,
                resolved: tokens.every((token) => svg.querySelector('#' + token) !== null),
                background: background,
                textFills: texts.filter((entry) => entry.text).map((entry) => entry.fill),
                box: box(svg),
            };
        }),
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
        groups: [...document.querySelectorAll('.home-source-groups span')].map(box),
        groupLinks: [...document.querySelectorAll('.home-source-groups a')].map(box),
        bibliography: [...document.querySelectorAll('.home-source-list a')].map(box),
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
    assert theme in mechanism[0] and other not in mechanism[0]
    expected = "home-art-signals" if width < 851 else "home-art-wide"
    assert mechanism[0].endswith(expected), mechanism[0]

    assert len(state["svgs"]) == 2
    for svg in state["svgs"]:
        assert svg["resolved"] is True, svg["labelledBy"]
        assert svg["box"]["width"] > 0 and svg["box"]["height"] > 0
        assert svg["box"]["left"] >= -0.5, svg["box"]
        assert svg["box"]["right"] <= state["viewportWidth"] + 1, svg["box"]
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
    """AC7a: group, bibliography and footer targets are at least 44 x 44 px."""
    page = open_page(
        _engine(request, profile),
        **phone_context(playwright_session, profile, scheme),
    )
    page.goto(f"{live_server}/", wait_until="load")

    state = page.evaluate(CLAIM_TARGETS_SCRIPT)
    assert len(state["groups"]) == 8
    assert len(state["groupLinks"]) == 21
    assert len(state["bibliography"]) == 18
    assert len(state["footer"]) == 1
    for selector in ("groupLinks", "bibliography", "footer"):
        for box in state[selector]:
            assert box["width"] >= 44, (selector, box)
            assert box["height"] >= 44, (selector, box)
            assert box["left"] >= 0 and box["right"] <= state["viewportWidth"] + 1, box
    for index, first in enumerate(state["groupLinks"]):
        for second in state["groupLinks"][index + 1 :]:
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

    page.locator('#sources-1-3 a[href="#source-1"]').first.click()
    page.wait_for_url(f"{live_server}/#source-1")
    assert page.url.endswith("/#source-1")
    assert page.locator("#source-1").bounding_box() is not None

    page.go_back()
    page.wait_for_url(f"{live_server}/#ada")
    assert page.url.endswith("/#ada")
    page.go_forward()
    page.wait_for_url(f"{live_server}/#source-1")
    assert page.url.endswith("/#source-1")


def test_home_no_script_citation_marker_arrives_and_keeps_history(
    browser: object,
    open_page: Any,
    live_server: str,
) -> None:
    """AC7a: claim markers, not only group members, work natively with JS off."""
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

    page.locator('#sources-1-3 a[href="#source-1"]').first.click()
    page.wait_for_url(f"{live_server}/#source-1")
    assert page.url.endswith("/#source-1")

    page.locator('a.cite[href="#sources-4-5"]').first.click()
    page.wait_for_url(f"{live_server}/#sources-4-5")
    assert page.url.endswith("/#sources-4-5")
    assert page.locator("#sources-4-5").bounding_box() is not None

    page.go_back()
    page.wait_for_url(f"{live_server}/#source-1")
    assert page.url.endswith("/#source-1")
    page.go_back()
    page.wait_for_url(f"{live_server}/#ada")
    assert page.url.endswith("/#ada")
    page.go_forward()
    page.wait_for_url(f"{live_server}/#source-1")
    assert page.url.endswith("/#source-1")
    page.go_forward()
    page.wait_for_url(f"{live_server}/#sources-4-5")
    assert page.url.endswith("/#sources-4-5")


# --- Checkpoint 2 repair: citation target clearance and wrapping -------------

#: Every Home citation, by exact destination and accessible name.
EXPECTED_CITATIONS = {
    "#source-1": ["Source 1"],
    "#sources-1-3": ["Sources 1 and 3"],
    "#sources-1-2-3": ["Sources 1, 2 and 3"],
    "#sources-4-5": ["Sources 4 and 5"],
    "#sources-8-10": ["Sources 8 and 10"],
    "#source-12": ["Source 12"],
    "#sources-8-13-14": ["Sources 8, 13 and 14"],
    "#sources-8-9-15": ["Sources 8, 9 and 15"],
    "#sources-8-17-18": ["Sources 8, 17 and 18"],
    "#source-7": ["Source 7"],
    "#source-6": ["Source 6"],
    "#source-11": ["Source 11"],
    "#source-8": ["Source 8"],
}

#: The review-402/405 wrapping counterexamples, per viewport width, keyed by the
#: actual final word of the claim text before each marker.
COUNTEREXAMPLE_TAILS = {
    320: [("#source-1", "(ADAs)."), ("#sources-1-2-3", "studies.")],
    360: [("#source-7", "ADAs.")],
    390: [("#sources-4-5", "peptides."), ("#sources-8-13-14", "comparable.")],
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
    for (const marker of document.querySelectorAll('a.cite')) {
        const entry = {href: marker.getAttribute('href'), error: null};
        const block = marker.closest('p, li, dd, dt');
        if (!block) {
            entry.error = 'citation has no text block';
            tails.push(entry);
            continue;
        }
        const before = [];
        const after = [];
        const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT);
        let node;
        while ((node = walker.nextNode())) {
            if (marker.contains(node)) continue;
            if (marker.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_PRECEDING) {
                before.push(node);
            } else {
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
        const markerRect = marker.getBoundingClientRect();
        const punctRect = punctItems.length ? rectOf(punctItems) : null;
        const afterRect = afterPunctuation.length ? rectOf(afterPunctuation) : null;
        entry.wordTop = wordRect.top;
        entry.markerTop = markerRect.top;
        entry.markerLeft = markerRect.left;
        entry.markerRight = markerRect.right;
        entry.split = !sameLine(wordRect, markerRect)
            || (punctRect !== null && !sameLine(punctRect, markerRect))
            || (afterRect !== null && !sameLine(afterRect, wordRect));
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
    for (const marker of document.querySelectorAll('a.cite')) {
        const rect = box(marker);
        const region = {left: (rect.left + rect.right) / 2 - 22,
                        top: (rect.top + rect.bottom) / 2 - 22,
                        right: (rect.left + rect.right) / 2 + 22,
                        bottom: (rect.top + rect.bottom) / 2 + 22};
        const block = blockOf(marker);
        const rowGroup = block && ['DD', 'DT'].includes(block.tagName)
            ? block.parentElement : block;
        const next = rowGroup && rowGroup.nextElementSibling;
        const previous = rowGroup && rowGroup.previousElementSibling;
        const hit = interactive.filter((element) => element !== marker
            && !marker.contains(element) && !element.contains(marker))
            .filter((element) => overlaps(region, box(element)))
            .map((element) => element.getAttribute('href') || element.tagName);
        const style = getComputedStyle(marker);
        const lineHeight = parseFloat(getComputedStyle(block).lineHeight);
        const withGaps = lineGaps(block);
        const display = marker.style.display;
        marker.style.display = 'none';
        const withoutGaps = lineGaps(block);
        marker.style.display = display;
        report.push({
            href: marker.getAttribute('href'),
            label: marker.getAttribute('aria-label'),
            rect, region,
            blockTag: block ? block.tagName : null,
            next: next ? box(next) : null,
            previous: previous ? box(previous) : null,
            previousTag: previous ? previous.tagName : null,
            overlaps: hit,
            lineHeight,
            markerHeight: rect.height,
            padding: [style.paddingTop, style.paddingRight,
                      style.paddingBottom, style.paddingLeft],
            margin: [style.marginTop, style.marginRight,
                     style.marginBottom, style.marginLeft],
            withGaps, withoutGaps,
            inTail: marker.closest('.cite-tail') !== null,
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
    markers = page.locator("a.cite")
    assert markers.count() == 16

    destinations = [marker.get_attribute("href") for marker in markers.all()]
    labels = [marker.get_attribute("aria-label") for marker in markers.all()]
    for destination, label in zip(destinations, labels, strict=True):
        assert label in EXPECTED_CITATIONS[destination], (destination, label)
    assert set(destinations) == set(EXPECTED_CITATIONS)

    for index in range(markers.count()):
        marker = markers.nth(index)
        destination = marker.get_attribute("href")
        for name in ("center", "lower_left"):
            # Re-scroll and re-measure before every click: a fragment jump
            # moves the page, so earlier viewport coordinates are stale.
            marker.evaluate("element => element.scrollIntoView({block: 'center'})")
            geometry = marker.evaluate(HIT_REGION_SCRIPT)
            assert geometry["height"] <= 23, geometry
            for point_name, point in geometry["points"].items():
                assert point["inside"], (destination, point_name, point)
            point = geometry["points"][name]
            page.mouse.click(point["x"], point["y"])
            page.wait_for_url(f"{live_server}/{destination}")
            assert page.url.endswith(destination), (destination, name, page.url)
            assert page.locator(destination).count() == 1, destination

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
    assert len(tails) == 16, tails
    for tail in tails:
        assert tail["error"] is None, (width, scheme, tail)
        assert tail["href"] is not None, tail
        assert tail["word"], tail
        assert not tail["split"], (width, scheme, tail)
        assert tail["markerLeft"] >= -0.5, (width, tail)
        assert tail["markerRight"] <= state["viewportWidth"] + 1, (width, tail)
    assert state["scrollWidth"] <= state["viewportWidth"] + 1, state

    observed = {(tail["href"], tail["word"]) for tail in tails}
    for href, word in COUNTEREXAMPLE_TAILS.get(width, []):
        assert (href, word) in observed, (width, href, word, observed)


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
    assert len(report) == 16, len(report)

    seen = set()
    for entry in report:
        label = (entry["href"], entry["label"])
        seen.add(entry["href"])
        assert entry["inTail"], label
        assert entry["overlaps"] == [], (width, scheme, label, entry["overlaps"])
        assert entry["padding"] == ["0px"] * 4, label
        assert entry["margin"] == ["0px"] * 4, label
        assert entry["markerHeight"] <= entry["lineHeight"] + 0.5, (
            label,
            entry["markerHeight"],
            entry["lineHeight"],
        )
        for gaps in (entry["withGaps"], entry["withoutGaps"]):
            for gap in gaps:
                assert gap <= entry["lineHeight"] + 0.5, (label, gap, entry["lineHeight"])
        assert entry["region"]["left"] >= -0.5, (label, entry["region"])
        assert entry["region"]["right"] <= entry["viewportWidth"] + 1, (label, entry["region"])
        if entry["next"]:
            # The 44 px region must not reach into the following row.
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
    assert seen == set(EXPECTED_CITATIONS), seen
    assert report[0]["scrollWidth"] <= report[0]["viewportWidth"] + 1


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

    # Drag across the first line of the row that follows the [4, 5] marker.
    # The Home document is far taller than the 390 x 844 phone viewport, so the
    # row must be scrolled into view before the drag: WebKit hit-tests mouse
    # events in viewport coordinates, and a drag whose points lie outside the
    # viewport selects nothing. Scroll, re-measure and require both drag points
    # to be inside the visible viewport, then drag with intermediate moves.
    following = page.locator(".home-mechanism-copy li").nth(1)
    following.evaluate("element => element.scrollIntoView({block: 'center'})")
    box = following.bounding_box()
    assert box is not None
    viewport = page.evaluate("() => ({width: window.innerWidth, height: window.innerHeight})")
    start = (box["x"] + 4, box["y"] + 11)
    end = (box["x"] + min(box["width"] - 4, 220), box["y"] + 11)
    for point in (start, end):
        assert 0 <= point[0] <= viewport["width"], (point, viewport)
        assert 0 <= point[1] <= viewport["height"], (point, viewport)
    page.mouse.move(*start)
    page.mouse.down()
    page.mouse.move(*end, steps=10)
    page.mouse.up()
    selection = page.evaluate("() => window.getSelection().toString()")
    assert "APC displays those pieces" in selection, selection
    assert page.url == start_url

    # Keyboard-only: every citation is reachable and shows a visible outline.
    focused: dict[str, dict[str, Any]] = {}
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
            focused[state["href"]] = state
        if len(focused) == len(EXPECTED_CITATIONS):
            break

    assert set(focused) == set(EXPECTED_CITATIONS), focused.keys()
    for href, state in focused.items():
        assert state["outlineStyle"] != "none", (href, state)
        assert float(state["outlineWidth"].removesuffix("px")) > 0, (href, state)
        assert state["left"] >= -0.5 and state["right"] <= 390 + 1, (href, state)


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
