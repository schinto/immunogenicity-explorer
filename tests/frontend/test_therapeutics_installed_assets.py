"""Production-image assertions for the spec 005 revision 2 E packaging (AC9).

These tests run only inside the built image (`pytest tests/frontend/ -m image`).
They inspect the *installed* distribution, not the source tree: the wheel must
carry the distinct Vite manifest, the manifest-selected entry and every
reachable chunk under `ida/static/therapeutics/`, and the existing `/assets`
mount must serve exactly those bytes same-origin with the expected media types
and no HTML fallback.

Spec 005 revision 2 sets the early installed budgets at 640 KiB (655,360 bytes)
decoded JavaScript and 224 KiB (229,376 bytes) build-gzip over every distinct
manifest-reachable URL, counted once and including eager, shared and lazy
chunks; the 48 KiB decoded page CSS cap (including the shared shell) is
unchanged. The gzip total is measured by the pinned build Node's `node:zlib`
`gzipSync` at level 6 and shipped next to the bundle. The frozen enhanced view
requires the five ECharts registrations BarChart, ScatterChart, GridComponent,
TooltipComponent and SVGRenderer; a placeholder entry or a missing module
cannot pass.

Browser CI serves the committed checkout build, while image CI rebuilds it from
source with the pinned Node toolchain. The last tests bind both to equal
relative served-path -> decoded-byte SHA-256 maps, not just to manifest or
filename equality, and include a negative control proving the comparison
rejects a changed executable body under an unchanged manifest and path.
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
    THERAPEUTICS_JS_GZIP_CAP_BYTES,
    THERAPEUTICS_MANIFEST_FILE,
    THERAPEUTICS_METRICS_FILE,
    THERAPEUTICS_MODULES_FILE,
    THERAPEUTICS_REQUIRED_REGISTRATIONS,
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
SHARED_CSS_URL = "/assets/explorer.css"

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


def asset_urls(bundle: dict) -> list[str]:
    """Every distinct served JS/CSS URL plus the required shared shell CSS."""
    urls = {
        bundle["entry_url"],
        *(item["url"] for item in bundle["js"]),
        *(item["url"] for item in bundle["css"]),
        SHARED_CSS_URL,
    }
    return sorted(urls)


def expected_media_type(url: str) -> str:
    return "text/css" if url.endswith(".css") else "text/javascript"


def installed_asset_map(bundle: dict) -> dict[str, str]:
    """Relative served path -> SHA-256 of the installed response bytes.

    Every entry is a real same-origin `/assets` response: 200, no redirect, no
    HTML fallback, nonempty, correct JS/CSS media type, identity encoded.
    """
    digests: dict[str, str] = {}
    for url in asset_urls(bundle):
        response = fetch(url)
        body = response.content

        assert response.status_code == 200, url
        assert "location" not in response.headers, url
        assert body, url
        assert b"<!doctype html" not in body.lower(), url
        assert b"<html" not in body.lower(), url
        assert response.headers["content-type"].split(";")[
            0
        ].strip().lower() == expected_media_type(url), url
        digests[url] = hashlib.sha256(body).hexdigest()
    return digests


def checkout_asset_map(bundle: dict) -> dict[str, str]:
    """Relative served path -> SHA-256 of the committed checkout bytes."""
    static = CHECKOUT / "src" / "ida" / "static"
    digests: dict[str, str] = {}
    for url in asset_urls(bundle):
        path = static / url[len("/assets/") :]
        assert path.is_file(), path
        data = path.read_bytes()
        assert data, path
        digests[url] = hashlib.sha256(data).hexdigest()
    return digests


def assert_asset_maps_equal(expected: dict[str, str], actual: dict[str, str]) -> None:
    """The real comparison: equal paths and equal decoded-byte digests."""
    assert set(actual) == set(expected), (
        f"served path inventory differs: missing={sorted(set(expected) - set(actual))} "
        f"extra={sorted(set(actual) - set(expected))}"
    )
    mismatched = [url for url in expected if expected[url] != actual[url]]
    assert not mismatched, f"decoded-byte digest mismatch for {mismatched}"


def test_the_imported_package_is_the_installed_distribution() -> None:
    """`ida` resolves into the installed distribution, not a shadowing `src/` tree."""
    distribution = metadata.distribution(DISTRIBUTION)
    installed_init = Path(str(distribution.locate_file("ida/__init__.py"))).resolve()
    package_dir = Path(ida.__file__).resolve().parent

    assert package_dir == installed_init.parent, (package_dir, installed_init)
    assert package_dir != (CHECKOUT / "src" / "ida").resolve()
    assert therapeutics_static_directory() == package_dir / "static" / "therapeutics"


def test_the_installed_wheel_records_the_entry_manifest_modules_and_metrics() -> None:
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
    """AC9: Python resolves the entry from the Vite manifest and the caps are frozen."""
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
    assert THERAPEUTICS_JS_CAP_BYTES == 640 * 1024 == 655_360
    assert THERAPEUTICS_JS_GZIP_CAP_BYTES == 224 * 1024 == 229_376
    assert THERAPEUTICS_CSS_CAP_BYTES == 48 * 1024 == 49_152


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
    """AC9: E assets never load on Home, Cohorts, Overview, Methods or the directory."""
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
            "/cohorts": client.get("/cohorts"),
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
    """AC9: the shipped metrics hash, size and gzip every installed reachable file."""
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
    assert metrics["gzipJsBytes"] == sum(item["gzipBytes"] for item in metrics["files"])
    assert metrics["gzipJsBytes"] == verify_therapeutics_bundle()["gzip_js_bytes"]


def test_the_installed_bundle_stays_within_the_owner_approved_caps() -> None:
    """AC9: decoded and build-gzip JS and page CSS each pass on installed evidence."""
    bundle = verify_therapeutics_bundle()
    metrics = therapeutics_metrics()
    shared = fetch(SHARED_CSS_URL)

    assert shared.status_code == 200
    assert shared.headers["content-type"].split(";")[0].strip().lower() == "text/css"
    page_css = bundle["decoded_css_bytes"] + len(shared.content)
    unique_js = {item["url"]: item["bytes"] for item in bundle["js"]}

    assert metrics["caps"] == {
        "decodedJsBytes": 640 * 1024,
        "gzipJsBytes": 224 * 1024,
        "decodedCssBytes": 48 * 1024,
    }
    assert len(unique_js) == len(bundle["js"])
    assert sum(unique_js.values()) == bundle["decoded_js_bytes"]
    assert bundle["decoded_js_bytes"] <= THERAPEUTICS_JS_CAP_BYTES, (
        f"installed decoded JavaScript is {bundle['decoded_js_bytes']} bytes, "
        f"cap is {THERAPEUTICS_JS_CAP_BYTES}"
    )
    assert bundle["gzip_js_bytes"] <= THERAPEUTICS_JS_GZIP_CAP_BYTES, (
        f"installed build-gzip JavaScript is {bundle['gzip_js_bytes']} bytes, "
        f"cap is {THERAPEUTICS_JS_GZIP_CAP_BYTES}"
    )
    assert page_css <= THERAPEUTICS_CSS_CAP_BYTES, (
        f"page CSS including the shared shell is {page_css} bytes, "
        f"cap is {THERAPEUTICS_CSS_CAP_BYTES}"
    )
    assert metrics["headroom"] == {
        "decodedJsBytes": 640 * 1024 - bundle["decoded_js_bytes"],
        "gzipJsBytes": 224 * 1024 - bundle["gzip_js_bytes"],
        "decodedCssBytes": 48 * 1024 - bundle["decoded_css_bytes"],
    }
    # Headroom is informational; the frozen report has signed values, no minimum.
    assert bundle["headroom"] == metrics["headroom"]


def test_the_module_inventory_registers_the_five_required_echarts_modules() -> None:
    """AC9: the emitted build positively contains the five required installers."""
    modules = therapeutics_modules()
    metrics = therapeutics_metrics()
    ids = [str(value) for value in modules["modules"]]

    for required in modules["requiredModules"]:
        assert any(item == required or item.endswith(f"/{required}") for item in ids), required
    for required in (
        "echarts/lib/chart/bar/install.js",
        "echarts/lib/chart/scatter/install.js",
        "echarts/lib/component/grid/install.js",
        "echarts/lib/component/tooltip/install.js",
        "echarts/lib/renderer/installSVGRenderer.js",
    ):
        assert required in modules["requiredModules"], required
        assert required in ids, required

    assert modules["requiredRegistrations"] == list(THERAPEUTICS_REQUIRED_REGISTRATIONS)
    assert metrics["requiredRegistrations"] == list(THERAPEUTICS_REQUIRED_REGISTRATIONS)
    # The approved build gate rejects extra installers; ECharts is now required,
    # so no forbidden-prefix list remains.
    assert "forbiddenPrefixes" not in modules

    # The installed entry is an ES module that exports the exact ECharts
    # instance the five registrations ran on; the pinned build's runtime
    # registration probe imports these exports and renders each requirement.
    bundle = therapeutics_bundle()
    entry_text = (therapeutics_static_directory() / bundle["entry_file"]).read_text(
        encoding="utf-8"
    )
    exports = re.search(r"export\s*\{([^}]*)\}", entry_text)
    assert exports is not None, "the installed entry is not an ES module with exports"
    clause = exports.group(1)
    assert "ECHARTS_REGISTRATIONS" in clause
    # The browser registration evidence reads this export from the installed
    # entry, so the installed bytes expose the same record the page evidence
    # relies on.
    assert "echartsRegistrationEvidence" in clause
    assert re.search(r"\bas\s+init\b", clause), clause


def _write_fixture_bundle(
    root: Path,
    manifest: dict,
    files: dict[str, bytes],
    *,
    modules: dict | None = None,
    metrics: dict | None = None,
) -> Path:
    for name, data in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    (root / THERAPEUTICS_MANIFEST_FILE).write_text(json.dumps(manifest), encoding="utf-8")
    if modules is not None:
        (root / THERAPEUTICS_MODULES_FILE).write_text(json.dumps(modules), encoding="utf-8")
    if metrics is not None:
        (root / THERAPEUTICS_METRICS_FILE).write_text(json.dumps(metrics), encoding="utf-8")
    return root


def _consistent_metrics(
    files: list[tuple[str, bytes]],
    *,
    gzip_js: int | None = None,
) -> dict:
    """Metrics as the pinned build would emit for the given installed files."""
    records = []
    for file, data in files:
        gzip_bytes = gzip_js if len(files) == 1 and gzip_js is not None else max(1, len(data) // 2)
        records.append(
            {
                "file": file,
                "url": f"{THERAPEUTICS_ASSET_MOUNT}/{file}",
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "gzipBytes": gzip_bytes,
            }
        )
    total_decoded = sum(len(data) for _, data in files)
    total_gzip = sum(record["gzipBytes"] for record in records)
    return {
        "entry_file": "entry.js",
        "entry_url": f"{THERAPEUTICS_ASSET_MOUNT}/entry.js",
        "node": "v24.22.3",
        "zlib": "1.3.1",
        "files": records,
        "css": [],
        "decodedJsBytes": total_decoded,
        "gzipJsBytes": total_gzip,
        "decodedCssBytes": 0,
        "caps": {
            "decodedJsBytes": 640 * 1024,
            "gzipJsBytes": 224 * 1024,
            "decodedCssBytes": 48 * 1024,
        },
        "headroom": {
            "decodedJsBytes": 640 * 1024 - total_decoded,
            "gzipJsBytes": 224 * 1024 - total_gzip,
            "decodedCssBytes": 48 * 1024,
        },
        "requiredRegistrations": list(THERAPEUTICS_REQUIRED_REGISTRATIONS),
    }


def _fixture_modules(modules: list[str] | None = None) -> dict:
    required = [
        "src/therapeutics/main.ts",
        "src/therapeutics/charts.ts",
        "src/therapeutics/enhancement.ts",
        "echarts/lib/chart/bar/install.js",
        "echarts/lib/chart/scatter/install.js",
        "echarts/lib/component/grid/install.js",
        "echarts/lib/component/tooltip/install.js",
        "echarts/lib/renderer/installSVGRenderer.js",
    ]
    return {
        "requiredModules": required,
        "requiredRegistrations": list(THERAPEUTICS_REQUIRED_REGISTRATIONS),
        "modules": modules if modules is not None else required,
    }


MANIFEST = {THERAPEUTICS_ENTRY_KEY: {"file": "entry.js", "imports": [], "dynamicImports": []}}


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
    root = _write_fixture_bundle(
        tmp_path,
        manifest,
        {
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
    root = _write_fixture_bundle(
        tmp_path,
        manifest,
        {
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
    payload = b"entry"
    root = _write_fixture_bundle(
        tmp_path,
        MANIFEST,
        {"entry.js": payload},
        modules=_fixture_modules(),
        metrics=_consistent_metrics([("entry.js", payload)]),
    )

    assert verify_therapeutics_bundle(root)["decoded_js_bytes"] == len(payload)

    (root / "entry.js").write_bytes(b"tampered-entry")
    with pytest.raises(TherapeuticsBundleError, match="bytes disagree|bytes mismatch"):
        verify_therapeutics_bundle(root)


def test_decoded_and_gzip_overage_fail_independently(tmp_path: Path) -> None:
    """AC9: a decoded-only and a gzip-only overage each fail on their own."""
    decoded_root = tmp_path / "decoded"
    decoded_root.mkdir()
    payload = b"x" * (640 * 1024 + 1)
    _write_fixture_bundle(
        decoded_root,
        MANIFEST,
        {"entry.js": payload},
        modules=_fixture_modules(),
        metrics=_consistent_metrics([("entry.js", payload)], gzip_js=1000),
    )
    with pytest.raises(TherapeuticsBundleError) as decoded_error:
        verify_therapeutics_bundle(decoded_root)
    message = str(decoded_error.value)
    assert "decoded JavaScript is 655361 bytes" in message
    assert "build-gzip JavaScript" not in message

    gzip_root = tmp_path / "gzip"
    gzip_root.mkdir()
    small = b"short entry"
    _write_fixture_bundle(
        gzip_root,
        MANIFEST,
        {"entry.js": small},
        modules=_fixture_modules(),
        metrics=_consistent_metrics([("entry.js", small)], gzip_js=229_377),
    )
    with pytest.raises(TherapeuticsBundleError) as gzip_error:
        verify_therapeutics_bundle(gzip_root)
    message = str(gzip_error.value)
    assert "build-gzip JavaScript is 229377 bytes" in message
    assert "decoded JavaScript is" not in message


def test_verification_rejects_a_missing_required_registration(tmp_path: Path) -> None:
    """AC9: dropping one required ECharts registration fails the gate."""
    metrics = _consistent_metrics([("entry.js", b"entry")])
    metrics["requiredRegistrations"] = [
        name for name in THERAPEUTICS_REQUIRED_REGISTRATIONS if name != "SVGRenderer"
    ]
    root = _write_fixture_bundle(
        tmp_path,
        MANIFEST,
        {"entry.js": b"entry"},
        modules=_fixture_modules(),
        metrics=metrics,
    )

    with pytest.raises(TherapeuticsBundleError, match="five required ECharts registrations"):
        verify_therapeutics_bundle(root)


def test_verification_rejects_an_unapproved_installer(tmp_path: Path) -> None:
    """AC9: an extra chart, component or renderer installer fails the gate."""
    payload = b"entry"
    for extra, label in (
        ("echarts/lib/chart/line/install.js", "unapproved chart installer"),
        # Same-directory variant: ECharts ships this installer beside the
        # approved bar installer, so a directory match would accept it.
        ("echarts/lib/chart/bar/installPictorialBar.js", "unapproved chart installer"),
        ("echarts/lib/component/dataset/install.js", "unapproved component installer"),
        ("echarts/lib/renderer/installCanvasRenderer.js", "unapproved renderer installer"),
    ):
        root = tmp_path / extra.split("/")[3]
        root.mkdir()
        modules = _fixture_modules()
        modules["modules"] = [*modules["modules"], extra]
        _write_fixture_bundle(
            root,
            MANIFEST,
            {"entry.js": payload},
            modules=modules,
            metrics=_consistent_metrics([("entry.js", payload)]),
        )

        with pytest.raises(TherapeuticsBundleError, match=label):
            verify_therapeutics_bundle(root)


def test_the_checkout_build_and_the_installed_image_have_equal_asset_maps() -> None:
    """AC9: browser CI and the rebuilt image serve identical decoded bytes.

    The checkout map is the committed build browser CI serves (bound to the
    live checkout server by the browser suite); the installed map is read from
    real installed `/assets` responses. Equal relative paths and equal SHA-256
    digests of the decoded bytes are required, not just equal manifest or file
    names.
    """
    bundle = therapeutics_bundle()
    expected = checkout_asset_map(bundle)
    actual = installed_asset_map(bundle)

    assert expected[bundle["entry_url"]]
    assert SHARED_CSS_URL in expected
    assert_asset_maps_equal(expected, actual)

    checkout_manifest = json.loads(
        (
            CHECKOUT / "src" / "ida" / "static" / "therapeutics" / THERAPEUTICS_MANIFEST_FILE
        ).read_text(encoding="utf-8")
    )
    image_manifest = json.loads(
        (therapeutics_static_directory() / THERAPEUTICS_MANIFEST_FILE).read_text(encoding="utf-8")
    )
    assert image_manifest == checkout_manifest
    assert therapeutics_metrics()["node"] == "v24.22.3"

    dockerfile = (CHECKOUT / "Dockerfile").read_text(encoding="utf-8")
    assert "vite.therapeutics.config.ts" in dockerfile
    assert "node src/therapeutics/build-metrics.mjs dist-therapeutics" in dockerfile
    assert "node --test src/therapeutics/gate.test.mjs" in dockerfile
    assert "dist-therapeutics ./src/ida/static/therapeutics" in dockerfile
    assert "dist-therapeutics ./src/ida/static/overview" not in dockerfile


def test_the_asset_map_comparison_rejects_a_changed_executable_body() -> None:
    """AC9 negative control: unchanged manifest/path, changed body is rejected."""
    bundle = therapeutics_bundle()
    expected = checkout_asset_map(bundle)
    actual = dict(expected)
    entry_url = bundle["entry_url"]
    # Same relative path and same manifest; only the executable body changed.
    actual[entry_url] = hashlib.sha256(b"tampered executable body").hexdigest()

    with pytest.raises(AssertionError, match="decoded-byte digest mismatch"):
        assert_asset_maps_equal(expected, actual)
