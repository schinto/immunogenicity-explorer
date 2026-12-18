"""AC9 network inventory for spec 003.

For fresh Chromium contexts this suite records the browser's own request and
response events from before navigation through `load` and
`document.fonts.ready`. It runs every state in both colour schemes, counts
distinct requested URLs separately for documents, CSS, fonts and scripts and
records each URL with its resource type and response status. It fails on any
automatic CSS/font URL outside the manifest, any script, any third-party
request and any failed or redirected CSS/font request.

Every browser context of this suite carries one exact-origin guard: a request
outside the approved scheme/host/port is aborted before egress, and an approved
request that answers with a redirect is aborted instead of being forwarded to
the redirect target. Two loopback-only servers prove both behaviours: a request
to an unapproved loopback origin never reaches it, and a redirect from the
approved origin never reaches the second loopback origin.

The direct asset bodies are measured separately, with `Accept-Encoding:
identity`, because a browser request inventory reports URLs, not byte sizes.
Those identity requests refuse redirects (`max_redirects=0`) instead of
following them. The production-image byte budgets are also asserted inside the
built image by `test_installed_assets.py`.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

import pytest
from conftest import (
    DESKTOP_VIEWPORT,
    MANIFEST,
    MANIFEST_CSS,
    MANIFEST_FONTS,
    STATE_PATHS,
    LoopbackGuard,
    goto,
    is_exact_loopback,
    page_for,
    unavailable_page,
    wait_for_state,
)

pytestmark = pytest.mark.browser

CSS_BUDGET = 24_576
FONT_BUDGET = 409_600
SCHEMES = ("light", "dark")


class _ProbeHandler(BaseHTTPRequestHandler):
    """Serve `/target` and `/redirect` for the loopback-only guard probes."""

    hits: list[str] = []
    redirect_to: str | None = None

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API name
        self.hits.append(self.path)
        if self.path == "/redirect" and self.redirect_to:
            self.send_response(302)
            self.send_header("Location", self.redirect_to)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path == "/target":
            body = b"target"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        """Keep the test output free of request logs."""


class ProbeServer:
    """A loopback HTTP origin with its own request log."""

    def __init__(self, redirect_to: str | None = None) -> None:
        handler = type(
            "_Handler",
            (_ProbeHandler,),
            {"hits": [], "redirect_to": redirect_to},
        )
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.httpd.daemon_threads = True
        self.handler = handler
        self.origin = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def hits(self) -> list[str]:
        """Return every path this origin served."""
        return self.handler.hits

    def start(self) -> None:
        """Start serving on the loopback thread."""
        self._thread.start()

    def close(self) -> None:
        """Stop serving and release the port."""
        self.httpd.shutdown()
        self.httpd.server_close()
        self._thread.join(timeout=10)


@pytest.fixture
def loopback_probe() -> Iterator[tuple[ProbeServer, ProbeServer]]:
    """Return a redirecting loopback origin and the second origin it targets."""
    sink = ProbeServer()
    redirector = ProbeServer(redirect_to=f"{sink.origin}/target")
    for server in (sink, redirector):
        server.start()
    try:
        yield redirector, sink
    finally:
        for server in (redirector, sink):
            server.close()


def collect(page: Any, url: str, guard: LoopbackGuard) -> dict[str, Any]:
    """Navigate once and return every request, response, failure and blocked URL.

    The context already carries the exact-origin guard, which aborts anything
    outside the approved origin and refuses to forward a redirect before it can
    reach another origin.
    """
    requests: list[Any] = []
    responses: list[Any] = []
    failed: list[Any] = []
    guard.reset()
    page.on("request", lambda request: requests.append(request))
    page.on("response", lambda response: responses.append(response))
    page.on("requestfailed", lambda request: failed.append(request))
    goto(page, url)
    # Fonts load after `load`; without this wait a late font request would be
    # missing from the inventory.
    page.evaluate("() => document.fonts.ready.then(() => true)")
    return {
        "requests": requests,
        "responses": responses,
        "failed": failed,
        "blocked": list(guard.blocked),
    }


def inventory(events: dict[str, Any]) -> dict[str, Any]:
    """Classify distinct request URLs by resource type and record per-URL evidence."""
    by_type: dict[str, set[str]] = {}
    for request in events["requests"]:
        by_type.setdefault(request.resource_type, set()).add(request.url)
    response_by_url = {response.url: response for response in events["responses"]}
    resources = []
    for request in events["requests"]:
        response = response_by_url.get(request.url)
        resources.append(
            {
                "url": request.url,
                "type": request.resource_type,
                "status": response.status if response is not None else None,
            }
        )
    unique: dict[str, dict[str, Any]] = {}
    for resource in resources:
        unique.setdefault(resource["url"], resource)
    return {
        "by_type": {kind: sorted(urls) for kind, urls in by_type.items()},
        "resources": sorted(unique.values(), key=lambda item: item["url"]),
        "responses": response_by_url,
        "failed": [request.url for request in events["failed"]],
        "blocked": events["blocked"],
    }


def assert_offline_inventory(
    record: dict[str, Any],
    origin: str,
    state: str,
    scheme: str,
    document_status: int,
) -> dict[str, Any]:
    """Assert only manifest assets are fetched, then return the compact report."""
    by_type = record["by_type"]
    responses = record["responses"]
    all_urls = {url for urls in by_type.values() for url in urls}
    label = f"{state}/{scheme}"

    assert record["blocked"] == [], f"{label} attempted an external request: {record['blocked']}"
    assert record["failed"] == [], f"{label} had failed requests: {record['failed']}"
    external = sorted(url for url in all_urls if not is_exact_loopback(url, origin))
    assert external == [], f"{label} made a third-party request: {external}"
    assert "script" not in by_type, f"{label} requested a script: {by_type.get('script')}"
    assert by_type.get("document") == [f"{origin}{STATE_PATHS.get(state, '/cohorts')}"], (
        f"{label} document requests: {by_type.get('document')}"
    )

    css = set(by_type.get("stylesheet", []))
    fonts = set(by_type.get("font", []))
    assert css == {f"{origin}{MANIFEST_CSS}"}, f"{label} CSS requests: {css}"
    assert fonts <= {f"{origin}{path}" for path in MANIFEST_FONTS}, (
        f"{label} requested a font outside the manifest: {fonts}"
    )
    unexpected = set(by_type) - {"document", "stylesheet", "font"}
    assert unexpected == set(), f"{label} requested other resource types: {unexpected}"

    document = responses.get(f"{origin}{STATE_PATHS.get(state, '/cohorts')}")
    assert document is not None, f"{label} document response is missing"
    assert document.status == document_status, (
        f"{label} document status {document.status}, expected {document_status}"
    )
    for path in [MANIFEST_CSS, *MANIFEST_FONTS]:
        url = f"{origin}{path}"
        if url not in all_urls:
            continue
        response = responses.get(url)
        assert response is not None, f"{label} has no response for {path}"
        assert response.status == 200, f"{label} {path} returned {response.status}"
        assert response.request.redirected_from is None, f"{label} {path} was redirected"
        content_type = response.headers.get("content-type", "").split(";")[0].strip()
        assert content_type == ("text/css" if path == MANIFEST_CSS else "font/woff2"), (
            f"{label} {path} content-type {content_type!r}"
        )

    by_url = {resource["url"]: resource for resource in record["resources"]}
    documented_state = f"{origin}{STATE_PATHS.get(state, '/cohorts')}"
    assert by_url[documented_state] == {
        "url": documented_state,
        "type": "document",
        "status": document_status,
    }, by_url[documented_state]

    report = {
        "state": state,
        "scheme": scheme,
        "counts": {kind: len(urls) for kind, urls in by_type.items()},
        "document": document.status,
        "resources": record["resources"],
        "stylesheets": sorted(css),
        "fonts": sorted(fonts),
    }
    print("AC9 inventory " + json.dumps(report, sort_keys=True))
    return report


def identity_body(page: Any, url: str) -> bytes:
    """Return the identity-encoded body of `url` and refuse to follow a redirect."""
    try:
        response = page.request.get(url, headers={"accept-encoding": "identity"}, max_redirects=0)
    except Exception as error:  # Playwright raises when max_redirects is exceeded
        raise AssertionError(f"{url} required a redirect or failed: {error}") from error
    assert response.status == 200, f"{url} returned {response.status} (redirect refused)"
    assert response.headers.get("content-encoding") in (None, "identity")
    body = response.body()
    assert body, f"{url} is empty"
    return body


@pytest.mark.parametrize("scheme", SCHEMES)
@pytest.mark.parametrize("state", [*STATE_PATHS, "503"])
def test_ac9_fresh_context_requests_only_the_manifest(
    open_page: Any,
    browser: Any,
    live_server: str,
    loopback_guard: LoopbackGuard,
    scheme: str,
    state: str,
) -> None:
    """A fresh context in either scheme fetches the document, CSS and manifest fonts only."""
    if state == "503":
        page = unavailable_page(browser, open_page, scheme, viewport=DESKTOP_VIEWPORT)
        document_status = 503
    else:
        page = page_for(browser, open_page, scheme, viewport=DESKTOP_VIEWPORT)
        document_status = 200
    events = collect(page, f"{live_server}{STATE_PATHS.get(state, '/cohorts')}", loopback_guard)
    wait_for_state(page)

    record = inventory(events)
    assert_offline_inventory(record, live_server, state, scheme, document_status)

    document = record["by_type"]["document"]
    assert document == [f"{live_server}{STATE_PATHS.get(state, '/cohorts')}"]
    assert record["by_type"]["stylesheet"] == [f"{live_server}{MANIFEST_CSS}"]


@pytest.mark.parametrize("scheme", SCHEMES)
def test_ac9_the_three_manifest_faces_cover_the_states(
    open_page: Any,
    browser: Any,
    live_server: str,
    loopback_guard: LoopbackGuard,
    scheme: str,
) -> None:
    """Across the states every manifest font face is requested, and no other is."""
    observed: set[str] = set()
    for state in ("default", "filtered", "empty-page-1", "503"):
        page = (
            unavailable_page(browser, open_page, scheme, viewport=DESKTOP_VIEWPORT)
            if state == "503"
            else page_for(browser, open_page, scheme, viewport=DESKTOP_VIEWPORT)
        )
        events = collect(page, f"{live_server}{STATE_PATHS.get(state, '/cohorts')}", loopback_guard)
        wait_for_state(page)
        record = inventory(events)
        assert_offline_inventory(record, live_server, state, scheme, 503 if state == "503" else 200)
        observed.update(record["by_type"].get("font", []))
        page.context.close()

    assert observed == {f"{live_server}{path}" for path in MANIFEST_FONTS}, (
        f"{scheme} font faces requested across the states: {sorted(observed)}"
    )


def test_ac9_browser_context_rejects_an_unapproved_origin_before_egress(
    open_page: Any,
    browser: Any,
    live_server: str,
    loopback_guard: LoopbackGuard,
    loopback_probe: tuple[ProbeServer, ProbeServer],
) -> None:
    """A browser context never sends a request to an unapproved loopback origin."""
    from playwright.sync_api import Error as PlaywrightError

    redirector, _sink = loopback_probe
    page = page_for(browser, open_page, "light", viewport=DESKTOP_VIEWPORT)
    loopback_guard.reset()
    with pytest.raises(PlaywrightError):
        page.goto(f"{redirector.origin}/target", wait_until="load")
    assert redirector.hits == [], "the unapproved loopback origin received a request"
    assert loopback_guard.blocked == [
        {"url": f"{redirector.origin}/target", "type": "document", "reason": "origin"}
    ]


def test_ac9_exact_origin_rejects_a_prefix_spoof_before_egress(
    open_page: Any,
    browser: Any,
    live_server: str,
    loopback_guard: LoopbackGuard,
    loopback_probe: tuple[ProbeServer, ProbeServer],
) -> None:
    """A userinfo URL that starts with the origin string must not reach the other origin."""
    from playwright.sync_api import Error as PlaywrightError

    redirector, _sink = loopback_probe
    spoof = f"{live_server}@{urlsplit(redirector.origin).netloc}/target"
    assert spoof.startswith(live_server)
    assert not is_exact_loopback(spoof, live_server)

    page = page_for(browser, open_page, "light", viewport=DESKTOP_VIEWPORT)
    loopback_guard.reset()
    with pytest.raises(PlaywrightError):
        page.goto(spoof, wait_until="load")
    assert redirector.hits == [], "the prefix-spoofed origin received a request"
    assert loopback_guard.blocked == [{"url": spoof, "type": "document", "reason": "origin"}]


def test_ac9_guard_refuses_a_redirect_to_a_second_origin_before_egress(
    browser: Any, loopback_probe: tuple[ProbeServer, ProbeServer]
) -> None:
    """An approved loopback redirect must never be forwarded to the second origin."""
    from playwright.sync_api import Error as PlaywrightError

    redirector, sink = loopback_probe
    context = browser.new_context()
    guard = LoopbackGuard(redirector.origin)
    guard.install(context)
    page = context.new_page()
    try:
        with pytest.raises(PlaywrightError):
            page.goto(f"{redirector.origin}/redirect", wait_until="load")
    finally:
        context.close()

    assert redirector.hits == ["/redirect"]
    assert sink.hits == [], "the redirect target received the forwarded request"
    assert guard.blocked == [
        {"url": f"{redirector.origin}/redirect", "type": "document", "reason": "redirect"}
    ]


def test_ac9_direct_identity_requests_refuse_redirects(
    open_page: Any,
    browser: Any,
    loopback_probe: tuple[ProbeServer, ProbeServer],
) -> None:
    """The direct identity body helper never follows a redirect to a second origin."""
    redirector, sink = loopback_probe
    page = page_for(browser, open_page, "light", viewport=DESKTOP_VIEWPORT)
    with pytest.raises(AssertionError):
        identity_body(page, f"{redirector.origin}/redirect")
    assert sink.hits == [], "the identity request followed the redirect"


def test_ac9_direct_asset_bytes_meet_the_budgets(
    open_page: Any, browser: Any, live_server: str
) -> None:
    """The identity-encoded bodies of the four manifest URLs meet the byte caps."""
    page = page_for(browser, open_page, "light", viewport=DESKTOP_VIEWPORT)
    sizes: dict[str, int] = {}
    for path in MANIFEST:
        body = identity_body(page, f"{live_server}{path}")
        sizes[path] = len(body)

    css = sizes[MANIFEST_CSS]
    fonts = sum(sizes[path] for path in MANIFEST_FONTS)
    print(
        "AC9 direct bodies "
        + json.dumps(
            {"css": css, "fonts": fonts, "per_font": {p: sizes[p] for p in MANIFEST_FONTS}},
            sort_keys=True,
        )
    )
    assert css <= CSS_BUDGET, f"CSS is {css} bytes, cap is {CSS_BUDGET}"
    assert fonts <= FONT_BUDGET, f"fonts are {fonts} bytes, cap is {FONT_BUDGET}"
