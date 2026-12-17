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

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urljoin

import pytest
from conftest import is_exact_loopback, unavailable_page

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
    """Fail closed on every request outside one exact loopback origin.

    A routing handler that continues a request lets the browser follow a
    server redirect without another routing call, so a redirect could leave the
    origin before the handler ran again. This guard therefore fetches approved
    requests itself with redirect following disabled, resolves the whole target
    chain of every redirect, and only fulfils a redirect whose targets stay on
    the exact origin. Any other request is aborted before egress.
    """

    #: How many redirect hops are resolved before the chain is refused.
    MAX_HOPS = 3

    def __init__(self, origin: str) -> None:
        self.origin = origin
        self.blocked: list[dict[str, str]] = []
        self.redirects: list[dict[str, str]] = []

    def install(self, context: Any) -> None:
        """Guard every request of `context` before its first navigation."""
        context.route("**/*", self.handle)

    def _block(self, route: Any, request: Any, reason: str) -> None:
        """Record and abort one request before it can leave the browser."""
        self.blocked.append({"url": request.url, "type": request.resource_type, "reason": reason})
        try:
            route.abort("blockedbyclient")
        except Exception as error:
            if not _route_closed(error):
                raise

    def handle(self, route: Any) -> None:
        """Abort unapproved origins and redirects; fulfil approved responses."""
        request = route.request
        if not is_exact_loopback(request.url, self.origin):
            self._block(route, request, "origin")
            return
        try:
            received = route.fetch(max_redirects=0)
        except Exception as error:
            if _route_closed(error):
                return
            self._block(route, request, f"error: {error}")
            return
        hops: list[dict[str, str]] = []
        current_url = request.url
        current = received
        for _ in range(self.MAX_HOPS):
            if not 300 <= current.status < 400:
                break
            location = current.headers.get("location")
            target = urljoin(current_url, location) if location else ""
            if not target or not is_exact_loopback(target, self.origin):
                self._block(route, request, "redirect")
                return
            hops.append({"from": current_url, "to": target, "status": str(current.status)})
            try:
                current = route.fetch(url=target, max_redirects=0)
            except Exception as error:
                if _route_closed(error):
                    return
                self._block(route, request, f"redirect error: {error}")
                return
            current_url = target
        else:
            if 300 <= current.status < 400:
                self._block(route, request, "redirect chain")
                return
        self.redirects.extend(hops)
        try:
            route.fulfill(response=received)
        except Exception as error:
            if not _route_closed(error):
                raise


def _start_local_origin(
    routes: dict[str, tuple[int, dict[str, str], bytes]], seen: list[str]
) -> tuple[ThreadingHTTPServer, str]:
    """Start an in-process HTTP origin for the isolated negative control."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler protocol
            seen.append(self.path)
            status, headers, body = routes.get(self.path, (404, {}, b""))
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
    request. The guard fulfils approved responses itself and resolves the
    target of every redirect, so the real same-origin 307 still reaches
    `/cohorts` while an off-origin target is aborted before egress. The
    isolated local negative control at the end proves both the subresource and
    the redirect case stay local.
    """
    guard = ExactOriginGuard(live_server)
    context = browser.new_context(  # type: ignore[attr-defined]
        color_scheme="light", viewport={"width": 1440, "height": 900}
    )
    guard.install(context)
    try:
        page = context.new_page()
        page.goto(f"{live_server}/?inn=deliberately&page=2", wait_until="load")

        assert page.url == f"{live_server}/cohorts?inn=deliberately&page=2"
        assert page.locator("#inn").input_value() == "deliberately"
        assert page.locator("#cohorts tbody tr").count() == 10
        assert_exact_navigation(page, "legacy query on cohorts", "Cohorts")
        assert guard.blocked == []
        assert guard.redirects == [
            {
                "from": f"{live_server}/?inn=deliberately&page=2",
                "to": f"{live_server}/cohorts?inn=deliberately&page=2",
                "status": "307",
            }
        ]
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
