"""Production-image assertions for the spec 005 E enhancement packaging (AC9).

These tests run only inside the built image (`pytest tests/frontend/ -m image`).
They inspect the *installed* distribution, not the source tree: the wheel must
carry the distinct Vite manifest, the manifest-selected entry and every
reachable chunk under `ida/static/therapeutics/`, and the existing `/assets`
mount must serve exactly those bytes same-origin with the expected media types
and no HTML fallback.

The E detail page stays server-rendered and keeps its native fallback. Slice 5
ships packaging only: the enhanced entry marks the page as enhanced; linked
focus, details, history and recovery remain Slice 6. The installed JavaScript
reachable from the E entry, including shared and lazy chunks counted once per
URL, must stay within the owner-approved 350 KiB decoded cap; page CSS including
the shared shell must stay within 48 KiB. Browser CI serves the committed
checkout copy of this build, while image CI rebuilds it from source with the
pinned Node toolchain; both are verified explicitly here.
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
from ida.therapeutics import (
    THERAPEUTICS_ASSET_MOUNT,
    THERAPEUTICS_CSS_CAP_BYTES,
    THERAPEUTICS_ENTRY_KEY,
    THERAPEUTICS_JS_CAP_BYTES,
    THERAPEUTICS_MANIFEST_FILE,
    THERAPEUTICS_METRICS_FILE,
    THERAPEUTICS_MODULES_FILE,
    TherapeuticsBundleError,
    therapeutics_bundle,
    therapeutics_entry_url,
    therapeutics_metrics,
    therapeutics_modules,
    therapeutics_static_directory,
    verify_therapeutics_bundle,
)

pytestmark = pytest.mark.image

DISTRIBUTION = "immunogenicity-explorer"
CHECKOUT = Path(__file__).resolve().parents[2]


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


client = TestClient(app, follow_redirects=False)


def test_the_imported_package_is_the_installed_distribution() -> None:
    """`ida` resolves into the installed distribution, not a shadowing `src/` tree."""
    distribution = metadata.distribution(DISTRIBUTION)
    installed_init = Path(str(distribution.locate_file("ida/__init__.py"))).resolve()
    package_dir = Path(ida.__file__).resolve().parent

    assert package_dir == installed_init.parent, (package_dir, installed_init)
    assert package_dir != (CHECKOUT / "src" / "ida").resolve()
    assert therapeutics_static_directory() == package_dir / "static" / "therapeutics"


def test_the_installed_wheel_records_the_entry_manifest_and_metrics() -> None:
    """AC9: the manifest, entry, module inventory and metrics are package data."""
    bundle = therapeutics_bundle()
    recorded = {str(path) for path in metadata.files(DISTRIBUTION) or ()}
    files = {
        THERAPEUTICS_MANIFEST_FILE,
        THERAPEUTICS_METRICS_FILE,
        THERAPEUTICS_MODULES_FILE,
        bundle["entry_file"],
        *(item["file"] for item in bundle["js"]),
        *(item["file"] for item in bundle["css"]),
    }

    for file in sorted(files):
        assert f"ida/static/therapeutics/{file}" in recorded, file
        path = installed_static_dir() / "therapeutics" / file
        assert path.is_file(), file
        assert path.stat().st_size > 0, file


def test_the_manifest_resolves_the_served_entry_and_the_frozen_caps() -> None:
    """AC9: Python resolves the entry from the Vite manifest, not a chunk guess."""
    manifest = json.loads(
        (therapeutics_static_directory() / THERAPEUTICS_MANIFEST_FILE).read_text(encoding="utf-8")
    )
    bundle = therapeutics_bundle()

    assert THERAPEUTICS_ENTRY_KEY in manifest
    assert bundle["entry"] == THERAPEUTICS_ENTRY_KEY
    assert bundle["entry_file"] == manifest[THERAPEUTICS_ENTRY_KEY]["file"]
    assert bundle["entry_url"] == f"{THERAPEUTICS_ASSET_MOUNT}/{bundle['entry_file']}"
    assert bundle["entry_url"] == "/assets/therapeutics/entry.js"
    assert therapeutics_entry_url() == bundle["entry_url"]
    assert bundle["decoded_js_bytes"] > 0
    assert THERAPEUTICS_JS_CAP_BYTES == 350 * 1024
    assert THERAPEUTICS_CSS_CAP_BYTES == 48 * 1024


def test_the_mount_serves_every_reachable_chunk_as_javascript() -> None:
    """AC9: installed chunks are served same-origin with the right media type."""
    bundle = therapeutics_bundle()

    assert bundle["js"], "the manifest resolved no reachable JavaScript"
    assert len({item["url"] for item in bundle["js"]}) == len(bundle["js"])
    for item in bundle["js"]:
        path = therapeutics_static_directory() / item["file"]
        response = fetch(item["url"])
        body = response.content

        assert response.status_code == 200, item["file"]
        assert (
            response.headers["content-type"].split(";")[0].strip().lower() == "text/javascript"
        ), item["file"]
        assert body == path.read_bytes()
        assert hashlib.sha256(body).hexdigest() == hashlib.sha256(path.read_bytes()).hexdigest()
        assert response.headers.get("location") is None


def test_the_entry_is_served_nonempty_and_not_an_html_fallback() -> None:
    """AC9: the manifest entry URL is a real script, never an HTML page."""
    response = fetch(therapeutics_bundle()["entry_url"])
    body = response.content

    assert response.status_code == 200
    assert body
    assert b"<!doctype html" not in body.lower()
    assert b"<html" not in body.lower()


def test_a_missing_therapeutics_asset_stays_a_json_404() -> None:
    """AC9: the mount never answers a missing E asset with HTML or a redirect."""
    response = client.get("/assets/therapeutics/does-not-exist.js")

    assert response.status_code == 404
    assert response.headers["content-type"].split(";")[0].strip().lower() == "application/json"
    assert response.json() == {"detail": "Not Found"}
    assert "location" not in response.headers


def test_the_installed_detail_template_references_only_the_manifest_entry() -> None:
    """AC9: the shipped detail shell carries exactly one external module script."""
    entry_url = therapeutics_bundle()["entry_url"]
    template = (
        Path(ida.__file__).resolve().parent / "templates" / "therapeutics_detail.html"
    ).read_text(encoding="utf-8")
    scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", template, flags=re.IGNORECASE | re.S)

    assert len(scripts) == 1, scripts
    attributes, body = scripts[0]
    assert attributes.strip() == f'type="module" src="{entry_url}"'
    assert body.strip() == ""
    assert template.lower().count("<script") == 1


def test_recovery_pages_keep_the_native_shell_without_the_enhanced_entry() -> None:
    """AC9: the unavailable-data recovery shell never loads the E entry."""
    # The autouse test fixture deliberately serves no dataset, so every detail
    # request takes the real 503 recovery path rather than reading a checkout.
    for path in ("/therapeutics/unknown-molecule", "/therapeutics/adalimumab"):
        response = client.get(path)
        assert response.status_code == 503, path
        html = response.text
        assert "<script" not in html.lower(), path
        assert THERAPEUTICS_ASSET_MOUNT not in html, path


def test_no_other_page_references_the_therapeutics_asset_mount() -> None:
    """AC9: E assets never load on Cohorts, Overview, Methods or the directory."""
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
        responses = {
            "/": client.get("/"),
            "/overview": client.get("/overview"),
            "/therapeutics": client.get("/therapeutics"),
            "/about/methods": client.get("/about/methods"),
        }
    finally:
        app.dependency_overrides.pop(get_cohorts, None)

    for path, response in responses.items():
        assert response.status_code in {200, 503}, path
        assert THERAPEUTICS_ASSET_MOUNT not in response.text, path


def test_the_installed_metrics_describe_exactly_the_installed_files() -> None:
    """AC9: the shipped metrics hash and size every installed reachable file."""
    bundle = therapeutics_bundle()
    metrics = therapeutics_metrics()

    assert (therapeutics_static_directory() / THERAPEUTICS_METRICS_FILE).is_file()
    # Image CI rebuilds with the pinned Node, so the metrics must be its own.
    assert metrics["node"] == "v24.22.3"
    assert metrics["zlib"]
    assert metrics["entry_file"] == bundle["entry_file"]

    by_file = {item["file"]: item for item in metrics["files"]}
    installed_js = {item["file"] for item in bundle["js"]}
    assert set(by_file) == installed_js
    assert len(by_file) == len(metrics["files"])

    for file, record in by_file.items():
        data = (therapeutics_static_directory() / file).read_bytes()
        assert record["bytes"] == len(data)
        assert record["sha256"] == hashlib.sha256(data).hexdigest()
        assert record["gzipBytes"] > 0
        assert record["url"] == f"{THERAPEUTICS_ASSET_MOUNT}/{file}"

    assert metrics["decodedJsBytes"] == sum(item["bytes"] for item in metrics["files"])
    assert metrics["decodedJsBytes"] == bundle["decoded_js_bytes"]


def test_the_installed_bundle_stays_within_the_owner_approved_caps() -> None:
    """AC9: unique decoded JS <= 350 KiB and page CSS <= 48 KiB including shell."""
    bundle = verify_therapeutics_bundle()
    metrics = therapeutics_metrics()
    shared = fetch("/assets/explorer.css")

    assert shared.status_code == 200
    assert shared.headers["content-type"].split(";")[0].strip().lower() == "text/css"
    page_css = bundle["decoded_css_bytes"] + len(shared.content)
    unique_js = {item["url"]: item["bytes"] for item in bundle["js"]}

    assert metrics["caps"] == {
        "decodedJsBytes": 350 * 1024,
        "decodedCssBytes": 48 * 1024,
    }
    assert len(unique_js) == len(bundle["js"])
    assert sum(unique_js.values()) == bundle["decoded_js_bytes"]
    assert bundle["decoded_js_bytes"] <= THERAPEUTICS_JS_CAP_BYTES, (
        f"installed decoded JavaScript is {bundle['decoded_js_bytes']} bytes, "
        f"cap is {THERAPEUTICS_JS_CAP_BYTES}"
    )
    assert page_css <= THERAPEUTICS_CSS_CAP_BYTES, (
        f"page CSS including the shared shell is {page_css} bytes, "
        f"cap is {THERAPEUTICS_CSS_CAP_BYTES}"
    )


def test_the_module_inventory_keeps_the_required_modules_and_no_chart_library() -> None:
    """AC9: the entry keeps its required modules and pulls in no ECharts at this cap."""
    modules = therapeutics_modules()
    ids = [str(value) for value in modules["modules"]]

    for required in modules["requiredModules"]:
        assert any(item == required or item.endswith(f"/{required}") for item in ids), required
    assert "src/therapeutics/main.ts" in modules["requiredModules"]
    assert "src/therapeutics/enhancement.ts" in modules["requiredModules"]
    assert "echarts/" in modules["forbiddenPrefixes"]
    assert not [item for item in ids if item.startswith(("echarts/", "zrender/"))]


def _fixture_bundle(tmp_path: Path, *, manifest: dict, files: dict[str, bytes]) -> Path:
    for name, data in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    (tmp_path / THERAPEUTICS_MANIFEST_FILE).write_text(json.dumps(manifest), encoding="utf-8")
    return tmp_path


def test_measurement_reaches_lazy_dynamic_chunks_and_counts_each_url_once(
    tmp_path: Path,
) -> None:
    """AC9: the inventory follows dynamic imports and never double counts."""
    manifest = {
        THERAPEUTICS_ENTRY_KEY: {
            "file": "entry.js",
            "imports": ["src/therapeutics/shared.ts"],
            "dynamicImports": ["src/therapeutics/lazy.ts"],
            "css": ["assets/entry.css"],
        },
        "src/therapeutics/shared.ts": {"file": "chunks/shared.js", "imports": []},
        "src/therapeutics/lazy.ts": {"file": "chunks/lazy.js", "imports": []},
    }
    root = _fixture_bundle(
        tmp_path,
        manifest=manifest,
        files={
            "entry.js": b"entry",
            "chunks/shared.js": b"shared",
            "chunks/lazy.js": b"lazy",
            "assets/entry.css": b"css",
        },
    )
    bundle = therapeutics_bundle(root)

    assert {item["file"] for item in bundle["js"]} == {
        "entry.js",
        "chunks/shared.js",
        "chunks/lazy.js",
    }
    assert {item["file"]: item["lazy"] for item in bundle["js"]} == {
        "entry.js": False,
        "chunks/shared.js": False,
        "chunks/lazy.js": True,
    }
    assert bundle["decoded_js_bytes"] == len(b"entry") + len(b"shared") + len(b"lazy")
    assert [item["file"] for item in bundle["css"]] == ["assets/entry.css"]


def test_a_chunk_reached_eagerly_and_lazily_stays_eager(tmp_path: Path) -> None:
    """AC9: a shared chunk is counted once and stops being classified lazy."""
    manifest = {
        THERAPEUTICS_ENTRY_KEY: {
            "file": "entry.js",
            "imports": ["src/therapeutics/shared.ts"],
            "dynamicImports": ["src/therapeutics/lazy.ts"],
        },
        "src/therapeutics/shared.ts": {"file": "chunks/shared.js", "imports": []},
        "src/therapeutics/lazy.ts": {
            "file": "chunks/lazy.js",
            "imports": ["src/therapeutics/shared.ts"],
        },
    }
    root = _fixture_bundle(
        tmp_path,
        manifest=manifest,
        files={
            "entry.js": b"entry",
            "chunks/shared.js": b"shared",
            "chunks/lazy.js": b"lazy",
        },
    )
    bundle = therapeutics_bundle(root)
    shared = next(item for item in bundle["js"] if item["file"] == "chunks/shared.js")

    assert shared["lazy"] is False
    assert bundle["decoded_js_bytes"] == len(b"entry") + len(b"shared") + len(b"lazy")


def test_verification_rejects_metrics_that_disagree_with_the_manifest(tmp_path: Path) -> None:
    """AC9: a metrics/manifest mismatch fails closed instead of shipping."""
    manifest = {THERAPEUTICS_ENTRY_KEY: {"file": "entry.js", "imports": []}}
    files = {
        "entry.js": b"entry",
        THERAPEUTICS_MODULES_FILE: json.dumps(
            {
                "modules": ["src/therapeutics/main.ts"],
                "requiredModules": ["src/therapeutics/main.ts"],
                "forbiddenPrefixes": ["echarts/"],
            }
        ).encode(),
        THERAPEUTICS_METRICS_FILE: json.dumps(
            {
                "entry_file": "entry.js",
                "entry_url": "/assets/therapeutics/entry.js",
                "files": [
                    {
                        "file": "entry.js",
                        "url": "/assets/therapeutics/entry.js",
                        "bytes": 5,
                    }
                ],
                "css": [],
                "decodedJsBytes": 5,
                "decodedCssBytes": 0,
                "caps": {"decodedJsBytes": 350 * 1024, "decodedCssBytes": 48 * 1024},
                "modules": ["src/therapeutics/main.ts"],
                "requiredModules": ["src/therapeutics/main.ts"],
            }
        ).encode(),
    }
    root = _fixture_bundle(tmp_path, manifest=manifest, files=files)

    assert verify_therapeutics_bundle(root)["decoded_js_bytes"] == 5

    (root / "entry.js").write_bytes(b"tampered-entry")
    with pytest.raises(TherapeuticsBundleError, match="bytes mismatch|bytes disagree"):
        verify_therapeutics_bundle(root)


def test_the_browser_checkout_copy_and_the_image_rebuild_agree() -> None:
    """AC9: browser CI serves the committed build; image CI rebuilds it."""
    checkout_manifest = json.loads(
        (
            CHECKOUT / "src" / "ida" / "static" / "therapeutics" / THERAPEUTICS_MANIFEST_FILE
        ).read_text(encoding="utf-8")
    )
    image_manifest = json.loads(
        (therapeutics_static_directory() / THERAPEUTICS_MANIFEST_FILE).read_text(encoding="utf-8")
    )

    assert checkout_manifest[THERAPEUTICS_ENTRY_KEY]["file"] == "entry.js"
    assert image_manifest == checkout_manifest
    assert therapeutics_metrics()["node"] == "v24.22.3"

    dockerfile = (CHECKOUT / "Dockerfile").read_text(encoding="utf-8")
    assert "vite.therapeutics.config.ts" in dockerfile
    assert "node src/therapeutics/build-metrics.mjs dist-therapeutics" in dockerfile
    assert "dist-therapeutics ./src/ida/static/therapeutics" in dockerfile
    assert "dist-therapeutics ./src/ida/static/overview" not in dockerfile
