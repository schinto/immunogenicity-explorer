"""Browser evidence for spec 005 slice 1 (AC1 and the native AC8 portions).

The directory and identity pages are server-rendered Jinja without global
script. These scenarios use the controlled loopback application and the pinned
Chromium engine only; the full two-engine matrix stays in the CI browser job.
"""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import json
import math
import re
import time
from collections.abc import Iterator
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any
from urllib.parse import quote, urljoin
from urllib.request import urlopen

import pytest
from conftest import (
    DESKTOP_VIEWPORT,
    assert_no_horizontal_scroll,
    contrast_ratio,
    focus_by_keyboard,
    focus_outline,
    is_exact_loopback,
    layout,
    page_for,
    phone_context,
    phone_page_for,
    profile_report,
)

import ida.app as app_module
from ida.data_v2 import CLINICAL_FIELDS, DataSnapshotError, ProjectedRow, Snapshot
from ida.models import Cohort
from ida.therapeutics import (
    THERAPEUTICS_REQUIRED_REGISTRATIONS,
    PublishedAggregates,
    PublishedGroup,
    therapeutics_bundle,
    therapeutics_entry_url,
)

pytestmark = pytest.mark.browser

PINNED_COMMIT = "f5a381206c37585b1fd2f120d9b188c86360534a"

EXPECTED_NAV = [
    "Home",
    "Overview",
    "Cohorts",
    "Therapeutics",
    "Methods",
]
EXPECTED_HREFS = ["/", "/overview", "/cohorts", "/therapeutics", "/about/methods"]


def make_row(
    index: int,
    inn: str,
    product_id: str,
    trade_name: str,
    *,
    route: str = "Subcutaneous",
    start_date: str = "2020-01-01",
    x: int = 5,
    n: int = 100,
    trial_id: str | None = None,
    arm: str = "A1",
    target: str = "Anti-Testmab Antibodies",
    exposure: str = "Therapeutic Exposed",
    indication: str = "Cancer and neoplasms",
    therapeutic: dict[str, str] | None = None,
) -> ProjectedRow:
    """One projected source row with only the fields the E pages read."""
    trial = trial_id or f"CT{index:04d}"
    clinical = dict.fromkeys(CLINICAL_FIELDS, "")
    clinical.update(
        {
            "Trial ID": trial,
            "Molecule Assessed for ADA INN Name": inn,
            "Therapeutic Assessed for ADA Trade name": trade_name,
            "Therapeutic Assessed for ADA ID": product_id,
            "IDC Row identifier": f"{trial}_{arm}_001",
            "Immunogenicity testing": target,
            "Therapeutic Exposure Status": exposure,
            "Disease Indication Category": indication,
            "Therapeutic Route of Administration": route,
            "Trial Start Date": start_date,
            "Number of Patients analyzed for ADA": str(n),
            "Number of ADA+ patients": str(x),
            "Trial External Source": "Clinicaltrials.gov",
            "External Source Identifier": f"NCT{index:08d}",
        }
    )
    derived: dict[str, object] = {
        "cohort_key": [trial, arm, target],
        "selected_timepoint": True,
        "exposure": "naive"
        if exposure.strip().casefold().startswith("therapeutic n")
        else "exposed",
        "ada_n": n,
        "ada_x": x,
        "count_issue": None,
        "identity_issue": None,
    }
    return ProjectedRow(
        source_index=index, clinical=clinical, therapeutic=therapeutic, derived=derived
    )


def controlled_snapshot() -> Snapshot:
    """A three-INN snapshot in code-point order with two Adalimumab products."""
    originator = {
        "Therapeutic ID": "PR_0003",
        "Protein Modality": "Protein",
        "Labelled as Biosimilar?": "No",
        "Progeny of": "",
    }
    biosimilar = {
        "Therapeutic ID": "PR_0004",
        "Protein Modality": "Protein",
        "Labelled as Biosimilar?": "Yes",
        "Progeny of": "PR_0003",
    }
    return Snapshot(
        dataset_version="1.0.0",
        source_commit=PINNED_COMMIT,
        rows=(
            make_row(1, "Zeta", "PR_Z", "Zeta brand"),
            make_row(2, "Beta", "PR_B", "Beta brand"),
            make_row(3, "Adalimumab", "PR_0003", "HUMIRA", therapeutic=originator),
            make_row(
                4,
                "Adalimumab",
                "PR_0004",
                "humira",
                route="Intravenous",
                therapeutic=biosimilar,
            ),
        ),
        controlled_values={},
        column_definitions={},
    )


@pytest.fixture
def snapshot(monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Serve the controlled verified snapshot through the real routes."""
    value = controlled_snapshot()
    monkeypatch.setattr(app_module, "_verified_v2_snapshot", lambda: value)
    return value


@pytest.fixture
def unavailable(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Make the shared snapshot lookup fail, exactly like an unreadable dataset."""

    def failing() -> Snapshot:
        raise DataSnapshotError("controlled failure")

    monkeypatch.setattr(app_module, "_verified_v2_snapshot", failing)
    yield


def _nav(page: Any) -> list[str]:
    return [text.strip() for text in page.locator("#primary-navigation a").all_inner_texts()]


def _nav_hrefs(page: Any) -> list[str]:
    return [
        page.locator("#primary-navigation a").nth(index).get_attribute("href") or ""
        for index in range(page.locator("#primary-navigation a").count())
    ]


def test_directory_is_server_rendered_and_keeps_one_current_nav_link(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """The 390 px directory lists linked INNs in order and keeps the shell."""
    page = page_for(browser, open_page, "light", viewport={"width": 390, "height": 844})
    response = page.goto(f"{live_server}/therapeutics", wait_until="load")
    assert response is not None and response.status == 200

    assert page.locator("#directory-results a").all_inner_texts() == [
        "Adalimumab",
        "Beta",
        "Zeta",
    ]
    assert _nav(page) == EXPECTED_NAV
    assert _nav_hrefs(page) == EXPECTED_HREFS
    assert page.locator('#primary-navigation a[aria-current="page"]').count() == 1
    assert (
        page.locator('#primary-navigation a[aria-current="page"]').inner_text().strip()
        == "Therapeutics"
    )

    links = page.locator("#directory-results a")
    assert links.count() == 3
    focus_by_keyboard(page, "#directory-results a:first-child")
    outline = focus_outline(page, "#directory-results a:first-child")
    assert outline["focusVisible"] is True
    assert outline["outlineStyle"] != "none"

    report = layout(page)
    assert report["viewport"] == 390, report
    assert_no_horizontal_scroll(report, "therapeutic directory")
    profile_report(page, "chromium", browser.version, "light")
    page.close()


def test_directory_search_follows_to_the_canonical_detail(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """Search is a real GET form; the canonical detail keeps its identity."""
    page = page_for(browser, open_page, "light", viewport={"width": 390, "height": 844})
    page.goto(f"{live_server}/therapeutics", wait_until="load")
    page.fill("#directory-q", " HUMIRA ")
    with page.expect_navigation(wait_until="load"):
        page.click("#directory-search button")
    submitted = page.evaluate(
        "() => Object.fromEntries(new URLSearchParams(window.location.search))"
    )
    assert submitted == {"q": " HUMIRA "}
    assert page.locator("#directory-results a").all_inner_texts() == ["Adalimumab"]

    with page.expect_navigation(wait_until="load"):
        page.click("#directory-results a")
    assert page.url.endswith("/therapeutics/adalimumab")
    assert page.locator("#therapeutic-name").inner_text().strip() == "Adalimumab"
    assert page.locator("#identity-labels li").all_inner_texts() == ["Adalimumab"]
    assert page.locator("#identity-products li").count() == 2
    assert page.locator('#primary-navigation a[aria-current="page"]').count() == 1
    assert page.locator("#panel-e2").is_visible()
    assert page.locator("#panel-e7").is_visible()
    assert page.locator("#kpi-exposed-cohorts").get_attribute("data-value") == "2"
    assert page.locator("#panel-e2 .cohort-row").count() == 2
    assert page.locator("#e2-timepoints-3").count() == 1
    assert page.locator("#panel-e2 .cohort-row").first.get_attribute("data-small") == "false"
    assert page.locator("#panel-e3").is_visible()
    assert page.locator("#e3-baseline-hint").is_visible()
    # Owner-approved Slice 5 exception: the populated detail page now carries
    # exactly one same-origin external module script, the manifest-selected E
    # entry. No inline and no additional scripts are allowed.
    detail_html = page.content()
    entry_url = therapeutics_entry_url()
    scripts = re.findall(
        r"<script\b([^>]*)>(.*?)</script>", detail_html, flags=re.IGNORECASE | re.S
    )
    assert len(scripts) == 1, scripts
    attributes, body = scripts[0]
    assert attributes.strip() == f'type="module" src="{entry_url}"'
    assert body.strip() == ""
    assert entry_url.startswith("/assets/therapeutics/")
    assert detail_html.lower().count("<script") == 1
    assert detail_html.count(f'src="{entry_url}"') == 1
    assert_no_horizontal_scroll(layout(page), "therapeutic detail")
    page.close()


def test_directory_stays_script_free(browser: Any, open_page: Any, live_server: str) -> None:
    """The directory remains server-rendered; no E asset reaches it."""
    page = page_for(browser, open_page, "light", viewport={"width": 390, "height": 844})
    page.goto(f"{live_server}/therapeutics", wait_until="load")
    html = page.content()
    assert "<script" not in html.lower()
    assert "/assets/therapeutics/" not in html
    page.close()


def test_browser_ci_serves_the_committed_checkout_build(live_server: str) -> None:
    """Bind browser CI's served bytes to the committed checkout build.

    Browser CI serves this checkout, not the rebuilt image. Recording the
    SHA-256 of every served manifest-reachable asset (entry, shared/lazy JS and
    CSS, plus the required shared shell CSS) against the committed files is what
    lets the installed-image suite compare the image build with the same
    relative served paths.
    """
    checkout_static = Path(__file__).resolve().parents[2] / "src" / "ida" / "static"
    bundle = therapeutics_bundle()
    urls = {
        bundle["entry_url"],
        *(item["url"] for item in bundle["js"]),
        *(item["url"] for item in bundle["css"]),
        "/assets/explorer.css",
    }

    def relative_static_path(url: str) -> Path:
        prefix = "/assets/"
        assert url.startswith(prefix), url
        return checkout_static / url[len(prefix) :]

    served: dict[str, str] = {}
    for url in sorted(urls):
        path = relative_static_path(url)
        with urlopen(f"{live_server}{url}", timeout=30) as response:  # noqa: S310 - loopback
            assert response.status == 200, url
            body = response.read()
        assert body, url
        served[url] = hashlib.sha256(body).hexdigest()
        assert path.is_file(), path
        assert served[url] == hashlib.sha256(path.read_bytes()).hexdigest(), url

    assert bundle["entry_url"] in served
    assert "/assets/explorer.css" in served
    assert set(served) == urls


def test_enhanced_entry_loads_only_for_rendered_detail_states(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """The distinct E entry is served, executes, and never leaks to other pages."""
    entry_url = therapeutics_entry_url()
    page = page_for(browser, open_page, "light", viewport={"width": 390, "height": 844})

    for path in ("/therapeutics/adalimumab", "/therapeutics/adalimumab?year_to=2000"):
        response = page.goto(f"{live_server}{path}", wait_until="load")
        assert response is not None and response.status == 200
        page.wait_for_function(
            "() => document.documentElement.dataset.therapeuticsEnhanced === 'true'"
        )
        html = page.content()
        scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", html, flags=re.IGNORECASE | re.S)
        assert len(scripts) == 1, (path, scripts)
        attributes, body = scripts[0]
        assert attributes.strip() == f'type="module" src="{entry_url}"'
        assert body.strip() == ""

    for path in ("/therapeutics", "/therapeutics/unknown-molecule", "/cohorts", "/about/methods"):
        page.goto(f"{live_server}{path}", wait_until="load")
        html = page.content()
        assert "/assets/therapeutics/" not in html, path
        assert "<script" not in html.lower(), path
        assert (
            page.evaluate("() => 'therapeuticsEnhanced' in document.documentElement.dataset")
            is False
        ), path
    page.close()


REGISTRATION_FIXTURES = (
    Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "therapeutics-registration"
)

#: One fixture per required installer, in the frozen AC9 order.
REGISTRATION_CONTROLS = {
    "bar": "BarChart",
    "scatter": "ScatterChart",
    "grid": "GridComponent",
    "tooltip": "TooltipComponent",
    "svg": "SVGRenderer",
}

#: The registry/model state each pinned control reports when only its target is
#: missing. These readings come from the control's own ECharts state on the
#: ordinary page, so the untouched registrations stay corroborated instead of
#: being covered by an accepted-missing branch. BarChart and SVGRenderer are the
#: two whose missing model aborts the combined evidence chart itself, so their
#: readings are only the abort and the painter state: the combined chart's
#: default-false series/grid/tooltip readings are not evidence of those models.
CONTROL_REGISTRY = {
    "bar": {"painter": "svg", "error": True},
    "scatter": {"series": ["bar"], "grid": True, "tooltip": True, "painter": "svg", "error": False},
    "grid": {
        "series": ["bar", "scatter"],
        "grid": True,
        "tooltip": True,
        "painter": "svg",
        "error": False,
    },
    "tooltip": {
        "series": ["bar", "scatter"],
        "grid": True,
        "tooltip": False,
        "painter": "svg",
        "error": False,
    },
    "svg": {"painter": None, "error": True},
}

#: Reads the record of install calls the real emitted entry already made.
#: `import(entry_url)` resolves to the module instance the page loaded, so this
#: is the ordinary page's registration state, not a fresh or test-only entry.
REGISTRATION_EVIDENCE_SCRIPT = """
async (url) => {
  const entry = await import(url);
  if (typeof entry.echartsRegistrationEvidence !== "function") {
    return { missingExport: true };
  }
  return entry.echartsRegistrationEvidence();
}
"""


def registration_evidence(page: Any) -> dict[str, Any]:
    """The ordinary page's live registration record from the served entry."""
    return page.evaluate(REGISTRATION_EVIDENCE_SCRIPT, therapeutics_entry_url())


#: A separate scatter-only chart on the same ordinary page, built with the
#: emitted module's own `init`. It activates no bar series, so it observes the
#: scatter model, the simple grid the ScatterChart installer supplies, the
#: tooltip model and the SVG painter independently of the combined evidence
#: chart in `echartsRegistrationEvidence`, which aborts before reporting them
#: when a required chart family or the renderer is missing.
SCATTER_MODEL_PROBE_SCRIPT = """
async (url) => {
  const entry = await import(url);
  const probe = {
    initError: null,
    painter: null,
    series: null,
    grid: null,
    tooltip: null,
  };
  let chart;
  try {
    chart = entry.init(null, null, { renderer: "svg", ssr: true, width: 1, height: 1 });
  } catch (raised) {
    probe.initError = raised instanceof Error ? raised.message : String(raised);
    return probe;
  }
  try {
    probe.painter = chart.getZr().painter ? chart.getZr().painter.type : null;
    chart.setOption({
      xAxis: { type: "category", data: ["alpha", "beta"] },
      yAxis: { type: "value" },
      tooltip: { show: true },
      series: [{ type: "scatter", data: [[0, 1], [1, 2]] }],
    });
    const model = chart.getModel();
    probe.series = model.getSeries().map((item) => item.subType).sort();
    probe.grid = Boolean(model.getComponent("grid"));
    probe.tooltip = Boolean(model.getComponent("tooltip"));
  } finally {
    chart.dispose();
  }
  return probe;
}
"""


def scatter_model_probe(page: Any) -> dict[str, Any]:
    """Live scatter/grid/tooltip/painter models from the emitted entry's `init`."""
    return page.evaluate(SCATTER_MODEL_PROBE_SCRIPT, therapeutics_entry_url())


def assert_registration_evidence(evidence: dict[str, Any]) -> None:
    """The one registration assertion shared by the positive and negative cases.

    Every required installer is reported individually and none may be missing:
    there is no accepted-missing parameter, so an inactive registration can
    never pass this assertion. The ECharts registry/model must also corroborate
    every entry, including the SVG painter and the Cartesian grid, so no
    generic startup or build failure can pass either.
    """
    assert not evidence.get("missingExport"), "the served entry exposes no registration record"
    installers = evidence["installers"]
    assert set(installers) == set(THERAPEUTICS_REQUIRED_REGISTRATIONS)
    missing = {name for name in THERAPEUTICS_REQUIRED_REGISTRATIONS if not installers[name]}
    if missing:
        # Reject with the exact set of inactive registrations, so the negative
        # controls can assert which registration the assertion rejected.
        raise AssertionError(missing)
    assert "bar" in evidence["series"], evidence
    assert "scatter" in evidence["series"], evidence
    assert evidence["grid"] is True, evidence
    assert evidence["tooltip"] is True, evidence
    assert evidence["painter"] == "svg", evidence


def test_the_served_entry_registers_all_five_modules_on_the_ordinary_page(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """AC9: the actual manifest entry registers all five on the detail page.

    The page runs the entry from the committed checkout build, the same bytes
    the image suite compares with the rebuilt installed image. The evidence is
    read from that already-evaluated module, so a conditional `use()` the
    ordinary page skips cannot claim a registration.
    """
    bundle = therapeutics_bundle()
    entry_url = therapeutics_entry_url()
    assert entry_url == bundle["entry_url"]
    page = page_for(browser, open_page, "light", viewport={"width": 1440, "height": 900})
    response = page.goto(f"{live_server}/therapeutics/adalimumab", wait_until="load")
    assert response is not None and response.status == 200
    page.wait_for_function("() => document.documentElement.dataset.therapeuticsEnhanced === 'true'")
    assert entry_url in page.content()

    evidence = registration_evidence(page)
    assert_registration_evidence(evidence)
    assert evidence["installers"] == {name: True for name in THERAPEUTICS_REQUIRED_REGISTRATIONS}
    page.close()


@pytest.mark.parametrize("control", sorted(REGISTRATION_CONTROLS))
def test_conditional_registration_production_control_is_rejected(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot, control: str
) -> None:
    """Each pinned production control is rejected for its own missing installer.

    The control keeps the installer in the emitted inventory but registers it
    only when `typeof document === "undefined"` or an unset dataset flag is
    true, so it is inactive on the ordinary page while the Node build stage (no
    document) still sees it. The ordinary detail page is served unchanged; only
    the entry response is the production variant.

    The very same positive assertion runs on the control's evidence with no
    expected-missing override, and it must reject for exactly that one
    registration. The other four installers and the observable registry/model
    corroboration are asserted independently, so a generic navigation, startup
    or build failure cannot pass. For BarChart the combined chart aborts before
    reporting unaffected models, so a separate scatter-only chart built with the
    emitted entry's own `init` verifies the live scatter, simple-grid, tooltip
    and painter models instead of its default-false readings. For SVGRenderer no
    chart instance can exist without a renderer, so that limitation is recorded
    and the four executed-installer records plus the targeted rejection stand.
    """
    target = REGISTRATION_CONTROLS[control]
    directory = REGISTRATION_FIXTURES / control
    metadata = json.loads((directory / "control.json").read_text())
    assert metadata["registration"] == target
    assert metadata["condition"] == "document-undefined"
    assert metadata["nodeFalsePass"] is True

    # The installer stays in the emitted inventory; presence is not evidence.
    inventory = json.loads((directory / "modules.json").read_text())
    for installer in inventory["requiredModules"]:
        assert installer in inventory["modules"], (control, installer)

    body = gzip.decompress((directory / "entry.js.gz").read_bytes())
    assert len(body) == metadata["entryBytes"]
    assert hashlib.sha256(body).hexdigest() == metadata["entrySha256"]

    # The served page keeps pointing at the one manifest-selected entry; the
    # control only replaces the bytes that URL returns.
    bundle = therapeutics_bundle()
    entry_url = therapeutics_entry_url()
    assert entry_url == bundle["entry_url"]

    page = page_for(browser, open_page, "light", viewport={"width": 1440, "height": 900})
    page_errors: list[str] = []
    entry_requests: list[str] = []

    def serve_control(route: Any) -> None:
        entry_requests.append(route.request.url)
        route.fulfill(status=200, content_type="text/javascript; charset=utf-8", body=body)

    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.route(f"**{entry_url}", serve_control)

    response = page.goto(f"{live_server}/therapeutics/adalimumab", wait_until="load")
    assert response is not None and response.status == 200
    # The negative reaches the same ordinary detail page, loads that page's
    # single manifest entry and executes its progressive enhancement.
    assert page.locator("#panel-e1").is_visible()
    assert page.locator("#panel-e2").is_visible()
    page.wait_for_function("() => document.documentElement.dataset.therapeuticsEnhanced === 'true'")
    assert entry_url in page.content()
    assert entry_requests, "the ordinary page never requested the manifest entry"
    requested = {url.split("?", 1)[0] for url in entry_requests}
    assert all(url.endswith(entry_url) for url in requested), requested
    assert page_errors == []

    evidence = registration_evidence(page)
    # The other four registrations are recorded active on this same page.
    assert set(evidence["installers"]) == set(THERAPEUTICS_REQUIRED_REGISTRATIONS)
    assert evidence["installers"] == {
        name: name != target for name in THERAPEUTICS_REQUIRED_REGISTRATIONS
    }
    # Independent registry/model corroboration of the untouched registrations.
    registry = CONTROL_REGISTRY[control]
    if control == "bar":
        # Missing BarChart aborts the combined evidence chart before it reports
        # the other models; its default-false readings are not evidence. What
        # is observable there is the abort and the still-registered painter.
        assert evidence.get("error") is not None, evidence
        assert evidence["painter"] == registry["painter"], evidence
        # A separate scatter-only chart on this same ordinary page, built with
        # the emitted module's own `init`, activates no bar series and still
        # resolves live scatter, simple-grid, tooltip and SVG painter models.
        probe = scatter_model_probe(page)
        assert probe["initError"] is None, probe
        assert probe["painter"] == "svg", probe
        assert probe["series"] == ["scatter"], probe
        assert probe["grid"] is True, probe
        assert probe["tooltip"] is True, probe
    elif control == "svg":
        # Missing SVGRenderer aborts the combined evidence chart before it
        # reports any model, and no painter can exist; the painter's absence
        # is required, its default-false series/grid/tooltip are not evidence.
        assert evidence.get("error") is not None, evidence
        assert evidence["painter"] is registry["painter"], evidence
        # Observed limitation: without the SVG renderer no chart instance can
        # be created on this page (the production build fails while
        # constructing the renderer), so independent live-model inspection is
        # unavailable here without activating another renderer. The four
        # executed-installer records and the targeted rejection below are the
        # corroboration AC9 permits for this control.
        probe = scatter_model_probe(page)
        assert probe["initError"] is not None, probe
        assert probe["painter"] is None, probe
        assert probe["series"] is None, probe
        assert probe["grid"] is None, probe
        assert probe["tooltip"] is None, probe
    else:
        assert evidence["series"] == registry["series"], evidence
        assert evidence["grid"] is registry["grid"], evidence
        assert evidence["tooltip"] is registry["tooltip"], evidence
        assert evidence["painter"] == registry["painter"], evidence
        assert (evidence.get("error") is not None) is registry["error"], evidence

    # The unchanged positive assertion rejects this fixture for exactly the
    # targeted registration; absence is never a passing result.
    with pytest.raises(AssertionError) as rejection:
        assert_registration_evidence(evidence)
    assert rejection.value.args[0] == {target}

    if target == "GridComponent":
        # ScatterChart still installs the transitive simple grid, so the bar and
        # scatter series paint against working Cartesian axes; the explicit
        # GridComponent evidence must reject regardless.
        assert evidence["grid"] is True, evidence
        assert {"bar", "scatter"} <= set(evidence["series"]), evidence
    page.close()


def test_empty_state_resets_and_stays_on_the_same_identity(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """A valid empty year bound is 200 with Reset, never Retry or 404."""
    page = page_for(browser, open_page, "light", viewport={"width": 390, "height": 844})
    response = page.goto(f"{live_server}/therapeutics/adalimumab?year_to=2000", wait_until="load")
    assert response is not None and response.status == 200
    assert page.locator("#therapeutic-empty").is_visible()
    assert page.locator("#therapeutic-reset").is_visible()
    assert page.locator("#recovery-link").count() == 0
    assert "Retry" not in page.locator("main").inner_text()

    with page.expect_navigation(wait_until="load"):
        page.click("#therapeutic-reset")
    assert page.url.endswith("/therapeutics/adalimumab")
    assert page.locator("#therapeutic-ready").is_visible()
    page.close()


def test_native_404_422_and_503_states_expose_named_recovery(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """Unknown, invalid and unavailable states keep the shell and a recovery."""
    page = page_for(browser, open_page, "light", viewport={"width": 390, "height": 844})

    not_found = page.goto(f"{live_server}/therapeutics/unknown-molecule", wait_until="load")
    assert not_found is not None and not_found.status == 404
    assert page.locator("#recovery-link").inner_text().strip() == (
        "Back to the therapeutic directory"
    )
    assert page.locator("#context-notice").is_visible()
    assert_no_horizontal_scroll(layout(page), "therapeutic 404")

    invalid = page.goto(f"{live_server}/therapeutics/adalimumab?baseline=0", wait_until="load")
    assert invalid is not None and invalid.status == 422
    assert page.locator("#therapeutic-reset").inner_text().strip() == "Reset"
    assert page.locator('[data-invalid-field="baseline"]').count() == 1
    assert page.locator("#invalid-fields").inner_text().strip() == "baseline"
    page.close()


def test_unavailable_snapshot_renders_retry(
    browser: Any, open_page: Any, live_server: str, unavailable: None
) -> None:
    """A failed shared snapshot gives 503 with Retry on both HTML routes."""
    page = page_for(browser, open_page, "light", viewport={"width": 390, "height": 844})
    for path in ("/therapeutics", "/therapeutics/adalimumab"):
        response = page.goto(f"{live_server}{path}", wait_until="load")
        assert response is not None and response.status == 503, path
        assert page.locator("#recovery-link").inner_text().strip() == "Retry"
        assert page.locator("#context-notice").is_visible()
    page.close()


# ---------------------------------------------------------------------------
# Rework regressions: real 44 x 44 hit areas, keyboard and touch at 390 px
# ---------------------------------------------------------------------------

PHONE = {"width": 390, "height": 844}
MIN_TOUCH = 44.0 - 0.5  # tolerate device-pixel rounding of a real 44 px box


def _boxes(page: Any, selector: str) -> list[dict[str, Any]]:
    return page.evaluate(
        """(selector) => [...document.querySelectorAll(selector)].map((el) => {
            const rect = el.getBoundingClientRect();
            return {
                text: (el.textContent || '').trim().slice(0, 32),
                left: rect.left,
                top: rect.top,
                right: rect.right,
                bottom: rect.bottom,
                width: rect.width,
                height: rect.height,
            };
        })""",
        selector,
    )


def _assert_hit_areas(page: Any, selector: str) -> None:
    boxes = _boxes(page, selector)
    assert boxes, f"no rendered element for {selector}"
    for box in boxes:
        assert box["width"] >= MIN_TOUCH and box["height"] >= MIN_TOUCH, (
            selector,
            box,
        )


def _assert_disjoint(page: Any, selector: str) -> None:
    """No two targets of one class may overlap at 390 px."""
    boxes = _boxes(page, selector)
    for index, first in enumerate(boxes):
        for second in boxes[index + 1 :]:
            overlap_x = min(first["right"], second["right"]) - max(first["left"], second["left"])
            overlap_y = min(first["bottom"], second["bottom"]) - max(first["top"], second["top"])
            assert overlap_x <= 0.5 or overlap_y <= 0.5, (selector, first, second)


@pytest.fixture
def root_cohorts(monkeypatch: pytest.MonkeyPatch, snapshot: Snapshot) -> list[Cohort]:
    """Serve three cohorts whose INNs resolve in the controlled identity index."""
    cohorts = [
        Cohort(
            row_id="CT0001_A1_001",
            trial_id="CT0001",
            inn_name="Adalimumab",
            indication_category="Inflammation",
            route="Subcutaneous",
            n_analyzed=100,
            n_ada_positive=5,
            ada_frequency_percent=5.0,
        ),
        Cohort(
            row_id="CT0002_A1_001",
            trial_id="CT0002",
            inn_name="Beta",
            indication_category="Inflammation",
            route="Subcutaneous",
            n_analyzed=80,
            n_ada_positive=4,
            ada_frequency_percent=5.0,
        ),
        Cohort(
            row_id="CT0003_A1_001",
            trial_id="CT0003",
            inn_name="Zeta",
            indication_category="Inflammation",
            route="Subcutaneous",
            n_analyzed=60,
            n_ada_positive=3,
            ada_frequency_percent=5.0,
        ),
    ]
    monkeypatch.setitem(
        app_module.app.dependency_overrides, app_module.get_cohorts, lambda: cohorts
    )
    return cohorts


def test_every_phone_control_and_link_reaches_a_real_44_pixel_target(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """Directory controls, results, labels, chips and recovery are 44 x 44 at 390."""
    page = page_for(browser, open_page, "light", viewport=PHONE)

    page.goto(f"{live_server}/therapeutics", wait_until="load")
    for selector in (
        "#primary-navigation a",
        "#directory-search input",
        "#directory-search button",
        "#directory-clear",
        "#directory-results a",
    ):
        _assert_hit_areas(page, selector)
    assert_no_horizontal_scroll(layout(page), "directory 44 px targets")
    page.close()

    page = page_for(browser, open_page, "light", viewport=PHONE)
    page.goto(
        f"{live_server}/therapeutics/adalimumab"
        "?product=PR_0003&baseline=1&year_from=2019&year_to=2021",
        wait_until="load",
    )
    assert page.locator("#exploratory-banner").is_visible()
    for selector in (
        "#primary-navigation a",
        "#therapeutic-search input",
        "#therapeutic-search button",
        "#therapeutic-filters select",
        "#therapeutic-filters input[type=number]",
        "#therapeutic-filters button",
        ".filter-check",
        "#active-filters .filter-chip",
        "#therapeutic-filters .reset-link",
    ):
        _assert_hit_areas(page, selector)
    assert_no_horizontal_scroll(layout(page), "detail 44 px targets")
    page.close()

    page = page_for(browser, open_page, "light", viewport=PHONE)
    page.goto(f"{live_server}/therapeutics/adalimumab?year_to=2000", wait_until="load")
    _assert_hit_areas(page, "#therapeutic-reset")
    assert page.locator("#exploratory-banner").is_visible()
    page.close()

    page = page_for(browser, open_page, "light", viewport=PHONE)
    not_found = page.goto(f"{live_server}/therapeutics/unknown-molecule", wait_until="load")
    assert not_found is not None and not_found.status == 404
    _assert_hit_areas(page, "#recovery-link")
    page.close()


def test_phone_keyboard_activates_a_directory_result(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """A keyboard user can Tab to a result and Enter follows it to the detail page."""
    page = page_for(browser, open_page, "light", viewport=PHONE)
    page.goto(f"{live_server}/therapeutics", wait_until="load")
    focus_by_keyboard(page, "#directory-results a:first-child")
    with page.expect_navigation(wait_until="load"):
        page.keyboard.press("Enter")
    assert page.url.endswith("/therapeutics/adalimumab")
    assert page.locator("#therapeutic-name").inner_text().strip() == "Adalimumab"
    page.close()


def test_phone_touch_removes_the_year_chip_and_clears_the_banner(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """A real touch tap on the range chip drops both bounds and the R11 banner."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/adalimumab?year_to=2021", wait_until="load")
    assert page.locator("#exploratory-banner").is_visible()
    chip = page.locator('#active-filters .filter-chip[data-filter="year"]')
    assert chip.count() == 1
    _assert_hit_areas(page, '#active-filters .filter-chip[data-filter="year"]')

    with page.expect_navigation(wait_until="load"):
        chip.tap(position={"x": 2, "y": 2})
    assert page.url.endswith("/therapeutics/adalimumab")
    assert page.locator("#exploratory-banner").count() == 0
    assert page.locator("#therapeutic-ready").is_visible()
    page.close()


# ---------------------------------------------------------------------------
# Round-3 regressions: root evidence links, checkbox targets, blank search
# ---------------------------------------------------------------------------


def test_root_evidence_link_is_a_real_44_pixel_touch_target(
    browser: Any, open_page: Any, live_server: str, root_cohorts: list[Cohort]
) -> None:
    """Each root evidence link is 44 x 44, disjoint, and follows its own INN."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    response = page.goto(f"{live_server}/cohorts", wait_until="load")
    assert response is not None and response.status == 200

    links = page.locator("a.inn-evidence-link")
    assert links.count() == 3
    assert [text.strip() for text in links.all_inner_texts()] == [
        "Adalimumab",
        "Beta",
        "Zeta",
    ]
    _assert_hit_areas(page, "a.inn-evidence-link")
    _assert_disjoint(page, "a.inn-evidence-link")
    rows = sorted(_boxes(page, "a.inn-evidence-link"), key=lambda box: box["top"])
    for upper, lower in zip(rows, rows[1:], strict=False):
        assert upper["bottom"] <= lower["top"] + 0.5, (upper, lower)

    first = links.first
    box = first.bounding_box()
    assert box is not None and box["height"] >= MIN_TOUCH and box["width"] >= MIN_TOUCH
    with page.expect_navigation(wait_until="load"):
        first.tap(position={"x": 2, "y": 2})
    assert page.url.endswith("/therapeutics/adalimumab")
    assert page.locator("#therapeutic-name").inner_text().strip() == "Adalimumab"
    assert_no_horizontal_scroll(layout(page), "root evidence link")
    page.close()


def test_checkbox_label_is_one_contiguous_44_pixel_toggle_target(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """Each checkbox sits in one 44 x 44 label target that toggles it from any edge."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/adalimumab", wait_until="load")

    labels = page.locator("label.filter-check")
    assert labels.count() == 2
    _assert_hit_areas(page, "label.filter-check")
    _assert_disjoint(page, "label.filter-check")

    for index, control in ((0, "#filter-baseline"), (1, "#filter-hide-small")):
        label = labels.nth(index)
        box = label.bounding_box()
        assert box is not None, control
        checkbox = page.locator(control)
        inner = checkbox.bounding_box()
        assert inner is not None, control
        # The visible box may be smaller, but it lies inside the single target.
        assert inner["x"] >= box["x"] - 0.5 and inner["y"] >= box["y"] - 0.5, control
        assert inner["x"] + inner["width"] <= box["x"] + box["width"] + 0.5, control
        assert inner["y"] + inner["height"] <= box["y"] + box["height"] + 0.5, control

        # A touch at the checkbox-side edge toggles this control and no other.
        label.tap(position={"x": 2, "y": 2})
        assert checkbox.is_checked(), control
        # A touch at the far text edge toggles it back.
        label.tap(position={"x": box["width"] - 2, "y": box["height"] / 2})
        assert not checkbox.is_checked(), control
        # The visible checkbox itself stays operable.
        checkbox.tap()
        assert checkbox.is_checked(), control
        # And the keyboard toggles the same control.
        page.focus(control)
        page.keyboard.press("Space")
        assert not checkbox.is_checked(), control

    assert page.url.endswith("/therapeutics/adalimumab")
    page.close()


def test_directory_result_and_recovery_links_are_real_touch_targets(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """A directory result and a 404 recovery link follow an edge tap at 390 px."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)

    page.goto(f"{live_server}/therapeutics", wait_until="load")
    page.wait_for_function("() => document.fonts.status === 'loaded'", timeout=5000)
    _assert_hit_areas(page, "#directory-results a")
    _assert_disjoint(page, "#directory-results a")
    first = page.locator("#directory-results a").first
    box = first.bounding_box()
    assert box is not None and box["width"] >= MIN_TOUCH and box["height"] >= MIN_TOUCH
    with page.expect_navigation(wait_until="load"):
        first.tap(position={"x": box["width"] - 2, "y": box["height"] - 2})
    assert page.url.endswith("/therapeutics/adalimumab")
    assert page.locator("#therapeutic-name").inner_text().strip() == "Adalimumab"

    not_found = page.goto(f"{live_server}/therapeutics/unknown-molecule", wait_until="load")
    assert not_found is not None and not_found.status == 404
    recovery = page.locator("#recovery-link")
    _assert_hit_areas(page, "#recovery-link")
    box = recovery.bounding_box()
    assert box is not None and box["width"] >= MIN_TOUCH and box["height"] >= MIN_TOUCH
    with page.expect_navigation(wait_until="load"):
        recovery.tap(position={"x": 2, "y": 2})
    assert page.url.endswith("/therapeutics")
    assert page.locator("#directory-results a").count() == 3
    page.close()


def _allow_same_origin_redirects(page: Any, live_server: str) -> None:
    """Let the browser follow the same-origin directory canonicalisation redirect.

    The shared loopback guard aborts every redirect so a test can never leave
    the controlled origin. Form canonicalisation is a real 303 to the same
    origin, so this page-level handler continues only an exact-loopback
    `/therapeutics?...` request; every other request still falls back to the
    guard, and the redirect target is re-checked by that guard.
    """
    pattern = re.compile(r".*/therapeutics\?.*")

    def handler(route: Any) -> None:
        if not is_exact_loopback(route.request.url, live_server):
            route.abort()
            return
        route.continue_()

    page.route(pattern, handler)


def test_blank_search_on_both_forms_lands_on_the_bare_directory(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """Blank or whitespace-only searches on both forms land on `/therapeutics`."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    _allow_same_origin_redirects(page, live_server)

    page.goto(f"{live_server}/therapeutics", wait_until="load")
    page.fill("#directory-q", "   ")
    with page.expect_navigation(wait_until="load"):
        page.click("#directory-search button")
    assert page.url == f"{live_server}/therapeutics"
    assert page.evaluate("() => window.location.search") == ""
    assert page.locator("#directory-results a").count() == 3

    page.goto(f"{live_server}/therapeutics/adalimumab", wait_until="load")
    page.fill("#therapeutic-search-q", "  ")
    with page.expect_navigation(wait_until="load"):
        page.click("#therapeutic-search button")
    assert page.url == f"{live_server}/therapeutics"
    assert page.evaluate("() => window.location.search") == ""

    # A nonblank search is preserved, not canonicalised away.
    page.fill("#directory-q", " HUMIRA ")
    with page.expect_navigation(wait_until="load"):
        page.click("#directory-search button")
    assert page.evaluate(
        "() => Object.fromEntries(new URLSearchParams(window.location.search))"
    ) == {"q": " HUMIRA "}
    assert page.locator("#directory-results a").all_inner_texts() == ["Adalimumab"]
    page.close()


# ---------------------------------------------------------------------------
# Review round 1: labelled stacked cells, 44 px targets and no nested overflow
# ---------------------------------------------------------------------------


def test_phone_evidence_panels_label_each_stacked_cell_and_keep_44px_targets(
    browser: Any, open_page: Any, live_server: str, snapshot: Snapshot
) -> None:
    """Every stacked value keeps a visible label, controls keep 44 px, no nested overflow."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    response = page.goto(f"{live_server}/therapeutics/adalimumab?baseline=1", wait_until="load")
    assert response is not None and response.status == 200

    probe = page.evaluate(
        """() => {
            const rate = document.querySelector(
                '.e2-cohorts .cohort-row td[data-label="ADA frequency at a timepoint"]');
            const category = document.querySelector('#panel-e1 tbody th[data-label="Product"]');
            const rateLabel = getComputedStyle(rate, '::before');
            return {
                rateLabel: rateLabel.content,
                rateDisplay: rateLabel.display,
                categoryLabel: getComputedStyle(category, '::before').content,
                headerDisplay: getComputedStyle(
                    document.querySelector('.e2-cohorts thead')).display,
            };
        }"""
    )
    assert "ADA frequency at a timepoint" in probe["rateLabel"]
    assert probe["rateDisplay"] != "none"
    assert "Category" in probe["categoryLabel"] or "Product" in probe["categoryLabel"]
    assert probe["headerDisplay"] == "none"

    timepoint_names = page.locator(".timepoints > summary").all_inner_texts()
    e7_names = page.locator(".e7-source > summary").all_inner_texts()
    assert len(set(timepoint_names)) == len(timepoint_names)
    assert len(set(e7_names)) == len(e7_names)
    for name in timepoint_names + e7_names:
        assert "CT" in name and "cohort" in name
        assert "/" in name
        assert "therapeutic exposed" in name or "therapeutic-naive baseline" in name

    for selector in (
        ".timepoints > summary",
        ".e7-source > summary",
        ".why-view > summary",
        "a.e1-relation-link",
        "a.cohort-source-link",
    ):
        _assert_hit_areas(page, selector)

    def nested_overflow() -> list[Any]:
        return page.evaluate(
            """() => [...document.querySelectorAll('.evidence-table, .timepoint-table')]
                .filter((el) => el.scrollWidth > el.clientWidth + 1)
                .map((el) => [el.id || el.className, el.scrollWidth, el.clientWidth])"""
        )

    assert nested_overflow() == []
    assert_no_horizontal_scroll(layout(page), "detail evidence panels")
    for index in range(page.locator(".timepoints > summary").count()):
        page.locator(".timepoints > summary").nth(index).click()
    for index in range(page.locator(".e7-source > summary").count()):
        page.locator(".e7-source > summary").nth(index).click()

    unlabelled = page.evaluate(
        """() => {
                const selectors = [
                    '.evidence-table td[data-label]',
                    '.evidence-table tbody th[data-label]',
                    '.timepoint-table td[data-label]',
                ].join(',');
                return [...document.querySelectorAll(selectors)]
                    .filter((el) => {
                        const label = getComputedStyle(el, '::before').content;
                        return label === 'none' || label === 'normal' || label === '';
                    }).length;
            }"""
    )
    assert unlabelled == 0
    assert nested_overflow() == []
    assert_no_horizontal_scroll(layout(page), "detail expanded evidence")
    page.close()


# ---------------------------------------------------------------------------
# Review round 2: actual browser-accessible names
# ---------------------------------------------------------------------------


def test_accessible_names_identify_panels_and_distinguish_full_cohort_keys(
    browser: Any, open_page: Any, live_server: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Chromium computes panel-specific Why names and full cohort-key names."""
    from playwright.sync_api import expect as expect_locator

    value = Snapshot(
        dataset_version="1.0.0",
        source_commit=PINNED_COMMIT,
        rows=(
            make_row(
                1,
                "Adalimumab",
                "PR_0003",
                "HUMIRA",
                trial_id="CT0002",
                arm="A1",
                target="Anti-Adalimumab Antibodies",
                indication="Cancer and neoplasms",
            ),
            make_row(
                2,
                "Adalimumab",
                "PR_0003",
                "HUMIRA",
                trial_id="CT0002",
                arm="A1",
                target="Anti-Drug Antibodies",
                indication="Inflammation",
            ),
            make_row(
                3,
                "Adalimumab",
                "PR_0003",
                "HUMIRA",
                trial_id="CT0002",
                arm="A1",
                target="Anti-Adalimumab Antibodies",
                exposure="Therapeutic Naive",
            ),
        ),
        controlled_values={},
        column_definitions={},
    )
    monkeypatch.setattr(app_module, "_verified_v2_snapshot", lambda: value)

    page = page_for(browser, open_page, "light", viewport={"width": 390, "height": 844})
    page.goto(f"{live_server}/therapeutics/adalimumab?baseline=1", wait_until="load")

    panels = {
        "e1": "Why this view? Panel E1 identity and relations",
        "e2": "Why this view? Panel E2 cohorts and timepoints",
        "e3": "Why this view? Panel E3 exposed and therapeutic-naive baseline",
        "e5": "Why this view? Panel E5 indication categories",
        "e7": "Why this view? Panel E7 other immunogenicity evidence",
    }
    for panel, name in panels.items():
        expect_locator(page.locator(f"#why-{panel} > summary")).to_have_accessible_name(name)

    for selector in (".timepoints > summary", ".e7-source > summary"):
        summaries = page.locator(selector)
        assert summaries.count() == 3
        names = []
        for index in range(summaries.count()):
            summary = summaries.nth(index)
            visible = summary.inner_text().strip()
            # The browser-computed accessible name equals the visible wording,
            # which carries the complete trial/arm/ADA-target key and partition.
            expect_locator(summary).to_have_accessible_name(visible)
            assert "CT0002" in visible and "A1" in visible
            assert "therapeutic exposed" in visible or "therapeutic-naive baseline" in visible
            names.append(visible)
        assert len(set(names)) == 3
        assert any("Anti-Adalimumab Antibodies" in name for name in names)
        assert any("Anti-Drug Antibodies" in name for name in names)
    page.close()


def test_fig1c_example_links_are_44_px_and_activate_by_touch_and_keyboard(
    browser: Any, open_page: Any, live_server: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A foreign Figure 1C reference is a real 44 px target that activates both ways."""
    value = Snapshot(
        dataset_version="1.0.0",
        source_commit=PINNED_COMMIT,
        rows=(
            make_row(1, "Adalimumab", "PR_0003", "HUMIRA", x=2, n=20),
            make_row(
                2,
                "Brolucizumab",
                "PR_0080",
                "BEOVU",
                x=1,
                n=3,
                trial_id="CT0065",
                exposure="Therapeutic Naive",
            ),
        ),
        controlled_values={},
        column_definitions={},
    )
    monkeypatch.setattr(app_module, "_verified_v2_snapshot", lambda: value)

    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/adalimumab", wait_until="load")
    assert_no_horizontal_scroll(layout(page), "fig1c 44 px targets")

    link = page.locator('a.fig1c-detail-link[href="/therapeutics/brolucizumab?baseline=1"]')
    assert link.count() == 1
    # The Adalimumab page shows the reference by name only.
    block = page.locator("#e3-fig1c").inner_text()
    assert "Brolucizumab" in block
    assert "1 / 3" not in block

    _assert_hit_areas(page, "a.fig1c-detail-link")

    with page.expect_navigation(wait_until="load"):
        link.tap()
    assert page.url.endswith("/therapeutics/brolucizumab?baseline=1")

    page.go_back(wait_until="load")
    focus_by_keyboard(page, "a.fig1c-detail-link", limit=200)
    with page.expect_navigation(wait_until="load"):
        page.keyboard.press("Enter")
    assert page.url.endswith("/therapeutics/brolucizumab?baseline=1")
    page.close()


# ---------------------------------------------------------------------------
# Spec 005 slice 3: E4/E6 native evidence and the shared small-group label
# ---------------------------------------------------------------------------


def pair_browser_snapshot() -> Snapshot:
    """One reference/biosimilar INN with a mixed and an all-small trial."""
    originator = {
        "Therapeutic ID": "PR_0003",
        "Protein Modality": "Protein",
        "Labelled as Biosimilar?": "No",
        "Progeny of": "",
    }
    biosimilar = {
        "Therapeutic ID": "PR_0004",
        "Protein Modality": "Protein",
        "Labelled as Biosimilar?": "Yes",
        "Progeny of": "PR_0003",
    }

    def row(
        index: int, trial: str, arm: str, product: str, route: str, x: int, n: int
    ) -> ProjectedRow:
        return make_row(
            index,
            "Pairmab",
            product,
            "Pair brand",
            trial_id=trial,
            arm=arm,
            route=route,
            x=x,
            n=n,
            therapeutic=originator if product == "PR_0003" else biosimilar,
        )

    return Snapshot(
        dataset_version="1.0.0",
        source_commit=PINNED_COMMIT,
        rows=(
            row(1, "CT0100", "A1", "PR_0003", "Subcutaneous", 2, 20),
            row(2, "CT0100", "A2", "PR_0004", "Subcutaneous", 3, 9),
            row(3, "CT0100", "A3", "PR_0003", "Intravenous", 1, 10),
            row(4, "CT0100", "A4", "PR_0004", "Intravenous", 2, 9),
            row(5, "CT0200", "A1", "PR_0003", "Subcutaneous", 1, 9),
            row(6, "CT0200", "A2", "PR_0004", "Subcutaneous", 2, 8),
            row(7, "CT0200", "A3", "PR_0003", "Intravenous", 1, 9),
            row(8, "CT0200", "A4", "PR_0004", "Intravenous", 2, 8),
            row(9, "CT0300", "A1", "PR_0003", "Subcutaneous", 10, 100),
        ),
        controlled_values={},
        column_definitions={},
    )


@pytest.fixture
def paired_snapshot(monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    value = pair_browser_snapshot()
    monkeypatch.setattr(app_module, "_verified_v2_snapshot", lambda: value)
    return value


def test_e4_e6_render_pairs_modes_and_the_shared_small_label(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """E4 pairs, E6 C4 reuse and the single shared label are server-rendered."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    response = page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    assert response is not None and response.status == 200

    assert page.locator("#panel-e4").is_visible()
    assert page.locator("#e4-pairs").is_visible()
    assert page.locator("#e4-pairs tbody tr").count() == 8
    assert page.locator("#panel-e6").is_visible()
    assert page.locator("#e6-contrasts tbody tr").count() == 2

    # Both arms expose their own x / n and a real source link.
    assert page.locator("#e4-pairs .e4-product").count() == 16
    assert page.locator("#e4-pairs .e4-arm-id").count() == 16
    assert page.locator("#e4-pairs .zero-reference").count() == 8
    assert page.locator('#e4-head-to-head-tier[data-tier="within-trial contrast"]').count() == 1
    assert "2 / 20" in page.locator("#e4-pairs").inner_text()
    assert "3 / 9" in page.locator("#e4-pairs").inner_text()

    # The shared label appears once, only for the all-small trial, with the
    # same visible and accessible text used by the overview C4 list.
    labels = page.locator("#e6-contrasts .small-group-label")
    assert labels.count() == 1
    assert labels.inner_text().strip() == "Small cohorts (all arms n < 10)"
    assert page.locator('#e6-tier[data-tier="within-trial contrast"]').count() == 1
    assert page.locator("#e6-contrasts .e6-arm-id").count() == 8
    assert page.locator("#e6-contrasts .zero-reference").count() == 2
    rows = page.locator("#e6-contrasts tbody tr")
    assert rows.nth(0).get_attribute("data-all-arms-small") == "false"
    assert rows.nth(1).get_attribute("data-all-arms-small") == "true"

    _assert_hit_areas(page, "#e4-pairs a")
    _assert_hit_areas(page, "#e6-contrasts a")
    assert_no_horizontal_scroll(layout(page), "therapeutic E4/E6 detail")


def _assert_e4_mode_content(page: Any, mode: str) -> None:
    """The canonical URL and the visible E4 subsections agree with the mode."""
    assert page.locator("#e4-mode").get_attribute("data-mode") == mode
    assert page.locator(f"#filter-comparison-{mode}").is_checked()
    assert page.locator('input[name="comparison"]:checked').count() == 1
    if mode == "originator-only":
        assert page.locator("#e4-head-to-head").count() == 0
        assert page.locator("#e4-originator").is_visible()
    elif mode == "head-to-head":
        assert page.locator("#e4-pairs").is_visible()
        assert page.locator("#e4-originator").count() == 0
    else:
        assert page.locator("#e4-pairs").is_visible()
        assert page.locator("#e4-originator").is_visible()
    assert page.locator("#panel-e6").is_visible()


def _submit_and_land_mode(page: Any, live_server: str, mode: str, activate: Any) -> None:
    """Submit the real control and let the app's canonical redirect complete.

    The shared loopback guard refuses every redirect before egress, because it
    must never follow one to a second origin. This test-local route forwards
    only the app's own canonical redirect for the form request and verifies the
    target stays on the exact loopback origin; the guard still vets the
    followed request. The submission and the redirect are the real application
    response, not a direct navigation.
    """
    canonical = "/therapeutics/pairmab" + ("" if mode == "both" else f"?comparison={mode}")
    pattern = f"{live_server}/therapeutics/pairmab*"

    def forward(route: Any) -> None:
        url = route.request.url
        if not url.startswith(live_server + "/therapeutics/pairmab"):
            route.abort()
            return
        response = route.fetch(max_redirects=0)
        location = response.headers.get("location")
        if 300 <= response.status < 400 and location:
            target = urljoin(live_server + "/", location)
            assert target.startswith(live_server + "/"), target
            route.fulfill(
                status=response.status,
                headers={"location": target},
            )
            return
        route.fulfill(response=response)

    page.context.route(pattern, forward)
    try:
        with page.expect_navigation(wait_until="load"):
            activate()
    finally:
        page.context.unroute(pattern, forward)
    assert page.url.endswith(canonical)


def test_e4_mode_control_operates_and_submits_by_keyboard(
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
) -> None:
    """All three E4 modes are chosen and submitted through real keys."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    for mode, index in (("both", 0), ("head-to-head", 1), ("originator-only", 2)):
        page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
        page.locator("#filter-comparison-both").focus()
        for _ in range(index):
            page.keyboard.press("ArrowRight")
        assert page.locator(f"#filter-comparison-{mode}").is_checked()
        # Tab moves from the checked radio of the group to the submit button.
        page.keyboard.press("Tab")
        assert page.evaluate("() => document.activeElement && document.activeElement.id") == (
            "e4-mode-submit"
        )
        if mode == "both":
            # Owner sequencing: the unchanged default Apply adds no history entry,
            # and the real activation still completes on the rendered page.
            history_before = page.evaluate("() => history.length")
            before_url = page.url
            page.keyboard.press("Enter")
            page.wait_for_function(
                "() => document.getElementById('charts-status')"
                "?.textContent.includes('No filter change')"
            )
            assert page.url == before_url
            assert page.evaluate("() => history.length") == history_before
            _assert_e4_mode_content(page, "both")
        else:
            _submit_and_land_mode(page, live_server, mode, lambda: page.keyboard.press("Enter"))
            _assert_e4_mode_content(page, mode)

    # Reload keeps the submitted mode; native no-op history stays a Slice 6
    # deferral.
    assert page.url.endswith("/therapeutics/pairmab?comparison=originator-only")
    page.reload(wait_until="load")
    assert page.url.endswith("/therapeutics/pairmab?comparison=originator-only")
    _assert_e4_mode_content(page, "originator-only")


def test_e4_mode_control_operates_and_submits_by_touch(
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
) -> None:
    """All three E4 modes are chosen by touch and submitted by touch."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    for mode in ("both", "head-to-head", "originator-only"):
        page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
        label = page.locator(f'label[for="filter-comparison-{mode}"]')
        box = label.bounding_box()
        assert box is not None and box["height"] >= MIN_TOUCH and box["width"] >= MIN_TOUCH
        # A real touch on the mode label selects that radio, not a scripted
        # select_option() call.
        label.tap()
        assert page.locator(f"#filter-comparison-{mode}").is_checked()
        submit = page.locator("#e4-mode-submit")
        submit_box = submit.bounding_box()
        assert submit_box is not None and submit_box["height"] >= MIN_TOUCH
        if mode == "both":
            history_before = page.evaluate("() => history.length")
            before_url = page.url
            submit.tap()
            page.wait_for_function(
                "() => document.getElementById('charts-status')"
                "?.textContent.includes('No filter change')"
            )
            assert page.url == before_url
            assert page.evaluate("() => history.length") == history_before
            _assert_e4_mode_content(page, "both")
        else:
            _submit_and_land_mode(page, live_server, mode, lambda submit=submit: submit.tap())
            _assert_e4_mode_content(page, mode)


def test_e4_mode_history_restores_url_mode_subsections_and_control(
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
) -> None:
    """Back, Forward and reload keep URL, mode, subsections and control in step."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _assert_e4_mode_content(page, "both")

    def submit(mode: str) -> None:
        page.locator(f'label[for="filter-comparison-{mode}"]').tap()
        assert page.locator(f"#filter-comparison-{mode}").is_checked()
        submit_button = page.locator("#e4-mode-submit")
        _submit_and_land_mode(page, live_server, mode, lambda: submit_button.tap())

    submit("head-to-head")
    submit("originator-only")

    page.reload(wait_until="load")
    assert page.url.endswith("/therapeutics/pairmab?comparison=originator-only")
    _assert_e4_mode_content(page, "originator-only")

    page.go_back(wait_until="load")
    assert page.url.endswith("/therapeutics/pairmab?comparison=head-to-head")
    _assert_e4_mode_content(page, "head-to-head")

    page.go_back(wait_until="load")
    assert page.url.endswith("/therapeutics/pairmab")
    _assert_e4_mode_content(page, "both")

    page.go_forward(wait_until="load")
    assert page.url.endswith("/therapeutics/pairmab?comparison=head-to-head")
    _assert_e4_mode_content(page, "head-to-head")

    page.go_forward(wait_until="load")
    assert page.url.endswith("/therapeutics/pairmab?comparison=originator-only")
    _assert_e4_mode_content(page, "originator-only")

    page.go_back(wait_until="load")
    assert page.url.endswith("/therapeutics/pairmab?comparison=head-to-head")
    page.reload(wait_until="load")
    _assert_e4_mode_content(page, "head-to-head")


def _parse_rgb(value: str) -> dict[str, float]:
    """Parse a computed rgb()/rgba() colour into channels plus alpha."""
    numbers = value[value.index("(") + 1 : value.index(")")].replace("/", ",").split(",")
    return {
        "r": float(numbers[0]),
        "g": float(numbers[1]),
        "b": float(numbers[2]),
        "a": float(numbers[3]) if len(numbers) > 3 and numbers[3].strip() else 1.0,
    }


def _painted_contrast(line: Any) -> float:
    """Contrast of the zero line over the nearest painted ancestor surface."""
    sample = line.evaluate(
        """(el) => {
            const line = getComputedStyle(el).backgroundColor;
            let node = el.parentElement;
            let background = null;
            while (node) {
                const candidate = getComputedStyle(node).backgroundColor;
                if (candidate && candidate !== 'rgba(0, 0, 0, 0)' &&
                    candidate !== 'transparent') {
                    background = candidate;
                    break;
                }
                node = node.parentElement;
            }
            return {line, background};
        }"""
    )
    assert sample["background"] is not None, "no painted surface under the zero line"
    foreground = _parse_rgb(sample["line"])
    background = _parse_rgb(sample["background"])
    if foreground["a"] < 1.0:
        alpha = foreground["a"]
        foreground = {
            "r": foreground["r"] * alpha + background["r"] * (1 - alpha),
            "g": foreground["g"] * alpha + background["g"] * (1 - alpha),
            "b": foreground["b"] * alpha + background["b"] * (1 - alpha),
            "a": 1.0,
        }
    return contrast_ratio(foreground, background)


@pytest.fixture
def equal_rate_snapshot(monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """A pair with an exact zero difference plus a nonzero C4 contrast."""
    originator = {
        "Therapeutic ID": "PR_0003",
        "Protein Modality": "Protein",
        "Labelled as Biosimilar?": "No",
        "Progeny of": "",
    }
    biosimilar = {
        "Therapeutic ID": "PR_0004",
        "Protein Modality": "Protein",
        "Labelled as Biosimilar?": "Yes",
        "Progeny of": "PR_0003",
    }

    def row(
        index: int, trial: str, arm: str, product: str, route: str, x: int, n: int
    ) -> ProjectedRow:
        return make_row(
            index,
            "Pairmab",
            product,
            "Pair brand",
            trial_id=trial,
            arm=arm,
            route=route,
            x=x,
            n=n,
            therapeutic=originator if product == "PR_0003" else biosimilar,
        )

    value = Snapshot(
        dataset_version="1.0.0",
        source_commit=PINNED_COMMIT,
        rows=(
            row(1, "CT0100", "A1", "PR_0003", "Subcutaneous", 5, 50),
            row(2, "CT0100", "A2", "PR_0004", "Subcutaneous", 5, 50),
            row(3, "CT0100", "A3", "PR_0003", "Intravenous", 1, 10),
            row(4, "CT0100", "A4", "PR_0004", "Intravenous", 2, 10),
            row(5, "CT0200", "A1", "PR_0003", "Subcutaneous", 1, 10),
            row(6, "CT0200", "A2", "PR_0004", "Subcutaneous", 2, 10),
            # CT0400 gives E6's own exact-zero route contrast: 10% and 20% on
            # each route place both medians at exactly 15.00%, so the SC minus
            # IV difference is exactly zero without any rounding involved.
            row(7, "CT0400", "A1", "PR_0003", "Subcutaneous", 1, 10),
            row(8, "CT0400", "A2", "PR_0003", "Subcutaneous", 2, 10),
            row(9, "CT0400", "A3", "PR_0003", "Intravenous", 1, 10),
            row(10, "CT0400", "A4", "PR_0003", "Intravenous", 2, 10),
        ),
        controlled_values={},
        column_definitions={},
    )
    monkeypatch.setattr(app_module, "_verified_v2_snapshot", lambda: value)
    return value


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_e4_e6_zero_reference_line_is_painted_and_contrasts(
    browser: Any,
    open_page: Any,
    live_server: str,
    equal_rate_snapshot: Snapshot,
    scheme: str,
) -> None:
    """Every signed difference carries a visible, contrasting zero line."""
    page = page_for(browser, open_page, scheme, viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")

    for selector in ("#e4-pairs .zero-line", "#e6-contrasts .zero-line"):
        lines = page.locator(selector)
        assert lines.count() >= 1, selector
        first = lines.first
        box = first.bounding_box()
        assert box is not None and box["width"] >= 20 and box["height"] >= 2
        assert first.is_visible()
        assert _painted_contrast(first) + 0.01 >= 3.0, selector

    # The equal-rate CT0100 pair still carries the visible zero reference and
    # accessible zero text; the difference itself has no interval.
    zero_row = page.locator('#e4-pairs tr[data-trial-id="CT0100"][data-difference-pp="0"]').first
    assert page.locator('#e4-pairs tr[data-trial-id="CT0100"][data-difference-pp="0"]').count() >= 1
    assert zero_row.locator(".zero-line").is_visible()
    assert zero_row.locator(".zero-reference-text").inner_text().strip() == "0 pp"
    assert zero_row.locator(".e4-difference").inner_text().strip() == "0.00 pp (zero)"
    assert "Wilson" not in zero_row.locator(".e4-difference").inner_text()

    # E6's own exact-zero route contrast is independent of E4's pair: on
    # CT0400 both route medians are 15.00% (10% and 20% per route), so the
    # difference is exactly 0.00 pp before any display rounding. Select that
    # specific row and verify the painted line on the actual table surface,
    # the accessible zero text, and the difference without an interval.
    e6_zero = page.locator('#e6-contrasts tr[data-trial-id="CT0400"]')
    assert e6_zero.count() == 1
    assert e6_zero.get_attribute("data-difference-pp") == "0"
    assert e6_zero.locator('td[data-label="SC median (%)"]').inner_text().strip() == "15.00"
    assert e6_zero.locator('td[data-label="IV median (%)"]').inner_text().strip() == "15.00"
    e6_line = e6_zero.locator(".zero-line")
    assert e6_line.is_visible()
    line_box = e6_line.bounding_box()
    assert line_box is not None and line_box["width"] >= 20 and line_box["height"] >= 2
    assert _painted_contrast(e6_line) + 0.01 >= 3.0
    assert e6_zero.locator(".zero-reference-text").inner_text().strip() == "0 pp"
    assert e6_zero.locator(".e6-difference").inner_text().strip() == "0.00 pp (zero)"
    assert "Wilson" not in e6_zero.locator(".e6-difference").inner_text()


@pytest.fixture
def e8_pair_snapshot(monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Dedicated E8 browser fixture: an E5- and E6-eligible Pairmab page.

    A test-local variant of the shared equal-rate snapshot with a second
    indication category, so the E8 disclosure equality covers a real rendered
    E5 indication distribution as well as the eligible E6 route contrast.
    """
    originator = {
        "Therapeutic ID": "PR_0003",
        "Protein Modality": "Protein",
        "Labelled as Biosimilar?": "No",
        "Progeny of": "",
    }
    biosimilar = {
        "Therapeutic ID": "PR_0004",
        "Protein Modality": "Protein",
        "Labelled as Biosimilar?": "Yes",
        "Progeny of": "PR_0003",
    }

    def row(
        index: int,
        trial: str,
        arm: str,
        product: str,
        route: str,
        x: int,
        n: int,
        indication: str = "Cancer and neoplasms",
    ) -> ProjectedRow:
        return make_row(
            index,
            "Pairmab",
            product,
            "Pair brand",
            trial_id=trial,
            arm=arm,
            route=route,
            x=x,
            n=n,
            indication=indication,
            therapeutic=originator if product == "PR_0003" else biosimilar,
        )

    value = Snapshot(
        dataset_version="1.0.0",
        source_commit=PINNED_COMMIT,
        rows=(
            row(1, "CT0100", "A1", "PR_0003", "Subcutaneous", 5, 50),
            row(2, "CT0100", "A2", "PR_0004", "Subcutaneous", 5, 50),
            row(3, "CT0100", "A3", "PR_0003", "Intravenous", 1, 10),
            row(4, "CT0100", "A4", "PR_0004", "Intravenous", 2, 10),
            row(5, "CT0200", "A1", "PR_0003", "Subcutaneous", 1, 10, "Healthy volunteers"),
            row(6, "CT0200", "A2", "PR_0004", "Subcutaneous", 2, 10, "Healthy volunteers"),
            # CT0400 gives E6's own exact-zero route contrast: 10% and 20% on
            # each route place both medians at exactly 15.00%, so the SC minus
            # IV difference is exactly zero without any rounding involved.
            row(7, "CT0400", "A1", "PR_0003", "Subcutaneous", 1, 10),
            row(8, "CT0400", "A2", "PR_0003", "Subcutaneous", 2, 10),
            row(9, "CT0400", "A3", "PR_0003", "Intravenous", 1, 10),
            row(10, "CT0400", "A4", "PR_0003", "Intravenous", 2, 10),
        ),
        controlled_values={},
        column_definitions={},
    )
    monkeypatch.setattr(app_module, "_verified_v2_snapshot", lambda: value)
    return value


@pytest.fixture
def e8_published(monkeypatch: pytest.MonkeyPatch) -> PublishedAggregates:
    """Serve deduplicated published aggregates for the controlled Adalimumab page."""
    value = PublishedAggregates(
        diagnostics={
            "missing_product_id": 0,
            "unknown_product_id": 0,
            "missing_or_mismatched_inn": 0,
        },
        groups={
            "Adalimumab": (
                PublishedGroup("cohort", "GC1", "exposed", 12.5, 100),
                PublishedGroup("trial", "GT1", "exposed", 12.5, 100),
                PublishedGroup("product", "GP1", "exposed", 12.5, 100),
                PublishedGroup("inn", "GI1", "exposed", 12.5, 100),
                PublishedGroup("cohort", "GN1", "naive", 3.0, 40),
            )
        },
    )
    monkeypatch.setattr(app_module, "_published_aggregates", lambda _snapshot: value)
    return value


@pytest.fixture
def e8_pair_published(monkeypatch: pytest.MonkeyPatch) -> PublishedAggregates:
    """Serve published aggregates for the E6-eligible Pairmab page."""
    value = PublishedAggregates(
        diagnostics={
            "missing_product_id": 0,
            "unknown_product_id": 0,
            "missing_or_mismatched_inn": 0,
        },
        groups={
            "Pairmab": (
                PublishedGroup("cohort", "GC_PAIR", "exposed", 5.0, 50),
                PublishedGroup("trial", "GT_PAIR", "exposed", 5.0, 50),
                PublishedGroup("product", "GP_PAIR", "exposed", 5.0, 50),
                PublishedGroup("inn", "GI_PAIR", "exposed", 5.0, 50),
                PublishedGroup("cohort", "GN_PAIR", "naive", 2.0, 30),
            )
        },
    )
    monkeypatch.setattr(app_module, "_published_aggregates", lambda _snapshot: value)
    return value


def _rendered_baseline(page: Any) -> dict[str, str]:
    """Actual outerHTML of the KPI block and every rendered E1–E7 panel."""
    return page.evaluate(
        """() => {
            const ids = ['therapeutic-kpi', 'panel-e1', 'panel-e2', 'panel-e3',
                         'panel-e4', 'panel-e5', 'panel-e6', 'panel-e7'];
            return Object.fromEntries(ids.flatMap((id) => {
                const node = document.getElementById(id);
                return node ? [[id, node.outerHTML]] : [];
            }));
        }"""
    )


def test_e8_disclosure_keeps_e1_to_e7_and_kpi_on_an_e6_eligible_page(
    browser: Any,
    open_page: Any,
    live_server: str,
    e8_pair_snapshot: Snapshot,
    e8_pair_published: PublishedAggregates,
) -> None:
    """Opening E8 changes no rendered E1–E7 panel or KPI on a page with E5 and E6."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    response = page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    assert response is not None and response.status == 200

    # The fixture genuinely renders the eligible E6 comparison the equality
    # must cover, including its CT0400 exact-zero route contrast.
    e6 = page.locator("#panel-e6")
    assert e6.count() == 1
    assert e6.is_visible()
    assert e6.locator("#e6-contrasts").count() == 1
    assert e6.locator('#e6-contrasts tr[data-trial-id="CT0400"]').count() == 1
    assert e6.locator('#e6-contrasts tr[data-trial-id="CT0100"]').count() == 1

    # The fixture genuinely renders the eligible E5 indication panel too, so the
    # equality below protects a real indication distribution, not an absent one.
    e5 = page.locator("#panel-e5")
    assert e5.count() == 1
    assert e5.is_visible()
    assert e5.locator("#e5-categories").count() == 1
    assert e5.locator("tbody.e5-group").count() == 2
    healthy = e5.locator('tbody.e5-group[data-category-label="Healthy volunteers"]')
    assert healthy.count() == 1
    assert healthy.get_attribute("data-cohorts") == "2"
    assert healthy.locator("tr.e5-row").count() == 2
    assert healthy.locator('tr.e5-row[data-ref="5"]').count() == 1
    assert e5.locator("tr.e5-row").count() == 10

    panel = page.locator("#panel-e8")
    assert panel.evaluate("element => element.open") is False
    assert page.locator("#e8-groups").is_visible() is False

    # The disclosure summary is a real 44 x 44 CSS px touch target at 390 px.
    summary_box = page.locator("#panel-e8 > summary").bounding_box()
    assert summary_box is not None
    assert summary_box["width"] >= 44 and summary_box["height"] >= 44, summary_box

    before = _rendered_baseline(page)
    # The fixture renders every panel including the eligible E5 and E6; the
    # equality below must protect both of them.
    assert set(before) == {
        "therapeutic-kpi",
        "panel-e1",
        "panel-e2",
        "panel-e3",
        "panel-e4",
        "panel-e5",
        "panel-e6",
        "panel-e7",
    }

    page.locator("#panel-e8 > summary").focus()
    page.keyboard.press("Enter")
    assert panel.evaluate("element => element.open") is True
    assert page.locator("#e8-groups").is_visible()
    assert page.locator("#e8-groups tbody tr").count() == 4
    assert "5.00%" in page.locator("#e8-groups").inner_text()
    assert (
        "Single aggregate values should not be used in isolation"
        in page.locator("#e8-warning").inner_text()
    )
    warning_precedes_values = page.evaluate(
        """() => {
            const warning = document.querySelector('#e8-warning');
            const table = document.querySelector('#e8-groups');
            return Boolean(
                warning && table
                && (warning.compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING)
            );
        }"""
    )
    assert warning_precedes_values is True

    after = _rendered_baseline(page)
    assert after == before

    # Touch opens the disclosure too, and baseline is the only added naive group.
    page.goto(f"{live_server}/therapeutics/pairmab?baseline=1", wait_until="load")
    page.locator("#panel-e8 > summary").tap()
    assert page.locator("#e8-groups").is_visible()
    baseline_text = page.locator("#e8-groups").inner_text()
    assert "Therapeutic-naive baseline (published)" in baseline_text
    assert "2.00%" in baseline_text
    assert_no_horizontal_scroll(layout(page), "therapeutic E8 detail")


def test_e8_is_closed_warns_before_values_and_opens_by_keyboard(
    browser: Any,
    open_page: Any,
    live_server: str,
    snapshot: Snapshot,
    e8_published: PublishedAggregates,
) -> None:
    """E8 is a closed disclosure, warns before values and gates naive by baseline."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    response = page.goto(f"{live_server}/therapeutics/adalimumab", wait_until="load")
    assert response is not None and response.status == 200

    panel = page.locator("#panel-e8")
    assert panel.evaluate("element => element.open") is False
    assert page.locator("#e8-groups").is_visible() is False

    # The disclosure summary is a real 44 x 44 CSS px touch target at 390 px.
    summary_box = page.locator("#panel-e8 > summary").bounding_box()
    assert summary_box is not None
    assert summary_box["width"] >= 44 and summary_box["height"] >= 44, summary_box

    page.locator("#panel-e8 > summary").focus()
    page.keyboard.press("Enter")
    assert panel.evaluate("element => element.open") is True
    assert page.locator("#e8-groups").is_visible()
    assert page.locator("#e8-groups tbody tr").count() == 4
    assert (
        "Single aggregate values should not be used in isolation"
        in page.locator("#e8-warning").inner_text()
    )
    warning_precedes_values = page.evaluate(
        """() => {
            const warning = document.querySelector('#e8-warning');
            const table = document.querySelector('#e8-groups');
            return Boolean(
                warning && table
                && (warning.compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING)
            );
        }"""
    )
    assert warning_precedes_values is True
    assert "Therapeutic-naive baseline (published)" not in page.locator("#e8-groups").inner_text()

    page.goto(f"{live_server}/therapeutics/adalimumab?baseline=1", wait_until="load")
    page.locator("#panel-e8 > summary").tap()
    assert page.locator("#e8-groups").is_visible()
    baseline_text = page.locator("#e8-groups").inner_text()
    assert "Therapeutic-naive baseline (published)" in baseline_text
    assert "3.00%" in baseline_text
    assert_no_horizontal_scroll(layout(page), "therapeutic E8 detail")


# ---------------------------------------------------------------------------
# Linked focus, enhanced parity and recovery (spec 005 AC7–AC9, slice 6)
# ---------------------------------------------------------------------------

#: Controlled source strings that look like markup but must stay literal text.
MARKUP_TRADE_NAME = "<b>HUMIRA</b> & cohort"
MARKUP_IDENTIFIER = "NCT<script>alert(1)</script>"


def rate_row(
    index: int,
    inn: str,
    product_id: str,
    trade_name: str,
    *,
    trial_id: str,
    indication: str,
    x: int,
    n: int,
    route: str = "Subcutaneous",
) -> ProjectedRow:
    """One selected exposed row carrying the exact derived rate ECharts plots."""
    row = make_row(
        index,
        inn,
        product_id,
        trade_name,
        trial_id=trial_id,
        indication=indication,
        route=route,
        x=x,
        n=n,
    )
    row.derived.update(
        {
            "ada_rate_percent": round(100 * x / n, 2),
            "wilson95": [0.0, 100.0],
            "ada_discrepancy_flag": False,
            "assay_reporting": "reported",
            "nab_reporting": "not_reported",
            "pk_impact": "not_reported",
            "efficacy_impact": "not_reported",
            "hypersensitivity": "not_reported",
        }
    )
    return row


def source_text_snapshot() -> Snapshot:
    """Two indication categories whose exact source strings contain markup."""
    return Snapshot(
        dataset_version="1.0.0",
        source_commit=PINNED_COMMIT,
        rows=(
            rate_row(
                1,
                "Markupmab",
                "PR_M1",
                MARKUP_TRADE_NAME,
                trial_id="CT9001",
                indication="<i>Cancer</i>",
                x=9,
                n=90,
            ),
            rate_row(
                2,
                "Markupmab",
                "PR_M2",
                MARKUP_TRADE_NAME,
                trial_id="CT9002",
                indication="Inflammation & immunity",
                x=3,
                n=40,
            ),
        ),
        controlled_values={},
        column_definitions={},
    )


@pytest.fixture
def markup_snapshot(monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    value = source_text_snapshot()
    monkeypatch.setattr(app_module, "_verified_v2_snapshot", lambda: value)
    return value


def _wait_enhanced(page: Any) -> None:
    page.wait_for_function("() => document.documentElement.dataset.therapeuticsEnhanced === 'true'")
    page.wait_for_function("() => document.getElementById('therapeutic-charts')?.hidden === false")


def _rendered_contrast(locator: Any) -> float:
    """Contrast of one rendered mark or text against its painted background.

    The colour is read from the computed style (`fill` for SVG marks, `color`
    for text), composited over the first opaque ancestor background, and never
    assumes a scheme: light and dark are measured from what the engine paints.
    """
    sample = locator.evaluate(
        """(el) => {
            const style = getComputedStyle(el);
            const svg = el.namespaceURI === 'http://www.w3.org/2000/svg';
            let background = 'rgb(255, 255, 255)';
            for (let node = el; node; node = node.parentElement) {
                const candidate = getComputedStyle(node).backgroundColor;
                if (candidate && candidate !== 'rgba(0, 0, 0, 0)' &&
                    candidate !== 'transparent') {
                    background = candidate;
                    break;
                }
            }
            return {color: svg ? style.fill : style.color, background};
        }"""
    )
    foreground = _parse_rgb(sample["color"])
    background = _parse_rgb(sample["background"])
    alpha = foreground["a"]
    if alpha < 1.0:
        foreground = {
            "r": foreground["r"] * alpha + background["r"] * (1 - alpha),
            "g": foreground["g"] * alpha + background["g"] * (1 - alpha),
            "b": foreground["b"] * alpha + background["b"] * (1 - alpha),
            "a": 1.0,
        }
    return contrast_ratio(foreground, background)


@pytest.mark.parametrize(
    ("engine_name", "scheme"),
    [("chromium", "light"), ("chromium", "dark"), ("webkit", "light"), ("webkit", "dark")],
)
def test_enhanced_focus_highlights_membership_without_navigation(
    playwright_session: Any,
    browser: Any,
    webkit_browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    engine_name: str,
    scheme: str,
) -> None:
    """Focus highlights matching keys at both pinned 390 px profiles, no URL edit."""
    engine = browser if engine_name == "chromium" else webkit_browser
    page = phone_page_for(engine, playwright_session, open_page, engine_name, scheme)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    before_url = page.url
    before_totals = page.locator("#therapeutic-kpi").inner_text()

    page.select_option("#focus-value-trial", "CT0100")
    page.click("#focus-apply-trial")
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match=\"true\"]').length > 0"
    )
    assert page.url == before_url
    assert "trial = CT0100" in page.locator("#linked-focus-status").inner_text()
    assert page.locator("#therapeutic-kpi").inner_text() == before_totals

    page.click("#linked-focus-clear")
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match=\"true\"]').length === 0"
    )
    assert "No focus selected" in page.locator("#linked-focus-status").inner_text()


def test_focus_marks_partial_membership_and_dims_nonmatches(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """AC7: mixed rows read as partial, nonmatches are dimmed, totals unchanged.

    Every E4 pair has one arm per product, so a product focus must mark the
    matching arm as a match, the other arm as a nonmatch, and the pair row as a
    partial membership. The E2 rows, the KPI line and the ordered cohort keys
    stay untouched, and Clear removes every transient mark.
    """
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)

    mixed_rows = page.evaluate(
        """() => [...document.querySelectorAll('#e4-pairs tbody tr')]
            .filter((row) => {
                const ids = [...row.querySelectorAll('[data-product-id]')]
                    .map((span) => span.getAttribute('data-product-id'));
                return ids.includes('PR_0003') && ids.some((id) => id !== 'PR_0003');
            }).length"""
    )
    assert mixed_rows > 0
    kpi_text = page.locator("#therapeutic-kpi").inner_text()
    cohort_keys = page.evaluate(
        """() => [...document.querySelectorAll('#panel-e2 .cohort-row')]
            .map((row) => row.getAttribute('data-cohort-key'))"""
    )
    assert cohort_keys

    page.select_option("#focus-value-product", "PR_0003")
    page.click("#focus-apply-product")
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match=\"true\"]').length > 0"
    )

    # Matching arms are marked; the other arm of the same pair is a nonmatch.
    matched_arms = page.evaluate(
        """() => [...document.querySelectorAll('#e4-pairs .e4-product[data-product-id]')]
            .filter((span) => span.getAttribute('data-therapeutics-focus-match') === 'true')
            .filter((span) => span.getAttribute('data-product-id') === 'PR_0003').length"""
    )
    assert matched_arms == page.locator('#e4-pairs .e4-product[data-product-id="PR_0003"]').count()
    dimmed_arms = page.evaluate(
        """() => [...document.querySelectorAll('#e4-pairs .e4-product[data-product-id]')]
            .filter((span) => span.getAttribute('data-therapeutics-focus-match') === 'none')
            .filter((span) => span.getAttribute('data-product-id') !== 'PR_0003').length"""
    )
    assert (
        dimmed_arms
        == page.locator(
            '#e4-pairs .e4-product[data-product-id]:not([data-product-id="PR_0003"])'
        ).count()
    )

    # A pair that holds both a match and a nonmatch is signalled as partial.
    partial_rows = page.locator('#e4-pairs tbody tr[data-therapeutics-focus-match="partial"]')
    assert partial_rows.count() == mixed_rows

    # Nonmatching cohort rows stay readable: the nonmatch cue never lowers the
    # text colour, so the source text keeps its contrast on this painted surface.
    dimmed = page.locator('#panel-e2 .cohort-row[data-therapeutics-focus-match="none"]')
    assert dimmed.count() > 0
    assert float(dimmed.first.evaluate("(el) => getComputedStyle(el).opacity")) == 1
    assert "underline" in dimmed.first.evaluate("(el) => getComputedStyle(el).textDecorationLine")
    assert _rendered_contrast(dimmed.first) >= 4.5
    assert dimmed.first.inner_text().strip()
    # The cue is scheme-independent: the same text stays readable in dark.
    page.emulate_media(color_scheme="dark")
    assert _rendered_contrast(dimmed.first) >= 4.5
    page.emulate_media(color_scheme="light")

    # The KPI line reports the same partial selection without changing a total.
    kpi_state = page.locator("#therapeutic-kpi").get_attribute("data-therapeutics-focus-match")
    assert kpi_state == "partial"
    assert page.locator("#therapeutic-kpi").inner_text() == kpi_text

    # No row, key or total moved.
    assert (
        page.evaluate(
            """() => [...document.querySelectorAll('#panel-e2 .cohort-row')]
                .map((row) => row.getAttribute('data-cohort-key'))"""
        )
        == cohort_keys
    )

    page.click("#linked-focus-clear")
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match]').length === 0"
    )
    assert page.locator('[data-therapeutics-focus-match="none"]').count() == 0
    assert page.locator("#therapeutic-kpi").inner_text() == kpi_text

    # A year focus highlights exactly the served year membership, including the
    # range form, and still leaves every total alone.
    page.select_option("#focus-value-year", "2020..2020")
    page.click("#focus-apply-year")
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match=\"true\"]').length > 0"
    )
    payload = page.request.get(
        f"{live_server}/therapeutics/pairmab/data?focus_kind=year&focus_value=2020..2020"
    ).json()
    expected_refs: set[int] = set()
    for entry in payload["focus"]["entries"]:
        if entry["kind"] != "year" or not 2020 <= int(entry["value"]) <= 2020:
            continue
        expected_refs.update(entry["observations"])
    marked_refs = set(
        page.evaluate(
            """() => [...document.querySelectorAll(
                    '[data-ref][data-therapeutics-focus-match="true"]')]
                .map((el) => Number(el.getAttribute('data-ref')))"""
        )
    )
    present_refs = set(
        page.evaluate(
            """() => [...document.querySelectorAll('[data-ref]')]
                .map((el) => Number(el.getAttribute('data-ref')))"""
        )
    )
    assert marked_refs
    assert marked_refs == expected_refs & present_refs
    assert page.locator("#therapeutic-kpi").inner_text() == kpi_text


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_nonmatching_chart_marks_reach_the_graphical_contrast_floor(
    browser: Any, open_page: Any, live_server: str, markup_snapshot: Snapshot, scheme: str
) -> None:
    """A nonmatch stays a readable mark in both themes, never a faded phantom."""
    page = page_for(browser, open_page, scheme, viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/markupmab", wait_until="load")
    _wait_enhanced(page)
    page.select_option("#focus-value-product", "PR_M1")
    page.click("#focus-apply-product")
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match=\"none\"]').length > 0"
    )
    # ECharts repaints after the focus setOption; wait for the neutral mark.
    page.wait_for_function(
        """() => [...document.querySelectorAll('#chart-e3 svg path')]
            .some((el) => getComputedStyle(el).fill === 'rgb(138, 138, 138)')"""
    )
    index = page.evaluate(
        """() => [...document.querySelectorAll('#chart-e3 svg path')]
            .findIndex((el) => getComputedStyle(el).fill === 'rgb(138, 138, 138)')"""
    )
    assert index >= 0
    assert _rendered_contrast(page.locator("#chart-e3 svg path").nth(index)) >= 3.0


def test_unchanged_apply_adds_no_history_and_a_change_adds_exactly_one(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """Native filter no-op leaves history alone; a committed mode change adds one."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    history_before = page.evaluate("() => history.length")
    url_before = page.url

    # Apply the unchanged default presentation: no navigation, no history entry.
    page.click("#e4-mode-submit")
    assert page.url == url_before
    assert page.evaluate("() => history.length") == history_before

    # A committed change navigates once and preserves canonical state.
    page.check("#filter-comparison-originator-only")
    _submit_and_land_mode(
        page, live_server, "originator-only", lambda: page.click("#e4-mode-submit")
    )
    assert page.evaluate("() => history.length") == history_before + 1
    assert page.locator("#e4-mode").get_attribute("data-mode") == "originator-only"

    page.go_back()
    page.wait_for_url(url_before)
    assert page.locator("#filter-comparison-both").is_checked()


def test_enhanced_source_text_is_literal_in_charts_tooltips_and_disclosures(
    browser: Any, open_page: Any, live_server: str, markup_snapshot: Snapshot
) -> None:
    """Controlled markup-like source strings render as text, never as markup."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/markupmab", wait_until="load")
    _wait_enhanced(page)
    assert page.locator("#chart-e3 svg").is_visible()
    assert page.locator("#chart-e5 svg").is_visible()

    # The native disclosure keeps the literal source string.
    assert MARKUP_TRADE_NAME in page.locator("#e1-products").inner_text()
    assert page.locator("#e1-products b").count() == 0
    assert page.locator("#chart-e3 b, #chart-e3 script, #chart-e5 b").count() == 0

    # The rich-text tooltip is SVG text too, never a parsed HTML tooltip.
    page.evaluate(
        """() => {
            const bar = [...document.querySelectorAll('#chart-e3 svg path')].find((el) => {
                const box = el.getBoundingClientRect();
                return box.width > 1 && box.height > 5;
            });
            bar.setAttribute('data-probe', 'bar');
        }"""
    )
    page.locator('#chart-e3 [data-probe="bar"]').hover()
    page.wait_for_function(
        "() => document.querySelector('#chart-e3').textContent.includes('HUMIRA')"
    )
    assert "<b>HUMIRA</b> & cohort" in page.locator("#chart-e3").text_content()
    assert page.locator("#chart-e3 .echarts-tooltip b").count() == 0
    assert page.evaluate("() => document.querySelectorAll('#chart-e3 script').length") == 0

    # A named selector beside the chart applies the same transient focus token.
    selectors = page.locator("#chart-selectors button")
    assert selectors.count() >= 1
    selectors.first.click()
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match=\"true\"]').length > 0"
    )
    assert selectors.first.get_attribute("aria-pressed") == "true"


def test_no_script_parity_keeps_native_focus_and_hides_charts(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """Without scripting the native page keeps focus controls and all panels."""
    page = page_for(
        browser, open_page, "light", viewport=PHONE, has_touch=True, java_script_enabled=False
    )
    response = page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    assert response is not None and response.status == 200
    assert page.locator("#linked-focus").is_visible()
    assert page.locator("#focus-apply-trial").is_visible()
    assert page.locator("#therapeutic-charts").is_hidden()
    assert page.locator("#panel-e1").is_visible()
    assert page.locator("#panel-e4").is_visible()
    assert (
        page.evaluate("() => 'therapeuticsEnhanced' in document.documentElement.dataset") is False
    )


def test_enhanced_entry_never_reaches_another_origin(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """Every resource the enhanced page loads stays on the exact loopback origin."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    origins = page.evaluate(
        "() => performance.getEntriesByType('resource').map(e => new URL(e.name).origin)"
    )
    assert set(origins) == {live_server}


def test_enhanced_recovery_offers_one_retry_per_activation(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """A failed data load shows a named recovery and retries only on request."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.route(
        "**/therapeutics/pairmab/data*",
        lambda route: route.abort(),
    )
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    page.wait_for_function(
        "() => document.getElementById('therapeutic-recovery')?.hidden === false"
    )
    assert page.locator("#therapeutic-retry").is_visible()
    assert page.locator("#panel-e1").is_visible()
    attempts = []
    page.unroute("**/therapeutics/pairmab/data*")
    page.on(
        "request",
        lambda request: (
            attempts.append(request.url) if "/therapeutics/pairmab/data" in request.url else None
        ),
    )
    page.click("#therapeutic-retry")
    _wait_enhanced(page)
    assert len([url for url in attempts if "/data" in url]) == 1
    assert page.locator("#therapeutic-recovery").is_hidden()


def _route_closing(error: Exception) -> bool:
    """Whether a route failed only because its page or context closed."""
    message = str(error).lower()
    return any(
        token in message
        for token in (
            "disposed",
            "target closed",
            "route is already handled",
            "browser has been closed",
        )
    )


def _fulfil(route: Any, response: Any) -> None:
    """Fulfil a guarded response, tolerating teardown while a request is late."""
    try:
        route.fulfill(response=response)
    except Exception as error:
        if not _route_closing(error):
            raise


class _ExactOriginRedirectGuard:
    """A test-local guard that follows only validated exact-origin redirects.

    The shared loopback guard refuses every redirect because it must never
    follow one to a second origin. This guard keeps that property for every
    other request and additionally allows a real application redirect: it
    fetches without following, validates the target's exact loopback origin,
    and only then hands the redirect back to the browser so the browser's own
    request is guarded again.
    """

    def __init__(self, origin: str) -> None:
        self.origin = origin
        self.blocked: list[dict[str, str]] = []

    def install(self, context: Any) -> None:
        context.route("**/*", self.handle)

    def handle(self, route: Any) -> None:
        request = route.request
        if not is_exact_loopback(request.url, self.origin):
            self.blocked.append({"url": request.url, "reason": "origin"})
            route.abort("blockedbyclient")
            return
        try:
            response = route.fetch(max_redirects=0)
        except Exception as error:  # fail closed on a broken fetch
            if _route_closing(error):
                return
            self.blocked.append({"url": request.url, "reason": f"error: {error}"})
            route.abort("blockedbyclient")
            return
        location = response.headers.get("location")
        if 300 <= response.status < 400 or location:
            target = urljoin(request.url, location or "")
            if not location or not is_exact_loopback(target, self.origin):
                self.blocked.append({"url": request.url, "reason": f"redirect:{location}"})
                route.abort("blockedbyclient")
                return
            _fulfil(route, response)
            return
        _fulfil(route, response)


def test_no_script_unchanged_apply_keeps_back_reachable_and_a_change_adds_one_entry(
    browser: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """The real no-script form proves native no-op history, not a simulation.

    An unchanged Apply answers the app's 204 no-content response, so the browser
    keeps the current document, URL, applied state and history entry and Back
    reaches the preceding directory. A committed change is a post/redirect/get
    that adds exactly one canonical entry, and Back/Forward re-request it.
    """
    context = browser.new_context(
        viewport=PHONE,
        color_scheme="light",
        has_touch=True,
        java_script_enabled=False,
    )
    guard = _ExactOriginRedirectGuard(live_server)
    guard.install(context)
    page = context.new_page()
    try:
        page.goto(f"{live_server}/therapeutics", wait_until="load")
        page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
        assert page.locator("#filter-comparison-both").is_checked()
        history_before = page.evaluate("() => history.length")

        # Unchanged Apply: the server answers 204, so nothing navigates.
        with page.expect_response(
            lambda response: (
                response.request.method == "POST"
                and response.url == f"{live_server}/therapeutics/pairmab"
            )
        ) as noop:
            page.click("#e4-mode-submit")
        assert noop.value.status == 204
        assert page.url.endswith("/therapeutics/pairmab")
        assert page.evaluate("() => history.length") == history_before
        assert page.locator("#filter-comparison-both").is_checked()
        assert (
            page.locator("#therapeutic-filters input[name='applied']").get_attribute("value") == ""
        )

        page.go_back(wait_until="load")
        assert page.url.endswith("/therapeutics")
        page.go_forward(wait_until="load")
        assert page.url.endswith("/therapeutics/pairmab")

        # A committed mode change adds exactly one canonical entry.
        page.check("#filter-comparison-originator-only")
        with page.expect_navigation(wait_until="load"):
            page.click("#e4-mode-submit")
        page.wait_for_url("**/therapeutics/pairmab?comparison=originator-only")
        assert page.evaluate("() => history.length") == history_before + 1
        assert page.locator("#e4-mode").get_attribute("data-mode") == "originator-only"

        page.go_back(wait_until="load")
        assert page.url.endswith("/therapeutics/pairmab")
        assert page.locator("#filter-comparison-both").is_checked()
        page.go_forward(wait_until="load")
        page.wait_for_url("**/therapeutics/pairmab?comparison=originator-only")
        assert page.locator("#e4-mode").get_attribute("data-mode") == "originator-only"

        # Multi-filter state: unchanged Apply is a no-op, one change is one entry.
        multi_query = "product=PR_0003&route=Subcutaneous&year_from=2020&year_to=2020"
        page.goto(f"{live_server}/therapeutics/pairmab?{multi_query}", wait_until="load")
        multi_before = page.evaluate("() => history.length")
        assert (
            page.locator("#therapeutic-filters input[name='applied']").get_attribute("value")
            == multi_query
        )
        with page.expect_response(
            lambda response: (
                response.request.method == "POST"
                and response.url == f"{live_server}/therapeutics/pairmab"
            )
        ) as multi_noop:
            page.click("#therapeutic-filters button[type='submit']")
        assert multi_noop.value.status == 204
        assert page.url.endswith(f"?{multi_query}")
        assert page.evaluate("() => history.length") == multi_before

        page.select_option("#filter-route", "Intravenous")
        with page.expect_navigation(wait_until="load"):
            page.click("#therapeutic-filters button[type='submit']")
        page.wait_for_url(
            lambda url: (
                "product=PR_0003&route=Intravenous" in url and "year_from=2020&year_to=2020" in url
            )
        )
        assert page.evaluate("() => history.length") == multi_before + 1
        page.go_back(wait_until="load")
        assert page.url.endswith(f"?{multi_query}")
        assert (
            page.locator("#therapeutic-filters input[name='applied']").get_attribute("value")
            == multi_query
        )
        # Forward restores exactly the changed multi-filter entry and its state.
        changed_query = "product=PR_0003&route=Intravenous&year_from=2020&year_to=2020"
        page.go_forward(wait_until="load")
        page.wait_for_url(lambda url: all(part in url for part in changed_query.split("&")))
        assert page.evaluate("() => history.length") == multi_before + 1
        assert (
            page.locator("#therapeutic-filters input[name='applied']").get_attribute("value")
            == changed_query
        )
        assert page.locator("#filter-route").input_value() == "Intravenous"

        # Repeating the same native focus token clears it, one entry each way.
        page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
        focus_before = page.evaluate("() => history.length")
        page.select_option("#focus-value-trial", "CT0100")
        with page.expect_navigation(wait_until="load"):
            page.click("#focus-apply-trial")
        page.wait_for_url("**focus_kind=trial**")
        assert page.locator('[data-therapeutics-focus-match="true"]').count() > 0
        with page.expect_navigation(wait_until="load"):
            page.click("#focus-apply-trial")
        assert page.url.endswith("/therapeutics/pairmab")
        assert page.locator("[data-therapeutics-focus-match]").count() == 0
        assert page.evaluate("() => history.length") == focus_before + 2
        assert guard.blocked == []
    finally:
        context.close()


# ---------------------------------------------------------------------------
# Spec 005 slice 6: recovery, supersession, version latch and target budgets
# ---------------------------------------------------------------------------


def _data_payload(page: Any, live_server: str) -> dict[str, Any]:
    """The real frozen success body for the paired fixture page."""
    response = page.request.get(f"{live_server}/therapeutics/pairmab/data")
    assert response.ok
    return response.json()


def _emptied(payload: dict[str, Any]) -> dict[str, Any]:
    """A genuinely empty, canonically consistent view of the same dataset."""
    empty = json.loads(json.dumps(payload))
    empty["state"] = "empty"
    empty["observations"] = []
    panels = empty["panels"]
    for partition in ("exposed", "naive"):
        panels["e3"][partition] = {"cohorts": 0, "observations": []}
    panels["kpi"].update(
        {
            "trials": 0,
            "exposed_cohorts": 0,
            "patients_analyzed": 0,
            "naive_cohorts": 0 if panels["e3"]["baseline_enabled"] else None,
            "exposed": [],
            "naive": [],
        }
    )
    panels["e2"]["trials"] = []
    panels["e4"] = None
    panels["e5"] = None
    panels["e6"] = None
    panels["e7"] = {"cohorts": []}
    empty["focus"] = {"entries": [], "selected": None}
    return empty


def test_enhanced_rejects_an_incomplete_nested_response(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """A nested panel that loses its reference list is not exposed."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    payload = _data_payload(page, live_server)
    payload["panels"]["e2"]["trials"][0]["cohorts"][0]["timepoints"] = "not-a-list"
    page.route(
        "**/therapeutics/pairmab/data*",
        lambda route: route.fulfill(json=payload),
    )
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    page.wait_for_function(
        "() => document.getElementById('therapeutic-recovery')?.hidden === false"
    )
    message = page.locator("#therapeutic-recovery-message").inner_text()
    assert "invalid response" in message
    assert page.locator("#therapeutic-charts").is_hidden()


def test_enhanced_timeout_is_the_five_second_deadline(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """A request that never answers gives up inside the frozen deadline."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    held: list[Any] = []
    page.route("**/therapeutics/pairmab/data*", lambda route: held.append(route))
    started = time.monotonic()
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    page.wait_for_function(
        "() => document.getElementById('therapeutic-recovery-message')"
        "?.textContent.includes('timed out')",
        timeout=8000,
    )
    elapsed = time.monotonic() - started
    assert 5.0 <= elapsed < 8.0
    assert page.locator("#therapeutic-charts").is_hidden()
    for route in held:
        with contextlib.suppress(Exception):
            route.abort()


def test_enhanced_latches_the_rendered_dataset_version_even_when_empty(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """A changed dataset is refused before exposure, including an empty view."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    rendered = page.locator("[data-therapeutics-detail]").get_attribute("data-dataset-version")
    assert rendered == paired_snapshot.dataset_version

    payload = _emptied(_data_payload(page, live_server))
    payload["dataset_version"] = "9.9.9"
    page.unroute("**/therapeutics/pairmab/data*")
    page.route(
        "**/therapeutics/pairmab/data*",
        lambda route: route.fulfill(json=payload),
    )
    page.reload(wait_until="load")
    page.wait_for_function(
        "() => document.getElementById('therapeutic-recovery')?.hidden === false"
    )
    message = page.locator("#therapeutic-recovery-message").inner_text()
    assert paired_snapshot.dataset_version in message
    assert "9.9.9" in message
    assert page.locator("#therapeutic-charts").is_hidden()


def test_enhanced_retry_rearms_after_repeated_failures(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """Each activation is one retry, and the control re-arms after a failure."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    attempts: list[str] = []
    failures = {"left": 2}

    def handle(route: Any) -> None:
        attempts.append(route.request.url)
        if failures["left"] > 0:
            failures["left"] -= 1
            route.abort()
            return
        route.fallback()

    page.route("**/therapeutics/pairmab/data*", handle)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    page.wait_for_function(
        "() => document.getElementById('therapeutic-recovery')?.hidden === false"
    )
    assert len(attempts) == 1
    assert page.locator("#therapeutic-retry").is_visible()

    with page.expect_event("requestfailed"):
        page.click("#therapeutic-retry")
    assert len(attempts) == 2
    assert page.locator("#therapeutic-retry").is_visible()

    page.click("#therapeutic-retry")
    _wait_enhanced(page)
    assert len(attempts) == 3
    assert page.locator("#therapeutic-recovery").is_hidden()


def test_enhanced_superseded_response_never_replaces_a_newer_one(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """A slow earlier response is ignored after a newer one has landed."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    status = page.evaluate(
        """async () => {
            const realFetch = window.fetch.bind(window);
            const base = await (await realFetch('/therapeutics/pairmab/data')).json();
            const first = JSON.parse(JSON.stringify(base));
            const second = JSON.parse(JSON.stringify(base));
            second.state = 'empty';
            second.observations = [];
            for (const partition of ['exposed', 'naive']) {
                second.panels.e3[partition] = {cohorts: 0, observations: []};
            }
            second.panels.kpi = {
                trials: 0, exposed_cohorts: 0, patients_analyzed: 0,
                naive_cohorts: second.panels.e3.baseline_enabled ? 0 : null,
                exposed: [], naive: [],
            };
            second.panels.e2.trials = [];
            second.panels.e4 = null;
            second.panels.e5 = null;
            second.panels.e6 = null;
            second.panels.e7 = {cohorts: []};
            second.focus = {entries: [], selected: null};
            const module = await import('/assets/therapeutics/entry.js');
            let calls = 0;
            window.fetch = () => {
                calls += 1;
                if (calls === 1) {
                    return new Promise((resolve) => {
                        setTimeout(() => resolve(new Response(
                            JSON.stringify(first),
                            {status: 200, headers: {'content-type': 'application/json'}},
                        )), 150);
                    });
                }
                return Promise.resolve(new Response(
                    JSON.stringify(second),
                    {status: 200, headers: {'content-type': 'application/json'}},
                ));
            };
            await Promise.all([module.load(), module.load()]);
            return {
                calls,
                status: document.getElementById('charts-status')?.textContent ?? '',
            };
        }"""
    )
    assert status["calls"] == 2
    assert "selects no cohort" in status["status"]
    assert page.locator("#therapeutic-charts").is_visible()


@pytest.mark.parametrize(
    ("engine_name", "scheme"),
    [("chromium", "light"), ("chromium", "dark"), ("webkit", "light"), ("webkit", "dark")],
)
def test_native_focus_controls_and_clear_measure_44px(
    request: pytest.FixtureRequest,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    engine_name: str,
    scheme: str,
) -> None:
    """Every represented dimension and Clear are named 44x44 CSS px targets."""
    engine = browser if engine_name == "chromium" else request.getfixturevalue("webkit_browser")
    page = phone_page_for(engine, playwright_session, open_page, engine_name, scheme)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    for kind in ("trial", "product", "indication", "route", "year"):
        form = page.locator(f"#focus-{kind}")
        assert form.count() == 1
        label = form.locator("label")
        assert label.count() == 1 and label.inner_text().strip()
        for selector in (f"#focus-value-{kind}", f"#focus-apply-{kind}"):
            box = page.locator(selector).bounding_box()
            assert box is not None
            assert box["width"] >= MIN_TOUCH and box["height"] >= MIN_TOUCH, selector
    clear = page.locator("#linked-focus-clear").bounding_box()
    assert clear is not None
    assert clear["width"] >= MIN_TOUCH and clear["height"] >= MIN_TOUCH


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [
        ("desktop", "light"),
        ("desktop", "dark"),
        ("phone", "light"),
        ("phone", "dark"),
    ],
)
def test_enhanced_focus_and_clear_parity_across_profiles(
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Focus/clear parity at the frozen desktop and 390px light/dark profiles."""
    viewport = DESKTOP_VIEWPORT if profile == "desktop" else PHONE
    page = page_for(browser, open_page, scheme, viewport=viewport)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    kpi = page.locator("#therapeutic-kpi").inner_text()
    cohort_keys = page.evaluate(
        """() => [...document.querySelectorAll('#panel-e2 .cohort-row')]
            .map((row) => row.getAttribute('data-cohort-key'))"""
    )

    page.select_option("#focus-value-product", "PR_0003")
    page.click("#focus-apply-product")
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match=\"true\"]').length > 0"
    )
    assert page.locator('[data-therapeutics-focus-match="true"]').count() > 0
    assert page.locator('[data-therapeutics-focus-match="none"]').count() > 0
    assert page.locator("#therapeutic-kpi").inner_text() == kpi
    assert (
        page.evaluate(
            """() => [...document.querySelectorAll('#panel-e2 .cohort-row')]
                .map((row) => row.getAttribute('data-cohort-key'))"""
        )
        == cohort_keys
    )

    # Repeating the same activation clears the token.
    page.click("#focus-apply-product")
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match]').length === 0"
    )
    assert page.locator("[data-therapeutics-focus-match]").count() == 0

    page.select_option("#focus-value-product", "PR_0003")
    page.click("#focus-apply-product")
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match=\"true\"]').length > 0"
    )
    page.click("#linked-focus-clear")
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match]').length === 0"
    )
    assert page.locator("[data-therapeutics-focus-match]").count() == 0
    assert page.locator("#therapeutic-kpi").inner_text() == kpi


def test_enhanced_scatter_omits_a_missing_rate_instead_of_zeroing_it(
    browser: Any, open_page: Any, live_server: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing rate is absent from the scatter and stays absent through focus."""
    first = make_row(
        1,
        "Scattermab",
        "PR_A",
        "Brand A",
        trial_id="CT0001",
        indication="Category A",
        x=1,
        n=10,
    )
    second = make_row(
        2,
        "Scattermab",
        "PR_A",
        "Brand A",
        trial_id="CT0002",
        indication="Category B",
        x=2,
        n=20,
    )
    missing = make_row(
        3,
        "Scattermab",
        "PR_A",
        "Brand A",
        trial_id="CT0003",
        indication="Category C",
    )
    missing.clinical["Number of Patients analyzed for ADA"] = ""
    missing.clinical["Number of ADA+ patients"] = ""
    missing.derived["ada_n"] = None
    missing.derived["ada_x"] = None
    # Two rows carry an exact rate; the third has no rate at all.
    first.derived["ada_rate_percent"] = 10
    second.derived["ada_rate_percent"] = 10
    value = Snapshot(
        dataset_version="1.0.0",
        source_commit=PINNED_COMMIT,
        rows=(first, second, missing),
        controlled_values={},
        column_definitions={},
    )
    monkeypatch.setattr(app_module, "_verified_v2_snapshot", lambda: value)
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/scattermab", wait_until="load")
    _wait_enhanced(page)
    assert page.locator("#chart-e5 svg").is_visible()

    def scatter_points() -> int:
        return page.evaluate(
            """() => [...document.querySelectorAll('#chart-e5 svg path')]
                .filter((el) => {
                    const box = el.getBoundingClientRect();
                    return box.width > 1 && box.height > 1;
                }).length"""
        )

    # Two observations carry a rate; the third is missing and contributes no
    # symbol. A zero substitution would paint three points.
    assert scatter_points() == 2
    page.select_option("#focus-value-product", "PR_A")
    page.click("#focus-apply-product")
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match=\"true\"]').length > 0"
    )
    assert scatter_points() == 2
    page.click("#linked-focus-clear")
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match]').length === 0"
    )
    assert scatter_points() == 2


# ---------------------------------------------------------------------------
# Slice 6 rework: complete response validation, fallback focus, table-context
# controls and persistent chart-mark details (comment 250 items 2-4)
# ---------------------------------------------------------------------------


def _mutate_trial(payload: dict[str, Any]) -> None:
    del payload["panels"]["e1"]


def _mutate_source(payload: dict[str, Any]) -> None:
    del payload["observations"][0]["source"]


def _mutate_observation_key(payload: dict[str, Any]) -> None:
    payload["observations"][0]["identity"] = "unexpected"


def _mutate_nab_state(payload: dict[str, Any]) -> None:
    payload["observations"][0]["nab"]["state"] = "bogus"


def _mutate_rate_type(payload: dict[str, Any]) -> None:
    payload["observations"][0]["rate_pct"] = "12.5"


@pytest.mark.parametrize(
    "mutate",
    [_mutate_trial, _mutate_source, _mutate_observation_key, _mutate_nab_state, _mutate_rate_type],
    ids=[
        "missing-e1",
        "missing-source",
        "extra-observation-key",
        "invalid-nab-state",
        "wrong-rate-type",
    ],
)
def test_enhanced_validates_the_complete_response_before_exposing_it(
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    mutate: Any,
) -> None:
    """An incomplete or noncanonical success body becomes recovery, never state."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    payload = _data_payload(page, live_server)
    mutate(payload)
    page.unroute("**/therapeutics/pairmab/data*")
    page.route("**/therapeutics/pairmab/data*", lambda route: route.fulfill(json=payload))
    page.reload(wait_until="load")
    page.wait_for_function(
        "() => document.getElementById('therapeutic-recovery')?.hidden === false", timeout=8000
    )
    assert page.locator("#therapeutic-charts").is_hidden()
    assert page.locator("#chart-selectors button").count() == 0
    assert page.locator("#chart-detail").is_hidden()


def test_enhanced_valid_response_remains_the_control(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """The unmodified payload is still accepted and displayed."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    assert page.locator("#therapeutic-charts").is_visible()
    assert page.locator("#therapeutic-recovery").is_hidden()


def test_native_focus_stays_available_when_the_enhanced_load_fails(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """A failed initial request leaves the native focus form fully working."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.route("**/therapeutics/pairmab/data*", lambda route: route.abort())
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    page.wait_for_function(
        "() => document.getElementById('therapeutic-recovery')?.hidden === false"
    )
    assert page.locator("#focus-trial").is_visible()

    def forward(route: Any) -> None:
        """Let the real native form redirect land, on the exact origin only."""
        if route.request.method != "POST":
            route.fallback()
            return
        response = route.fetch(max_redirects=0)
        location = response.headers.get("location")
        assert location
        target = urljoin(live_server + "/", location)
        assert is_exact_loopback(target, live_server), target
        route.fulfill(status=response.status, headers={"location": target})

    page.route("**/therapeutics/pairmab", forward)
    page.select_option("#focus-value-trial", "CT0100")
    with page.expect_navigation(wait_until="load"):
        page.click("#focus-apply-trial")
    assert "focus_kind=trial" in page.url and "focus_value=CT0100" in page.url
    assert page.locator("#panel-e4").is_visible()
    marked = page.locator('[data-therapeutics-focus-match="true"]')
    assert marked.count() > 0
    assert "Focus: trial = CT0100" in page.locator("#linked-focus-status").inner_text()

    # Every rendered mark carries the state its own constituent references
    # imply, checked against the server's independent focus membership rather
    # than against the marks themselves. A failed enhanced load must not turn a
    # real trial into "zero selected rows".
    payload = page.request.get(
        f"{live_server}/therapeutics/pairmab/data?focus_kind=trial&focus_value=CT0100"
    ).json()
    expected = {
        ref
        for entry in payload["focus"]["entries"]
        if entry["kind"] == "trial" and entry["value"] == "CT0100"
        for ref in entry["observations"]
    }
    assert expected
    mismatches = page.evaluate(
        """(selected) => {
            const chosen = new Set(selected);
            const wrong = [];
            for (const mark of document.querySelectorAll('[data-focus-refs]')) {
                const refs = (mark.getAttribute('data-focus-refs') || '')
                    .split(',').filter((part) => part !== '').map(Number);
                if (!refs.length) continue;
                const hits = refs.filter((ref) => chosen.has(ref)).length;
                const want = hits === refs.length ? 'true' : hits === 0 ? 'none' : 'partial';
                const got = mark.getAttribute('data-therapeutics-focus-match');
                if (got !== want) wrong.push({
                    refs, want, got,
                    text: (mark.textContent || '').trim().slice(0, 60),
                });
            }
            return wrong;
        }""",
        sorted(expected),
    )
    assert mismatches == []


@pytest.mark.parametrize("scope", ["e2", "e3", "e4", "e5", "e6", "e7"])
def test_table_context_focus_controls_are_named_and_operable(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot, scope: str
) -> None:
    """Every applicable table carries its own named focus controls."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    group = page.locator(f'[data-focus-scope="{scope}"]')
    if page.locator(f"#panel-{scope}").count() == 0:
        # A conditional panel is only applicable when this view has its data.
        assert group.count() == 0
        return
    assert group.count() == 1
    forms = group.locator("form.focus-form")
    assert forms.count() >= 1
    for index in range(forms.count()):
        form = forms.nth(index)
        assert form.locator("label").inner_text().strip()
        assert form.locator("select[name='focus_value']").count() == 1
        assert form.locator("button[type='submit']").count() == 1
    # The year control offers a genuine inclusive range.
    assert group.locator("select option[value*='..']").count() >= 1
    # Operating a table-context control focuses in place, without navigation.
    url = page.url
    first = forms.first
    kind = first.locator("input[name='focus_kind']").input_value()
    first.locator("button[type='submit']").click()
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match]').length > 0"
    )
    assert page.url == url
    assert f"Focus: {kind} =" in page.locator("#linked-focus-status").inner_text()


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [("desktop", "light"), ("desktop", "dark"), ("phone", "light"), ("phone", "dark")],
)
def test_chart_mark_details_match_the_accessible_tables(
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Chart-mark details expose the same independently expected cohort facts."""
    viewport = DESKTOP_VIEWPORT if profile == "desktop" else PHONE
    page = page_for(browser, open_page, scheme, viewport=viewport, has_touch=profile == "phone")
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    payload = _data_payload(page, live_server)
    assert page.locator("#chart-detail").is_hidden()
    buttons = page.locator("#chart-selectors [data-chart-details]")
    assert buttons.count() >= len(payload["observations"])
    # Focus and details are distinct actions.
    assert page.locator("#chart-selectors [data-focus-selector]").count() >= 1
    # A composite focus mark lists every contributing cohort, so details remain
    # selectable on the composite itself.
    composite = page.evaluate(
        """() => {
            const item = [...document.querySelectorAll('#chart-selectors li')]
                .find((li) => li.querySelector(
                    '[data-focus-selector][data-focus-value="CT0100"]'));
            if (!item) return null;
            return [...item.querySelectorAll('[data-chart-details]')]
                .map((button) => Number(button.getAttribute('data-chart-details')));
        }"""
    )
    assert composite is not None
    trial_refs = sorted(
        next(
            entry["observations"]
            for entry in payload["focus"]["entries"]
            if entry["kind"] == "trial" and entry["value"] == "CT0100"
        )
    )
    assert sorted(composite) == trial_refs
    button = page.locator(
        '#chart-selectors li:has([data-focus-selector][data-focus-value="CT0100"])'
        f' [data-chart-details="{trial_refs[-1]}"]'
    ).first
    ref = int(button.get_attribute("data-chart-details"))
    if profile == "phone":
        button.tap()
    else:
        button.focus()
        page.keyboard.press("Enter")
    assert page.locator("#chart-detail").is_visible()
    assert button.get_attribute("aria-expanded") == "true"
    observation = next(item for item in payload["observations"] if item["source_index"] == ref)
    body = page.locator("#chart-detail-body").inner_text()
    assert "Wilson 95%" in body
    assert f"{observation['x']} / {observation['n']}" in body
    assert "Selected timepoint" in body
    assert "Trial" in body and "Arm" in body
    if observation["wilson95_pct"] is not None:
        low, high = observation["wilson95_pct"]
        assert f"{low:.2f}%" in body and f"{high:.2f}%" in body
    source = page.locator("#chart-detail-source")
    href = observation["source"]["href"]
    if href is None:
        assert source.is_hidden()
    else:
        assert source.get_attribute("href") == href
    close = page.locator("#chart-detail-close")
    assert close.is_visible()
    box = close.bounding_box()
    assert box is not None and box["width"] >= 44 and box["height"] >= 44
    if profile == "phone":
        close.tap()
    else:
        page.keyboard.press("Enter")
    assert page.locator("#chart-detail").is_hidden()


# ---------------------------------------------------------------------------
# Slice 6a: accept every valid producer response and reject the complete
# malformed nested-schema class before exposure (comment 254, findings 1-2)
# ---------------------------------------------------------------------------


def _naive_only_snapshot() -> Snapshot:
    """One therapeutic-naive cohort and no exposed cohort of the same product."""
    product = {
        "Therapeutic ID": "PR_N1",
        "Protein Modality": "Protein",
        "Labelled as Biosimilar?": "No",
        "Progeny of": "",
    }
    return Snapshot(
        dataset_version="1.0.0",
        source_commit=PINNED_COMMIT,
        rows=(
            make_row(
                1,
                "Naivemab",
                "PR_N1",
                "Naive brand",
                x=0,
                n=18,
                exposure="Therapeutic Naive",
                therapeutic=product,
            ),
        ),
        controlled_values={},
        column_definitions={},
    )


@pytest.fixture
def naive_only_view(monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """The real producer view of a baseline-enabled, zero-exposed cohort.

    The published aggregates reuse one group ID at a different level and again
    at a different exposure: both are distinct identities in the frozen wire
    shape, so both responses are valid.
    """
    value = _naive_only_snapshot()
    monkeypatch.setattr(app_module, "_verified_v2_snapshot", lambda: value)
    published = PublishedAggregates(
        diagnostics={
            "missing_product_id": 0,
            "unknown_product_id": 0,
            "missing_or_mismatched_inn": 0,
        },
        groups={
            "Naivemab": (
                PublishedGroup("cohort", "SHARED", "exposed", 12.5, 100),
                PublishedGroup("cohort", "SHARED", "naive", 3.0, 40),
                PublishedGroup("trial", "SHARED", "exposed", 12.5, 100),
                PublishedGroup("inn", "SHARED", "exposed", 12.5, 100),
            )
        },
    )
    monkeypatch.setattr(app_module, "_published_aggregates", lambda _snapshot: published)
    return value


def test_ready_naive_only_response_and_reused_e8_identities_are_accepted(
    browser: Any, open_page: Any, live_server: str, naive_only_view: Snapshot
) -> None:
    """A real `state=ready` body with zero exposed cohorts still displays.

    The same group ID appears at a different level and at a different exposure;
    only an exact `(level, group_id, exposure)` triple is a duplicate.
    """
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/naivemab?baseline=1", wait_until="load")
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()

    payload = page.request.get(f"{live_server}/therapeutics/naivemab/data?baseline=1").json()
    assert payload["state"] == "ready"
    assert payload["dataset_version"] == naive_only_view.dataset_version
    assert payload["panels"]["e3"]["exposed"] == {"cohorts": 0, "observations": []}
    assert payload["panels"]["e3"]["naive"]["cohorts"] == 1
    assert payload["panels"]["kpi"]["naive_cohorts"] == 1
    identities = [
        (group["level"], group["group_id"], group["exposure"])
        for group in payload["panels"]["e8"]["groups"]
    ]
    assert len(identities) == len(set(identities))
    assert ("cohort", "SHARED", "exposed") in identities
    assert ("cohort", "SHARED", "naive") in identities
    assert ("trial", "SHARED", "exposed") in identities


def test_genuine_empty_producer_view_is_accepted(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """The producer's own empty state is a valid response, not recovery."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/pairmab?year_from=2010&year_to=2011", wait_until="load")
    _wait_enhanced(page)
    payload = page.request.get(
        f"{live_server}/therapeutics/pairmab/data?year_from=2010&year_to=2011"
    ).json()
    assert payload["state"] == "empty"
    assert payload["observations"] == []
    assert payload["panels"]["e3"]["exposed"]["cohorts"] == 0
    assert page.locator("#therapeutic-recovery").is_hidden()


def _reload_with_payload(page: Any, live_server: str, payload: dict[str, Any]) -> None:
    """Serve exactly this success body and reload the real detail page."""
    page.unroute("**/therapeutics/*/data*")
    page.route("**/therapeutics/*/data*", lambda route: route.fulfill(json=payload))
    page.goto(page.url, wait_until="load")


def _assert_rejected(page: Any) -> None:
    page.wait_for_function(
        "() => document.getElementById('therapeutic-recovery')?.hidden === false",
        timeout=8000,
    )
    assert page.locator("#therapeutic-charts").is_hidden()
    assert page.locator("#chart-selectors button").count() == 0
    assert page.locator("#chart-detail").is_hidden()


def _first_relation(payload: dict[str, Any]) -> dict[str, Any]:
    for product in payload["panels"]["e1"]["products"]:
        if product["related"]:
            return product["related"][0]
    raise AssertionError("the paired fixture carries no product relation to mutate")


def _drop_e1_species(payload: dict[str, Any]) -> None:
    del payload["panels"]["e1"]["products"][0]["species"]


def _extra_e1_product_key(payload: dict[str, Any]) -> None:
    payload["panels"]["e1"]["products"][0]["trade_name"] = "Unexpected"


def _drop_relation_key(payload: dict[str, Any]) -> None:
    del _first_relation(payload)["href"]


def _invalid_relation_role(payload: dict[str, Any]) -> None:
    _first_relation(payload)["role"] = "sibling"


def _wrong_case_variant_type(payload: dict[str, Any]) -> None:
    payload["panels"]["e1"]["case_variants"] = [{"field": 1, "values": ["brand"]}]


def _drop_trial_year(payload: dict[str, Any]) -> None:
    del payload["panels"]["e2"]["trials"][0]["year"]


def _extra_trial_key(payload: dict[str, Any]) -> None:
    payload["panels"]["e2"]["trials"][0]["arms"] = []


def _invalid_tier(payload: dict[str, Any]) -> None:
    payload["panels"]["e2"]["tier"] = "pooled across everything"


def _invalid_e3_tier(payload: dict[str, Any]) -> None:
    payload["panels"]["e3"]["tier"] = "bogus"


def _invalid_e5_tier(payload: dict[str, Any]) -> None:
    if payload["panels"]["e5"] is None:
        payload["panels"]["e5"] = {"tier": "bogus", "categories": []}
    else:
        payload["panels"]["e5"]["tier"] = "bogus"


def _invalid_e6_tier(payload: dict[str, Any]) -> None:
    assert payload["panels"]["e6"] is not None
    payload["panels"]["e6"]["tier"] = "bogus"


def _invalid_nab_state(payload: dict[str, Any]) -> None:
    payload["observations"][0]["nab"]["state"] = "maybe"


def _invalid_assay_state(payload: dict[str, Any]) -> None:
    payload["observations"][0]["assay_state"] = "maybe"


def _invalid_hypersensitivity_state(payload: dict[str, Any]) -> None:
    payload["observations"][0]["hypersensitivity"]["state"] = "maybe"


def _short_cohort_key(payload: dict[str, Any]) -> None:
    payload["observations"][0]["cohort_key"] = payload["observations"][0]["cohort_key"][:2]


def _null_indication(payload: dict[str, Any]) -> None:
    payload["observations"][0]["indication"] = None


def _null_route(payload: dict[str, Any]) -> None:
    payload["observations"][0]["route"] = None


def _short_wilson_bounds(payload: dict[str, Any]) -> None:
    payload["observations"][0]["wilson95_pct"] = [1.0]


def _wrong_product_id_type(payload: dict[str, Any]) -> None:
    payload["observations"][0]["product_id"] = 7


def _extra_observation_key(payload: dict[str, Any]) -> None:
    payload["observations"][0]["identity"] = "unexpected"


def _missing_kpi_key(payload: dict[str, Any]) -> None:
    del payload["panels"]["kpi"]["trials"]


def _invalid_facet_key(payload: dict[str, Any]) -> None:
    payload["panels"]["controls"]["facets"][0]["key"] = "year"


def _invalid_chip_key(payload: dict[str, Any]) -> None:
    payload["panels"]["controls"]["chips"] = [
        {
            "key": "sort",
            "label": "Sorted",
            "remove_href": "/therapeutics/pairmab",
        }
    ]


def _non_string_query(payload: dict[str, Any]) -> None:
    payload["query"]["comparison"] = 1


def _invalid_focus_kind(payload: dict[str, Any]) -> None:
    payload["focus"]["entries"] = [{"kind": "trial_id", "value": "CT0100", "observations": []}]


def _wrong_focus_ref_type(payload: dict[str, Any]) -> None:
    ref = payload["panels"]["e3"]["exposed"]["observations"][0]
    payload["focus"]["entries"] = [{"kind": "trial", "value": "CT0100", "observations": [str(ref)]}]


def _extra_focus_entry_key(payload: dict[str, Any]) -> None:
    payload["focus"]["entries"][0]["count"] = 1


def _extra_chip_key(payload: dict[str, Any]) -> None:
    chips = payload["panels"]["controls"]["chips"]
    if not chips:
        chips.append({"key": "product", "label": "PR", "remove_href": "/therapeutics/pairmab"})
    chips[0]["sort"] = "label"


@pytest.mark.parametrize(
    "mutate",
    [
        _drop_e1_species,
        _extra_e1_product_key,
        _drop_relation_key,
        _invalid_relation_role,
        _wrong_case_variant_type,
        _drop_trial_year,
        _extra_trial_key,
        _invalid_tier,
        _invalid_e3_tier,
        _invalid_e5_tier,
        _invalid_e6_tier,
        _invalid_nab_state,
        _invalid_assay_state,
        _invalid_hypersensitivity_state,
        _short_cohort_key,
        _null_indication,
        _null_route,
        _short_wilson_bounds,
        _wrong_product_id_type,
        _extra_observation_key,
        _missing_kpi_key,
        _invalid_facet_key,
        _invalid_chip_key,
        _non_string_query,
        _invalid_focus_kind,
        _wrong_focus_ref_type,
        _extra_focus_entry_key,
        _extra_chip_key,
    ],
    ids=[
        "missing-e1-species",
        "extra-e1-product-key",
        "missing-relation-key",
        "invalid-relation-role",
        "wrong-case-variant-type",
        "missing-trial-year",
        "extra-trial-key",
        "invalid-tier",
        "invalid-e3-tier",
        "invalid-e5-tier",
        "invalid-e6-tier",
        "invalid-nab-state",
        "invalid-assay-state",
        "invalid-hypersensitivity-state",
        "short-cohort-key",
        "null-indication",
        "null-route",
        "short-wilson-bounds",
        "wrong-product-id-type",
        "extra-observation-key",
        "missing-kpi-key",
        "invalid-facet-key",
        "invalid-chip-key",
        "non-string-query",
        "invalid-focus-kind",
        "wrong-focus-ref-type",
        "extra-focus-entry-key",
        "extra-chip-key",
    ],
)
def test_enhanced_rejects_each_malformed_schema_variant(
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    mutate: Any,
) -> None:
    """Every malformed nested variant becomes recovery, never enhanced state."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    payload = _data_payload(page, live_server)
    mutate(payload)
    _reload_with_payload(page, live_server, payload)
    _assert_rejected(page)


def _duplicate_e8_identity(payload: dict[str, Any]) -> None:
    groups = payload["panels"]["e8"]["groups"]
    groups.append(json.loads(json.dumps(groups[0])))


def _invalid_e8_level(payload: dict[str, Any]) -> None:
    payload["panels"]["e8"]["groups"][0]["level"] = "study"


def _e8_diagnostics_missing_key(payload: dict[str, Any]) -> None:
    del payload["panels"]["e8"]["diagnostics"]["missing_product_id"]


def _e8_percent_type(payload: dict[str, Any]) -> None:
    payload["panels"]["e8"]["groups"][0]["percent"] = "12.5"


def _extra_e8_group_key(payload: dict[str, Any]) -> None:
    payload["panels"]["e8"]["groups"][0]["arm"] = "A1"


@pytest.mark.parametrize(
    "mutate",
    [_invalid_e8_level, _e8_diagnostics_missing_key, _e8_percent_type, _extra_e8_group_key],
    ids=["invalid-e8-level", "e8-diagnostics-key", "e8-percent-type", "extra-e8-group-key"],
)
def test_enhanced_rejects_a_malformed_e8_variant(
    browser: Any,
    open_page: Any,
    live_server: str,
    naive_only_view: Snapshot,
    mutate: Any,
) -> None:
    """The E8 diagnostics and group identities are validated, not trusted."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/naivemab?baseline=1", wait_until="load")
    _wait_enhanced(page)
    payload = page.request.get(f"{live_server}/therapeutics/naivemab/data?baseline=1").json()
    mutate(payload)
    _reload_with_payload(page, live_server, payload)
    _assert_rejected(page)


# ---------------------------------------------------------------------------
# Slice 6a (spec 005 revision 3): the browser validates structure only and
# fails at the point of use when a rendered reference cannot be resolved.
# ---------------------------------------------------------------------------


def test_structurally_valid_unresolved_visible_reference_aborts_without_partial_results(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """A well-typed missing target used by a visible panel never renders partially."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    payload = _data_payload(page, live_server)
    needed = payload["panels"]["e3"]["exposed"]["observations"][0]
    payload["observations"] = [
        observation
        for observation in payload["observations"]
        if observation["source_index"] != needed
    ]
    _reload_with_payload(page, live_server, payload)
    page.wait_for_function(
        "() => document.getElementById('therapeutic-recovery')?.hidden === false", timeout=8000
    )
    assert page.locator("#therapeutic-charts").is_hidden()
    assert page.locator("#chart-selectors button").count() == 0
    # The native page and its navigation stay complete.
    assert page.locator("#panel-e1").is_visible()
    assert page.locator("#focus-apply-trial").is_visible()

    # A user-triggered Retry renders a valid response for the same request.
    page.unroute("**/therapeutics/*/data*")
    page.click("#therapeutic-retry")
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    page.wait_for_selector("#chart-e3 svg", state="visible", timeout=8000)


def test_enhanced_never_activates_an_unsafe_source_link(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """A structurally valid but unsafe href is not activated in chart details."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    payload = _data_payload(page, live_server)
    ref = payload["observations"][0]["source_index"]
    for observation in payload["observations"]:
        if observation["source_index"] == ref:
            observation["source"]["href"] = "javascript:alert(1)"
    _reload_with_payload(page, live_server, payload)
    _wait_enhanced(page)
    button = page.locator(f'#chart-selectors [data-chart-details="{ref}"]').first
    button.click()
    assert page.locator("#chart-detail").is_visible()
    source = page.locator("#chart-detail-source")
    assert source.is_hidden()
    assert source.get_attribute("href") in (None, "")
    assert page.locator('#chart-detail a[href^="javascript:"]').count() == 0


def _edge_snapshot(rows: list[ProjectedRow]) -> Snapshot:
    return Snapshot(
        dataset_version="1.0.0",
        source_commit=PINNED_COMMIT,
        rows=tuple(rows),
        controlled_values={},
        column_definitions={},
    )


@pytest.fixture
def producer_nab_x_over_n(monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """A real producer body whose NAb cells are parsed independently: x may exceed n."""
    row = make_row(1, "Nabmab", "PR_NAB", "NAB brand", x=5, n=100)
    row.clinical["Number of patients analyzed for nADA"] = "10"
    row.clinical["Number of patients with nADAs"] = "12"
    row.derived["nab_reporting"] = "reported"
    value = _edge_snapshot([row])
    monkeypatch.setattr(app_module, "_verified_v2_snapshot", lambda: value)
    return value


@pytest.mark.parametrize("profile", ["desktop", "phone"])
def test_producer_nab_x_greater_than_n_is_accepted(
    browser: Any,
    open_page: Any,
    live_server: str,
    producer_nab_x_over_n: Snapshot,
    profile: str,
) -> None:
    """Independently parsed NAb cells are accepted even when x > n."""
    viewport = DESKTOP_VIEWPORT if profile == "desktop" else PHONE
    page = page_for(browser, open_page, "light", viewport=viewport, has_touch=profile == "phone")
    page.goto(f"{live_server}/therapeutics/nabmab", wait_until="load")
    _wait_enhanced(page)
    payload = page.request.get(f"{live_server}/therapeutics/nabmab/data").json()
    nab = payload["observations"][0]["nab"]
    assert nab["state"] == "reported"
    assert nab["x"] == 12 and nab["n"] == 10
    assert page.locator("#therapeutic-recovery").is_hidden()
    assert page.locator("#chart-e3 svg").is_visible()


@pytest.fixture
def producer_missing_product(monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """One selected cohort whose product ID is missing, so its focus key is empty."""
    row = make_row(1, "Orphanmab", "", "Unnamed brand", trial_id="CT0100", arm="A1")
    value = _edge_snapshot([row])
    monkeypatch.setattr(app_module, "_verified_v2_snapshot", lambda: value)
    return value


@pytest.mark.parametrize("profile", ["desktop", "phone"])
def test_missing_product_cohort_stays_visible_without_an_empty_focus_control(
    browser: Any,
    open_page: Any,
    live_server: str,
    producer_missing_product: Snapshot,
    profile: str,
) -> None:
    """A missing product ID keeps its cohort visible but never offers an empty key."""
    viewport = DESKTOP_VIEWPORT if profile == "desktop" else PHONE
    page = page_for(browser, open_page, "light", viewport=viewport, has_touch=profile == "phone")
    page.goto(f"{live_server}/therapeutics/orphanmab", wait_until="load")
    _wait_enhanced(page)
    payload = page.request.get(f"{live_server}/therapeutics/orphanmab/data").json()
    empty = [
        entry
        for entry in payload["focus"]["entries"]
        if entry["kind"] == "product" and entry["value"] == ""
    ]
    assert empty and empty[0]["observations"] == [1]
    # The affected cohort remains visible in the native tables.
    assert page.locator('tr.e3-row[data-product=""]').count() >= 1
    # No native or enhanced product control offers the empty key.
    values = page.locator('select[id^="focus"] option').evaluate_all(
        "(nodes) => nodes.map((node) => node.value)"
    )
    assert values and "" not in values
    assert (
        page.locator('#chart-selectors [data-focus-selector][data-focus-kind="product"]').count()
        == 0
    )
    # Another applicable selector still works.
    assert page.locator("#focus-value-trial").is_visible()
    selector = page.locator('#chart-selectors [data-focus-selector][data-focus-kind="trial"]').first
    assert selector.count() == 1
    selector.click()
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match=\"true\"]').length > 0"
    )


@pytest.fixture
def producer_unicode_e8(monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Real E8 CSV whose same-level IDs differ only under UTF-16 ordering."""
    import csv
    import io

    from ida.therapeutics import (
        PUBLISHED_FIELDS,
        PUBLISHED_LEVELS,
        project_published_aggregates,
    )

    row = make_row(1, "Unimab", "PR_U", "Uni brand", trial_id="CT8000", arm="A1")
    value = _edge_snapshot([row])

    def source_row(group_id: str) -> dict[str, str]:
        item = {
            "Therapeutic Assessed for ADA ID": "PR_U",
            "Therapeutic Assessed for ADA INN Name": "Unimab",
            "Therapeutic Exposure Status": "Therapeutic Exposed",
        }
        for _, group_column, percent_column, count_column in PUBLISHED_LEVELS:
            item[group_column] = group_id
            item[percent_column] = "10"
            item[count_column] = "50"
        return item

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(PUBLISHED_FIELDS)
    # U+E000 (BMP) sorts after U+1F48A only under UTF-16 code-unit order.
    for group_id in ("\ue000", "\U0001f48a"):
        writer.writerow([source_row(group_id).get(field, "") for field in PUBLISHED_FIELDS])
    published = project_published_aggregates(value, buffer.getvalue().encode("utf-8"))
    monkeypatch.setattr(app_module, "_verified_v2_snapshot", lambda: value)
    monkeypatch.setattr(app_module, "_published_aggregates", lambda _snapshot: published)
    return value


@pytest.mark.parametrize("profile", ["desktop", "phone"])
def test_producer_unicode_code_point_order_is_accepted(
    browser: Any,
    open_page: Any,
    live_server: str,
    producer_unicode_e8: Snapshot,
    profile: str,
) -> None:
    """Code-point-ordered group IDs are accepted, not re-sorted as UTF-16 units."""
    viewport = DESKTOP_VIEWPORT if profile == "desktop" else PHONE
    page = page_for(browser, open_page, "light", viewport=viewport, has_touch=profile == "phone")
    page.goto(f"{live_server}/therapeutics/unimab", wait_until="load")
    _wait_enhanced(page)
    payload = page.request.get(f"{live_server}/therapeutics/unimab/data").json()
    groups = payload["panels"]["e8"]["groups"]
    by_level: dict[str, list[str]] = {}
    for group in groups:
        by_level.setdefault(group["level"], []).append(group["group_id"])
    for level_ids in by_level.values():
        assert level_ids == sorted(level_ids), level_ids
    assert groups[0]["group_id"] == "\ue000" and groups[1]["group_id"] == "\U0001f48a"
    assert page.locator("#therapeutic-recovery").is_hidden()


# ---------------------------------------------------------------------------
# Slice 6a rework (owner option 1, comment 259): declared enums without
# coercion, representation-only year/integer checks, sink-level source-link
# safety, the empty product-form guard, and distinct real-producer acceptance
# cases per finding class.
# ---------------------------------------------------------------------------


def _page_payload(page: Any, live_server: str) -> dict[str, Any]:
    """The real success body for this page's own detail path and query."""
    from urllib.parse import urlsplit, urlunsplit

    parts = urlsplit(page.url)
    response = page.request.get(
        f"{live_server}{urlunsplit(('', '', parts.path + '/data', parts.query, ''))}"
    )
    assert response.ok
    return response.json()


def _set_year_strings(payload: dict[str, Any]) -> None:
    payload["panels"]["e2"]["trials"][0]["year"] = "20xx"


def _set_observation_start_year_text(payload: dict[str, Any]) -> None:
    payload["observations"][0]["start_year"] = "2020-01-01"


def _set_observation_start_year_word(payload: dict[str, Any]) -> None:
    payload["observations"][0]["start_year"] = "unknown"


@pytest.mark.parametrize(
    "mutate",
    [_set_year_strings, _set_observation_start_year_text, _set_observation_start_year_word],
    ids=["trial-year-nonchronological", "start-year-date-text", "start-year-word"],
)
def test_structurally_valid_year_strings_do_not_cause_recovery(
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    mutate: Any,
) -> None:
    """A `YearKey` is a declared string; only its own chronology is domain."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    payload = _data_payload(page, live_server)
    mutate(payload)
    _reload_with_payload(page, live_server, payload)
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    assert page.locator("#chart-e3 svg").is_visible()
    # The unmodified response remains a control in the same test.
    page.unroute("**/therapeutics/*/data*")
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    assert page.locator("#chart-e3 svg").is_visible()


def _coerced_impact_state(payload: dict[str, Any]) -> None:
    state = payload["observations"][0]["pk_impact"]["state"]
    payload["observations"][0]["pk_impact"]["state"] = [state]


def _coerced_efficacy_impact_state(payload: dict[str, Any]) -> None:
    state = payload["observations"][0]["efficacy_impact"]["state"]
    payload["observations"][0]["efficacy_impact"]["state"] = [state]


def _coerced_e4_mode(payload: dict[str, Any]) -> None:
    payload["panels"]["e4"]["mode"] = [payload["panels"]["e4"]["mode"]]


def _coerced_focus_entry_kind(payload: dict[str, Any]) -> None:
    entries = payload["focus"]["entries"]
    entries[0]["kind"] = [entries[0]["kind"]]


@pytest.mark.parametrize(
    "mutate",
    [
        _coerced_impact_state,
        _coerced_efficacy_impact_state,
        _coerced_e4_mode,
        _coerced_focus_entry_kind,
    ],
    ids=["impact-array-state", "efficacy-array-state", "e4-array-mode", "focus-array-kind"],
)
def test_declared_enum_fields_reject_a_coercible_wrong_wire_type(
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    mutate: Any,
) -> None:
    """A one-element array is not the declared string enum member."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    payload = _data_payload(page, live_server)
    mutate(payload)
    _reload_with_payload(page, live_server, payload)
    _assert_rejected(page)
    assert page.locator("#panel-e1").is_visible()
    assert page.locator("#focus-apply-trial").is_visible()
    assert page.locator("#chart-e3 svg").count() == 0


def test_selected_focus_kind_is_a_string_and_not_an_enum(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """The selected kind is string-typed; wrong wire types are rejected and any
    string is accepted without a browser-imposed focus vocabulary."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    payload = _data_payload(page, live_server)
    payload["focus"]["selected"] = {"kind": 7, "value": "CT0100"}
    _reload_with_payload(page, live_server, payload)
    _assert_rejected(page)
    assert page.locator("#focus-apply-trial").is_visible()

    payload = _data_payload(page, live_server)
    payload["focus"]["selected"] = {"kind": "sector", "value": "oncology"}
    _reload_with_payload(page, live_server, payload)
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    assert page.locator("#chart-e3 svg").is_visible()


def _source_href_variant(href: str) -> Any:
    def mutate(payload: dict[str, Any]) -> None:
        ref = payload["observations"][0]["source_index"]
        for observation in payload["observations"]:
            if observation["source_index"] == ref:
                observation["source"]["href"] = href

    return mutate


@pytest.mark.parametrize(
    "href",
    [
        "//example.invalid/elsewhere",
        "/\\example.invalid/elsewhere",
        "https://example.invalid/elsewhere",
        "https://clinicaltrials.gov.example.invalid/study/NCT01234567",
        "javascript:alert(1)",
        "data:text/html,<p>x</p>",
    ],
    ids=[
        "protocol-relative",
        "backslash-authority",
        "off-registry-https",
        "registry-lookalike-host",
        "javascript-scheme",
        "data-scheme",
    ],
)
def test_source_link_sink_never_activates_an_off_registry_destination(
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    href: str,
) -> None:
    """A parsed destination outside the accepted registries is not activated."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    payload = _data_payload(page, live_server)
    _source_href_variant(href)(payload)
    ref = payload["observations"][0]["source_index"]
    _reload_with_payload(page, live_server, payload)
    _wait_enhanced(page)
    page.locator(f'#chart-selectors [data-chart-details="{ref}"]').first.click()
    assert page.locator("#chart-detail").is_visible()
    source = page.locator("#chart-detail-source")
    assert source.is_hidden()
    assert source.get_attribute("href") in (None, "")
    assert page.locator("#chart-detail a[href]").count() == 0


@pytest.mark.parametrize(
    ("href", "expected"),
    [
        (
            "https://clinicaltrials.gov/study/NCT01234567",
            "https://clinicaltrials.gov/study/NCT01234567",
        ),
        (
            "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2004-001236-23",
            "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2004-001236-23",
        ),
        ("https://doi.org/10.1002/example", "https://doi.org/10.1002/example"),
        ("/therapeutics/pairmab", "{origin}/therapeutics/pairmab"),
    ],
    ids=["clinicaltrials", "eu-register", "doi", "same-origin-path"],
)
def test_source_link_sink_activates_registry_and_same_origin_destinations(
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    href: str,
    expected: str,
) -> None:
    """A safe but noncanonical destination still activates; no recovery."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    payload = _data_payload(page, live_server)
    _source_href_variant(href)(payload)
    ref = payload["observations"][0]["source_index"]
    _reload_with_payload(page, live_server, payload)
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    page.locator(f'#chart-selectors [data-chart-details="{ref}"]').first.click()
    source = page.locator("#chart-detail-source")
    assert source.is_visible()
    assert (source.get_attribute("href") or "").endswith(expected.format(origin=""))


def _published_e8_view(
    monkeypatch: pytest.MonkeyPatch,
    groups: list[tuple[str, str, str]],
) -> Snapshot:
    """Serve a real E8 CSV projected by the producer for these exact groups."""
    import csv
    import io

    from ida.therapeutics import (
        PUBLISHED_FIELDS,
        PUBLISHED_LEVELS,
        project_published_aggregates,
    )

    value = _edge_snapshot(
        [make_row(1, "Reusemab", "PR_R", "Reuse brand", trial_id="CT7000", arm="A1")]
    )
    by_level = {name: (column, percent, count) for name, column, percent, count in PUBLISHED_LEVELS}
    exposure_text = {"exposed": "Therapeutic Exposed", "naive": "Therapeutic Naive"}
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(PUBLISHED_FIELDS)
    for level, group_id, exposure in groups:
        row = {
            "Therapeutic Assessed for ADA ID": "PR_R",
            "Therapeutic Assessed for ADA INN Name": "Reusemab",
            "Therapeutic Exposure Status": exposure_text[exposure],
        }
        for name, (column, percent, count) in by_level.items():
            row[column] = group_id if name == level else ""
            row[percent] = "10" if name == level else ""
            row[count] = "50" if name == level else ""
        writer.writerow([row.get(field, "") for field in PUBLISHED_FIELDS])
    published = project_published_aggregates(value, buffer.getvalue().encode("utf-8"))
    monkeypatch.setattr(app_module, "_verified_v2_snapshot", lambda: value)
    monkeypatch.setattr(app_module, "_published_aggregates", lambda _snapshot: published)
    return value


@pytest.fixture
def producer_e8_reused_levels(monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """The same group ID reused at cohort and trial level."""
    return _published_e8_view(
        monkeypatch,
        [("cohort", "SHARED", "exposed"), ("trial", "SHARED", "exposed")],
    )


@pytest.fixture
def producer_e8_reused_exposures(monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """The same group ID reused across the exposed and naive partitions."""
    return _published_e8_view(
        monkeypatch,
        [("cohort", "SHARED", "exposed"), ("cohort", "SHARED", "naive")],
    )


def _e8_identities(payload: dict[str, Any]) -> list[tuple[str, str, str]]:
    return [
        (group["level"], group["group_id"], group["exposure"])
        for group in payload["panels"]["e8"]["groups"]
    ]


def test_producer_e8_identity_reuse_across_levels_is_accepted(
    browser: Any, open_page: Any, live_server: str, producer_e8_reused_levels: Snapshot
) -> None:
    """The identity is the whole triple; a level reuse is not a duplicate."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/reusemab", wait_until="load")
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    payload = _page_payload(page, live_server)
    assert _e8_identities(payload) == [
        ("cohort", "SHARED", "exposed"),
        ("trial", "SHARED", "exposed"),
    ]


def test_producer_e8_identity_reuse_across_exposures_is_accepted(
    browser: Any, open_page: Any, live_server: str, producer_e8_reused_exposures: Snapshot
) -> None:
    """The identity includes exposure; exposed and naive reuse is valid."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/reusemab?baseline=1", wait_until="load")
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    payload = _page_payload(page, live_server)
    assert _e8_identities(payload) == [
        ("cohort", "SHARED", "exposed"),
        ("cohort", "SHARED", "naive"),
    ]


def test_producer_naive_only_response_displays_without_recovery(
    browser: Any, open_page: Any, live_server: str, naive_only_view: Snapshot
) -> None:
    """A genuinely naive-only ready view (zero exposed cohorts) is displayed."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.goto(f"{live_server}/therapeutics/naivemab?baseline=1", wait_until="load")
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    payload = _page_payload(page, live_server)
    assert payload["state"] == "ready"
    assert payload["panels"]["kpi"]["exposed_cohorts"] == 0
    assert payload["panels"]["kpi"]["naive_cohorts"] == 1
    assert page.locator("#kpi-naive-cohorts .kpi-value").inner_text() == "1"
    assert page.locator("#chart-e3").is_visible()


def test_missing_product_does_not_render_a_product_focus_form_without_scripting(
    browser: Any, open_page: Any, live_server: str, producer_missing_product: Snapshot
) -> None:
    """The two product forms are guarded and another native selector works."""
    page = page_for(
        browser,
        open_page,
        "light",
        viewport=PHONE,
        has_touch=True,
        java_script_enabled=False,
    )
    response = page.goto(f"{live_server}/therapeutics/orphanmab", wait_until="load")
    assert response is not None and response.status == 200
    assert page.locator("#focus-product").count() == 0
    assert page.locator("#focus-e2-product").count() == 0
    assert page.locator('tr.e3-row[data-product=""]').count() >= 1
    assert page.locator("#focus-value-trial").is_visible()
    assert page.locator('#focus-value-trial option[value="CT0100"]').count() == 1
    assert page.locator("#focus-apply-trial").is_visible()
    assert page.locator("form#focus-trial").get_attribute("action") == "/therapeutics/orphanmab"
    # A directly loaded native focus token marks its rows without scripting.
    page.goto(
        f"{live_server}/therapeutics/orphanmab?focus_kind=trial&focus_value=CT0100",
        wait_until="load",
    )
    response = page.request.get(
        f"{live_server}/therapeutics/orphanmab?focus_kind=trial&focus_value=CT0100"
    )
    assert response.ok
    assert "Focus: trial = CT0100" in page.content()
    assert page.locator('[data-therapeutics-focus-match="true"]').count() > 0
    assert page.locator("[data-therapeutics-enhanced]").count() == 0


# ---------------------------------------------------------------------------
# Slice 6a additive evidence (owner work order, comment 262 findings 1-4):
# raw source rows projected by the real producer, served by the unmodified HTTP
# route, with literal visible expectations and the named profile matrix.
# The fixtures, helpers and tests above are unchanged.
# ---------------------------------------------------------------------------

AC8_PROFILES = ("desktop-chromium", "pixel7-chromium", "iphone-webkit")

_RAW_CONTROLLED_FIELDS = ["Table", "Column Header", "Allowed Value", "Value Order"]
_RAW_VARIABLES_FIELDS = ["Table", "Column Header", "Explanation"]


def _raw_text_csv(fields: list[str], records: list[dict[str, str]]) -> bytes:
    """Encode complete source records under an exact field header."""
    import csv
    import io

    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(fields)
    for record in records:
        writer.writerow([record.get(field, "") for field in fields])
    return buffer.getvalue().encode("utf-8")


def _raw_therapeutic_row(
    product_id: str, *, biosimilar: str = "No", progeny: str = ""
) -> dict[str, str]:
    """One complete therapeutics source row under the frozen allowlist."""
    from ida.data_v2 import THERAPEUTIC_FIELDS

    values = dict.fromkeys(THERAPEUTIC_FIELDS, "")
    values.update(
        {
            "Therapeutic ID": product_id,
            "Protein Modality": "Protein",
            "Labelled as Biosimilar?": biosimilar,
            "Progeny of": progeny,
        }
    )
    return values


def _raw_clinical_row(
    index: int,
    inn: str,
    product_id: str,
    *,
    trial: str,
    arm: str,
    x: int = 5,
    n: int = 100,
    route: str = "Subcutaneous",
    target: str = "Anti-Testmab Antibodies",
    exposure: str = "Therapeutic Exposed",
    start: str = "2020-01-01",
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    """One complete clinical source row; only the input cells are set."""
    values = dict.fromkeys(CLINICAL_FIELDS, "")
    values.update(
        {
            "Trial ID": trial,
            "Molecule Assessed for ADA INN Name": inn,
            "Therapeutic Assessed for ADA Trade name": f"{inn} brand",
            "Therapeutic Assessed for ADA ID": product_id,
            "IDC Row identifier": f"{trial}_{arm}_{index:03d}",
            "Immunogenicity testing": target,
            "Therapeutic Exposure Status": exposure,
            "Disease Indication Category": "Cancer and neoplasms",
            "Therapeutic Route of Administration": route,
            "Trial Start Date": start,
            "Number of Patients analyzed for ADA": str(n),
            "Number of ADA+ patients": str(x),
        }
    )
    if extra:
        values.update(extra)
    return values


def _raw_producer_snapshot(tmp_path: Path, clinical, therapeutic) -> Snapshot:
    """Write raw source CSVs and project them with the real `load_snapshot`."""
    from ida.data_v2 import THERAPEUTIC_FIELDS, load_snapshot
    from ida.idc_manifest import V2_RUNTIME_FILES

    payloads = {
        "clinical_trials.csv": _raw_text_csv(CLINICAL_FIELDS, clinical),
        "therapeutics.csv": _raw_text_csv(THERAPEUTIC_FIELDS, therapeutic),
        "controlled_language.csv": _raw_text_csv(
            _RAW_CONTROLLED_FIELDS,
            [
                {
                    "Table": "clinical_trials",
                    "Column Header": "Trial ID",
                    "Allowed Value": "CT0001",
                    "Value Order": "1",
                }
            ],
        ),
        "variables_explained.csv": _raw_text_csv(
            _RAW_VARIABLES_FIELDS,
            [
                {
                    "Table": "clinical_trials",
                    "Column Header": "Trial ID",
                    "Explanation": "Trial identifier.",
                }
            ],
        ),
    }
    for name, payload in payloads.items():
        (tmp_path / name).write_bytes(payload)
    digests = {
        name: hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()
        for name in V2_RUNTIME_FILES
    }
    return load_snapshot(tmp_path, expected_digests=digests)


def _raw_published_view(
    snapshot: Snapshot, inn: str, product_id: str, groups: list[tuple[str, str, str]]
):
    """Project the dedicated E8 source rows with the real producer."""
    from ida.therapeutics import (
        PUBLISHED_FIELDS,
        PUBLISHED_LEVELS,
        project_published_aggregates,
    )

    by_level = {name: (column, percent, count) for name, column, percent, count in PUBLISHED_LEVELS}
    exposure_text = {"exposed": "Therapeutic Exposed", "naive": "Therapeutic Naive"}
    records = []
    for level, group_id, exposure in groups:
        record = dict.fromkeys(PUBLISHED_FIELDS, "")
        record["Therapeutic Assessed for ADA INN Name"] = inn
        record["Therapeutic Assessed for ADA ID"] = product_id
        record["Therapeutic Exposure Status"] = exposure_text[exposure]
        column, percent, count = by_level[level]
        record[column] = group_id
        record[percent] = "10"
        record[count] = "50"
        records.append(record)
    payload = _raw_text_csv(list(PUBLISHED_FIELDS), records)
    return project_published_aggregates(snapshot, payload)


def _serve_raw_ac8(
    monkeypatch: pytest.MonkeyPatch,
    snapshot: Snapshot,
    *,
    inn: str | None = None,
    product_id: str | None = None,
    groups: list[tuple[str, str, str]] | None = None,
) -> Snapshot:
    """Serve the raw-producer snapshot, with optional real-projected E8 groups."""
    monkeypatch.setattr(app_module, "_verified_v2_snapshot", lambda: snapshot)
    if groups is not None:
        assert inn is not None and product_id is not None
        published = _raw_published_view(snapshot, inn, product_id, groups)
        monkeypatch.setattr(app_module, "_published_aggregates", lambda _snapshot: published)
    return snapshot


@pytest.fixture
def ac8_nab_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Raw source with independently parsed nADA cells x=12 over n=10."""
    clinical = [
        _raw_clinical_row(
            1,
            "Nabsourcemab",
            "PR_NS",
            trial="CT1400",
            arm="A1",
            x=5,
            n=100,
            extra={
                "Number of patients analyzed for nADA": "10",
                "Number of patients with nADAs": "12",
            },
        )
    ]
    snapshot = _raw_producer_snapshot(tmp_path, clinical, [_raw_therapeutic_row("PR_NS")])
    return _serve_raw_ac8(monkeypatch, snapshot)


@pytest.fixture
def ac8_naive_only_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Raw source with only a therapeutic-naive cohort and reused E8 identities."""
    clinical = [
        _raw_clinical_row(
            1,
            "Naivesourcemab",
            "PR_NV",
            trial="CT1500",
            arm="A1",
            x=0,
            n=18,
            exposure="Therapeutic Naive",
        )
    ]
    snapshot = _raw_producer_snapshot(tmp_path, clinical, [_raw_therapeutic_row("PR_NV")])
    groups = [
        (level, "SHARED", exposure)
        for level in ("cohort", "trial", "product", "inn")
        for exposure in ("exposed", "naive")
    ]
    return _serve_raw_ac8(
        monkeypatch,
        snapshot,
        inn="Naivesourcemab",
        product_id="PR_NV",
        groups=groups,
    )


@pytest.fixture
def ac8_e8_levels_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Raw source whose E8 group ID is reused at cohort and trial level."""
    clinical = [
        _raw_clinical_row(1, "Levelsourcemab", "PR_LV", trial="CT1600", arm="A1", x=6, n=60)
    ]
    snapshot = _raw_producer_snapshot(tmp_path, clinical, [_raw_therapeutic_row("PR_LV")])
    groups = [("cohort", "SHARED", "exposed"), ("trial", "SHARED", "exposed")]
    return _serve_raw_ac8(
        monkeypatch,
        snapshot,
        inn="Levelsourcemab",
        product_id="PR_LV",
        groups=groups,
    )


@pytest.fixture
def ac8_e8_exposures_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Raw source whose E8 group ID is reused across the two exposure partitions."""
    clinical = [
        _raw_clinical_row(1, "Exposuresourcemab", "PR_EV", trial="CT1700", arm="A1", x=7, n=70),
        _raw_clinical_row(
            2,
            "Exposuresourcemab",
            "PR_EV",
            trial="CT1700",
            arm="A1",
            x=1,
            n=20,
            exposure="Therapeutic Naive",
            start="2019-01-01",
        ),
    ]
    snapshot = _raw_producer_snapshot(tmp_path, clinical, [_raw_therapeutic_row("PR_EV")])
    groups = [("cohort", "SHARED", "exposed"), ("cohort", "SHARED", "naive")]
    return _serve_raw_ac8(
        monkeypatch,
        snapshot,
        inn="Exposuresourcemab",
        product_id="PR_EV",
        groups=groups,
    )


@pytest.fixture
def ac8_unicode_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Raw source with E8 group IDs that differ only in code-point order."""
    clinical = [
        _raw_clinical_row(1, "Unicodesourcemab", "PR_UV", trial="CT1800", arm="A1", x=8, n=80)
    ]
    snapshot = _raw_producer_snapshot(tmp_path, clinical, [_raw_therapeutic_row("PR_UV")])
    groups = [("cohort", "\ue000", "exposed"), ("cohort", "\U0001f48a", "exposed")]
    return _serve_raw_ac8(
        monkeypatch,
        snapshot,
        inn="Unicodesourcemab",
        product_id="PR_UV",
        groups=groups,
    )


@pytest.fixture
def ac8_missing_product_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Raw source with one visible cohort whose product ID is missing."""
    clinical = [_raw_clinical_row(1, "Orphansourcemab", "", trial="CT0100", arm="A1", x=4, n=40)]
    snapshot = _raw_producer_snapshot(tmp_path, clinical, [_raw_therapeutic_row("PR_UNUSED")])
    return _serve_raw_ac8(monkeypatch, snapshot)


@pytest.fixture
def ac8_empty_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Raw source whose only cohort is excluded by a real year filter."""
    clinical = [
        _raw_clinical_row(1, "Emptysourcemab", "PR_ES", trial="CT1900", arm="A1", x=9, n=90)
    ]
    snapshot = _raw_producer_snapshot(tmp_path, clinical, [_raw_therapeutic_row("PR_ES")])
    return _serve_raw_ac8(monkeypatch, snapshot)


def _ac8_page(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    profile: str,
    *,
    scheme: str = "light",
    java_script_enabled: bool = True,
) -> Any:
    """Open the named frozen profile: desktop Chromium, Pixel 7 or iPhone."""
    extra = {"java_script_enabled": java_script_enabled}
    if profile == "desktop-chromium":
        return page_for(browser, open_page, scheme, viewport=DESKTOP_VIEWPORT, **extra)
    if profile == "pixel7-chromium":
        return phone_page_for(browser, playwright_session, open_page, "chromium", scheme, **extra)
    assert profile == "iphone-webkit"
    engine = request.getfixturevalue("webkit_browser")
    return phone_page_for(engine, playwright_session, open_page, "webkit", scheme, **extra)


def _visible_e8_rows(page: Any) -> list[tuple[str, str, str, str, str]]:
    """The exactly rendered E8 table: level, group, exposure, percent, denominator.

    The E8 panel sits in a collapsed `<details>`, so its cells have text but no
    layout; `text_content()` reads exactly the rendered characters.
    """
    rows = []
    for row in page.locator("#e8-groups tr.e8-group-row").all():
        rows.append(
            (
                row.get_attribute("data-level") or "",
                (row.locator('[data-label="Source group"]').text_content() or "").strip(),
                (row.locator('[data-label="Exposure partition"]').text_content() or "").strip(),
                (row.locator('[data-label="Published percent"]').text_content() or "").strip(),
                (row.locator('[data-label="Source denominator"]').text_content() or "").strip(),
            )
        )
    return rows


def _forward_native_post_redirects(page: Any, live_server: str) -> list[str]:
    """Fulfil a same-origin native form POST and forward only a same-origin redirect.

    The shared loopback guard intentionally aborts every redirect, and Playwright
    cannot fulfil a 3xx status. The server-issued `Location` is therefore turned
    into a zero-delay HTML refresh to that exact target, which is requested
    normally (and guarded). Both the POST target and the resolved redirect target
    must be the exact loopback origin; anything else is not forwarded. The
    returned list records each forwarded POST URL for the test to assert.
    """
    pattern = "**/therapeutics/*"
    forwarded: list[str] = []

    def handler(route: Any) -> None:
        request = route.request
        if request.method != "POST":
            route.fallback()
            return
        assert is_exact_loopback(request.url, live_server)
        response = route.fetch(max_redirects=0)
        assert 300 <= response.status < 400
        location = response.headers.get("location")
        assert location
        target = urljoin(request.url, location)
        assert is_exact_loopback(target, live_server)
        forwarded.append(request.url)
        refreshed = target.replace("&", "&amp;")
        route.fulfill(
            status=200,
            headers={"content-type": "text/html; charset=utf-8"},
            body=(f'<!doctype html><meta http-equiv="refresh" content="0; url={refreshed}">'),
        )

    page.route(pattern, handler)
    return forwarded


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_raw_source_nab_x_over_n_renders_not_reported_cells(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    ac8_nab_source: Snapshot,
    profile: str,
) -> None:
    """The visible NAb cell keeps the source-derived state and its own counts."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.goto(f"{live_server}/therapeutics/nabsourcemab", wait_until="load")
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    row = page.locator("#e7-cohorts tr.e7-cohort-row")
    assert row.count() == 1
    assert row.get_attribute("data-nab-state") == "not_reported"
    cell = row.locator('td[data-label="NAb"]')
    assert cell.get_attribute("data-nab-x") == "12"
    assert cell.get_attribute("data-nab-n") == "10"
    assert " ".join(cell.inner_text().split()) == ("Not reported nADA-positive 12 nADA analyzed 10")
    assert page.locator(".nab-ratio").count() == 0
    payload = _page_payload(page, live_server)
    assert payload["observations"][0]["nab"]["state"] == "not_reported"


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_raw_source_naive_only_view_renders_exact_e8_entries(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    ac8_naive_only_source: Snapshot,
    profile: str,
) -> None:
    """Zero exposed cohorts render, and every reused E8 identity is visible in order."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.goto(f"{live_server}/therapeutics/naivesourcemab?baseline=1", wait_until="load")
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    assert page.locator("#kpi-exposed-cohorts .kpi-value").inner_text() == "0"
    assert page.locator("#kpi-naive-cohorts .kpi-value").inner_text() == "1"
    assert page.locator("#e3-exposed-marks tbody tr").count() == 0
    assert page.locator("#e3-naive-marks tbody tr").count() == 1
    exposed_text = "Therapeutic exposed (published)"
    naive_text = "Therapeutic-naive baseline (published)"
    assert _visible_e8_rows(page) == [
        ("cohort", "SHARED", exposed_text, "10.00%", "50"),
        ("cohort", "SHARED", naive_text, "10.00%", "50"),
        ("trial", "SHARED", exposed_text, "10.00%", "50"),
        ("trial", "SHARED", naive_text, "10.00%", "50"),
        ("product", "SHARED", exposed_text, "10.00%", "50"),
        ("product", "SHARED", naive_text, "10.00%", "50"),
        ("inn", "SHARED", exposed_text, "10.00%", "50"),
        ("inn", "SHARED", naive_text, "10.00%", "50"),
    ]


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_raw_source_e8_reuse_across_levels_renders_both_rows(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    ac8_e8_levels_source: Snapshot,
    profile: str,
) -> None:
    """A level reuse is one accepted response with two visible E8 rows."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.goto(f"{live_server}/therapeutics/levelsourcemab", wait_until="load")
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    exposed_text = "Therapeutic exposed (published)"
    assert _visible_e8_rows(page) == [
        ("cohort", "SHARED", exposed_text, "10.00%", "50"),
        ("trial", "SHARED", exposed_text, "10.00%", "50"),
    ]


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_raw_source_e8_reuse_across_exposures_renders_both_rows(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    ac8_e8_exposures_source: Snapshot,
    profile: str,
) -> None:
    """An exposure reuse is one accepted response with exposed before naive."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.goto(f"{live_server}/therapeutics/exposuresourcemab?baseline=1", wait_until="load")
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    assert _visible_e8_rows(page) == [
        ("cohort", "SHARED", "Therapeutic exposed (published)", "10.00%", "50"),
        ("cohort", "SHARED", "Therapeutic-naive baseline (published)", "10.00%", "50"),
    ]


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_raw_source_unicode_group_ids_render_in_code_point_order(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    ac8_unicode_source: Snapshot,
    profile: str,
) -> None:
    """U+E000 sorts before U+1F48A, as the producer emits it."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.goto(f"{live_server}/therapeutics/unicodesourcemab", wait_until="load")
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    assert [row[1] for row in _visible_e8_rows(page)] == ["\ue000", "\U0001f48a"]


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_raw_source_empty_view_renders_the_exact_empty_ui(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    ac8_empty_source: Snapshot,
    profile: str,
) -> None:
    """A genuinely empty filtered view shows the exact empty state, not recovery."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.goto(
        f"{live_server}/therapeutics/emptysourcemab?year_from=2010&year_to=2011",
        wait_until="load",
    )
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    assert page.locator("#therapeutic-empty").inner_text() == ("No cohorts match these filters.")
    assert page.locator("#therapeutic-ready").count() == 0
    assert page.locator("#e3-exposed-marks tbody tr").count() == 0
    assert page.locator("#chart-selectors button").count() == 0
    assert page.locator("#kpi-exposed-cohorts .kpi-value").inner_text() == "0"
    payload = _page_payload(page, live_server)
    assert payload["state"] == "empty"
    assert payload["observations"] == []


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_raw_source_missing_product_keeps_the_cohort_and_native_focus_works(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    ac8_missing_product_source: Snapshot,
    profile: str,
) -> None:
    """The empty product key is never offered; a real native selector still applies."""
    page = _ac8_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        java_script_enabled=False,
    )
    response = page.goto(f"{live_server}/therapeutics/orphansourcemab", wait_until="load")
    assert response is not None and response.status == 200
    _forward_native_post_redirects(page, live_server)
    assert page.locator("#focus-product").count() == 0
    assert page.locator("#focus-e2-product").count() == 0
    assert page.locator('tr.e3-row[data-product=""]').count() == 1
    assert page.locator("#focus-value-trial").is_visible()
    assert page.locator('#focus-value-trial option[value="CT0100"]').count() == 1
    forwarded = _forward_native_post_redirects(page, live_server)
    page.locator("#focus-value-trial").select_option("CT0100")
    with page.expect_navigation(wait_until="load"):
        page.locator("#focus-apply-trial").click()
    assert len(forwarded) == 1 and forwarded[0].endswith("/therapeutics/orphansourcemab")
    assert page.locator("#focus-value-trial").input_value() == "CT0100"
    assert "Focus: trial = CT0100" in page.content()
    assert page.locator('[data-therapeutics-focus-match="true"]').count() >= 1
    assert (
        page.locator('tr.e3-row[data-product=""]').get_attribute("data-therapeutics-focus-match")
        == "true"
    )
    assert page.locator("[data-therapeutics-enhanced]").count() == 0


# ---------------------------------------------------------------------------
# Representation-only integers: well-typed values never trigger recovery, while
# a reference actually needed for rendering still aborts (comment 262 finding 4).
# These tests mutate a real success body in the browser only; they are isolated
# browser response controls, labelled apart from the unmodified producer
# controls above.
# ---------------------------------------------------------------------------


_INTEGER_MUTATIONS = [
    ("negative-nab-n", lambda payload: payload["observations"][0]["nab"].__setitem__("n", -1)),
    ("negative-nab-x", lambda payload: payload["observations"][0]["nab"].__setitem__("x", -3)),
    ("negative-observation-n", lambda payload: payload["observations"][0].__setitem__("n", -5)),
    ("negative-observation-x", lambda payload: payload["observations"][0].__setitem__("x", -2)),
    (
        "negative-kpi-count",
        lambda payload: payload["panels"]["kpi"].__setitem__("exposed_cohorts", -1),
    ),
]


@pytest.mark.parametrize("case,mutate", _INTEGER_MUTATIONS, ids=[c[0] for c in _INTEGER_MUTATIONS])
def test_representation_only_integers_are_accepted(
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    case: str,
    mutate: Any,
) -> None:
    """Any declared integer is structurally valid, including a negative NAb count."""
    page = page_for(browser, open_page, "light", viewport=DESKTOP_VIEWPORT)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    payload = _data_payload(page, live_server)
    mutate(payload)
    _reload_with_payload(page, live_server, payload)
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    assert page.locator("#therapeutic-charts").is_visible()


def test_unused_observation_is_not_a_rendering_dependency(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """An extra well-typed observation that no panel references does not abort."""
    page = page_for(browser, open_page, "light", viewport=DESKTOP_VIEWPORT)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    payload = _data_payload(page, live_server)
    template = json.loads(json.dumps(payload["observations"][0]))
    template["source_index"] = 99999
    payload["observations"].append(template)
    _reload_with_payload(page, live_server, payload)
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    assert page.locator("#therapeutic-charts").is_visible()
    assert page.locator('#chart-selectors [data-chart-details="99999"]').count() == 0


# ---------------------------------------------------------------------------
# Slice 6a evidence delta (owner work order, comment 264 option 1): the real
# E8 disclosure is actually opened and its cells are visible, the enhanced
# missing-product path runs on every named profile, and the representation-only
# integer/reference acceptance cases run under those same profiles. Additive
# only: every fixture, helper and test above stays unchanged.
# ---------------------------------------------------------------------------

_E8_CELL_LABELS = (
    "Level",
    "Source group",
    "Exposure partition",
    "Published percent",
    "Source denominator",
)


def _open_e8_disclosure(page: Any) -> None:
    """Activate the real E8 disclosure and require the details element to open."""
    panel = page.locator("#panel-e8")
    assert panel.count() == 1
    assert panel.get_attribute("open") is None, "E8 starts closed"
    page.locator("#panel-e8 > summary#e8-heading").click()
    page.wait_for_function("() => document.getElementById('panel-e8')?.open === true")
    assert panel.get_attribute("open") is not None
    assert page.locator("#e8-groups").is_visible()


def _opened_e8_entries(page: Any) -> list[tuple[str, str, str, str, str]]:
    """The visible, opened E8 table as complete level/group/exposure/pct/n rows."""
    rows: list[tuple[str, str, str, str, str]] = []
    for row in page.locator("#e8-groups tr.e8-group-row").all():
        values: list[str] = []
        for label in _E8_CELL_LABELS:
            cell = row.locator(f'[data-label="{label}"]')
            assert cell.count() == 1, f"E8 row has no single {label} cell"
            assert cell.is_visible(), f"E8 {label} cell is not visible after opening"
            values.append(" ".join((cell.inner_text() or "").split()))
        rows.append((values[0], values[1], values[2], values[3], values[4]))
    return rows


_EXPOSED_E8_TEXT = "Therapeutic exposed (published)"
_NAIVE_E8_TEXT = "Therapeutic-naive baseline (published)"


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_opened_e8_disclosure_shows_every_naive_only_entry(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    ac8_naive_only_source: Snapshot,
    profile: str,
) -> None:
    """Opening the real disclosure reveals all eight naive-only entries in order."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.goto(f"{live_server}/therapeutics/naivesourcemab?baseline=1", wait_until="load")
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    _open_e8_disclosure(page)
    assert _opened_e8_entries(page) == [
        ("cohort", "SHARED", _EXPOSED_E8_TEXT, "10.00%", "50"),
        ("cohort", "SHARED", _NAIVE_E8_TEXT, "10.00%", "50"),
        ("trial", "SHARED", _EXPOSED_E8_TEXT, "10.00%", "50"),
        ("trial", "SHARED", _NAIVE_E8_TEXT, "10.00%", "50"),
        ("product", "SHARED", _EXPOSED_E8_TEXT, "10.00%", "50"),
        ("product", "SHARED", _NAIVE_E8_TEXT, "10.00%", "50"),
        ("inn", "SHARED", _EXPOSED_E8_TEXT, "10.00%", "50"),
        ("inn", "SHARED", _NAIVE_E8_TEXT, "10.00%", "50"),
    ]


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_opened_e8_disclosure_shows_both_level_reuse_entries(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    ac8_e8_levels_source: Snapshot,
    profile: str,
) -> None:
    """Opening the real disclosure reveals the complete reused-level entries."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.goto(f"{live_server}/therapeutics/levelsourcemab", wait_until="load")
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    _open_e8_disclosure(page)
    assert _opened_e8_entries(page) == [
        ("cohort", "SHARED", _EXPOSED_E8_TEXT, "10.00%", "50"),
        ("trial", "SHARED", _EXPOSED_E8_TEXT, "10.00%", "50"),
    ]


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_opened_e8_disclosure_shows_both_exposure_reuse_entries(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    ac8_e8_exposures_source: Snapshot,
    profile: str,
) -> None:
    """Opening the real disclosure reveals exposed before naive, each complete."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.goto(f"{live_server}/therapeutics/exposuresourcemab?baseline=1", wait_until="load")
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    _open_e8_disclosure(page)
    assert _opened_e8_entries(page) == [
        ("cohort", "SHARED", _EXPOSED_E8_TEXT, "10.00%", "50"),
        ("cohort", "SHARED", _NAIVE_E8_TEXT, "10.00%", "50"),
    ]


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_opened_e8_disclosure_shows_unicode_entries_in_code_point_order(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    ac8_unicode_source: Snapshot,
    profile: str,
) -> None:
    """Opening the real disclosure reveals both Unicode entries with all cells."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.goto(f"{live_server}/therapeutics/unicodesourcemab", wait_until="load")
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    _open_e8_disclosure(page)
    assert _opened_e8_entries(page) == [
        ("cohort", "\ue000", _EXPOSED_E8_TEXT, "10.00%", "50"),
        ("cohort", "\U0001f48a", _EXPOSED_E8_TEXT, "10.00%", "50"),
    ]


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_real_missing_product_source_keeps_the_enhanced_cohort_and_another_focus(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    ac8_missing_product_source: Snapshot,
    profile: str,
) -> None:
    """The enhanced path keeps the cohort, never offers the empty key, and focuses."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.goto(f"{live_server}/therapeutics/orphansourcemab", wait_until="load")
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    payload = _page_payload(page, live_server)
    empty = [
        entry
        for entry in payload["focus"]["entries"]
        if entry["kind"] == "product" and entry["value"] == ""
    ]
    assert empty and empty[0]["observations"] == [1]
    cohort = page.locator('#e3-exposed-marks tr.e3-row[data-product=""]')
    assert cohort.count() == 1
    assert cohort.is_visible()
    # No native or enhanced product control offers the empty option.
    assert page.locator("#focus-product").count() == 0
    assert page.locator("#focus-e2-product").count() == 0
    values = page.locator('select[id^="focus"] option').evaluate_all(
        "(nodes) => nodes.map((node) => node.value)"
    )
    assert values and "" not in values
    assert (
        page.locator('#chart-selectors [data-focus-selector][data-focus-kind="product"]').count()
        == 0
    )
    # Another applicable selector actually operates on that exact cohort.
    selector = page.locator(
        '#chart-selectors [data-focus-selector][data-focus-kind="trial"][data-focus-value="CT0100"]'
    )
    assert selector.count() == 1
    selector.click()
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match=\"true\"]').length > 0"
    )
    assert cohort.get_attribute("data-therapeutics-focus-match") == "true"
    assert page.locator("#linked-focus-status").inner_text().startswith("Focus: trial = CT0100")


@pytest.mark.parametrize("profile", AC8_PROFILES)
@pytest.mark.parametrize(
    "case,mutate", _INTEGER_MUTATIONS, ids=[case[0] for case in _INTEGER_MUTATIONS]
)
def test_representation_only_integers_are_accepted_on_each_named_profile(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    profile: str,
    case: str,
    mutate: Any,
) -> None:
    """Every declared integer representation applies without recovery per profile."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    payload = _data_payload(page, live_server)
    mutate(payload)
    _reload_with_payload(page, live_server, payload)
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    assert page.locator("#therapeutic-charts").is_visible()


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_nonpositive_unused_reference_is_structurally_accepted(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    profile: str,
) -> None:
    """A nonpositive unused `Ref` is a declared integer, not a rendering dependency."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    payload = _data_payload(page, live_server)
    payload["focus"]["entries"].append(
        {"kind": "route", "value": "Unrepresented route", "observations": [-9]}
    )
    _reload_with_payload(page, live_server, payload)
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    assert page.locator("#therapeutic-charts").is_visible()
    assert (
        page.locator('[data-focus-selector][data-focus-value="Unrepresented route"]').count() == 0
    )


# ---------------------------------------------------------------------------
# Spec 005 revision 3, slice 6b: fallback Clear/reapply, general year ranges and
# disclosure state
# ---------------------------------------------------------------------------


def test_native_clear_and_reapply_when_the_initial_enhanced_load_fails(
    browser: Any, open_page: Any, live_server: str, paired_snapshot: Snapshot
) -> None:
    """A failed initial load leaves Clear and reselection as real native actions."""
    page = page_for(browser, open_page, "light", viewport=PHONE, has_touch=True)
    page.route("**/therapeutics/pairmab/data*", lambda route: route.abort())
    page.goto(
        f"{live_server}/therapeutics/pairmab"
        "?comparison=originator-only&focus_kind=trial&focus_value=CT0100",
        wait_until="load",
    )
    page.wait_for_function(
        "() => document.getElementById('therapeutic-recovery')?.hidden === false"
    )
    assert "focus_kind=trial" in page.url and "focus_value=CT0100" in page.url
    assert page.locator('[data-therapeutics-focus-match="true"]').count() > 0

    # While the native page owns the document, Clear is a real native GET.
    with page.expect_navigation(wait_until="load"):
        page.click("#linked-focus-clear")
    assert "focus_kind" not in page.url and "focus_value" not in page.url
    assert "comparison=originator-only" in page.url
    assert page.locator("#filter-comparison-originator-only").is_checked()
    assert page.locator("[data-therapeutics-focus-match]").count() == 0
    assert "No focus selected" in page.locator("#linked-focus-status").inner_text()

    # Reselecting the very same trial after Clear applies it again, and the
    # applied scientific filter/comparison mode survives the native round trip.
    _forward_native_post_redirects(page, live_server)
    with page.expect_navigation(wait_until="load"):
        page.select_option("#focus-value-trial", "CT0100")
        page.click("#focus-apply-trial")
    page.wait_for_url(re.compile(r"focus_value=CT0100"))
    assert "focus_kind=trial" in page.url and "focus_value=CT0100" in page.url
    assert "comparison=originator-only" in page.url
    assert page.locator('[data-therapeutics-focus-match="true"]').count() > 0
    assert "Focus: trial = CT0100" in page.locator("#linked-focus-status").inner_text()

    # The exact selected marks must match the server's independent membership,
    # not just the status label.
    payload = page.request.get(
        f"{live_server}/therapeutics/pairmab/data"
        "?comparison=originator-only&focus_kind=trial&focus_value=CT0100"
    ).json()
    expected = {
        ref
        for entry in payload["focus"]["entries"]
        if entry["kind"] == "trial" and entry["value"] == "CT0100"
        for ref in entry["observations"]
    }
    assert expected
    mismatches = page.evaluate(
        """(selected) => {
            const chosen = new Set(selected);
            const wrong = [];
            for (const mark of document.querySelectorAll('[data-focus-refs]')) {
                const refs = (mark.getAttribute('data-focus-refs') || '')
                    .split(',').filter((part) => part !== '').map(Number);
                if (!refs.length) continue;
                const hits = refs.filter((ref) => chosen.has(ref)).length;
                const want = hits === refs.length ? 'true' : hits === 0 ? 'none' : 'partial';
                const got = mark.getAttribute('data-therapeutics-focus-match');
                if (got !== want) wrong.push({ refs, want, got });
            }
            return wrong;
        }""",
        sorted(expected),
    )
    assert mismatches == []

    # Once a validated enhanced view owns the page, Clear is transient and adds
    # no history entry.
    page.unroute("**/therapeutics/pairmab/data*")
    page.click("#therapeutic-retry")
    _wait_enhanced(page)
    url = page.url
    page.click("#linked-focus-clear")
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match]').length === 0"
    )
    assert page.url == url


@pytest.fixture
def ac8_years_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Raw source whose cohorts start in 2010, 2020 and 2030."""
    clinical = [
        _raw_clinical_row(1, "Yearrangemab", "PR_YR", trial="CT2010", arm="A1", start="2010-01-01"),
        _raw_clinical_row(2, "Yearrangemab", "PR_YR", trial="CT2020", arm="A2", start="2020-01-01"),
        _raw_clinical_row(3, "Yearrangemab", "PR_YR", trial="CT2030", arm="A3", start="2030-01-01"),
    ]
    snapshot = _raw_producer_snapshot(tmp_path, clinical, [_raw_therapeutic_row("PR_YR")])
    return _serve_raw_ac8(monkeypatch, snapshot)


def _year_marks(page: Any) -> dict[str, str | None]:
    """The focus state of every rendered E2 cohort row, keyed by trial ID."""
    states = page.evaluate(
        """() => [...document.querySelectorAll('#panel-e2 tr.cohort-row')]
            .map((row) => ({
                key: row.getAttribute('data-cohort-key') || '',
                mark: row.getAttribute('data-therapeutics-focus-match'),
            }))"""
    )
    return {state["key"].split(" / ")[0]: state["mark"] for state in states}


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_general_inclusive_year_range_operates_in_enhanced_controls(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    ac8_years_source: Snapshot,
    profile: str,
) -> None:
    """An arbitrary inclusive range focuses, shows zero matches and clears in place."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.goto(f"{live_server}/therapeutics/yearrangemab?year_from=2000", wait_until="load")
    _wait_enhanced(page)
    url = page.url
    kpi = page.locator("#therapeutic-kpi").inner_text()
    assert page.locator("#filter-year-from").input_value() == "2000"

    # The table-context control offers the same general range entry.
    page.fill("#focus-range-e2-from", "2025")
    page.fill("#focus-range-e2-to", "2035")
    page.click("#focus-range-e2-apply")
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match=\"true\"]').length > 0"
    )
    assert page.url == url
    assert "year = 2025..2035" in page.locator("#linked-focus-status").inner_text()
    assert _year_marks(page) == {"CT2010": "none", "CT2020": "none", "CT2030": "true"}

    # The global control takes an arbitrary inclusive 2015..2025 entry.
    page.fill("#focus-range-from", "2015")
    page.fill("#focus-range-to", "2025")
    page.click("#focus-range-apply")
    page.wait_for_function(
        "() => (document.getElementById('linked-focus-status')?.textContent || '')"
        ".includes('year = 2015..2025')"
    )
    assert page.url == url
    assert _year_marks(page) == {"CT2010": "none", "CT2020": "true", "CT2030": "none"}
    assert page.locator("#therapeutic-kpi").inner_text() == kpi

    # A range with no visible match still selects the token, keeps totals and
    # marks every visible row as a readable nonmatch.
    page.fill("#focus-range-from", "1990")
    page.fill("#focus-range-to", "1995")
    page.click("#focus-range-apply")
    page.wait_for_function(
        "() => (document.getElementById('linked-focus-status')?.textContent || '')"
        ".includes('0 selected rows')"
    )
    assert _year_marks(page) == {"CT2010": "none", "CT2020": "none", "CT2030": "none"}
    assert page.locator("#therapeutic-kpi").inner_text() == kpi

    page.click("#linked-focus-clear")
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match]').length === 0"
    )
    assert page.url == url
    assert page.locator("#filter-year-from").input_value() == "2000"


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_native_general_year_range_round_trips_with_filters(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    ac8_years_source: Snapshot,
    profile: str,
) -> None:
    """The no-script range helper feeds the native focus validation and keeps filters."""
    page = _ac8_page(
        request, playwright_session, browser, open_page, profile, java_script_enabled=False
    )
    _forward_native_post_redirects(page, live_server)
    page.goto(f"{live_server}/therapeutics/yearrangemab?year_from=2000", wait_until="load")
    page.fill("#focus-range-from", "2015")
    page.fill("#focus-range-to", "2025")
    with page.expect_navigation(wait_until="load"):
        page.click("#focus-range-apply")
    page.wait_for_url(re.compile(r"focus_value=2015\.\.2025"))
    assert "focus_kind=year" in page.url and "focus_value=2015..2025" in page.url
    assert "year_from=2000" in page.url
    assert "Focus: year = 2015..2025" in page.locator("#linked-focus-status").inner_text()
    assert _year_marks(page) == {"CT2010": "none", "CT2020": "true", "CT2030": "none"}

    # Clear is a real native navigation that drops the focus pair but keeps the
    # scientific filter, and the same range can then be applied again.
    with page.expect_navigation(wait_until="load"):
        page.click("#linked-focus-clear")
    assert "focus_kind" not in page.url
    assert "year_from=2000" in page.url
    assert page.locator("[data-therapeutics-focus-match]").count() == 0
    page.fill("#focus-range-from", "2015")
    page.fill("#focus-range-to", "2025")
    with page.expect_navigation(wait_until="load"):
        page.click("#focus-range-apply")
    page.wait_for_url(re.compile(r"focus_value=2015\.\.2025"))
    assert "focus_value=2015..2025" in page.url
    assert _year_marks(page) == {"CT2010": "none", "CT2020": "true", "CT2030": "none"}

    # A range with no visible match is still a valid token and marks none.
    page.fill("#focus-range-from", "1990")
    page.fill("#focus-range-to", "1995")
    with page.expect_navigation(wait_until="load"):
        page.click("#focus-range-apply")
    page.wait_for_url(re.compile(r"focus_value=1990\.\.1995"))
    assert "focus_value=1990..1995" in page.url
    assert "Focus: year = 1990..1995" in page.locator("#linked-focus-status").inner_text()
    assert _year_marks(page) == {"CT2010": "none", "CT2020": "none", "CT2030": "none"}


@pytest.mark.parametrize("profile", AC8_PROFILES)
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_chart_detail_trigger_expanded_state_and_focus_restore(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Open/Close keeps aria-expanded truthful and returns focus to the trigger."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile, scheme=scheme)
    page.goto(f"{live_server}/therapeutics/pairmab", wait_until="load")
    _wait_enhanced(page)
    button = page.locator("#chart-selectors [data-chart-details]").first
    ref = button.get_attribute("data-chart-details")
    assert ref is not None
    if profile == "desktop-chromium":
        button.focus()
        page.keyboard.press("Enter")
    else:
        button.tap()
    assert page.locator("#chart-detail").is_visible()
    assert button.get_attribute("aria-expanded") == "true"
    close = page.locator("#chart-detail-close")
    if profile == "desktop-chromium":
        page.keyboard.press("Enter")
    else:
        close.tap()
    assert page.locator("#chart-detail").is_hidden()
    assert button.get_attribute("aria-expanded") == "false"
    restored = page.evaluate("""() => document.activeElement?.getAttribute('data-chart-details')""")
    assert restored == ref


# ---------------------------------------------------------------------------
# Spec 005 revision 3, slice 6b rework: native focus ownership through recovery
# ---------------------------------------------------------------------------

MARK_STATE_JS = """
    (selected) => {
        const chosen = new Set(selected);
        const wrong = [];
        for (const mark of document.querySelectorAll('[data-focus-refs]')) {
            const refs = (mark.getAttribute('data-focus-refs') || '')
                .split(',').filter((part) => part !== '').map(Number);
            if (!refs.length) continue;
            const hits = refs.filter((ref) => chosen.has(ref)).length;
            const want = hits === refs.length ? 'true' : hits === 0 ? 'none' : 'partial';
            const got = mark.getAttribute('data-therapeutics-focus-match');
            if (got !== want) wrong.push({ refs, want, got });
        }
        return wrong;
    }
"""


def _versioned(snapshot: Snapshot, version: str) -> Snapshot:
    """The same real rows under another dataset version."""
    return Snapshot(
        dataset_version=version,
        source_commit=snapshot.source_commit,
        rows=snapshot.rows,
        controlled_values=snapshot.controlled_values,
        column_definitions=snapshot.column_definitions,
    )


def _assert_marks_match_server(
    page: Any, live_server: str, kind: str, value: str, suffix: str = ""
) -> int:
    """Every rendered mark must equal the server's independent membership."""
    payload = page.request.get(
        f"{live_server}/therapeutics/pairmab/data?focus_kind={kind}&focus_value={value}{suffix}"
    ).json()
    expected = {
        ref
        for entry in payload["focus"]["entries"]
        if entry["kind"] == kind and entry["value"] == value
        for ref in entry["observations"]
    }
    assert expected
    assert page.evaluate(MARK_STATE_JS, sorted(expected)) == []
    matching = page.locator('[data-therapeutics-focus-match="true"]').count()
    return matching


def _assert_native_focus_state(
    page: Any, live_server: str, value: str, *, expected: int | None = None
) -> int:
    """Status, URL, hidden applied token and exact marks of a native focus page."""
    assert "focus_kind=trial" in page.url and f"focus_value={value}" in page.url
    assert f"Focus: trial = {value}" in page.locator("#linked-focus-status").inner_text()
    assert page.locator("input[name='focus_applied_kind']").first.get_attribute("value") == "trial"
    assert page.locator("input[name='focus_applied_value']").first.get_attribute("value") == value
    matching = _assert_marks_match_server(page, live_server, "trial", value)
    assert matching > 0
    if expected is not None:
        assert matching == expected
    return matching


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_native_focus_marks_survive_initial_loading(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    profile: str,
) -> None:
    """While the first data request is pending the native marks stay intact."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    held: list[Any] = []
    page.route("**/therapeutics/pairmab/data*", lambda route: held.append(route))
    page.goto(
        f"{live_server}/therapeutics/pairmab?focus_kind=trial&focus_value=CT0100",
        wait_until="load",
    )
    assert page.locator("#therapeutic-charts").is_hidden()
    matching = _assert_native_focus_state(page, live_server, "CT0100", expected=41)
    assert matching == 41

    # The pending request is discarded; a real failure keeps the same marks.
    for route in held:
        with contextlib.suppress(Exception):
            route.abort()
    page.wait_for_function(
        "() => document.getElementById('therapeutic-recovery')?.hidden === false"
    )
    _assert_native_focus_state(page, live_server, "CT0100")

    # Clear is a real native navigation that reconciles the URL and the token.
    before = page.evaluate("() => history.length")
    with page.expect_navigation(wait_until="load"):
        page.click("#linked-focus-clear")
    assert page.evaluate("() => history.length") == before + 1
    assert "focus_kind" not in page.url and "focus_value" not in page.url
    assert page.locator("[data-therapeutics-focus-match]").count() == 0
    assert "No focus selected" in page.locator("#linked-focus-status").inner_text()
    assert page.locator("input[name='focus_applied_value']").count() == 0
    page.close()


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_native_focus_marks_survive_a_failed_initial_load_and_reapply(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    profile: str,
) -> None:
    """A failed first load leaves the server-rendered focus fully usable."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.route("**/therapeutics/pairmab/data*", lambda route: route.abort())
    page.goto(
        f"{live_server}/therapeutics/pairmab?comparison=originator-only"
        "&focus_kind=trial&focus_value=CT0100",
        wait_until="load",
    )
    page.wait_for_function(
        "() => document.getElementById('therapeutic-recovery')?.hidden === false"
    )
    _assert_native_focus_state(page, live_server, "CT0100")
    assert "comparison=originator-only" in page.url

    # Clear is native, then the same trial is re-applied through the real POST.
    _forward_native_post_redirects(page, live_server)
    with page.expect_navigation(wait_until="load"):
        page.click("#linked-focus-clear")
    assert "focus_kind" not in page.url
    assert "comparison=originator-only" in page.url
    assert page.locator("[data-therapeutics-focus-match]").count() == 0

    with page.expect_navigation(wait_until="load"):
        page.select_option("#focus-value-trial", "CT0100")
        page.click("#focus-apply-trial")
    page.wait_for_url(re.compile(r"focus_value=CT0100"))
    _assert_native_focus_state(page, live_server, "CT0100")
    assert "comparison=originator-only" in page.url
    page.close()


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_native_focus_marks_survive_retry_progress_failure_and_success(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    profile: str,
) -> None:
    """Retry in progress, a failed retry and a successful retry keep the marks."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    attempts = {"count": 0}
    release = {"value": False}
    held: list[Any] = []

    def handle(route: Any) -> None:
        attempts["count"] += 1
        if attempts["count"] == 1:
            route.abort()
        elif release["value"]:
            route.continue_()
        else:
            held.append(route)

    page.route("**/therapeutics/pairmab/data*", handle)
    page.goto(
        f"{live_server}/therapeutics/pairmab?focus_kind=trial&focus_value=CT0100",
        wait_until="load",
    )
    page.wait_for_function(
        "() => document.getElementById('therapeutic-recovery')?.hidden === false"
    )
    history = page.evaluate("() => history.length")
    _assert_native_focus_state(page, live_server, "CT0100", expected=41)

    # Retry in progress: the request is pending, the native marks are not ours.
    with page.expect_request(lambda req: "/data" in req.url):
        page.click("#therapeutic-retry")
    assert len(held) == 1
    _assert_native_focus_state(page, live_server, "CT0100", expected=41)
    assert page.evaluate("() => history.length") == history
    assert page.locator("#therapeutic-charts").is_hidden()

    # A failed retry returns to recovery without touching the native marks.
    with contextlib.suppress(Exception):
        held.pop().abort()
    page.wait_for_function(
        "() => document.getElementById('therapeutic-recovery')?.hidden === false"
        " && document.getElementById('therapeutic-retry')?.getAttribute('aria-disabled') === null"
    )
    _assert_native_focus_state(page, live_server, "CT0100", expected=41)

    # A successful retry exposes exactly the same membership from the payload.
    release["value"] = True
    with page.expect_request(lambda req: "/data" in req.url):
        page.click("#therapeutic-retry")
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    assert page.evaluate("() => history.length") == history
    _assert_native_focus_state(page, live_server, "CT0100", expected=41)
    page.close()


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_dataset_rollover_preserves_native_focus_marks(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
) -> None:
    """The version latch keeps the native focus the served document rendered."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    holder = {"snapshot": paired_snapshot}
    newer = _versioned(paired_snapshot, "9.9.9")
    requests = {"count": 0}
    monkeypatch.setattr(app_module, "_verified_v2_snapshot", lambda: holder["snapshot"])

    def handle(route: Any) -> None:
        # The ordinary rollover: the first data request sees a newer dataset
        # than the HTML document was rendered from. Later pages keep native
        # ownership by failing their own enhanced load.
        requests["count"] += 1
        if requests["count"] == 1:
            holder["snapshot"] = newer
            route.fallback()
        else:
            route.abort()

    page.route("**/therapeutics/pairmab/data*", handle)
    page.goto(
        f"{live_server}/therapeutics/pairmab?focus_kind=trial&focus_value=CT0100",
        wait_until="load",
    )
    assert (
        page.locator("[data-therapeutics-detail]").get_attribute("data-dataset-version") == "1.0.0"
    )
    page.wait_for_function(
        "() => document.getElementById('therapeutic-recovery')?.hidden === false"
    )
    message = page.locator("#therapeutic-recovery-message").inner_text()
    assert "1.0.0" in message and "9.9.9" in message
    assert page.locator("#therapeutic-charts").is_hidden()
    history = page.evaluate("() => history.length")
    _assert_native_focus_state(page, live_server, "CT0100", expected=41)
    assert page.evaluate("() => history.length") == history

    # Clear is a real native navigation, and reselecting restores the marks.
    _forward_native_post_redirects(page, live_server)
    with page.expect_navigation(wait_until="load"):
        page.click("#linked-focus-clear")
    assert page.evaluate("() => history.length") == history + 1
    assert "focus_kind" not in page.url
    assert page.locator("[data-therapeutics-focus-match]").count() == 0
    with page.expect_navigation(wait_until="load"):
        page.select_option("#focus-value-trial", "CT0100")
        page.click("#focus-apply-trial")
    page.wait_for_url(re.compile(r"focus_value=CT0100"))
    _assert_native_focus_state(page, live_server, "CT0100", expected=41)
    page.close()


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_same_dataset_version_keeps_native_focus_marks(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    profile: str,
) -> None:
    """The unmodified control exposes the same membership without recovery."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.goto(
        f"{live_server}/therapeutics/pairmab?focus_kind=trial&focus_value=CT0100",
        wait_until="load",
    )
    _wait_enhanced(page)
    assert page.locator("#therapeutic-recovery").is_hidden()
    _assert_native_focus_state(page, live_server, "CT0100", expected=41)

    # Once the validated enhanced view owns the page, Clear is transient.
    history = page.evaluate("() => history.length")
    page.click("#linked-focus-clear")
    page.wait_for_function(
        "() => document.querySelectorAll('[data-therapeutics-focus-match]').length === 0"
    )
    assert page.evaluate("() => history.length") == history
    page.close()


# ---------------------------------------------------------------------------
# Slice 6b additions-only evidence (owner work order, comment 274 finding 1):
# real Clear and reapply while the initial request and a Retry request are
# actually pending, and after a Retry fails. The cases above are read-only
# controls and are not modified.
# ---------------------------------------------------------------------------

_FILTERED_FOCUS_FILTERS = (
    "product=PR_0003&route=Subcutaneous&year_from=2020&year_to=2020&comparison=originator-only"
)
_FILTERED_FOCUS_SUFFIX = f"&{_FILTERED_FOCUS_FILTERS}"
_FILTERED_FOCUS_DETAIL = f"/therapeutics/pairmab?{_FILTERED_FOCUS_FILTERS}"
_FILTERED_FOCUS_URL = f"{_FILTERED_FOCUS_DETAIL}&focus_kind=trial&focus_value=CT0100"


def _assert_filtered_applied_state(page: Any) -> None:
    """The nondefault scientific filters and E4 mode survive a native action."""
    assert (
        page.locator("#therapeutic-filters input[name='applied']").get_attribute("value")
        == _FILTERED_FOCUS_FILTERS
    )
    assert page.locator("#filter-product").input_value() == "PR_0003"
    assert page.locator("#filter-route").input_value() == "Subcutaneous"
    assert page.locator("#filter-year-from").input_value() == "2020"
    assert page.locator("#filter-year-to").input_value() == "2020"
    assert page.locator("#filter-comparison-originator-only").is_checked()
    assert page.locator("#e4-mode").get_attribute("data-mode") == "originator-only"


def _assert_filtered_native_focus(page: Any, live_server: str) -> int:
    """Status, URL, hidden token and exact filtered membership of a focus page."""
    assert page.url == f"{live_server}{_FILTERED_FOCUS_URL}"
    assert "Focus: trial = CT0100" in page.locator("#linked-focus-status").inner_text()
    assert page.locator("input[name='focus_applied_kind']").first.get_attribute("value") == "trial"
    assert (
        page.locator("input[name='focus_applied_value']").first.get_attribute("value") == "CT0100"
    )
    _assert_filtered_applied_state(page)
    matching = _assert_marks_match_server(
        page, live_server, "trial", "CT0100", suffix=_FILTERED_FOCUS_SUFFIX
    )
    assert matching > 0
    assert page.locator('[data-therapeutics-focus-match="true"]').count() > 0
    return matching


def _assert_filtered_native_clear(page: Any, live_server: str) -> None:
    """The native Clear page has no focus token or mark but keeps the filters."""
    assert page.url == f"{live_server}{_FILTERED_FOCUS_DETAIL}"
    assert "No focus selected." in page.locator("#linked-focus-status").inner_text()
    assert page.locator("input[name='focus_applied_kind']").count() == 0
    assert page.locator("input[name='focus_applied_value']").count() == 0
    assert page.locator("[data-therapeutics-focus-match]").count() == 0
    _assert_filtered_applied_state(page)


def _abort_held(held: list[Any]) -> None:
    """Discard every still-held request, tolerating a navigation that ended it."""
    while held:
        with contextlib.suppress(Exception):
            held.pop().abort()


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_native_clear_and_reapply_while_the_initial_data_request_is_pending(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    profile: str,
) -> None:
    """The action starts while the first /data request is genuinely pending."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    held: list[Any] = []
    page.route("**/therapeutics/pairmab/data*", lambda route: held.append(route))
    try:
        with page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url):
            page.goto(f"{live_server}{_FILTERED_FOCUS_URL}", wait_until="load")
        assert page.locator("#therapeutic-charts").is_hidden()
        assert page.locator("#therapeutic-recovery").is_hidden()
        _assert_filtered_native_focus(page, live_server)
        assert len(held) == 1
        history = page.evaluate("() => history.length")
        _forward_native_post_redirects(page, live_server)

        # A real Clear is a native GET while the initial request is still held.
        with (
            page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url),
            page.expect_navigation(wait_until="load"),
        ):
            page.click("#linked-focus-clear")
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_clear(page, live_server)
        assert page.locator("#therapeutic-charts").is_hidden()
        assert page.locator("#therapeutic-recovery").is_hidden()
        assert len(held) == 2
        # Reapply is a real native POST while that document's request is held.
        history = page.evaluate("() => history.length")
        with page.expect_navigation(wait_until="load"):
            page.select_option("#focus-value-trial", "CT0100")
            page.click("#focus-apply-trial")
        page.wait_for_url(re.compile(r"focus_value=CT0100"))
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_focus(page, live_server)
        assert page.locator("#therapeutic-charts").is_hidden()
        assert page.locator("#therapeutic-recovery").is_hidden()
        assert len(held) == 3
    finally:
        _abort_held(held)
        page.close()


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_native_clear_and_reapply_while_a_user_retry_is_pending(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    profile: str,
) -> None:
    """Clear and reapply start while the user-triggered Retry request is held."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    held: list[Any] = []
    attempts = {"count": 0}

    def handle(route: Any) -> None:
        attempts["count"] += 1
        if attempts["count"] == 1:
            route.abort()
        else:
            held.append(route)

    page.route("**/therapeutics/pairmab/data*", handle)
    try:
        page.goto(f"{live_server}{_FILTERED_FOCUS_URL}", wait_until="load")
        page.wait_for_function(
            "() => document.getElementById('therapeutic-recovery')?.hidden === false"
        )
        _assert_filtered_native_focus(page, live_server)
        history = page.evaluate("() => history.length")
        _forward_native_post_redirects(page, live_server)

        # Retry is pending: recovery is visible and the request has not failed.
        with page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url):
            page.click("#therapeutic-retry")
        assert page.locator("#therapeutic-recovery").is_visible()
        assert page.locator("#therapeutic-charts").is_hidden()
        assert len(held) == 1

        # A real Clear starts in that pending state and navigates natively.
        with (
            page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url),
            page.expect_navigation(wait_until="load"),
        ):
            page.click("#linked-focus-clear")
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_clear(page, live_server)
        assert len(held) == 2

        # Reapply starts while the new document's initial request is held.
        history = page.evaluate("() => history.length")
        with page.expect_navigation(wait_until="load"):
            page.select_option("#focus-value-trial", "CT0100")
            page.click("#focus-apply-trial")
        page.wait_for_url(re.compile(r"focus_value=CT0100"))
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_focus(page, live_server)
        assert len(held) == 3

        # A successful enhanced load after the native reapply adds no history.
        with contextlib.suppress(Exception):
            held[-1].continue_()
        _wait_enhanced(page)
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_focus(page, live_server)
    finally:
        _abort_held(held)
        page.close()


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_native_clear_and_reapply_after_a_user_retry_has_failed(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    profile: str,
) -> None:
    """A failed Retry returns to recovery; Clear and reapply remain native."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    held: list[Any] = []
    attempts = {"count": 0}

    def handle(route: Any) -> None:
        attempts["count"] += 1
        if attempts["count"] == 1:
            route.abort()
        else:
            held.append(route)

    page.route("**/therapeutics/pairmab/data*", handle)
    try:
        page.goto(f"{live_server}{_FILTERED_FOCUS_URL}", wait_until="load")
        page.wait_for_function(
            "() => document.getElementById('therapeutic-recovery')?.hidden === false"
        )
        _assert_filtered_native_focus(page, live_server)
        history = page.evaluate("() => history.length")
        _forward_native_post_redirects(page, live_server)

        with page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url):
            page.click("#therapeutic-retry")
        assert page.locator("#therapeutic-charts").is_hidden()
        assert len(held) == 1
        with contextlib.suppress(Exception):
            held.pop().abort()
        page.wait_for_function(
            "() => document.getElementById('therapeutic-recovery')?.hidden === false"
            " && document.getElementById('therapeutic-retry')"
            "?.getAttribute('aria-disabled') === null"
        )
        assert page.evaluate("() => history.length") == history
        _assert_filtered_native_focus(page, live_server)

        # The failure state is the starting state of the real Clear.
        with (
            page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url),
            page.expect_navigation(wait_until="load"),
        ):
            page.click("#linked-focus-clear")
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_clear(page, live_server)

        history = page.evaluate("() => history.length")
        with page.expect_navigation(wait_until="load"):
            page.select_option("#focus-value-trial", "CT0100")
            page.click("#focus-apply-trial")
        page.wait_for_url(re.compile(r"focus_value=CT0100"))
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_focus(page, live_server)
    finally:
        _abort_held(held)
        page.close()


# ---------------------------------------------------------------------------
# Slice 6b additions-only evidence (owner work order, comment 279): the two
# Retry action boundaries are established independently of elapsed time and of
# predicates that are already true after the first failure, and the rendered
# marks are checked against identities derived from the frozen fixture instead
# of from the served payload. The cases above stay read-only controls.
# ---------------------------------------------------------------------------

_LOAD_TIMEOUT_MS = 5000

#: Test-local probe: records every window.setTimeout, whether it fired and
#: whether it was cleared. The app's five-second load timeout is therefore an
#: observable object, not an elapsed-time guess.
_TIMEOUT_PROBE_JS = """
    (() => {
        const records = [];
        window.__appTimers = records;
        const nativeSetTimeout = window.setTimeout.bind(window);
        const nativeClearTimeout = window.clearTimeout.bind(window);
        window.setTimeout = function (handler, delay) {
            const record = { delay: delay, fired: false, cleared: false, id: undefined };
            const id = nativeSetTimeout(() => {
                record.fired = true;
                if (typeof handler === "function") handler();
            }, delay);
            record.id = id;
            records.push(record);
            return id;
        };
        window.clearTimeout = function (id) {
            for (const record of records) {
                if (record.id === id) record.cleared = true;
            }
            return nativeClearTimeout(id);
        };
    })();
"""

#: Test-local checker: every mark's state must equal the state derived from the
#: independent expected identities, and every mark that must match must be
#: visible in the rendered page.
_MARK_IDENTITY_JS = """
    ([selected, requiredVisible]) => {
        const chosen = new Set(selected);
        const required = new Set(requiredVisible);
        const violations = [];
        const trueSingles = new Set();
        for (const mark of document.querySelectorAll("[data-focus-refs]")) {
            const refs = (mark.getAttribute("data-focus-refs") || "")
                .split(",")
                .map((part) => part.trim())
                .filter((part) => part !== "")
                .map(Number);
            if (!refs.length) continue;
            const hits = refs.filter((ref) => chosen.has(ref)).length;
            const want = hits === refs.length ? "true" : hits === 0 ? "none" : "partial";
            const got = mark.getAttribute("data-therapeutics-focus-match");
            if (got !== want) violations.push({ kind: "state", refs: refs, want: want, got: got });
            if (want === "true") {
                const style = window.getComputedStyle(mark);
                const box = mark.getBoundingClientRect();
                const visible = style.display !== "none" && style.visibility !== "hidden"
                    && box.width > 0 && box.height > 0 && !mark.closest("[hidden]");
                if (!visible) violations.push({ kind: "hidden", refs: refs, want: want, got: got });
                if (refs.length === 1) trueSingles.add(refs[0]);
            }
        }
        for (const ref of required) {
            if (!trueSingles.has(ref)) violations.push({ kind: "missing", ref: ref });
        }
        return { violations: violations, trueSingles: Array.from(trueSingles) };
    }
"""


def _fixture_focus_membership(snapshot: Snapshot) -> tuple[set[int], set[int]]:
    """Filtered cohort and CT0100 focus refs derived from the frozen fixture.

    The query is the nondefault one used by these cases: product `PR_0003`,
    route `Subcutaneous`, trial year 2020 and originator-only mode. Nothing here
    reads the served payload; the refs are the fixture rows' source indexes.
    """
    filtered = {
        row.source_index
        for row in snapshot.rows
        if row.clinical.get("Therapeutic Assessed for ADA ID") == "PR_0003"
        and row.clinical.get("Therapeutic Route of Administration") == "Subcutaneous"
        and (row.clinical.get("Trial Start Date") or "").startswith("2020")
        and row.clinical.get("Therapeutic Exposure Status") != "Therapeutic Naive"
    }
    focused = {
        row.source_index
        for row in snapshot.rows
        if row.source_index in filtered and row.clinical.get("Trial ID") == "CT0100"
    }
    return filtered, focused


def _open_mark_disclosures(page: Any) -> None:
    """Open every collapsed disclosure that holds a mark, so visibility is real.

    The E2 timepoint rows sit in a closed `<details>` by design; opening it is a
    test action on the native page, not a product mutation, and makes the
    visibility assertion about rendered content instead of hidden DOM.
    """
    page.evaluate(
        """
        () => {
            for (const mark of document.querySelectorAll("[data-focus-refs]")) {
                const details = mark.closest("details");
                if (details && !details.open) details.open = true;
            }
        }
        """
    )


def _mark_identity_violations(page: Any, expected: set[int]) -> list[dict[str, Any]]:
    """Run the test-local checker for one expected identity set."""
    result = page.evaluate(_MARK_IDENTITY_JS, [sorted(expected), sorted(expected)])
    return result["violations"]


def _assert_independent_mark_identities(page: Any, snapshot: Snapshot) -> None:
    """Exact fixture-derived membership and visibility of the rendered marks."""
    filtered, focused = _fixture_focus_membership(snapshot)
    assert focused and focused <= filtered
    _open_mark_disclosures(page)
    result = page.evaluate(_MARK_IDENTITY_JS, [sorted(focused), sorted(focused)])
    assert result["violations"] == []
    assert sorted(result["trueSingles"]) == sorted(focused)
    for ref in sorted(filtered):
        cohort = page.locator(f'tr.cohort-row[data-ref="{ref}"]')
        assert cohort.count() == 1, f"the fixture cohort {ref} is not rendered exactly once"
        assert cohort.is_visible()
        want = "true" if ref in focused else "none"
        assert cohort.get_attribute("data-therapeutics-focus-match") == want
    for ref in sorted(filtered - focused):
        marks = page.locator(f'[data-focus-refs="{ref}"]')
        assert marks.count() > 0, f"the nonmember {ref} has no rendered mark"
        assert marks.first.get_attribute("data-therapeutics-focus-match") == "none"
        assert marks.first.is_visible()
        assert (
            page.locator(f'[data-focus-refs="{ref}"][data-therapeutics-focus-match="true"]').count()
            == 0
        )


def _wait_for_recovery_message(page: Any, message: str) -> None:
    """Wait until the app itself rendered the exact recovery message."""
    page.wait_for_function(
        """(expected) => {
            const region = document.getElementById("therapeutic-recovery");
            const text = document.getElementById("therapeutic-recovery-message");
            return region !== null && region.hidden === false
                && text !== null && text.textContent === expected;
        }""",
        arg=message,
    )


def _wait_for_routes(page: Any, routes: list[Any], expected: int) -> None:
    """Wait (by pumping page round-trips, not by a fixed sleep) for route handlers.

    Playwright delivers the route callback just after the request event, so the
    handler can lag the request by one dispatcher turn. Each evaluate is a
    synchronisation point; the bounded loop keeps the test free of elapsed-time
    sleeps.
    """
    for _ in range(200):
        if len(routes) >= expected:
            break
        page.evaluate("() => 0")
    assert len(routes) == expected


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_native_mark_identities_while_the_initial_request_is_pending(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    profile: str,
) -> None:
    """Fixture-derived marks stay exact while the first /data request is held."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.add_init_script(_TIMEOUT_PROBE_JS)
    held: list[Any] = []
    page.route("**/therapeutics/pairmab/data*", lambda route: held.append(route))
    try:
        with page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url):
            page.goto(f"{live_server}{_FILTERED_FOCUS_URL}", wait_until="load")
        _wait_for_routes(page, held, 1)
        timers = page.evaluate("() => window.__appTimers.slice()")
        load_timers = [timer for timer in timers if timer["delay"] == _LOAD_TIMEOUT_MS]
        assert len(load_timers) == 1
        assert load_timers[0]["fired"] is False
        assert load_timers[0]["cleared"] is False
        assert page.locator("#therapeutic-charts").is_hidden()
        assert page.locator("#therapeutic-recovery").is_hidden()
        _assert_filtered_native_focus(page, live_server)
        _assert_independent_mark_identities(page, paired_snapshot)
        _forward_native_post_redirects(page, live_server)

        # A real native Clear starts while that first request is still held.
        history = page.evaluate("() => history.length")
        with (
            page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url),
            page.expect_navigation(wait_until="load"),
        ):
            page.click("#linked-focus-clear")
        _wait_for_routes(page, held, 2)
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_clear(page, live_server)
        assert page.locator("[data-therapeutics-focus-match]").count() == 0

        # A real native reapply lands the exact fixture identities again.
        history = page.evaluate("() => history.length")
        with page.expect_navigation(wait_until="load"):
            page.select_option("#focus-value-trial", "CT0100")
            page.click("#focus-apply-trial")
        page.wait_for_url(re.compile(r"focus_value=CT0100"))
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_focus(page, live_server)
        _assert_independent_mark_identities(page, paired_snapshot)
    finally:
        _abort_held(held)
        page.close()


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_native_mark_identities_at_the_outstanding_retry_boundary(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    profile: str,
) -> None:
    """Clear starts while the user-triggered Retry request is outstanding."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.add_init_script(_TIMEOUT_PROBE_JS)
    held: list[Any] = []
    attempts: list[Any] = []
    data_responses: list[str] = []
    data_failures: list[str] = []

    def track_response(response: Any) -> None:
        if "/therapeutics/pairmab/data" in response.url:
            data_responses.append(response.url)

    def track_failure(request: Any) -> None:
        if "/therapeutics/pairmab/data" in request.url:
            data_failures.append(request.url)

    page.on("response", track_response)
    page.on("requestfailed", track_failure)

    def handle(route: Any) -> None:
        attempts.append(route.request)
        if len(attempts) == 1:
            route.fulfill(status=500, body=b"first failure", headers={"content-type": "text/plain"})
        else:
            held.append(route)

    page.route("**/therapeutics/pairmab/data*", handle)
    try:
        page.goto(f"{live_server}{_FILTERED_FOCUS_URL}", wait_until="load")
        _wait_for_recovery_message(page, "The enhanced view could not load its data (HTTP 500).")
        assert page.locator("#therapeutic-charts").is_hidden()
        assert len(attempts) == 1
        _assert_filtered_native_focus(page, live_server)
        _assert_independent_mark_identities(page, paired_snapshot)
        _forward_native_post_redirects(page, live_server)

        responses_before = len(data_responses)
        failures_before = len(data_failures)
        timers_before = page.evaluate("() => window.__appTimers.length")
        history = page.evaluate("() => history.length")

        # The user-triggered Retry is exactly the second /data request: the
        # first one already answered, so only the click can add an attempt.
        with page.expect_request(
            lambda request: "/therapeutics/pairmab/data" in request.url
        ) as seen:
            page.click("#therapeutic-retry")
        retry_request = seen.value
        assert len(attempts) == 2
        assert attempts[-1].url == retry_request.url
        assert "product=PR_0003" in retry_request.url
        assert "route=Subcutaneous" in retry_request.url
        assert "comparison=originator-only" in retry_request.url
        assert "focus_kind=trial" in retry_request.url and "focus_value=CT0100" in retry_request.url
        assert retry_request.resource_type == "fetch"
        assert retry_request.method == "GET"
        _wait_for_routes(page, held, 1)

        # Outstanding at the Clear boundary: no response, no failure/abort and
        # no app timeout callback happened, and the recovery message is still
        # the first failure's message.
        assert len(data_responses) == responses_before
        assert len(data_failures) == failures_before == 0
        assert page.locator("#therapeutic-recovery-message").inner_text() == (
            "The enhanced view could not load its data (HTTP 500)."
        )
        assert page.locator("#therapeutic-recovery").is_visible()
        assert page.locator("#therapeutic-charts").is_hidden()
        timers = page.evaluate("() => window.__appTimers.slice()")[timers_before:]
        load_timers = [timer for timer in timers if timer["delay"] == _LOAD_TIMEOUT_MS]
        assert len(load_timers) == 1
        assert load_timers[0]["fired"] is False
        assert load_timers[0]["cleared"] is False
        assert page.evaluate("() => history.length") == history
        _assert_filtered_native_focus(page, live_server)
        _assert_independent_mark_identities(page, paired_snapshot)

        # A real native Clear starts in that exact outstanding state.
        with (
            page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url),
            page.expect_navigation(wait_until="load"),
        ):
            page.click("#linked-focus-clear")
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_clear(page, live_server)
        assert page.locator("[data-therapeutics-focus-match]").count() == 0
        _wait_for_routes(page, held, 2)

        # A real native reapply lands the exact fixture identities again.
        history = page.evaluate("() => history.length")
        with page.expect_navigation(wait_until="load"):
            page.select_option("#focus-value-trial", "CT0100")
            page.click("#focus-apply-trial")
        page.wait_for_url(re.compile(r"focus_value=CT0100"))
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_focus(page, live_server)
        _assert_independent_mark_identities(page, paired_snapshot)
        _wait_for_routes(page, held, 3)

        # The successful enhanced load after the native reapply adds no history.
        with contextlib.suppress(Exception):
            held[-1].continue_()
        _wait_enhanced(page)
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_focus(page, live_server)
        _assert_independent_mark_identities(page, paired_snapshot)
    finally:
        _abort_held(held)
        page.close()


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_native_mark_identities_after_the_retry_failure_is_processed(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    profile: str,
) -> None:
    """A distinct app-processed Retry failure precedes the native Clear."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    held: list[Any] = []
    attempts: list[Any] = []

    def handle(route: Any) -> None:
        attempts.append(route.request)
        if len(attempts) == 1:
            route.fulfill(status=500, body=b"first failure", headers={"content-type": "text/plain"})
        elif len(attempts) == 2:
            route.fulfill(status=503, body=b"retry failure", headers={"content-type": "text/plain"})
        else:
            held.append(route)

    page.route("**/therapeutics/pairmab/data*", handle)
    try:
        page.goto(f"{live_server}{_FILTERED_FOCUS_URL}", wait_until="load")
        _wait_for_recovery_message(page, "The enhanced view could not load its data (HTTP 500).")
        assert len(attempts) == 1
        _assert_filtered_native_focus(page, live_server)
        _assert_independent_mark_identities(page, paired_snapshot)
        _forward_native_post_redirects(page, live_server)
        history = page.evaluate("() => history.length")

        # The Retry gets its own, distinct failure body. Only the app processing
        # the second request can turn HTTP 500 into HTTP 503 in the message.
        with page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url):
            page.click("#therapeutic-retry")
        _wait_for_recovery_message(page, "The enhanced view could not load its data (HTTP 503).")
        assert len(attempts) == 2
        assert page.locator("#therapeutic-recovery").is_visible()
        assert page.locator("#therapeutic-charts").is_hidden()
        assert page.evaluate("() => history.length") == history
        assert len(held) == 0
        _assert_filtered_native_focus(page, live_server)
        _assert_independent_mark_identities(page, paired_snapshot)

        # Clear starts from the processed failure state and stays native.
        with (
            page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url),
            page.expect_navigation(wait_until="load"),
        ):
            page.click("#linked-focus-clear")
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_clear(page, live_server)
        assert page.locator("[data-therapeutics-focus-match]").count() == 0

        history = page.evaluate("() => history.length")
        with page.expect_navigation(wait_until="load"):
            page.select_option("#focus-value-trial", "CT0100")
            page.click("#focus-apply-trial")
        page.wait_for_url(re.compile(r"focus_value=CT0100"))
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_focus(page, live_server)
        _assert_independent_mark_identities(page, paired_snapshot)
    finally:
        _abort_held(held)
        page.close()


def test_mark_identity_check_detects_missing_and_hidden_marks(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
) -> None:
    """Test-local evidence control, not a product defect.

    Proves that the new fixture-derived checker rejects a missing expected
    identity, a hidden expected mark and a nonmember treated as a member, and
    that it returns to clean once the test-local mutations are reverted.
    """
    page = _ac8_page(request, playwright_session, browser, open_page, "desktop-chromium")
    held: list[Any] = []
    page.route("**/therapeutics/pairmab/data*", lambda route: held.append(route))
    try:
        page.goto(f"{live_server}{_FILTERED_FOCUS_URL}", wait_until="load")
        _wait_for_routes(page, held, 1)
        _assert_filtered_native_focus(page, live_server)
        filtered, focused = _fixture_focus_membership(paired_snapshot)
        assert focused and focused <= filtered
        _open_mark_disclosures(page)
        assert _mark_identity_violations(page, focused) == []

        # A missing expected identity is reported: every mark that carries the
        # expected ref is re-pointed at a foreign identity by the test, so no
        # rendered mark identifies the expected row any more.
        missing = sorted(focused)[0]
        page.evaluate(
            """(ref) => {
                window.__savedFocusRefs = [];
                for (const mark of document.querySelectorAll("[data-focus-refs]")) {
                    const refs = (mark.getAttribute("data-focus-refs") || "")
                        .split(",")
                        .map((part) => Number(part.trim()));
                    if (refs.includes(ref)) {
                        window.__savedFocusRefs.push([mark, mark.getAttribute("data-focus-refs")]);
                        mark.setAttribute("data-focus-refs", "99");
                    }
                }
            }""",
            missing,
        )
        assert any(
            violation["kind"] == "missing" and violation["ref"] == missing
            for violation in _mark_identity_violations(page, focused)
        )
        page.evaluate(
            """() => {
                while (window.__savedFocusRefs.length) {
                    const [mark, value] = window.__savedFocusRefs.pop();
                    mark.setAttribute("data-focus-refs", value);
                }
            }"""
        )

        # A hidden expected mark is reported.
        page.evaluate(
            """(ref) => {
                for (const mark of document.querySelectorAll('[data-focus-refs="' + ref + '"]')) {
                    mark.setAttribute("hidden", "");
                }
            }""",
            missing,
        )
        hidden_violations = _mark_identity_violations(page, focused)
        assert any(violation["kind"] == "hidden" for violation in hidden_violations)
        page.evaluate(
            """(ref) => {
                for (const mark of document.querySelectorAll('[data-focus-refs="' + ref + '"]')) {
                    mark.removeAttribute("hidden");
                }
            }""",
            missing,
        )

        # A nonmember treated as a member is reported.
        nonmember = sorted(filtered - focused)[0]
        assert any(
            violation["kind"] == "state"
            for violation in _mark_identity_violations(page, focused | {nonmember})
        )

        # Reverted mutations leave the real state clean again.
        assert _mark_identity_violations(page, focused) == []
        _assert_independent_mark_identities(page, paired_snapshot)
    finally:
        _abort_held(held)
        page.close()


# ---------------------------------------------------------------------------
# Slice 6b additions-only evidence (owner work order, comment 280 option 1):
# (1) the outstanding-request state is captured at the actual native Clear
# activation, not at an earlier round-trip, and a timeout-before-Clear
# counterexample must fail that guard; (2) the expected marks are checked per
# panel and cohort/mark identity instead of from the surviving DOM, with
# test-local missing/hidden controls. The cases above stay read-only controls.
# ---------------------------------------------------------------------------

#: Test-local probe: records the app's load timer and every `/data` fetch, and
#: captures the whole boundary state synchronously in a capture-phase click
#: listener, i.e. at the native Clear activation itself. The record survives the
#: navigation in `sessionStorage`, so nothing is inferred from a later round-trip.
_ACTION_BOUNDARY_PROBE_JS = """
    (() => {
        const timers = [];
        window.__appTimers = timers;
        const nativeSetTimeout = window.setTimeout.bind(window);
        const nativeClearTimeout = window.clearTimeout.bind(window);
        window.setTimeout = function (handler, delay) {
            const timer = { delay: delay, fired: false, cleared: false, id: undefined };
            const id = nativeSetTimeout(() => {
                timer.fired = true;
                if (typeof handler === "function") handler();
            }, delay);
            timer.id = id;
            timers.push(timer);
            return id;
        };
        window.clearTimeout = function (id) {
            for (const timer of timers) {
                if (timer.id === id) timer.cleared = true;
            }
            return nativeClearTimeout(id);
        };

        const fetches = [];
        window.__dataFetches = fetches;
        const nativeFetch = window.fetch.bind(window);
        window.fetch = function (input, init) {
            let url = "";
            try {
                url = typeof input === "string" ? input : (input && input.url) || String(input);
            } catch (error) {
                url = "";
            }
            const fetchRecord = { url: url, state: "pending" };
            if (url.indexOf("/therapeutics/pairmab/data") !== -1) fetches.push(fetchRecord);
            let promise;
            try {
                promise = nativeFetch(input, init);
            } catch (error) {
                fetchRecord.state = "threw";
                throw error;
            }
            promise.then(
                () => { if (fetchRecord.state === "pending") fetchRecord.state = "completed"; },
                (error) => {
                    if (fetchRecord.state !== "pending") return;
                    const name = error && error.name ? String(error.name) : "";
                    fetchRecord.state = name === "AbortError" ? "aborted" : "failed";
                }
            );
            return promise;
        };

        window.__readClearBoundary = function (link) {
            const recovery = document.getElementById("therapeutic-recovery");
            const message = document.getElementById("therapeutic-recovery-message");
            const charts = document.getElementById("therapeutic-charts");
            return {
                href: link ? link.getAttribute("href") : null,
                dataRequests: (window.__dataFetches || []).map(
                    (item) => ({ url: item.url, state: item.state })
                ),
                loadTimers: (window.__appTimers || [])
                    .filter((timer) => timer.delay === 5000)
                    .map((timer) => ({ fired: timer.fired, cleared: timer.cleared })),
                recoveryHidden: recovery ? recovery.hidden : null,
                recoveryText: message ? message.textContent : null,
                chartsHidden: charts ? charts.hidden : null,
                historyLength: window.history.length,
            };
        };

        document.addEventListener("click", (event) => {
            const target = event.target;
            if (!target || typeof target.closest !== "function") return;
            const link = target.closest("#linked-focus-clear");
            if (!link) return;
            const boundary = window.__readClearBoundary(link);
            boundary.phase = "activation";
            window.__clearBoundary = boundary;
            try {
                window.sessionStorage.setItem("__clearBoundary", JSON.stringify(boundary));
            } catch (error) {
                window.__clearBoundaryError = String(error);
            }
        }, true);
    })();
"""


def _read_boundary_state(page: Any) -> dict[str, Any]:
    """Read the same boundary state the activation listener records, on demand."""
    return page.evaluate(
        "() => window.__readClearBoundary(document.getElementById('linked-focus-clear'))"
    )


def _activation_boundary(page: Any) -> dict[str, Any]:
    """The record the capture-phase listener wrote at the actual Clear click."""
    raw = page.evaluate("() => window.sessionStorage.getItem('__clearBoundary')")
    assert raw, "the Clear activation did not record a boundary state"
    record = json.loads(raw)
    assert record.get("phase") == "activation"
    return record


def _clear_boundary_violations(
    record: dict[str, Any],
    *,
    history_before: int,
    request_states: list[str],
    recovery_hidden: bool,
    recovery_text: str | None,
) -> list[str]:
    """Every property a genuine outstanding state must have at the Clear click.

    A record taken while the app had already timed out, answered, failed or
    aborted the identified request yields a non-empty list, so the pending-state
    cases cannot silently pass from a recovery state.
    """
    violations: list[str] = []
    requests = record["dataRequests"]
    if [item["state"] for item in requests] != request_states:
        violations.append(
            f"data request states {[item['state'] for item in requests]!r} "
            f"!= {request_states!r} at the activation"
        )
    for item in requests:
        for marker in (
            "product=PR_0003",
            "route=Subcutaneous",
            "year_from=2020",
            "year_to=2020",
            "comparison=originator-only",
            "focus_kind=trial",
            "focus_value=CT0100",
        ):
            if marker not in item["url"]:
                violations.append(f"request {item['url']!r} lacks {marker!r}")
    href = record["href"] or ""
    for marker in ("product=PR_0003", "route=Subcutaneous", "comparison=originator-only"):
        if marker not in href:
            violations.append(f"Clear target {href!r} lacks {marker!r}")
    if "focus_kind" in href:
        violations.append(f"Clear target {href!r} must not carry a focus selection")
    timers = record["loadTimers"]
    if not timers:
        violations.append("no five-second load timer was recorded")
    if any(timer["fired"] for timer in timers):
        violations.append("the app load timeout fired before the Clear activation")
    if timers and timers[-1]["cleared"]:
        violations.append("the active load timer was cleared before the Clear activation")
    if record["recoveryHidden"] != recovery_hidden:
        violations.append(f"recovery hidden state is {record['recoveryHidden']!r}")
    if record["recoveryText"] != recovery_text:
        violations.append(
            f"recovery text is {record['recoveryText']!r}, expected {recovery_text!r}"
        )
    if record["chartsHidden"] is not True:
        violations.append("the enhanced charts are not hidden at the activation")
    if record["historyLength"] != history_before:
        violations.append(
            f"history grew to {record['historyLength']} before the activation, "
            f"expected {history_before}"
        )
    return violations


def _expected_panel_marks(
    snapshot: Snapshot,
) -> list[tuple[str, str, str, tuple[int, ...], str]]:
    """Expected mark per panel and cohort/mark identity for the filtered view.

    The expectation is keyed by panel and identity and derived from the frozen
    fixture: `filtered` are the source rows the nondefault query selects and
    `focused` those of trial `CT0100`. Nothing here enumerates the served DOM or
    the served payload, so a template regression that drops a single panel's
    copy of the focused cohort (or hides one mark) is reported.
    """
    filtered, focused = _fixture_focus_membership(snapshot)
    assert focused and focused <= filtered
    assert len(filtered) == 3 and len(focused) == 1
    member = next(iter(focused))
    first, second = sorted(filtered - focused)
    composite = tuple(sorted(filtered))
    return [
        # Applicable composites: the KPI section and its items carry all selected
        # cohorts, so a single focused member makes them `partial`.
        ("kpi", "section", "#therapeutic-kpi", composite, "partial"),
        ("kpi", "trials", "#kpi-trials", composite, "partial"),
        ("kpi", "exposed-cohorts", "#kpi-exposed-cohorts", composite, "partial"),
        ("kpi", "patients-analyzed", "#kpi-patients-analyzed", composite, "partial"),
        # E2 carries the focused cohort and both filtered nonmembers.
        ("e2", "cohort-member", f'#panel-e2 tr.cohort-row[data-ref="{member}"]', (member,), "true"),
        (
            "e2",
            "timepoint-member",
            f'#panel-e2 tr.timepoint-row[data-ref="{member}"]',
            (member,),
            "true",
        ),
        (
            "e2",
            "cohort-nonmember",
            f'#panel-e2 tr.cohort-row[data-ref="{first}"]',
            (first,),
            "none",
        ),
        (
            "e2",
            "timepoint-nonmember",
            f'#panel-e2 tr.timepoint-row[data-ref="{first}"]',
            (first,),
            "none",
        ),
        (
            "e2",
            "cohort-second-nonmember",
            f'#panel-e2 tr.cohort-row[data-ref="{second}"]',
            (second,),
            "none",
        ),
        (
            "e2",
            "timepoint-second-nonmember",
            f'#panel-e2 tr.timepoint-row[data-ref="{second}"]',
            (second,),
            "none",
        ),
        # E3 has its own copy of the focus marks, independent of E2.
        ("e3", "cohort-member", f'#panel-e3 tr.e3-row[data-ref="{member}"]', (member,), "true"),
        ("e3", "cohort-nonmember", f'#panel-e3 tr.e3-row[data-ref="{first}"]', (first,), "none"),
        (
            "e3",
            "cohort-second-nonmember",
            f'#panel-e3 tr.e3-row[data-ref="{second}"]',
            (second,),
            "none",
        ),
        # E4 (originator-only) and E7 carry one filtered nonmember each.
        (
            "e4",
            "originator-nonmember",
            f'#panel-e4 tr.e4-originator-row[data-ref="{second}"]',
            (second,),
            "none",
        ),
        (
            "e7",
            "cohort-member",
            f'#panel-e7 tr.e7-cohort-row[data-ref="{member}"]',
            (member,),
            "true",
        ),
        (
            "e7",
            "cohort-nonmember",
            f'#panel-e7 tr.e7-cohort-row[data-ref="{first}"]',
            (first,),
            "none",
        ),
        (
            "e7",
            "cohort-second-nonmember",
            f'#panel-e7 tr.e7-cohort-row[data-ref="{second}"]',
            (second,),
            "none",
        ),
    ]


def _expected_panel_mark_violations(page: Any, snapshot: Snapshot) -> list[str]:
    """Check the expected per-panel marks by their own selectors, not by DOM sweep."""
    violations: list[str] = []
    for panel, identity, selector, refs, state in _expected_panel_marks(snapshot):
        mark = page.locator(selector)
        count = mark.count()
        if count != 1:
            violations.append(f"{panel}/{identity}: expected exactly one {selector}, found {count}")
            continue
        actual_refs = tuple(
            int(part)
            for part in (mark.get_attribute("data-focus-refs") or "").split(",")
            if part.strip()
        )
        if actual_refs != refs:
            violations.append(f"{panel}/{identity}: focus refs {actual_refs} != {refs}")
        got = mark.get_attribute("data-therapeutics-focus-match")
        if got != state:
            violations.append(f"{panel}/{identity}: focus state {got!r} != {state!r}")
        if not mark.is_visible():
            violations.append(f"{panel}/{identity}: {selector} is not visible")
    return violations


def _assert_expected_panel_marks(page: Any, snapshot: Snapshot) -> None:
    """Require every expected per-panel mark to exist, be visible and carry its state."""
    _open_mark_disclosures(page)
    violations = _expected_panel_mark_violations(page, snapshot)
    assert violations == [], "expected per-panel marks differ:\n" + "\n".join(violations)


def _assert_filtered_enhanced_history_free(page: Any, history: int) -> None:
    """A successful enhanced load after a native action adds no history entry."""
    _wait_enhanced(page)
    assert page.evaluate("() => history.length") == history
    assert page.locator("#therapeutic-recovery").is_hidden()


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_clear_boundary_and_panel_marks_while_the_initial_request_is_pending(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    profile: str,
) -> None:
    """The first /data request is outstanding at the actual Clear activation."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.add_init_script(_ACTION_BOUNDARY_PROBE_JS)
    held: list[Any] = []
    page.route("**/therapeutics/pairmab/data*", lambda route: held.append(route))
    try:
        with page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url):
            page.goto(f"{live_server}{_FILTERED_FOCUS_URL}", wait_until="load")
        _wait_for_routes(page, held, 1)
        assert page.locator("#therapeutic-charts").is_hidden()
        assert page.locator("#therapeutic-recovery").is_hidden()
        _assert_filtered_native_focus(page, live_server)
        _assert_expected_panel_marks(page, paired_snapshot)
        _forward_native_post_redirects(page, live_server)

        history = page.evaluate("() => history.length")
        with (
            page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url),
            page.expect_navigation(wait_until="load"),
        ):
            page.click("#linked-focus-clear")

        # The record was taken inside the click, before the navigation started.
        record = _activation_boundary(page)
        assert (
            _clear_boundary_violations(
                record,
                history_before=history,
                request_states=["pending"],
                recovery_hidden=True,
                recovery_text="",
            )
            == []
        )

        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_clear(page, live_server)
        assert page.locator("[data-therapeutics-focus-match]").count() == 0

        history = page.evaluate("() => history.length")
        with page.expect_navigation(wait_until="load"):
            page.select_option("#focus-value-trial", "CT0100")
            page.click("#focus-apply-trial")
        page.wait_for_url(re.compile(r"focus_value=CT0100"))
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_focus(page, live_server)
        _assert_expected_panel_marks(page, paired_snapshot)
        _wait_for_routes(page, held, 3)
        with contextlib.suppress(Exception):
            held[-1].continue_()
        _assert_filtered_enhanced_history_free(page, history + 1)
        _assert_filtered_native_focus(page, live_server)
        _assert_expected_panel_marks(page, paired_snapshot)
    finally:
        _abort_held(held)
        page.close()


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_clear_boundary_and_panel_marks_at_the_outstanding_retry(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    profile: str,
) -> None:
    """The user-triggered Retry request is outstanding at the actual Clear activation."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.add_init_script(_ACTION_BOUNDARY_PROBE_JS)
    held: list[Any] = []
    attempts: list[Any] = []

    def handle(route: Any) -> None:
        attempts.append(route.request)
        if len(attempts) == 1:
            route.fulfill(status=500, body=b"first failure", headers={"content-type": "text/plain"})
        else:
            held.append(route)

    page.route("**/therapeutics/pairmab/data*", handle)
    try:
        page.goto(f"{live_server}{_FILTERED_FOCUS_URL}", wait_until="load")
        _wait_for_recovery_message(page, "The enhanced view could not load its data (HTTP 500).")
        assert len(attempts) == 1
        _assert_filtered_native_focus(page, live_server)
        _assert_expected_panel_marks(page, paired_snapshot)
        _forward_native_post_redirects(page, live_server)

        with page.expect_request(
            lambda request: "/therapeutics/pairmab/data" in request.url
        ) as seen:
            page.click("#therapeutic-retry")
        retry_request = seen.value
        assert len(attempts) == 2
        assert attempts[-1].url == retry_request.url
        assert retry_request.resource_type == "fetch" and retry_request.method == "GET"
        _wait_for_routes(page, held, 1)

        history = page.evaluate("() => history.length")
        with (
            page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url),
            page.expect_navigation(wait_until="load"),
        ):
            page.click("#linked-focus-clear")

        record = _activation_boundary(page)
        assert (
            _clear_boundary_violations(
                record,
                history_before=history,
                request_states=["completed", "pending"],
                recovery_hidden=False,
                recovery_text="The enhanced view could not load its data (HTTP 500).",
            )
            == []
        )

        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_clear(page, live_server)
        assert page.locator("[data-therapeutics-focus-match]").count() == 0
        _wait_for_routes(page, held, 2)

        history = page.evaluate("() => history.length")
        with page.expect_navigation(wait_until="load"):
            page.select_option("#focus-value-trial", "CT0100")
            page.click("#focus-apply-trial")
        page.wait_for_url(re.compile(r"focus_value=CT0100"))
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_focus(page, live_server)
        _assert_expected_panel_marks(page, paired_snapshot)
        _wait_for_routes(page, held, 3)

        with contextlib.suppress(Exception):
            held[-1].continue_()
        _assert_filtered_enhanced_history_free(page, history + 1)
        _assert_filtered_native_focus(page, live_server)
        _assert_expected_panel_marks(page, paired_snapshot)
    finally:
        _abort_held(held)
        page.close()


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_expected_panel_marks_through_the_processed_failed_retry(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    profile: str,
) -> None:
    """The per-panel marks hold through a Retry failure the app itself processed."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    held: list[Any] = []
    attempts: list[Any] = []

    def handle(route: Any) -> None:
        attempts.append(route.request)
        if len(attempts) == 1:
            route.fulfill(status=500, body=b"first failure", headers={"content-type": "text/plain"})
        elif len(attempts) == 2:
            route.fulfill(status=503, body=b"retry failure", headers={"content-type": "text/plain"})
        else:
            held.append(route)

    page.route("**/therapeutics/pairmab/data*", handle)
    try:
        page.goto(f"{live_server}{_FILTERED_FOCUS_URL}", wait_until="load")
        _wait_for_recovery_message(page, "The enhanced view could not load its data (HTTP 500).")
        _assert_filtered_native_focus(page, live_server)
        _assert_expected_panel_marks(page, paired_snapshot)
        _forward_native_post_redirects(page, live_server)
        history = page.evaluate("() => history.length")

        # Only processing the Retry's distinct body turns the message into HTTP 503.
        with page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url):
            page.click("#therapeutic-retry")
        _wait_for_recovery_message(page, "The enhanced view could not load its data (HTTP 503).")
        assert len(attempts) == 2 and len(held) == 0
        assert page.evaluate("() => history.length") == history
        _assert_filtered_native_focus(page, live_server)
        _assert_expected_panel_marks(page, paired_snapshot)

        with (
            page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url),
            page.expect_navigation(wait_until="load"),
        ):
            page.click("#linked-focus-clear")
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_clear(page, live_server)
        assert page.locator("[data-therapeutics-focus-match]").count() == 0

        history = page.evaluate("() => history.length")
        with page.expect_navigation(wait_until="load"):
            page.select_option("#focus-value-trial", "CT0100")
            page.click("#focus-apply-trial")
        page.wait_for_url(re.compile(r"focus_value=CT0100"))
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_focus(page, live_server)
        _assert_expected_panel_marks(page, paired_snapshot)
        _wait_for_routes(page, held, 2)
        with contextlib.suppress(Exception):
            held[-1].continue_()
        _assert_filtered_enhanced_history_free(page, history + 1)
        _assert_filtered_native_focus(page, live_server)
        _assert_expected_panel_marks(page, paired_snapshot)
    finally:
        _abort_held(held)
        page.close()


@pytest.mark.parametrize("mode", ["initial-load", "retry"])
def test_timeout_before_clear_fails_the_action_boundary_guard(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    mode: str,
) -> None:
    """Test-local counterexample from comment 280, not a product defect.

    The pre-Clear signal is clean, then the app's own five-second timer fires;
    the same guard run at the actual Clear activation must report the timeout
    instead of passing from the recovery state.
    """
    page = _ac8_page(request, playwright_session, browser, open_page, "desktop-chromium")
    page.add_init_script(_ACTION_BOUNDARY_PROBE_JS)
    held: list[Any] = []
    attempts: list[Any] = []

    def handle(route: Any) -> None:
        attempts.append(route.request)
        if mode == "retry" and len(attempts) == 1:
            route.fulfill(status=500, body=b"first failure", headers={"content-type": "text/plain"})
        else:
            held.append(route)

    page.route("**/therapeutics/pairmab/data*", handle)
    try:
        page.goto(f"{live_server}{_FILTERED_FOCUS_URL}", wait_until="load")
        if mode == "retry":
            _wait_for_recovery_message(
                page, "The enhanced view could not load its data (HTTP 500)."
            )
            with page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url):
                page.click("#therapeutic-retry")
            _wait_for_routes(page, held, 1)
        else:
            _wait_for_routes(page, held, 1)

        # The old, pre-round-trip observation is clean at this instant.
        before = _read_boundary_state(page)
        request_states = ["completed", "pending"] if mode == "retry" else ["pending"]
        recovery_hidden = mode != "retry"
        recovery_text = (
            ""
            if mode == "initial-load"
            else ("The enhanced view could not load its data (HTTP 500).")
        )
        history = page.evaluate("() => history.length")
        assert (
            _clear_boundary_violations(
                before,
                history_before=history,
                request_states=request_states,
                recovery_hidden=recovery_hidden,
                recovery_text=recovery_text,
            )
            == []
        )

        # Wait for the app's own timeout to fire (event, not a fixed sleep).
        page.wait_for_function(
            "() => (window.__appTimers || []).some("
            "(timer) => timer.delay === 5000 && timer.fired === true)",
            timeout=20000,
        )
        with (
            page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url),
            page.expect_navigation(wait_until="load"),
        ):
            page.click("#linked-focus-clear")

        record = _activation_boundary(page)
        violations = _clear_boundary_violations(
            record,
            history_before=history,
            request_states=["pending"],
            recovery_hidden=True,
            recovery_text="",
        )
        assert violations, "the timeout-before-Clear counterexample passed the guard"
        assert any("timed out" in violation for violation in violations)
        assert record["recoveryText"] == (
            "The enhanced view could not load its data (The data request timed out.)."
        )
        # The interaction itself still reaches the native Clear page.
        _assert_filtered_native_clear(page, live_server)
    finally:
        _abort_held(held)
        page.close()


def test_expected_panel_mark_check_detects_a_missing_e3_row_and_a_hidden_mark(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
) -> None:
    """Test-local sensitivity controls, not a product defect.

    Removing only E3's focused copy (E2 intact) and, separately, hiding one
    expected mark must both trip the per-panel assertion; reverting is clean.
    """
    page = _ac8_page(request, playwright_session, browser, open_page, "desktop-chromium")
    held: list[Any] = []
    page.route("**/therapeutics/pairmab/data*", lambda route: held.append(route))
    try:
        page.goto(f"{live_server}{_FILTERED_FOCUS_URL}", wait_until="load")
        _wait_for_routes(page, held, 1)
        filtered, focused = _fixture_focus_membership(paired_snapshot)
        member = next(iter(focused))
        _open_mark_disclosures(page)
        assert _expected_panel_mark_violations(page, paired_snapshot) == []

        # Drop only E3's focused row; its E2 counterpart stays rendered.
        page.evaluate(
            """(ref) => {
                const row = document.querySelector(
                    '#panel-e3 tr.e3-row[data-ref="' + ref + '"]'
                );
                window.__removedE3 = { row: row, parent: row.parentNode, next: row.nextSibling };
                row.remove();
            }""",
            member,
        )
        assert page.locator(f'#panel-e2 tr.cohort-row[data-ref="{member}"]').count() == 1
        missing = _expected_panel_mark_violations(page, paired_snapshot)
        assert any("e3/cohort-member" in violation for violation in missing)
        assert not any("e2/cohort-member" in violation for violation in missing)
        page.evaluate(
            """() => {
                const saved = window.__removedE3;
                saved.parent.insertBefore(saved.row, saved.next);
            }"""
        )
        assert _expected_panel_mark_violations(page, paired_snapshot) == []

        # Hide one individual expected mark.
        hidden_selector = f'#panel-e7 tr.e7-cohort-row[data-ref="{member}"]'
        page.evaluate(
            """(selector) => {
                const mark = document.querySelector(selector);
                mark.dataset.savedVisibility = mark.style.visibility;
                mark.style.visibility = "hidden";
            }""",
            hidden_selector,
        )
        hidden = _expected_panel_mark_violations(page, paired_snapshot)
        assert any(
            "e7/cohort-member" in violation and "not visible" in violation for violation in hidden
        )
        page.evaluate(
            """(selector) => {
                const mark = document.querySelector(selector);
                mark.style.visibility = mark.dataset.savedVisibility || "";
            }""",
            hidden_selector,
        )
        assert _expected_panel_mark_violations(page, paired_snapshot) == []

        assert page.locator(filtered and f'#panel-e3 tr.e3-row[data-ref="{member}"]').count() == 1
    finally:
        _abort_held(held)
        page.close()


# ---------------------------------------------------------------------------
# Slice 6b additions-only evidence (owner work order, comment 282 option 1):
# after the user activates Retry, every independently expected panel mark
# (member, nonmember and applicable composite) and the server projection are
# checked while the identified Retry request is still held, so a slow check may
# not silently turn the journey into a timeout recovery. The timeout-before-
# Clear sensitivity controls use exactly the per-mode guard arguments of each
# clean positive journey, before and at the actual Clear activation, and
# require the request timeout/abort boundary rule itself to trip. The cases
# above stay read-only controls; these are test-local sensitivity controls, not
# claims of a product defect.
# ---------------------------------------------------------------------------

#: Clean initial-load boundary: the first request is outstanding, recovery is
#: hidden and the message element is empty.
_INITIAL_LOAD_BOUNDARY: dict[str, Any] = {
    "request_states": ["pending"],
    "recovery_hidden": True,
    "recovery_text": "",
}

#: Clean Retry boundary: the first request completed, the user-triggered Retry
#: request is outstanding and the prior HTTP 500 recovery stays visible.
_RETRY_BOUNDARY: dict[str, Any] = {
    "request_states": ["completed", "pending"],
    "recovery_hidden": False,
    "recovery_text": "The enhanced view could not load its data (HTTP 500).",
}

#: The app's own message once its five-second load timer has aborted the request.
_TIMEOUT_RECOVERY_TEXT = "The enhanced view could not load its data (The data request timed out.)."

#: The boundary rule a clean journey must never trip before the Clear click.
_TIMEOUT_VIOLATION = "the app load timeout fired before the Clear activation"


def _boundary_expectations(mode: str) -> dict[str, Any]:
    """The exact state-specific guard arguments of each clean positive journey."""
    return dict(_RETRY_BOUNDARY if mode == "retry" else _INITIAL_LOAD_BOUNDARY)


def _assert_outstanding_boundary(
    page: Any,
    mode: str,
    *,
    history_before: int,
) -> dict[str, Any]:
    """The identified request is still outstanding right now, not in recovery."""
    boundary = _read_boundary_state(page)
    violations = _clear_boundary_violations(
        boundary,
        history_before=history_before,
        **_boundary_expectations(mode),
    )
    assert violations == [], "the boundary state changed while observing:\n" + "\n".join(violations)
    return boundary


@pytest.mark.parametrize("profile", AC8_PROFILES)
def test_expected_panel_marks_while_the_retry_request_is_pending(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    profile: str,
) -> None:
    """Expected panel marks and server projection hold during the held Retry."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile)
    page.add_init_script(_ACTION_BOUNDARY_PROBE_JS)
    held: list[Any] = []
    attempts: list[Any] = []

    def handle(route: Any) -> None:
        attempts.append(route.request)
        if len(attempts) == 1:
            route.fulfill(status=500, body=b"first failure", headers={"content-type": "text/plain"})
        else:
            held.append(route)

    page.route("**/therapeutics/pairmab/data*", handle)
    try:
        page.goto(f"{live_server}{_FILTERED_FOCUS_URL}", wait_until="load")
        _wait_for_recovery_message(page, "The enhanced view could not load its data (HTTP 500).")
        assert len(attempts) == 1
        _assert_filtered_native_focus(page, live_server)
        _assert_expected_panel_marks(page, paired_snapshot)
        _forward_native_post_redirects(page, live_server)
        history = page.evaluate("() => history.length")

        # The Retry click is exactly the second /data request and it is held.
        with page.expect_request(
            lambda request: "/therapeutics/pairmab/data" in request.url
        ) as seen:
            page.click("#therapeutic-retry")
        retry_request = seen.value
        assert len(attempts) == 2
        assert attempts[-1].url == retry_request.url
        for marker in (
            "product=PR_0003",
            "route=Subcutaneous",
            "year_from=2020",
            "year_to=2020",
            "comparison=originator-only",
            "focus_kind=trial",
            "focus_value=CT0100",
        ):
            assert marker in retry_request.url
        assert retry_request.resource_type == "fetch" and retry_request.method == "GET"
        _wait_for_routes(page, held, 1)

        # Outstanding before the mark round-trips, so the check starts in the
        # pending Retry state and not in a recovery state.
        _assert_outstanding_boundary(page, "retry", history_before=history)

        # Every expected member, nonmember and composite mark by its own panel
        # selector, plus the server's independent projection, while the
        # identified Retry request remains held.
        _assert_filtered_native_focus(page, live_server)
        _assert_expected_panel_marks(page, paired_snapshot)

        # The mark checks did not let the app timeout silently take over: the
        # identified request is still outstanding and no recovery was entered.
        _assert_outstanding_boundary(page, "retry", history_before=history)
        assert page.evaluate("() => history.length") == history

        # A real native Clear, proved at the activation itself, then the real
        # native reapply, each with URL/history/filter/mode parity.
        with (
            page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url),
            page.expect_navigation(wait_until="load"),
        ):
            page.click("#linked-focus-clear")
        record = _activation_boundary(page)
        assert (
            _clear_boundary_violations(
                record,
                history_before=history,
                **_RETRY_BOUNDARY,
            )
            == []
        )
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_clear(page, live_server)
        assert page.locator("[data-therapeutics-focus-match]").count() == 0
        _wait_for_routes(page, held, 2)

        history = page.evaluate("() => history.length")
        with page.expect_navigation(wait_until="load"):
            page.select_option("#focus-value-trial", "CT0100")
            page.click("#focus-apply-trial")
        page.wait_for_url(re.compile(r"focus_value=CT0100"))
        assert page.evaluate("() => history.length") == history + 1
        _assert_filtered_native_focus(page, live_server)
        _assert_expected_panel_marks(page, paired_snapshot)
        _wait_for_routes(page, held, 3)

        with contextlib.suppress(Exception):
            held[-1].continue_()
        _assert_filtered_enhanced_history_free(page, history + 1)
        _assert_filtered_native_focus(page, live_server)
        _assert_expected_panel_marks(page, paired_snapshot)
    finally:
        _abort_held(held)
        page.close()


def test_panel_mark_sensitivity_while_a_retry_is_pending(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
) -> None:
    """Test-local sensitivity control, not a product defect.

    The isolated E3 missing/hidden mark control runs while the user-triggered
    Retry request is held: dropping only E3's focused copy (its E2 counterpart
    stays rendered) and hiding one individual mark must each trip the per-panel
    assertion, and the pending state must survive the control into the real
    Clear activation.
    """
    page = _ac8_page(request, playwright_session, browser, open_page, "desktop-chromium")
    page.add_init_script(_ACTION_BOUNDARY_PROBE_JS)
    held: list[Any] = []
    attempts: list[Any] = []

    def handle(route: Any) -> None:
        attempts.append(route.request)
        if len(attempts) == 1:
            route.fulfill(status=500, body=b"first failure", headers={"content-type": "text/plain"})
        else:
            held.append(route)

    page.route("**/therapeutics/pairmab/data*", handle)
    try:
        page.goto(f"{live_server}{_FILTERED_FOCUS_URL}", wait_until="load")
        _wait_for_recovery_message(page, "The enhanced view could not load its data (HTTP 500).")
        _forward_native_post_redirects(page, live_server)
        history = page.evaluate("() => history.length")

        with page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url):
            page.click("#therapeutic-retry")
        _wait_for_routes(page, held, 1)
        _assert_outstanding_boundary(page, "retry", history_before=history)

        filtered, focused = _fixture_focus_membership(paired_snapshot)
        member = next(iter(focused))
        _open_mark_disclosures(page)
        assert _expected_panel_mark_violations(page, paired_snapshot) == []

        # Drop only E3's focused row; its E2 counterpart stays rendered.
        page.evaluate(
            """(ref) => {
                const row = document.querySelector(
                    '#panel-e3 tr.e3-row[data-ref="' + ref + '"]'
                );
                window.__removedE3 = { row: row, parent: row.parentNode, next: row.nextSibling };
                row.remove();
            }""",
            member,
        )
        assert page.locator(f'#panel-e2 tr.cohort-row[data-ref="{member}"]').count() == 1
        missing = _expected_panel_mark_violations(page, paired_snapshot)
        assert any("e3/cohort-member" in violation for violation in missing)
        assert not any("e2/cohort-member" in violation for violation in missing)
        page.evaluate(
            """() => {
                const saved = window.__removedE3;
                saved.parent.insertBefore(saved.row, saved.next);
            }"""
        )
        assert _expected_panel_mark_violations(page, paired_snapshot) == []

        # Hide one individual expected mark.
        hidden_selector = f'#panel-e7 tr.e7-cohort-row[data-ref="{member}"]'
        page.evaluate(
            """(selector) => {
                const mark = document.querySelector(selector);
                mark.dataset.savedVisibility = mark.style.visibility;
                mark.style.visibility = "hidden";
            }""",
            hidden_selector,
        )
        hidden = _expected_panel_mark_violations(page, paired_snapshot)
        assert any(
            "e7/cohort-member" in violation and "not visible" in violation for violation in hidden
        )
        page.evaluate(
            """(selector) => {
                const mark = document.querySelector(selector);
                mark.style.visibility = mark.dataset.savedVisibility || "";
            }""",
            hidden_selector,
        )
        assert _expected_panel_mark_violations(page, paired_snapshot) == []
        assert page.locator(f'#panel-e3 tr.e3-row[data-ref="{member}"]').count() == 1

        # The sensitivity control never left the pending Retry state, and the
        # real Clear activation still satisfies the same-state guard.
        _assert_outstanding_boundary(page, "retry", history_before=history)
        assert page.evaluate("() => history.length") == history
        with (
            page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url),
            page.expect_navigation(wait_until="load"),
        ):
            page.click("#linked-focus-clear")
        record = _activation_boundary(page)
        assert (
            _clear_boundary_violations(
                record,
                history_before=history,
                **_RETRY_BOUNDARY,
            )
            == []
        )
        _assert_filtered_native_clear(page, live_server)
    finally:
        _abort_held(held)
        page.close()


@pytest.mark.parametrize("mode", ["initial-load", "retry"])
def test_timeout_before_clear_trips_the_state_specific_boundary_rule(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    paired_snapshot: Snapshot,
    mode: str,
) -> None:
    """Test-local counterexample, not a product defect.

    The clean guard is satisfied with exactly the arguments of the
    corresponding positive journey, then the app's own five-second timer fires.
    At the actual Clear activation the same arguments must now report the
    request timeout/abort boundary itself (the fired timer and the aborted
    request), not merely a recovery-text or state-configuration mismatch.
    """
    page = _ac8_page(request, playwright_session, browser, open_page, "desktop-chromium")
    page.add_init_script(_ACTION_BOUNDARY_PROBE_JS)
    held: list[Any] = []
    attempts: list[Any] = []

    def handle(route: Any) -> None:
        attempts.append(route.request)
        if mode == "retry" and len(attempts) == 1:
            route.fulfill(status=500, body=b"first failure", headers={"content-type": "text/plain"})
        else:
            held.append(route)

    page.route("**/therapeutics/pairmab/data*", handle)
    try:
        page.goto(f"{live_server}{_FILTERED_FOCUS_URL}", wait_until="load")
        if mode == "retry":
            _wait_for_recovery_message(
                page, "The enhanced view could not load its data (HTTP 500)."
            )
            with page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url):
                page.click("#therapeutic-retry")
            _wait_for_routes(page, held, 1)
        else:
            _wait_for_routes(page, held, 1)

        expectations = _boundary_expectations(mode)
        history = page.evaluate("() => history.length")

        # The clean state is accepted with the same arguments the positive
        # journey uses for this mode.
        before = _read_boundary_state(page)
        assert (
            _clear_boundary_violations(
                before,
                history_before=history,
                **expectations,
            )
            == []
        )

        # Wait for the app's own timeout to fire (event, not a fixed sleep).
        page.wait_for_function(
            "() => (window.__appTimers || []).some("
            "(timer) => timer.delay === 5000 && timer.fired === true)",
            timeout=20000,
        )
        with (
            page.expect_request(lambda request: "/therapeutics/pairmab/data" in request.url),
            page.expect_navigation(wait_until="load"),
        ):
            page.click("#linked-focus-clear")

        record = _activation_boundary(page)
        violations = _clear_boundary_violations(
            record,
            history_before=history,
            **expectations,
        )
        assert violations, f"the timed-out {mode} state passed the clean guard"
        # The fired app timer is the actual timeout boundary rule.
        assert _TIMEOUT_VIOLATION in violations
        # The request itself crossed the abort boundary: it is no longer pending.
        states_at_activation = [item["state"] for item in record["dataRequests"]]
        assert states_at_activation[-1] == "aborted"
        assert states_at_activation != expectations["request_states"]
        assert any(
            "data request states" in violation and "aborted" in violation
            for violation in violations
        )
        assert record["recoveryText"] == _TIMEOUT_RECOVERY_TEXT
        # The interaction itself still reaches the native Clear page.
        _assert_filtered_native_clear(page, live_server)
    finally:
        _abort_held(held)
        page.close()


# ---------------------------------------------------------------------------
# Slice 6c: chart preview and persistent-detail parity (comment 254 findings
# 4 and 6). The oracle is this module's own raw source input and the frozen
# Wilson definition, never the enhanced response the scenario exercises.
# ---------------------------------------------------------------------------

#: Literal source strings that look like markup on every chart surface.
CHART_PARITY_TRADE_NAME = "Parity <b>brand</b>"
CHART_PARITY_DETECTION = "Yes (<b>neutralising</b>)"
CHART_PARITY_PK_TEXT = "Antibodies <b>reduced</b> exposure"
CHART_PARITY_TIMEPOINT = "Day 28 (± 2 days)"
CHART_PARITY_SOURCE_HREF = "https://clinicaltrials.gov/study/NCT00000001"


def _wilson_text(x: int, n: int) -> str:
    """The frozen two-sided 95% Wilson interval, derived from x and n here."""
    import math

    z = 1.959963984540054
    p = x / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return f"{(centre - half) * 100:.2f}%\u2013{(centre + half) * 100:.2f}%"


def chart_parity_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Two exposed cohorts of one indication whose source cells carry every detail."""
    clinical = [
        _raw_clinical_row(
            1,
            "Paritymab",
            "PR_P1",
            trial="CT7001",
            arm="A1",
            x=12,
            n=90,
            extra={
                "Therapeutic Assessed for ADA Trade name": CHART_PARITY_TRADE_NAME,
                "Trial Arm Description": "A1 (<b>cohort</b>)",
                "Trial Arm Timepoint Description": CHART_PARITY_TIMEPOINT,
                "ADA detection assay used": "ELISA <b>screen</b>",
                "Number of patients analyzed for nADA": "40",
                "Number of patients with nADAs": "6",
                "Frequency nADA+ patients reported": "15.0",
                "nADAs detected": CHART_PARITY_DETECTION,
                "Number of patients analyzed for ADA titers": "12",
                "Average ADA titers": "<10",
                "ADA interpreted to impact PK": CHART_PARITY_PK_TEXT,
                "Trial External Source": "Clinicaltrials.gov",
                "External Source Identifier": "NCT00000001",
            },
        ),
        _raw_clinical_row(
            2,
            "Paritymab",
            "PR_P1",
            trial="CT7002",
            arm="A2",
            x=4,
            n=50,
            extra={
                "Therapeutic Assessed for ADA Trade name": CHART_PARITY_TRADE_NAME,
                "Trial Arm Description": "A2 (<b>cohort</b>)",
                "Trial Arm Timepoint Description": "Week 24",
                "ADA detection assay used": "ELISA",
                "Trial External Source": "Clinicaltrials.gov",
                "External Source Identifier": "NCT00000002",
            },
        ),
        _raw_clinical_row(
            3,
            "Paritymab",
            "PR_P1",
            trial="CT7003",
            arm="A1",
            x=7,
            n=100,
            extra={
                "Therapeutic Assessed for ADA Trade name": CHART_PARITY_TRADE_NAME,
                "Trial Arm Description": "A1",
                "Trial Arm Timepoint Description": "Week 8",
                "ADA detection assay used": "ELISA",
                "Disease Indication Category": "Infections and infestations",
                "Trial External Source": "Clinicaltrials.gov",
                "External Source Identifier": "NCT00000003",
            },
        ),
    ]
    snapshot = _raw_producer_snapshot(tmp_path, clinical, [_raw_therapeutic_row("PR_P1")])
    return _serve_raw_ac8(monkeypatch, snapshot)


@pytest.fixture
def chart_parity_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Serve the dedicated chart-parity source rows through the real routes."""
    return chart_parity_source(tmp_path, monkeypatch)


def _tag_chart_marks(page: Any, selector: str) -> int:
    """Tag the plotted marks of one chart in visual order and return the count."""
    return page.evaluate(
        """(selector) => {
            const chart = document.querySelector(selector);
            if (!chart) return 0;
            const marks = [...chart.querySelectorAll('svg path')]
                .filter((element) => {
                    const box = element.getBoundingClientRect();
                    return box.width > 2 && box.height > 2
                        && box.width < 800 && box.height < 120;
                })
                .sort((left, right) => {
                    const a = left.getBoundingClientRect();
                    const b = right.getBoundingClientRect();
                    return a.x - b.x || a.y - b.y;
                });
            marks.forEach((element, index) => {
                element.setAttribute('data-parity-mark', String(index));
            });
            return marks.length;
        }""",
        selector,
    )


def _hover_chart_mark(page: Any, selector: str, index: int, needle: str) -> None:
    """Hover one tagged mark and wait for its own tooltip text."""
    page.locator(selector).scroll_into_view_if_needed()
    assert _point_at(page, selector, index)
    try:
        page.wait_for_function(
            "([selector, needle]) => (document.querySelector(selector)?.textContent || '')"
            ".includes(needle)",
            arg=[selector, needle],
            timeout=8000,
        )
    except Exception:
        print("PREVIEW", selector, page.locator(selector).text_content()[:1200])
        print(
            "POINT",
            page.evaluate(
                "() => ({x: window.scrollX, y: window.scrollY, w: innerWidth, h: innerHeight})"
            ),
        )
        raise


def _point_at(page: Any, selector: str, index: int) -> bool:
    """Move the pointer to the centre of one tagged mark, if it is reachable."""
    point = page.evaluate(
        """([selector, index]) => {
            const element = document.querySelector(
                selector + ' [data-parity-mark="' + index + '"]');
            if (!element) return null;
            const box = element.getBoundingClientRect();
            const x = box.x + box.width / 2;
            const y = box.y + box.height / 2;
            if (x < 1 || y < 1 || x > window.innerWidth - 1 || y > window.innerHeight - 1) {
                return null;
            }
            return { x, y };
        }""",
        [selector, index],
    )
    if point is None:
        return False
    page.mouse.move(point["x"], point["y"])
    return True


def _hover_chart_mark_with(page: Any, selector: str, count: int, needle: str) -> int:
    """Hover each tagged mark until the tooltip names `needle`; return its index."""
    page.wait_for_selector(f"{selector} svg", state="visible", timeout=8000)
    page.locator(selector).scroll_into_view_if_needed()
    assert count > 0, f"no plotted mark was found in {selector}"
    for index in range(count):
        if not _point_at(page, selector, index):
            continue
        try:
            page.wait_for_function(
                "([selector, needle]) => (document.querySelector(selector)?.textContent || '')"
                ".includes(needle)",
                arg=[selector, needle],
                timeout=2000,
            )
            return index
        except Exception:
            continue
    raise AssertionError(f"no hovered mark in {selector} exposed {needle!r}")


def _assert_literal_markup(page: Any, surface: str) -> None:
    """A markup-like source string stays literal text on a chart surface."""
    text = page.locator(surface).text_content() or ""
    assert "<b>" in text and "</b>" in text, text
    assert page.locator(f"{surface} b").count() == 0
    assert page.locator(f"{surface} script").count() == 0


def _assert_chart_surface_fits(page: Any, label: str) -> None:
    """The page never scrolls sideways and the new detail region fits the viewport."""
    report = layout(page)
    assert report["document"] <= report["viewport"], f"{label}: {report['offenders']}"
    assert report["offenders"] == [], f"{label}: {report['offenders']}"
    fits = page.evaluate(
        """() => {
            const element = document.querySelector('#chart-detail');
            const box = element.getBoundingClientRect();
            return {
                left: box.left,
                right: box.right,
                scroll: element.scrollWidth,
                client: element.clientWidth,
                viewport: window.innerWidth,
            };
        }"""
    )
    assert fits["left"] >= -0.5 and fits["right"] <= fits["viewport"] + 0.5, fits
    assert fits["scroll"] <= fits["client"] + 1, fits


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_e3_bar_hover_preview_matches_the_accessible_table(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    chart_parity_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Finding 4: an actual E3 hover exposes the table's cohort facts, literally."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile, scheme=scheme)
    try:
        page.goto(f"{live_server}/therapeutics/paritymab", wait_until="load")
        _wait_enhanced(page)
        assert page.locator("#therapeutic-recovery").is_hidden()
        assert _tag_chart_marks(page, "#chart-e3") >= 3
        # E3 lists the exposed cohorts in E2 order: the first bar is row 1.
        _hover_chart_mark(page, "#chart-e3", 0, "12 / 90")

        preview = page.locator("#chart-e3").text_content() or ""
        assert "Parity <b>brand</b>: 12/90 (13.33%)" in preview
        assert "Trial: CT7001" in preview
        assert "Arm: A1" in preview
        assert f"Selected timepoint: {CHART_PARITY_TIMEPOINT}" in preview
        assert "ADA x / n: 12 / 90" in preview
        assert "ADA frequency at a timepoint: 13.33%" in preview
        assert f"Wilson 95%: {_wilson_text(12, 90)}" in preview
        assert "Assay reporting: reported" in preview
        assert "NAb reporting: reported" in preview
        assert "NAb x / n: 6 / 40" in preview
        assert "NAb source percentage: 15.00%" in preview
        assert f"NAb detection: {CHART_PARITY_DETECTION}" in preview
        assert "ADA titer reporting: reported" in preview
        assert "ADA titer denominator: 12" in preview
        assert "ADA titer average: <10" in preview
        assert "PK impact classification: Inconclusive" in preview
        assert f"PK impact source text: {CHART_PARITY_PK_TEXT}" in preview
        assert f"Source link: {CHART_PARITY_SOURCE_HREF}" in preview
        # The same facts are rendered by the native accessible table.
        native = page.locator("#panel-e2").inner_text()
        assert "12" in native and "90" in native and CHART_PARITY_TIMEPOINT in native
        _assert_literal_markup(page, "#chart-e3")
        _assert_chart_surface_fits(page, f"E3 hover preview on {profile}/{scheme}")
    finally:
        page.close()


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_e5_scatter_hover_preview_and_composite_contributors(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    chart_parity_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Finding 4: an actual scatter hover and the composite list its cohorts."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile, scheme=scheme)
    touch = profile != "desktop-chromium"
    try:
        page.goto(f"{live_server}/therapeutics/paritymab", wait_until="load")
        _wait_enhanced(page)
        marks = _tag_chart_marks(page, "#chart-e5")
        index = _hover_chart_mark_with(page, "#chart-e5", marks, "12 / 90")
        assert index >= 0

        preview = page.locator("#chart-e5").text_content() or ""
        assert "Parity <b>brand</b>: 12/90 (13.33%)" in preview
        assert "Trial: CT7001" in preview
        assert f"Selected timepoint: {CHART_PARITY_TIMEPOINT}" in preview
        assert "ADA x / n: 12 / 90" in preview
        assert f"Wilson 95%: {_wilson_text(12, 90)}" in preview
        assert f"NAb detection: {CHART_PARITY_DETECTION}" in preview
        assert "ADA titer average: <10" in preview
        assert "PK impact classification: Inconclusive" in preview
        assert f"Source link: {CHART_PARITY_SOURCE_HREF}" in preview
        _assert_literal_markup(page, "#chart-e5")

        # The composite category offers every contributing cohort as details.
        item = page.locator(
            "#chart-selectors li:has([data-focus-selector]"
            '[data-focus-value="Cancer and neoplasms"])'
        )
        assert item.count() == 1
        contributor_refs = sorted(
            int(button.get_attribute("data-chart-details"))
            for button in item.locator("[data-chart-details]").all()
        )
        assert contributor_refs == [1, 2]
        expected = {1: ("12 / 90", "CT7001"), 2: ("4 / 50", "CT7002")}
        for ref, (counts, trial) in expected.items():
            mark = item.locator(f'[data-chart-details="{ref}"]').first
            if touch:
                mark.tap()
            else:
                mark.focus()
                page.keyboard.press("Enter")
            assert page.locator("#chart-detail").is_visible()
            body = page.locator("#chart-detail-body").inner_text()
            assert counts in body
            assert trial in body
            if touch:
                page.locator("#chart-detail-close").tap()
            else:
                page.locator("#chart-detail-close").focus()
                page.keyboard.press("Enter")
            assert page.locator("#chart-detail").is_hidden()
        _assert_chart_surface_fits(page, f"E5 hover preview on {profile}/{scheme}")
    finally:
        page.close()


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_persistent_chart_details_survive_pointer_movement(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    chart_parity_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Finding 6: keyboard/touch details keep their exact fields and source link."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile, scheme=scheme)
    touch = profile != "desktop-chromium"
    try:
        page.goto(f"{live_server}/therapeutics/paritymab", wait_until="load")
        _wait_enhanced(page)
        assert page.locator("#chart-detail").is_hidden()

        button = page.locator('#chart-selectors [data-chart-details="1"]').first
        box = button.bounding_box()
        assert box is not None and box["width"] >= 44 and box["height"] >= 44
        if touch:
            button.tap()
        else:
            button.focus()
            page.keyboard.press("Enter")
        assert page.locator("#chart-detail").is_visible()
        assert button.get_attribute("aria-expanded") == "true"
        # Focus and disclosure stay distinct named controls.
        assert (
            page.locator("#chart-selectors [data-focus-selector][aria-pressed='true']").count() == 0
        )

        body = page.locator("#chart-detail-body").inner_text()
        assert "Trial" in body and "CT7001" in body
        assert "Arm" in body and "A1" in body
        assert "Selected timepoint" in body and CHART_PARITY_TIMEPOINT in body
        assert "ADA x / n" in body and "12 / 90" in body
        assert "Wilson 95%" in body and _wilson_text(12, 90) in body
        assert "NAb reporting" in body and "reported" in body
        assert "NAb source percentage" in body and "15.00%" in body
        assert "NAb detection" in body and CHART_PARITY_DETECTION in body
        assert "ADA titer reporting" in body and "reported" in body
        assert "ADA titer denominator" in body and "12" in body
        assert "ADA titer average" in body and "<10" in body
        assert "PK impact classification" in body and "Inconclusive" in body
        assert CHART_PARITY_PK_TEXT in body
        assert page.locator("#chart-detail-body b, #chart-detail-body script").count() == 0

        source = page.locator("#chart-detail-source")
        assert source.is_visible()
        assert source.get_attribute("href") == CHART_PARITY_SOURCE_HREF
        # A persistent disclosure does not depend on pointer position.
        page.mouse.move(4, 4)
        assert page.locator("#chart-detail").is_visible()
        assert source.get_attribute("href") == CHART_PARITY_SOURCE_HREF
        assert button.get_attribute("aria-expanded") == "true"

        # An independent focus selector does not replace the open disclosure.
        focus = page.locator(
            '#chart-selectors [data-focus-selector][data-focus-kind="trial"]'
            '[data-focus-value="CT7001"]'
        ).first
        assert focus.count() == 1
        focus.click()
        page.wait_for_function(
            "() => document.querySelectorAll('[data-therapeutics-focus-match=\"true\"]').length > 0"
        )
        assert focus.get_attribute("aria-pressed") == "true"
        assert page.locator("#chart-detail").is_visible()
        assert button.get_attribute("aria-expanded") == "true"

        if touch:
            page.locator("#chart-detail-close").tap()
        else:
            page.locator("#chart-detail-close").focus()
            page.keyboard.press("Enter")
        assert page.locator("#chart-detail").is_hidden()
        assert button.get_attribute("aria-expanded") == "false"
        restored = page.evaluate("() => document.activeElement?.getAttribute('data-chart-details')")
        assert restored == "1"
        _assert_chart_surface_fits(page, f"chart details on {profile}/{scheme}")
    finally:
        page.close()


# ---------------------------------------------------------------------------
# Slice 6c rework: visible previews, literal ECharts syntax, mark association
# and activated source destinations (comment 288 findings 1-4).
# ---------------------------------------------------------------------------

R3_TOKENS_TRADE = "Tokensmab {danger|brand}"
R3_TOKENS_DETECTION = "Yes {style|detect} text"
R3_TOKENS_PK = "{emphasis|PK} exposure reduction"
R3_TOKENS_EFFICACY = "No {style|effect} on efficacy"
R3_TOKENS_ARM = "Arm {note|one}"
R3_TOKENS_TIMEPOINT = "Day 28 {visit|A}"
R3_TOKENS_ASSAY = "ELISA {assay|first}"
R3_TOKENS_POPULATION = "Adults with solid tumours"
R3_TOKENS_DOSE = "40 mg weekly"
R3_TOKENS_SCHEDULE = "Every 2 weeks"
R3_TOKENS_COMEDICATION = "Methotrexate"
R3_SOURCE_HREF_1 = "https://clinicaltrials.gov/study/NCT00000001"
R3_SOURCE_HREF_2 = "https://clinicaltrials.gov/study/NCT00000002"


def chart_tokens_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Reordered, sparse, token-syntax source rows projected by the real producer.

    Chronological E3 order (2010, 2012, 2024) differs from source order and the
    first source row is plotted last. Row 4 has no ADA denominator, so the E3
    reference list is sparse (2, 3, 1) even though fine-grained source rows 1-4
    exist. Each token field is raw source text, never markup.
    """
    clinical = [
        _raw_clinical_row(
            1,
            "Tokensmab",
            "PR_T1",
            trial="CT7001",
            arm="A1",
            x=12,
            n=90,
            start="2024-01-15",
            extra={
                "Therapeutic Assessed for ADA Trade name": R3_TOKENS_TRADE,
                "Trial Arm Description": R3_TOKENS_ARM,
                "Trial Arm Timepoint Description": R3_TOKENS_TIMEPOINT,
                "Disease Indication Description": "Solid tumour cohort",
                "Patient Population": R3_TOKENS_POPULATION,
                "Dosing Description": R3_TOKENS_DOSE,
                "Therapeutic Dosing Schedule Description": R3_TOKENS_SCHEDULE,
                "Co-administered drugs": R3_TOKENS_COMEDICATION,
                "ADA detection assay used": R3_TOKENS_ASSAY,
                "ADA assay sensitivity or calculation": "0.5 ng/mL",
                "Number of patients analyzed for nADA": "40",
                "Number of patients with nADAs": "6",
                "Frequency nADA+ patients reported": "15.0",
                "nADAs detected": R3_TOKENS_DETECTION,
                "Number of patients analyzed for ADA titers": "12",
                "Average ADA titers": "<10",
                "Number of patients analyzed for nADAs titers": "8",
                "Average nADA's titers": "20",
                "Frequency of patients with hypersensitivity or injection site reactions": "3.0",
                "ADA interpreted to impact PK": R3_TOKENS_PK,
                "ADA interpreted to impact Efficacy": R3_TOKENS_EFFICACY,
                "Trial External Source": "Clinicaltrials.gov",
                "External Source Identifier": "NCT00000001",
            },
        ),
        _raw_clinical_row(
            2,
            "Tokensmab",
            "PR_T1",
            trial="CT7002",
            arm="A2",
            x=4,
            n=50,
            start="2010-05-01",
            extra={
                "Therapeutic Assessed for ADA Trade name": R3_TOKENS_TRADE,
                "Trial Arm Description": "A2",
                "Trial Arm Timepoint Description": "Week 24",
                "Patient Population": R3_TOKENS_POPULATION,
                "Dosing Description": "80 mg",
                "Therapeutic Dosing Schedule Description": "Every 4 weeks",
                "ADA detection assay used": "ELISA",
                "Number of patients analyzed for nADA": "20",
                "Number of patients with nADAs": "2",
                "Frequency nADA+ patients reported": "10.0",
                "nADAs detected": "Neutralising positive",
                "Number of patients analyzed for ADA titers": "5",
                "Average ADA titers": "20",
                "Trial External Source": "Clinicaltrials.gov",
                "External Source Identifier": "NCT00000002",
            },
        ),
        _raw_clinical_row(
            3,
            "Tokensmab",
            "PR_T1",
            trial="CT7003",
            arm="A1",
            x=7,
            n=100,
            start="2012-03-01",
            extra={
                "Therapeutic Assessed for ADA Trade name": R3_TOKENS_TRADE,
                "Trial Arm Description": "A1",
                "Trial Arm Timepoint Description": "Week 12",
                "Disease Indication Category": "Infections and infestations",
                "Trial External Source": "Clinicaltrials.gov",
                "External Source Identifier": "NCT00000003",
            },
        ),
        _raw_clinical_row(
            4,
            "Tokensmab",
            "PR_T1",
            trial="CT7004",
            arm="A9",
            x=0,
            n=0,
            start="2015-07-01",
            extra={
                "Therapeutic Assessed for ADA Trade name": R3_TOKENS_TRADE,
                "Disease Indication Category": "Infections and infestations",
                "Number of Patients analyzed for ADA": "",
                "Number of ADA+ patients": "",
                "Trial External Source": "Clinicaltrials.gov",
                "External Source Identifier": "NCT00000004",
            },
        ),
    ]
    snapshot = _raw_producer_snapshot(tmp_path, clinical, [_raw_therapeutic_row("PR_T1")])
    return _serve_raw_ac8(monkeypatch, snapshot)


@pytest.fixture
def chart_tokens_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Serve the token/reordered/sparse source rows through the real routes."""
    return chart_tokens_source(tmp_path, monkeypatch)


def _preview_visibility(page: Any, selector: str, labels: list[str]) -> dict[str, Any]:
    """Measure every named preview line inside the viewport and its own surface."""
    return page.evaluate(
        """([selector, labels]) => {
            const chart = document.querySelector(selector);
            const report = {
                tooltip: null, lines: {}, viewport: { w: innerWidth, h: innerHeight },
            };
            if (!chart) { report.error = 'no chart'; return report; }
            const tooltip = chart.querySelector('.chart-preview');
            if (!tooltip) { report.error = 'no .chart-preview'; return report; }
            const rect = tooltip.getBoundingClientRect();
            const style = getComputedStyle(tooltip);
            report.tooltip = {
                display: style.display,
                visibility: style.visibility,
                opacity: style.opacity,
                left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom,
                width: rect.width, height: rect.height,
                scrollHeight: tooltip.scrollHeight,
                clientHeight: tooltip.clientHeight,
            };
            for (const label of labels) {
                const line = tooltip.querySelector('[data-preview-label="' + label + '"]');
                if (!line) { report.lines[label] = null; continue; }
                const lineRect = line.getBoundingClientRect();
                report.lines[label] = {
                    text: line.textContent || '',
                    visible: !!(lineRect.width && lineRect.height),
                    left: lineRect.left, top: lineRect.top,
                    right: lineRect.right, bottom: lineRect.bottom,
                };
            }
            return report;
        }""",
        [selector, labels],
    )


def _assert_preview_is_painted(page: Any, selector: str, expected: dict[str, str]) -> None:
    """Every required line is painted, readable and wholly inside the viewport."""
    report = _preview_visibility(page, selector, list(expected))
    assert "error" not in report, report
    tooltip = report["tooltip"]
    assert tooltip is not None, report
    assert tooltip["display"] != "none" and tooltip["visibility"] != "hidden", tooltip
    assert float(tooltip["opacity"] or 0) > 0.9, tooltip
    assert tooltip["width"] > 0 and tooltip["height"] > 0, tooltip
    assert tooltip["scrollHeight"] <= tooltip["clientHeight"] + 1, tooltip
    viewport = report["viewport"]
    assert tooltip["top"] >= -0.5 and tooltip["left"] >= -0.5, tooltip
    assert tooltip["bottom"] <= viewport["h"] + 0.5, tooltip
    assert tooltip["right"] <= viewport["w"] + 0.5, tooltip
    for label, expected_text in expected.items():
        line = report["lines"][label]
        assert line is not None, f"{selector}: missing preview line {label!r}: {report}"
        assert line["visible"], f"{selector}: {label} is not painted: {line}"
        assert expected_text in line["text"], f"{selector}: {label}: {line['text']!r}"
        assert line["top"] >= -0.5 and line["left"] >= -0.5, (label, line)
        assert line["bottom"] <= viewport["h"] + 0.5, (label, line)
        assert line["right"] <= viewport["w"] + 0.5, (label, line)


PREVIEW_FIELDS_AFTER_NAB_REF1 = {
    "NAb x / n": "NAb x / n: 6 / 40",
    "NAb source percentage": "NAb source percentage: 15.00%",
    "NAb detection": f"NAb detection: {R3_TOKENS_DETECTION}",
    "ADA titer average": "ADA titer average: <10",
    "PK impact classification": "PK impact classification: Inconclusive",
    "PK impact source text": f"PK impact source text: {R3_TOKENS_PK}",
    "Source link": f"Source link: {R3_SOURCE_HREF_1}",
}
PREVIEW_FIELDS_AFTER_NAB_REF2 = {
    "NAb x / n": "NAb x / n: 2 / 20",
    "NAb source percentage": "NAb source percentage: 10.00%",
    "NAb detection": "NAb detection: Neutralising positive",
    "ADA titer average": "ADA titer average: 20",
    "PK impact classification": "PK impact classification: Not reported",
    "Source link": f"Source link: {R3_SOURCE_HREF_2}",
}


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_hover_previews_are_painted_in_full_on_both_charts(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    chart_tokens_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Finding 1: the fields after NAb x/n are readable in the painted surface."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile, scheme=scheme)
    try:
        page.goto(f"{live_server}/therapeutics/tokensmab", wait_until="load")
        _wait_enhanced(page)
        assert _tag_chart_marks(page, "#chart-e3") >= 3
        _hover_chart_mark(page, "#chart-e3", 0, "4 / 50")
        _assert_preview_is_painted(page, "#chart-e3", PREVIEW_FIELDS_AFTER_NAB_REF2)
        # The whole preview stays literal text: no parsed markup elements.
        assert page.locator("#chart-e3 .chart-preview b").count() == 0
        assert page.locator("#chart-e3 .chart-preview script").count() == 0
        _assert_chart_surface_fits(page, f"E3 painted preview on {profile}/{scheme}")

        marks = _tag_chart_marks(page, "#chart-e5")
        _hover_chart_mark_with(page, "#chart-e5", marks, "12 / 90")
        _assert_preview_is_painted(page, "#chart-e5", PREVIEW_FIELDS_AFTER_NAB_REF1)
        assert page.locator("#chart-e5 .chart-preview b").count() == 0
        _assert_chart_surface_fits(page, f"E5 painted preview on {profile}/{scheme}")
    finally:
        page.close()


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_chart_surfaces_render_echarts_token_syntax_literally(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    chart_tokens_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Finding 2: `{style|text}` and HTML-like source cells stay literal text."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile, scheme=scheme)
    try:
        page.goto(f"{live_server}/therapeutics/tokensmab", wait_until="load")
        _wait_enhanced(page)
        assert _tag_chart_marks(page, "#chart-e3") >= 3
        # The third bar is the token source row (12 / 90).
        _hover_chart_mark(page, "#chart-e3", 2, "12 / 90")
        e3 = page.locator("#chart-e3 .chart-preview")
        assert e3.count() == 1
        text = e3.inner_text()
        for literal in (R3_TOKENS_TRADE, R3_TOKENS_ARM, R3_TOKENS_ASSAY, R3_TOKENS_DETECTION):
            assert literal in text, (literal, text)
        assert e3.locator("b, i, span").count() == 0

        # The persistent detail renders the same raw source cells literally.
        button = page.locator('#chart-selectors [data-chart-details="1"]').first
        button.focus()
        page.keyboard.press("Enter")
        body = page.locator("#chart-detail-body")
        assert body.is_visible()
        detail_text = body.inner_text()
        for literal in (
            R3_TOKENS_TRADE,
            R3_TOKENS_ARM,
            R3_TOKENS_ASSAY,
            R3_TOKENS_DETECTION,
            R3_TOKENS_PK,
            R3_TOKENS_EFFICACY,
        ):
            assert literal in detail_text, (literal, detail_text)
        assert body.locator("b, i, script").count() == 0

        marks = _tag_chart_marks(page, "#chart-e5")
        _hover_chart_mark_with(page, "#chart-e5", marks, "12 / 90")
        e5 = page.locator("#chart-e5 .chart-preview")
        assert e5.count() == 1
        e5_text = e5.inner_text()
        for literal in (R3_TOKENS_TRADE, R3_TOKENS_DETECTION, R3_TOKENS_PK):
            assert literal in e5_text, (literal, e5_text)
        assert e5.locator("b, i, span").count() == 0
    finally:
        page.close()


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_e3_detail_controls_associate_with_the_visual_bar_order(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    chart_tokens_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Finding 3: ordinals and identities match the chronological bar order."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile, scheme=scheme)
    touch = profile != "desktop-chromium"
    try:
        page.goto(f"{live_server}/therapeutics/tokensmab", wait_until="load")
        _wait_enhanced(page)
        assert _tag_chart_marks(page, "#chart-e3") == 3
        # The chronological visual order is CT7002 (2010), CT7003 (2012), CT7001
        # (2024); source order and reference order differ.
        expected_order = [
            ("CT7002", "4 / 50"),
            ("CT7003", "7 / 100"),
            ("CT7001", "12 / 90"),
        ]
        for index, (trial, counts) in enumerate(expected_order):
            _hover_chart_mark(page, "#chart-e3", index, trial)
            preview = page.locator("#chart-e3 .chart-preview").inner_text()
            assert f"Trial: {trial}" in preview, (index, preview)
            assert f"ADA x / n: {counts}" in preview, (index, preview)

        # The visible ordinals identify the same marks without hover.
        ordinals = page.evaluate(
            "() => [...document.querySelectorAll('#chart-e3 .chart-bar-ordinal')]"
            ".map((node) => node.textContent)"
        )
        assert ordinals == ["1", "2", "3"], ordinals
        geometry = page.evaluate(
            """() => {
                const chart = document.querySelector('#chart-e3').getBoundingClientRect();
                return [...document.querySelectorAll('#chart-e3 .chart-bar-ordinal')]
                    .map((node) => {
                        const box = node.getBoundingClientRect();
                        const style = getComputedStyle(node);
                        return {
                            text: node.textContent,
                            width: box.width, height: box.height,
                            insideChart:
                                box.top >= chart.top - 0.5 && box.bottom <= chart.bottom + 0.5,
                            insideViewport: box.left >= 0 && box.right <= innerWidth
                                && box.top >= 0 && box.bottom <= innerHeight,
                            display: style.display, visibility: style.visibility,
                        };
                    });
            }"""
        )
        for item in geometry:
            assert item["width"] > 0 and item["height"] > 0, item
            assert item["display"] != "none" and item["visibility"] != "hidden", item
            assert item["insideChart"] and item["insideViewport"], item
        aria = page.locator("#chart-e3").get_attribute("aria-label") or ""
        for trial, counts in expected_order:
            assert trial in aria and counts in aria, aria

        labels = page.evaluate(
            """() => [...document.querySelectorAll('#chart-selectors button[data-chart-details]')]
                .map((button) => button.textContent || '')
                .filter((text) => text.startsWith('Details bar '))"""
        )
        assert len(labels) == 3, labels
        for index, (trial, counts) in enumerate(expected_order):
            assert labels[index].startswith(f"Details bar {index + 1}"), labels
            assert trial in labels[index], labels
            assert counts in labels[index], labels

        # Keyboard or touch activation opens exactly that visual mark's cohort.
        for index, (trial, counts) in enumerate(expected_order):
            button = page.locator(
                "#chart-selectors button[data-chart-details]",
                has_text=f"Details bar {index + 1}",
            ).first
            if touch:
                button.tap()
            else:
                button.focus()
                page.keyboard.press("Enter")
            body = page.locator("#chart-detail-body").inner_text()
            assert "Trial" in body and trial in body, (index, body)
            assert "ADA x / n" in body and counts in body, (index, body)
            if touch:
                page.locator("#chart-detail-close").tap()
            else:
                page.locator("#chart-detail-close").focus()
                page.keyboard.press("Enter")
            assert page.locator("#chart-detail").is_hidden()
    finally:
        page.close()


def _detail_pairs_by_label(page: Any) -> dict[str, str]:
    """Read the persistent disclosure's term/description pairs."""
    return page.evaluate(
        """() => {
            const body = document.querySelector('#chart-detail-body');
            const pairs = {};
            const terms = [...body.querySelectorAll('dt')];
            for (const term of terms) {
                const description = term.nextElementSibling;
                pairs[term.textContent || ''] = description ? (description.textContent || '') : '';
            }
            return pairs;
        }"""
    )


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_composite_contributors_expose_every_field_and_the_source_link_activates(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    loopback_guard: Any,
    chart_tokens_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Finding 4: every contributor's fields, then a real stubbed source visit."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile, scheme=scheme)
    touch = profile != "desktop-chromium"
    expected = {
        1: {
            "Product ID": "PR_T1",
            "Trade name": R3_TOKENS_TRADE,
            "Indication": "Cancer and neoplasms",
            "Indication description": "Solid tumour cohort",
            "Route": "Subcutaneous",
            "Trial": "CT7001",
            "Arm": "A1",
            "Arm description": R3_TOKENS_ARM,
            "ADA target": "Anti-Testmab Antibodies",
            "Partition": "Therapeutic exposed",
            "Selected timepoint": R3_TOKENS_TIMEPOINT,
            "Patient population": R3_TOKENS_POPULATION,
            "Dose": R3_TOKENS_DOSE,
            "Schedule": R3_TOKENS_SCHEDULE,
            "Co-administered drugs": R3_TOKENS_COMEDICATION,
            "ADA assay used": R3_TOKENS_ASSAY,
            "Assay sensitivity or calculation": "0.5 ng/mL",
            "ADA x / n": "12 / 90",
            "ADA frequency at a timepoint": "13.33%",
            "Wilson 95%": _wilson_text(12, 90),
            "Assay reporting": "reported",
            "NAb reporting": "reported",
            "NAb x / n": "6 / 40",
            "NAb source percentage": "15.00%",
            "NAb detection": R3_TOKENS_DETECTION,
            "ADA titer reporting": "reported",
            "ADA titer denominator": "12",
            "ADA titer average": "<10",
            "NAb titer reporting": "reported",
            "NAb titer denominator": "8",
            "NAb titer average": "20",
            "Hypersensitivity reporting": "reported",
            "Hypersensitivity source percentage": "3.00%",
            "PK impact classification": "Inconclusive",
            "PK impact source text": R3_TOKENS_PK,
            "Efficacy impact classification": "Inconclusive",
            "Efficacy impact source text": R3_TOKENS_EFFICACY,
            "Source": "Clinicaltrials.gov",
        },
        2: {
            "Product ID": "PR_T1",
            "Trade name": R3_TOKENS_TRADE,
            "Indication": "Cancer and neoplasms",
            "Route": "Subcutaneous",
            "Trial": "CT7002",
            "Arm": "A2",
            "Partition": "Therapeutic exposed",
            "Selected timepoint": "Week 24",
            "Patient population": R3_TOKENS_POPULATION,
            "Dose": "80 mg",
            "Schedule": "Every 4 weeks",
            "ADA assay used": "ELISA",
            "ADA x / n": "4 / 50",
            "ADA frequency at a timepoint": "8.00%",
            "Wilson 95%": _wilson_text(4, 50),
            "NAb reporting": "reported",
            "NAb x / n": "2 / 20",
            "NAb source percentage": "10.00%",
            "NAb detection": "Neutralising positive",
            "ADA titer denominator": "5",
            "ADA titer average": "20",
            "Source": "Clinicaltrials.gov",
        },
    }
    try:
        page.goto(f"{live_server}/therapeutics/tokensmab", wait_until="load")
        _wait_enhanced(page)
        item = page.locator(
            "#chart-selectors li:has([data-focus-selector]"
            '[data-focus-value="Cancer and neoplasms"])'
        )
        assert item.count() == 1
        assert sorted(
            int(button.get_attribute("data-chart-details"))
            for button in item.locator("[data-chart-details]").all()
        ) == [1, 2]
        for ref, fields in expected.items():
            button = item.locator(f'[data-chart-details="{ref}"]').first
            if touch:
                button.tap()
            else:
                button.focus()
                page.keyboard.press("Enter")
            pairs = _detail_pairs_by_label(page)
            for label, value in fields.items():
                assert label in pairs, (ref, label, pairs)
                assert pairs[label] == value, (ref, label, pairs[label], value)
            if touch:
                page.locator("#chart-detail-close").tap()
            else:
                page.locator("#chart-detail-close").focus()
                page.keyboard.press("Enter")

        # Activate the actual source link after pointer movement. The stubbed
        # destination is fulfilled locally, so no request leaves the browser.
        assert loopback_guard.blocked == []
        requests: list[str] = []

        def stub_source(route: Any) -> None:
            requests.append(route.request.url)
            route.fulfill(
                status=200,
                content_type="text/html; charset=utf-8",
                body='<!doctype html><h1 id="stub-destination">STUB SOURCE</h1>',
            )

        page.route("https://clinicaltrials.gov/**", stub_source)
        button = item.locator('[data-chart-details="1"]').first
        if touch:
            button.tap()
        else:
            button.focus()
            page.keyboard.press("Enter")
        source = page.locator("#chart-detail-source")
        assert source.is_visible()
        assert source.get_attribute("href") == R3_SOURCE_HREF_1
        page.mouse.move(4, 4)
        assert source.get_attribute("href") == R3_SOURCE_HREF_1
        # Merely rendering the link performs no outbound request.
        assert requests == [] and loopback_guard.blocked == []
        source.focus()
        with page.expect_navigation(wait_until="load", timeout=8000):
            page.keyboard.press("Enter")
        assert page.url == R3_SOURCE_HREF_1, page.url
        assert page.locator("#stub-destination").inner_text() == "STUB SOURCE"
        assert requests == [R3_SOURCE_HREF_1], requests
        assert loopback_guard.blocked == [], loopback_guard.blocked
    finally:
        page.close()


# ---------------------------------------------------------------------------
# Slice 6c rework (comment 290). The oracle is this module's own raw source
# input projected by the real producer; never the payload or the rendered node
# under test.
# ---------------------------------------------------------------------------

LONG_PROSE_INDICATION = (
    "Adults with histologically confirmed advanced or metastatic solid tumours who had "
    "progressed during or after at least one prior systemic therapy and were enrolled in "
    "the open-label extension phase of the programme at participating sites"
)
LONG_PROSE_POPULATION = (
    "Adults aged 18 years or older with measurable disease per RECIST version 1.1 and an "
    "Eastern Cooperative Oncology Group performance status of zero or one who had received "
    "no more than two prior lines of therapy for advanced disease"
)
LONG_PROSE_DOSE = (
    "A fixed dose of 400 mg administered as an intravenous infusion over approximately 60 "
    "minutes on day one of every treatment cycle, with premedication according to local "
    "institutional practice and no dose reduction permitted below 200 mg"
)
LONG_PROSE_SCHEDULE = (
    "Every three weeks for the first four cycles followed by every four weeks until "
    "documented disease progression, unacceptable toxicity, withdrawal of consent or the "
    "end of the study, whichever occurred first"
)
LONG_PROSE_COMEDICATION = (
    "Concomitant corticosteroids up to 10 mg prednisone equivalent per day, methotrexate, "
    "and supportive care including antiemetics and granulocyte colony stimulating factor "
    "were permitted and recorded in the case report form"
)
LONG_PROSE_ASSAY = (
    "A validated electrochemiluminescent bridging immunoassay was used to screen and confirm "
    "anti-drug antibodies, with acid dissociation for drug tolerance and a tiered confirmatory "
    "and titre strategy at a central laboratory"
)
LONG_PROSE_SENSITIVITY = (
    "The assay sensitivity was 1.2 ng/mL in the presence of 500 ng/mL of drug and the "
    "drug tolerance was confirmed at 100 micrograms per millilitre across three independent "
    "validation runs at the central laboratory"
)
LONG_PROSE_DETECTION = (
    "Yes, neutralising antibodies were detected in the confirmatory assay and reported "
    "against the validated cut point for the tiered neutralisation method used at the "
    "central laboratory throughout the study"
)
LONG_PROSE_PK = (
    "Antibodies were associated with an increased clearance of the therapeutic protein and a "
    "reduction in the observed trough concentration relative to antibody negative participants "
    "during the maintenance phase of treatment"
)
LONG_PROSE_EFFICACY = (
    "No consistent effect on progression free survival or overall response rate was observed "
    "among antibody positive participants when compared with antibody negative participants in "
    "the same treatment arm"
)
LONG_PROSE_EXTRA = {
    "Disease Indication Description": LONG_PROSE_INDICATION,
    "Patient Population": LONG_PROSE_POPULATION,
    "Dosing Description": LONG_PROSE_DOSE,
    "Therapeutic Dosing Schedule Description": LONG_PROSE_SCHEDULE,
    "Co-administered drugs": LONG_PROSE_COMEDICATION,
    "ADA detection assay used": LONG_PROSE_ASSAY,
    "ADA assay sensitivity or calculation": LONG_PROSE_SENSITIVITY,
    "nADAs detected": LONG_PROSE_DETECTION,
    "ADA interpreted to impact PK": LONG_PROSE_PK,
    "ADA interpreted to impact Efficacy": LONG_PROSE_EFFICACY,
    "Frequency of patients with hypersensitivity or injection site reactions": "3.0",
    "Number of patients analyzed for nADA": "40",
    "Number of patients with nADAs": "6",
    "Frequency nADA+ patients reported": "15.0",
    "Number of patients analyzed for ADA titers": "12",
    "Average ADA titers": "<10",
    "Number of patients analyzed for nADAs titers": "8",
    "Average nADA's titers": "20",
}


def chart_long_prose_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Two ordinary cohorts whose full clinical context is taller than a phone."""
    clinical = [
        _raw_clinical_row(
            1,
            "Prosemba",
            "PR_L1",
            trial="CT7401",
            arm="A1",
            x=12,
            n=90,
            start="2021-03-01",
            extra={
                **LONG_PROSE_EXTRA,
                "Trial External Source": "Clinicaltrials.gov",
                "External Source Identifier": "NCT00000901",
            },
        ),
        _raw_clinical_row(
            2,
            "Prosemba",
            "PR_L1",
            trial="CT7402",
            arm="A2",
            x=4,
            n=50,
            start="2019-06-01",
            extra={
                **LONG_PROSE_EXTRA,
                "Disease Indication Category": "Infections and infestations",
                "Trial External Source": "Clinicaltrials.gov",
                "External Source Identifier": "NCT00000902",
            },
        ),
    ]
    snapshot = _raw_producer_snapshot(tmp_path, clinical, [_raw_therapeutic_row("PR_L1")])
    return _serve_raw_ac8(monkeypatch, snapshot)


@pytest.fixture
def chart_long_prose_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Serve the long clinical prose rows through the real routes."""
    return chart_long_prose_source(tmp_path, monkeypatch)


def chart_arm_split_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """One cohort with a distinct arm id/description and one without a description."""
    clinical = [
        _raw_clinical_row(
            1,
            "Armsplitta",
            "PR_M1",
            trial="CT7301",
            arm="A1",
            x=10,
            n=50,
            start="2021-01-01",
            extra={
                "Trial Arm Description": "Cohort one (biologic-naive arm)",
                "Trial Arm Timepoint Description": "Day 28",
                "Trial External Source": "Clinicaltrials.gov",
                "External Source Identifier": "NCT00000731",
            },
        ),
        _raw_clinical_row(
            2,
            "Armsplitta",
            "PR_M1",
            trial="CT7302",
            arm="A2",
            x=5,
            n=40,
            start="2020-01-01",
            extra={
                "Disease Indication Category": "Infections and infestations",
                "Trial Arm Timepoint Description": "Week 12",
                "Trial External Source": "Clinicaltrials.gov",
                "External Source Identifier": "NCT00000732",
            },
        ),
    ]
    snapshot = _raw_producer_snapshot(tmp_path, clinical, [_raw_therapeutic_row("PR_M1")])
    return _serve_raw_ac8(monkeypatch, snapshot)


@pytest.fixture
def chart_arm_split_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Serve the arm id/description rows through the real routes."""
    return chart_arm_split_source(tmp_path, monkeypatch)


DENSE_COHORTS = 40


def _dense_counts(index: int) -> tuple[int, int]:
    return (index % 10) + 1, 50 + index


def chart_dense_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Forty exposed cohorts in one indication, ordered by trial start date."""
    clinical = []
    for index in range(1, DENSE_COHORTS + 1):
        x, n = _dense_counts(index)
        clinical.append(
            _raw_clinical_row(
                index,
                "Densemba",
                "PR_D1",
                trial=f"CT8{index:03d}",
                arm="A1",
                x=x,
                n=n,
                start=f"{1999 + index}-01-01",
                extra={
                    "Trial Arm Timepoint Description": "Day 28",
                    "Trial External Source": "Clinicaltrials.gov",
                    "External Source Identifier": f"NCT9{index:07d}",
                },
            )
        )
    snapshot = _raw_producer_snapshot(tmp_path, clinical, [_raw_therapeutic_row("PR_D1")])
    return _serve_raw_ac8(monkeypatch, snapshot)


@pytest.fixture
def chart_dense_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Serve the forty-cohort dense source rows through the real routes."""
    return chart_dense_source(tmp_path, monkeypatch)


def chart_composite_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """One fully reported and one mostly missing composite contributor."""
    clinical = [
        _raw_clinical_row(
            1,
            "Composita",
            "PR_C1",
            trial="CT7201",
            arm="A1",
            x=12,
            n=90,
            start="2021-02-03",
            extra={
                "Trial Arm Description": "Cohort one (biologic-naive arm)",
                "Trial Arm Timepoint Description": "Day 28 (± 2 days)",
                "Disease Indication Description": "Solid tumour cohort",
                "Patient Population": "Adults with solid tumours",
                "Dosing Description": "40 mg weekly",
                "Therapeutic Dosing Schedule Description": "Every 2 weeks",
                "Co-administered drugs": "Methotrexate",
                "ADA detection assay used": "ELISA screen",
                "ADA assay sensitivity or calculation": "0.5 ng/mL",
                "Frequency of ADA+ patients": "15.0",
                "Number of patients analyzed for nADA": "40",
                "Number of patients with nADAs": "6",
                "Frequency nADA+ patients reported": "15.0",
                "nADAs detected": "Yes",
                "Number of patients analyzed for ADA titers": "12",
                "Average ADA titers": "<10",
                "Number of patients analyzed for nADAs titers": "8",
                "Average nADA's titers": "20",
                "Frequency of patients with hypersensitivity or injection site reactions": "3.0",
                "ADA interpreted to impact PK": "Yes",
                "ADA interpreted to impact Efficacy": "No",
                "Trial External Source": "Clinicaltrials.gov",
                "External Source Identifier": "NCT00000601",
            },
        ),
        _raw_clinical_row(
            2,
            "Composita",
            "PR_C1",
            trial="CT7202",
            arm="A2",
            x=4,
            n=50,
            start="2019-05-06",
            extra={
                "Trial Arm Timepoint Description": "Week 24",
                "Frequency of ADA+ patients": "4.0",
                "Trial External Source": "Clinicaltrials.gov",
                "External Source Identifier": "NCT00000602",
            },
        ),
        _raw_clinical_row(
            3,
            "Composita",
            "PR_C1",
            trial="CT7203",
            arm="A3",
            x=2,
            n=20,
            start="2022-07-08",
            extra={
                "Disease Indication Category": "Infections and infestations",
                "Trial Arm Timepoint Description": "Week 8",
                "Trial External Source": "Clinicaltrials.gov",
                "External Source Identifier": "NCT00000603",
            },
        ),
    ]
    snapshot = _raw_producer_snapshot(tmp_path, clinical, [_raw_therapeutic_row("PR_C1")])
    return _serve_raw_ac8(monkeypatch, snapshot)


@pytest.fixture
def chart_composite_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Serve the composite contributor rows through the real routes."""
    return chart_composite_source(tmp_path, monkeypatch)


def _profile_page_at(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    profile: str,
    scheme: str,
    viewport: dict[str, int],
) -> Any:
    """Open one named engine at an exact CSS viewport for the chart scenarios."""
    engine = request.getfixturevalue("webkit_browser") if profile == "iphone-webkit" else browser
    return page_for(engine, open_page, scheme, viewport=viewport)


def _preview_geometry(page: Any, selector: str) -> dict[str, Any]:
    """Measure the painted preview surface and its scroll range."""
    return page.evaluate(
        """(selector) => {
            const chart = document.querySelector(selector);
            const content = chart ? chart.querySelector('.chart-preview') : null;
            // The scroll range lives on the ECharts tooltip container that holds
            // the preview block, not on the content block itself.
            const tooltip = content ? content.parentElement : null;
            if (!tooltip) return { error: 'no .chart-preview',
                viewport: { w: innerWidth, h: innerHeight } };
            const rect = tooltip.getBoundingClientRect();
            return {
                viewport: { w: innerWidth, h: innerHeight },
                left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom,
                width: rect.width, height: rect.height,
                clientHeight: tooltip.clientHeight,
                scrollHeight: tooltip.scrollHeight,
                scrollTop: tooltip.scrollTop,
                display: getComputedStyle(tooltip).display,
                visibility: getComputedStyle(tooltip).visibility,
                opacity: getComputedStyle(tooltip).opacity,
            };
        }""",
        selector,
    )


def _preview_line_rect(page: Any, selector: str, label: str) -> dict[str, Any] | None:
    """The painted rectangle and text of one labeled preview line."""
    return page.evaluate(
        """([selector, label]) => {
            const tooltip = document.querySelector(selector + ' .chart-preview');
            if (!tooltip) return null;
            const line = [...tooltip.querySelectorAll('[data-preview-label]')]
                .find((node) => node.getAttribute('data-preview-label') === label);
            if (!line) return null;
            const rect = line.getBoundingClientRect();
            return {
                text: line.textContent || '',
                visible: !!(rect.width && rect.height),
                left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom,
            };
        }""",
        [selector, label],
    )


def _scroll_preview_until_painted(page: Any, selector: str, label: str) -> dict[str, Any]:
    """Enter the painted preview and wheel until `label` lies inside the viewport."""
    geometry = _preview_geometry(page, selector)
    assert "error" not in geometry, geometry
    # Enter the tooltip the way a reader would: move the pointer onto it. ECharts
    # `enterable` keeps it open while the pointer is over its own surface.
    page.mouse.move(geometry["left"] + min(24, geometry["width"] / 2), geometry["top"] + 12)
    for _ in range(40):
        line = _preview_line_rect(page, selector, label)
        assert line is not None, f"{selector}: no preview line {label!r}"
        viewport = _preview_geometry(page, selector)["viewport"]
        if line["visible"] and line["top"] >= 0 and line["bottom"] <= viewport["h"]:
            return line
        page.mouse.wheel(0, 200)
    raise AssertionError(f"{selector}: wheel never painted {label!r} inside the viewport")


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_over_height_preview_is_reachable_from_both_charts(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    chart_long_prose_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Comment 290(a): ordinary long prose at 390x844 keeps its lower facts reachable."""
    page = _profile_page_at(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        {"width": 390, "height": 844},
    )
    try:
        page.goto(f"{live_server}/therapeutics/prosemba", wait_until="load")
        _wait_enhanced(page)
        height = page.evaluate("() => innerHeight")
        assert height == 844

        for selector, index in (("#chart-e3", 1), ("#chart-e5", 1)):
            page.goto(f"{live_server}/therapeutics/prosemba", wait_until="load")
            _wait_enhanced(page)
            marks = _tag_chart_marks(page, selector)
            assert marks == 2, (selector, marks)
            _hover_chart_mark(page, selector, index, "12 / 90")
            geometry = _preview_geometry(page, selector)
            assert "error" not in geometry, geometry
            # The preview is taller than its own capped surface, which is the
            # counterexample: without a scroll range the lower facts would be
            # painted past the bottom of the window and be unreadable.
            assert geometry["scrollHeight"] > geometry["clientHeight"] + 4, geometry
            assert geometry["bottom"] <= geometry["viewport"]["h"] + 0.5, geometry

            pk = _scroll_preview_until_painted(page, selector, "PK impact classification")
            assert "Inconclusive" in pk["text"], pk
            source = _scroll_preview_until_painted(page, selector, "Source link")
            assert "https://clinicaltrials.gov/study/NCT00000901" in source["text"], source
            # Scrolling the preview left the surface itself asserted in place.
            assert _preview_geometry(page, selector)["display"] != "none"
    finally:
        page.close()


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_over_height_committed_preview_scrolls_on_both_charts(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    chart_tokens_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Comment 290(a): the committed token fixture at 390x600 stays reachable."""
    page = _profile_page_at(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        {"width": 390, "height": 600},
    )
    try:
        page.goto(f"{live_server}/therapeutics/tokensmab", wait_until="load")
        _wait_enhanced(page)
        assert page.evaluate("() => innerHeight") == 600

        for selector, index, href in (
            ("#chart-e3", 2, R3_SOURCE_HREF_1),
            ("#chart-e5", 1, R3_SOURCE_HREF_1),
        ):
            page.goto(f"{live_server}/therapeutics/tokensmab", wait_until="load")
            _wait_enhanced(page)
            assert _tag_chart_marks(page, selector) == 3
            _hover_chart_mark(page, selector, index, "12 / 90")
            geometry = _preview_geometry(page, selector)
            assert "error" not in geometry, geometry
            assert geometry["scrollHeight"] > geometry["clientHeight"] + 4, geometry
            assert geometry["bottom"] <= geometry["viewport"]["h"] + 0.5, geometry
            pk = _scroll_preview_until_painted(page, selector, "PK impact source text")
            assert R3_TOKENS_PK in pk["text"], pk
            source = _scroll_preview_until_painted(page, selector, "Source link")
            assert href in source["text"], source
    finally:
        page.close()


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_preview_and_detail_keep_the_source_arm_id_and_description(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    chart_arm_split_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Comment 290(b): the arm ID and the distinct arm description stay separate."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile, scheme=scheme)
    touch = profile != "desktop-chromium"
    try:
        page.goto(f"{live_server}/therapeutics/armsplitta", wait_until="load")
        _wait_enhanced(page)
        assert _tag_chart_marks(page, "#chart-e3") == 2
        # The accessible table keeps the same two values.
        table = page.locator("#panel-e2").inner_text()
        assert "CT7301 / A1 /" in table, table
        # The native source-context list keeps the description beside that id.
        assert "Cohort one (biologic-naive arm)" in (page.locator("#panel-e2").text_content() or "")

        expected = {
            0: ("A2", "Not reported"),
            1: ("A1", "Cohort one (biologic-naive arm)"),
        }
        for index, (arm, description) in expected.items():
            page.goto(f"{live_server}/therapeutics/armsplitta", wait_until="load")
            _wait_enhanced(page)
            assert _tag_chart_marks(page, "#chart-e3") == 2
            _hover_chart_mark(page, "#chart-e3", index, arm)
            preview = page.locator("#chart-e3 .chart-preview").inner_text()
            assert f"Arm: {arm}" in preview, (index, preview)
            assert f"Arm description: {description}" in preview, (index, preview)
            # Reading the id must not be satisfied by the description alone.
            if description != "Not reported":
                assert f"Arm: {description}" not in preview, preview

        for index, (arm, description) in expected.items():
            button = page.locator(
                "#chart-selectors button[data-chart-details]",
                has_text=f"Details bar {index + 1}",
            ).first
            if touch:
                button.tap()
            else:
                button.focus()
                page.keyboard.press("Enter")
            assert page.locator("#chart-detail").is_visible()
            pairs = page.evaluate(
                """() => {
                    const list = document.querySelector('#chart-detail-body');
                    const terms = [...list.querySelectorAll('dt')].map((n) => n.textContent || '');
                    const values = [...list.querySelectorAll('dd')].map((n) => n.textContent || '');
                    return Object.fromEntries(terms.map((term, index) => [term, values[index]]));
                }"""
            )
            assert pairs.get("Arm") == arm, (index, pairs)
            assert pairs.get("Arm description") == description, (index, pairs)
            closer = page.locator("#chart-detail-close")
            if touch:
                closer.tap()
            else:
                closer.focus()
                page.keyboard.press("Enter")
            assert page.locator("#chart-detail").is_hidden()
    finally:
        page.close()


def _point_label_geometry(page: Any, selector: str) -> list[dict[str, Any]]:
    """Every painted point label with its center and owning chart rectangle."""
    return page.evaluate(
        """(selector) => {
            const chart = document.querySelector(selector);
            const chartBox = chart.getBoundingClientRect();
            return [...chart.querySelectorAll('.chart-point-label')].map((node) => {
                const box = node.getBoundingClientRect();
                return {
                    text: node.textContent || '',
                    centerX: box.x + box.width / 2,
                    centerY: box.y + box.height / 2,
                    width: box.width, height: box.height,
                    left: box.left, top: box.top, right: box.right, bottom: box.bottom,
                    insideChart: box.left >= chartBox.left - 0.5
                        && box.right <= chartBox.right + 0.5
                        && box.top >= chartBox.top - 0.5
                        && box.bottom <= chartBox.bottom + 0.5,
                    insideViewport: box.left >= 0 && box.right <= innerWidth
                        && box.top >= 0 && box.bottom <= innerHeight,
                    display: getComputedStyle(node).display,
                    visibility: getComputedStyle(node).visibility,
                };
            });
        }""",
        selector,
    )


def _marker_centers(page: Any, selector: str) -> list[tuple[float, float, float, float]]:
    """The plotted SVG marks with their center and size."""
    return page.evaluate(
        """(selector) => [...document.querySelectorAll(selector + ' svg path')]
            .map((element) => element.getBoundingClientRect())
            .filter((box) => box.width > 2 && box.height > 2
                && box.width < 800 && box.height < 120)
            .map((box) => [box.x + box.width / 2, box.y + box.height / 2,
                box.width, box.height])""",
        selector,
    )


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_every_e5_mark_maps_to_a_named_detail_without_hover(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    chart_tokens_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Comment 290(c): the sparse E5 scatter marks are visibly and accessibly named."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile, scheme=scheme)
    touch = profile != "desktop-chromium"
    try:
        page.goto(f"{live_server}/therapeutics/tokensmab", wait_until="load")
        _wait_enhanced(page)
        assert _tag_chart_marks(page, "#chart-e5") == 3
        page.locator("#chart-e5").scroll_into_view_if_needed()

        labels = _point_label_geometry(page, "#chart-e5")
        assert [item["text"] for item in labels] == ["1", "2", "3"], labels
        for item in labels:
            assert item["width"] > 0 and item["height"] > 0, item
            assert item["display"] != "none" and item["visibility"] != "hidden", item
            assert item["insideChart"] and item["insideViewport"], item

        # Every painted mark has a visible ordinal at its own coordinates.
        markers = _marker_centers(page, "#chart-e5")
        assert len(markers) == 3, markers
        for item in labels:
            distances = [
                ((item["centerX"] - x) ** 2 + (item["centerY"] - y) ** 2) ** 0.5
                for x, y, _, _ in markers
            ]
            assert min(distances) <= 22, (item, markers)

        expected = {
            # E5 keeps the producer's chronological cohort order inside each
            # indication category, not source-reference order.
            1: ("CT7002", "4 / 50", 2),
            2: ("CT7001", "12 / 90", 1),
            3: ("CT7003", "7 / 100", 3),
        }
        aria = page.locator("#chart-e5").get_attribute("aria-label") or ""
        controls = page.evaluate(
            """() => [...document.querySelectorAll('#chart-selectors button[data-chart-details]')]
                .map((button) => ({text: button.textContent || '',
                    ref: button.getAttribute('data-chart-details')}))
                .filter((item) => item.text.startsWith('Details point '))"""
        )
        assert len(controls) == 3, controls
        for point, (trial, counts, ref) in expected.items():
            assert f"Point {point}:" in aria, aria
            assert trial in aria and counts in aria, aria
            matches = [
                item for item in controls if item["text"].startswith(f"Details point {point}:")
            ]
            assert len(matches) == 1, (point, controls)
            assert matches[0]["text"].find(trial) >= 0 and counts in matches[0]["text"], matches
            assert int(matches[0]["ref"]) == ref, matches

        # The hovered mark, its painted ordinal and its control must agree.
        mark_index = _hover_chart_mark_with(page, "#chart-e5", 3, "CT7002")
        preview = page.locator("#chart-e5 .chart-preview").inner_text()
        assert "12 / 90" not in preview and "4 / 50" in preview, preview
        center = page.evaluate(
            """(index) => {
                const box = document.querySelector(
                    '#chart-e5 [data-parity-mark="' + index + '"]').getBoundingClientRect();
                return [box.x + box.width / 2, box.y + box.height / 2];
            }""",
            mark_index,
        )
        label = min(
            labels,
            key=lambda item: (
                (item["centerX"] - center[0]) ** 2 + (item["centerY"] - center[1]) ** 2
            ),
        )
        assert label["text"] == "1", (mark_index, center, label, markers)

        button = page.locator(
            "#chart-selectors button[data-chart-details]",
            has_text="Details point 1:",
        ).first
        box = button.bounding_box()
        assert box is not None and box["width"] >= 44 and box["height"] >= 44
        if touch:
            button.tap()
        else:
            button.focus()
            page.keyboard.press("Enter")
        assert page.locator("#chart-detail").is_visible()
        body = page.locator("#chart-detail-body").inner_text()
        assert "CT7002" in body and "4 / 50" in body, body
        closer = page.locator("#chart-detail-close")
        if touch:
            closer.tap()
        else:
            closer.focus()
            page.keyboard.press("Enter")
        assert page.locator("#chart-detail").is_hidden()
    finally:
        page.close()


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_dense_e3_ordinals_and_controls_stay_unambiguous(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    chart_dense_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Comment 290(c): forty bars at 390x844 keep distinct ordinals and controls."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile, scheme=scheme)
    touch = profile != "desktop-chromium"
    try:
        page.goto(f"{live_server}/therapeutics/densemba", wait_until="load")
        _wait_enhanced(page)
        assert _tag_chart_marks(page, "#chart-e3") == DENSE_COHORTS
        page.locator("#chart-e3").scroll_into_view_if_needed()

        ordinals = page.evaluate(
            """() => [...document.querySelectorAll('#chart-e3 .chart-bar-ordinal')]
                .map((node) => node.textContent)"""
        )
        assert ordinals == [str(index) for index in range(1, DENSE_COHORTS + 1)], ordinals
        geometry = page.evaluate(
            """() => {
                const chart = document.querySelector('#chart-e3').getBoundingClientRect();
                return [...document.querySelectorAll('#chart-e3 .chart-bar-ordinal')]
                    .map((node) => {
                        const box = node.getBoundingClientRect();
                        return {
                            text: node.textContent,
                            left: box.left, right: box.right, top: box.top, bottom: box.bottom,
                            width: box.width, height: box.height,
                            insideChart: box.left >= chart.left - 0.5
                                && box.right <= chart.right + 0.5
                                && box.top >= chart.top - 0.5
                                && box.bottom <= chart.bottom + 0.5,
                            insideViewport: box.left >= 0 && box.right <= innerWidth
                                && box.top >= 0 && box.bottom <= innerHeight,
                            display: getComputedStyle(node).display,
                            visibility: getComputedStyle(node).visibility,
                        };
                    });
            }"""
        )
        for index, item in enumerate(geometry):
            assert item["width"] > 0 and item["height"] > 0, item
            assert item["display"] != "none" and item["visibility"] != "hidden", item
            assert item["insideChart"] and item["insideViewport"], item
            # The ordinal sits over its own bar, in the visual bar order.
            bar = page.evaluate(
                """(index) => {
                    const box = document.querySelector(
                        '#chart-e3 [data-parity-mark="' + index + '"]').getBoundingClientRect();
                    return { left: box.left, right: box.right };
                }""",
                index,
            )
            centre = (item["left"] + item["right"]) / 2
            assert bar["left"] - 6 <= centre <= bar["right"] + 6, (index, item, bar)
            for other in geometry[index + 1 :]:
                overlaps = (
                    item["left"] < other["right"] - 0.5
                    and other["left"] < item["right"] - 0.5
                    and item["top"] < other["bottom"] - 0.5
                    and other["top"] < item["bottom"] - 0.5
                )
                assert not overlaps, (item, other)

        labels = page.evaluate(
            """() => [...document.querySelectorAll('#chart-selectors button[data-chart-details]')]
                .map((button) => button.textContent || '')
                .filter((text) => text.startsWith('Details bar '))"""
        )
        assert len(labels) == DENSE_COHORTS, labels
        for index in range(DENSE_COHORTS):
            x, n = _dense_counts(index + 1)
            assert labels[index].startswith(f"Details bar {index + 1}"), labels[index]
            assert f"CT8{index + 1:03d}" in labels[index], labels[index]
            assert f"{x} / {n}" in labels[index], labels[index]

        for bar in (11, DENSE_COHORTS):
            x, n = _dense_counts(bar)
            button = page.locator(
                "#chart-selectors button[data-chart-details]",
                has_text=f"Details bar {bar}:",
            ).first
            if touch:
                button.tap()
            else:
                button.focus()
                page.keyboard.press("Enter")
            assert page.locator("#chart-detail").is_visible()
            body = page.locator("#chart-detail-body").inner_text()
            assert f"CT8{bar:03d}" in body and f"{x} / {n}" in body, (bar, body)
            closer = page.locator("#chart-detail-close")
            if touch:
                closer.tap()
            else:
                closer.focus()
                page.keyboard.press("Enter")
            assert page.locator("#chart-detail").is_hidden()
    finally:
        page.close()


def _composite_expected() -> dict[int, dict[str, str]]:
    """The exact contributor facts this module wrote into the raw source rows."""
    return {
        1: {
            "Product ID": "PR_C1",
            "Trade name": "Composita brand",
            "Indication": "Cancer and neoplasms",
            "Indication description": "Solid tumour cohort",
            "Route": "Subcutaneous",
            "Source discrepancy": "Source 15.00%; difference 1.67 pp",
            "Trial": "CT7201",
            "Trial start date": "2021-02-03",
            "Arm": "A1",
            "Arm description": "Cohort one (biologic-naive arm)",
            "ADA target": "Anti-Testmab Antibodies",
            "Partition": "Therapeutic exposed",
            "Patient population": "Adults with solid tumours",
            "Dose": "40 mg weekly",
            "Schedule": "Every 2 weeks",
            "Co-administered drugs": "Methotrexate",
            "ADA assay used": "ELISA screen",
            "Assay sensitivity or calculation": "0.5 ng/mL",
            "Selected timepoint": "Day 28 (± 2 days)",
            "ADA x / n": "12 / 90",
            "ADA frequency at a timepoint": "13.33%",
            "Wilson 95%": _wilson_text(12, 90),
            "Assay reporting": "reported",
            "NAb reporting": "reported",
            "NAb x / n": "6 / 40",
            "NAb source percentage": "15.00%",
            "NAb detection": "Yes",
            "ADA titer reporting": "reported",
            "ADA titer denominator": "12",
            "ADA titer average": "<10",
            "NAb titer reporting": "reported",
            "NAb titer denominator": "8",
            "NAb titer average": "20",
            "Hypersensitivity reporting": "reported",
            "Hypersensitivity source percentage": "3.00%",
            "PK impact classification": "Documented",
            "PK impact source text": "Yes",
            "Efficacy impact classification": "Investigated without effect",
            "Efficacy impact source text": "No",
            "Source": "Clinicaltrials.gov",
            "Source identifier": "NCT00000601",
        },
        2: {
            "Product ID": "PR_C1",
            "Trade name": "Composita brand",
            "Indication": "Cancer and neoplasms",
            "Indication description": "Not reported",
            "Route": "Subcutaneous",
            "Source discrepancy": "Source 4.00%; difference 4.00 pp",
            "Trial": "CT7202",
            "Trial start date": "2019-05-06",
            "Arm": "A2",
            "Arm description": "Not reported",
            "ADA target": "Anti-Testmab Antibodies",
            "Partition": "Therapeutic exposed",
            "Patient population": "Not reported",
            "Dose": "Not reported",
            "Schedule": "Not reported",
            "Co-administered drugs": "Not reported",
            "ADA assay used": "Not reported",
            "Assay sensitivity or calculation": "Not reported",
            "Selected timepoint": "Week 24",
            "ADA x / n": "4 / 50",
            "ADA frequency at a timepoint": "8.00%",
            "Wilson 95%": _wilson_text(4, 50),
            "Assay reporting": "not_reported",
            "NAb reporting": "not_reported",
            "NAb x / n": "unavailable / unavailable",
            "NAb source percentage": "unavailable",
            "NAb detection": "Not reported",
            "ADA titer reporting": "not_reported",
            "ADA titer denominator": "unavailable",
            "ADA titer average": "Not reported",
            "NAb titer reporting": "not_reported",
            "NAb titer denominator": "unavailable",
            "NAb titer average": "Not reported",
            "Hypersensitivity reporting": "not_reported",
            "Hypersensitivity source percentage": "unavailable",
            "PK impact classification": "Not reported",
            "PK impact source text": "Not reported",
            "Efficacy impact classification": "Not reported",
            "Efficacy impact source text": "Not reported",
            "Source": "Clinicaltrials.gov",
            "Source identifier": "NCT00000602",
        },
    }


def _composite_pair_mismatches(actual: dict[str, str], expected: dict[str, str]) -> list[str]:
    """Every field whose rendered value differs from the fixture-derived value."""
    return [
        f"{label}: rendered {actual.get(label)!r} != expected {value!r}"
        for label, value in expected.items()
        if actual.get(label) != value
    ]


def test_composite_assertion_detects_each_independent_omission() -> None:
    """The field-by-field check fails for a missing or altered contributor value."""
    for ref, expected in _composite_expected().items():
        assert _composite_pair_mismatches(dict(expected), expected) == []
        for label in expected:
            omitted = dict(expected)
            del omitted[label]
            assert _composite_pair_mismatches(omitted, expected), (ref, label)
            altered = dict(expected)
            altered[label] = "not the source value"
            assert _composite_pair_mismatches(altered, expected), (ref, label)


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_each_composite_contributor_exposes_every_source_field(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    chart_composite_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Comment 290(d): both E5 contributors are checked field by field."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile, scheme=scheme)
    touch = profile != "desktop-chromium"
    try:
        page.goto(f"{live_server}/therapeutics/composita", wait_until="load")
        _wait_enhanced(page)
        assert _tag_chart_marks(page, "#chart-e5") == 3
        expected = _composite_expected()

        for ref, fields in ((2, expected[2]), (1, expected[1])):
            page.goto(f"{live_server}/therapeutics/composita", wait_until="load")
            _wait_enhanced(page)
            assert _tag_chart_marks(page, "#chart-e5") == 3
            _hover_chart_mark(page, "#chart-e5", 2 if ref == 1 else 1, fields["ADA x / n"])
            preview = page.locator("#chart-e5").inner_text()
            for label, value in fields.items():
                assert f"{label}: {value}" in preview, (ref, label, value, preview)

            button = page.locator(
                "#chart-selectors button[data-chart-details]",
                has_text=f"cohort {ref}:",
            ).first
            if touch:
                button.tap()
            else:
                button.focus()
                page.keyboard.press("Enter")
            assert page.locator("#chart-detail").is_visible()
            body = page.evaluate(
                """() => {
                    const list = document.querySelector('#chart-detail-body');
                    const terms = [...list.querySelectorAll('dt')].map((n) => n.textContent || '');
                    const values = [...list.querySelectorAll('dd')].map((n) => n.textContent || '');
                    return Object.fromEntries(terms.map((term, index) => [term, values[index]]));
                }"""
            )
            problems = _composite_pair_mismatches(body, fields)
            assert problems == [], problems

            source = page.locator("#chart-detail-source")
            assert source.is_visible()
            assert source.get_attribute("href") == (
                "https://clinicaltrials.gov/study/NCT00000601"
                if ref == 1
                else "https://clinicaltrials.gov/study/NCT00000602"
            )
            closer = page.locator("#chart-detail-close")
            if touch:
                closer.tap()
            else:
                closer.focus()
                page.keyboard.press("Enter")
            assert page.locator("#chart-detail").is_hidden()
    finally:
        page.close()


# ---------------------------------------------------------------------------
# Slice 6c rework (comment 292): coincident/nearby E5 marks and ordinary
# viewport changes. The oracle is this module's own raw source input projected
# by the real producer; never the payload or the painted node under test.
# ---------------------------------------------------------------------------

COINCIDENCE_TRIALS = ("CT0001", "CT0002", "CT0003", "CT0004")


def _coincidence_counts(point: int) -> tuple[int, int]:
    """The exact x/n of each plotted E5 observation, 1-based by ordinal."""
    return (6, 50) if point == 4 else (5, 50)


def _coincidence_category(point: int) -> str:
    return "Infections and infestations" if point == 4 else "Cancer and neoplasms"


def chart_coincidence_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Three cohorts at one exact E5 point and a fourth two points away.

    Four ordinary source rows: CT0001-CT0003 all report 5/50 in one indication
    category, so they plot at exactly the same coordinate; CT0004 reports 6/50
    in a second category, two percentage points away. At 390 CSS px the four
    points and their ordinal labels visually collide.
    """
    clinical = []
    for point, trial in enumerate(COINCIDENCE_TRIALS, start=1):
        x, n = _coincidence_counts(point)
        extra = {
            "Trial Arm Timepoint Description": f"Week {point * 4}",
            "Trial External Source": "Clinicaltrials.gov",
            "External Source Identifier": f"NCT{point:08d}",
        }
        if point == 4:
            extra["Disease Indication Category"] = _coincidence_category(point)
        clinical.append(
            _raw_clinical_row(
                point,
                "Coincidemab",
                "PR_K1",
                trial=trial,
                arm=f"A{point}",
                x=x,
                n=n,
                start=f"2020-0{point}-01",
                extra=extra,
            )
        )
    snapshot = _raw_producer_snapshot(tmp_path, clinical, [_raw_therapeutic_row("PR_K1")])
    return _serve_raw_ac8(monkeypatch, snapshot)


@pytest.fixture
def chart_coincidence_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """Serve the coincident and nearby cohort rows through the real routes."""
    return chart_coincidence_source(tmp_path, monkeypatch)


def _rects_overlap(first: dict[str, Any], second: dict[str, Any], gap: float = 0.5) -> bool:
    """True when two painted rectangles share any area."""
    return (
        first["left"] < second["right"] - gap
        and second["left"] < first["right"] - gap
        and first["top"] < second["bottom"] - gap
        and second["top"] < first["bottom"] - gap
    )


def _point_leader_geometry(page: Any, selector: str) -> list[dict[str, Any]]:
    """Every painted leader, with its chart-local endpoints in page coordinates."""
    return page.evaluate(
        """(selector) => {
            const chart = document.querySelector(selector);
            const chartBox = chart.getBoundingClientRect();
            return [...chart.querySelectorAll('.chart-point-leader')].map((node) => {
                const box = node.getBoundingClientRect();
                const [fromX, fromY] = (node.dataset.leaderFrom || '').split(',').map(Number);
                const [toX, toY] = (node.dataset.leaderTo || '').split(',').map(Number);
                return {
                    point: node.dataset.point || '',
                    fromPageX: chartBox.left + fromX,
                    fromPageY: chartBox.top + fromY,
                    toPageX: chartBox.left + toX,
                    toPageY: chartBox.top + toY,
                    width: box.width,
                    height: box.height,
                    display: getComputedStyle(node).display,
                    visibility: getComputedStyle(node).visibility,
                    opacity: Number(getComputedStyle(node).opacity),
                };
            });
        }""",
        selector,
    )


def _distance(first: tuple[float, float], second: tuple[float, float]) -> float:
    return ((first[0] - second[0]) ** 2 + (first[1] - second[1]) ** 2) ** 0.5


def _near_marker(
    target: tuple[float, float], markers: list[tuple[float, float, float, float]]
) -> float:
    return min(_distance(target, (x, y)) for x, y, _, _ in markers)


def _assert_point_labels_are_painted(page: Any, selector: str, count: int) -> None:
    """Every ordinal label is visible, inside its chart, and share-free."""
    labels = _point_label_geometry(page, selector)
    assert [item["text"] for item in labels] == [str(index) for index in range(1, count + 1)], (
        labels
    )
    for item in labels:
        assert item["width"] > 0 and item["height"] > 0, item
        assert item["display"] != "none" and item["visibility"] != "hidden", item
        assert item["insideChart"] and item["insideViewport"], item
    for index, item in enumerate(labels):
        for other in labels[index + 1 :]:
            assert not _rects_overlap(item, other), (item, other)


def _assert_point_leaders_match_markers(
    page: Any,
    selector: str,
    expected: dict[int, tuple[str, str, str]],
) -> list[dict[str, Any]]:
    """Every painted leader ends at its own mark and its control names that cohort."""
    leaders = _point_leader_geometry(page, selector)
    markers = _marker_centers(page, selector)
    assert sorted(item["point"] for item in leaders) == [str(i) for i in sorted(expected)], leaders
    for leader in leaders:
        assert leader["width"] > 0 and leader["height"] > 0, leader
        assert leader["display"] != "none" and leader["visibility"] != "hidden", leader
        assert leader["opacity"] > 0.2, leader
        reach = _near_marker((leader["toPageX"], leader["toPageY"]), markers)
        assert reach <= 1.5, (leader, markers)
    control_texts = page.evaluate(
        """() => [...document.querySelectorAll('#chart-selectors button[data-chart-details]')]
            .map((button) => ({
                text: button.textContent || '',
                ref: button.getAttribute('data-chart-details'),
            }))
            .filter((item) => item.text.startsWith('Details point '))"""
    )
    aria = page.locator(selector).get_attribute("aria-label") or ""
    for point, (trial, counts, category) in expected.items():
        matches = [
            item for item in control_texts if item["text"].startswith(f"Details point {point}:")
        ]
        assert len(matches) == 1, (point, control_texts)
        assert trial in matches[0]["text"] and counts in matches[0]["text"], matches[0]
        assert category in matches[0]["text"], matches[0]
        assert f"Point {point}:" in aria and trial in aria, aria
    return leaders


def _activate_chart_button(page: Any, text: str, touch: bool) -> None:
    buttons = page.locator("#chart-selectors button[data-chart-details]", has_text=text)
    assert buttons.count() == 1, text
    button = buttons.first
    if touch:
        button.tap()
    else:
        button.focus()
        page.keyboard.press("Enter")
    assert page.locator("#chart-detail").is_visible()


def _close_chart_detail(page: Any, touch: bool) -> None:
    closer = page.locator("#chart-detail-close")
    if touch:
        closer.tap()
    else:
        closer.focus()
        page.keyboard.press("Enter")
    assert page.locator("#chart-detail").is_hidden()


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_e5_coincident_and_nearby_points_keep_distinct_associations(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    chart_coincidence_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Comment 292(1): colliding E5 labels still map to the right detail controls."""
    page = _ac8_page(request, playwright_session, browser, open_page, profile, scheme=scheme)
    touch = profile != "desktop-chromium"
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        assert _tag_chart_marks(page, "#chart-e5") == len(COINCIDENCE_TRIALS)
        page.locator("#chart-e5").scroll_into_view_if_needed()

        # Three marks sit at one exact point and the fourth is a near neighbour,
        # so the four ordinal labels were painted on top of each other before the
        # fix. Readable mapping means no two painted labels share a rectangle.
        _assert_point_labels_are_painted(page, "#chart-e5", len(COINCIDENCE_TRIALS))
        markers = _marker_centers(page, "#chart-e5")
        assert len(markers) == len(COINCIDENCE_TRIALS), markers
        distinct: list[tuple[float, float]] = []
        for x, y, _width, _height in markers:
            if all(_distance((x, y), other) > 1 for other in distinct):
                distinct.append((x, y))
        assert len(distinct) == 2, distinct
        assert abs(distinct[0][0] - distinct[1][0]) <= 1.5, distinct
        assert 2 <= abs(distinct[0][1] - distinct[1][1]) <= 12, distinct

        expected = {
            point: (
                COINCIDENCE_TRIALS[point - 1],
                f"{_coincidence_counts(point)[0]} / {_coincidence_counts(point)[1]}",
                _coincidence_category(point),
            )
            for point in range(1, len(COINCIDENCE_TRIALS) + 1)
        }
        leaders = _assert_point_leaders_match_markers(page, "#chart-e5", expected)
        by_point = {int(item["point"]): item for item in leaders}
        # The three exact coincidences visibly point at the one shared mark; the
        # near neighbour has its own, distinct destination.
        assert (
            _distance(
                (by_point[1]["toPageX"], by_point[1]["toPageY"]),
                (by_point[2]["toPageX"], by_point[2]["toPageY"]),
            )
            <= 1
        )
        assert (
            _distance(
                (by_point[1]["toPageX"], by_point[1]["toPageY"]),
                (by_point[3]["toPageX"], by_point[3]["toPageY"]),
            )
            <= 1
        )
        assert (
            _distance(
                (by_point[1]["toPageX"], by_point[1]["toPageY"]),
                (by_point[4]["toPageX"], by_point[4]["toPageY"]),
            )
            >= 2
        )

        # Exact cohort identity through real keyboard/touch activation of the
        # named control, never through proximity to a painted mark.
        for point in sorted(expected):
            trial, counts, category = expected[point]
            _activate_chart_button(page, f"Details point {point}:", touch)
            pairs = _detail_pairs_by_label(page)
            assert pairs["Trial"] == trial, (point, pairs)
            assert pairs["ADA x / n"] == counts, (point, pairs)
            assert pairs["Indication"] == category, (point, pairs)
            _close_chart_detail(page, touch)
    finally:
        page.close()


def _resize_page(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    profile: str,
    scheme: str,
    viewport: dict[str, int],
) -> Any:
    """Open one named profile at an exact CSS viewport, keeping its device descriptor.

    The Pixel/Chromium and iPhone/WebKit contexts keep the descriptor's real user
    agent, scale factor and touch support; only the viewport is overridden, which
    is what an ordinary orientation change changes. This is a viewport-only run
    of the named device descriptor, not a physical-device smoke test.
    """
    if profile == "desktop-chromium":
        return page_for(browser, open_page, scheme, viewport=viewport)
    engine_name = "webkit" if profile == "iphone-webkit" else "chromium"
    engine = request.getfixturevalue("webkit_browser") if engine_name == "webkit" else browser
    options = phone_context(playwright_session, engine_name, scheme)
    options["viewport"] = viewport
    return open_page(engine, **options)


def _wait_for_chart_reflow(page: Any, selector: str, labels: str, count: int) -> None:
    """Wait until the chart and its painted mapping follow the new container."""
    page.wait_for_function(
        """([selector, labels, count]) => {
            const host = document.querySelector(selector);
            if (!host) return false;
            const box = host.getBoundingClientRect();
            const painted = [...host.querySelectorAll(labels)];
            if (painted.length !== count) return false;
            if (box.width <= 0 || box.right > innerWidth + 0.5) return false;
            if (host.scrollWidth > host.clientWidth + 1) return false;
            const svg = host.querySelector('svg');
            if (svg && Math.abs(svg.getBoundingClientRect().width - box.width) > 2) return false;
            return painted.every((node) => {
                const rect = node.getBoundingClientRect();
                return rect.width > 0
                    && rect.left >= box.left - 0.5 && rect.right <= box.right + 0.5
                    && rect.top >= box.top - 0.5 && rect.bottom <= box.bottom + 0.5;
            });
        }""",
        arg=[selector, labels, count],
        timeout=8000,
    )


def _e3_ordinal_geometry(page: Any) -> list[dict[str, Any]]:
    """Every painted E3 bar ordinal with its owning chart rectangle."""
    return page.evaluate(
        """() => {
            const chart = document.querySelector('#chart-e3');
            const chartBox = chart.getBoundingClientRect();
            return [...chart.querySelectorAll('.chart-bar-ordinal')].map((node) => {
                const box = node.getBoundingClientRect();
                return {
                    text: node.textContent || '',
                    left: box.left, top: box.top, right: box.right, bottom: box.bottom,
                    width: box.width, height: box.height,
                    insideChart: box.left >= chartBox.left - 0.5
                        && box.right <= chartBox.right + 0.5
                        && box.top >= chartBox.top - 0.5
                        && box.bottom <= chartBox.bottom + 0.5,
                    insideViewport: box.left >= 0 && box.right <= innerWidth
                        && box.top >= 0 && box.bottom <= innerHeight,
                    display: getComputedStyle(node).display,
                    visibility: getComputedStyle(node).visibility,
                };
            });
        }"""
    )


def _assert_e3_ordinals_painted(page: Any, count: int) -> None:
    ordinals = _e3_ordinal_geometry(page)
    assert [item["text"] for item in ordinals] == [str(index) for index in range(1, count + 1)], (
        ordinals
    )
    for index, item in enumerate(ordinals):
        assert item["width"] > 0 and item["height"] > 0, item
        assert item["display"] != "none" and item["visibility"] != "hidden", item
        assert item["insideChart"] and item["insideViewport"], item
        for other in ordinals[index + 1 :]:
            assert not _rects_overlap(item, other), (item, other)
        bar = page.evaluate(
            """(index) => {
                const box = document.querySelector(
                    '#chart-e3 [data-parity-mark="' + index + '"]').getBoundingClientRect();
                return { left: box.left, right: box.right };
            }""",
            index,
        )
        centre = (item["left"] + item["right"]) / 2
        assert bar["left"] - 6 <= centre <= bar["right"] + 6, (index, item, bar)


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_dense_e3_geometry_and_mappings_follow_a_real_resize(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    chart_dense_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Comment 292(2): the 40-cohort E3 reflows on a viewport change and back."""
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 844, "height": 390},
    )
    touch = profile != "desktop-chromium"
    try:
        page.goto(f"{live_server}/therapeutics/densemba", wait_until="load")
        _wait_enhanced(page)
        assert _tag_chart_marks(page, "#chart-e3") == DENSE_COHORTS
        page.locator("#chart-e3").scroll_into_view_if_needed()
        _assert_e3_ordinals_painted(page, DENSE_COHORTS)

        # A real focus selection and an open persistent disclosure must survive
        # the viewport change.
        selector = page.locator(
            "#chart-selectors button[data-focus-selector][data-focus-kind='trial']",
            has_text="Focus trial CT8001",
        ).first
        if touch:
            selector.tap()
        else:
            selector.focus()
            page.keyboard.press("Enter")
        status = page.locator("#linked-focus-status").inner_text()
        assert "Focus: trial = CT8001" in status, status
        assert selector.get_attribute("aria-pressed") == "true"
        _activate_chart_button(page, "Details bar 1:", touch)
        opened = page.locator("#chart-detail-body").inner_text()

        page.set_viewport_size({"width": 390, "height": 844})
        _wait_for_chart_reflow(page, "#chart-e3", ".chart-bar-ordinal", DENSE_COHORTS)
        assert_no_horizontal_scroll(layout(page), "resized dense E3 at 390 CSS px")
        page.locator("#chart-e3").scroll_into_view_if_needed()
        _assert_e3_ordinals_painted(page, DENSE_COHORTS)
        assert "Focus: trial = CT8001" in page.locator("#linked-focus-status").inner_text()
        assert selector.get_attribute("aria-pressed") == "true"
        assert page.locator("#chart-detail").is_visible()
        assert page.locator("#chart-detail-body").inner_text() == opened
        labels = page.evaluate(
            """() => [...document.querySelectorAll('#chart-selectors button[data-chart-details]')]
                .map((button) => button.textContent || '')
                .filter((text) => text.startsWith('Details bar '))"""
        )
        assert len(labels) == DENSE_COHORTS, labels
        for bar in (11, DENSE_COHORTS):
            x, n = _dense_counts(bar)
            assert labels[bar - 1].startswith(f"Details bar {bar}:"), labels[bar - 1]
            assert f"CT8{bar:03d}" in labels[bar - 1] and f"{x} / {n}" in labels[bar - 1], labels

        # Activation after the reflow still identifies the exact cohort.
        _close_chart_detail(page, touch)
        for bar in (11, DENSE_COHORTS):
            x, n = _dense_counts(bar)
            _activate_chart_button(page, f"Details bar {bar}:", touch)
            body = page.locator("#chart-detail-body").inner_text()
            assert f"CT8{bar:03d}" in body and f"{x} / {n}" in body, (bar, body)
            _close_chart_detail(page, touch)

        # Restoring the orientation restores the wide geometry too.
        page.set_viewport_size({"width": 844, "height": 390})
        _wait_for_chart_reflow(page, "#chart-e3", ".chart-bar-ordinal", DENSE_COHORTS)
        report = layout(page)
        assert report["document"] <= report["viewport"], report["offenders"]
        page.locator("#chart-e3").scroll_into_view_if_needed()
        _assert_e3_ordinals_painted(page, DENSE_COHORTS)
        wide = page.locator("#chart-e3").bounding_box()
        assert wide is not None and wide["width"] > 700, wide
        assert "Focus: trial = CT8001" in page.locator("#linked-focus-status").inner_text()
    finally:
        page.close()


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_coincident_e5_mapping_follows_a_real_resize(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    chart_coincidence_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Comment 292(2): the coincident E5 marks reflow without losing identity."""
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 844, "height": 390},
    )
    touch = profile != "desktop-chromium"
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        assert _tag_chart_marks(page, "#chart-e5") == len(COINCIDENCE_TRIALS)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_point_labels_are_painted(page, "#chart-e5", len(COINCIDENCE_TRIALS))

        _activate_chart_button(page, "Details point 1:", touch)
        first_body = page.locator("#chart-detail-body").inner_text()
        assert "CT0001" in first_body

        page.set_viewport_size({"width": 390, "height": 844})
        _wait_for_chart_reflow(page, "#chart-e5", ".chart-point-label", len(COINCIDENCE_TRIALS))
        assert_no_horizontal_scroll(layout(page), "resized coincident E5 at 390 CSS px")
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_point_labels_are_painted(page, "#chart-e5", len(COINCIDENCE_TRIALS))
        assert page.locator("#chart-detail").is_visible()
        assert page.locator("#chart-detail-body").inner_text() == first_body
        expected = {
            point: (
                COINCIDENCE_TRIALS[point - 1],
                f"{_coincidence_counts(point)[0]} / {_coincidence_counts(point)[1]}",
                _coincidence_category(point),
            )
            for point in range(1, len(COINCIDENCE_TRIALS) + 1)
        }
        leaders = _assert_point_leaders_match_markers(page, "#chart-e5", expected)
        by_point = {int(item["point"]): item for item in leaders}
        assert (
            _distance(
                (by_point[1]["toPageX"], by_point[1]["toPageY"]),
                (by_point[2]["toPageX"], by_point[2]["toPageY"]),
            )
            <= 1
        )
        assert (
            _distance(
                (by_point[1]["toPageX"], by_point[1]["toPageY"]),
                (by_point[4]["toPageX"], by_point[4]["toPageY"]),
            )
            >= 2
        )

        _close_chart_detail(page, touch)
        for point in sorted(expected):
            trial, counts, _category = expected[point]
            _activate_chart_button(page, f"Details point {point}:", touch)
            pairs = _detail_pairs_by_label(page)
            assert pairs["Trial"] == trial, (point, pairs)
            assert pairs["ADA x / n"] == counts, (point, pairs)
            _close_chart_detail(page, touch)

        # Restoring the orientation recovers the wide geometry.
        page.set_viewport_size({"width": 844, "height": 390})
        _wait_for_chart_reflow(page, "#chart-e5", ".chart-point-label", len(COINCIDENCE_TRIALS))
        report = layout(page)
        assert report["document"] <= report["viewport"], report["offenders"]
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_point_labels_are_painted(page, "#chart-e5", len(COINCIDENCE_TRIALS))
        wide = page.locator("#chart-e5").bounding_box()
        assert wide is not None and wide["width"] > 700, wide
    finally:
        page.close()


# ---------------------------------------------------------------------------
# Slice 6c rework (comment 295): the painted E5 marks and their leaders are an
# independent, fixture-derived oracle. Locations come from the source rows
# projected by the real producer; painted geometry is measured from rendered
# rectangles and computed CSS transforms, never from `data-leader-*`.
# ---------------------------------------------------------------------------


def _e5_paint_geometry(page: Any) -> dict[str, Any]:
    """Measure painted E5 symbols, leaders and the axis plot span."""
    return page.evaluate(
        """() => {
            const host = document.querySelector('#chart-e5');
            const hb = host.getBoundingClientRect();
            const svgBox = host.querySelector('svg').getBoundingClientRect();
            const paths = [...host.querySelectorAll('svg path')];
            const rects = paths.map((element) => element.getBoundingClientRect());
            const markers = rects
                .filter((box) => box.width > 2 && box.height > 2
                    && box.width < 800 && box.height < 120)
                .map((box) => ({
                    left: box.left, top: box.top, right: box.right, bottom: box.bottom,
                    width: box.width, height: box.height,
                    centerX: box.left + box.width / 2,
                    centerY: box.top + box.height / 2,
                }));
            const gridLineY = rects
                .filter((box) => box.width > 100 && box.height <= 1)
                .map((box) => box.top + box.height / 2);
            const leaders = [...host.querySelectorAll('.chart-point-leader')].map((node) => {
                const style = getComputedStyle(node);
                const matrix = style.transform === 'none'
                    ? new DOMMatrix()
                    : new DOMMatrix(style.transform);
                const left = parseFloat(style.left);
                const top = parseFloat(style.top);
                const width = parseFloat(style.width);
                return {
                    point: node.dataset.point || '',
                    // The painted segment, reconstructed from the rendered style,
                    // not from any implementation-authored destination attribute.
                    startX: hb.left + left,
                    startY: hb.top + top,
                    endX: hb.left + left + matrix.a * width,
                    endY: hb.top + top + matrix.b * width,
                    width,
                    opacity: Number(style.opacity),
                    display: style.display,
                    visibility: style.visibility,
                };
            });
            return {
                chart: {
                    left: hb.left, top: hb.top, right: hb.right, bottom: hb.bottom,
                    width: hb.width, height: hb.height,
                },
                svg: {
                    left: svgBox.left, top: svgBox.top, right: svgBox.right,
                    bottom: svgBox.bottom, width: svgBox.width, height: svgBox.height,
                },
                markers,
                leaders,
                gridLineY,
            };
        }"""
    )


def _segment_crosses_rect(
    start: tuple[float, float],
    end: tuple[float, float],
    marker: dict[str, Any],
) -> bool:
    """True when the painted leader segment enters a painted marker rectangle."""
    ax, ay = start
    bx, by = end
    delta_x = bx - ax
    delta_y = by - ay
    edges = (-delta_x, delta_x, -delta_y, delta_y)
    offsets = (
        ax - marker["left"],
        marker["right"] - ax,
        ay - marker["top"],
        marker["bottom"] - ay,
    )
    enter = 0.0
    leave = 1.0
    for edge, offset in zip(edges, offsets, strict=True):
        if edge == 0:
            if offset < 0:
                return False
            continue
        ratio = offset / edge
        if edge < 0:
            if ratio > leave:
                return False
            enter = max(enter, ratio)
        else:
            if ratio < enter:
                return False
            leave = min(leave, ratio)
    return True


def _assert_e5_fixture_identity(page: Any) -> None:
    """Tie every painted E5 observation to its fixture-derived scientific point.

    The oracle is the raw coincidence source: CT0001-CT0003 report 5/50 (10%)
    and CT0004 reports 6/50 (12%), all with n = 50, so three observations share
    one exact coordinate and the fourth is two percentage points above it on a
    0-100 ADA axis. Nothing below reads a payload, a data attribute or the
    surviving DOM structure to decide where a point should be.
    """
    geometry = _e5_paint_geometry(page)
    markers = geometry["markers"]
    assert len(markers) == len(COINCIDENCE_TRIALS), markers

    # Every painted symbol is fully inside the clipped chart area: a mark cut by
    # the edge would leave a half-circle that cannot be associated with a label.
    chart = geometry["chart"]
    for marker in markers:
        assert marker["left"] >= chart["left"] - 0.5, (marker, chart)
        assert marker["right"] <= chart["right"] + 0.5, (marker, chart)
        assert marker["top"] >= chart["top"] - 0.5, (marker, chart)
        assert marker["bottom"] <= chart["bottom"] + 0.5, (marker, chart)

    # The value-axis plot span is painted by the horizontal grid lines; the
    # bottom line is 0% and the top line 100% of the ADA axis.
    grid = sorted(geometry["gridLineY"])
    assert len(grid) >= 2, grid
    plot_top, plot_bottom = grid[0], grid[-1]
    plot_height = plot_bottom - plot_top
    assert plot_height > 50, geometry["gridLineY"]

    rates = [
        100 * _coincidence_counts(point)[0] / _coincidence_counts(point)[1]
        for point in range(1, len(COINCIDENCE_TRIALS) + 1)
    ]
    expected_y = {rate: plot_bottom - (rate / 100) * plot_height for rate in set(rates)}
    assert expected_y[12] < expected_y[10] - 2, expected_y

    # The fixture's exact scientific locations are painted: one symbol per
    # observation, three at 10% and one at 12%, all at the same n = 50 abscissa.
    at_rate: dict[float, list[dict[str, Any]]] = {10.0: [], 12.0: []}
    for marker in markers:
        for rate in at_rate:
            if abs(marker["centerY"] - expected_y[rate]) <= 1.5:
                at_rate[rate].append(marker)
    assert len(at_rate[10.0]) == 3, at_rate
    assert len(at_rate[12.0]) == 1, at_rate
    centres = [marker["centerX"] for marker in markers]
    assert max(centres) - min(centres) <= 1.5, centres

    # Each painted leader ends on its own cohort's scientific location and never
    # crosses another observation's painted symbol.
    leaders = {int(leader["point"]): leader for leader in geometry["leaders"]}
    assert sorted(leaders) == list(range(1, len(COINCIDENCE_TRIALS) + 1)), geometry["leaders"]
    for ordinal, rate in enumerate(rates, start=1):
        leader = leaders[ordinal]
        assert leader["width"] > 0, leader
        assert leader["display"] != "none" and leader["visibility"] != "hidden", leader
        assert leader["opacity"] > 0.2, leader
        assert abs(leader["endY"] - expected_y[rate]) <= 1.5, (leader, expected_y[rate])
        assert abs(leader["endX"] - sum(centres) / len(centres)) <= 1.5, (leader, centres)
        endpoint = (leader["endX"], leader["endY"])
        for marker in markers:
            if _distance(endpoint, (marker["centerX"], marker["centerY"])) <= 1.5:
                continue
            assert not _segment_crosses_rect(
                (leader["startX"], leader["startY"]), endpoint, marker
            ), (ordinal, leader, marker)


def _assert_e5_control_identity(page: Any, touch: bool) -> None:
    """A real keyboard/touch activation of each named control opens its cohort."""
    for ordinal, trial in enumerate(COINCIDENCE_TRIALS, start=1):
        x, n = _coincidence_counts(ordinal)
        _activate_chart_button(page, f"Details point {ordinal}:", touch)
        pairs = _detail_pairs_by_label(page)
        assert pairs["Trial"] == trial, (ordinal, pairs)
        assert pairs["ADA x / n"] == f"{x} / {n}", (ordinal, pairs)
        assert pairs["ADA frequency at a timepoint"] == f"{100 * x / n:.2f}%", (ordinal, pairs)
        assert pairs["Indication"] == _coincidence_category(ordinal), (ordinal, pairs)
        _close_chart_detail(page, touch)


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_e5_painted_marks_and_leaders_match_the_fixture_identity(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    chart_coincidence_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Comment 295(2): the painted E5 mapping is derived, exact and reflows."""
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 390, "height": 844},
    )
    touch = profile != "desktop-chromium"
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        assert _tag_chart_marks(page, "#chart-e5") == len(COINCIDENCE_TRIALS)
        page.locator("#chart-e5").scroll_into_view_if_needed()

        _assert_e5_fixture_identity(page)
        _assert_point_labels_are_painted(page, "#chart-e5", len(COINCIDENCE_TRIALS))
        _assert_e5_control_identity(page, touch)
        # The same painted identity survives an ordinary orientation change and
        # its restoration.
        page.set_viewport_size({"width": 844, "height": 390})
        _wait_for_chart_reflow(page, "#chart-e5", ".chart-point-label", len(COINCIDENCE_TRIALS))
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_point_labels_are_painted(page, "#chart-e5", len(COINCIDENCE_TRIALS))
        _assert_e5_fixture_identity(page)

        page.set_viewport_size({"width": 390, "height": 844})
        _wait_for_chart_reflow(page, "#chart-e5", ".chart-point-label", len(COINCIDENCE_TRIALS))
        assert_no_horizontal_scroll(layout(page), "reflowed coincidence E5 at 390 CSS px")
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_point_labels_are_painted(page, "#chart-e5", len(COINCIDENCE_TRIALS))
        _assert_e5_fixture_identity(page)
        _assert_e5_control_identity(page, touch)
    finally:
        page.close()


def test_e5_identity_guard_detects_a_swapped_destination(
    browser: Any,
    open_page: Any,
    live_server: str,
    chart_coincidence_snapshot: Snapshot,
) -> None:
    """Comment 295(2) sensitivity: a swapped 10%/12% destination is rejected."""
    page = page_for(browser, open_page, "light", viewport={"width": 390, "height": 844})
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_e5_fixture_identity(page)

        # Test-local mutation of the painted geometry only: point 1 (10%) now
        # visually ends on the 12% symbol and point 4 (12%) on the 10% symbol.
        swapped = page.evaluate(
            """() => {
                const leaders = [...document.querySelectorAll('#chart-e5 .chart-point-leader')];
                const byPoint = Object.fromEntries(
                    leaders.map((node) => [node.dataset.point, node]));
                const read = (node) => ({
                    left: node.style.left, top: node.style.top,
                    width: node.style.width, transform: node.style.transform});
                const write = (node, style) => {
                    node.style.left = style.left; node.style.top = style.top;
                    node.style.width = style.width; node.style.transform = style.transform;
                };
                const first = read(byPoint['1']);
                const fourth = read(byPoint['4']);
                write(byPoint['1'], fourth);
                write(byPoint['4'], first);
                return true;
            }"""
        )
        assert swapped
        with pytest.raises(AssertionError):
            _assert_e5_fixture_identity(page)

        # Restoring the painted destinations restores the exact mapping, so the
        # rejection is caused by the swapped destination and nothing else.
        page.evaluate(
            """() => {
                const leaders = [...document.querySelectorAll('#chart-e5 .chart-point-leader')];
                const byPoint = Object.fromEntries(
                    leaders.map((node) => [node.dataset.point, node]));
                const read = (node) => ({
                    left: node.style.left, top: node.style.top,
                    width: node.style.width, transform: node.style.transform});
                const write = (node, style) => {
                    node.style.left = style.left; node.style.top = style.top;
                    node.style.width = style.width; node.style.transform = style.transform;
                };
                const first = read(byPoint['1']);
                const fourth = read(byPoint['4']);
                write(byPoint['1'], fourth);
                write(byPoint['4'], first);
                return true;
            }"""
        )
        _assert_e5_fixture_identity(page)

        # Second test-local control: a leader that ends on its own cohort but
        # crosses the other observation's painted symbol must be rejected even
        # though its destination identity is correct.
        geometry = _e5_paint_geometry(page)
        chart = geometry["chart"]
        low = max(geometry["markers"], key=lambda marker: marker["centerY"])
        high = min(geometry["markers"], key=lambda marker: marker["centerY"])
        start_y = high["centerY"] - 6
        length = low["centerY"] - start_y
        page.evaluate(
            """([left, top, width]) => {
                const node = [...document.querySelectorAll('#chart-e5 .chart-point-leader')]
                    .find((leader) => leader.dataset.point === '3');
                node.style.left = left + 'px';
                node.style.top = top + 'px';
                node.style.width = width + 'px';
                node.style.transform = 'rotate(90deg)';
            }""",
            [low["centerX"] - chart["left"], start_y - chart["top"], length],
        )
        with pytest.raises(AssertionError):
            _assert_e5_fixture_identity(page)
    finally:
        page.close()


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_e5_resize_geometry_follows_the_rotated_host_before_any_collision_check(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    chart_coincidence_snapshot: Snapshot,
    profile: str,
    scheme: str,
) -> None:
    """Comment 295(3): the resize path is reached directly and is baseline-sensitive.

    Nothing here inspects label collisions or number positions before the
    resize; the only pre-resize evidence is the chart's own painted width. On
    the historical ``7009cb3`` build the SVG keeps its landscape width inside a
    portrait host and this assertion fails on that stale geometry, not on an
    earlier coincidence check.
    """
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 844, "height": 390},
    )
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        wide = _e5_paint_geometry(page)
        assert len(wide["markers"]) == len(COINCIDENCE_TRIALS), wide["markers"]
        assert abs(wide["svg"]["width"] - wide["chart"]["width"]) <= 2, wide

        page.set_viewport_size({"width": 390, "height": 844})
        try:
            page.wait_for_function(
                """() => {
                    const host = document.querySelector('#chart-e5');
                    const box = host.getBoundingClientRect();
                    const svg = host.querySelector('svg').getBoundingClientRect();
                    return box.width > 0 && box.width < 380
                        && Math.abs(svg.width - box.width) <= 2
                        && host.scrollWidth <= host.clientWidth + 1;
                }""",
                timeout=8000,
            )
        except Exception as error:  # noqa: BLE001 - report the measured stale width
            stale = _e5_paint_geometry(page)
            raise AssertionError(
                "E5 chart geometry did not follow the resized host: "
                f"host width {stale['chart']['width']}, painted SVG width "
                f"{stale['svg']['width']}"
            ) from error

        narrow = _e5_paint_geometry(page)
        assert_no_horizontal_scroll(layout(page), "resized coincidence E5 at 390 CSS px")
        assert abs(narrow["svg"]["width"] - narrow["chart"]["width"]) <= 2, narrow
        assert len(narrow["markers"]) == len(COINCIDENCE_TRIALS), narrow["markers"]
        for marker in narrow["markers"]:
            assert marker["left"] >= narrow["chart"]["left"] - 0.5, (marker, narrow["chart"])
            assert marker["right"] <= narrow["chart"]["right"] + 0.5, (marker, narrow["chart"])
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_point_labels_are_painted(page, "#chart-e5", len(COINCIDENCE_TRIALS))
        _assert_e5_fixture_identity(page)

        # Restoration: the wide geometry comes back with the landscape host.
        page.set_viewport_size({"width": 844, "height": 390})
        page.wait_for_function(
            """() => {
                const host = document.querySelector('#chart-e5');
                const box = host.getBoundingClientRect();
                const svg = host.querySelector('svg').getBoundingClientRect();
                return box.width > 700 && Math.abs(svg.width - box.width) <= 2;
            }""",
            timeout=8000,
        )
        restored = _e5_paint_geometry(page)
        assert restored["svg"]["width"] > 700, restored
        for marker in restored["markers"]:
            assert marker["left"] >= restored["chart"]["left"] - 0.5, marker
            assert marker["right"] <= restored["chart"]["right"] + 0.5, marker
        _assert_e5_fixture_identity(page)
    finally:
        page.close()


# ---------------------------------------------------------------------------
# Slice 6c rework (comment 297): genuinely overlapping E5 symbols and the
# independent identity oracle behind every painted ordinal.
#
# The two observed counterexamples are reproduced from ordinary source rows and
# projected by the real producer: three ordinals at one exact point with a
# near neighbour one percentage point above, and an earlier leader that crossed
# a later placed label. `5/50,5/50,5/50,6/50` is the already-correct geometry
# control. Both expected axes below are derived from the raw fixture values and
# the axes the engine actually painted, and every painted ordinal is tied
# geometrically through its own rendered leader to the plotted location and to
# the result of activating its named persistent control.
# ---------------------------------------------------------------------------

COMMENT_297_VARIANTS: tuple[tuple[str, tuple[tuple[int, int], ...]], ...] = (
    ("coincident-10-11", ((10, 100), (10, 100), (10, 100), (11, 100))),
    ("crossing-0-5-10", ((0, 100), (0, 100), (5, 100), (10, 100))),
    ("control-5-6", ((5, 50), (5, 50), (5, 50), (6, 50))),
)


def _e5_variant_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    counts: tuple[tuple[int, int], ...],
) -> Snapshot:
    """Serve the exact raw x/n inputs for one comment-297 geometry through the producer."""
    clinical = []
    for point, (x, n) in enumerate(counts, start=1):
        extra = {
            "Trial Arm Timepoint Description": f"Week {point * 4}",
            "Trial External Source": "Clinicaltrials.gov",
            "External Source Identifier": f"NCT{point:08d}",
        }
        if point == 4:
            extra["Disease Indication Category"] = _coincidence_category(point)
        clinical.append(
            _raw_clinical_row(
                point,
                "Coincidemab",
                "PR_K1",
                trial=COINCIDENCE_TRIALS[point - 1],
                arm=f"A{point}",
                x=x,
                n=n,
                start=f"2020-0{point}-01",
                extra=extra,
            )
        )
    snapshot = _raw_producer_snapshot(tmp_path, clinical, [_raw_therapeutic_row("PR_K1")])
    return _serve_raw_ac8(monkeypatch, snapshot)


@pytest.fixture
def e5_variant_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Build one served comment-297 source variant inside the test."""

    def build(counts: tuple[tuple[int, int], ...]) -> Snapshot:
        return _e5_variant_source(tmp_path, monkeypatch, counts)

    return build


def _e5_rendered_axes(page: Any) -> dict[str, Any]:
    """The axis geometry the engine actually painted: x ticks and the chart box."""
    return page.evaluate(
        """() => {
            const host = document.querySelector('#chart-e5');
            const hb = host.getBoundingClientRect();
            const rects = [...host.querySelectorAll('svg path')]
                .map((element) => element.getBoundingClientRect());
            const xTicks = [...new Set(rects
                .filter((box) => box.width <= 1.5 && box.height >= 3 && box.height <= 7)
                .map((box) => box.left + box.width / 2))].sort((a, b) => a - b);
            return {
                chart: {left: hb.left, top: hb.top, right: hb.right, bottom: hb.bottom},
                xTicks,
            };
        }"""
    )


def _point_box_distance(point: tuple[float, float], box: dict[str, Any]) -> float:
    """Distance from a point to a painted rectangle, zero while inside it."""
    delta_x = max(box["left"] - point[0], 0.0, point[0] - box["right"])
    delta_y = max(box["top"] - point[1], 0.0, point[1] - box["bottom"])
    return (delta_x**2 + delta_y**2) ** 0.5


def _assert_e5_variant_association(
    page: Any, counts: tuple[tuple[int, int], ...]
) -> dict[str, Any]:
    """Derive both axes from the raw fixture and the painted axis, then tie labels.

    The x oracle is the rendered value-axis maximum: every raw row reports the
    same analysed count, so that common value is the axis maximum and its
    painted symbol must sit on the rightmost x-axis tick. The y oracle is the
    painted 0-100% plot span. Each painted ordinal is then linked to its leader
    purely geometrically (nearest leader start to the label rectangle), and the
    leader's painted endpoint must meet its own symbol, be nearer to its own
    centre than to any other distinct symbol, and never cross another ordinal's
    painted label.
    """
    geometry = _e5_paint_geometry(page)
    axes = _e5_rendered_axes(page)
    labels = _point_label_geometry(page, "#chart-e5")
    markers = geometry["markers"]
    chart = geometry["chart"]
    ordinals = len(counts)
    assert len(markers) == ordinals, markers

    # x axis: the fixture has one common analysed count, so it is the axis
    # maximum; the rendered rightmost tick is where that value must be painted.
    analysed = {n for _, n in counts}
    assert len(analysed) == 1, counts
    ticks = axes["xTicks"]
    assert len(ticks) >= 2, axes
    gaps = [second - first for first, second in zip(ticks, ticks[1:], strict=False)]
    assert max(gaps) - min(gaps) <= 1.5, gaps
    assert ticks[-1] - ticks[0] > 50, ticks
    expected_x = ticks[-1]

    # y axis: the painted 0% and 100% grid lines of the ADA axis.
    grid = sorted({round(value, 2) for value in geometry["gridLineY"]})
    assert len(grid) >= 2, grid
    plot_top, plot_bottom = grid[0], grid[-1]
    plot_height = plot_bottom - plot_top
    assert plot_height > 50, grid
    expected_y = {
        rate: plot_bottom - (rate / 100) * plot_height for rate in {100 * x / n for x, n in counts}
    }

    for marker in markers:
        assert marker["left"] >= chart["left"] - 0.5, (marker, chart)
        assert marker["right"] <= chart["right"] + 0.5, (marker, chart)
        assert marker["top"] >= chart["top"] - 0.5, (marker, chart)
        assert marker["bottom"] <= chart["bottom"] + 0.5, (marker, chart)

    # The painted symbols are the fixture's scientific coordinates, not merely
    # mutually consistent pixel positions.
    for rate, expected in expected_y.items():
        painted = [
            marker
            for marker in markers
            if abs(marker["centerY"] - expected) <= 1.5
            and abs(marker["centerX"] - expected_x) <= 1.5
        ]
        assert len(painted) == sum(1 for x, n in counts if 100 * x / n == rate), (rate, markers)
    for marker in markers:
        assert any(abs(marker["centerY"] - expected) <= 1.5 for expected in expected_y.values()), (
            marker
        )

    # Every ordinal is painted once, readably, and the labels never overlap.
    _assert_point_labels_are_painted(page, "#chart-e5", ordinals)
    by_text = {item["text"]: item for item in labels}
    assert sorted(by_text) == [str(index) for index in range(1, ordinals + 1)], labels

    leaders = geometry["leaders"]
    assert len(leaders) == ordinals, leaders
    linked: dict[int, dict[str, Any]] = {}
    for ordinal in range(1, ordinals + 1):
        label = by_text[str(ordinal)]
        ranked = sorted(
            (
                (_point_box_distance((leader["startX"], leader["startY"]), label), leader)
                for leader in leaders
            ),
            key=lambda item: item[0],
        )
        assert ranked[0][0] <= 2.0, (ordinal, label, ranked)
        if len(ranked) > 1:
            # The nearest leader start belongs to this label alone, so the
            # painted connection is unambiguous on the rendered page.
            assert ranked[1][0] >= ranked[0][0] + 1.0, (ordinal, label, ranked)
        linked[ordinal] = ranked[0][1]
    assert len({id(leader) for leader in linked.values()}) == ordinals, linked

    distinct_centres: list[tuple[float, float]] = []
    for marker in markers:
        centre = (marker["centerX"], marker["centerY"])
        if all(_distance(centre, other) > 1 for other in distinct_centres):
            distinct_centres.append(centre)

    for ordinal, (x, n) in enumerate(counts, start=1):
        rate = 100 * x / n
        own = [
            marker
            for marker in markers
            if abs(marker["centerY"] - expected_y[rate]) <= 1.5
            and abs(marker["centerX"] - expected_x) <= 1.5
        ]
        assert own, (ordinal, rate, markers)
        marker = own[0]
        leader = linked[ordinal]
        assert leader["width"] > 0, leader
        assert leader["display"] != "none" and leader["visibility"] != "hidden", leader
        assert leader["opacity"] > 0.2, leader
        endpoint = (leader["endX"], leader["endY"])
        assert _point_box_distance(endpoint, marker) <= 1.0, (ordinal, leader, marker)
        own_distance = _distance(endpoint, (marker["centerX"], marker["centerY"]))
        for centre in distinct_centres:
            if _distance(centre, (marker["centerX"], marker["centerY"])) <= 1:
                continue
            assert own_distance <= _distance(endpoint, centre) - 1.0, (
                ordinal,
                endpoint,
                centre,
                marker,
            )
        for other in labels:
            if other["text"] == str(ordinal):
                continue
            assert not _segment_crosses_rect(
                (leader["startX"], leader["startY"]), endpoint, other
            ), (ordinal, leader, other)
    return geometry


def _assert_e5_variant_controls(
    page: Any, counts: tuple[tuple[int, int], ...], touch: bool
) -> None:
    """Real keyboard/touch activation of each named control opens its cohort."""
    for ordinal, (x, n) in enumerate(counts, start=1):
        _activate_chart_button(page, f"Details point {ordinal}:", touch)
        pairs = _detail_pairs_by_label(page)
        assert pairs["Trial"] == COINCIDENCE_TRIALS[ordinal - 1], (ordinal, pairs)
        assert pairs["ADA x / n"] == f"{x} / {n}", (ordinal, pairs)
        assert pairs["ADA frequency at a timepoint"] == f"{100 * x / n:.2f}%", (ordinal, pairs)
        assert pairs["Indication"] == _coincidence_category(ordinal), (ordinal, pairs)
        _close_chart_detail(page, touch)


@pytest.mark.parametrize(("variant", "counts"), COMMENT_297_VARIANTS)
@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_e5_comment_297_ink_geometry_and_ordinal_association(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    e5_variant_source: Any,
    variant: str,
    counts: tuple[tuple[int, int], ...],
    profile: str,
    scheme: str,
) -> None:
    """Comment 297(2): both variants plus the control, at reflow, by real identity."""
    e5_variant_source(counts)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 390, "height": 844},
    )
    touch = profile != "desktop-chromium"
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        assert _tag_chart_marks(page, "#chart-e5") == len(counts)
        page.locator("#chart-e5").scroll_into_view_if_needed()

        _assert_e5_variant_association(page, counts)
        _assert_e5_variant_controls(page, counts, touch)

        # Ordinary reflow (wide, then back) must repaint an equally exact and
        # readable mapping at both sizes.
        page.set_viewport_size({"width": 844, "height": 390})
        _wait_for_chart_reflow(page, "#chart-e5", ".chart-point-label", len(counts))
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_e5_variant_association(page, counts)

        page.set_viewport_size({"width": 390, "height": 844})
        _wait_for_chart_reflow(page, "#chart-e5", ".chart-point-label", len(counts))
        assert_no_horizontal_scroll(layout(page), "comment 297 E5 reflow at 390 CSS px")
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_e5_variant_association(page, counts)
        _assert_e5_variant_controls(page, counts, touch)
    finally:
        page.close()


def test_e5_comment_297_sensitivity_controls(
    browser: Any,
    open_page: Any,
    live_server: str,
    e5_variant_source: Any,
) -> None:
    """Comment 297(2) controls: a common horizontal shift and exchanged ordinals."""
    counts = dict(COMMENT_297_VARIANTS)["coincident-10-11"]
    e5_variant_source(counts)
    page = page_for(browser, open_page, "light", viewport={"width": 390, "height": 844})
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_e5_variant_association(page, counts)

        # Control 1: every symbol, label and leader shifts 20 CSS px left while
        # the painted axis stays put. Only the rendered x geometry changes, so a
        # passing x oracle that merely compares marks with each other would miss
        # this; the fixture-derived axis anchor must reject it.
        page.evaluate(
            """() => {
                for (const path of document.querySelectorAll('#chart-e5 svg path')) {
                    const transform = path.getAttribute('transform');
                    if (!transform) continue;
                    const match = transform.match(/matrix\\(([^)]+)\\)/);
                    if (!match) continue;
                    const values = match[1].split(',').map(Number);
                    if (values.length !== 6) continue;
                    values[4] -= 20;
                    path.setAttribute('transform', 'matrix(' + values.join(',') + ')');
                }
                for (const node of document.querySelectorAll(
                    '#chart-e5 .chart-point-label, #chart-e5 .chart-point-leader'
                )) {
                    node.style.left = (parseFloat(node.style.left) - 20) + 'px';
                }
            }"""
        )
        with pytest.raises(AssertionError):
            _assert_e5_variant_association(page, counts)

        # Control 2: the painted ordinal positions of points 1 and 4 are
        # exchanged while their leaders stay attached to their own symbols, so a
        # label-to-leader identity check that trusts rendered text must reject it.
        page.reload(wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_e5_variant_association(page, counts)
        page.evaluate(
            """() => {
                const labels = [...document.querySelectorAll('#chart-e5 .chart-point-label')];
                const first = labels.find((node) => node.textContent === '1');
                const fourth = labels.find((node) => node.textContent === '4');
                first.textContent = '4';
                fourth.textContent = '1';
            }"""
        )
        with pytest.raises(AssertionError):
            _assert_e5_variant_association(page, counts)

        # Restoring the painted ordinals restores the exact mapping, so each
        # rejection comes from the mutation and not from unrelated state.
        page.reload(wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_e5_variant_association(page, counts)
    finally:
        page.close()


# ---------------------------------------------------------------------------
# Slice 6c rework (comment 299): dense E5 clusters and the independent
# x-coordinate oracle.
#
# Four ordinary cohorts whose analysed counts are equal and whose ADA rates are
# one percentage point apart paint four symbols in one tight column. The
# reported baseline painted overlapping ordinals (2/3/4 on one rectangle) and
# omitted one leader, so a reader could not pair the observations with their
# named detail controls. These regressions use the real producer, derive the
# expected x from the raw analysed count and the rendered numeric value axis,
# derive the expected y from the raw rate and the painted 0-100% span, and tie
# every painted ordinal through its rendered leader to its own plotted mark and
# to the result of activating its own persistent control.
# ---------------------------------------------------------------------------

COMMENT_299_VARIANTS: tuple[tuple[str, tuple[tuple[int, int], ...], bool], ...] = (
    ("dense-10-11-12-13", ((10, 100), (11, 100), (12, 100), (13, 100)), False),
    ("dense-0-1-2-3", ((0, 100), (1, 100), (2, 100), (3, 100)), False),
    ("dense-10-10-11-12", ((10, 100), (10, 100), (11, 100), (12, 100)), False),
    ("control-all-10", ((10, 100), (10, 100), (10, 100), (10, 100)), True),
    ("control-10-12-14-16", ((10, 100), (12, 100), (14, 100), (16, 100)), True),
)

#: Mixed analysed counts: every observation sits on its own interior axis
#: anchor, so the expected x of each mark is determined by its raw count and the
#: rendered numeric domain, never by the rightmost tick alone.
COMMENT_299_MIXED_COUNTS: tuple[tuple[int, int], ...] = (
    (5, 25),
    (20, 50),
    (45, 75),
    (80, 100),
)

#: One painted symbol radius, in CSS px, from the enhancement's paint geometry.
COMMENT_299_MARK_SIZE = 10.0


def _e5_comment_299_geometry(page: Any) -> dict[str, Any]:
    """Painted E5 symbols, split lines and leaders in chart-local CSS px."""
    return page.evaluate(
        """() => {
            const host = document.querySelector('#chart-e5');
            const hb = host.getBoundingClientRect();
            const rel = (box) => ({
                left: box.left - hb.left,
                top: box.top - hb.top,
                right: box.right - hb.left,
                bottom: box.bottom - hb.top,
            });
            const paths = [...host.querySelectorAll('svg path')].map((node) => ({
                rect: node.getBoundingClientRect(),
                transform: node.getAttribute('transform') || '',
            }));
            const markers = [];
            const vertical = [];
            const horizontal = [];
            for (const path of paths) {
                const box = path.rect;
                if (box.width > 2 && box.height > 2 && box.width < 40 && box.height < 40) {
                    markers.push({
                        ...rel(box),
                        centerX: box.left + box.width / 2 - hb.left,
                        centerY: box.top + box.height / 2 - hb.top,
                    });
                } else if (box.width <= 1.5 && box.height > 40) {
                    vertical.push(box.left + box.width / 2 - hb.left);
                } else if (box.height <= 1 && box.width > 40) {
                    horizontal.push(box.top + box.height / 2 - hb.top);
                }
            }
            const labels = [...host.querySelectorAll('.chart-point-label')].map((node) => {
                const style = getComputedStyle(node);
                return {
                    text: node.textContent || '',
                    ...rel(node.getBoundingClientRect()),
                    display: style.display,
                    visibility: style.visibility,
                };
            });
            const leaders = [...host.querySelectorAll('.chart-point-leader')].map((node) => {
                const style = getComputedStyle(node);
                const matrix = style.transform === 'none'
                    ? new DOMMatrix()
                    : new DOMMatrix(style.transform);
                const left = parseFloat(style.left);
                const top = parseFloat(style.top);
                const width = parseFloat(style.width);
                return {
                    point: node.dataset.point || '',
                    startX: left,
                    startY: top,
                    endX: left + matrix.a * width,
                    endY: top + matrix.b * width,
                    width,
                    opacity: Number(style.opacity),
                    display: style.display,
                    visibility: style.visibility,
                };
            });
            return {
                width: hb.width, height: hb.height,
                markers, vertical, horizontal, labels, leaders,
            };
        }"""
    )


def _e5_comment_299_expected(
    geometry: dict[str, Any], counts: tuple[tuple[int, int], ...]
) -> list[tuple[float, float]]:
    """Expected (x, y) of every raw row from the painted numeric axes.

    The value axis paints evenly spaced numeric split lines with a hidden
    numeric label, so the numeric domain is reconstructed from the raw analysed
    counts and the standard nice-interval rule the engine uses: the painted
    interval count `k` and the largest raw count determine the single interval
    whose k-fold extent is the smallest nice value that contains the data. The
    mapping is then linear from the leftmost (zero) split line to the axis
    maximum. Nothing below reads a payload, a data attribute or any marker
    position, so an autoscaled but wrongly plotted count, or a wrongly painted
    axis scale, cannot satisfy it.
    """
    ticks = sorted({round(value, 2) for value in geometry["vertical"]})
    assert len(ticks) >= 3, ticks
    gaps = [second - first for first, second in zip(ticks, ticks[1:], strict=False)]
    assert max(gaps) - min(gaps) <= 1.0, gaps
    intervals = len(ticks) - 1
    largest = max(count for _, count in counts)
    candidates = []
    for decade in range(4):
        for mantissa in (1, 2, 5):
            interval = mantissa * 10**decade
            extent = intervals * interval
            if extent >= largest and extent == math.ceil(largest / interval) * interval:
                candidates.append(interval)
    assert candidates, (largest, intervals)
    interval = min(candidates)
    extent = intervals * interval
    left, right = ticks[0], ticks[-1]
    lines = sorted({round(value, 2) for value in geometry["horizontal"]})
    assert len(lines) >= 3, lines
    bottom, top = lines[-1], lines[0]
    assert abs(bottom - top) > 40, lines
    return [
        (
            left + (count / extent) * (right - left),
            bottom - (positive / count) * (bottom - top),
        )
        for positive, count in counts
    ]


def _point_box_overlaps(first: dict[str, Any], second: dict[str, Any]) -> bool:
    """True when two painted rectangles share any area at all."""
    return (
        first["left"] < second["right"]
        and second["left"] < first["right"]
        and first["top"] < second["bottom"]
        and second["top"] < first["bottom"]
    )


def _e5_comment_299_matched_markers(
    expected: list[tuple[float, float]], markers: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Pair each raw row's expected position with one painted symbol.

    Painter order is an implementation detail, so the association is made by
    matching the independently derived scientific position with the painted
    rectangle. Every expected position needs its own symbol and no symbol may be
    left over, so a wrong count or a wrong axis scale leaves a row unmatched.
    """
    remaining = list(markers)
    matched = []
    for expected_x, expected_y in expected:
        index = next(
            (
                offset
                for offset, marker in enumerate(remaining)
                if abs(marker["centerX"] - expected_x) <= 1.2
                and abs(marker["centerY"] - expected_y) <= 1.2
            ),
            None,
        )
        assert index is not None, (expected_x, expected_y, remaining)
        matched.append(remaining.pop(index))
    assert not remaining, remaining
    return matched


def _assert_e5_comment_299_cluster(
    page: Any,
    counts: tuple[tuple[int, int], ...],
    *,
    non_overlapping_ink: bool,
) -> dict[str, Any]:
    """Every dense mark has a complete, readable, unambiguous association."""
    geometry = _e5_comment_299_geometry(page)
    expected = _e5_comment_299_expected(geometry, counts)
    markers = _e5_comment_299_matched_markers(expected, geometry["markers"])
    assert len(markers) == len(counts), markers

    # Independent scientific identity: raw count -> painted x, raw rate ->
    # painted y, through the rendered numeric axes only.
    for index, (expected_x, expected_y) in enumerate(expected):
        marker = markers[index]
        assert abs(marker["centerX"] - expected_x) <= 1.2, (index, marker, expected_x)
        assert abs(marker["centerY"] - expected_y) <= 1.2, (index, marker, expected_y)

    labels = geometry["labels"]
    assert [label["text"] for label in labels] == [
        str(ordinal) for ordinal in range(1, len(counts) + 1)
    ], labels
    for label in labels:
        assert label["display"] != "none" and label["visibility"] != "hidden", label
        assert label["left"] >= -0.5 and label["right"] <= geometry["width"] + 0.5, label
        assert label["top"] >= -0.5 and label["bottom"] <= geometry["height"] + 0.5, label
    for first_index, first in enumerate(labels):
        for second in labels[first_index + 1 :]:
            assert not _point_box_overlaps(first, second), (first, second)
    # No ordinal may hide the ink of a symbol it does not name.
    for label in labels:
        for marker in markers:
            assert not _point_box_overlaps(label, marker), (label, marker)

    leaders = geometry["leaders"]
    assert sorted(leader["point"] for leader in leaders) == [
        str(ordinal) for ordinal in range(1, len(counts) + 1)
    ], leaders
    endpoints: dict[int, tuple[float, float]] = {}
    for ordinal, leader in enumerate(sorted(leaders, key=lambda item: int(item["point"])), start=1):
        assert leader["display"] != "none" and leader["visibility"] != "hidden", leader
        assert leader["opacity"] > 0.2, leader
        assert leader["width"] >= 2.0, leader
        label = labels[ordinal - 1]
        start = (leader["startX"], leader["startY"])
        endpoint = (leader["endX"], leader["endY"])
        offset_x = max(label["left"] - start[0], 0, start[0] - label["right"])
        offset_y = max(label["top"] - start[1], 0, start[1] - label["bottom"])
        assert math.hypot(offset_x, offset_y) <= 2.0, (ordinal, leader, label)
        own_marker = markers[ordinal - 1]
        gap_x = max(own_marker["left"] - endpoint[0], 0, endpoint[0] - own_marker["right"])
        gap_y = max(own_marker["top"] - endpoint[1], 0, endpoint[1] - own_marker["bottom"])
        assert math.hypot(gap_x, gap_y) <= 1.0, (ordinal, endpoint, own_marker)
        own_centre = (own_marker["centerX"], own_marker["centerY"])
        assert _distance(endpoint, own_centre) <= COMMENT_299_MARK_SIZE / 2 + 1.0, (
            ordinal,
            endpoint,
            own_centre,
        )
        endpoints[ordinal] = endpoint
        for other_index, other in enumerate(markers, start=1):
            if other_index == ordinal:
                continue
            other_centre = (other["centerX"], other["centerY"])
            if _distance(own_centre, other_centre) < 0.5:
                # Exact coincidences share one painted symbol.
                continue
            # The endpoint belongs to its own symbol: it sits nearer that
            # centre than any other plotted observation's centre.
            assert _distance(endpoint, own_centre) <= _distance(endpoint, other_centre), (
                ordinal,
                endpoint,
                own_centre,
                other_centre,
            )
            crosses = _segment_crosses_rect(start, endpoint, other)
            shared_ink = (
                abs(own_centre[0] - other_centre[0]) < COMMENT_299_MARK_SIZE
                and abs(own_centre[1] - other_centre[1]) < COMMENT_299_MARK_SIZE
            )
            # Overlapping-but-distinguishable symbols (and every clearly
            # separate symbol) must stay clear of a leader. Only genuinely
            # overlapping ink may sit under the last stretch, and only when the
            # matrix opts into that allowance for a dense cluster.
            if shared_ink and not non_overlapping_ink:
                continue
            assert not crosses, (ordinal, other, leader)
        for other_label in labels:
            if other_label is label:
                continue
            assert not _segment_crosses_rect(start, endpoint, other_label), (
                ordinal,
                leader,
                other_label,
            )

    for ordinal, endpoint in endpoints.items():
        for other_ordinal, other_endpoint in endpoints.items():
            if other_ordinal <= ordinal:
                continue
            if (
                _distance(
                    (markers[ordinal - 1]["centerX"], markers[ordinal - 1]["centerY"]),
                    (markers[other_ordinal - 1]["centerX"], markers[other_ordinal - 1]["centerY"]),
                )
                < 0.5
            ):
                continue
            assert _distance(endpoint, other_endpoint) >= 1.5, (ordinal, endpoint, other_endpoint)

    # The painted endpoints keep the plotted order of the observations, so the
    # vertical order itself names which of the overlapping dots a leader meets.
    # Exactly coincident rows share one coordinate and cannot be ordered.
    counts_by_y: dict[float, int] = {}
    for _, expected_y in expected:
        counts_by_y[round(expected_y, 2)] = counts_by_y.get(round(expected_y, 2), 0) + 1
    distinguishable = [
        index
        for index, (_, expected_y) in enumerate(expected)
        if counts_by_y[round(expected_y, 2)] == 1
    ]
    if len(distinguishable) > 1:
        ordered = sorted(distinguishable, key=lambda index: expected[index][1], reverse=True)
        painted = sorted(distinguishable, key=lambda index: endpoints[index + 1][1], reverse=True)
        assert ordered == painted, (expected, endpoints)
    return geometry


def _e5_comment_299_x_positions(page: Any, counts: tuple[tuple[int, int], ...]) -> list[float]:
    """The independent x-coordinate assertion: raw count -> painted position."""
    geometry = _e5_comment_299_geometry(page)
    expected = _e5_comment_299_expected(geometry, counts)
    markers = _e5_comment_299_matched_markers(expected, geometry["markers"])
    for index, (expected_x, _) in enumerate(expected):
        marker = markers[index]
        assert abs(marker["centerX"] - expected_x) <= 1.2, (index, marker, expected_x)
    return [marker["centerX"] for marker in markers]


@pytest.mark.parametrize(("variant", "counts", "non_overlapping_ink"), COMMENT_299_VARIANTS)
@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_e5_dense_cluster_ordinals_and_leaders_stay_unambiguous(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    e5_variant_source: Any,
    variant: str,
    counts: tuple[tuple[int, int], ...],
    non_overlapping_ink: bool,
    profile: str,
    scheme: str,
) -> None:
    """Comment 299(1): dense clusters keep one readable association per mark."""
    e5_variant_source(counts)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 390, "height": 844},
    )
    touch = profile != "desktop-chromium"
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        assert _tag_chart_marks(page, "#chart-e5") == len(counts)
        page.locator("#chart-e5").scroll_into_view_if_needed()

        _assert_e5_comment_299_cluster(page, counts, non_overlapping_ink=non_overlapping_ink)
        _assert_e5_variant_controls(page, counts, touch)

        # Ordinary reflow (wide, then back) must repaint the whole mapping.
        page.set_viewport_size({"width": 844, "height": 390})
        _wait_for_chart_reflow(page, "#chart-e5", ".chart-point-label", len(counts))
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_e5_comment_299_cluster(page, counts, non_overlapping_ink=non_overlapping_ink)

        page.set_viewport_size({"width": 390, "height": 844})
        _wait_for_chart_reflow(page, "#chart-e5", ".chart-point-label", len(counts))
        assert_no_horizontal_scroll(layout(page), f"comment 299 {variant} reflow at 390 CSS px")
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_e5_comment_299_cluster(page, counts, non_overlapping_ink=non_overlapping_ink)
        _assert_e5_variant_controls(page, counts, touch)
    finally:
        page.close()


def test_e5_dense_cluster_control_keeps_its_passing_geometry(
    browser: Any,
    open_page: Any,
    live_server: str,
    e5_variant_source: Any,
) -> None:
    """Comment 299(1): the two controls that already fitted keep every leader."""
    for counts in (
        ((10, 100), (10, 100), (10, 100), (10, 100)),
        ((10, 100), (12, 100), (14, 100), (16, 100)),
        ((5, 50), (5, 50), (5, 50), (6, 50)),
    ):
        e5_variant_source(counts)
        page = page_for(browser, open_page, "light", viewport={"width": 390, "height": 844})
        try:
            page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
            _wait_enhanced(page)
            page.locator("#chart-e5").scroll_into_view_if_needed()
            geometry = _assert_e5_comment_299_cluster(page, counts, non_overlapping_ink=True)
            assert len(geometry["leaders"]) == len(counts)
        finally:
            page.close()


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_e5_mixed_counts_paint_their_independent_x_positions(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    e5_variant_source: Any,
    profile: str,
    scheme: str,
) -> None:
    """Comment 299(2): mixed raw counts pin the x axis at interior anchors."""
    counts = COMMENT_299_MIXED_COUNTS
    e5_variant_source(counts)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 390, "height": 844},
    )
    touch = profile != "desktop-chromium"
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        positions = _e5_comment_299_x_positions(page, counts)
        # The distinct counts must be distinguishable: a wrong plotted count
        # cannot coincide with the neighbours it would autoscale against.
        assert positions == sorted(positions), positions
        gaps = [second - first for first, second in zip(positions, positions[1:], strict=False)]
        assert min(gaps) > 20, positions
        _assert_e5_comment_299_cluster(page, counts, non_overlapping_ink=True)
        _assert_e5_variant_controls(page, counts, touch)
    finally:
        page.close()


def test_e5_x_oracle_rejects_a_wrong_plotted_count(
    browser: Any,
    open_page: Any,
    live_server: str,
    e5_variant_source: Any,
) -> None:
    """Comment 299(2): an autoscaled but wrongly plotted count is detected."""
    counts = COMMENT_299_MIXED_COUNTS
    e5_variant_source(counts)
    page = page_for(browser, open_page, "light", viewport={"width": 390, "height": 844})
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _e5_comment_299_x_positions(page, counts)

        # Move only the leftmost symbol one axis interval to the right. The axis
        # and the other observations keep their positions, so the plot now
        # claims the smallest cohort reported the next cohort's count. A test
        # that only compared the marks with each other would still pass.
        page.evaluate(
            """() => {
                const host = document.querySelector('#chart-e5');
                const hb = host.getBoundingClientRect();
                const symbols = [...host.querySelectorAll('svg path')].filter((path) => {
                    const box = path.getBoundingClientRect();
                    return box.width > 2 && box.height > 2 && box.width < 40 && box.height < 40;
                });
                const lines = [...new Set([...host.querySelectorAll('svg path')]
                    .map((path) => path.getBoundingClientRect())
                    .filter((box) => box.width <= 1.5 && box.height > 40)
                    .map((box) => box.left))].sort((first, second) => first - second);
                const interval = lines[1] - lines[0];
                const target = symbols[0];
                const attr = target.getAttribute('transform') || '';
                const match = attr.match(/matrix\\(([^)]+)\\)/);
                const values = match[1].split(',').map(Number);
                values[4] += interval;
                target.setAttribute('transform', `matrix(${values.join(',')})`);
            }"""
        )
        with pytest.raises(AssertionError):
            _e5_comment_299_x_positions(page, counts)

        page.reload(wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _e5_comment_299_x_positions(page, counts)
    finally:
        page.close()


#: Larger nearby clusters named in comment 301: the same analysed count with
#: rates one point apart, plus the six-coincident control that already passed.
COMMENT_301_LARGER_CLUSTERS: tuple[tuple[str, tuple[tuple[int, int], ...]], ...] = (
    (
        "nearby-5",
        ((10, 100), (11, 100), (12, 100), (13, 100), (14, 100)),
    ),
    (
        "nearby-6",
        ((10, 100), (11, 100), (12, 100), (13, 100), (14, 100), (15, 100)),
    ),
    (
        "nearby-8",
        (
            (10, 100),
            (11, 100),
            (12, 100),
            (13, 100),
            (14, 100),
            (15, 100),
            (16, 100),
            (17, 100),
        ),
    ),
    ("coincident-6-control", ((10, 100),) * 6),
)


def _comment_301_painted_order(count: int) -> list[int]:
    """Raw row index of each painted ordinal for the fixture's two categories.

    `e5_variant_source` puts only raw row 4 in the second indication category, so
    the producer paints rows 1, 2, 3, 5, 6, ... first and row 4 last.
    """
    return [1, 2, 3, *range(5, count + 1), 4]


def _assert_comment_301_controls(
    page: Any, counts: tuple[tuple[int, int], ...], touch: bool
) -> None:
    """Activate every painted ordinal's named control and check its own cohort."""
    order = _comment_301_painted_order(len(counts))
    assert sorted(order) == list(range(1, len(counts) + 1)), order
    for painted, raw in enumerate(order, start=1):
        positive, analyzed = counts[raw - 1]
        _activate_chart_button(page, f"Details point {painted}:", touch)
        pairs = _detail_pairs_by_label(page)
        assert pairs["Trial"] == COINCIDENCE_TRIALS[raw - 1], (painted, raw, pairs)
        assert pairs["ADA x / n"] == f"{positive} / {analyzed}", (painted, raw, pairs)
        assert pairs["ADA frequency at a timepoint"] == f"{100 * positive / analyzed:.2f}%", (
            painted,
            raw,
            pairs,
        )
        assert pairs["Indication"] == _coincidence_category(raw), (painted, raw, pairs)
        _close_chart_detail(page, touch)


@pytest.mark.parametrize(("variant", "counts"), COMMENT_301_LARGER_CLUSTERS)
@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_e5_comment_301_larger_clusters_keep_complete_associations(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    e5_variant_source: Any,
    monkeypatch: pytest.MonkeyPatch,
    variant: str,
    counts: tuple[tuple[int, int], ...],
    profile: str,
    scheme: str,
) -> None:
    """Comment 301(1): larger nearby clusters stay readable and reachable."""
    monkeypatch.setattr(
        f"{__name__}.COINCIDENCE_TRIALS",
        tuple(f"CT{index:04d}" for index in range(1, len(counts) + 1)),
    )
    e5_variant_source(counts)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 390, "height": 844},
    )
    touch = profile != "desktop-chromium"
    non_overlapping_ink = variant == "coincident-6-control"
    ordered_counts = tuple(counts[raw - 1] for raw in _comment_301_painted_order(len(counts)))
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        assert _tag_chart_marks(page, "#chart-e5") == len(counts)
        page.locator("#chart-e5").scroll_into_view_if_needed()

        _assert_e5_comment_299_cluster(
            page, ordered_counts, non_overlapping_ink=non_overlapping_ink
        )
        _assert_comment_301_controls(page, counts, touch)

        # Ordinary reflow (wide, then back) must keep every association readable,
        # crossing-free and reachable.
        page.set_viewport_size({"width": 844, "height": 390})
        _wait_for_chart_reflow(page, "#chart-e5", ".chart-point-label", len(counts))
        _assert_e5_comment_299_cluster(
            page, ordered_counts, non_overlapping_ink=non_overlapping_ink
        )

        page.set_viewport_size({"width": 390, "height": 844})
        _wait_for_chart_reflow(page, "#chart-e5", ".chart-point-label", len(counts))
        assert_no_horizontal_scroll(layout(page), f"comment 301 {variant} reflow at 390 CSS px")
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_e5_comment_299_cluster(
            page, ordered_counts, non_overlapping_ink=non_overlapping_ink
        )
        _assert_comment_301_controls(page, counts, touch)
    finally:
        page.close()


#: Comment 303(2): four distinct cohorts whose analysed counts and ADA rates
#: both differ, so the plotted x positions cannot coincide.
E5_SCALE_COUNTS: tuple[tuple[int, int], ...] = (
    (5, 25),
    (20, 50),
    (45, 75),
    (80, 100),
)

#: The emitted E5 chart initialisation and its plotted-value mapping in the
#: served bundle. The regression reads the numeric scale of the chart instance
#: the page already created and reproduces a plot-only tenfold regression by
#: rewriting the served bytes in the browser only; the committed asset and the
#: production code stay untouched.
E5_SCALE_INIT_ANCHOR = "n=WO(r,null,{renderer:`svg`}),i=o;"
E5_SCALE_VALUES_ANCHOR = "values:n.map(e=>[e.n,e.rate_pct])"


def _serve_e5_scale_entry(page: Any, entry_url: str, state: dict[str, bool]) -> None:
    """Serve the manifest entry with a passive scale observer and optional plot-only mutation.

    `state["tenfold"]` rewrites only the array the E5 scatter plots, so the raw
    rows, the accessible per-point identities and every detail stay unchanged
    while ECharts autoscales its value axis to the wrong plotted counts.
    """

    def handler(route: Any) -> None:
        response = route.fetch()
        text = response.text()
        assert text.count(E5_SCALE_INIT_ANCHOR) == 1, "E5 chart init anchor"
        text = text.replace(
            E5_SCALE_INIT_ANCHOR,
            f"{E5_SCALE_INIT_ANCHOR}window.__idaE5Chart=n;",
        )
        if state["tenfold"]:
            assert text.count(E5_SCALE_VALUES_ANCHOR) == 1, "E5 plotted-value anchor"
            text = text.replace(
                E5_SCALE_VALUES_ANCHOR,
                "values:n.map(e=>[e.n*10,e.rate_pct])",
            )
        route.fulfill(response=response, body=text)

    page.route(f"**{entry_url}", handler)


def _e5_numeric_scale(page: Any, counts: tuple[tuple[int, int], ...]) -> dict[str, Any]:
    """The numeric x domain and pixel mapping of the live chart, read test-locally."""
    return page.evaluate(
        """(counts) => {
            const chart = window.__idaE5Chart;
            if (!chart) throw new Error('the E5 chart instance was not observed');
            const axis = chart.getModel().getComponent('xAxis').axis;
            const extent = axis.scale.getExtent();
            const host = document.querySelector('#chart-e5');
            const svg = host.querySelector('svg');
            const hostBox = host.getBoundingClientRect();
            const svgBox = svg.getBoundingClientRect();
            return {
                extent: [extent[0], extent[1]],
                originX: svgBox.left - hostBox.left,
                originY: svgBox.top - hostBox.top,
                pixels: counts.map((count) => chart.convertToPixel({xAxisIndex: 0}, count)),
            };
        }""",
        [count for _, count in counts],
    )


def _e5_accessibility_identity(page: Any) -> dict[int, tuple[str, int, int, int]]:
    """The rendered per-point identity: trial, timepoint week and exact x / n."""
    aria = page.locator("#chart-e5").get_attribute("aria-label") or ""
    matches = re.findall(r"Point (\d+): (\S+) Week (\d+) (\d+) / (\d+) in ", aria)
    assert matches, aria
    identity: dict[int, tuple[str, int, int, int]] = {}
    for ordinal, trial, week, positive, analyzed in matches:
        identity[int(ordinal)] = (trial, int(week), int(positive), int(analyzed))
    return identity


def _e5_painted_ordinal_by_marker(geometry: dict[str, Any]) -> dict[int, int]:
    """Map each painted symbol position to the ordinal whose leader meets it."""
    by_marker: dict[int, int] = {}
    for leader in geometry["leaders"]:
        endpoint = (leader["endX"], leader["endY"])
        distances = [
            (_distance(endpoint, (marker["centerX"], marker["centerY"])), position)
            for position, marker in enumerate(geometry["markers"])
        ]
        distance, position = min(distances)
        assert distance <= COMMENT_299_MARK_SIZE / 2 + 1.5, (leader, distance)
        ordinal = int(leader["point"])
        assert by_marker.get(position, ordinal) == ordinal, (position, ordinal, by_marker)
        by_marker[position] = ordinal
    assert len(by_marker) == len(geometry["markers"]), (by_marker, geometry["markers"])
    return by_marker


def _assert_e5_plotted_x(page: Any, counts: tuple[tuple[int, int], ...]) -> dict[str, Any]:
    """The x assertion: each raw analysed count plots at the chart's own pixel.

    The expected pixel is `chart.convertToPixel` under the numeric scale the
    chart actually uses, and the expected y comes from the fixture rate and the
    painted 0-100 value span. A marker must sit at that exact painted point, so
    a plot whose counts disagree with the chart's numeric scale fails here.
    """
    observed = _e5_numeric_scale(page, counts)
    geometry = _e5_comment_299_geometry(page)
    horizontal = sorted({round(value, 2) for value in geometry["horizontal"]})
    assert len(horizontal) >= 2, horizontal
    top, bottom = horizontal[0], horizontal[-1]
    matched: dict[int, int] = {}
    for index, (positive, analyzed) in enumerate(counts):
        plotted_x = observed["pixels"][index] + observed["originX"]
        expected_y = bottom - (positive / analyzed) * (bottom - top)
        hits = [
            position
            for position, marker in enumerate(geometry["markers"])
            if abs(marker["centerX"] - plotted_x) <= 1.5
            and abs(marker["centerY"] - expected_y) <= 1.5
        ]
        assert len(hits) == 1, (
            "plotted x",
            analyzed,
            plotted_x,
            expected_y,
            hits,
            geometry["markers"],
        )
        matched[index] = hits[0]
    assert len(set(matched.values())) == len(counts), matched
    return {"observed": observed, "geometry": geometry, "matched": matched}


def _assert_e5_rates_keep_their_y(page: Any, counts: tuple[tuple[int, int], ...]) -> None:
    """Every fixture rate still paints at its own y, so only x may be wrong."""
    geometry = _e5_comment_299_geometry(page)
    horizontal = sorted({round(value, 2) for value in geometry["horizontal"]})
    top, bottom = horizontal[0], horizontal[-1]
    for positive, analyzed in counts:
        expected_y = bottom - (positive / analyzed) * (bottom - top)
        assert any(abs(marker["centerY"] - expected_y) <= 1.5 for marker in geometry["markers"]), (
            expected_y,
            geometry["markers"],
        )


def _assert_e5_plotted_x_identity(
    page: Any, counts: tuple[tuple[int, int], ...], result: dict[str, Any], touch: bool
) -> None:
    """Tie every painted x match through its ordinal to the fixture cohort."""
    by_marker = _e5_painted_ordinal_by_marker(result["geometry"])
    identity = _e5_accessibility_identity(page)
    for index, (positive, analyzed) in enumerate(counts):
        ordinal = by_marker[result["matched"][index]]
        assert identity[ordinal] == (
            COINCIDENCE_TRIALS[index],
            (index + 1) * 4,
            positive,
            analyzed,
        ), (index, ordinal, identity)
        _activate_chart_button(page, f"Details point {ordinal}:", touch)
        pairs = _detail_pairs_by_label(page)
        assert pairs["Trial"] == COINCIDENCE_TRIALS[index], (index, ordinal, pairs)
        assert pairs["ADA x / n"] == f"{positive} / {analyzed}", (index, ordinal, pairs)
        _close_chart_detail(page, touch)


@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_e5_plotted_x_follows_the_numeric_scale_the_chart_uses(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    e5_variant_source: Any,
    profile: str,
    scheme: str,
) -> None:
    """Comment 303(2): raw counts plot against the chart's actual numeric scale."""
    counts = E5_SCALE_COUNTS
    e5_variant_source(counts)
    page = _ac8_page(request, playwright_session, browser, open_page, profile, scheme=scheme)
    touch = profile != "desktop-chromium"
    state = {"tenfold": False}
    _serve_e5_scale_entry(page, therapeutics_entry_url(), state)
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()

        clean = _assert_e5_plotted_x(page, counts)
        assert clean["observed"]["extent"] == [0, max(analyzed for _, analyzed in counts)]
        assert _e5_accessibility_identity(page) == {
            index + 1: (COINCIDENCE_TRIALS[index], (index + 1) * 4, positive, analyzed)
            for index, (positive, analyzed) in enumerate(counts)
        }
        _assert_e5_plotted_x_identity(page, counts, clean, touch)

        # Isolated plot-only regression: the same raw rows, details and
        # accessible identities, with only the scatter's stored counts scaled
        # tenfold and the auto value axis following them.
        state["tenfold"] = True
        page.reload(wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        mutated = _e5_numeric_scale(page, counts)
        assert mutated["extent"] == [0, 10 * max(analyzed for _, analyzed in counts)], mutated
        assert _e5_accessibility_identity(page) == {
            index + 1: (COINCIDENCE_TRIALS[index], (index + 1) * 4, positive, analyzed)
            for index, (positive, analyzed) in enumerate(counts)
        }
        _assert_e5_rates_keep_their_y(page, counts)
        with pytest.raises(AssertionError, match="plotted x"):
            _assert_e5_plotted_x(page, counts)

        # Restoring the served bytes restores the same assertion.
        state["tenfold"] = False
        page.reload(wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_e5_plotted_x(page, counts)
    finally:
        page.close()


def test_e5_x_oracle_rejects_an_incorrect_axis_scale(
    browser: Any,
    open_page: Any,
    live_server: str,
    e5_variant_source: Any,
) -> None:
    """Comment 299(2): a wrongly painted x scale is detected, not presumed."""
    counts = COMMENT_299_MIXED_COUNTS
    e5_variant_source(counts)
    page = page_for(browser, open_page, "light", viewport={"width": 390, "height": 844})
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _e5_comment_299_x_positions(page, counts)

        # Shift every painted x split line by 20 CSS px while the symbols stay
        # put: the rendered numeric scale no longer agrees with the marks, so a
        # correct oracle must reject it even though the marks did not move.
        page.evaluate(
            """() => {
                const host = document.querySelector('#chart-e5');
                for (const path of host.querySelectorAll('svg path')) {
                    const box = path.getBoundingClientRect();
                    if (!(box.width <= 1.5 && box.height > 40)) continue;
                    const attr = path.getAttribute('transform') || '';
                    const match = attr.match(/matrix\\(([^)]+)\\)/);
                    if (match) {
                        const values = match[1].split(',').map(Number);
                        values[4] -= 20;
                        path.setAttribute('transform', `matrix(${values.join(',')})`);
                        continue;
                    }
                    const shift = `translate(-20 0)`;
                    const current = path.getAttribute('transform');
                    path.setAttribute('transform', current ? `${current} ${shift}` : shift);
                }
            }"""
        )
        with pytest.raises(AssertionError):
            _e5_comment_299_x_positions(page, counts)

        page.reload(wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _e5_comment_299_x_positions(page, counts)
    finally:
        page.close()


# ---------------------------------------------------------------------------
# Comment 307/309: the painted leaders of distinct E5 associations must not
# cross in their interiors or overlap along any positive length. These checks
# read only the painted leader segments, so they are independent of the
# leader-to-marker and leader-to-label checks. The only permitted contact is a
# genuine shared endpoint: an intersection that is an endpoint of *both*
# painted segments. Nothing else is exempt - not a contact a few hundredths of
# a pixel from an end, not a T-junction, not a collinear run that starts at a
# shared endpoint. Only numerical roundoff is allowed, never a behavioural
# share of the segment length.
# ---------------------------------------------------------------------------

#: Comment 307's named four-point case, served through the real producer.
COMMENT_307_FOUR_POINT: tuple[tuple[int, int], ...] = (
    (0, 100),
    (1, 100),
    (2, 100),
    (3, 100),
)

#: Comment 309's near-end case: the same dense cluster high on the value axis.
COMMENT_307_NEAR_END: tuple[tuple[int, int], ...] = (
    (96, 100),
    (97, 100),
    (98, 100),
    (99, 100),
)

#: Four coincident observations: their painted leaders genuinely share endpoints.
COMMENT_307_SHARED_ENDPOINT_CONTROL: tuple[tuple[int, int], ...] = ((10, 100),) * 4

#: Painted-layout roundoff, in CSS px, of a coordinate read back from the
#: browser. The browser quantizes painted lengths and offsets to its 1/64 px
#: layout unit, so two leaders that genuinely meet one anchor can be
#: reconstructed up to two layout units apart (2/64 px). This is a property of
#: the *reconstruction*, not of the geometry: it is applied only when painted
#: endpoints are read back from the page (`_e5_snap_painted_endpoints`), and only
#: between endpoints that are that close. Exact geometry - the synthetic
#: segments the oracle is checked against - is never rounded.
COMMENT_307_ROUNDOFF = 2 / 64

#: Numerical noise of the contact algebra itself, in CSS px. This is 1e-9 px,
#: not a behavioural tolerance: an exact 0.02 px collinear overlap and a
#: crossing 0.01 px from an end are still violations.
COMMENT_307_EPSILON = 1e-9

#: The painted leader segments the historical `aec85ea` bundle produced for
#: COMMENT_307_FOUR_POINT on the real producer at Pixel/Chromium 390x844/light
#: (358x280 chart). Its leaders 2/4 and 3/4 crossed in their interiors while the
#: older geometry check accepted the whole plot, so these recorded segments stay
#: the sensitivity fixture for the strict oracle. They are committed values, not
#: a historical bundle: the current product must never paint them again.
COMMENT_307_HISTORICAL_LEADERS: tuple[tuple[int, float, float, float, float], ...] = (
    (1, 341.5, 277.0, 350.0, 277.0),
    (2, 346.5, 254.36, 345.0012, 269.3477),
    (3, 336.18, 261.72, 344.9882, 266.713),
    (4, 329.251, 269.0, 349.9873, 259.0859),
)


def _e5_snap_painted_endpoints(leaders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Make painted endpoints that reconstruct one anchor coincide exactly.

    This is reconstruction only: the browser's 1/64 px layout unit can separate
    two leaders that genuinely end on the same painted anchor by up to
    `COMMENT_307_ROUNDOFF`, so endpoints within that roundoff are replaced by
    their common centroid *before* the exact contact predicate runs. Only
    endpoints this close are joined and only painted geometry is passed through
    here; synthetic exact segments are never rounded, so an exact 0.02 px
    overlap or a crossing 0.01 px from an end still fails.
    """
    endpoints: list[tuple[float, float]] = []
    for leader in leaders:
        endpoints.append((leader["startX"], leader["startY"]))
        endpoints.append((leader["endX"], leader["endY"]))
    parent = list(range(len(endpoints)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for first in range(len(endpoints)):
        for second in range(first + 1, len(endpoints)):
            if (
                math.hypot(
                    endpoints[first][0] - endpoints[second][0],
                    endpoints[first][1] - endpoints[second][1],
                )
                <= COMMENT_307_ROUNDOFF
            ):
                first_root, second_root = find(first), find(second)
                if first_root != second_root:
                    parent[second_root] = first_root
    totals: dict[int, list[float]] = {}
    for index, (x, y) in enumerate(endpoints):
        root = find(index)
        totals.setdefault(root, [0.0, 0.0, 0.0])
        totals[root][0] += x
        totals[root][1] += y
        totals[root][2] += 1
    centroids = {
        root: (values[0] / values[2], values[1] / values[2]) for root, values in totals.items()
    }
    snapped: list[dict[str, Any]] = []
    for index, leader in enumerate(leaders):
        start = centroids[find(2 * index)]
        end = centroids[find(2 * index + 1)]
        snapped.append(
            {
                **leader,
                "startX": start[0],
                "startY": start[1],
                "endX": end[0],
                "endY": end[1],
            }
        )
    return snapped


def _e5_painted_geometry(geometry: dict[str, Any]) -> dict[str, Any]:
    """Painted geometry read from the page, with reconstructed anchors exact."""
    return {**geometry, "leaders": _e5_snap_painted_endpoints(geometry["leaders"])}


def _e5_leader_contact(first: dict[str, Any], second: dict[str, Any]) -> dict[str, Any] | None:
    """The painted contact between two distinct leader interiors, or None.

    A contact is permitted only when the intersecting painted point is an
    endpoint of *both* segments. Everything else is a violation: an
    intersection arbitrarily near either end, a T-junction where one leader's
    endpoint lands in another's interior, and a collinear run of positive
    length (including a reversed segment that still shares one endpoint).

    The predicate is exact. `COMMENT_307_EPSILON` is numerical noise of this
    algebra only; browser-read coordinates are fed through the crossing-local
    predicate `_e5_crossing_contacts`, never a distance or overlap allowance
    here.
    """
    return _e5_leader_contact_with(first, second, COMMENT_307_EPSILON)


def _e5_leader_contact_with(
    first: dict[str, Any], second: dict[str, Any], epsilon: float
) -> dict[str, Any] | None:
    first_x, first_y = first["startX"], first["startY"]
    first_dx, first_dy = first["endX"] - first_x, first["endY"] - first_y
    second_x, second_y = second["startX"], second["startY"]
    second_dx, second_dy = second["endX"] - second_x, second["endY"] - second_y
    first_length = math.hypot(first_dx, first_dy)
    second_length = math.hypot(second_dx, second_dy)
    assert first_length > 0 and second_length > 0, (first, second)
    denominator = first_dx * second_dy - first_dy * second_dx
    if abs(denominator) > epsilon * first_length * second_length:
        offset_x, offset_y = second_x - first_x, second_y - first_y
        first_t = (offset_x * second_dy - offset_y * second_dx) / denominator
        second_t = (offset_x * first_dy - offset_y * first_dx) / denominator
        first_pad = epsilon / first_length
        second_pad = epsilon / second_length
        if not (
            -first_pad <= first_t <= 1 + first_pad and -second_pad <= second_t <= 1 + second_pad
        ):
            return None
        point = (first_x + first_t * first_dx, first_y + first_t * first_dy)
        first_ends = ((first_x, first_y), (first["endX"], first["endY"]))
        second_ends = ((second_x, second_y), (second["endX"], second["endY"]))
        ends_first = any(math.hypot(point[0] - u, point[1] - v) <= epsilon for u, v in first_ends)
        ends_second = any(math.hypot(point[0] - u, point[1] - v) <= epsilon for u, v in second_ends)
        if ends_first and ends_second:
            return None
        return {
            "kind": "touch" if ends_first or ends_second else "cross",
            "point": point,
            "first_t": first_t,
            "second_t": second_t,
        }
    # Parallel leaders: only a collinear overlap of positive length is a
    # violation. A single shared painted point is endpoint-only contact.
    distance = abs((second_x - first_x) * first_dy - (second_y - first_y) * first_dx)
    if distance / first_length > epsilon:
        return None
    span_start = ((second_x - first_x) * first_dx + (second_y - first_y) * first_dy) / (
        first_length * first_length
    )
    span_end = (
        (second_x + second_dx - first_x) * first_dx + (second_y + second_dy - first_y) * first_dy
    ) / (first_length * first_length)
    low = max(0.0, min(span_start, span_end))
    high = min(1.0, max(span_start, span_end))
    overlap = (high - low) * first_length
    if overlap <= epsilon:
        return None
    middle = (low + high) / 2
    return {
        "kind": "overlap",
        "point": (first_x + middle * first_dx, first_y + middle * first_dy),
        "overlap": overlap,
    }


def _e5_shared_leader_endpoint_pairs(geometry: dict[str, Any]) -> list[tuple[str, str]]:
    """Pairs of painted leaders that genuinely meet at one painted anchor.

    Record equality alone is not a share: the same paint proof the crossing
    processing uses decides here too, so a matching record over nonidentical
    painted points is never reported as a genuine shared endpoint.
    """
    leaders = geometry["leaders"]
    anchors = _e5_painted_marker_anchors(geometry)
    pairs: list[tuple[str, str]] = []
    for index, first in enumerate(leaders):
        for second in leaders[index + 1 :]:
            shared = _e5_shared_endpoint_pair(first, second)
            if shared is None:
                continue
            if not _e5_shared_endpoint_is_painted(first, shared[0], second, shared[1], anchors):
                continue
            pairs.append((first["point"], second["point"]))
    return pairs


def _e5_leader_crossings(geometry: dict[str, Any]) -> list[dict[str, Any]]:
    """Every painted leader contact that is not a genuine shared endpoint."""
    leaders = geometry["leaders"]
    # Ordinals are numbers, not strings: "10" sorts after "9".
    assert sorted((leader["point"] for leader in leaders), key=int) == [
        str(ordinal) for ordinal in range(1, len(leaders) + 1)
    ], leaders
    for leader in leaders:
        assert leader["display"] != "none" and leader["visibility"] != "hidden", leader
        assert leader["opacity"] > 0.2, leader
        assert leader["width"] >= 2.0, leader
    crossings: list[dict[str, Any]] = []
    for index, first in enumerate(leaders):
        for second in leaders[index + 1 :]:
            contact = _e5_leader_contact(first, second)
            if contact is not None:
                crossings.append(
                    {
                        "first": first["point"],
                        "second": second["point"],
                        **contact,
                    }
                )
    return crossings


def _assert_e5_leaders_do_not_cross(geometry: dict[str, Any]) -> None:
    """The comment-307/309 assertion: distinct association interiors stay apart."""
    crossings = _e5_leader_crossings(geometry)
    assert not crossings, f"E5 leader interiors cross: {crossings}"


#: Exact endpoint identity. Two painted leaders share an anchor only when the
#: producer recorded the *same* endpoint for both; reconstructed coordinates are
#: never merged by proximity, so a 0.001 px overlap or near-end contact stays a
#: measured violation. Only numerical noise from the reconstruction is tolerated.
E5_CROSSING_ENDPOINT_NOISE = 1e-9
#: The CSS paint serializer writes a rotation to four decimal places in its
#: serialized unit. Converting both the painted and the recorded direction to
#: degrees makes the comparison independent of leader length: a record that
#: still describes the paint agrees within half of the 4-decimal-degree quantum,
#: while a stale record moved by 0.001 px over a 30 px leader is ~0.0018 deg off.
#: The length is the other serialized paint component; the same record must also
#: agree with the painted length. These are paint-serialization quanta, not
#: behavioural tolerances, and they can only reject a stale record; identity
#: itself is still only ever the identical recorded endpoint of two leaders.
E5_CROSSING_ANGLE_QUANTUM_DEGREES = 5e-5
E5_CROSSING_LENGTH_QUANTUM = 0.02
#: CSS paint serialization writes the inline `left`/`top`/`width` positions and
#: the rotation with a bounded number of decimals, so a reconstructed painted
#: endpoint differs from the exact producer record by up to this much in CSS px.
#: Measured real-leader reconstruction error is under 6e-4 px (a 406 px leader is
#: 5.2e-4 px off); Chromium's 3-decimal CSSOM is the coarsest engine, so this
#: bound cannot disguise a stale record. A recorded endpoint beyond it (the
#: review-84 variants disagree by 1e-2 px; the comment-318 subpixel variants by
#: 1.4e-3 px) is unresolved identity, never a shared endpoint and never
#: substituted by the recorded coordinate.
E5_CROSSING_ENDPOINT_QUANTUM = 0.001
#: A recorded endpoint that disagrees with its painted point beyond CSS paint
#: serialization precision has unresolved identity: it is never a shared
#: endpoint and its recorded coordinate is never substituted for the painted one.
E5_CROSSING_UNRESOLVED_IDENTITY = "!unresolved"


def _e5_crossing_geometry(page: Any) -> dict[str, Any]:
    """Dedicated reader for the crossing checks: actual drawn leader geometry.

    Every leader is measured from the rectangle the browser actually painted
    and the used transform of that element, in the chart's common CSS-pixel
    space. Endpoints are never reconstructed from inline style declarations,
    snapped, merged or replaced by a stored coordinate; the recorded anchors
    are kept only as provenance. Spec 005 revision 4 classifies these measured
    segments, so a style-derived reconstruction is not evidence of the paint.
    """
    return page.evaluate(
        r"""([angleQuantum, lengthQuantum, endpointQuantum]) => {
            const host = document.querySelector('#chart-e5');
            const hb = host.getBoundingClientRect();
            const rel = (box) => ({
                left: box.left - hb.left,
                top: box.top - hb.top,
                right: box.right - hb.left,
                bottom: box.bottom - hb.top,
            });
            const paths = [...host.querySelectorAll('svg path')]
                .map((node) => node.getBoundingClientRect());
            const markers = [];
            for (const box of paths) {
                if (box.width > 2 && box.height > 2 && box.width < 40 && box.height < 40) {
                    markers.push({
                        ...rel(box),
                        centerX: box.left + box.width / 2 - hb.left,
                        centerY: box.top + box.height / 2 - hb.top,
                    });
                }
            }
            const labels = [...host.querySelectorAll('.chart-point-label')].map((node) => {
                const style = getComputedStyle(node);
                return {
                    text: node.textContent || '',
                    ...rel(node.getBoundingClientRect()),
                    display: style.display,
                    visibility: style.visibility,
                };
            });
            const leaders = [...host.querySelectorAll('.chart-point-leader')].map((node) => {
                const style = getComputedStyle(node);
                const box = node.getBoundingClientRect();
                const matrix = style.transform === 'none'
                    ? new DOMMatrix()
                    : new DOMMatrix(style.transform);
                const scale = Math.hypot(matrix.a, matrix.b) || 1;
                const angle = Math.atan2(matrix.b, matrix.a);
                const usedWidth = parseFloat(style.width);
                const usedHeight = parseFloat(style.height);
                const width = Number.isFinite(usedWidth) ? usedWidth : 0;
                const height = Number.isFinite(usedHeight) ? usedHeight : 0;
                // The drawn element is a width x height box rotated about its
                // transform origin. Its painted rectangle's centre is the
                // centre of that box, so the two painted segment endpoints are
                // recovered from the actual rect plus the used transform.
                const centreX = box.left + box.width / 2 - hb.left;
                const centreY = box.top + box.height / 2 - hb.top;
                const cos = Math.cos(angle);
                const sin = Math.sin(angle);
                const halfWidth = (width * scale) / 2;
                const halfHeight = (height * scale) / 2;
                const startX = centreX - (cos * halfWidth - sin * halfHeight);
                const startY = centreY - (sin * halfWidth + cos * halfHeight);
                const endX = centreX + (cos * halfWidth + sin * halfHeight);
                const endY = centreY + (sin * halfWidth - cos * halfHeight);
                const paintedDegrees = (angle * 180) / Math.PI;
                const parseRecorded = (raw) => {
                    if (!raw) return null;
                    const parts = raw.split(',');
                    if (parts.length !== 2) return null;
                    const x = Number(parts[0]);
                    const y = Number(parts[1]);
                    return Number.isFinite(x) && Number.isFinite(y) ? { x, y } : null;
                };
                const describes = (recorded, px, py) =>
                    recorded !== null &&
                    Math.hypot(recorded.x - px, recorded.y - py) <= endpointQuantum;
                const from = parseRecorded(node.dataset.leaderFrom);
                const to = parseRecorded(node.dataset.leaderTo);
                const startKey = describes(from, startX, startY)
                    ? node.dataset.leaderFrom
                    : '!unresolved';
                let endKey = '!unresolved';
                if (to !== null && from !== null && startKey !== '!unresolved') {
                    const recordedDX = to.x - from.x;
                    const recordedDY = to.y - from.y;
                    const recordedLength = Math.hypot(recordedDX, recordedDY);
                    if (recordedLength > 1e-9 && width > 1e-9) {
                        const recordedDegrees =
                            (Math.atan2(recordedDY, recordedDX) * 180) / Math.PI;
                        const difference = Math.abs(
                            ((recordedDegrees - paintedDegrees) % 360 + 540) % 360 - 180
                        );
                        if (
                            difference <= angleQuantum &&
                            Math.abs(recordedLength - width) <= lengthQuantum &&
                            describes(to, endX, endY)
                        ) {
                            endKey = node.dataset.leaderTo;
                        }
                    }
                }
                return {
                    point: node.dataset.point || '',
                    startX,
                    startY,
                    endX,
                    endY,
                    startKey,
                    endKey,
                    startRaw: node.dataset.leaderFrom || '',
                    endRaw: node.dataset.leaderTo || '',
                    width: width * scale,
                    drawnWidth: box.width,
                    drawnHeight: box.height,
                    transformOrigin: style.transformOrigin,
                    opacity: Number(style.opacity),
                    display: style.display,
                    visibility: style.visibility,
                };
            });
            return {
                width: hb.width, height: hb.height,
                markers, labels, leaders,
            };
        }""",
        [
            E5_CROSSING_ANGLE_QUANTUM_DEGREES,
            E5_CROSSING_LENGTH_QUANTUM,
            E5_CROSSING_ENDPOINT_QUANTUM,
        ],
    )


def _e5_endpoint_identity(leader: dict[str, Any], end: str) -> tuple[Any, ...]:
    """Exact recorded identity of one painted endpoint.

    The producer records the anchor coordinate of each painted end in
    `leaderFrom` / `leaderTo`. Two leaders share an endpoint only when that
    recorded identity is identical; reconstruction noise never creates one.
    Synthetic segments without recorded identities use their exact coordinates.
    """
    key = leader.get(f"{end}Key")
    if key is not None:
        if key == E5_CROSSING_UNRESOLVED_IDENTITY:
            # Unresolved identity never equals another identity - not even
            # another unresolved one - so it can never be shared.
            return (
                "unresolved",
                leader.get("point", ""),
                end,
                leader[f"{end}X"],
                leader[f"{end}Y"],
            )
        return ("key", key)
    return ("point", leader[f"{end}X"], leader[f"{end}Y"])


def _e5_identity_coordinates(identity: tuple[Any, ...]) -> tuple[float, float] | None:
    """The exact coordinate an endpoint identity names, when it names one."""
    if identity[0] == "point":
        return (float(identity[1]), float(identity[2]))
    try:
        x_text, y_text = str(identity[1]).split(",")
        return (float(x_text), float(y_text))
    except (ValueError, TypeError):
        return None


def _e5_shared_endpoint_pair(
    first: dict[str, Any], second: dict[str, Any]
) -> tuple[str, str] | None:
    """The one endpoint pair the producer recorded as the same anchor, if any."""
    for first_end in ("start", "end"):
        for second_end in ("start", "end"):
            if _e5_endpoint_identity(first, first_end) == _e5_endpoint_identity(second, second_end):
                return (first_end, second_end)
    return None


def _e5_painted_endpoints_identical(
    first: dict[str, Any],
    first_end: str,
    second: dict[str, Any],
    second_end: str,
) -> bool:
    """True only when the two *painted* endpoints are the same point.

    The only allowance is the ``E5_CROSSING_ENDPOINT_NOISE`` roundoff of the
    subtraction itself, never a CSS-pixel distance.
    """
    return (
        math.hypot(
            first[f"{first_end}X"] - second[f"{second_end}X"],
            first[f"{first_end}Y"] - second[f"{second_end}Y"],
        )
        <= E5_CROSSING_ENDPOINT_NOISE
    )


def _e5_painted_marker_anchors(geometry: dict[str, Any]) -> tuple[tuple[float, float], ...]:
    """The painted marker centres a painted leader can genuinely reach."""
    return tuple(
        (float(marker["centerX"]), float(marker["centerY"]))
        for marker in geometry.get("markers", ())
    )


def _e5_shared_painted_marker(
    first: dict[str, Any],
    second: dict[str, Any],
    anchors: tuple[tuple[float, float], ...],
) -> bool:
    """True when both painted ends land on one and the same painted marker.

    A reconstructed end can differ from the exact producer anchor by up to the
    CSS paint serialization quantum, so two ends that genuinely share the anchor
    are never bit-identical coordinates. The proof here is the painted marker
    itself: the producer anchors both painted ends on that mark, which the
    extraction measures independently. One end near a marker and the other near
    another is two different painted points, and no distance between the two
    leader ends is ever used as proof.
    """
    for anchor_x, anchor_y in anchors:
        if all(
            math.hypot(leader["endX"] - anchor_x, leader["endY"] - anchor_y)
            <= E5_CROSSING_ENDPOINT_QUANTUM
            for leader in (first, second)
        ):
            return True
    return False


def _e5_shared_endpoint_is_painted(
    first: dict[str, Any],
    first_end: str,
    second: dict[str, Any],
    second_end: str,
    anchors: tuple[tuple[float, float], ...] = (),
) -> bool:
    """Whether the paint itself demonstrates the anchor the records share.

    A painted *start* is the serialized inline position of the recorded anchor
    itself, with no reconstruction: the producer paints a genuine share with the
    identical inline position, so two painted starts that differ are two
    different painted points, never paint roundoff. A matching record over a
    nonidentical painted start is therefore no proof of sharing and cannot hide
    a measured interior crossing.

    A painted *end* is reconstructed from the serialized
    left/top/width/rotation, so two genuine shares are not bit-identical. The
    paint still has to demonstrate the share: either the serialized points are
    identical, or both painted ends land on the same painted marker the producer
    anchors them to. A matching recorded end that does neither is no shared
    anchor and cannot suppress a measured crossing.
    """
    if "start" in (first_end, second_end):
        return _e5_painted_endpoints_identical(first, first_end, second, second_end)
    if _e5_painted_endpoints_identical(first, first_end, second, second_end):
        return True
    return _e5_shared_painted_marker(first, second, anchors)


def _e5_unresolved_shared_endpoint(
    first: dict[str, Any], second: dict[str, Any]
) -> tuple[float, float] | None:
    """A painted point two leaders meet at without one demonstrable identity.

    Only two endpoints that the paint records as the *same* anchor may meet.
    Two painted endpoints that coincide exactly but carry different or
    unresolved recorded identities are an unresolved boundary, never a shared
    endpoint.
    """
    for first_end in ("start", "end"):
        for second_end in ("start", "end"):
            first_x, first_y = first[f"{first_end}X"], first[f"{first_end}Y"]
            second_x, second_y = second[f"{second_end}X"], second[f"{second_end}Y"]
            if math.hypot(first_x - second_x, first_y - second_y) > E5_CROSSING_ENDPOINT_NOISE:
                continue
            if _e5_endpoint_identity(first, first_end) != _e5_endpoint_identity(second, second_end):
                return (first_x, first_y)
    return None


#: Spec 005 revision 4, in CSS px: an interior crossing is tolerated when its
#: intersection is at most 1 CSS px (Euclidean) from at least one endpoint of
#: either measured segment; a collinear overlap is tolerated up to 1 CSS px of
#: overlap length. Both bounds are inclusive. This is the frozen behavioural
#: rule, not numerical noise, and no endpoint identity or proximity exemption
#: exists alongside it.
E5_REV4_CONTACT_TOLERANCE = 1.0
#: Numeric quantum of the measured paint, in CSS px: the browser lays painted
#: boxes out on a 1/64 px unit, so a measured segment endpoint can sit up to
#: this far from the exact injected coordinate. It is used only to decide
#: whether a measured intersection lies on both measured segments; it is not the
#: revision-4 crossing allowance.
E5_REV4_PAINT_QUANTUM = 0.001
#: Numerical noise of the measurement algebra only.
E5_REV4_MEASUREMENT_NOISE = 1e-9


def _e5_measured_segment_contact(
    first: dict[str, Any], second: dict[str, Any]
) -> dict[str, Any] | None:
    """The measured contact between two leaders, before classification.

    Works on the actually drawn segments in chart-local CSS px. A contact that
    lands on an endpoint is returned like any other measured contact: identity
    and proximity never decide whether a contact exists. The revision-4 rule is
    applied only by `_e5_classify_contact`.
    """
    first_x, first_y = first["startX"], first["startY"]
    first_dx, first_dy = first["endX"] - first_x, first["endY"] - first_y
    second_x, second_y = second["startX"], second["startY"]
    second_dx, second_dy = second["endX"] - second_x, second["endY"] - second_y
    first_length = math.hypot(first_dx, first_dy)
    second_length = math.hypot(second_dx, second_dy)
    assert first_length > 0 and second_length > 0, (first, second)
    denominator = first_dx * second_dy - first_dy * second_dx
    if abs(denominator) > E5_REV4_MEASUREMENT_NOISE * first_length * second_length:
        offset_x, offset_y = second_x - first_x, second_y - first_y
        first_t = (offset_x * second_dy - offset_y * second_dx) / denominator
        second_t = (offset_x * first_dy - offset_y * first_dx) / denominator
        first_pad = (E5_REV4_CONTACT_TOLERANCE + E5_REV4_PAINT_QUANTUM) / first_length
        second_pad = (E5_REV4_CONTACT_TOLERANCE + E5_REV4_PAINT_QUANTUM) / second_length
        if not (
            -first_pad <= first_t <= 1 + first_pad and -second_pad <= second_t <= 1 + second_pad
        ):
            return None
        point = (first_x + first_t * first_dx, first_y + first_t * first_dy)
        return {
            "kind": "cross",
            "point": point,
            "first_t": first_t,
            "second_t": second_t,
        }
    # Parallel leaders: only a collinear run of positive length touches.
    distance = abs((second_x - first_x) * first_dy - (second_y - first_y) * first_dx)
    if distance / first_length > E5_REV4_PAINT_QUANTUM:
        return None
    span_start = ((second_x - first_x) * first_dx + (second_y - first_y) * first_dy) / (
        first_length * first_length
    )
    span_end = (
        (second_x + second_dx - first_x) * first_dx + (second_y + second_dy - first_y) * first_dy
    ) / (first_length * first_length)
    low = max(0.0, min(span_start, span_end))
    high = min(1.0, max(span_start, span_end))
    overlap = (high - low) * first_length
    if overlap <= E5_REV4_MEASUREMENT_NOISE:
        return None
    middle = (low + high) / 2
    return {
        "kind": "overlap",
        "point": (first_x + middle * first_dx, first_y + middle * first_dy),
        "overlap": overlap,
    }


def _e5_classify_contact(
    contact: dict[str, Any], first: dict[str, Any], second: dict[str, Any]
) -> dict[str, Any]:
    """Attach the measured quantity and the revision-4 verdict to one contact."""
    if contact["kind"] == "overlap":
        contact["measure"] = "overlap-length"
        contact["measurement"] = float(contact["overlap"])
    else:
        point_x, point_y = contact["point"]
        contact["measure"] = "endpoint-distance"
        contact["measurement"] = min(
            math.hypot(point_x - leader[axis_x], point_y - leader[axis_y])
            for leader in (first, second)
            for axis_x, axis_y in (("startX", "startY"), ("endX", "endY"))
        )
    contact["tolerated"] = (
        contact["measurement"] <= E5_REV4_CONTACT_TOLERANCE + E5_REV4_MEASUREMENT_NOISE
    )
    return contact


def _e5_measured_contacts(geometry: dict[str, Any]) -> list[dict[str, Any]]:
    """Every measured leader contact, kept before the revision-4 classification.

    The list carries tolerated and violating contacts alike, each with its
    measured quantity and verdict, so the rule is applied to preserved evidence
    instead of replacing it.
    """
    leaders = geometry["leaders"]
    assert sorted((leader["point"] for leader in leaders), key=int) == [
        str(ordinal) for ordinal in range(1, len(leaders) + 1)
    ], leaders
    for leader in leaders:
        assert leader["display"] != "none" and leader["visibility"] != "hidden", leader
        assert leader["opacity"] > 0.2, leader
        assert leader["width"] >= 2.0, leader
    contacts: list[dict[str, Any]] = []
    for index, first in enumerate(leaders):
        for second in leaders[index + 1 :]:
            contact = _e5_measured_segment_contact(first, second)
            if contact is None:
                continue
            contacts.append(
                {
                    "first": first["point"],
                    "second": second["point"],
                    **_e5_classify_contact(contact, first, second),
                }
            )
    return contacts


def _e5_crossing_contacts(geometry: dict[str, Any]) -> list[dict[str, Any]]:
    """The measured contacts that revision 4 does not tolerate."""
    return [contact for contact in _e5_measured_contacts(geometry) if not contact["tolerated"]]


def _e5_crossing_contact(first: dict[str, Any], second: dict[str, Any]) -> dict[str, Any] | None:
    """The measured, classified contact between two leaders, or None."""
    contact = _e5_measured_segment_contact(first, second)
    if contact is None:
        return None
    return _e5_classify_contact(contact, first, second)


def _assert_e5_crossing_geometry_clean(geometry: dict[str, Any]) -> None:
    """The browser crossing regressions' final assertion on measured geometry."""
    crossings = _e5_crossing_contacts(geometry)
    assert not crossings, f"E5 leader interiors cross: {crossings}"


def _assert_e5_crossing_clean(page: Any) -> dict[str, Any]:
    """Read and assert the current painted E5 crossing geometry for one page."""
    geometry = _e5_crossing_geometry(page)
    _assert_e5_crossing_geometry_clean(geometry)
    return geometry


def _e5_leader(
    start_x: float, start_y: float, end_x: float, end_y: float, point: str = "1"
) -> dict[str, Any]:
    """A synthetic painted leader with the fields the geometry reader returns."""
    return {
        "point": point,
        "startX": start_x,
        "startY": start_y,
        "endX": end_x,
        "endY": end_y,
        "width": math.hypot(end_x - start_x, end_y - start_y),
        "opacity": 1.0,
        "display": "inline",
        "visibility": "visible",
    }


def _inject_e5_leader_crossing(
    page: Any, geometry: dict[str, Any], redirected: str, target: str
) -> tuple[float, float]:
    """Redirect one painted leader across another's middle, test-locally only.

    The mutation changes only the painted leader element; the fixture, the
    producer and the committed application stay untouched. It is used to prove
    the crossing assertion rejects an interior crossing while the other leaders
    keep their genuine shared endpoints.
    """
    crossed = next(item for item in geometry["leaders"] if item["point"] == target)
    middle_x = (crossed["startX"] + crossed["endX"]) / 2
    middle_y = (crossed["startY"] + crossed["endY"]) / 2
    delta_x = crossed["endX"] - crossed["startX"]
    delta_y = crossed["endY"] - crossed["startY"]
    length = math.hypot(delta_x, delta_y)
    assert length > 4, crossed
    normal_x, normal_y = delta_y / length, -delta_x / length
    half = 25.0
    start = [middle_x - normal_x * half, middle_y - normal_y * half]
    end = [middle_x + normal_x * half, middle_y + normal_y * half]
    angle = math.atan2(end[1] - start[1], end[0] - start[0])
    page.evaluate(
        """([point, start, angle]) => {
            const node = document.querySelector(
                `#chart-e5 .chart-point-leader[data-point="${point}"]`
            );
            node.style.left = `${start[0]}px`;
            node.style.top = `${start[1]}px`;
            node.style.width = '50px';
            node.style.transform = `rotate(${angle}rad)`;
        }""",
        [redirected, start, angle],
    )
    return (middle_x, middle_y)


def test_e5_comment_307_strict_oracle_rejects_near_end_and_overlap_paints() -> None:
    """Comment 309: the strict oracle itself, on dedicated synthetic segments.

    A 200 CSS px painted segment is contacted at its exact midpoint, 2 px from
    its start (x=2) and 2 px from its end (x=198). Every one of those contacts
    is a violation, however close to an end it sits, because none of them is a
    genuine shared endpoint. Endpoint-only contact passes; a collinear run of
    3 px fails, including a reversed segment that shares one endpoint; and a
    shared endpoint never exempts a separate intersection.
    """
    base = _e5_leader(0.0, 0.0, 200.0, 0.0)

    midpoint = _e5_leader_contact(base, _e5_leader(100.0, -10.0, 100.0, 10.0, "2"))
    assert midpoint is not None and midpoint["kind"] == "cross", midpoint
    assert math.hypot(midpoint["point"][0] - 100.0, midpoint["point"][1]) <= 1e-9

    near_start = _e5_leader_contact(base, _e5_leader(2.0, -10.0, 2.0, 10.0, "2"))
    assert near_start is not None, "a crossing 2 px from the start is not a shared endpoint"
    assert math.hypot(near_start["point"][0] - 2.0, near_start["point"][1]) <= 1e-9

    near_end = _e5_leader_contact(base, _e5_leader(198.0, -10.0, 198.0, 10.0, "2"))
    assert near_end is not None, "a crossing 2 px from the end is not a shared endpoint"
    assert math.hypot(near_end["point"][0] - 198.0, near_end["point"][1]) <= 1e-9

    overlap = _e5_leader_contact(base, _e5_leader(50.0, 0.0, 53.0, 0.0, "2"))
    assert overlap is not None and overlap["kind"] == "overlap", overlap
    assert abs(overlap["overlap"] - 3.0) <= 1e-9, overlap

    reversed_overlap = _e5_leader_contact(base, _e5_leader(200.0, 0.0, 197.0, 0.0, "2"))
    assert reversed_overlap is not None and reversed_overlap["kind"] == "overlap", reversed_overlap
    assert abs(reversed_overlap["overlap"] - 3.0) <= 1e-9, reversed_overlap

    # Endpoint-only contact passes, from either segment's end.
    assert _e5_leader_contact(base, _e5_leader(200.0, 0.0, 200.0, 20.0, "2")) is None
    assert _e5_leader_contact(base, _e5_leader(0.0, 0.0, 0.0, -20.0, "2")) is None
    assert _e5_leader_contact(base, _e5_leader(200.0, 5.0, 180.0, 5.0, "2")) is None

    # A T-junction is not a shared endpoint: one leader ends inside another.
    junction = _e5_leader_contact(base, _e5_leader(120.0, 0.0, 120.0, 20.0, "2"))
    assert junction is not None and junction["kind"] == "touch", junction

    # Numerically identical shared endpoints are permitted, and a segment that
    # shares an endpoint but runs collinearly away from it is still an overlap.
    shared = _e5_leader_contact(base, _e5_leader(0.0, 0.0, 40.0, 30.0, "2"))
    assert shared is None, shared
    shared_run = _e5_leader_contact(base, _e5_leader(0.0, 0.0, 5.0, 0.0, "2"))
    assert shared_run is not None and shared_run["kind"] == "overlap", shared_run


def test_e5_comment_314_crossing_pipeline_tolerates_sub_pixel_contacts() -> None:
    """Comment 314 / spec revision 4: sub-1-px contacts stay measured and tolerated.

    The reviewer's two counterexamples - a 0.02 px collinear overlap and a
    crossing 0.01 px from an end - travel through the same processing and final
    assertion the browser crossing regressions use (`_e5_measured_contacts`,
    `_e5_crossing_contacts` and `_assert_e5_crossing_geometry_clean`). Under
    revision 4 both are inside the inclusive 1 CSS px allowance, so the contact
    is still reported with its measured quantity, is classified as tolerated,
    and the plot is clean. A contact beyond the allowance is still a violation,
    and a genuine single shared endpoint is a measured, tolerated contact. The
    superseded snapping pipeline still discards the measured contact.
    """
    base = _e5_leader(0.0, 0.0, 200.0, 0.0)
    overlap = _e5_leader(199.98, 0.0, 300.0, 0.0, "2")
    near_end = _e5_leader(199.99, -3.0, 199.99, 0.01, "2")

    expected = {"overlap": ("overlap-length", 0.02), "near-end": ("endpoint-distance", 0.01)}
    for label, second in (("overlap", overlap), ("near-end", near_end)):
        measured = _e5_measured_contacts({"leaders": [base, second]})
        assert len(measured) == 1, (label, measured)
        contact = measured[0]
        assert contact["measure"] == expected[label][0], (label, contact)
        assert abs(contact["measurement"] - expected[label][1]) <= 1e-6, (label, contact)
        assert contact["tolerated"] is True, (label, contact)
        assert _e5_crossing_contacts({"leaders": [base, second]}) == [], label
        _assert_e5_crossing_geometry_clean({"leaders": [base, second]})
        # The old pipeline snapped the distinct endpoints together and lost the
        # very same measured contact: that is the evidence gap comment 314 asks
        # this control to close.
        assert _e5_leader_crossings(_e5_painted_geometry({"leaders": [base, second]})) == [], label

    # A measured contact beyond the 1 CSS px allowance is still a violation.
    far = _e5_leader(120.0, -20.0, 120.0, 20.0, "2")
    violations = _e5_crossing_contacts({"leaders": [base, far]})
    assert len(violations) == 1, violations
    assert violations[0]["measure"] == "endpoint-distance", violations
    assert violations[0]["measurement"] > E5_REV4_CONTACT_TOLERANCE, violations
    with pytest.raises(AssertionError, match="E5 leader interiors cross"):
        _assert_e5_crossing_geometry_clean({"leaders": [base, far]})

    # A genuine single shared endpoint is a measured, tolerated contact.
    shared = _e5_leader(0.0, 0.0, 0.0, 60.0, "2")
    shared_contacts = _e5_measured_contacts({"leaders": [base, shared]})
    assert len(shared_contacts) == 1, shared_contacts
    assert shared_contacts[0]["tolerated"] is True, shared_contacts
    assert _e5_crossing_contacts({"leaders": [base, shared]}) == []


def test_e5_comment_307_strict_oracle_rejects_the_historical_four_point_paint() -> None:
    """Comment 309: the oracle still rejects the historical aec85ea crossings.

    The recorded historical painted segments crossed at leaders 2/4 and 3/4
    while the older geometry check accepted the plot. Both must be rejected
    here, at the recorded intersection points.
    """
    leaders = [
        _e5_leader(start_x, start_y, end_x, end_y, str(point))
        for point, start_x, start_y, end_x, end_y in COMMENT_307_HISTORICAL_LEADERS
    ]
    crossings = _e5_leader_crossings({"leaders": leaders})
    pairs = {frozenset((entry["first"], entry["second"])): entry for entry in crossings}
    assert frozenset(("2", "4")) in pairs, crossings
    assert frozenset(("3", "4")) in pairs, crossings
    assert (
        math.hypot(
            pairs[frozenset(("2", "4"))]["point"][0] - 345.83,
            pairs[frozenset(("2", "4"))]["point"][1] - 261.07,
        )
        <= 0.05
    ), pairs
    assert (
        math.hypot(
            pairs[frozenset(("3", "4"))]["point"][0] - 339.98,
            pairs[frozenset(("3", "4"))]["point"][1] - 263.87,
        )
        <= 0.05
    ), pairs
    # Spec 005 revision 4: both crossings are far from every endpoint, so they
    # remain violations of the measured 1 CSS px rule, through the same
    # processing and final assertion the browser regressions use.
    contacts = {
        frozenset((contact["first"], contact["second"])): contact
        for contact in _e5_crossing_contacts({"leaders": leaders})
    }
    assert frozenset(("2", "4")) in contacts, contacts
    assert frozenset(("3", "4")) in contacts, contacts
    assert all(
        contact["measure"] == "endpoint-distance"
        and contact["measurement"] > E5_REV4_CONTACT_TOLERANCE
        for contact in contacts.values()
    ), contacts
    with pytest.raises(AssertionError, match="E5 leader interiors cross"):
        _assert_e5_crossing_geometry_clean({"leaders": leaders})
    with pytest.raises(AssertionError, match="E5 leader interiors cross"):
        _assert_e5_leaders_do_not_cross({"leaders": leaders})


@pytest.mark.parametrize(
    ("variant", "counts"),
    (("four-point", COMMENT_307_FOUR_POINT), ("near-end", COMMENT_307_NEAR_END)),
)
@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_e5_comment_307_leader_interiors_do_not_cross(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    e5_variant_source: Any,
    variant: str,
    counts: tuple[tuple[int, int], ...],
    profile: str,
    scheme: str,
) -> None:
    """Comment 307/309: dense clusters paint separate, uncrossed leaders."""
    e5_variant_source(counts)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 390, "height": 844},
    )
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        assert _tag_chart_marks(page, "#chart-e5") == len(counts)
        page.locator("#chart-e5").scroll_into_view_if_needed()

        # The clean plot is the passing control for the existing checks, and its
        # painted leader interiors are separate for the new independent check.
        geometry = _assert_e5_comment_299_cluster(page, counts, non_overlapping_ink=False)
        assert len(geometry["leaders"]) == len(counts)
        _assert_e5_crossing_clean(page)

        # Ordinary reflow (wide, then back) must repaint uncrossed leaders.
        page.set_viewport_size({"width": 844, "height": 390})
        _wait_for_chart_reflow(page, "#chart-e5", ".chart-point-label", len(counts))
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_e5_crossing_clean(page)

        page.set_viewport_size({"width": 390, "height": 844})
        _wait_for_chart_reflow(page, "#chart-e5", ".chart-point-label", len(counts))
        assert_no_horizontal_scroll(layout(page), f"comment 307 {variant} reflow at 390 CSS px")
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_e5_crossing_clean(page)
    finally:
        page.close()


@pytest.mark.parametrize(("variant", "counts"), COMMENT_301_LARGER_CLUSTERS)
@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_e5_comment_307_larger_clusters_keep_uncrossed_leader_interiors(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    e5_variant_source: Any,
    monkeypatch: pytest.MonkeyPatch,
    variant: str,
    counts: tuple[tuple[int, int], ...],
    profile: str,
    scheme: str,
) -> None:
    """Comment 307/309: representative larger clusters stay crossing-free too."""
    monkeypatch.setattr(
        f"{__name__}.COINCIDENCE_TRIALS",
        tuple(f"CT{index:04d}" for index in range(1, len(counts) + 1)),
    )
    e5_variant_source(counts)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 390, "height": 844},
    )
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        assert _tag_chart_marks(page, "#chart-e5") == len(counts)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        geometry = _e5_comment_299_geometry(page)
        assert len(geometry["leaders"]) == len(counts), geometry["leaders"]
        _assert_e5_crossing_clean(page)

        page.set_viewport_size({"width": 844, "height": 390})
        _wait_for_chart_reflow(page, "#chart-e5", ".chart-point-label", len(counts))
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_e5_crossing_clean(page)

        page.set_viewport_size({"width": 390, "height": 844})
        _wait_for_chart_reflow(page, "#chart-e5", ".chart-point-label", len(counts))
        assert_no_horizontal_scroll(layout(page), f"comment 307 {variant} reflow at 390 CSS px")
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _assert_e5_crossing_clean(page)
    finally:
        page.close()


@pytest.mark.parametrize("profile", ("desktop-chromium", "pixel7-chromium"))
def test_e5_comment_307_shared_endpoints_are_measured_and_tolerated(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    e5_variant_source: Any,
    profile: str,
) -> None:
    """Comment 307 / revision 4: a shared endpoint is a measured, tolerated contact.

    The four coincident observations paint leaders that genuinely meet at their
    endpoints. Revision 4 keeps those contacts in the report - each measured at
    the layout quantum from an endpoint - and tolerates them, so the plot is
    clean without any identity proof. A separate injected crossing far from every
    endpoint stays a violation, so harmless endpoint contacts cannot hide it.
    """
    counts = COMMENT_307_SHARED_ENDPOINT_CONTROL
    e5_variant_source(counts)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        "light",
        viewport={"width": 390, "height": 844},
    )
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()

        geometry = _e5_crossing_geometry(page)
        measured = _e5_measured_contacts(geometry)
        assert measured, geometry["leaders"]
        assert all(contact["measurement"] <= COMMENT_307_ROUNDOFF for contact in measured), measured
        assert all(contact["tolerated"] is True for contact in measured), measured
        assert _e5_crossing_contacts(geometry) == [], measured
        _assert_e5_crossing_geometry_clean(geometry)

        crossing_point = _inject_e5_leader_crossing(page, geometry, "1", "2")
        mutated = _e5_crossing_geometry(page)
        crossings = _e5_crossing_contacts(mutated)
        matching = [entry for entry in crossings if {entry["first"], entry["second"]} == {"1", "2"}]
        assert matching, crossings
        assert matching[0]["measurement"] > E5_REV4_CONTACT_TOLERANCE, matching
        assert any(
            math.hypot(entry["point"][0] - crossing_point[0], entry["point"][1] - crossing_point[1])
            <= 0.5
            for entry in matching
        ), (matching, crossing_point)
        with pytest.raises(AssertionError, match="E5 leader interiors cross"):
            _assert_e5_crossing_geometry_clean(mutated)
    finally:
        page.close()


# ---------------------------------------------------------------------------
# Comment 312: genuine coincidences, near-but-distinct points and the exact
# crossing guard. The clusters below are produced by the real producer from raw
# rows; the plotted coordinates are the producer's, never the test's.
# ---------------------------------------------------------------------------

#: Near but distinct rates: adjacent tenths of a percent, and a wider spread.
COMMENT_312_NEAR_SEQUENCES: tuple[tuple[str, tuple[tuple[int, int], ...]], ...] = (
    ("adjacent-100-103", ((100, 1000), (101, 1000), (102, 1000), (103, 1000))),
    ("spread-100-110", ((100, 1000), (101, 1000), (105, 1000), (110, 1000))),
)


def _e5_comment_312_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    counts: tuple[tuple[int, int], ...],
) -> Snapshot:
    """Serve one large cluster of distinct real-producer cohort rows."""
    clinical = []
    for point, (x, n) in enumerate(counts, start=1):
        extra = {
            "Trial Arm Timepoint Description": f"Week {point * 4}",
            "Trial External Source": "Clinicaltrials.gov",
            "External Source Identifier": f"NCT{point:08d}",
        }
        if point == 4:
            extra["Disease Indication Category"] = _coincidence_category(point)
        clinical.append(
            _raw_clinical_row(
                point,
                "Coincidemab",
                "PR_K1",
                trial=COINCIDENCE_TRIALS[point - 1],
                arm=f"A{point}",
                x=x,
                n=n,
                start=f"2020-{(point - 1) % 12 + 1:02d}-{point:02d}",
                extra=extra,
            )
        )
    snapshot = _raw_producer_snapshot(tmp_path, clinical, [_raw_therapeutic_row("PR_K1")])
    return _serve_raw_ac8(monkeypatch, snapshot)


def _e5_comment_312_assert_near_ordered(
    page: Any, counts: tuple[tuple[int, int], ...]
) -> dict[str, Any]:
    """Near but distinct observations keep distinct, ordered meeting points."""
    geometry = _assert_e5_comment_299_cluster(page, counts, non_overlapping_ink=False)
    expected = _e5_comment_299_expected(geometry, counts)
    markers = _e5_comment_299_matched_markers(expected, geometry["markers"])
    endpoints = {
        int(leader["point"]): (leader["endX"], leader["endY"]) for leader in geometry["leaders"]
    }
    assert sorted(endpoints) == list(range(1, len(counts) + 1)), endpoints
    centres = {(round(marker["centerX"], 3), round(marker["centerY"], 3)) for marker in markers}
    assert len(centres) == len(counts), markers
    anchors = {(round(x, 3), round(y, 3)) for x, y in endpoints.values()}
    # Distinct observations must not collapse onto one painted anchor because
    # their marks are only subpixel-near.
    assert len(anchors) == len(counts), endpoints
    by_marker = sorted(
        range(1, len(counts) + 1), key=lambda ordinal: markers[ordinal - 1]["centerY"]
    )
    by_anchor = sorted(range(1, len(counts) + 1), key=lambda ordinal: endpoints[ordinal][1])
    assert by_marker == by_anchor, (endpoints, markers)
    for ordinal, marker in enumerate(markers, start=1):
        assert (
            math.hypot(
                endpoints[ordinal][0] - marker["centerX"], endpoints[ordinal][1] - marker["centerY"]
            )
            <= 6.5
        ), (ordinal, endpoints[ordinal], marker)
    crossings = _e5_crossing_contacts(_e5_crossing_geometry(page))
    assert not crossings, crossings
    return geometry


@pytest.mark.parametrize(("variant", "counts"), COMMENT_312_NEAR_SEQUENCES)
@pytest.mark.parametrize("profile", ("desktop-chromium", "pixel7-chromium"))
def test_e5_comment_312_near_but_distinct_points_keep_ordered_associations(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    e5_variant_source: Any,
    monkeypatch: pytest.MonkeyPatch,
    variant: str,
    counts: tuple[tuple[int, int], ...],
    profile: str,
) -> None:
    """Comment 312: subpixel-near rates keep their own ordered association."""
    monkeypatch.setattr(
        f"{__name__}.COINCIDENCE_TRIALS",
        tuple(f"CT{index:04d}" for index in range(1, len(counts) + 1)),
    )
    e5_variant_source(counts)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        "light",
        viewport={"width": 390, "height": 844},
    )
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        assert _tag_chart_marks(page, "#chart-e5") == len(counts)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _e5_comment_312_assert_near_ordered(page, counts)

        page.set_viewport_size({"width": 844, "height": 390})
        _wait_for_chart_reflow(page, "#chart-e5", ".chart-point-label", len(counts))
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _e5_comment_312_assert_near_ordered(page, counts)

        page.set_viewport_size({"width": 390, "height": 844})
        _wait_for_chart_reflow(page, "#chart-e5", ".chart-point-label", len(counts))
        assert_no_horizontal_scroll(layout(page), f"comment 312 {variant} reflow at 390 CSS px")
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _e5_comment_312_assert_near_ordered(page, counts)
    finally:
        page.close()


#: Comment 314: the retained dense near-point case, the inclusive analysed
#: counts 100/1000 through 110/1000 (eleven observations).
COMMENT_314_NEAR_SIZES: tuple[tuple[str, tuple[tuple[int, int], ...]], ...] = (
    ("near-11", tuple((x, 1000) for x in range(100, 111))),
)


def _e5_comment_314_assert_dense_associations(
    page: Any, counts: tuple[tuple[int, int], ...]
) -> dict[str, Any]:
    """Every distinct near observation keeps its own readable association.

    The raw rows all share n = 1000 and increase the analysed count, so the
    fixture-derived reading order is the ordinal order; the painted symbol order
    by value is that same order without reconstructing a scaled axis (which the
    comment-312 axis oracle does for the sparse sequences). Each ordinal's
    leader meets its own distinct symbol centre, no two labels or label/symbol
    pairs overlap, and the measured leaders have no interior crossing or
    positive-length overlap.
    """
    geometry = _e5_comment_299_geometry(page)
    labels = geometry["labels"]
    markers = geometry["markers"]
    assert [label["text"] for label in labels] == [
        str(ordinal) for ordinal in range(1, len(counts) + 1)
    ], labels
    for label in labels:
        assert label["display"] != "none" and label["visibility"] != "hidden", label
        assert label["left"] >= -0.5 and label["right"] <= geometry["width"] + 0.5, label
        assert label["top"] >= -0.5 and label["bottom"] <= geometry["height"] + 0.5, label
    for index, first in enumerate(labels):
        for second in labels[index + 1 :]:
            assert not _point_box_overlaps(first, second), (first, second)
    for label in labels:
        for marker in markers:
            assert not _point_box_overlaps(label, marker), (label, marker)
    assert len(markers) == len(counts), markers

    # Increasing analysed count at fixed n is increasing ADA rate; the painted
    # symbols are the fixture rows, so each leader must meet one of them.
    crossing_geometry = _e5_crossing_geometry(page)
    leaders = crossing_geometry["leaders"]
    assert len(leaders) == len(counts), leaders
    endpoints: dict[int, tuple[float, float]] = {}
    for leader in leaders:
        ordinal = int(leader["point"])
        label = labels[ordinal - 1]
        reach = math.hypot(
            max(label["left"] - leader["startX"], 0, leader["startX"] - label["right"]),
            max(label["top"] - leader["startY"], 0, leader["startY"] - label["bottom"]),
        )
        assert reach <= 2.0, (ordinal, leader, label)
        endpoints[ordinal] = (leader["endX"], leader["endY"])
    assert sorted(endpoints) == list(range(1, len(counts) + 1)), endpoints
    # The reported failure is the crossing geometry: distinct leader interiors
    # must not cross or overlap on any emitted arrangement, the dense fallback
    # included. This runs before the per-endpoint association checks so the
    # baseline's measured crossings are the failure that is reported.
    crossings = _e5_crossing_contacts(crossing_geometry)
    assert not crossings, crossings
    anchors = {(round(x, 3), round(y, 3)) for x, y in endpoints.values()}
    # Distinct observations must not collapse onto one painted anchor.
    assert len(anchors) == len(counts), endpoints
    # Each ordinal's leader meets its own distinct painted symbol: assign every
    # endpoint to its nearest symbol centre and require a one-to-one mapping, so
    # no two observations collapse onto one symbol and none is left unmatched.
    claimed: dict[int, int] = {}
    for ordinal in range(1, len(counts) + 1):
        end_x, end_y = endpoints[ordinal]
        distances = sorted(
            (
                math.hypot(end_x - marker["centerX"], end_y - marker["centerY"]),
                index,
            )
            for index, marker in enumerate(markers)
        )
        distance, index = distances[0]
        assert distance <= 1.0, (ordinal, endpoints[ordinal], markers[index])
        assert index not in claimed, (ordinal, claimed, endpoints)
        claimed[index] = ordinal
    assert len(claimed) == len(counts), claimed
    return geometry


@pytest.mark.parametrize(("variant", "counts"), COMMENT_314_NEAR_SIZES)
def test_e5_comment_314_dense_near_point_fallback_stays_readable(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    variant: str,
    counts: tuple[tuple[int, int], ...],
) -> None:
    """Comment 314: 11 and 21 near points paint uncrossed, distinct associations.

    On the pinned baseline these exact sizes painted 7 and 20/14/20 interior
    leader crossing pairs at 390x844, after reflow to 844x390 and on return.
    This additive regression reaches that geometry failure through the real
    producer and requires every emitted arrangement - the dense fallback
    included - to keep each distinct observation's readable association to its
    own label with no interior crossings or positive-length overlaps.
    """
    monkeypatch.setattr(
        f"{__name__}.COINCIDENCE_TRIALS",
        tuple(f"CT{index:04d}" for index in range(1, len(counts) + 1)),
    )
    _e5_comment_312_source(tmp_path, monkeypatch, counts)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        "pixel7-chromium",
        "light",
        viewport={"width": 390, "height": 844},
    )
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        assert _tag_chart_marks(page, "#chart-e5") == len(counts)
        for name, size in (
            ("first", {"width": 390, "height": 844}),
            ("wide", {"width": 844, "height": 390}),
            ("return", {"width": 390, "height": 844}),
        ):
            if name != "first":
                page.set_viewport_size(size)
                _wait_for_chart_reflow(page, "#chart-e5", ".chart-point-label", len(counts))
            if size["width"] == 390:
                assert_no_horizontal_scroll(layout(page), f"comment 314 {variant} at 390 CSS px")
            page.locator("#chart-e5").scroll_into_view_if_needed()
            _e5_comment_314_assert_dense_associations(page, counts)
    finally:
        page.close()


def test_e5_comment_312_crossing_oracle_orders_ten_ordinals_numerically() -> None:
    """Comment 312: ordinals are numbers, so ten uncrossed leaders are ordered.

    A lexicographic ordinal order sorts "10" before "2" and would fail this
    assertion although the paint is fine.
    """
    leaders = [
        _e5_leader(20.0, 10.0 * ordinal, 180.0, 10.0 * ordinal, str(ordinal))
        for ordinal in range(1, 11)
    ]
    assert _e5_leader_crossings({"leaders": leaders}) == []


def test_e5_comment_312_crossing_oracle_rejects_exact_subpixel_geometry() -> None:
    """Comment 312: exact geometry has no distance or overlap allowance.

    The reported 0.02 px collinear overlap and the crossing 0.01 px from a
    segment end are exact synthetic geometry, so the strict oracle must reject
    both instead of granting a 2/64 px waiver.
    """
    base = _e5_leader(0.0, 0.0, 200.0, 0.0)
    overlap = _e5_leader_contact(base, _e5_leader(100.0, 0.0, 100.02, 0.0, "2"))
    assert overlap is not None and overlap["kind"] == "overlap", overlap
    assert abs(overlap["overlap"] - 0.02) <= 1e-9, overlap
    crossing = _e5_leader_contact(base, _e5_leader(199.99, -1.0, 199.99, 0.01, "2"))
    assert crossing is not None, "a crossing 0.01 px from an end is not a shared endpoint"
    assert math.hypot(crossing["point"][0] - 199.99, crossing["point"][1]) <= 1e-9, crossing
    # A genuinely shared endpoint alone is still harmless.
    assert _e5_leader_contact(base, _e5_leader(200.0, 0.0, 200.0, 20.0, "2")) is None


def test_e5_comment_312_snapping_joins_only_reconstructed_anchors() -> None:
    """Comment 312: layout roundoff is reconstruction, never exact geometry."""
    leaders = [
        _e5_leader(0.0, 0.0, 100.0, 100.0, "1"),
        _e5_leader(10.0, 0.0, 100.0 + 1 / 64, 100.0 - 1 / 64, "2"),
        _e5_leader(20.0, 0.0, 100.0, 100.264, "3"),
    ]
    snapped = _e5_snap_painted_endpoints(leaders)
    assert snapped[0]["endX"] == snapped[1]["endX"]
    assert snapped[0]["endY"] == snapped[1]["endY"]
    # 0.264 px apart is a distinct plotted point, not one reconstructed anchor.
    assert snapped[2]["endY"] != snapped[0]["endY"]


# ---------------------------------------------------------------------------
def _e5_comment_316_coincident_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, size: int
) -> Snapshot:
    """Serve `size` real-producer rows that all plot on one E5 pixel."""
    monkeypatch.setattr(
        f"{__name__}.COINCIDENCE_TRIALS",
        tuple(f"CT{index:04d}" for index in range(1, size + 1)),
    )
    raw_row = _raw_clinical_row

    def valid_date_row(*args: Any, **kwargs: Any) -> dict[str, Any]:
        kwargs["start"] = "2020-01-15"
        return raw_row(*args, **kwargs)

    monkeypatch.setattr(f"{__name__}._raw_clinical_row", valid_date_row)
    return _e5_comment_312_source(tmp_path, monkeypatch, ((10, 100),) * size)


def _e5_comment_316_activate_controls(
    page: Any,
    counts: tuple[tuple[int, int], ...],
    order: list[int],
    modes: tuple[bool, ...],
) -> None:
    """Activate every ordinal's named control and check its own cohort row."""
    assert sorted(order) == list(range(1, len(counts) + 1)), order
    for painted, raw in enumerate(order, start=1):
        positive, analyzed = counts[raw - 1]
        for touch in modes:
            _activate_chart_button(page, f"Details point {painted}:", touch)
            pairs = _detail_pairs_by_label(page)
            assert pairs["Trial"] == COINCIDENCE_TRIALS[raw - 1], (painted, raw, pairs)
            assert pairs["ADA x / n"] == f"{positive} / {analyzed}", (painted, raw, pairs)
            _close_chart_detail(page, touch)


def _e5_comment_316_value_pixels(
    page: Any, counts: tuple[tuple[int, int], ...]
) -> tuple[list[tuple[float, float]], float, float]:
    """Fixture counts through the chart's own numeric scale, in chart pixels."""
    values = [[analyzed, 100 * positive / analyzed] for positive, analyzed in counts]
    measured = page.evaluate(
        """(values) => {
            const chart = window.__idaE5Chart;
            const host = document.querySelector('#chart-e5');
            const hb = host.getBoundingClientRect();
            const svg = host.querySelector('svg').getBoundingClientRect();
            return {
                originX: svg.left - hb.left,
                originY: svg.top - hb.top,
                pixels: values.map((value) => chart.convertToPixel({seriesIndex: 0}, value)),
            };
        }""",
        values,
    )
    return (
        [(x + measured["originX"], y + measured["originY"]) for x, y in measured["pixels"]],
        measured["originX"],
        measured["originY"],
    )


def _e5_comment_316_assert_exact_identity(
    page: Any, counts: tuple[tuple[int, int], ...], tolerance: float = 0.1
) -> dict[str, Any]:
    """Every painted ordinal sits on its own fixture-derived plotted position.

    The expected position of each raw row comes from its raw analysed count and
    ADA rate through the chart's actual numeric scale; the painted ordinal for
    that row comes from the fixture's category order. A nearest-marker
    permutation is not enough: the expected y of adjacent rows differs by about
    0.26 px, so a swap is rejected while reconstruction noise stays allowed.
    """
    geometry = _e5_comment_299_geometry(page)
    crossing = _e5_crossing_geometry(page)
    leaders = {int(leader["point"]): leader for leader in crossing["leaders"]}
    assert sorted(leaders) == list(range(1, len(crossing["leaders"]) + 1)), leaders
    # Keep the measured end coordinates and the recorded endpoint identity
    # together: the crossing reader has both, the shared reader only the box.
    geometry["leaders"] = [
        {
            **label_leader,
            "endX": leaders[int(label_leader["point"])]["endX"],
            "endY": leaders[int(label_leader["point"])]["endY"],
            "endKey": leaders[int(label_leader["point"])]["endKey"],
        }
        for label_leader in geometry["leaders"]
    ]
    leaders = {int(leader["point"]): leader for leader in geometry["leaders"]}
    markers = geometry["markers"]
    expected, _, _ = _e5_comment_316_value_pixels(page, counts)
    order = _comment_301_painted_order(len(counts))
    assert sorted(order) == list(range(1, len(counts) + 1)), order
    assert sorted(leaders) == list(range(1, len(counts) + 1)), leaders
    # Each near point keeps its own measured drawn endpoint; no identity label
    # is needed to prove that the eleven associations are distinct.
    assert len(
        {(round(leader["endX"], 2), round(leader["endY"], 2)) for leader in leaders.values()}
    ) == len(counts), leaders
    claimed: set[int] = set()
    for painted, raw in enumerate(order, start=1):
        expected_x, expected_y = expected[raw - 1]
        leader = leaders[painted]
        assert abs(leader["endY"] - expected_y) <= tolerance, (
            painted,
            raw,
            leader["endY"],
            expected_y,
        )
        assert abs(leader["endX"] - expected_x) <= 0.6, (
            painted,
            raw,
            leader["endX"],
            expected_x,
        )
        distances = sorted(
            (
                math.hypot(expected_x - marker["centerX"], expected_y - marker["centerY"]),
                index,
            )
            for index, marker in enumerate(markers)
        )
        distance, index = distances[0]
        assert distance <= tolerance, (painted, raw, distance)
        assert index not in claimed, (painted, raw, claimed, distances[:2])
        claimed.add(index)
    assert len(claimed) == len(counts), claimed
    return geometry


#: The reviewer's original negatives and the reported sub-0.002 px variants.
COMMENT_316_CROSSING_VARIANTS: tuple[
    tuple[str, tuple[float, float, float, float], tuple[float, float, float, float], bool], ...
] = (
    ("original-overlap", (0.0, 0.0, 200.0, 0.0), (199.98, 0.0, 300.0, 0.0), False),
    ("original-near-end", (0.0, 0.0, 200.0, 0.0), (199.99, -3.0, 199.99, 0.01), False),
    ("subpixel-overlap", (0.0, 0.0, 200.0, 0.0), (199.999, 0.0, 300.0, 0.0), True),
    ("subpixel-near-end", (0.0, 0.0, 200.0, 0.0), (199.999, -3.0, 199.999, 0.001), True),
)


def _inject_e5_leader_segments(page: Any, segments: list[dict[str, Any]]) -> None:
    """Replace the painted leaders with exact test-local segments.

    The injected spans carry the same paint setup as the producer's leaders
    (absolute position, visible background, 1 px height, rotation about the
    origin), so the browser lays them out and reports a nonzero drawn rectangle
    rather than a zero-size inline box.
    """
    page.evaluate(
        """(segments) => {
            const host = document.querySelector('#chart-e5');
            host.querySelectorAll('.chart-point-leader').forEach((node) => node.remove());
            for (const segment of segments) {
                const dx = segment.endX - segment.startX;
                const dy = segment.endY - segment.startY;
                const length = Math.hypot(dx, dy);
                const angle = Math.atan2(dy, dx);
                const node = document.createElement('span');
                node.className = 'chart-point-leader';
                node.dataset.point = String(segment.point);
                node.dataset.leaderFrom = `${segment.startX},${segment.startY}`;
                node.dataset.leaderTo = `${segment.endX},${segment.endY}`;
                node.setAttribute('aria-hidden', 'true');
                node.style.cssText = [
                    'position:absolute',
                    `left:${segment.startX}px`,
                    `top:${segment.startY}px`,
                    `width:${length}px`,
                    'height:1px',
                    'background:currentColor',
                    'opacity:1',
                    'pointer-events:none',
                    `transform:rotate(${angle}rad)`,
                    'transform-origin:0 0',
                ].join(';');
                host.append(node);
            }
        }""",
        segments,
    )


def _e5_segment(start: tuple[float, ...], end: tuple[float, ...], point: str) -> dict[str, Any]:
    return {
        "point": point,
        "startX": start[0],
        "startY": start[1],
        "endX": end[0],
        "endY": end[1],
    }


def _e5_crossing_contact_by_proximity(
    first: dict[str, Any], second: dict[str, Any], measurement: float = 0.002
) -> dict[str, Any] | None:
    """The superseded processing: merge the closest endpoints within tolerance."""
    merged_first = dict(first)
    merged_second = dict(second)
    closest: tuple[float, str, str] | None = None
    for first_end in ("start", "end"):
        for second_end in ("start", "end"):
            distance = math.hypot(
                first[f"{first_end}X"] - second[f"{second_end}X"],
                first[f"{first_end}Y"] - second[f"{second_end}Y"],
            )
            if closest is None or distance < closest[0]:
                closest = (distance, first_end, second_end)
    if closest is not None and closest[0] <= measurement:
        _, first_end, second_end = closest
        mid_x = (first[f"{first_end}X"] + second[f"{second_end}X"]) / 2
        mid_y = (first[f"{first_end}Y"] + second[f"{second_end}Y"]) / 2
        merged_first[f"{first_end}X"] = mid_x
        merged_first[f"{first_end}Y"] = mid_y
        merged_second[f"{second_end}X"] = mid_x
        merged_second[f"{second_end}Y"] = mid_y
    return _e5_leader_contact_with(merged_first, merged_second, COMMENT_307_EPSILON)


def _e5_crossing_contacts_by_proximity(geometry: dict[str, Any]) -> list[dict[str, Any]]:
    leaders = geometry["leaders"]
    contacts: list[dict[str, Any]] = []
    for index, first in enumerate(leaders):
        for second in leaders[index + 1 :]:
            contact = _e5_crossing_contact_by_proximity(first, second)
            if contact is not None:
                contacts.append({"first": first["point"], "second": second["point"], **contact})
    return contacts


@pytest.mark.parametrize(
    ("variant", "base", "second", "subpixel"),
    COMMENT_316_CROSSING_VARIANTS,
)
@pytest.mark.parametrize(("profile", "scheme"), (("pixel7-chromium", "light"),))
def test_e5_comment_316_browser_crossing_path_measures_and_tolerates_contacts(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    e5_variant_source: Any,
    variant: str,
    base: tuple[float, float, float, float],
    second: tuple[float, float, float, float],
    subpixel: bool,
    profile: str,
    scheme: str,
) -> None:
    """Comment 316(2) / revision 4: the real path measures and tolerates contacts.

    The same leaders the browser paints are read back through
    `_e5_crossing_geometry`; every reviewer contact is still measured and
    reported with its quantity, is inside the inclusive 1 CSS px allowance, and
    the plot is clean. The superseded proximity processing still discards the
    sub-0.002 px variants from that exact extracted geometry, while a
    demonstrably identical recorded endpoint stays allowed.
    """
    e5_variant_source(COMMENT_307_SHARED_ENDPOINT_CONTROL)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 390, "height": 844},
    )
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _inject_e5_leader_segments(
            page,
            [_e5_segment(base[:2], base[2:], "1"), _e5_segment(second[:2], second[2:], "2")],
        )
        geometry = _e5_crossing_geometry(page)
        measured = _e5_measured_contacts(geometry)
        assert len(measured) == 1, (variant, measured)
        assert measured[0]["tolerated"] is True, (variant, measured)
        assert measured[0]["measurement"] <= E5_REV4_CONTACT_TOLERANCE, (variant, measured)
        assert _e5_crossing_contacts(geometry) == [], (variant, measured)
        _assert_e5_crossing_geometry_clean(geometry)

        # A demonstrably identical recorded endpoint alone stays harmless.
        shared = _e5_segment((200.0, 0.0), (200.0, 20.0), "2")
        _inject_e5_leader_segments(
            page,
            [_e5_segment(base[:2], base[2:], "1"), shared],
        )
        shared_geometry = _e5_crossing_geometry(page)
        assert _e5_crossing_contacts(shared_geometry) == [], shared_geometry
        assert _e5_shared_leader_endpoint_pairs(shared_geometry), shared_geometry
    finally:
        page.close()


@pytest.mark.parametrize(("variant", "counts"), COMMENT_314_NEAR_SIZES)
@pytest.mark.parametrize(("profile", "scheme"), (("pixel7-chromium", "light"),))
def test_e5_comment_316_near_identity_matches_the_fixture(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    variant: str,
    counts: tuple[tuple[int, int], ...],
    profile: str,
    scheme: str,
) -> None:
    """Comment 316(3): 11 and 21 near observations keep exact identity.

    Expected plotted positions come from the raw counts and the chart's own
    numeric scale. Every painted ordinal is tied to its fixture row and its
    named control, on keyboard and touch, before, after and on return.
    """
    monkeypatch.setattr(
        f"{__name__}.COINCIDENCE_TRIALS",
        tuple(f"CT{index:04d}" for index in range(1, len(counts) + 1)),
    )
    _e5_comment_312_source(tmp_path, monkeypatch, counts)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 390, "height": 844},
    )
    _serve_e5_scale_entry(page, therapeutics_entry_url(), {"tenfold": False})
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        assert _tag_chart_marks(page, "#chart-e5") == len(counts)
        for name, viewport in (
            ("portrait", {"width": 390, "height": 844}),
            ("wide", {"width": 844, "height": 390}),
            ("return", {"width": 390, "height": 844}),
        ):
            if name != "portrait":
                page.set_viewport_size(viewport)
                _wait_for_chart_reflow(page, "#chart-e5", ".chart-point-label", len(counts))
            page.locator("#chart-e5").scroll_into_view_if_needed()
            _e5_comment_314_assert_dense_associations(page, counts)
            _e5_comment_316_assert_exact_identity(page, counts)
            if name in ("portrait", "return"):
                _e5_comment_316_activate_controls(
                    page, counts, _comment_301_painted_order(len(counts)), (False, True)
                )
    finally:
        page.close()


def test_e5_comment_316_swapped_identity_is_detected(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Comment 316(3): a control permutation fails the new assertion only.

    Swapping two named detail controls leaves every label, marker and leader in
    place, so the former one-to-one geometry check still passes. The exact
    fixture-derived identity check activates "Details point 4:" and sees the
    cohort of another row, so it fails for the intended reason.
    """
    counts = tuple((x, 1000) for x in range(100, 111))
    monkeypatch.setattr(
        f"{__name__}.COINCIDENCE_TRIALS",
        tuple(f"CT{index:04d}" for index in range(1, len(counts) + 1)),
    )
    _e5_comment_312_source(tmp_path, monkeypatch, counts)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        "pixel7-chromium",
        "light",
        viewport={"width": 390, "height": 844},
    )
    _serve_e5_scale_entry(page, therapeutics_entry_url(), {"tenfold": False})
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        # The former check only proves a one-to-one label/leader/marker mapping.
        _e5_comment_314_assert_dense_associations(page, counts)
        assert _e5_comment_316_assert_exact_identity(page, counts)
        page.evaluate(
            """() => {
                const buttons = [...document.querySelectorAll(
                    '#chart-selectors button[data-chart-details]'
                )];
                const first = buttons.find((node) =>
                    node.textContent.startsWith('Details point 4:')
                );
                const second = buttons.find((node) =>
                    node.textContent.startsWith('Details point 11:')
                );
                const swap = first.textContent;
                first.textContent = second.textContent;
                second.textContent = swap;
            }"""
        )
        # The geometry check is unaffected by the swapped named controls.
        _e5_comment_314_assert_dense_associations(page, counts)
        with pytest.raises(AssertionError):
            _e5_comment_316_activate_controls(
                page, counts, _comment_301_painted_order(len(counts)), (False,)
            )
    finally:
        page.close()


# ---------------------------------------------------------------------------
def _e5_legacy_recorded_key(raw: str, x: float, y: float) -> str:
    """The superseded identity rule: a recorded anchor within 0.01 px wins."""
    if not raw:
        return f"{x},{y}"
    try:
        raw_x, raw_y = (float(part) for part in raw.split(","))
    except (ValueError, TypeError):
        return f"{x},{y}"
    return raw if math.hypot(raw_x - x, raw_y - y) <= 0.01 else f"{x},{y}"


def _e5_crossing_contact_with_legacy_identity(
    first: dict[str, Any], second: dict[str, Any]
) -> dict[str, Any] | None:
    """The superseded processing: recorded endpoints replace painted ones."""
    identified_first = dict(first)
    identified_second = dict(second)
    unresolved = _e5_unresolved_shared_endpoint(first, second)
    if unresolved is not None:
        return {"kind": "unresolved", "point": unresolved}
    shared = _e5_shared_endpoint_pair(first, second)
    if shared is not None:
        first_end, second_end = shared
        coordinates = _e5_identity_coordinates(_e5_endpoint_identity(first, first_end))
        if coordinates is not None:
            identified_first[f"{first_end}X"], identified_first[f"{first_end}Y"] = coordinates
            identified_second[f"{second_end}X"], identified_second[f"{second_end}Y"] = coordinates
    return _e5_leader_contact_with(identified_first, identified_second, E5_CROSSING_ENDPOINT_NOISE)


def _e5_crossing_contacts_with_legacy_identity(geometry: dict[str, Any]) -> list[dict[str, Any]]:
    """The superseded processing: close recorded endpoints replace painted ones."""
    leaders = [
        {
            **leader,
            "startKey": _e5_legacy_recorded_key(
                leader["startRaw"], leader["startX"], leader["startY"]
            ),
            "endKey": _e5_legacy_recorded_key(leader["endRaw"], leader["endX"], leader["endY"]),
        }
        for leader in geometry["leaders"]
    ]
    crossings: list[dict[str, Any]] = []
    for index, first in enumerate(leaders):
        for second in leaders[index + 1 :]:
            contact = _e5_crossing_contact_with_legacy_identity(first, second)
            if contact is not None:
                crossings.append({"first": first["point"], "second": second["point"], **contact})
    return crossings


#: The reviewer's disagreement variants: painted and recorded endpoints differ.
COMMENT_318_CROSSING_DISAGREEMENT: tuple[
    tuple[str, tuple[float, float, float, float], str], ...
] = (
    ("overlap", (199.999, 0.0, 300.0, 0.0), "leaderFrom"),
    ("near-end", (199.999, -3.0, 199.999, 0.001), "leaderTo"),
)


@pytest.mark.parametrize(("variant", "second", "mutated"), COMMENT_318_CROSSING_DISAGREEMENT)
@pytest.mark.parametrize(("profile", "scheme"), (("pixel7-chromium", "light"),))
def test_e5_comment_318_disagreeing_painted_endpoint_is_measured_without_identity(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    variant: str,
    second: tuple[float, float, float, float],
    mutated: str,
    profile: str,
    scheme: str,
) -> None:
    """Comment 318(2) / revision 4: a disagreeing record changes no measurement.

    The reviewer's two injected segments travel through real browser extraction,
    processing and the final assertion. Against ``(0,0)->(200,0)`` the painted
    start ``(199.999,0)`` carries a recorded ``(200,0)`` start, and the painted
    end ``(199.999,0.001)`` carries a recorded ``(200,0)`` end. The superseded
    proximity rule accepted both as a shared endpoint; revision 4 measures the
    0.001 CSS px contact itself, keeps it in the report and tolerates it, with no
    identity or proximity exemption involved.
    """
    base = _e5_segment((0.0, 0.0), (200.0, 0.0), "1")
    painted = _e5_segment(second[:2], second[2:], "2")
    _e5_comment_316_coincident_source(tmp_path, monkeypatch, 4)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 390, "height": 844},
    )
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _inject_e5_leader_segments(page, [base, painted])
        page.evaluate(
            """([point, field, value]) => {
                const node = document.querySelector(
                    `#chart-e5 .chart-point-leader[data-point="${point}"]`
                );
                node.dataset[field] = value;
            }""",
            ["2", mutated, "200,0"],
        )
        geometry = _e5_crossing_geometry(page)
        measured = _e5_measured_contacts(geometry)
        assert len(measured) == 1, (variant, measured)
        assert measured[0]["measurement"] <= E5_REV4_CONTACT_TOLERANCE, (variant, measured)
        assert measured[0]["tolerated"] is True, (variant, measured)
        assert _e5_crossing_contacts(geometry) == [], (variant, measured)
        _assert_e5_crossing_geometry_clean(geometry)
        by_ordinal = {leader["point"]: leader for leader in geometry["leaders"]}
        assert E5_CROSSING_UNRESOLVED_IDENTITY in (
            by_ordinal["2"]["startKey"],
            by_ordinal["2"]["endKey"],
        ), by_ordinal["2"]

        # A genuinely identical shared endpoint in the same injected control is a
        # measured contact at the layout quantum from its endpoints, and so is
        # tolerated; no identity proof is needed.
        shared = _e5_segment((200.0, 0.0), (200.0, 20.0), "2")
        _inject_e5_leader_segments(page, [base, shared])
        shared_geometry = _e5_crossing_geometry(page)
        shared_measured = _e5_measured_contacts(shared_geometry)
        assert len(shared_measured) == 1, shared_measured
        assert shared_measured[0]["measurement"] <= COMMENT_307_ROUNDOFF, shared_measured
        assert shared_measured[0]["tolerated"] is True, shared_measured
        assert _e5_crossing_contacts(shared_geometry) == [], shared_geometry
    finally:
        page.close()


def test_e5_comment_318_shared_point_is_measured_without_identity() -> None:
    """Revision 4: contacts are measured, never classified by identity labels.

    An exact shared painted point is a measured contact 0 CSS px from an endpoint
    of both segments, so it is tolerated whether or not the producer recorded an
    identity for it; the removed identity exemption is no longer consulted.
    """
    base = _e5_leader(0.0, 0.0, 200.0, 0.0, "1")
    base["endKey"] = "200,0"
    unresolved = _e5_leader(200.0, 0.0, 200.0, 20.0, "2")
    unresolved["startKey"] = E5_CROSSING_UNRESOLVED_IDENTITY
    contact = _e5_crossing_contact(base, unresolved)
    assert contact is not None, contact
    assert contact["kind"] == "cross", contact
    assert contact["measurement"] == 0.0, contact
    assert contact["tolerated"] is True, contact
    assert _e5_crossing_contacts({"leaders": [base, unresolved]}) == []

    resolved = _e5_leader(200.0, 0.0, 200.0, 20.0, "2")
    resolved["startKey"] = "200,0"
    resolved_contact = _e5_crossing_contact(base, resolved)
    assert resolved_contact is not None, resolved_contact
    assert resolved_contact["kind"] == contact["kind"], resolved_contact
    assert resolved_contact["measurement"] == contact["measurement"], resolved_contact
    assert resolved_contact["tolerated"] is True, resolved_contact


# ---------------------------------------------------------------------------
# Large-group robustness: one quick case replaces the removed >12-observation
# E5 geometry and exhaustion journeys. A large valid cohort group must paint
# every expected point, and every cohort's detail must stay reachable through
# the native E5 table. No geometry assertions and no keyboard/touch chart
# sweep here.
# ---------------------------------------------------------------------------

#: One large valid cohort group for the robustness check. 300 was a measured
#: exhaustion count on the reviewed head; this is a regression, not a maximum.
LARGE_GROUP_SIZE = 300


def _e5_comment_322_wait_for_associations(page: Any, size: int) -> None:
    """Wait until the grown chart has painted every label, pointer and mark.

    Growth resizes the chart once after it measures the labels, so the first
    render frame can still be pre-growth. This test-local readiness wait observes
    the settled chart instead of scrolling a box that is still moving.
    """
    page.wait_for_function(
        """([selector, count]) => {
            const host = document.querySelector(selector);
            if (!host) return false;
            const box = host.getBoundingClientRect();
            if (box.width <= 0 || box.height <= 0) return false;
            if (!host.querySelector('svg')) return false;
            return host.querySelectorAll('.chart-point-label').length === count
                && host.querySelectorAll('.chart-point-leader').length === count;
        }""",
        arg=["#chart-e5", size],
        timeout=30000,
    )


@pytest.mark.parametrize(("profile", "scheme"), (("pixel7-chromium", "light"),))
def test_e5_large_group_draws_every_point_and_keeps_every_table_detail(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
    scheme: str,
) -> None:
    """A large valid group is fully drawn and every cohort stays in the table."""
    size = LARGE_GROUP_SIZE
    _e5_comment_316_coincident_source(tmp_path, monkeypatch, size)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 390, "height": 844},
    )
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        _e5_comment_322_wait_for_associations(page, size)
        # Every expected point is drawn, one marker per valid cohort.
        assert _tag_chart_marks(page, "#chart-e5") == size
        # Every cohort's detail stays reachable through the native E5 table.
        rows = page.evaluate(
            r"""() => {
                const table = document.querySelector('#e5-categories');
                if (!table) return null;
                return [...table.querySelectorAll('tr.e5-row')].map((row) => {
                    const cell = row.querySelector('td[data-label="Cohort"]');
                    return cell ? (cell.textContent || '').replace(/\s+/g, ' ').trim() : '';
                });
            }"""
        )
        assert rows is not None, "E5 table missing"
        assert len(rows) == size, (len(rows), size)
        for ordinal in range(1, size + 1):
            prefix = f"CT{ordinal:04d} "
            assert any(text.startswith(prefix) for text in rows), (ordinal, prefix)
    finally:
        page.close()


# ---------------------------------------------------------------------------
# Comment 322(3): a recorded start that does not describe the paint cannot
# establish a shared painted end. Each raw crossing in the review-84 family is
# kept end to end through real browser extraction, processing and the final
# assertion, while the genuinely shared pair in the injected control survives.
# ---------------------------------------------------------------------------

COMMENT_322_CROSSING_STARTS = (200.00035, 200.00036, 200.00037, 200.00038)


@pytest.mark.parametrize("start_x", COMMENT_322_CROSSING_STARTS)
@pytest.mark.parametrize(("profile", "scheme"), (("pixel7-chromium", "light"),))
def test_e5_comment_322_near_marker_crossing_is_measured_and_tolerated(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    start_x: float,
    profile: str,
    scheme: str,
) -> None:
    """Comment 322(3) / revision 4: the near-marker crossing is measured.

    Against ``(0,0)->(200,0)`` the variant paints
    ``(start_x,-100)->(199.99999,0.01)`` while recording the end ``200,0``. Its
    recorded end does not describe the paint, so the end identity stays
    unresolved, yet the measured crossing itself is 0.0001 CSS px from the base
    end: it is preserved in the report, measured, and tolerated by the inclusive
    1 CSS px rule without any identity exemption. The genuine ``(3,4)`` shared
    pair is unaffected.
    """
    base = _e5_segment((0.0, 0.0), (200.0, 0.0), "1")
    variant = _e5_segment((start_x, -100.0), (199.99999, 0.01), "2")
    shared_first = _e5_segment((250.0, 150.0), (300.0, 150.0), "3")
    shared_second = _e5_segment((300.0, 150.0), (300.0, 200.0), "4")
    _e5_comment_316_coincident_source(tmp_path, monkeypatch, 4)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 390, "height": 844},
    )
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        _e5_comment_322_wait_for_associations(page, 4)
        _inject_e5_leader_segments(page, [base, variant, shared_first, shared_second])
        page.evaluate(
            "() => { document.querySelector('[data-point=\"2\"].chart-point-leader')"
            ".dataset.leaderTo = '200,0'; }"
        )
        geometry = _e5_crossing_geometry(page)
        measured = _e5_measured_contacts(geometry)
        pairs = {(contact["first"], contact["second"]): contact for contact in measured}
        assert ("1", "2") in pairs, measured
        near_marker = pairs[("1", "2")]
        assert near_marker["measure"] == "endpoint-distance", near_marker
        assert near_marker["measurement"] <= E5_REV4_CONTACT_TOLERANCE, near_marker
        assert near_marker["tolerated"] is True, near_marker
        assert _e5_crossing_contacts(geometry) == [], measured
        _assert_e5_crossing_geometry_clean(geometry)
        # The genuinely unaffected shared pair in the same control is preserved
        # as a measured, tolerated 0 CSS px contact.
        assert pairs[("3", "4")]["measurement"] <= COMMENT_307_ROUNDOFF, pairs[("3", "4")]
        assert pairs[("3", "4")]["tolerated"] is True, pairs[("3", "4")]
    finally:
        page.close()


# ---------------------------------------------------------------------------
# Comment 324: a matching recorded start is not proof of a shared painted
# endpoint. Against ``(0,0)->(200,0)`` the reviewed head reads the raw interior
# crossing near x=0.0999 or 199.9 and then exempts it because both endpoints
# carry the same recorded key, although the painted starts differ by 0.001 CSS
# px. The candidate exempts a shared anchor only where the paint itself shares
# it, so the measured crossing is kept end to end through browser extraction,
# processing and the final assertion.
# ---------------------------------------------------------------------------

#: Painter start/end, recorded start, and the interior-crossing x of the pair.
COMMENT_324_CROSSING_START_VARIANTS: tuple[
    tuple[str, tuple[float, float, float, float], str, float], ...
] = (
    ("start-start-below", (0.0, -0.001, 100.0, 1.0), "0,0", 0.09990076),
    ("start-start-above", (0.0, 0.001, 100.0, -1.0), "0,0", 0.09990076),
    ("end-start-below", (200.0, -0.001, 100.0, 1.0), "200,0", 199.90012971),
    ("end-start-above", (200.0, 0.001, 100.0, -1.0), "200,0", 199.90012971),
)


@pytest.mark.parametrize(
    ("variant", "second", "recorded_start", "crossing_x"),
    COMMENT_324_CROSSING_START_VARIANTS,
)
@pytest.mark.parametrize(("profile", "scheme"), (("pixel7-chromium", "light"),))
def test_e5_comment_324_nonidentical_painted_start_is_measured_and_tolerated(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    variant: str,
    second: tuple[float, float, float, float],
    recorded_start: str,
    crossing_x: float,
    profile: str,
    scheme: str,
) -> None:
    """Comment 324 / revision 4: the matching key changes no measured contact.

    The injected segments are test-local mutation evidence for the assertion,
    not a claim that the product paints them: the painted start of leader 2 is
    moved by 0.001 CSS px while its record still names the base start ``0,0``
    (start-start pairing) or the base end ``200,0`` (end-start pairing). The
    reviewed head let that matching key exempt the measured interior crossing;
    revision 4 measures the crossing 0.0999 CSS px from an endpoint of the pair
    and tolerates it under the inclusive 1 CSS px rule, keeping it in the report
    while the genuinely shared pairs stay reported for both pairing types.
    """
    base = _e5_segment((0.0, 0.0), (200.0, 0.0), "1")
    painted = _e5_segment(second[:2], second[2:], "2")
    # Shared end(3)->start(4): the end-start pairing type.
    shared_end = _e5_segment((250.0, 150.0), (300.0, 150.0), "3")
    shared_start = _e5_segment((300.0, 150.0), (300.0, 200.0), "4")
    # Shared start(5)->start(6): the start-start pairing type.
    shared_start_a = _e5_segment((0.0, 0.0), (-60.0, -60.0), "5")
    shared_start_b = _e5_segment((0.0, 0.0), (-60.0, 60.0), "6")
    _e5_comment_316_coincident_source(tmp_path, monkeypatch, 6)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 390, "height": 844},
    )
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _inject_e5_leader_segments(
            page,
            [base, painted, shared_end, shared_start, shared_start_a, shared_start_b],
        )
        page.evaluate(
            """([point, value]) => {
                const node = document.querySelector(
                    `#chart-e5 .chart-point-leader[data-point="${point}"]`
                );
                node.dataset.leaderFrom = value;
            }""",
            ["2", recorded_start],
        )
        geometry = _e5_crossing_geometry(page)
        by_ordinal = {leader["point"]: leader for leader in geometry["leaders"]}
        first, affected = by_ordinal["1"], by_ordinal["2"]
        # The records match the counterpart anchor exactly, as the reviewed head
        # read them: leader 2 names (0,0) or (200,0), the very start or end of
        # leader 1. The paint does not: the painted starts are 0.001 px apart.
        counterpart = "start" if recorded_start == "0,0" else "end"
        assert affected["startRaw"] == recorded_start, affected
        assert recorded_start == first[f"{counterpart}Raw"], (affected, first)
        painted_gap = math.hypot(
            affected["startX"] - first[f"{counterpart}X"],
            affected["startY"] - first[f"{counterpart}Y"],
        )
        assert painted_gap > E5_CROSSING_ENDPOINT_NOISE, (variant, painted_gap)
        # Real browser extraction measures the interior crossing of the pair.
        raw = _e5_measured_segment_contact(first, affected)
        assert raw is not None and raw["kind"] == "cross", (variant, raw)
        assert -1e-3 <= raw["first_t"] <= 1 + 1e-3, (variant, raw)
        assert -1e-3 <= raw["second_t"] <= 1 + 1e-3, (variant, raw)
        # Revision 4 keeps the measured contact and applies the inclusive
        # 1 CSS px rule: this crossing is 0.0999 CSS px from an endpoint, so it
        # is reported, measured and tolerated with no identity exemption.
        measured = _e5_measured_contacts(geometry)
        pairs = {(contact["first"], contact["second"]): contact for contact in measured}
        assert ("1", "2") in pairs, (variant, measured)
        affected_contact = pairs[("1", "2")]
        assert affected_contact["measure"] == "endpoint-distance", affected_contact
        assert affected_contact["measurement"] <= E5_REV4_CONTACT_TOLERANCE, affected_contact
        assert affected_contact["tolerated"] is True, affected_contact
        assert _e5_crossing_contacts(geometry) == [], (variant, measured)
        _assert_e5_crossing_geometry_clean(geometry)
        # The untouched genuinely shared pairs stay measured and tolerated for
        # both pairing types; no identity proof is consulted.
        for pair in (("3", "4"), ("5", "6")):
            shared_contact = _e5_crossing_contact(by_ordinal[pair[0]], by_ordinal[pair[1]])
            assert shared_contact is not None, (variant, pair, shared_contact)
            assert shared_contact["measurement"] <= E5_REV4_CONTACT_TOLERANCE, (
                variant,
                pair,
                shared_contact,
            )
            assert shared_contact["tolerated"] is True, (variant, pair, shared_contact)
    finally:
        page.close()


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Comment 327: a matching recorded *end* is no more proof of a shared painted
# endpoint than a matching start. Two leaders share a painted end only when the
# paint demonstrates it - the ends land on the very same painted marker the
# producer anchors them to, or the serialized points are identical. A measured
# interior crossing near a matching record stays a crossing, and the shared-pair
# reporter has to use that same paint proof instead of record equality.
# ---------------------------------------------------------------------------

#: Painted second segment ending beside the base end, and the measured crossing x.
COMMENT_327_END_END_VARIANTS: tuple[tuple[str, tuple[float, float, float, float], float], ...] = (
    ("end-end-below", (100.0, 1.0, 200.0, -0.00005), 199.99566662),
    ("end-end-above", (100.0, -1.0, 200.0, 0.00005), 199.99566662),
)


def _e5_comment_327_end_end_segments(
    second: tuple[float, float, float, float],
) -> list[dict[str, Any]]:
    """The reviewer's injected end/end geometry plus one genuine shared pair."""
    return [
        _e5_segment((0.0, 0.0), (200.0, 0.0), "1"),
        _e5_segment(second[:2], second[2:], "2"),
        _e5_segment((250.0, 150.0), (300.0, 150.0), "3"),
        _e5_segment((300.0, 150.0), (300.0, 200.0), "4"),
    ]


@pytest.mark.parametrize(("variant", "second", "crossing_x"), COMMENT_327_END_END_VARIANTS)
@pytest.mark.parametrize(("profile", "scheme"), (("pixel7-chromium", "light"),))
def test_e5_comment_327_nonidentical_painted_end_is_never_shared(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    variant: str,
    second: tuple[float, float, float, float],
    crossing_x: float,
    profile: str,
    scheme: str,
) -> None:
    """Comment 327 / revision 4: the near-marker mirrors are measured crossings.

    The injected segments are test-local mutation evidence, not production
    reachability: painted from ``(100,1)`` or ``(100,-1)`` to ``0.00005`` CSS px
    past the base end, while the record names the base end ``200,0`` for both.
    Both comment-329 mirrors measure a crossing 0.0043 CSS px from the painted
    base end, so revision 4 preserves each measured contact, classifies it as a
    tolerated near-marker crossing (not as absent or a failure), and keeps the
    genuine ``(3,4)`` shared pair reported.
    """
    segments = _e5_comment_327_end_end_segments(second)
    _e5_comment_316_coincident_source(tmp_path, monkeypatch, 4)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 390, "height": 844},
    )
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _inject_e5_leader_segments(page, segments)
        page.evaluate(
            "() => { document.querySelector('[data-point=\"2\"].chart-point-leader')"
            ".dataset.leaderTo = '200,0'; }"
        )
        geometry = _e5_crossing_geometry(page)
        by_ordinal = {leader["point"]: leader for leader in geometry["leaders"]}
        first, affected = by_ordinal["1"], by_ordinal["2"]
        assert first["endRaw"] == "200,0" and affected["endRaw"] == "200,0", (first, affected)
        painted_gap = math.hypot(affected["endX"] - first["endX"], affected["endY"] - first["endY"])
        assert painted_gap > E5_CROSSING_ENDPOINT_NOISE, (variant, painted_gap)
        # Real browser extraction measures a crossing strictly inside both paints.
        raw = _e5_measured_segment_contact(first, affected)
        assert raw is not None and raw["kind"] == "cross", (variant, raw)
        assert -1e-3 <= raw["first_t"] <= 1 + 1e-3, (variant, raw)
        assert -1e-3 <= raw["second_t"] <= 1 + 1e-3, (variant, raw)
        # Revision 4 preserves the measured crossing and classifies it by
        # distance: both mirrors intersect 0.0043 CSS px from the painted base
        # end, so the contact is measured and tolerated.
        measured = _e5_measured_contacts(geometry)
        pairs = {(contact["first"], contact["second"]): contact for contact in measured}
        assert ("1", "2") in pairs, (variant, measured)
        crossing_contact = pairs[("1", "2")]
        assert crossing_contact["measure"] == "endpoint-distance", crossing_contact
        assert crossing_contact["measurement"] <= E5_REV4_CONTACT_TOLERANCE, crossing_contact
        assert crossing_contact["measurement"] <= 0.01, crossing_contact
        assert crossing_contact["tolerated"] is True, crossing_contact
        assert _e5_crossing_contacts(geometry) == [], (variant, measured)
        _assert_e5_crossing_geometry_clean(geometry)
        # The genuine shared pair stays a measured, tolerated contact.
        shared_contact = _e5_crossing_contact(by_ordinal["3"], by_ordinal["4"])
        assert shared_contact is not None, shared_contact
        assert shared_contact["measurement"] <= COMMENT_307_ROUNDOFF, shared_contact
        assert shared_contact["tolerated"] is True, shared_contact
    finally:
        page.close()


@pytest.mark.parametrize(
    ("variant", "second", "recorded_start", "crossing_x"),
    COMMENT_324_CROSSING_START_VARIANTS,
)
@pytest.mark.parametrize(("profile", "scheme"), (("pixel7-chromium", "light"),))
def test_e5_comment_327_shared_pair_reporter_requires_painted_identity(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    variant: str,
    second: tuple[float, float, float, float],
    recorded_start: str,
    crossing_x: float,
    profile: str,
    scheme: str,
) -> None:
    """Comment 327 / revision 4: the reporter and the measured guard agree.

    The four comment-324 start-quantum scenarios keep their measured contact;
    this additive replay verifies separately that the reporter no longer reports
    the nonidentical pair ``(1,2)`` as shared while the untouched genuine
    ``(3,4)`` and ``(5,6)`` painted pairs stay shared, and that every measured
    contact of those genuine pairs is tolerated.
    """
    base = _e5_segment((0.0, 0.0), (200.0, 0.0), "1")
    painted = _e5_segment(second[:2], second[2:], "2")
    shared_end = _e5_segment((250.0, 150.0), (300.0, 150.0), "3")
    shared_start = _e5_segment((300.0, 150.0), (300.0, 200.0), "4")
    shared_start_a = _e5_segment((0.0, 0.0), (-60.0, -60.0), "5")
    shared_start_b = _e5_segment((0.0, 0.0), (-60.0, 60.0), "6")
    _e5_comment_316_coincident_source(tmp_path, monkeypatch, 6)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 390, "height": 844},
    )
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _inject_e5_leader_segments(
            page,
            [base, painted, shared_end, shared_start, shared_start_a, shared_start_b],
        )
        page.evaluate(
            """([point, value]) => {
                const node = document.querySelector(
                    `#chart-e5 .chart-point-leader[data-point="${point}"]`
                );
                node.dataset.leaderFrom = value;
            }""",
            ["2", recorded_start],
        )
        geometry = _e5_crossing_geometry(page)
        by_ordinal = {leader["point"]: leader for leader in geometry["leaders"]}
        # This replay re-checks that the injected pair is a measured contact;
        # the comment-324 scenarios carry the boundary evidence themselves.
        raw = _e5_measured_segment_contact(by_ordinal["1"], by_ordinal["2"])
        assert raw is not None and raw["kind"] == "cross", (variant, raw)
        measured = _e5_measured_contacts(geometry)
        assert {(contact["first"], contact["second"]) for contact in measured} >= {
            ("1", "2"),
            ("3", "4"),
            ("5", "6"),
        }, (variant, measured)
        assert _e5_crossing_contacts(geometry) == [], (variant, measured)
        _assert_e5_crossing_geometry_clean(geometry)
        for pair in (("3", "4"), ("5", "6")):
            pair_contact = _e5_crossing_contact(by_ordinal[pair[0]], by_ordinal[pair[1]])
            assert pair_contact is not None and pair_contact["tolerated"] is True, (
                variant,
                pair,
                pair_contact,
            )
            assert pair_contact["measurement"] <= COMMENT_307_ROUNDOFF, (
                variant,
                pair,
                pair_contact,
            )
    finally:
        page.close()


# ---------------------------------------------------------------------------
# Spec 005 revision 4 measured evidence (comments 329 and 332).
#
# The crossing checks above classify *measured* drawn segments: an interior
# intersection is tolerated only through 1 CSS px (Euclidean) from at least one
# endpoint of either segment, and a collinear overlap only through 1 CSS px of
# overlap length, both inclusive. The controls below prove the boundary through
# the real browser path, replay both comment-329 mirrors as measured tolerated
# crossings, and bind the two frozen real witnesses and two controlled twelve
# point groups to the AC7/AC9 profile, theme, keyboard/touch and reflow matrix.
# ---------------------------------------------------------------------------

#: The measured 1 CSS px boundary, aligned to the browser's 1/64 px layout unit.
E5_REV4_BOUNDARY_CASES: tuple[tuple[str, float, bool], ...] = (
    ("below-1px", 63 / 64, True),
    ("at-1px", 1.0, True),
    ("above-1px", 65 / 64, False),
)

#: Both comment-329 near-marker mirrors: crossing 0.0043 CSS px from the base end.
COMMENT_329_MIRRORS: tuple[tuple[str, tuple[float, float, float, float], float], ...] = (
    ("mirror-below", (100.0, 1.0, 200.0, -0.00005), 0.00433338),
    ("mirror-above", (100.0, -1.0, 200.0, 0.00005), 0.00433338),
)

#: Frozen real E5 rows of IDC DS V1 (pinned commit
#: f5a381206c37585b1fd2f120d9b188c86360534a) for Obinutuzumab and Tanezumab.
#: Fields: trial, arm, ADA target, indication category, route, trial start date,
#: ADA+ patients, patients analysed, selected timepoint, source type, source
#: identifier. The maximum exact coincidence is four (Obinutuzumab 0/6) and the
#: maximum one-CSS-px near group is nine (Tanezumab 0/27..0/34).
OBINUTUZUMAB_WITNESS_INN = "Obinutuzumab"
OBINUTUZUMAB_WITNESS_PRODUCT = "PR_0240"
OBINUTUZUMAB_WITNESS_ROWS: tuple[tuple[object, ...], ...] = (
    (
        "CT0092",
        "A1",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2008-01-01",
        0,
        86,
        "Treatment period (up to 43.2 months)",
        "Clinicaltrials.gov",
        "NCT00576758",
        "https://clinicaltrials.gov/study/NCT00576758",
    ),
    (
        "CT0200",
        "A1",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2011-07-26",
        2,
        100,
        "Treatment period (screening)",
        "Clinicaltrials.gov",
        "NCT01287741",
        "https://clinicaltrials.gov/study/NCT01287741",
    ),
    (
        "CT0200",
        "A2",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2011-07-26",
        0,
        86,
        "Treatment period (cycle 4 day 1)",
        "Clinicaltrials.gov",
        "NCT01287741",
        "https://clinicaltrials.gov/study/NCT01287741",
    ),
    (
        "CT0203",
        "A1",
        "Human Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2011-05-01",
        0,
        21,
        "Treatment period",
        "Clinicaltrials.gov",
        "NCT01300247",
        "https://clinicaltrials.gov/study/NCT01300247",
    ),
    (
        "CT0203",
        "A2",
        "Human Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2011-05-01",
        0,
        20,
        "Treatment period",
        "Clinicaltrials.gov",
        "NCT01300247",
        "https://clinicaltrials.gov/study/NCT01300247",
    ),
    (
        "CT0257",
        "A1",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2012-09-01",
        0,
        11,
        "Treatment period (cycle 4, day 1)",
        "Clinicaltrials.gov",
        "NCT01680991",
        "https://clinicaltrials.gov/study/NCT01680991",
    ),
    (
        "CT0257",
        "A2",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2012-09-01",
        0,
        14,
        "Treatment period (cycle 4, day 1)",
        "Clinicaltrials.gov",
        "NCT01680991",
        "https://clinicaltrials.gov/study/NCT01680991",
    ),
    (
        "CT0257",
        "A3",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2012-09-01",
        1,
        11,
        "Follow-up (6 months)",
        "Clinicaltrials.gov",
        "NCT01680991",
        "https://clinicaltrials.gov/study/NCT01680991",
    ),
    (
        "CT0260",
        "A4",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2012-09-27",
        0,
        6,
        "Post-baseline (up to approximately 5.5 years)",
        "Clinicaltrials.gov",
        "NCT01691898",
        "https://clinicaltrials.gov/study/NCT01691898",
    ),
    (
        "CT0260",
        "A5",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2012-09-27",
        0,
        36,
        "Post-baseline (up to approximately 5.5 years)",
        "Clinicaltrials.gov",
        "NCT01691898",
        "https://clinicaltrials.gov/study/NCT01691898",
    ),
    (
        "CT0260",
        "A6",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2012-09-27",
        0,
        37,
        "Post-baseline (up to approximately 5.5 years)",
        "Clinicaltrials.gov",
        "NCT01691898",
        "https://clinicaltrials.gov/study/NCT01691898",
    ),
    (
        "CT0315",
        "A5",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2013-11-29",
        0,
        6,
        "Treatment period",
        "Clinicaltrials.gov",
        "NCT01992653",
        "https://clinicaltrials.gov/study/NCT01992653",
    ),
    (
        "CT0315",
        "A6",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2013-11-29",
        0,
        6,
        "Treatment period",
        "Clinicaltrials.gov",
        "NCT01992653",
        "https://clinicaltrials.gov/study/NCT01992653",
    ),
    (
        "CT0315",
        "A8",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2013-11-29",
        0,
        17,
        "Treatment period",
        "Clinicaltrials.gov",
        "NCT01992653",
        "https://clinicaltrials.gov/study/NCT01992653",
    ),
    (
        "CT0443",
        "A1",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2015-12-22",
        0,
        37,
        "Treatment period- maintenance month 1",
        "Clinicaltrials.gov",
        "NCT02596971",
        "https://clinicaltrials.gov/study/NCT02596971",
    ),
    (
        "CT0454",
        "A1",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2015-12-31",
        0,
        3,
        "Treatment period- induction cycle 6 day 1",
        "Clinicaltrials.gov",
        "NCT02631577",
        "https://clinicaltrials.gov/study/NCT02631577",
    ),
    (
        "CT0454",
        "A2",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2015-12-31",
        0,
        32,
        "Treatment period- induction cycle 2 day 15",
        "Clinicaltrials.gov",
        "NCT02631577",
        "https://clinicaltrials.gov/study/NCT02631577",
    ),
    (
        "CT0048",
        "A1",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2016-03-23",
        0,
        3,
        "Treatment period: post baseline",
        "EU Clinical Trials Register",
        "2015-001999-22",
        "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2015-001999-22",
    ),
    (
        "CT0048",
        "A2",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2016-03-23",
        0,
        2,
        "Treatment period: post baseline",
        "EU Clinical Trials Register",
        "2015-001999-22",
        "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2015-001999-22",
    ),
    (
        "CT0048",
        "A3",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2016-03-23",
        0,
        2,
        "Treatment period: post baseline",
        "EU Clinical Trials Register",
        "2015-001999-22",
        "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2015-001999-22",
    ),
    (
        "CT0048",
        "A4",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2016-03-23",
        0,
        6,
        "Treatment period: post baseline",
        "EU Clinical Trials Register",
        "2015-001999-22",
        "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2015-001999-22",
    ),
    (
        "CT0048",
        "A8",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2016-03-23",
        0,
        36,
        "Treatment period: post baseline",
        "EU Clinical Trials Register",
        "2015-001999-22",
        "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2015-001999-22",
    ),
    (
        "CT0472",
        "A1",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2016-11-09",
        0,
        3,
        "Treatment period- baseline up to 35 months",
        "Clinicaltrials.gov",
        "NCT02729896",
        "https://clinicaltrials.gov/study/NCT02729896",
    ),
    (
        "CT0472",
        "A3",
        "Anti-Obinutuzumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2016-11-09",
        0,
        10,
        "Treatment period- baseline up to 35 months",
        "Clinicaltrials.gov",
        "NCT02729896",
        "https://clinicaltrials.gov/study/NCT02729896",
    ),
    (
        "CT0049",
        "A1",
        "Anti-Obinutuzumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2015-11-13",
        6,
        64,
        "Treatment period",
        "EU Clinical Trials Register",
        "2015-002022-39",
        "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2015-002022-39",
    ),
)
OBINUTUZUMAB_COINCIDENT_KEYS: tuple[tuple[str, str], ...] = (
    ("CT0260", "A4"),
    ("CT0315", "A5"),
    ("CT0315", "A6"),
    ("CT0048", "A4"),
)

TANEZUMAB_WITNESS_INN = "Tanezumab"
TANEZUMAB_WITNESS_PRODUCT = "PR_0335"
TANEZUMAB_WITNESS_ROWS: tuple[tuple[object, ...], ...] = (
    (
        "CT0089",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Cancer and neoplasms",
        "Intravenous",
        "2009-04-29",
        1,
        23,
        "Treatment period-16",
        "Clinicaltrials.gov",
        "NCT00545129",
        "https://clinicaltrials.gov/study/NCT00545129",
    ),
    (
        "CT0105",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2008-06-06",
        0,
        15,
        "Treatment period",
        "Clinicaltrials.gov",
        "NCT00669409",
        "https://clinicaltrials.gov/study/NCT00669409",
    ),
    (
        "CT0105",
        "A2",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2008-06-06",
        0,
        15,
        "Treatment period",
        "Clinicaltrials.gov",
        "NCT00669409",
        "https://clinicaltrials.gov/study/NCT00669409",
    ),
    (
        "CT0105",
        "A3",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2008-06-06",
        0,
        15,
        "Treatment period",
        "Clinicaltrials.gov",
        "NCT00669409",
        "https://clinicaltrials.gov/study/NCT00669409",
    ),
    (
        "CT0105",
        "A4",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2008-06-06",
        0,
        16,
        "Treatment period",
        "Clinicaltrials.gov",
        "NCT00669409",
        "https://clinicaltrials.gov/study/NCT00669409",
    ),
    (
        "CT0105",
        "A5",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2008-06-06",
        0,
        6,
        "Treatment period",
        "Clinicaltrials.gov",
        "NCT00669409",
        "https://clinicaltrials.gov/study/NCT00669409",
    ),
    (
        "CT0122",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2009-02-12",
        5,
        541,
        "Treatment period-week 16",
        "Clinicaltrials.gov",
        "NCT00809354",
        "https://clinicaltrials.gov/study/NCT00809354",
    ),
    (
        "CT0122",
        "A2",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2009-02-12",
        3,
        542,
        "Treatment period-week 16",
        "Clinicaltrials.gov",
        "NCT00809354",
        "https://clinicaltrials.gov/study/NCT00809354",
    ),
    (
        "CT0122",
        "A3",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2009-02-12",
        5,
        536,
        "Treatment period-week 40",
        "Clinicaltrials.gov",
        "NCT00809354",
        "https://clinicaltrials.gov/study/NCT00809354",
    ),
    (
        "CT0122",
        "A4",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2009-02-12",
        2,
        542,
        "Treatment period-week 40",
        "Clinicaltrials.gov",
        "NCT00809354",
        "https://clinicaltrials.gov/study/NCT00809354",
    ),
    (
        "CT0123",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2009-02-06",
        2,
        59,
        "Treatment period-week 56",
        "Clinicaltrials.gov",
        "NCT00809783",
        "https://clinicaltrials.gov/study/NCT00809783",
    ),
    (
        "CT0123",
        "A2",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2009-02-06",
        2,
        641,
        "Treatment period-80 or et",
        "Clinicaltrials.gov",
        "NCT00809783",
        "https://clinicaltrials.gov/study/NCT00809783",
    ),
    (
        "CT0123",
        "A3",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2009-02-06",
        1,
        45,
        "Treatment period-week 56",
        "Clinicaltrials.gov",
        "NCT00809783",
        "https://clinicaltrials.gov/study/NCT00809783",
    ),
    (
        "CT0128",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2009-03-25",
        0,
        28,
        "Treatment period-week 16",
        "Clinicaltrials.gov",
        "NCT00826514",
        "https://clinicaltrials.gov/study/NCT00826514",
    ),
    (
        "CT0129",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2009-05-05",
        1,
        206,
        "Treatment period-week 8",
        "Clinicaltrials.gov",
        "NCT00830063",
        "https://clinicaltrials.gov/study/NCT00830063",
    ),
    (
        "CT0129",
        "A2",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2009-05-05",
        1,
        208,
        "Treatment period-week 24",
        "Clinicaltrials.gov",
        "NCT00830063",
        "https://clinicaltrials.gov/study/NCT00830063",
    ),
    (
        "CT0131",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2009-06-09",
        1,
        211,
        "Treatment period-week 8",
        "Clinicaltrials.gov",
        "NCT00863304",
        "https://clinicaltrials.gov/study/NCT00863304",
    ),
    (
        "CT0131",
        "A2",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2009-06-09",
        0,
        209,
        "Treatment period-week 8",
        "Clinicaltrials.gov",
        "NCT00863304",
        "https://clinicaltrials.gov/study/NCT00863304",
    ),
    (
        "CT0132",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2009-05-18",
        2,
        55,
        "Treatment period-week 24",
        "Clinicaltrials.gov",
        "NCT00863772",
        "https://clinicaltrials.gov/study/NCT00863772",
    ),
    (
        "CT0132",
        "A2",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2009-05-18",
        0,
        55,
        "Treatment period-week 8",
        "Clinicaltrials.gov",
        "NCT00863772",
        "https://clinicaltrials.gov/study/NCT00863772",
    ),
    (
        "CT0152",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2009-10-30",
        1,
        124,
        "Treatment period-week 8",
        "Clinicaltrials.gov",
        "NCT00985621",
        "https://clinicaltrials.gov/study/NCT00985621",
    ),
    (
        "CT0152",
        "A2",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2009-10-30",
        2,
        107,
        "Treatment period-week 8",
        "Clinicaltrials.gov",
        "NCT00985621",
        "https://clinicaltrials.gov/study/NCT00985621",
    ),
    (
        "CT0155",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Subcutaneous",
        "2009-11-17",
        3,
        171,
        "Treatment period-week 50",
        "Clinicaltrials.gov",
        "NCT00994890",
        "https://clinicaltrials.gov/study/NCT00994890",
    ),
    (
        "CT0155",
        "A2",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Subcutaneous",
        "2009-11-17",
        3,
        176,
        "Treatment period-week 50",
        "Clinicaltrials.gov",
        "NCT00994890",
        "https://clinicaltrials.gov/study/NCT00994890",
    ),
    (
        "CT0155",
        "A3",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Subcutaneous",
        "2009-11-17",
        1,
        172,
        "Treatment period-week 50",
        "Clinicaltrials.gov",
        "NCT00994890",
        "https://clinicaltrials.gov/study/NCT00994890",
    ),
    (
        "CT0169",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Subcutaneous",
        "2010-03-30",
        1,
        59,
        "Week 8",
        "Clinicaltrials.gov",
        "NCT01089725",
        "https://clinicaltrials.gov/study/NCT01089725",
    ),
    (
        "CT0169",
        "A2",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Subcutaneous",
        "2010-03-30",
        3,
        59,
        "Week 24",
        "Clinicaltrials.gov",
        "NCT01089725",
        "https://clinicaltrials.gov/study/NCT01089725",
    ),
    (
        "CT0169",
        "A3",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Subcutaneous",
        "2010-03-30",
        1,
        71,
        "Week 24",
        "Clinicaltrials.gov",
        "NCT01089725",
        "https://clinicaltrials.gov/study/NCT01089725",
    ),
    (
        "CT0169",
        "A4",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Intravenous",
        "2010-03-30",
        1,
        73,
        "Week 24",
        "Clinicaltrials.gov",
        "NCT01089725",
        "https://clinicaltrials.gov/study/NCT01089725",
    ),
    (
        "CT0173",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Subcutaneous",
        "2010-06-15",
        0,
        1,
        "Treatment period(baseline-early termination day 107)",
        "Clinicaltrials.gov",
        "NCT01127893",
        "https://clinicaltrials.gov/study/NCT01127893",
    ),
    (
        "CT0425",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Subcutaneous",
        "2015-07-21",
        78,
        444,
        "Treatment period-(week 48)",
        "Clinicaltrials.gov",
        "NCT02528188",
        "https://clinicaltrials.gov/study/NCT02528188",
    ),
    (
        "CT0425",
        "A3",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Subcutaneous",
        "2015-07-21",
        108,
        512,
        "Treatment period-(week 32)",
        "Clinicaltrials.gov",
        "NCT02528188",
        "https://clinicaltrials.gov/study/NCT02528188",
    ),
    (
        "CT0464",
        "A2",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Subcutaneous",
        "2016-01-21",
        35,
        206,
        "Treatment period-week 16",
        "Clinicaltrials.gov",
        "NCT02697773",
        "https://clinicaltrials.gov/study/NCT02697773",
    ),
    (
        "CT0464",
        "A3",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Subcutaneous",
        "2016-01-21",
        43,
        204,
        "Treatment period-week 16",
        "Clinicaltrials.gov",
        "NCT02697773",
        "https://clinicaltrials.gov/study/NCT02697773",
    ),
    (
        "CT0465",
        "A2",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Subcutaneous",
        "2016-03-02",
        39,
        253,
        "Treatment period-week 24",
        "Clinicaltrials.gov",
        "NCT02709486",
        "https://clinicaltrials.gov/study/NCT02709486",
    ),
    (
        "CT0465",
        "A3",
        "Anti-Tanezumab Antibodies",
        "Inflammation and autoimmunity",
        "Subcutaneous",
        "2016-03-02",
        49,
        251,
        "Treatment period-week 24",
        "Clinicaltrials.gov",
        "NCT02709486",
        "https://clinicaltrials.gov/study/NCT02709486",
    ),
    (
        "CT0091",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Neurological",
        "Intravenous",
        "2007-12-19",
        0,
        33,
        "Treatment period",
        "Clinicaltrials.gov",
        "NCT00568321",
        "https://clinicaltrials.gov/study/NCT00568321",
    ),
    (
        "CT0091",
        "A2",
        "Anti-Tanezumab Antibodies",
        "Neurological",
        "Intravenous",
        "2007-12-19",
        0,
        32,
        "Treatment period",
        "Clinicaltrials.gov",
        "NCT00568321",
        "https://clinicaltrials.gov/study/NCT00568321",
    ),
    (
        "CT0093",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Neurological",
        "Intravenous",
        "2007-07-05",
        0,
        88,
        "Treatment period",
        "Clinicaltrials.gov",
        "NCT00584870",
        "https://clinicaltrials.gov/study/NCT00584870",
    ),
    (
        "CT0136",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Neurological",
        "Intravenous",
        "2009-06-15",
        0,
        173,
        "Treatment period-week 8",
        "Clinicaltrials.gov",
        "NCT00876187",
        "https://clinicaltrials.gov/study/NCT00876187",
    ),
    (
        "CT0136",
        "A2",
        "Anti-Tanezumab Antibodies",
        "Neurological",
        "Intravenous",
        "2009-06-15",
        1,
        81,
        "Treatment period-week 24",
        "Clinicaltrials.gov",
        "NCT00876187",
        "https://clinicaltrials.gov/study/NCT00876187",
    ),
    (
        "CT0136",
        "A3",
        "Anti-Tanezumab Antibodies",
        "Neurological",
        "Intravenous",
        "2009-06-15",
        1,
        80,
        "Treatment period-week 24",
        "Clinicaltrials.gov",
        "NCT00876187",
        "https://clinicaltrials.gov/study/NCT00876187",
    ),
    (
        "CT0143",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Neurological",
        "Intravenous",
        "2009-08-20",
        3,
        153,
        "Treatment period-week 24",
        "Clinicaltrials.gov",
        "NCT00924664",
        "https://clinicaltrials.gov/study/NCT00924664",
    ),
    (
        "CT0143",
        "A2",
        "Anti-Tanezumab Antibodies",
        "Neurological",
        "Intravenous",
        "2009-08-20",
        1,
        252,
        "Treatment period-week 24",
        "Clinicaltrials.gov",
        "NCT00924664",
        "https://clinicaltrials.gov/study/NCT00924664",
    ),
    (
        "CT0167",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Neurological",
        "Subcutaneous",
        "2010-03-30",
        1,
        31,
        "Treatment period-week 16",
        "Clinicaltrials.gov",
        "NCT01087203",
        "https://clinicaltrials.gov/study/NCT01087203",
    ),
    (
        "CT0036",
        "A2",
        "Anti-Tanezumab Antibodies",
        "Neurological",
        "Subcutaneous",
        "2015-10-28",
        0,
        9,
        "Treatment period",
        "EU Clinical Trials Register",
        "2013-002223-42",
        "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2013-002223-42",
    ),
    (
        "CT0036",
        "A3",
        "Anti-Tanezumab Antibodies",
        "Neurological",
        "Subcutaneous",
        "2015-10-28",
        0,
        1,
        "Treatment period",
        "EU Clinical Trials Register",
        "2013-002223-42",
        "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2013-002223-42",
    ),
    (
        "CT0036",
        "A4",
        "Anti-Tanezumab Antibodies",
        "Neurological",
        "Subcutaneous",
        "2015-10-28",
        1,
        72,
        "Treatment period",
        "EU Clinical Trials Register",
        "2013-002223-42",
        "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2013-002223-42",
    ),
    (
        "CT0426",
        "A5",
        "Anti-Tanezumab Antibodies",
        "Neurological",
        "Subcutaneous",
        "2015-08-18",
        27,
        200,
        "Treatment period-week 16",
        "Clinicaltrials.gov",
        "NCT02528253",
        "https://clinicaltrials.gov/study/NCT02528253",
    ),
    (
        "CT0426",
        "A6",
        "Anti-Tanezumab Antibodies",
        "Neurological",
        "Subcutaneous",
        "2015-08-18",
        31,
        145,
        "Treatment period-week 48",
        "Clinicaltrials.gov",
        "NCT02528253",
        "https://clinicaltrials.gov/study/NCT02528253",
    ),
    (
        "CT0426",
        "A7",
        "Anti-Tanezumab Antibodies",
        "Neurological",
        "Subcutaneous",
        "2015-08-18",
        49,
        160,
        "Treatment period-week 48",
        "Clinicaltrials.gov",
        "NCT02528253",
        "https://clinicaltrials.gov/study/NCT02528253",
    ),
    (
        "CT0471",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Neurological",
        "Subcutaneous",
        "2016-05-26",
        21,
        92,
        "Treatment period (56 weeks)",
        "Clinicaltrials.gov",
        "NCT02725411",
        "https://clinicaltrials.gov/study/NCT02725411",
    ),
    (
        "CT0471",
        "A2",
        "Anti-Tanezumab Antibodies",
        "Neurological",
        "Subcutaneous",
        "2016-05-26",
        41,
        93,
        "Treatment period (56 weeks)",
        "Clinicaltrials.gov",
        "NCT02725411",
        "https://clinicaltrials.gov/study/NCT02725411",
    ),
    (
        "CT0096",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Renal and urogenital",
        "Intravenous",
        "2008-03-17",
        0,
        32,
        "Treatment period-week 4",
        "Clinicaltrials.gov",
        "NCT00601484",
        "https://clinicaltrials.gov/study/NCT00601484",
    ),
    (
        "CT0118",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Renal and urogenital",
        "Intravenous",
        "2008-12-18",
        0,
        22,
        "Treatment period-week 2",
        "Clinicaltrials.gov",
        "NCT00784693",
        "https://clinicaltrials.gov/study/NCT00784693",
    ),
    (
        "CT0025",
        "A1",
        "Anti-Tanezumab Antibodies",
        "Renal and urogenital",
        "Subcutaneous",
        "2010-01-22",
        0,
        34,
        "Treatment period-week 8",
        "EU Clinical Trials Register",
        "2009-014597-17",
        "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2009-014597-17",
    ),
    (
        "CT0025",
        "A2",
        "Anti-Tanezumab Antibodies",
        "Renal and urogenital",
        "Subcutaneous",
        "2010-01-22",
        0,
        27,
        "Treatment period-week 8",
        "EU Clinical Trials Register",
        "2009-014597-17",
        "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2009-014597-17",
    ),
    (
        "CT0025",
        "A3",
        "Anti-Tanezumab Antibodies",
        "Renal and urogenital",
        "Subcutaneous",
        "2010-01-22",
        0,
        30,
        "Treatment period-week 8",
        "EU Clinical Trials Register",
        "2009-014597-17",
        "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2009-014597-17",
    ),
    (
        "CT0025",
        "A4",
        "Anti-Tanezumab Antibodies",
        "Renal and urogenital",
        "Subcutaneous",
        "2010-01-22",
        0,
        30,
        "Treatment period-week 8",
        "EU Clinical Trials Register",
        "2009-014597-17",
        "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2009-014597-17",
    ),
    (
        "CT0157",
        "A2",
        "Anti-Tanezumab Antibodies",
        "Renal and urogenital",
        "Subcutaneous",
        "2010-01-22",
        0,
        34,
        "Treatment period-week 8",
        "Clinicaltrials.gov",
        "NCT00999518",
        "https://clinicaltrials.gov/study/NCT00999518",
    ),
    (
        "CT0157",
        "A3",
        "Anti-Tanezumab Antibodies",
        "Renal and urogenital",
        "Subcutaneous",
        "2010-01-22",
        0,
        27,
        "Treatment period-week 8",
        "Clinicaltrials.gov",
        "NCT00999518",
        "https://clinicaltrials.gov/study/NCT00999518",
    ),
    (
        "CT0157",
        "A4",
        "Anti-Tanezumab Antibodies",
        "Renal and urogenital",
        "Subcutaneous",
        "2010-01-22",
        0,
        30,
        "Treatment period-week 8",
        "Clinicaltrials.gov",
        "NCT00999518",
        "https://clinicaltrials.gov/study/NCT00999518",
    ),
    (
        "CT0157",
        "A5",
        "Anti-Tanezumab Antibodies",
        "Renal and urogenital",
        "Subcutaneous",
        "2010-01-22",
        0,
        30,
        "Treatment period-week 8",
        "Clinicaltrials.gov",
        "NCT00999518",
        "https://clinicaltrials.gov/study/NCT00999518",
    ),
)
TANEZUMAB_NEAR_KEYS: tuple[tuple[str, str], ...] = (
    ("CT0091", "A1"),
    ("CT0091", "A2"),
    ("CT0096", "A1"),
    ("CT0025", "A1"),
    ("CT0025", "A3"),
    ("CT0025", "A4"),
    ("CT0157", "A2"),
    ("CT0157", "A4"),
    ("CT0157", "A5"),
)

#: One exact twelve-cohort coincidence and one twelve-point near group, all
#: inside one inclusive CSS px of the plotted point 1001 / 1000 = 10.00%.
E5_TWELVE_COINCIDENT_COUNTS: tuple[tuple[int, int], ...] = ((10, 100),) * 12
E5_TWELVE_NEAR_COUNTS: tuple[tuple[int, int], ...] = tuple(
    (positive, analysed) for analysed in (1000, 1001, 1002, 1003) for positive in (100, 101, 102)
)


def _e5_expected_source_href(source_type: str, identifier: str) -> str:
    """The canonical exact source link the producer derives from a row."""
    if source_type == "Clinicaltrials.gov":
        return f"https://clinicaltrials.gov/study/{identifier}"
    return (
        "https://www.clinicaltrialsregister.eu/ctr-search/search?query="
        f"{quote(identifier, safe='')}"
    )


def _e5_rate_text(positive: int, analysed: int) -> str:
    """The producer's two-decimal percentage, rounded half away from zero."""
    value = (Decimal(positive) * 100 / Decimal(analysed)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return f"{value}%"


def _e5_row_expectation(
    trial: str,
    arm: str,
    target: str,
    category: str,
    positive: int,
    analysed: int,
    timepoint: str,
    source_type: str,
    identifier: str,
) -> dict[str, str]:
    """The exact disclosure fields the producer must show for one frozen row."""
    return {
        "Trial": trial,
        "Arm": arm,
        "ADA target": target,
        "ADA x / n": f"{positive} / {analysed}",
        "ADA frequency at a timepoint": _e5_rate_text(positive, analysed),
        "Indication": category,
        "Source": source_type,
        "Source identifier": identifier,
        "Source link": _e5_expected_source_href(source_type, identifier),
        "identity": f"{trial} {timepoint} {positive} / {analysed}",
    }


def _e5_witness_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    inn: str,
    product_id: str,
    rows: tuple[tuple[object, ...], ...],
) -> list[dict[str, str]]:
    """Serve frozen real cohort rows through the real producer."""
    clinical = []
    expectations = []
    for index, row in enumerate(rows, start=1):
        (
            trial,
            arm,
            target,
            category,
            route,
            start,
            positive,
            analysed,
            timepoint,
            source_type,
            identifier,
            frozen_href,
        ) = row
        expectation = _e5_row_expectation(
            str(trial),
            str(arm),
            str(target),
            str(category),
            int(positive),
            int(analysed),
            str(timepoint),
            str(source_type),
            str(identifier),
        )
        # The producer's derived link must equal the frozen real source link.
        assert expectation["Source link"] == frozen_href, (trial, expectation["Source link"])
        expectations.append(expectation)
        clinical.append(
            _raw_clinical_row(
                index,
                inn,
                product_id,
                trial=str(trial),
                arm=str(arm),
                x=int(positive),
                n=int(analysed),
                route=str(route),
                start=str(start),
                target=str(target),
                extra={
                    "Disease Indication Category": str(category),
                    "Trial Arm Timepoint Description": str(timepoint),
                    "Trial External Source": str(source_type),
                    "External Source Identifier": str(identifier),
                },
            )
        )
    snapshot = _raw_producer_snapshot(tmp_path, clinical, [_raw_therapeutic_row(product_id)])
    _serve_raw_ac8(monkeypatch, snapshot)
    return expectations


def _e5_controlled_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    counts: tuple[tuple[int, int], ...],
) -> list[dict[str, str]]:
    """Serve one controlled twelve point group through the real producer."""
    clinical = []
    expectations = []
    for index, (positive, analysed) in enumerate(counts, start=1):
        trial = f"CT{index:04d}"
        arm = f"A{index}"
        target = "Anti-Testmab Antibodies"
        category = "Infections and infestations" if index == len(counts) else "Cancer and neoplasms"
        timepoint = f"Week {index * 4}"
        identifier = f"NCT{index:08d}"
        extra = {
            "Disease Indication Category": category,
            "Trial Arm Timepoint Description": timepoint,
            "Trial External Source": "Clinicaltrials.gov",
            "External Source Identifier": identifier,
        }
        expectations.append(
            _e5_row_expectation(
                trial,
                arm,
                target,
                category,
                positive,
                analysed,
                timepoint,
                "Clinicaltrials.gov",
                identifier,
            )
        )
        clinical.append(
            _raw_clinical_row(
                index,
                "Coincidemab",
                "PR_K1",
                trial=trial,
                arm=arm,
                x=positive,
                n=analysed,
                start=f"2020-01-{index:02d}",
                extra=extra,
            )
        )
    snapshot = _raw_producer_snapshot(tmp_path, clinical, [_raw_therapeutic_row("PR_K1")])
    _serve_raw_ac8(monkeypatch, snapshot)
    return expectations


def _e5_aria_identities(page: Any) -> dict[int, str]:
    """The per-point identity the chart publishes without hover."""
    aria = page.locator("#chart-e5").get_attribute("aria-label") or ""
    entries = re.findall(r"Point (\d+): (.*?) in (.*?)(?:; |$)", aria)
    assert entries, aria
    return {int(ordinal): identity for ordinal, identity, _category in entries}


def _e5_largest_px_group(
    points: list[tuple[int, float, float]], radius: float
) -> list[tuple[int, float, float]]:
    """The largest inclusive-radius group around one plotted centre, no chaining."""
    best: list[tuple[int, float, float]] = []
    for _, centre_x, centre_y in points:
        members = [
            point
            for point in points
            if math.hypot(point[1] - centre_x, point[2] - centre_y) <= radius + 1e-9
        ]
        if len(members) > len(best):
            best = members
    return best


def _e5_assert_labels_readable(page: Any, size: int) -> dict[str, Any]:
    """Non-hover readability: every ordinal painted legibly and separately."""
    geometry = _e5_comment_299_geometry(page)
    labels = geometry["labels"]
    assert len(labels) == size, (len(labels), size)
    assert sorted(int(label["text"]) for label in labels) == list(range(1, size + 1)), labels
    assert len(geometry["markers"]) == size, (len(geometry["markers"]), size)
    for label in labels:
        assert label["display"] != "none" and label["visibility"] != "hidden", label
        assert label["left"] >= -0.5 and label["right"] <= geometry["width"] + 0.5, label
        assert label["top"] >= -0.5 and label["bottom"] <= geometry["height"] + 0.5, label
    for index, first in enumerate(labels):
        for second in labels[index + 1 :]:
            assert not _point_box_overlaps(first, second), (first, second)
    fonts = page.evaluate(
        """() => [...document.querySelectorAll('#chart-e5 .chart-point-label')]
            .map((node) => parseFloat(getComputedStyle(node).fontSize))"""
    )
    assert len(fonts) == size and min(fonts) >= 11, fonts
    return geometry


def _e5_detail_cohort(page: Any) -> dict[str, str]:
    """The opened disclosure's exact cohort and source fields."""
    pairs = _detail_pairs_by_label(page)
    href = page.locator("#chart-detail-source").get_attribute("href")
    return {
        "Trial": pairs.get("Trial", ""),
        "Arm": pairs.get("Arm", ""),
        "ADA target": pairs.get("ADA target", ""),
        "ADA x / n": pairs.get("ADA x / n", ""),
        "ADA frequency at a timepoint": pairs.get("ADA frequency at a timepoint", ""),
        "Indication": pairs.get("Indication", ""),
        "Source": pairs.get("Source", ""),
        "Source identifier": pairs.get("Source identifier", ""),
        "Source link": href or "",
    }


def _e5_assert_exact_detail(page: Any, expected: dict[str, str], where: Any) -> None:
    detail = _e5_detail_cohort(page)
    for field in (
        "Trial",
        "Arm",
        "ADA target",
        "ADA x / n",
        "ADA frequency at a timepoint",
        "Indication",
        "Source",
        "Source identifier",
        "Source link",
    ):
        assert detail[field] == expected[field], (where, field, detail[field], expected[field])


def _e5_assert_group_evidence(
    page: Any,
    expectations: list[dict[str, str]],
    group_radius: float,
    group_size: int,
    group_keys: tuple[tuple[str, str], ...],
    touch: bool,
) -> None:
    """Readability, exact identity, the measured marker group and every control."""
    size = len(expectations)
    geometry = _e5_assert_labels_readable(page, size)
    identities = _e5_aria_identities(page)
    assert sorted(identities) == list(range(1, size + 1)), identities
    assert sorted(identities.values()) == sorted(
        expectation["identity"] for expectation in expectations
    ), identities

    # The plotted group is measured from the painted marker centres, with an
    # inclusive radius around one centre and no chaining.
    centres = [(marker["centerX"], marker["centerY"]) for marker in geometry["markers"]]
    assert len(centres) == size, (len(centres), size)
    points = [(position, x, y) for position, (x, y) in enumerate(centres)]
    group = _e5_largest_px_group(points, group_radius)
    assert len(group) == group_size, (group_radius, group)
    print(
        f"E5 revision-4 measured group radius {group_radius}: {len(group)} painted "
        f"markers at {sorted((round(x, 3), round(y, 3)) for _, x, y in group)[:1]}"
    )
    assert len(group_keys) == group_size, (group_keys, group_size)

    opened_all = set()
    for ordinal in range(1, size + 1):
        _activate_chart_button(page, f"Details point {ordinal}:", touch)
        detail = _e5_detail_cohort(page)
        key = (detail["Trial"], detail["Arm"], detail["ADA target"])
        candidates = [
            expectation
            for expectation in expectations
            if (expectation["Trial"], expectation["Arm"], expectation["ADA target"]) == key
        ]
        assert len(candidates) == 1, (ordinal, detail, candidates)
        _e5_assert_exact_detail(page, candidates[0], ordinal)
        _close_chart_detail(page, touch)
        opened_all.add(key)
    assert len(opened_all) == size, (len(opened_all), size)
    assert opened_all == {
        (expectation["Trial"], expectation["Arm"], expectation["ADA target"])
        for expectation in expectations
    }
    assert {(trial, arm) for trial, arm, _target in opened_all} >= set(group_keys)

    for viewport in ({"width": 844, "height": 390}, {"width": 390, "height": 844}):
        page.set_viewport_size(viewport)
        _wait_for_chart_reflow(page, "#chart-e5", ".chart-point-label", size)
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _e5_assert_labels_readable(page, size)


@pytest.mark.parametrize(("case", "amount", "accepted"), E5_REV4_BOUNDARY_CASES)
@pytest.mark.parametrize("measure", ("crossing", "overlap"))
@pytest.mark.parametrize(("profile", "scheme"), (("pixel7-chromium", "light"),))
def test_e5_rev4_one_pixel_boundary_through_the_painted_path(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
    amount: float,
    accepted: bool,
    measure: str,
    profile: str,
    scheme: str,
) -> None:
    """The inclusive 1 CSS px crossing/overlap boundary, measured after paint."""
    _e5_comment_316_coincident_source(tmp_path, monkeypatch, 4)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 390, "height": 844},
    )
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        _e5_comment_322_wait_for_associations(page, 4)
        base = _e5_segment((0.0, 0.0), (200.0, 0.0), "1")
        if measure == "crossing":
            second = _e5_segment((amount, -20.0), (amount, 20.0), "2")
            expected_measure = "endpoint-distance"
        else:
            second = _e5_segment((200.0 - amount, 0.0), (250.0 - amount, 0.0), "2")
            expected_measure = "overlap-length"
        _inject_e5_leader_segments(page, [base, second])
        geometry = _e5_crossing_geometry(page)
        leaders = {leader["point"]: leader for leader in geometry["leaders"]}
        for point in ("1", "2"):
            assert leaders[point]["drawnWidth"] > 0, leaders[point]
            assert leaders[point]["drawnHeight"] > 0, leaders[point]
            assert leaders[point]["opacity"] > 0.2, leaders[point]
        measured = _e5_measured_contacts(geometry)
        assert len(measured) == 1, measured
        contact = measured[0]
        assert contact["measure"] == expected_measure, contact
        assert abs(contact["measurement"] - amount) <= 1 / 64 + 1e-6, (case, contact)
        assert contact["tolerated"] is accepted, (case, contact)
        print(
            f"E5 revision-4 {measure} {case}: measured "
            f"{contact['measurement']:.6f} CSS px, tolerated={contact['tolerated']}"
        )
        if accepted:
            assert _e5_crossing_contacts(geometry) == [], contact
            _assert_e5_crossing_geometry_clean(geometry)
        else:
            assert _e5_crossing_contacts(geometry), contact
            with pytest.raises(AssertionError, match="E5 leader interiors cross"):
                _assert_e5_crossing_geometry_clean(geometry)
    finally:
        page.close()


@pytest.mark.parametrize(("variant", "second", "expected"), COMMENT_329_MIRRORS)
@pytest.mark.parametrize(("profile", "scheme"), (("pixel7-chromium", "light"),))
def test_e5_rev4_comment_329_mirrors_are_measured_tolerated_crossings(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    variant: str,
    second: tuple[float, float, float, float],
    expected: float,
    profile: str,
    scheme: str,
) -> None:
    """Both comment-329 mirrors are present as measured, tolerated crossings."""
    _e5_comment_316_coincident_source(tmp_path, monkeypatch, 4)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 390, "height": 844},
    )
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        _e5_comment_322_wait_for_associations(page, 4)
        _inject_e5_leader_segments(
            page,
            [
                _e5_segment((0.0, 0.0), (200.0, 0.0), "1"),
                _e5_segment(second[:2], second[2:], "2"),
                _e5_segment((250.0, 150.0), (300.0, 150.0), "3"),
                _e5_segment((300.0, 150.0), (300.0, 200.0), "4"),
            ],
        )
        geometry = _e5_crossing_geometry(page)
        measured = _e5_measured_contacts(geometry)
        pairs = {(contact["first"], contact["second"]): contact for contact in measured}
        assert ("1", "2") in pairs, measured
        contact = pairs[("1", "2")]
        assert contact["kind"] == "cross", contact
        assert contact["measure"] == "endpoint-distance", contact
        assert abs(contact["measurement"] - expected) <= 0.01, (variant, contact)
        assert contact["tolerated"] is True, contact
        assert pairs[("3", "4")]["tolerated"] is True, pairs[("3", "4")]
        assert _e5_crossing_contacts(geometry) == [], measured
        _assert_e5_crossing_geometry_clean(geometry)
        print(
            f"E5 revision-4 mirror {variant}: measured crossing "
            f"{contact['measurement']:.6f} CSS px from the nearest endpoint"
        )
    finally:
        page.close()


@pytest.mark.parametrize(
    ("inn", "product", "rows", "group_radius", "group_size", "group_keys"),
    (
        (
            OBINUTUZUMAB_WITNESS_INN,
            OBINUTUZUMAB_WITNESS_PRODUCT,
            OBINUTUZUMAB_WITNESS_ROWS,
            0.01,
            4,
            OBINUTUZUMAB_COINCIDENT_KEYS,
        ),
        (
            TANEZUMAB_WITNESS_INN,
            TANEZUMAB_WITNESS_PRODUCT,
            TANEZUMAB_WITNESS_ROWS,
            1.0,
            9,
            TANEZUMAB_NEAR_KEYS,
        ),
    ),
)
@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_e5_rev4_frozen_real_witness_groups(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    inn: str,
    product: str,
    rows: tuple[tuple[object, ...], ...],
    group_radius: float,
    group_size: int,
    group_keys: tuple[tuple[str, str], ...],
    profile: str,
    scheme: str,
) -> None:
    """Both pinned real witnesses: readable, grouped, reachable, exact source."""
    expectations = _e5_witness_source(tmp_path, monkeypatch, inn, product, rows)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 390, "height": 844},
    )
    touch = profile != "desktop-chromium"
    try:
        page.goto(f"{live_server}/therapeutics/{inn.lower()}", wait_until="load")
        _wait_enhanced(page)
        _e5_comment_322_wait_for_associations(page, len(rows))
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _e5_assert_group_evidence(page, expectations, group_radius, group_size, group_keys, touch)
    finally:
        page.close()


@pytest.mark.parametrize(
    ("counts", "group_radius", "group_size"),
    (
        (E5_TWELVE_COINCIDENT_COUNTS, 0.01, 12),
        (E5_TWELVE_NEAR_COUNTS, 1.0, 12),
    ),
)
@pytest.mark.parametrize(
    ("profile", "scheme"),
    [(profile, scheme) for profile in AC8_PROFILES for scheme in ("light", "dark")],
)
def test_e5_rev4_controlled_twelve_point_groups(
    request: Any,
    playwright_session: Any,
    browser: Any,
    open_page: Any,
    live_server: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    counts: tuple[tuple[int, int], ...],
    group_radius: float,
    group_size: int,
    profile: str,
    scheme: str,
) -> None:
    """Exactly twelve coincident and twelve near points, bound to every profile."""
    expectations = _e5_controlled_source(tmp_path, monkeypatch, counts)
    keys = tuple((expectation["Trial"], expectation["Arm"]) for expectation in expectations)
    page = _resize_page(
        request,
        playwright_session,
        browser,
        open_page,
        profile,
        scheme,
        viewport={"width": 390, "height": 844},
    )
    touch = profile != "desktop-chromium"
    try:
        page.goto(f"{live_server}/therapeutics/coincidemab", wait_until="load")
        _wait_enhanced(page)
        _e5_comment_322_wait_for_associations(page, len(counts))
        page.locator("#chart-e5").scroll_into_view_if_needed()
        _e5_assert_group_evidence(page, expectations, group_radius, group_size, keys, touch)
    finally:
        page.close()
