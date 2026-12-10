"""Static asset tests for spec 003 slice 1 (AC1; asset parts of AC7 and AC9).

The five files below are the served manifest: one stylesheet, three WOFF2 faces
and two OFL notices. They are checked in under `src/ida/static/`, mounted at
`/assets` and served as-is, without a manifest file and without a CDN.

`/assets` is a `StaticFiles` mount with the HTML directory fallback disabled, so
a missing file is a JSON 404 like any other unmatched GET URL, not an HTML page
and not a redirect (spec 001, page contract; spec 003, AC1).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.routing import Mount
from starlette.staticfiles import StaticFiles

from ida.app import app

#: Checked-in package directory the mount serves.
STATIC_DIR = Path(__file__).resolve().parent.parent / "src" / "ida" / "static"

#: Served file and the media type its response must carry.
MANIFEST: dict[str, str] = {
    "explorer.css": "text/css",
    "source-sans-3.woff2": "font/woff2",
    "source-sans-3-italic.woff2": "font/woff2",
    "jetbrains-mono-regular.woff2": "font/woff2",
}

#: Required OFL notice files, served only as package data.
NOTICES = ("OFL-Source-Sans-3.txt", "OFL-JetBrains-Mono.txt")

#: Budgets from the spec's asset manifest, measured with identity encoding.
CSS_BUDGET = 24_576
FONT_BUDGET = 409_600

#: No redirect: a redirect to an HTML fallback would hide a missing asset.
client = TestClient(app, follow_redirects=False)


def media_type(response) -> str:
    """Return the media type without parameters, lowercased."""
    return response.headers["content-type"].split(";")[0].strip().lower()


def fetch(path: str):
    """Fetch one asset body uncompressed, as the byte budgets require."""
    return client.get(path, headers={"accept-encoding": "identity"})


def test_ac1_missing_asset_is_a_json_404_without_redirect() -> None:
    """A missing file under `/assets/` is a JSON 404, never HTML or a redirect."""
    response = client.get("/assets/does-not-exist.css")

    assert response.status_code == 404
    assert media_type(response) == "application/json"
    assert response.json() == {"detail": "Not Found"}
    assert "location" not in response.headers
    assert "<html" not in response.text.lower()


def test_ac1_unmatched_url_is_a_json_404() -> None:
    """An otherwise unmatched GET URL keeps the 001 JSON 404 after the mount."""
    response = client.get("/no-such-page")

    assert response.status_code == 404
    assert media_type(response) == "application/json"
    assert response.json() == {"detail": "Not Found"}
    assert "location" not in response.headers


def test_ac1_nested_missing_asset_is_a_json_404() -> None:
    """A missing file in a nested asset path is a 404 too, not a directory index."""
    response = client.get("/assets/css/explorer.css")

    assert response.status_code == 404
    assert media_type(response) == "application/json"
    assert response.json() == {"detail": "Not Found"}


def assets_mount() -> StaticFiles:
    """Return the single `/assets` mount registered by the application."""
    mounts = [route for route in app.routes if getattr(route, "path", None) == "/assets"]

    assert len(mounts) == 1, "app.py must register exactly one /assets mount"
    assert isinstance(mounts[0], Mount)
    mounted = mounts[0].app
    assert isinstance(mounted, StaticFiles)
    return mounted


def test_assets_directory_has_no_html_index_fallback(tmp_path, monkeypatch) -> None:
    """The real mount keeps the HTML fallback off, so `/assets/` is a JSON 404."""
    mount = assets_mount()

    assert isinstance(mount, StaticFiles)
    assert mount.html is False, "the /assets mount must be built with html=False"

    # Give this very mount a directory that does contain an index: with the
    # HTML fallback on, `/assets/` would serve that page instead of a 404.
    (tmp_path / "index.html").write_text(
        "<!doctype html><html><body>asset index</body></html>", encoding="utf-8"
    )
    monkeypatch.setattr(mount, "directory", tmp_path)
    monkeypatch.setattr(mount, "all_directories", [str(tmp_path)])

    response = client.get("/assets/")

    assert response.status_code == 404
    assert media_type(response) == "application/json"
    assert response.json() == {"detail": "Not Found"}
    assert "location" not in response.headers
    assert b"asset index" not in response.content


def test_manifest_stylesheet_is_a_nonempty_css_response() -> None:
    """AC7: `/assets/explorer.css` is a nonempty 200 with `text/css`, not HTML."""
    response = fetch("/assets/explorer.css")

    assert response.status_code == 200
    assert media_type(response) == "text/css"
    assert len(response.content) > 0
    assert b"<html" not in response.content.lower()


@pytest.mark.parametrize("name", [name for name, kind in MANIFEST.items() if kind == "font/woff2"])
def test_manifest_font_is_a_nonempty_woff2_response(name: str) -> None:
    """AC7: each font URL is a nonempty 200 with `font/woff2` and a WOFF2 body."""
    response = fetch(f"/assets/{name}")

    assert response.status_code == 200
    assert media_type(response) == "font/woff2"
    assert len(response.content) > 0
    # WOFF2 files start with the `wOF2` signature; an HTML body would not.
    assert response.content[:4] == b"wOF2"


@pytest.mark.parametrize("name", sorted(MANIFEST))
def test_served_body_is_identical_to_the_packaged_file(name: str) -> None:
    """AC7: the identity response body is byte-identical to the checked-in file."""
    packaged = (STATIC_DIR / name).read_bytes()
    response = fetch(f"/assets/{name}")

    assert response.status_code == 200
    assert len(response.content) == len(packaged)
    assert hashlib.sha256(response.content).hexdigest() == hashlib.sha256(packaged).hexdigest()


def test_manifest_stays_within_the_css_budget() -> None:
    """AC9: the stylesheet body is at most 24 KiB (24,576 bytes), identity encoded."""
    body = fetch("/assets/explorer.css").content

    assert len(body) <= CSS_BUDGET


def test_manifest_font_bodies_stay_within_the_combined_budget() -> None:
    """AC9: the three WOFF2 bodies together are at most 400 KiB (409,600 bytes)."""
    total = sum(
        len(fetch(f"/assets/{name}").content) for name in MANIFEST if name.endswith(".woff2")
    )

    assert total <= FONT_BUDGET


def test_font_notices_are_packaged_and_carry_the_license_text() -> None:
    """AC7: both OFL notices ship next to the fonts, nonempty and with their text."""
    for notice in NOTICES:
        text = (STATIC_DIR / notice).read_text(encoding="utf-8")

        assert text.strip(), f"{notice} must not be empty"
        assert "SIL OPEN FONT LICENSE Version 1.1" in text

    assert "Adobe" in (STATIC_DIR / "OFL-Source-Sans-3.txt").read_text(encoding="utf-8")
    assert "JetBrains" in (STATIC_DIR / "OFL-JetBrains-Mono.txt").read_text(encoding="utf-8")


def test_stylesheet_declares_only_the_local_faces() -> None:
    """AC7: the stylesheet declares the three facets from same-origin URLs only."""
    css = fetch("/assets/explorer.css").text

    assert css.count("@font-face") == 3
    for name in (
        "source-sans-3.woff2",
        "source-sans-3-italic.woff2",
        "jetbrains-mono-regular.woff2",
    ):
        assert f'url("/assets/{name}")' in css
    assert 'font-family: "LedgerSans"' in css
    assert "http://" not in css
    assert "https://" not in css


def test_assets_deliver_no_script_and_no_mockup_diagnostic() -> None:
    """AC7: B ships no script and neither mockup diagnostic marker."""
    delivered = sorted(path.name for path in STATIC_DIR.iterdir() if path.is_file())
    directories = sorted(path.name for path in STATIC_DIR.iterdir() if path.is_dir())

    assert delivered == sorted([*MANIFEST, *NOTICES])
    # Spec 004 revision 4 adds exactly the built dashboard bundle directory and
    # spec 005 AC9 adds the distinct server-rendered E enhancement directory; no
    # other top-level entry and no top-level script is allowed.
    assert directories == ["overview", "therapeutics"]
    assert not any(name.endswith((".js", ".mjs", ".ts")) for name in delivered)

    css = fetch("/assets/explorer.css").text
    for marker in ("<script", "auditMockup", "#mockup-check", "Mockup check"):
        assert marker not in css
