"""Production-image assertions for the spec 004 overview toolchain (AC15).

These tests run only inside the built image, where `immunogenicity-explorer` is
installed as a wheel (spec 003's test gate placement:
`pytest tests/frontend/ -m image`). They inspect the *installed* distribution,
not the source tree: the wheel must ship the Vite manifest, the stable entry and
every reachable chunk under `ida/static/overview/`, and the existing `/assets`
mount must serve exactly those bytes same-origin with the expected media types
and no HTML fallback.

The decoded byte total is recorded here from the installed artifact. The
owner-approved 350 KiB cap is reported in the implementation handoff; exceeding
it stops progression to the next frontend slice rather than raising the cap or
dropping required modules.
"""

from __future__ import annotations

import hashlib
import json
import re
from importlib import metadata
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import ida
from ida.app import app
from ida.overview import (
    OVERVIEW_ENTRY_KEY,
    OVERVIEW_JS_BUDGET,
    overview_bundle,
    overview_static_dir,
)

pytestmark = pytest.mark.image

DISTRIBUTION = "immunogenicity-explorer"

CONTEXT_NOTICE = (
    "ADA rates of different therapeutics are not comparable without their clinical context."
)
DOI_URL = "https://doi.org/10.3389/fimmu.2026.1816949"

#: The stable same-origin entry of the built overview bundle.
OVERVIEW_ENTRY_URL = "/assets/overview/main.js"

client = TestClient(app, follow_redirects=False)


def installed_static_dir() -> Path:
    """Return `ida/static/` of the installed distribution, never a checkout."""
    distribution = metadata.distribution(DISTRIBUTION)
    return Path(str(distribution.locate_file("ida/static"))).resolve()


def fetch(path: str):
    """Fetch one asset with identity encoding and assert the body is unencoded."""
    response = client.get(path, headers={"accept-encoding": "identity"})

    encoding = response.headers.get("content-encoding")
    assert encoding is None or encoding.strip().lower() == "identity", (
        f"{path} was served with content-encoding {encoding!r}, not identity"
    )
    return response


def test_the_imported_package_is_the_installed_distribution() -> None:
    """`ida` resolves into the installed distribution, not a shadowing `src/` tree."""
    distribution = metadata.distribution(DISTRIBUTION)
    installed_init = Path(str(distribution.locate_file("ida/__init__.py"))).resolve()
    imported = Path(ida.__file__).resolve()

    assert imported == installed_init, (
        f"the imported package ({imported}) is not the installed distribution "
        f"({installed_init}); a checkout is shadowing the wheel"
    )
    assert overview_static_dir().resolve() == installed_static_dir() / "overview"


def test_the_installed_wheel_records_the_overview_manifest_and_chunks() -> None:
    """AC15: the manifest, entry and every reachable chunk are package data."""
    bundle = overview_bundle()
    recorded = {str(path) for path in metadata.files(DISTRIBUTION) or ()}
    recorded_files = {entry["file"] for entry in bundle["chunks"]} | {
        "manifest.json",
        bundle["entry_file"],
    }

    for file in sorted(recorded_files):
        assert f"ida/static/overview/{file}" in recorded, (
            f"{file} is missing from the installed distribution record"
        )
        path = overview_static_dir() / file
        assert path.is_file(), f"{file} is missing from the installed package"
        assert path.stat().st_size > 0, f"{file} is empty in the installed package"


def test_the_manifest_resolves_a_single_stable_entry() -> None:
    """AC15: Python resolves the entry from the Vite manifest, not a chunk guess."""
    manifest = json.loads((overview_static_dir() / "manifest.json").read_text(encoding="utf-8"))
    bundle = overview_bundle()

    assert OVERVIEW_ENTRY_KEY in manifest
    assert manifest[OVERVIEW_ENTRY_KEY]["file"] == "main.js"
    assert bundle["entry"] == OVERVIEW_ENTRY_KEY
    assert bundle["entry_file"] == "main.js"
    assert bundle["entry_url"] == OVERVIEW_ENTRY_URL
    assert [entry["file"] for entry in bundle["chunks"] if not entry["lazy"]] == ["main.js"]
    assert bundle["decoded_js_bytes"] > 0
    assert bundle["budget_bytes"] == OVERVIEW_JS_BUDGET == 350 * 1024


def test_the_mount_serves_every_reachable_chunk_as_javascript() -> None:
    """AC15: the installed chunks are served same-origin with the right media type."""
    bundle = overview_bundle()

    assert bundle["chunks"], "the manifest resolved no reachable chunks"
    for entry in bundle["chunks"]:
        path = overview_static_dir() / entry["file"]
        response = fetch(entry["url"])
        body = response.content

        assert response.status_code == 200, f"{entry['file']} is not served"
        assert (
            response.headers["content-type"].split(";")[0].strip().lower() == "text/javascript"
        ), entry["file"]
        assert hashlib.sha256(body).hexdigest() == hashlib.sha256(path.read_bytes()).hexdigest()
        assert response.headers.get("location") is None


def test_the_overview_entry_is_served_nonempty_and_not_an_html_fallback() -> None:
    """AC15: the stable entry URL is a real script, never an HTML page."""
    response = fetch(OVERVIEW_ENTRY_URL)
    body = response.content

    assert response.status_code == 200
    assert body
    assert b"<!doctype html" not in body.lower()
    assert b"<html" not in body.lower()


def test_a_missing_overview_asset_stays_a_json_404() -> None:
    """AC15: the mount never answers a missing overview asset with HTML or a redirect."""
    response = client.get("/assets/overview/does-not-exist.js")

    assert response.status_code == 404
    assert response.headers["content-type"].split(";")[0].strip().lower() == "application/json"
    assert response.json() == {"detail": "Not Found"}
    assert "location" not in response.headers


def test_the_overview_page_loads_only_the_local_entry() -> None:
    """AC15: `/overview` references the local JS entry and keeps the no-JS notice."""
    response = client.get("/overview")

    assert response.status_code == 200
    html = response.text
    scripts = re.findall(r"<script[^>]*>", html.lower())

    assert len(scripts) == 1
    assert f'src="{OVERVIEW_ENTRY_URL}"' in scripts[0]
    assert 'type="module"' in scripts[0]
    assert "<noscript>" in html.lower()
    assert "no-script-notice" in html
    assert "cohort-table-link" in html
    assert "dataset-download-link" in html
    assert "Mockup check" not in html
    assert "auditMockup" not in html
    assert CONTEXT_NOTICE in html
    assert f'href="{DOI_URL}"' in html

    references = re.findall(r'(?:src|href)="([^"]+)"', html)
    external = [url for url in references if url.startswith(("http://", "https://"))]
    assert external == [
        "https://codeload.github.com/Immunogenicity-Database-Collaborative/"
        "IDC-DB/zip/f5a381206c37585b1fd2f120d9b188c86360534a",
        DOI_URL,
    ]


def test_the_cohort_page_does_not_load_the_dashboard_script() -> None:
    """AC15: no overview script or asset is attached to `/`."""
    from ida.app import get_cohorts
    from ida.models import Cohort

    def _controlled() -> list[Cohort]:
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

    app.dependency_overrides[get_cohorts] = _controlled
    try:
        response = client.get("/")
    finally:
        app.dependency_overrides.pop(get_cohorts, None)

    assert response.status_code == 200
    html = response.text
    assert "<script" not in html.lower()
    assert "/assets/overview/" not in html
    assert "Mockup check" not in html
    assert "auditMockup" not in html


def test_the_production_artifact_records_its_decoded_bytes() -> None:
    """AC15: report the installed decoded JavaScript total and chunk inventory."""
    bundle = overview_bundle()
    inventory = [
        {
            "key": entry["key"],
            "file": entry["file"],
            "bytes": entry["bytes"],
            "lazy": entry["lazy"],
        }
        for entry in bundle["chunks"]
    ]
    total = sum(int(entry["bytes"]) for entry in inventory)

    print(
        "AC15 overview bundle "
        + json.dumps(
            {
                "entry": bundle["entry_file"],
                "decoded_js_bytes": total,
                "budget_bytes": OVERVIEW_JS_BUDGET,
                "chunks": inventory,
                "over_budget": total > OVERVIEW_JS_BUDGET,
            },
            sort_keys=True,
        )
    )
    assert total == bundle["decoded_js_bytes"]
    assert total > 0


REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND = REPO_ROOT / "frontend" / "overview"

#: Owner-approved direct pins of spec 004 revision 3.
PINS = {
    "svelte": "5.57.3",
    "echarts": "6.1.0",
    "vite": "8.3.8",
    "typescript": "6.0.3",
    "@sveltejs/vite-plugin-svelte": "7.3.1",
}


def test_the_package_configuration_carries_the_exact_pins() -> None:
    """AC15: the frontend uses the exact owner-approved dependency pins."""
    package = json.loads((FRONTEND / "package.json").read_text(encoding="utf-8"))
    declared = {**package["dependencies"], **package["devDependencies"]}

    assert declared == PINS
    assert package["engines"] == {"node": "24.22.3", "npm": "11.19.1"}
    assert (FRONTEND / ".nvmrc").read_text(encoding="utf-8").strip() == "24.22.3"


def test_the_committed_lockfile_pins_the_same_exact_versions() -> None:
    """AC15: the committed package-lock.json resolves the exact pins."""
    lock = json.loads((FRONTEND / "package-lock.json").read_text(encoding="utf-8"))
    root = lock["packages"][""]

    assert {**root["dependencies"], **root["devDependencies"]} == PINS
    assert lock["lockfileVersion"] == 3
    for name, version in PINS.items():
        assert lock["packages"][f"node_modules/{name}"]["version"] == version


def test_the_image_build_installs_the_lockfile_with_a_pinned_node() -> None:
    """AC15: the image uses `npm ci` from the pinned Node/npm builder stage."""
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert "FROM node:24.22.3-bookworm-slim@sha256:" in dockerfile
    assert "RUN npm ci" in dockerfile
    assert "npm install" not in dockerfile
    assert "24.22.3" in dockerfile and "11.19.1" in dockerfile
    assert "COPY --from=overview-build /build/dist ./src/ida/static/overview" in dockerfile


def test_measurement_reaches_lazy_dynamic_chunks(tmp_path: Path) -> None:
    """AC15: the manifest walk counts lazy dynamic chunks, not only the entry."""
    (tmp_path / "chunks").mkdir()
    (tmp_path / "main.js").write_bytes(b"entry")
    (tmp_path / "chunks" / "lazy.js").write_bytes(b"lazy chunk")
    manifest = {
        OVERVIEW_ENTRY_KEY: {
            "file": "main.js",
            "imports": [],
            "dynamicImports": ["lazy"],
        },
        "lazy": {
            "file": "chunks/lazy.js",
            "imports": [],
            "dynamicImports": [],
        },
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    bundle = overview_bundle(tmp_path)

    lazy_by_file = {entry["file"]: entry["lazy"] for entry in bundle["chunks"]}
    assert lazy_by_file == {"main.js": False, "chunks/lazy.js": True}
    assert bundle["decoded_js_bytes"] == len(b"entry") + len(b"lazy chunk")
    assert bundle["entry_url"] == "/assets/overview/main.js"
