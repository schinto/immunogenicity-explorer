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

import re
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urljoin

import pytest
from conftest import is_exact_loopback, phone_context, unavailable_page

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
