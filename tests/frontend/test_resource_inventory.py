"""AC9 network inventory for spec 003.

For fresh Chromium contexts this suite records the browser's own request and
response events from before navigation through `load` and
`document.fonts.ready`. It runs every state in both colour schemes, counts
distinct requested URLs separately for documents, CSS, fonts and scripts and
records each URL with its resource type and response status. It fails on any
automatic CSS/font URL outside the manifest, any script, any third-party
request and any failed or redirected CSS/font request. External requests are
aborted at the browser boundary before any egress and recorded as failures.

The direct asset bodies are measured separately, with `Accept-Encoding:
identity`, because a browser request inventory reports URLs, not byte sizes.
The production-image byte budgets are also asserted inside the built image by
`test_installed_assets.py`.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from conftest import (
    DESKTOP_VIEWPORT,
    MANIFEST,
    MANIFEST_CSS,
    MANIFEST_FONTS,
    STATE_PATHS,
    goto,
    page_for,
    unavailable_page,
    wait_for_state,
)

pytestmark = pytest.mark.browser

CSS_BUDGET = 24_576
FONT_BUDGET = 409_600
SCHEMES = ("light", "dark")


def collect(page: Any, url: str, origin: str) -> dict[str, Any]:
    """Navigate once and return every request, response, failure and blocked URL.

    The context route guard rejects anything that is not the loopback origin
    before it can leave the browser, and records it so the test fails instead of
    silently passing on a third-party request.
    """
    requests: list[Any] = []
    responses: list[Any] = []
    failed: list[Any] = []
    blocked: list[dict[str, str]] = []

    def guard(route: Any) -> None:
        request = route.request
        if not request.url.startswith(origin):
            blocked.append({"url": request.url, "type": request.resource_type})
            route.abort()
            return
        route.continue_()

    page.context.route("**/*", guard)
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
        "blocked": blocked,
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
    external = sorted(url for url in all_urls if not url.startswith(origin))
    assert all(url.startswith(origin) for url in all_urls), (
        f"{label} made a third-party request: {external}"
    )
    assert "script" not in by_type, f"{label} requested a script: {by_type.get('script')}"
    assert by_type.get("document") == [f"{origin}{STATE_PATHS.get(state, '/')}"], (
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

    document = responses.get(f"{origin}{STATE_PATHS.get(state, '/')}")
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
    documented_state = f"{origin}{STATE_PATHS.get(state, '/')}"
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


@pytest.mark.parametrize("scheme", SCHEMES)
@pytest.mark.parametrize("state", [*STATE_PATHS, "503"])
def test_ac9_fresh_context_requests_only_the_manifest(
    open_page: Any, browser: Any, live_server: str, scheme: str, state: str
) -> None:
    """A fresh context in either scheme fetches the document, CSS and manifest fonts only."""
    if state == "503":
        page = unavailable_page(browser, open_page, scheme, viewport=DESKTOP_VIEWPORT)
        document_status = 503
    else:
        page = page_for(browser, open_page, scheme, viewport=DESKTOP_VIEWPORT)
        document_status = 200
    events = collect(page, f"{live_server}{STATE_PATHS.get(state, '/')}", live_server)
    wait_for_state(page)

    record = inventory(events)
    assert_offline_inventory(record, live_server, state, scheme, document_status)

    document = record["by_type"]["document"]
    assert document == [f"{live_server}{STATE_PATHS.get(state, '/')}"]
    assert record["by_type"]["stylesheet"] == [f"{live_server}{MANIFEST_CSS}"]


@pytest.mark.parametrize("scheme", SCHEMES)
def test_ac9_the_three_manifest_faces_cover_the_states(
    open_page: Any, browser: Any, live_server: str, scheme: str
) -> None:
    """Across the states every manifest font face is requested, and no other is."""
    observed: set[str] = set()
    for state in ("default", "filtered", "empty-page-1", "503"):
        page = (
            unavailable_page(browser, open_page, scheme, viewport=DESKTOP_VIEWPORT)
            if state == "503"
            else page_for(browser, open_page, scheme, viewport=DESKTOP_VIEWPORT)
        )
        events = collect(page, f"{live_server}{STATE_PATHS.get(state, '/')}", live_server)
        wait_for_state(page)
        record = inventory(events)
        assert_offline_inventory(record, live_server, state, scheme, 503 if state == "503" else 200)
        observed.update(record["by_type"].get("font", []))
        page.context.close()

    assert observed == {f"{live_server}{path}" for path in MANIFEST_FONTS}, (
        f"{scheme} font faces requested across the states: {sorted(observed)}"
    )


def test_ac9_direct_asset_bytes_meet_the_budgets(
    open_page: Any, browser: Any, live_server: str
) -> None:
    """The identity-encoded bodies of the four manifest URLs meet the byte caps."""
    page = page_for(browser, open_page, "light", viewport=DESKTOP_VIEWPORT)
    sizes: dict[str, int] = {}
    for path in MANIFEST:
        response = page.request.get(f"{live_server}{path}", headers={"accept-encoding": "identity"})
        assert response.status == 200
        assert response.headers.get("content-encoding") in (None, "identity")
        body = response.body()
        assert body, f"{path} is empty"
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
