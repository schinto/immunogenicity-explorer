"""Production-image assertions for spec 003 slice 1 (AC7, asset parts of AC9).

These tests run only inside the built image, where `immunogenicity-explorer` is
installed as a wheel (spec 003, test gate placement: `pytest tests/frontend/ -m
image`). They inspect the *installed* distribution, not the source tree: the
wheel must ship `ida/static/` as package data, and the application must serve
exactly those bytes from the single `/assets` mount.

The offline gate (`UV_OFFLINE=1 ./check.sh`) never collects this directory.
"""

from __future__ import annotations

import hashlib
import re
from importlib import metadata
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import ida
from ida.app import DataUnavailableError, app, get_cohorts
from ida.models import Cohort

pytestmark = pytest.mark.image

DISTRIBUTION = "immunogenicity-explorer"

CONTEXT_NOTICE = (
    "ADA rates of different therapeutics are not comparable without their clinical context."
)
DOI_URL = "https://doi.org/10.3389/fimmu.2026.1816949"

#: Served file and the media type its response must carry.
MANIFEST: dict[str, str] = {
    "explorer.css": "text/css",
    "source-sans-3.woff2": "font/woff2",
    "source-sans-3-italic.woff2": "font/woff2",
    "jetbrains-mono-regular.woff2": "font/woff2",
}

#: Notices required next to the fonts; never served by the mount.
NOTICES = ("OFL-Source-Sans-3.txt", "OFL-JetBrains-Mono.txt")

CSS_BUDGET = 24_576
FONT_BUDGET = 409_600

client = TestClient(app, follow_redirects=False)


def installed_init() -> Path:
    """Return `ida/__init__.py` as the distribution record places it."""
    distribution = metadata.distribution(DISTRIBUTION)
    return Path(str(distribution.locate_file("ida/__init__.py"))).resolve()


def installed_static_dir() -> Path:
    """Return `ida/static/` of the installed distribution, never a checkout."""
    return installed_init().parent / "static"


def fetch(path: str):
    """Fetch one asset with identity encoding and assert the body is unencoded."""
    response = client.get(path, headers={"accept-encoding": "identity"})

    # A gzip/br body would hide the real asset size and change the bytes; the
    # budgets of AC9 are measured on the unencoded response body only.
    encoding = response.headers.get("content-encoding")
    assert encoding is None or encoding.strip().lower() == "identity", (
        f"{path} was served with content-encoding {encoding!r}, not identity"
    )
    return response


def test_the_imported_package_is_the_installed_distribution() -> None:
    """`ida` resolves into the installed distribution, not a shadowing `src/` tree."""
    recorded = {str(path) for path in metadata.files(DISTRIBUTION) or []}

    for name in [*MANIFEST, *NOTICES]:
        assert f"ida/static/{name}" in recorded, f"{name} is missing from the installed wheel"

    imported = Path(ida.__file__).resolve()
    assert imported == installed_init(), (
        f"the imported package ({imported}) is not the installed distribution "
        f"({installed_init()}); a checkout is shadowing the wheel"
    )
    assert installed_static_dir().is_dir(), "the installed distribution has no ida/static/"
    assert Path(imported).parent / "static" == installed_static_dir()


@pytest.mark.parametrize("name", [*MANIFEST, *NOTICES])
def test_every_required_asset_is_present_and_nonempty_in_the_image(name: str) -> None:
    """AC7: each required file is a regular, nonempty file inside the installed package."""
    path = installed_static_dir() / name

    assert path.is_file(), f"{name} is missing from the installed package"
    assert path.stat().st_size > 0, f"{name} is empty in the installed package"


@pytest.mark.parametrize("name", sorted(MANIFEST))
def test_the_mount_serves_the_installed_bytes(name: str) -> None:
    """AC7: served bodies are byte-identical to the installed files, with the right type."""
    installed = (installed_static_dir() / name).read_bytes()
    response = fetch(f"/assets/{name}")

    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0].strip().lower() == MANIFEST[name]
    assert hashlib.sha256(response.content).hexdigest() == hashlib.sha256(installed).hexdigest()


def test_the_installed_bodies_stay_within_the_budgets() -> None:
    """AC9: the identity-encoded HTTP bodies of the production image meet the caps."""
    bodies = {name: fetch(f"/assets/{name}") for name in MANIFEST}
    css = len(bodies["explorer.css"].content)
    fonts = sum(len(bodies[name].content) for name in MANIFEST if name.endswith(".woff2"))

    assert css <= CSS_BUDGET
    assert fonts <= FONT_BUDGET


def test_both_notices_ship_inside_the_installed_package() -> None:
    """AC7: the OFL notices are package data of the installed image."""
    for notice in NOTICES:
        text = (installed_static_dir() / notice).read_text(encoding="utf-8")

        assert "SIL OPEN FONT LICENSE Version 1.1" in text


def test_the_image_serves_no_script_and_no_mockup_diagnostic() -> None:
    """AC7: the B mount holds the manifest and notices only, plus the C subdir.

    Spec 004 installs its built dashboard under `static/overview/` and spec 005
    installs the E enhancement under `static/therapeutics/`. B's own files stay
    exactly the four manifest entries and two notices at the top level, with no
    B script; those built subdirectories are owned by their installed-asset
    suites.
    """
    entries = sorted(installed_static_dir().iterdir())
    delivered = sorted(path.name for path in entries if not path.is_dir())
    subdirectories = sorted(path.name for path in entries if path.is_dir())

    assert delivered == sorted([*MANIFEST, *NOTICES])
    assert subdirectories == ["overview", "therapeutics"]
    assert not any(name.endswith((".js", ".mjs")) for name in delivered)


def test_a_missing_asset_stays_a_json_404_in_the_image() -> None:
    """AC1/AC7: the mount never answers a missing asset with HTML or a redirect."""
    response = client.get("/assets/does-not-exist.css")

    assert response.status_code == 404
    assert response.headers["content-type"].split(";")[0].strip().lower() == "application/json"
    assert response.json() == {"detail": "Not Found"}
    assert "location" not in response.headers


def _unavailable() -> list[object]:
    """Raise the application's own data-unavailable error for the 503 page."""
    raise DataUnavailableError("The cohort data is not available.")


def _controlled() -> list[Cohort]:
    """Return one deterministic cohort so the root page does not need the dataset."""
    return [
        Cohort(
            row_id="CI_001",
            trial_id="CI0001",
            inn_name="Controlled substance",
            indication_category="Controlled category",
            route="Subcutaneous",
            n_analyzed=120,
            n_ada_positive=12,
            ada_frequency_percent=10.0,
        )
    ]


def fetch_html(path: str, dependency: Any = _controlled) -> Any:
    """Render an HTML page in the image with a controlled dependency."""
    app.dependency_overrides[get_cohorts] = dependency
    try:
        return client.get(path)
    finally:
        app.dependency_overrides.pop(get_cohorts, None)


def assert_page_delivers_no_script_or_diagnostic(html: str) -> None:
    """AC7: no script, theme control or mockup diagnostic in a delivered page."""
    assert "<script" not in html.lower()
    assert "Mockup check" not in html
    assert "auditMockup" not in html
    assert not re.search(r"""name=["']theme""", html, re.IGNORECASE)
    assert not re.search(r"""id=["']theme""", html, re.IGNORECASE)


def test_the_root_page_uses_only_local_assets_and_keeps_attribution() -> None:
    """AC7: the served root HTML references the local stylesheet and no script."""
    response = fetch_html("/")

    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0].strip().lower() == "text/html"
    html = response.text
    assert len(re.findall(r"""<meta name="viewport" """, html)) == 1
    assert 'content="width=device-width, initial-scale=1"' in html
    assert '<link rel="stylesheet" href="/assets/explorer.css">' in html
    assert_page_delivers_no_script_or_diagnostic(html)
    assert CONTEXT_NOTICE in html
    assert "Source: Immunogenicity Database Collaborative" in html
    assert "License: CC BY 4.0" in html
    assert f'href="{DOI_URL}"' in html

    references = re.findall(r'(?:src|href)="([^"]+)"', html)
    external = [url for url in references if url.startswith(("http://", "https://"))]
    # The only external reference is the user-activated DOI link.
    assert external == [DOI_URL]
    assert all(url.startswith(("/", "#")) for url in references if url not in external)


def test_the_html_503_page_keeps_notice_and_attribution_without_reset() -> None:
    """AC1/AC7: the installed 503 page is the shell, notice and attribution only."""
    response = fetch_html("/", _unavailable)

    assert response.status_code == 503
    html = response.text
    assert 'id="unavailable"' in html
    assert CONTEXT_NOTICE in html
    assert f'href="{DOI_URL}"' in html
    assert 'id="reset-filters"' not in html
    assert_page_delivers_no_script_or_diagnostic(html)


@pytest.mark.parametrize("path", list(MANIFEST))
def test_each_manifest_url_is_a_nonempty_asset_not_an_html_fallback(path: str) -> None:
    """AC7: the four manifest URLs serve their own bytes, never an HTML page."""
    response = fetch(f"/assets/{path}")
    body = response.content

    assert response.status_code == 200
    assert body
    assert b"<!doctype html" not in body.lower()
    assert b"<html" not in body.lower()
