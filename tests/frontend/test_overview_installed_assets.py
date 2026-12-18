"""Production-image assertions for the spec 004 overview toolchain (AC15).

These tests run only inside the built image, where `immunogenicity-explorer` is
installed as a wheel (spec 003's test gate placement:
`pytest tests/frontend/ -m image`). They inspect the *installed* distribution,
not the source tree: the wheel must ship the Vite manifest, the
manifest-selected entry and every reachable chunk under
`ida/static/overview/`, and the existing `/assets` mount must serve exactly
those bytes same-origin with the expected media types and no HTML fallback.

Spec 004 revision 4 sets the final production bundle gate at 640 KiB
(655,360 bytes) decoded JavaScript and 224 KiB (229,376 bytes) gzip
JavaScript, with the 48 KiB decoded CSS cap unchanged. The decoded total is
summed from the installed files; the gzip total is measured by the pinned
build Node's `node:zlib` `gzipSync` at level 6 and shipped next to the bundle
as `bundle-metrics.json`. These tests verify that the recorded metrics
describe exactly the installed bytes and that both totals stay within the
frozen caps; exceeding a cap stops progression to the next frontend slice
rather than raising the cap or dropping required modules.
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
    OVERVIEW_BUNDLE_METRICS_FILE,
    OVERVIEW_CSS_BUDGET,
    OVERVIEW_ENTRY_KEY,
    OVERVIEW_JS_BUDGET,
    OVERVIEW_JS_GZIP_BUDGET,
    OverviewBundleError,
    overview_build_metrics,
    overview_bundle,
    overview_entry_url,
    overview_static_dir,
)

pytestmark = pytest.mark.image

DISTRIBUTION = "immunogenicity-explorer"

CONTEXT_NOTICE = (
    "ADA rates of different therapeutics are not comparable without their clinical context."
)
DOI_URL = "https://doi.org/10.3389/fimmu.2026.1816949"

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
    recorded_files = {entry["file"] for entry in [*bundle["chunks"], *bundle["css"]]} | {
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


def test_the_manifest_resolves_the_content_addressed_entry() -> None:
    """AC15: Python resolves the entry from the Vite manifest, not a chunk guess."""
    manifest = json.loads((overview_static_dir() / "manifest.json").read_text(encoding="utf-8"))
    bundle = overview_bundle()

    assert OVERVIEW_ENTRY_KEY in manifest
    entry_file = manifest[OVERVIEW_ENTRY_KEY]["file"]
    assert bundle["entry"] == OVERVIEW_ENTRY_KEY
    assert bundle["entry_file"] == entry_file
    assert bundle["entry_url"] == f"/assets/overview/{entry_file}"
    assert overview_entry_url() == bundle["entry_url"]
    # The entry is content-addressed; the page must not hardcode a name.
    assert entry_file != "main.js"
    assert any(entry["file"] == entry_file and not entry["lazy"] for entry in bundle["chunks"])
    assert bundle["decoded_js_bytes"] > 0
    assert bundle["budget_bytes"] == OVERVIEW_JS_BUDGET == 640 * 1024
    assert bundle["gzip_budget_bytes"] == OVERVIEW_JS_GZIP_BUDGET == 224 * 1024
    assert bundle["css_budget_bytes"] == OVERVIEW_CSS_BUDGET == 48 * 1024


def test_the_mount_serves_every_reachable_chunk_as_javascript() -> None:
    """AC15: the installed chunks are served same-origin with the right media type."""
    bundle = overview_bundle()

    assert bundle["chunks"], "the manifest resolved no reachable chunks"
    assert len({entry["url"] for entry in bundle["chunks"]}) == len(bundle["chunks"])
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


def test_the_referenced_css_is_served_as_css_when_emitted() -> None:
    """AC15: referenced CSS is present and served separately from the JS total."""
    bundle = overview_bundle()

    assert bundle["decoded_css_bytes"] == sum(entry["bytes"] for entry in bundle["css"])
    for entry in bundle["css"]:
        path = overview_static_dir() / entry["file"]
        response = fetch(entry["url"])

        assert path.is_file() and path.stat().st_size > 0
        assert response.status_code == 200
        assert response.headers["content-type"].split(";")[0].strip().lower() == "text/css"
        assert response.content == path.read_bytes()


def test_the_shared_stylesheet_counts_toward_the_css_budget() -> None:
    """AC15: the 48 KiB CSS cap covers the shared shell stylesheet plus Vite CSS."""
    bundle = overview_bundle()
    shared = fetch("/assets/explorer.css")
    shared_body = shared.content

    assert shared.status_code == 200
    assert shared.headers["content-type"].split(";")[0].strip().lower() == "text/css"
    total_css = bundle["decoded_css_bytes"] + len(shared_body)
    assert total_css <= OVERVIEW_CSS_BUDGET, (
        f"shared plus overview CSS is {total_css} bytes, cap is {OVERVIEW_CSS_BUDGET}"
    )


def test_the_overview_entry_is_served_nonempty_and_not_an_html_fallback() -> None:
    """AC15: the manifest entry URL is a real script, never an HTML page."""
    response = fetch(overview_bundle()["entry_url"])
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


def test_the_overview_page_loads_only_the_manifest_selected_entry() -> None:
    """AC15: `/overview` references the manifest entry and keeps the no-JS notice."""
    bundle = overview_bundle()
    response = client.get("/overview")

    assert response.status_code == 200
    html = response.text
    scripts = re.findall(r"<script[^>]*>", html.lower())
    script_sources = re.findall(r'<script[^>]*\bsrc="([^"]+)"', html)

    assert len(scripts) == 1
    # The served src is the manifest-selected entry, not a hardcoded chunk name
    # and not the unresolved build token.
    assert script_sources == [bundle["entry_url"]]
    assert "__OVERVIEW_ENTRY_FILE__" not in html
    assert 'src="/assets/overview/main.js"' not in html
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
        response = client.get("/cohorts")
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
                "decoded_css_bytes": bundle["decoded_css_bytes"],
                "budget_bytes": OVERVIEW_JS_BUDGET,
                "gzip_budget_bytes": OVERVIEW_JS_GZIP_BUDGET,
                "css_budget_bytes": OVERVIEW_CSS_BUDGET,
                "chunks": inventory,
                "css": [entry["file"] for entry in bundle["css"]],
                "over_budget": total > OVERVIEW_JS_BUDGET,
            },
            sort_keys=True,
        )
    )
    assert total == bundle["decoded_js_bytes"]
    assert total > 0


def test_the_installed_metrics_describe_exactly_the_installed_files() -> None:
    """AC15: the shipped metrics hash and size every installed reachable JS file."""
    bundle = overview_bundle()
    metrics = overview_build_metrics()

    assert (overview_static_dir() / OVERVIEW_BUNDLE_METRICS_FILE).is_file()
    assert metrics["node"] == "v24.22.3"
    assert metrics["zlib"]
    assert metrics["entry_file"] == bundle["entry_file"]

    by_file = {entry["file"]: entry for entry in metrics["files"]}
    installed_js = {entry["file"] for entry in bundle["chunks"]}
    assert set(by_file) == installed_js
    assert len(by_file) == len(metrics["files"])  # each URL counted once

    for file, record in by_file.items():
        data = (overview_static_dir() / file).read_bytes()
        assert record["bytes"] == len(data)
        assert record["sha256"] == hashlib.sha256(data).hexdigest()
        assert record["gzipBytes"] > 0
        assert record["url"] == f"/assets/overview/{file}"

    assert metrics["decodedJsBytes"] == sum(entry["bytes"] for entry in metrics["files"])
    assert metrics["decodedJsBytes"] == bundle["decoded_js_bytes"]
    assert metrics["gzipJsBytes"] == sum(entry["gzipBytes"] for entry in metrics["files"])


def test_the_installed_bundle_passes_both_final_caps() -> None:
    """AC15: the installed artifact is within 640 KiB decoded and 224 KiB gzip."""
    metrics = overview_build_metrics()
    decoded = metrics["decodedJsBytes"]
    gzipped = metrics["gzipJsBytes"]

    assert metrics["caps"] == {
        "decodedJsBytes": 640 * 1024,
        "gzipJsBytes": 224 * 1024,
        "decodedCssBytes": 48 * 1024,
    }
    assert decoded <= OVERVIEW_JS_BUDGET, (
        f"installed decoded JavaScript is {decoded} bytes, cap is {OVERVIEW_JS_BUDGET}"
    )
    assert gzipped <= OVERVIEW_JS_GZIP_BUDGET, (
        f"installed gzip JavaScript is {gzipped} bytes, cap is {OVERVIEW_JS_GZIP_BUDGET}"
    )
    assert metrics["decodedCssBytes"] <= OVERVIEW_CSS_BUDGET


def test_the_installed_metrics_record_the_required_chart_modules() -> None:
    """AC15: the shipped build records the five approved ECharts installers."""
    metrics = overview_build_metrics()
    modules = set(metrics["modules"])

    for installer in APPROVED_INSTALLERS:
        assert installer in modules, f"{installer} is not in the built module inventory"
        assert installer in metrics["requiredModules"]


def _metrics_fixture(tmp_path: Path, **overrides: object) -> dict:
    """Write one installed dist fixture plus its matching metrics file."""
    data = b"console.log('overview');"
    (tmp_path / "entry-abc.js").write_bytes(data)
    metrics = {
        "node": "v24.22.3",
        "zlib": "1.3.1",
        "entry_file": "entry-abc.js",
        "files": [
            {
                "key": OVERVIEW_ENTRY_KEY,
                "file": "entry-abc.js",
                "url": "/assets/overview/entry-abc.js",
                "lazy": False,
                "bytes": len(data),
                "gzipBytes": 42,
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        ],
        "decodedJsBytes": len(data),
        "gzipJsBytes": 42,
        "decodedCssBytes": 0,
        "caps": {
            "decodedJsBytes": 640 * 1024,
            "gzipJsBytes": 224 * 1024,
            "decodedCssBytes": 48 * 1024,
        },
        "modules": list(APPROVED_INSTALLERS),
        "requiredModules": list(APPROVED_INSTALLERS),
    }
    metrics.update(overrides)
    (tmp_path / OVERVIEW_BUNDLE_METRICS_FILE).write_text(json.dumps(metrics), encoding="utf-8")
    return metrics


def test_build_metrics_accepts_a_consistent_installed_artifact(tmp_path: Path) -> None:
    """AC15: a metrics file that matches the installed bytes is accepted."""
    _metrics_fixture(tmp_path)

    metrics = overview_build_metrics(tmp_path)

    assert metrics["decodedJsBytes"] == len(b"console.log('overview');")
    assert metrics["gzipJsBytes"] == 42


@pytest.mark.parametrize(
    "overrides",
    [
        {"decodedJsBytes": 7},
        {"gzipJsBytes": 43},
        {"caps": {"decodedJsBytes": 641 * 1024}},
        {"files": []},
    ],
)
def test_build_metrics_rejects_inconsistent_evidence(
    tmp_path: Path, overrides: dict[str, object]
) -> None:
    """AC15: stale totals, moved caps or an empty inventory are not evidence."""
    _metrics_fixture(tmp_path, **overrides)

    with pytest.raises(OverviewBundleError):
        overview_build_metrics(tmp_path)


def test_build_metrics_rejects_tampered_installed_bytes(tmp_path: Path) -> None:
    """AC15: a file changed after measurement invalidates the recorded metrics."""
    _metrics_fixture(tmp_path)
    (tmp_path / "entry-abc.js").write_bytes(b"different body")

    with pytest.raises(OverviewBundleError):
        overview_build_metrics(tmp_path)


def test_the_image_gate_enforces_both_early_caps_with_node_gzip() -> None:
    """AC15: the image build measures and gates both caps on the installed files."""
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    metrics_script = (FRONTEND / "scripts" / "bundle-metrics.mjs").read_text(encoding="utf-8")
    package = json.loads((FRONTEND / "package.json").read_text(encoding="utf-8"))

    assert "overview_build_metrics" in dockerfile
    assert "OVERVIEW_JS_BUDGET" in dockerfile
    assert "OVERVIEW_JS_GZIP_BUDGET" in dockerfile
    assert "scripts/bundle-metrics.mjs" in package["scripts"]["build"]
    assert "gzipSync" in metrics_script
    assert "level: 6" in metrics_script
    assert "process.versions.zlib" in metrics_script
    assert "640 * 1024" in metrics_script
    assert "224 * 1024" in metrics_script


def test_the_build_stage_runs_the_behavioral_gate_suite() -> None:
    """AC15: the pinned Node build stage executes the real gate regression suite."""
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    package = json.loads((FRONTEND / "package.json").read_text(encoding="utf-8"))

    assert package["scripts"]["test:gate"] == "node --test scripts/*.test.mjs"
    assert "npm run test:gate" in dockerfile
    # The gate suite reads the freshly emitted registration inventory.
    assert dockerfile.index("RUN npm run build") < dockerfile.index("RUN npm run test:gate")
    assert (FRONTEND / "scripts" / "bundle-metrics.test.mjs").is_file()
    assert (FRONTEND / "scripts" / "registration.test.mjs").is_file()
    assert (FRONTEND / "scripts" / "preload-base.test.mjs").is_file()


REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND = REPO_ROOT / "frontend" / "overview"

#: Owner-approved direct pins of spec 004 revision 4.
PINS = {
    "svelte": "5.57.3",
    "echarts": "6.1.0",
    "vite": "8.3.8",
    "typescript": "6.0.3",
    "@sveltejs/vite-plugin-svelte": "7.3.1",
}

#: The approved modular ECharts registration of spec 004.
APPROVED_INSTALLERS = [
    "echarts/lib/chart/bar/install.js",
    "echarts/lib/chart/scatter/install.js",
    "echarts/lib/component/grid/install.js",
    "echarts/lib/component/tooltip/install.js",
    "echarts/lib/renderer/installSVGRenderer.js",
]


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
    """AC15: the image uses `npm ci` and resolves the entry from the manifest."""
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert "FROM node:24.22.3-bookworm-slim@sha256:" in dockerfile
    assert "RUN npm ci" in dockerfile
    assert "npm install" not in dockerfile
    assert "24.22.3" in dockerfile and "11.19.1" in dockerfile
    assert "COPY --from=overview-build /build/dist ./src/ida/static/overview" in dockerfile
    # The shell token is resolved from the installed manifest at build time.
    assert "__OVERVIEW_ENTRY_FILE__" in dockerfile
    assert "manifest.json" in dockerfile


def test_the_build_output_registration_gate_preserves_the_approved_modules() -> None:
    """AC15: the build-output gate keeps exactly the five approved installers."""
    registration = (FRONTEND / "scripts" / "registration.mjs").read_text(encoding="utf-8")
    config = (FRONTEND / "vite.config.ts").read_text(encoding="utf-8")

    for installer in APPROVED_INSTALLERS:
        assert installer in registration, installer
    assert "registrationGate()" in config
    assert "APPROVED_CHART_DIRECTORIES" in registration
    assert "APPROVED_RENDERERS" in registration
    assert "APPROVED_COMPONENT_INSTALLERS" in registration


def _write_manifest(tmp_path: Path, manifest: dict, files: dict[str, bytes]) -> None:
    for name, data in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def test_measurement_reaches_lazy_dynamic_chunks(tmp_path: Path) -> None:
    """AC15: the manifest walk counts lazy dynamic chunks, not only the entry."""
    manifest = {
        OVERVIEW_ENTRY_KEY: {
            "file": "entry.js",
            "imports": [],
            "dynamicImports": ["lazy"],
        },
        "lazy": {
            "file": "chunks/lazy.js",
            "imports": [],
            "dynamicImports": [],
        },
    }
    _write_manifest(
        tmp_path,
        manifest,
        {"entry.js": b"entry", "chunks/lazy.js": b"lazy chunk"},
    )

    bundle = overview_bundle(tmp_path)

    lazy_by_file = {entry["file"]: entry["lazy"] for entry in bundle["chunks"]}
    assert lazy_by_file == {"entry.js": False, "chunks/lazy.js": True}
    assert bundle["decoded_js_bytes"] == len(b"entry") + len(b"lazy chunk")
    assert bundle["entry_url"] == "/assets/overview/entry.js"


def test_a_shared_eager_and_lazy_chunk_is_counted_once_and_stays_eager(tmp_path: Path) -> None:
    """AC15: a shared dependency reached both ways is counted once; eager wins."""
    manifest = {
        OVERVIEW_ENTRY_KEY: {
            "file": "entry.js",
            "imports": ["a"],
            "dynamicImports": ["b"],
        },
        "a": {"file": "chunks/a.js", "imports": ["shared"], "dynamicImports": []},
        "b": {"file": "chunks/b.js", "imports": ["shared-alias"], "dynamicImports": []},
        # Two manifest keys, one emitted URL: the walk must not count it twice.
        "shared": {"file": "chunks/shared.js", "imports": [], "dynamicImports": []},
        "shared-alias": {"file": "chunks/shared.js", "imports": [], "dynamicImports": []},
    }
    payloads = {
        "entry.js": b"entry",
        "chunks/a.js": b"chunk a",
        "chunks/b.js": b"chunk b",
        "chunks/shared.js": b"shared",
    }
    _write_manifest(tmp_path, manifest, payloads)

    bundle = overview_bundle(tmp_path)
    by_file = {entry["file"]: entry for entry in bundle["chunks"]}

    assert set(by_file) == set(payloads)
    assert by_file["chunks/shared.js"]["lazy"] is False  # eager wins over the lazy path
    assert by_file["chunks/b.js"]["lazy"] is True
    assert bundle["decoded_js_bytes"] == sum(len(data) for data in payloads.values())
    assert len({entry["url"] for entry in bundle["chunks"]}) == len(bundle["chunks"])


def test_referenced_css_is_measured_separately_from_javascript(tmp_path: Path) -> None:
    """AC15: referenced CSS is its own inventory and never inflates the JS total."""
    manifest = {
        OVERVIEW_ENTRY_KEY: {
            "file": "entry.js",
            "css": ["assets/main.css"],
            "imports": [],
            "dynamicImports": [],
        }
    }
    _write_manifest(tmp_path, manifest, {"entry.js": b"js body", "assets/main.css": b"css body"})

    bundle = overview_bundle(tmp_path)

    assert [entry["file"] for entry in bundle["chunks"]] == ["entry.js"]
    assert [entry["file"] for entry in bundle["css"]] == ["assets/main.css"]
    assert bundle["decoded_js_bytes"] == len(b"js body")
    assert bundle["decoded_css_bytes"] == len(b"css body")
    assert bundle["css"][0]["url"] == "/assets/overview/assets/main.css"
