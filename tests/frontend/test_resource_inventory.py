"""AC9 network inventory for spec 003.

For fresh Chromium contexts this suite records the browser's own request and
response events from before navigation through `load` and
`document.fonts.ready`. It counts distinct requested URLs separately for
documents, CSS, fonts and scripts and fails on any automatic CSS/font URL
outside the manifest, any script, any third-party request and any failed or
redirected CSS/font request.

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


def collect(page: Any, url: str) -> dict[str, Any]:
    """Navigate once and return every request, response and failure event."""
    requests: list[Any] = []
    responses: list[Any] = []
    failed: list[Any] = []
    page.on("request", lambda request: requests.append(request))
    page.on("response", lambda response: responses.append(response))
    page.on("requestfailed", lambda request: failed.append(request))
    goto(page, url)
    # Fonts load after `load`; without this wait a late font request would be
    # missing from the inventory.
    page.evaluate("() => document.fonts.ready.then(() => true)")
    return {"requests": requests, "responses": responses, "failed": failed}


def inventory(events: dict[str, Any]) -> dict[str, Any]:
    """Classify distinct request URLs by resource type."""
    by_type: dict[str, set[str]] = {}
    for request in events["requests"]:
        by_type.setdefault(request.resource_type, set()).add(request.url)
    response_by_url = {response.url: response for response in events["responses"]}
    return {
        "by_type": {kind: sorted(urls) for kind, urls in by_type.items()},
        "responses": response_by_url,
        "failed": [request.url for request in events["failed"]],
    }


def assert_offline_inventory(
    record: dict[str, Any], origin: str, state: str, document_status: int
) -> dict[str, Any]:
    """Assert only manifest assets are fetched, then return the compact report."""
    by_type = record["by_type"]
    responses = record["responses"]
    all_urls = {url for urls in by_type.values() for url in urls}

    assert record["failed"] == [], f"{state} had failed requests: {record['failed']}"
    external = sorted(url for url in all_urls if not url.startswith(origin))
    assert all(url.startswith(origin) for url in all_urls), (
        f"{state} made a third-party request: {external}"
    )
    assert "script" not in by_type, f"{state} requested a script: {by_type.get('script')}"
    assert by_type.get("document") == [f"{origin}{STATE_PATHS.get(state, '/')}"], (
        f"{state} document requests: {by_type.get('document')}"
    )

    css = set(by_type.get("stylesheet", []))
    fonts = set(by_type.get("font", []))
    assert css == {f"{origin}{MANIFEST_CSS}"}, f"{state} CSS requests: {css}"
    assert fonts <= {f"{origin}{path}" for path in MANIFEST_FONTS}, (
        f"{state} requested a font outside the manifest: {fonts}"
    )
    unexpected = set(by_type) - {"document", "stylesheet", "font"}
    assert unexpected == set(), f"{state} requested other resource types: {unexpected}"

    document = responses.get(f"{origin}{STATE_PATHS.get(state, '/')}")
    assert document is not None, f"{state} document response is missing"
    assert document.status == document_status, (
        f"{state} document status {document.status}, expected {document_status}"
    )
    for path in [MANIFEST_CSS, *MANIFEST_FONTS]:
        url = f"{origin}{path}"
        if url not in all_urls:
            continue
        response = responses.get(url)
        assert response is not None, f"{state} has no response for {path}"
        assert response.status == 200, f"{state} {path} returned {response.status}"
        assert response.request.redirected_from is None, f"{state} {path} was redirected"
        content_type = response.headers.get("content-type", "").split(";")[0].strip()
        assert content_type == ("text/css" if path == MANIFEST_CSS else "font/woff2"), (
            f"{state} {path} content-type {content_type!r}"
        )

    report = {
        "state": state,
        "counts": {kind: len(urls) for kind, urls in by_type.items()},
        "document": document.status,
        "stylesheets": sorted(css),
        "fonts": sorted(fonts),
    }
    print("AC9 inventory " + json.dumps(report, sort_keys=True))
    return report


@pytest.mark.parametrize("state", [*STATE_PATHS, "503"])
def test_ac9_fresh_context_requests_only_the_manifest(
    open_page: Any, browser: Any, live_server: str, state: str
) -> None:
    """A fresh browser context fetches the document, one stylesheet and fonts only."""
    if state == "503":
        page = unavailable_page(browser, open_page, "light", viewport=DESKTOP_VIEWPORT)
        document_status = 503
    else:
        page = page_for(browser, open_page, "light", viewport=DESKTOP_VIEWPORT)
        document_status = 200
    events = collect(page, f"{live_server}{STATE_PATHS.get(state, '/')}")
    wait_for_state(page)

    record = inventory(events)
    assert_offline_inventory(record, live_server, state, document_status)

    document = record["by_type"]["document"]
    assert document == [f"{live_server}{STATE_PATHS.get(state, '/')}"]
    assert record["by_type"]["stylesheet"] == [f"{live_server}{MANIFEST_CSS}"]


def test_ac9_the_three_manifest_faces_cover_the_states(
    open_page: Any, browser: Any, live_server: str
) -> None:
    """Across the states every manifest font face is requested, and no other is."""
    observed: set[str] = set()
    for state in ("default", "filtered", "empty-page-1", "503"):
        page = (
            unavailable_page(browser, open_page, "light", viewport=DESKTOP_VIEWPORT)
            if state == "503"
            else page_for(browser, open_page, "light", viewport=DESKTOP_VIEWPORT)
        )
        events = collect(page, f"{live_server}{STATE_PATHS.get(state, '/')}")
        wait_for_state(page)
        record = inventory(events)
        assert_offline_inventory(record, live_server, state, 503 if state == "503" else 200)
        observed.update(record["by_type"].get("font", []))
        page.context.close()

    assert observed == {f"{live_server}{path}" for path in MANIFEST_FONTS}, (
        f"font faces requested across the states: {sorted(observed)}"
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
