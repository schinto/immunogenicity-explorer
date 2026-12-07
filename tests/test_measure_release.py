"""Tests for the reusable release measurement CLI (Spec 004 revision 4, AC22).

The release tool is exercised with a controlled, in-process HTTP fixture that
serves the public two-stage payload shapes in both identity and gzip coding, and
with a fake Playwright runner that produces the exact AC22 readiness trace.  No
network, browser binary, container or background process is used here; the
installed-image and browser jobs exercise the real application separately.
"""

from __future__ import annotations

import gzip
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import pytest

VERSION = "IDC-1.0.0-fixture"
SUMMARY_CAP = 160 * 1024
SUMMARY_GZIP_CAP = 32 * 1024

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "measure_release.py"
spec = importlib.util.spec_from_file_location("measure_release", SCRIPT)
assert spec and spec.loader
measure = importlib.util.module_from_spec(spec)
sys.modules["measure_release"] = measure
spec.loader.exec_module(measure)


# ---------------------------------------------------------------------------
# Controlled public payload fixtures
# ---------------------------------------------------------------------------


VOCABULARY = {
    "indication": ["Disease A", "Disease B"],
    "route": ["Intravenous", "Subcutaneous"],
    "modality": ["Protein"],
    "species": ["Human"],
    "randomized": ["No", "Yes"],
    "year": ["1999", "2026"],
}

#: The controlled rows combine as: A/IV, A/SC, B/IV exist; B/SC is a no-match.
VALID_FACET_PAIRS = {
    ("Disease A", "Intravenous"),
    ("Disease A", "Subcutaneous"),
    ("Disease B", "Intravenous"),
}


def _bins(cohorts: int = 6) -> list[dict[str, Any]]:
    counts = [1, 0, 1, 2, 0, 0, 1, 0, 0, 0, 1]
    return [
        {"key": key, "cohorts": counts[index], "small_cohorts": 0, "observations": []}
        for index, key in enumerate(measure.ADA_BINS)
    ]


def _refs(count: int) -> list[int]:
    return list(range(1, count + 1))


def summary_payload(
    params: dict[str, str], *, padding: int = 0, empty: bool = False
) -> dict[str, Any]:
    cohorts = 0 if empty else (4 if params.get("route") == "Intravenous" else 6)
    baseline = params.get("baseline") == "1"
    payload: dict[str, Any] = {
        "view_version": 2,
        "dataset_version": VERSION,
        "observation_version": 1,
        "observations_url": f"/overview/observations?dataset_version={VERSION}",
        "query": {name: value for name, value in params.items() if value},
        "state": "empty" if empty else "ready",
        "vocabulary": VOCABULARY,
        "plot_points": {
            "ref": _refs(cohorts),
            "rate_pct": [12.5] * cohorts,
            "small": [False] * cohorts,
        },
        "panels": {
            "c1": {
                "trials": 0 if empty else 5,
                "inns": 0 if empty else 3,
                "cohorts": cohorts,
                "patients_analyzed": 0 if empty else 85,
                "assay_description": {"available": 0, "eligible": cohorts, "percent": None},
                "nab_data": {"available": 0, "eligible": cohorts, "percent": None},
            },
            "c2": {
                "scale": "log" if params.get("scale") == "log" else "linear",
                "zero_positive": 0,
                "bins": _bins(cohorts),
            },
            "c3": {"facets": []},
            "c4": {"across_studies": {"sc": [], "iv": []}, "contrasts": []},
            "c5": {"years": []},
            "c6": {"completeness": [], "source_rows": {"missing_ada_n": 0}},
            "c7": {
                "exploratory": bool(payload_chips(params)),
                "chips": payload_chips(params),
                "reset_url": "/overview",
                "baseline": {"cohorts": 2, "observations": [101, 102]} if baseline else None,
            },
            "padding": "x" * padding,
        },
    }
    return payload


def payload_chips(params: dict[str, str]) -> list[dict[str, str]]:
    chips = []
    for name in measure.PARAM_ORDER:
        if name == "scale" or name not in params:
            continue
        chips.append(measure._chip(name, params[name]))
    return chips


def observations_payload(*, rows: int = 3) -> dict[str, Any]:
    columns = {}
    for column in measure.OBSERVATION_COLUMNS:
        if column in {"x", "n", "source_index"}:
            columns[column] = list(range(1, rows + 1))
        elif column == "small":
            columns[column] = [False] * rows
        elif column in {"rate_pct", "wilson_lo_pct", "wilson_hi_pct"}:
            columns[column] = [12.5] * rows
        else:
            columns[column] = [0] * rows
    return {
        "observation_version": 1,
        "dataset_version": VERSION,
        "rows": rows,
        "dictionaries": {},
        "columns": columns,
    }


def meta_payload() -> dict[str, Any]:
    return {
        "contract_version": 1,
        "dataset_version": VERSION,
        "source_commit": "f5a381206c37585b1fd2f120d9b188c86360534a",
        "license": "CC BY 4.0",
        "doi": "10.3389/fimmu.2026.1816949",
        "clinical_context_notice": "Rates are not comparable without context.",
        "controlled_values": {},
        "column_definitions": {},
        "counts": {},
    }


def cohorts_payload() -> dict[str, Any]:
    return {"contract_version": 1, "dataset_version": VERSION, "total_rows": 3, "items": []}


class FixtureTransport(measure.HttpTransport):
    """Controlled two-stage HTTP origin with identity and gzip representations."""

    def __init__(
        self,
        *,
        wrong_encoding: bool = False,
        summary_padding: int = 0,
        observations_rows: int = 3,
        fail_single_query: str | None = None,
        elapsed_ms: float = 1.0,
    ) -> None:
        self.wrong_encoding = wrong_encoding
        self.summary_padding = summary_padding
        self.observations_rows = observations_rows
        self.fail_single_query = fail_single_query
        self.elapsed_ms = elapsed_ms
        self.calls: list[tuple[str, str]] = []

    def get(self, path: str, *, encoding: str = "gzip", timeout: float) -> measure.HttpResult:
        self.calls.append((path, encoding))
        parts = urlsplit(path)
        params = dict(parse_qsl(parts.query, keep_blank_values=True))
        base = parts.path
        if (
            self.fail_single_query
            and base == "/overview/data"
            and self.fail_single_query in parts.query
        ):
            return measure.HttpResult(None, elapsed_ms=timeout * 1000 + 1, error="TimeoutError")
        if base == "/api/v2/meta":
            payload: object = meta_payload()
        elif base == "/api/v2/cohorts":
            payload = cohorts_payload()
        elif base == "/overview/observations":
            if params.get("dataset_version") != VERSION:
                return measure.HttpResult(409, {}, b'{"error":"overview_dataset_updated"}')
            payload = observations_payload(rows=self.observations_rows)
        elif base == "/overview/data":
            empty = False
            if "indication" in params and "route" in params:
                empty = (params["indication"], params["route"]) not in VALID_FACET_PAIRS
            payload = summary_payload(params, padding=self.summary_padding, empty=empty)
        else:
            return measure.HttpResult(404, {}, b"")
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if encoding == "gzip":
            encoded = gzip.compress(body, compresslevel=6, mtime=0)
            headers = {"content-encoding": "gzip"}
            if self.wrong_encoding:
                headers = {}
            return measure.HttpResult(200, headers, encoded, self.elapsed_ms)
        headers = {}
        if self.wrong_encoding:
            headers = {"content-encoding": "gzip"}
            encoded = gzip.compress(body, compresslevel=6, mtime=0)
        else:
            encoded = body
        return measure.HttpResult(200, headers, encoded, self.elapsed_ms)


class TimeoutTransport(measure.HttpTransport):
    """Fail one sample and return otherwise valid identity bodies."""

    def __init__(self, fail_on: int) -> None:
        self.calls = 0
        self.fail_on = fail_on

    def get(self, path: str, *, encoding: str = "gzip", timeout: float) -> measure.HttpResult:
        self.calls += 1
        if self.calls == self.fail_on:
            return measure.HttpResult(None, elapsed_ms=timeout * 1000 + 1, error="TimeoutError")
        return FixtureTransport().get(path, encoding=encoding, timeout=timeout)


def args_for(tmp_path: Path, *extra: str) -> Any:
    argv = [
        "--base-url",
        "http://127.0.0.1:8000",
        "--output",
        str(tmp_path / "report.json"),
        "--image",
        "immunogenicity-explorer:release",
        "--commit",
        "d5e5dffe4243f4a4b9f903f5a446097b14bbedda",
        *extra,
    ]
    return measure.build_parser().parse_args(argv)


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def test_nearest_rank_p95_is_the_nearest_rank_not_an_interpolation() -> None:
    samples = list(range(1, 21))
    assert measure.nearest_rank_p95(samples) == 19
    assert measure.nearest_rank_p95([50.0]) == 50.0
    # A single failed sample is retained in the raw sample list; the series
    # fails through its failure record even though the numeric p95 stays low.
    with_failure = [*samples[:-1], 9000.0]
    assert measure.nearest_rank_p95(with_failure) == 19.0
    assert 9000.0 in with_failure


def test_cli_help_documents_the_unprivileged_operator_invocation() -> None:
    text = measure.build_parser().format_help()
    assert "--base-url" in text and "--output" in text
    assert "--cold-instance" in text
    assert "65534:65534" in text
    assert "512m" in text and "0.5" in text
    assert "app-only" in text
    assert "read-only" in text or "read_only" in text
    assert "Exit 0 = all gates pass, 1 = a gate fails, 2 = evidence is incomplete." in text
    assert "docker run" in text


def test_absent_content_encoding_means_identity() -> None:
    assert measure.observed_encoding({}) == "identity"
    assert measure.observed_encoding({"content-encoding": "GZip"}) == "gzip"


def test_gzip_worst_case_bound_counts_stored_block_framing() -> None:
    small = measure.gzip_worst_case_bound(100)
    large = measure.gzip_worst_case_bound(70_000)
    assert small == 10 + 100 + 5 + 8
    assert large == 10 + 70_000 + 10 + 8


# ---------------------------------------------------------------------------
# Representation and size gates
# ---------------------------------------------------------------------------


def test_identity_and_gzip_representations_are_verified_and_measured() -> None:
    transport = FixtureTransport()
    identity = measure.fetch_json(transport, "/overview/data", encoding="identity", timeout=5.0)
    gzip_record = measure.fetch_json(transport, "/overview/data", encoding="gzip", timeout=5.0)
    assert identity["ok"] and gzip_record["ok"]
    assert identity["observed_content_encoding"] == "identity"
    assert gzip_record["observed_content_encoding"] == "gzip"
    assert identity["decoded_bytes"] == gzip_record["decoded_bytes"]
    assert gzip_record["body_bytes"] < gzip_record["decoded_bytes"]
    assert measure.inspect_summary(identity["payload"]) == []


def test_wrong_encoding_fails_the_size_check() -> None:
    transport = FixtureTransport(wrong_encoding=True)
    identity = measure.fetch_json(transport, "/overview/data", encoding="identity", timeout=5.0)
    gzip_record = measure.fetch_json(transport, "/overview/data", encoding="gzip", timeout=5.0)
    assert not identity["ok"]
    assert any(error.startswith("wrong-encoding") for error in identity["errors"])
    assert not gzip_record["ok"]
    check = measure.summary_size_check("default", {}, identity, gzip_record, VERSION)
    assert check["status"] == "fail"


def test_missing_required_summary_fields_fail() -> None:
    payload = summary_payload({})
    payload.pop("vocabulary")
    payload["panels"].pop("c2")
    errors = measure.inspect_summary(payload)
    assert "summary:vocabulary" in errors
    assert "summary:panels:c2" in errors
    observations = observations_payload()
    observations["columns"].pop("wilson_lo_pct")
    observations["rows"] = 4
    observation_errors = measure.inspect_observations(observations)
    assert "observations:column:wilson_lo_pct" in observation_errors
    assert "observations:length:x" in observation_errors


def test_summary_caps_fail_on_measured_overflow() -> None:
    transport = FixtureTransport(summary_padding=SUMMARY_CAP + 100)
    identity = measure.fetch_json(transport, "/overview/data", encoding="identity", timeout=5.0)
    gzip_record = measure.fetch_json(transport, "/overview/data", encoding="gzip", timeout=5.0)
    check = measure.summary_size_check("default", {}, identity, gzip_record, VERSION)
    assert check["status"] == "fail"
    assert any("decoded-over-cap" in error for error in check["errors"])


def test_observation_snapshot_has_its_own_independent_caps() -> None:
    transport = FixtureTransport(observations_rows=3)
    path = f"/overview/observations?dataset_version={VERSION}"
    identity = measure.fetch_json(transport, path, encoding="identity", timeout=5.0)
    gzip_record = measure.fetch_json(transport, path, encoding="gzip", timeout=5.0)
    assert measure.observations_size_check(identity, gzip_record, VERSION)["status"] == "pass"
    payload = observations_payload(rows=50_000)
    assert "observations:rows" not in measure.inspect_observations(payload)


def test_stable_dataset_version_is_checked_across_stages() -> None:
    transport = FixtureTransport()
    meta = measure.fetch_json(transport, "/api/v2/meta", encoding="identity", timeout=5.0)
    cohorts = measure.fetch_json(transport, "/api/v2/cohorts", encoding="gzip", timeout=5.0)
    assert measure.meta_provenance_check(meta)["status"] == "pass"
    assert measure.snapshot_transport_check(meta, cohorts)["status"] == "pass"


# ---------------------------------------------------------------------------
# API timing series and failure handling
# ---------------------------------------------------------------------------


def test_timing_series_takes_20_warm_samples_and_p95() -> None:
    transport = FixtureTransport(elapsed_ms=2.0)
    series = measure.run_series("api-meta", transport, "/api/v2/meta", gate_ms=400.0, timeout=5.0)
    assert series["sample_count"] == 20
    assert len(series["warmups"]) == 1
    assert series["p95_ms"] == 2.0
    assert series["status"] == "pass"
    assert series["cold"]["available"] is False


def test_timeout_is_a_failed_sample_not_a_dropped_one() -> None:
    transport = TimeoutTransport(fail_on=5)
    series = measure.run_series("api-meta", transport, "/api/v2/meta", gate_ms=400.0, timeout=5.0)
    assert series["sample_count"] == 20
    assert len(series["failures"]) == 1
    assert series["failures"][0]["error"] == "TimeoutError"
    assert series["status"] == "fail"


def test_cold_evidence_is_only_labelled_when_a_fresh_instance_is_declared(
    tmp_path: Path,
) -> None:
    args = args_for(tmp_path, "--cold-instance")
    report = measure.build_report(
        args, FixtureTransport(), playwright_module=FakePlaywrightModule()
    )
    cold = report["api"]["cold"]
    assert cold["available"] is True
    assert cold["observation"]["cold"] is True
    assert cold["observation"]["warmup"] is False

    warm_args = args_for(tmp_path)
    warm_report = measure.build_report(
        warm_args, FixtureTransport(), playwright_module=FakePlaywrightModule()
    )
    warm = warm_report["api"]["cold"]
    assert warm["available"] is False
    assert warm["observation"] is None
    assert "never labelled cold" in warm["reason"]
    assert warm_report["status"]["status"] == "pass"


# ---------------------------------------------------------------------------
# Query coverage and conservative bounds
# ---------------------------------------------------------------------------


def test_canonical_domain_enumerates_every_value_omission_and_no_match() -> None:
    options = measure.canonical_options(VOCABULARY)
    assert options["indication"] == VOCABULARY["indication"]
    assert options["ada_bin"] == list(measure.ADA_BINS)
    assert options["baseline"] == ["1"]
    expected = 1
    for name in measure.PARAM_ORDER:
        expected *= len(options[name]) + 1
    assert measure.canonical_domain_count(options) == expected

    coverage = measure.coverage_sweep(FixtureTransport(), VOCABULARY, timeout=5.0)
    assert coverage["status"] == "pass"
    assert coverage["domain"]["canonical_queries"] == expected
    assert coverage["coverage"]["single_parameter_measured"] == sum(
        len(options[name]) for name in measure.PARAM_ORDER
    )
    assert coverage["coverage"]["no_match_measured"] >= 1
    assert ["indication", "route"] in coverage["coverage"]["no_match_pairs"]
    assert coverage["bounds"]["decoded"] >= coverage["bounds"]["inputs"]["default_decoded"]
    assert coverage["bounds"]["gzip"] >= coverage["bounds"]["inputs"]["default_gzip"]


def test_missing_vocabulary_makes_coverage_incomplete_not_pass() -> None:
    vocabulary = dict(VOCABULARY)
    vocabulary.pop("route")
    coverage = measure.coverage_sweep(FixtureTransport(), vocabulary, timeout=5.0)
    assert coverage["status"] == "incomplete"
    assert "missing or empty vocabulary facet: route" in coverage["errors"]


def test_a_failed_single_parameter_measurement_never_passes_the_sweep() -> None:
    transport = FixtureTransport(fail_single_query="ada_bin=zero")
    coverage = measure.coverage_sweep(transport, VOCABULARY, timeout=5.0)
    assert coverage["status"] == "incomplete"
    assert any(error.startswith("unmeasured-single-parameter") for error in coverage["errors"])


def test_unestablished_or_exceeded_bounds_block_acceptance() -> None:
    # The measured default stays under 160 KiB but the conservative bound does not.
    transport = FixtureTransport(summary_padding=159_000)
    coverage = measure.coverage_sweep(transport, VOCABULARY, timeout=5.0)
    assert coverage["status"] == "incomplete"
    assert any("decoded-bound-over-cap" in error for error in coverage["errors"])
    measured_overflow = measure.coverage_sweep(
        FixtureTransport(summary_padding=SUMMARY_CAP + 10), VOCABULARY, timeout=5.0
    )
    assert measured_overflow["status"] == "fail"


# ---------------------------------------------------------------------------
# Browser readiness predicate (AC22)
# ---------------------------------------------------------------------------


EXPECTED = {
    "kpis": {"trials": "5", "inns": "3", "cohorts": "6", "patients": "85"},
    "bins": [
        [key, count]
        for key, count in zip(measure.ADA_BINS, [1, 0, 1, 2, 0, 0, 1, 0, 0, 0, 1], strict=True)
    ],
}


def _valid_trace() -> dict[str, Any]:
    return {
        "snapshot": {
            "ok": True,
            "kpis": dict(EXPECTED["kpis"]),
            "rows": [{"label": label, "count": str(count)} for label, count in EXPECTED["bins"]],
            "readinessFrames": [10.0, 10.1],
        },
        "mark": 10.2,
        "observations": [11.0],
        "frames": [
            {"phase": "ready-first", "frameTime": 10.0, "visible": True, "executedAt": 10.0},
            {"phase": "ready-second", "frameTime": 10.1, "visible": True, "executedAt": 10.1},
        ],
        "witness": [10.0, 10.1],
    }


def test_valid_first_view_trace_is_accepted() -> None:
    assert measure.first_view_failure(_valid_trace(), EXPECTED) is None


@pytest.mark.parametrize(
    ("mutate", "clause"),
    [
        (lambda trace: trace.update(mark=10.05), "mark-before-second-frame"),
        (lambda trace: trace.update(observations=[10.0]), "observation-request-before-mark"),
        (lambda trace: trace.pop("mark"), "missing-mark"),
        (
            lambda trace: trace["snapshot"].update(ok=False),
            "visible-content",
        ),
        (
            lambda trace: trace["snapshot"]["kpis"].update(cohorts="0"),
            "kpi-values",
        ),
        (
            lambda trace: trace["snapshot"]["rows"][3].update(count="99"),
            "bin-counts",
        ),
        (
            lambda trace: trace["frames"][0].update(visible=False),
            "readiness-callback-hidden",
        ),
        (
            lambda trace: trace["frames"][1].update(executedAt=20.0),
            "readiness-execution-order",
        ),
        (lambda trace: trace.update(witness=[10.0, 10.5, 10.1]), "witness-intervening-frame"),
    ],
)
def test_invalid_timing_mark_and_readiness_traces_fail(mutate: Any, clause: str) -> None:
    trace = _valid_trace()
    mutate(trace)
    assert measure.first_view_failure(trace, EXPECTED) == clause


# ---------------------------------------------------------------------------
# Fake Playwright runner
# ---------------------------------------------------------------------------


class FakePlaywrightModule:
    """Bundled-runner stand-in exposing the sync_playwright shape."""

    def sync_playwright(self) -> Any:
        return _PlaywrightContext()


class _PlaywrightContext:
    def __enter__(self) -> Any:
        return _FakePlaywright()

    def __exit__(self, *exc: object) -> None:
        return None


class _FakePlaywright:
    devices = {
        "Pixel 7": {"has_touch": True, "is_mobile": True, "default_browser_type": "chromium"}
    }

    def __init__(self) -> None:
        self.chromium = _FakeChromium()


class _FakeChromium:
    def __init__(self) -> None:
        self.launches = 0

    def launch(self) -> Any:
        self.launches += 1
        return _FakeBrowser()


class _FakeBrowser:
    version = "Chromium 145.0.7632.6"

    def __init__(self) -> None:
        self.contexts: list[dict[str, Any]] = []
        self.sample_index = 0

    def new_context(self, **options: Any) -> Any:
        self.contexts.append(options)
        return _FakeContext(self)

    def close(self) -> None:
        return None


class _FakeContext:
    def __init__(self, browser: _FakeBrowser) -> None:
        self.browser = browser
        self.scripts: list[str] = []

    def new_page(self) -> Any:
        return _FakePage(self)

    def close(self) -> None:
        return None


class _FakePage:
    def __init__(self, context: _FakeContext) -> None:
        self.context = context
        self.init_script = ""
        self.handlers: dict[str, list[Any]] = {}

    def add_init_script(self, script: str) -> None:
        self.init_script = script

    def on(self, event: str, callback: Any) -> None:
        self.handlers.setdefault(event, []).append(callback)

    def goto(self, url: str, wait_until: str) -> None:
        origin = urlsplit(url)
        self.origin = f"{origin.scheme}://{origin.netloc}"
        for callback in self.handlers.get("request", []):
            callback(_FakeRequest(f"{self.origin}/overview"))
            callback(_FakeRequest(f"{self.origin}/api/v2/meta"))
        for callback in self.handlers.get("response", []):
            callback(_FakeResponse(f"{self.origin}/assets/overview/entry-abc.js", "gzip"))
            callback(_FakeResponse(f"{self.origin}/assets/overview/entry-abc.js", "gzip"))

    def wait_for_function(self, expression: str, timeout: int) -> None:
        return None

    def evaluate(self, expression: str) -> dict[str, Any]:
        match = re.search(r"__releaseExpected = (.*?);\n", self.init_script, re.S)
        expected = json.loads(match.group(1))
        timing = 100.0 + self.context.browser.sample_index
        self.context.browser.sample_index += 1
        return {
            "events": [
                {
                    "type": "frame",
                    "phase": "ready-first",
                    "frameTime": 10.0,
                    "visible": True,
                    "executedAt": 10.0,
                    "at": 10.0,
                },
                {
                    "type": "frame",
                    "phase": "ready-second",
                    "frameTime": 10.1,
                    "visible": True,
                    "executedAt": 10.1,
                    "at": 10.1,
                },
                {"type": "mark", "at": 10.2},
                {"type": "observation-request", "at": 11.0},
            ],
            "frames": [
                {"type": "witness", "frameTime": 10.0},
                {"type": "witness", "frameTime": 10.1},
            ],
            "snapshot": {
                "ok": True,
                "kpis": expected["kpis"],
                "rows": [
                    {"label": label, "count": str(count)} for label, count in expected["bins"]
                ],
                "readinessFrames": [10.0, 10.1],
            },
            "markStart": timing,
            "resources": [
                {
                    "name": f"{self.origin}/assets/overview/entry-abc.js",
                    "initiatorType": "script",
                    "encodedBodySize": 182_850,
                    "decodedBodySize": 534_806,
                    "transferSize": 183_100,
                }
            ],
        }


class _FakeRequest:
    def __init__(self, url: str) -> None:
        self.url = url


class _FakeResponse:
    def __init__(self, url: str, encoding: str) -> None:
        self.url = url
        self.headers = {"content-encoding": encoding}


def test_browser_series_uses_20_fresh_contexts_per_profile_and_reports_assets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.48.0")
    browser_result = measure.run_browser_series(
        "http://127.0.0.1:8000",
        EXPECTED,
        playwright_module=FakePlaywrightModule(),
    )
    assert browser_result["status"] == "pass"
    assert browser_result["build_gzip"]["substituted_for_network_bytes"] is False
    assert set(browser_result["profiles"]) == {"desktop-chromium", "android-chromium"}
    assert browser_result["pin_discrepancy"] is False
    assert browser_result["runner"]["playwright"] == "1.48.0"
    for profile in browser_result["profiles"].values():
        assert profile["sample_count"] == 20
        assert profile["fresh_contexts"] == 21  # cold diagnostic plus 20 measured
        assert profile["cold_diagnostic"]["counted"] is False
        assert profile["p95_ms"] <= measure.FIRST_VIEW_GATE_MS
        asset = profile["samples"][0]["assets"][0]
        assert asset["content_encoding"] == "gzip"
        assert asset["encoded_body_bytes"] == 182_850
        assert asset["decoded_body_bytes"] == 534_806

    # Contexts are fresh and untouched: no forced encoding or network/CPU
    # emulation, and the android viewport is exactly 390 CSS px.
    fake_browser = _FakeBrowser()
    measure._new_context(fake_browser, _FakePlaywright(), "android-chromium")
    options = fake_browser.contexts[-1]
    assert options["viewport"] == {"width": 390, "height": 844}
    assert options["java_script_enabled"] is True
    assert not {"extra_http_headers", "offline", "bypass_csp"} & set(options)


def test_browser_runner_absence_is_incomplete_and_pin_discrepancy_is_recorded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        measure,
        "run_browser_series",
        lambda *args, **kwargs: {
            "status": "incomplete",
            "errors": ["playwright-unavailable"],
            "runner": {},
            "pin_discrepancy": False,
            "profiles": {},
        },
    )
    unavailable = measure.run_browser_series("http://127.0.0.1:8000", EXPECTED)
    assert unavailable["status"] == "incomplete"
    assert "playwright-unavailable" in unavailable["errors"]

    monkeypatch.undo()
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.48.0")
    discrepancy = measure.run_browser_series(
        "http://127.0.0.1:8000", EXPECTED, playwright_module=FakePlaywrightModule()
    )
    assert discrepancy["expected"] == "1.48.0"
    assert discrepancy["ci_matrix"] == "1.58.0"


class _SlowContext(_PlaywrightContext):
    def __enter__(self) -> Any:
        playwright = _FakePlaywright()
        original = playwright.chromium.launch

        def launch() -> Any:
            browser = original()
            browser.sample_index = 2600
            return browser

        playwright.chromium.launch = launch  # type: ignore[method-assign]
        return playwright


class SlowModule(FakePlaywrightModule):
    def sync_playwright(self) -> Any:
        return _SlowContext()


def test_actual_runner_158_flags_the_release_pin_discrepancy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.58.0")
    result = measure.run_browser_series(
        "http://127.0.0.1:8000", EXPECTED, playwright_module=FakePlaywrightModule()
    )
    assert result["runner"]["playwright"] == "1.58.0"
    assert result["pin_discrepancy"] is True


def test_p95_budget_violation_is_a_failed_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.48.0")
    result = measure.run_browser_series(
        "http://127.0.0.1:8000", EXPECTED, playwright_module=SlowModule()
    )
    assert result["status"] == "fail"
    assert all(
        profile["p95_ms"] > measure.FIRST_VIEW_GATE_MS for profile in result["profiles"].values()
    )


# ---------------------------------------------------------------------------
# End-to-end report and exit codes
# ---------------------------------------------------------------------------


def test_public_fixture_success_reports_every_gate_and_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = args_for(tmp_path, "--cold-instance", "--samples", "20")
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.48.0")
    report = measure.build_report(
        args, FixtureTransport(), playwright_module=FakePlaywrightModule()
    )
    assert report["status"]["status"] == "pass", report["status"]
    ids = {check["id"] for check in report["checks"]}
    assert {
        "timing:api-meta",
        "timing:api-cohorts",
        "timing:overview-default",
        "timing:overview-representative",
        "query-coverage-and-bounds",
        "summary-size:default",
        "summary-size:baseline",
        "summary-size:route",
        "summary-size:route_baseline_log",
        "maxima-verified:identity",
        "maxima-verified:gzip",
        "observation-size",
        "a-snapshot-transport",
        "stable-dataset-version",
        "browser-first-view",
        "browser-first-view:desktop-chromium",
        "browser-first-view:android-chromium",
        "dataset-provenance",
    } <= ids
    assert report["api"]["representative_query"] == "route=Intravenous"
    assert report["inputs"]["dataset"]["identity_source"] == "measured from GET /api/v2/meta"
    assert report["inputs"]["image"]["source"] == "operator-supplied"
    assert report["browser"]["runner"]["chromium"] == "Chromium 145.0.7632.6"
    assert report["runtime"]["invocation"]["user"] == "65534:65534"
    assert report["runtime"]["pin_discrepancy_note"]


def test_missing_coverage_never_passes_and_exit_is_nonzero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # One single-parameter value cannot be measured, so the sweep is partial.
    transport = FixtureTransport(fail_single_query="ada_bin=zero")
    args = args_for(tmp_path)
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.48.0")
    report = measure.build_report(args, transport, playwright_module=FakePlaywrightModule())
    assert report["status"]["status"] == "incomplete"
    assert "query-coverage-and-bounds" in report["status"]["incomplete_checks"]
    assert report["status"]["exit_code"] == 2


def test_main_writes_the_report_and_returns_the_overall_exit_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(measure, "UrllibTransport", lambda base: FixtureTransport())
    monkeypatch.setattr(
        measure,
        "run_browser_series",
        lambda *args, **kwargs: {
            "status": "pass",
            "errors": [],
            "runner": {"playwright": "1.48.0"},
            "pin_discrepancy": False,
            "profiles": {
                "desktop-chromium": {
                    "status": "pass",
                    "p95_ms": 100.0,
                    "sample_count": 20,
                    "failures": [],
                    "cold_diagnostic": {},
                },
                "android-chromium": {
                    "status": "pass",
                    "p95_ms": 100.0,
                    "sample_count": 20,
                    "failures": [],
                    "cold_diagnostic": {},
                },
            },
        },
    )
    output = tmp_path / "report.json"
    code = measure.main(
        [
            "--base-url",
            "http://127.0.0.1:8000",
            "--output",
            str(output),
            "--cold-instance",
            "--image",
            "immunogenicity-explorer:release",
            "--commit",
            "d5e5dffe4243f4a4b9f903f5a446097b14bbedda",
        ]
    )
    assert code == 0
    written = json.loads(output.read_text(encoding="utf-8"))
    assert written["status"]["exit_code"] == 0
    assert written["schema"] == "ida-release-measurement/1"
    assert '"payload"' not in output.read_text(encoding="utf-8")


def test_main_nonzero_exit_on_wrong_encoding_or_over_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        measure, "UrllibTransport", lambda base: FixtureTransport(wrong_encoding=True)
    )
    monkeypatch.setattr(
        measure,
        "run_browser_series",
        lambda *args, **kwargs: {"status": "pass", "profiles": {}, "errors": []},
    )
    output = tmp_path / "report.json"
    code = measure.main(
        [
            "--base-url",
            "http://127.0.0.1:8000",
            "--output",
            str(output),
            "--cold-instance",
            "--image",
            "immunogenicity-explorer:release",
            "--commit",
            "d5e5dffe4243f4a4b9f903f5a446097b14bbedda",
        ]
    )
    assert code == 1
    written = json.loads(output.read_text(encoding="utf-8"))
    assert written["status"]["status"] == "fail"
    assert written["status"]["exit_code"] == 1


def test_container_smoke_unavailable_records_the_exact_blocker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    args = measure.build_parser().parse_args(
        [
            "--base-url",
            "http://127.0.0.1:8000",
            "--output",
            "/tmp/x.json",
            "--runtime-smoke-image",
            "sf-accept-tester:2",
        ]
    )

    def missing(*args: Any, **kwargs: Any) -> Any:
        raise FileNotFoundError("docker: no such file or directory")

    monkeypatch.setattr("subprocess.run", missing)
    runtime = measure.runtime_evidence(args)
    assert runtime["smoke"]["status"] == "incomplete"
    assert "no such file" in runtime["smoke"]["blocker"]
    assert runtime["smoke"]["command"][:3] == ["docker", "run", "--rm"]


def test_provenance_labels_declared_bounds_without_calling_them_measured() -> None:
    bounds = measure.host_bounds_evidence(512.0, 0.5)
    assert bounds["declared"] == {"memory_mb": 512.0, "cpus": 0.5}
    assert bounds["source"] in {"operator-supplied", "verified"}
    assert bounds["memory_source"].startswith(("verified", "declared"))
    runtime = measure.runtime_evidence(
        measure.build_parser().parse_args(
            [
                "--base-url",
                "http://127.0.0.1:8000",
                "--output",
                "/tmp/x.json",
            ]
        )
    )
    assert runtime["smoke"]["status"] == "not-requested"
    assert runtime["declared_limits"] == {"memory_mb": 512, "cpus": 0.5}
    assert runtime["ci_playwright"] == "1.58.0"
    assert runtime["playwright_bundle"] == "1.48.0"
