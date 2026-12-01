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
from importlib import metadata
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import ida
from ida.app import app

pytestmark = pytest.mark.image

DISTRIBUTION = "immunogenicity-explorer"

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
    """AC7: the mounted directory holds the manifest and notices only."""
    delivered = sorted(path.name for path in installed_static_dir().iterdir())

    assert delivered == sorted([*MANIFEST, *NOTICES])
    assert not any(name.endswith((".js", ".mjs")) for name in delivered)


def test_a_missing_asset_stays_a_json_404_in_the_image() -> None:
    """AC1/AC7: the mount never answers a missing asset with HTML or a redirect."""
    response = client.get("/assets/does-not-exist.css")

    assert response.status_code == 404
    assert response.headers["content-type"].split(";")[0].strip().lower() == "application/json"
    assert response.json() == {"detail": "Not Found"}
    assert "location" not in response.headers
