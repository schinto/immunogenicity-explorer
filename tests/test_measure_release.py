"""Tests for the reusable release measurement CLI (Spec 004 revision 4, AC22).

The release tool is exercised with a controlled, in-process HTTP origin that
serves the public two-stage payload shapes in both identity and gzip coding, and
with a fake Playwright runner that produces the AC22 readiness trace.  No
external network, browser binary, container or background process is used here;
the installed-image and browser jobs exercise the real application separately.

Round-1 review regressions are explicit: a reproducible sampled size gate with
overlaps instead of a heuristic ceiling or exhaustive sweep, validated canonical
echoes and datasets, a complete measured sample for the maxima (including the
empty default), pinned provenance and complete A/detail reconciliation, corrupt
gzip and malformed dictionary handling, valid warm-ups and final-byte deadlines,
the shipped ``__overviewPhase`` hook, a genuine mark-start gate with asset
evidence, a 20-sample browser requirement, a persistent writable report mount,
and honest tester/app runtime provenance.
"""

from __future__ import annotations

import gzip
import hashlib
import importlib.util
import json
import sys
import urllib.error
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import pytest

VERSION = "1.0.0"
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
    "indication": ["Disease A"],
    "route": ["Intravenous", "Subcutaneous"],
    "modality": ["Protein"],
    "species": ["Human"],
    "randomized": ["Yes"],
    "year": ["2026"],
}

#: A second indication gives a genuine no-match pair for coverage tests.
NO_MATCH_VOCABULARY = {**VOCABULARY, "indication": ["Disease A", "Disease B"]}

#: The controlled rows combine as A/IV, A/SC, B/IV exist; B/SC is a no-match.
VALID_FACET_PAIRS = {
    ("Disease A", "Intravenous"),
    ("Disease A", "Subcutaneous"),
    ("Disease B", "Intravenous"),
}


def _bins(cohorts: int) -> list[dict[str, Any]]:
    counts = [1, 0, 1, 2, 0, 0, 1, 0, 0, 0, 1]
    return [
        {"key": key, "cohorts": counts[index], "small_cohorts": 0, "observations": []}
        for index, key in enumerate(measure.ADA_BINS)
    ]


def _refs(count: int) -> list[int]:
    return list(range(1, count + 1))


def _padding_text(length: int) -> str:
    """Deterministic high-entropy text so padding also survives gzip."""
    chunks: list[str] = []
    total = 0
    counter = 0
    while total < length:
        chunk = hashlib.sha256(str(counter).encode("ascii")).hexdigest()
        chunks.append(chunk)
        total += len(chunk)
        counter += 1
    return "".join(chunks)[:length]


def payload_chips(params: dict[str, str]) -> list[dict[str, str]]:
    chips = []
    for name in measure.PARAM_ORDER:
        if name == "scale" or not params.get(name):
            continue
        chips.append({"param": name, "value": params[name], "label": f"{name}: {params[name]}"})
    return chips


def summary_payload(
    params: dict[str, str],
    *,
    padding: int = 0,
    empty: bool = False,
    version: str = VERSION,
) -> dict[str, Any]:
    cohorts = 0 if empty else (4 if params.get("route") == "Intravenous" else 6)
    baseline = params.get("baseline") == "1"
    return {
        "view_version": 2,
        "dataset_version": version,
        "observation_version": 1,
        "observations_url": f"/overview/observations?dataset_version={version}",
        "query": measure.canonical_echo(params),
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
                "assay_description": {
                    "available": 0,
                    "eligible": cohorts,
                    "percent": None,
                },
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
            "c6": {
                "completeness": [
                    {
                        "key": field,
                        "share": {
                            "available": 0,
                            "eligible": cohorts,
                            "percent": None if cohorts == 0 else 0.0,
                        },
                        "states": [
                            {"key": state, "cohorts": 0} for state in measure.GAP_STATES[field]
                        ],
                    }
                    for field in measure.GAP_FIELDS
                ],
                "source_rows": {key: 0 for key in measure.DIAGNOSTIC_KEYS},
            },
            "c7": {
                "exploratory": bool(payload_chips(params)),
                "chips": payload_chips(params),
                "reset_url": "/overview",
                "baseline": {"cohorts": 2, "observations": [101, 102]} if baseline else None,
            },
            "padding": _padding_text(padding),
        },
    }


#: Complete A rows and their detail projections.  A's selected set is all three
#: rows here (two exposed, one naive), and the C1 counts in summary_payload are
#: independent first-view values.
FIXTURE_ROWS: tuple[dict[str, Any], ...] = (
    {
        "source_index": 1,
        "trial": "T1",
        "arm": "1",
        "target": "ADA",
        "inn": "Drug A",
        "source_type": "Clinicaltrials.gov",
        "identifier": "NCT00000001",
        "exposure": "exposed",
        "x": 1,
        "n": 10,
        "rate_pct": 10.0,
        "wilson": [1.0, 20.0],
    },
    {
        "source_index": 2,
        "trial": "T1",
        "arm": "2",
        "target": "ADA",
        "inn": "Drug A",
        "source_type": "Clinicaltrials.gov",
        "identifier": "NCT00000002",
        "exposure": "naive",
        "x": 1,
        "n": 10,
        "rate_pct": 10.0,
        "wilson": [1.0, 20.0],
    },
    {
        "source_index": 3,
        "trial": "T1",
        "arm": "3",
        "target": "ADA",
        "inn": "Drug A",
        "source_type": "Clinicaltrials.gov",
        "identifier": "NCT00000003",
        "exposure": "exposed",
        "x": 1,
        "n": 20,
        "rate_pct": 5.0,
        "wilson": [1.0, 15.0],
    },
)


def _row_source_href(row: dict[str, Any]) -> str:
    return f"https://clinicaltrials.gov/study/{row['identifier']}"


def _row_clinical(row: dict[str, Any]) -> dict[str, str]:
    return {
        "Trial ID": row["trial"],
        "Molecule Assessed for ADA INN Name": row["inn"],
        "Trial External Source": row["source_type"],
        "External Source Identifier": row["identifier"],
    }


def _row_derived(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "selected_timepoint": True,
        "exposure": row["exposure"],
        "cohort_key": [row["trial"], row["arm"], row["target"]],
        "ada_x": row["x"],
        "ada_n": row["n"],
        "ada_rate_percent": row["rate_pct"],
        "source_ada_percent": None,
        "ada_discrepancy_pp": None,
        "ada_discrepancy_flag": False,
        "wilson95": list(row["wilson"]),
    }


def _text_dictionary_column(values: list[str | None]) -> tuple[list[str], list[int | None]]:
    dictionary = sorted({value for value in values if value is not None})
    index = {value: position for position, value in enumerate(dictionary)}
    cells = [None if value is None else index[value] for value in values]
    return dictionary, cells


def observations_payload(
    rows: int | None = None,
    *,
    source_rows: tuple[dict[str, Any], ...] = FIXTURE_ROWS,
    version: str = VERSION,
) -> dict[str, Any]:
    """A complete detail snapshot matching A's selected rows by default."""
    selected = list(source_rows)
    if rows is not None:
        selected = selected[:rows]
    text_values: dict[str, list[str | None]] = {
        "trial_id": [row["trial"] for row in selected],
        "arm_id": [row["arm"] for row in selected],
        "ada_target": [row["target"] for row in selected],
        "inn": [row["inn"] for row in selected],
        "source_type": [row["source_type"] for row in selected],
        "source_identifier": [row["identifier"] for row in selected],
        "source_href": [_row_source_href(row) for row in selected],
        "exposure": [row["exposure"] for row in selected],
    }
    dictionaries: dict[str, list[str]] = {}
    columns: dict[str, list[Any]] = {}
    for name, values in text_values.items():
        dictionaries[name], columns[name] = _text_dictionary_column(values)
    columns.update(
        {
            "source_index": [row["source_index"] for row in selected],
            "x": [row["x"] for row in selected],
            "n": [row["n"] for row in selected],
            "rate_pct": [row["rate_pct"] for row in selected],
            "wilson_lo_pct": [row["wilson"][0] for row in selected],
            "wilson_hi_pct": [row["wilson"][1] for row in selected],
            "source_rate_pct": [None] * len(selected),
            "discrepancy_pp": [None] * len(selected),
            "small": [row["n"] < 10 for row in selected],
        }
    )
    return {
        "observation_version": 1,
        "dataset_version": version,
        "rows": len(selected),
        "dictionaries": dictionaries,
        "columns": {name: columns[name] for name in measure.OBSERVATION_COLUMNS},
    }


def fixture_counts() -> dict[str, Any]:
    exposed = [row for row in FIXTURE_ROWS if row["exposure"] == "exposed"]
    naive = [row for row in FIXTURE_ROWS if row["exposure"] == "naive"]
    return {
        "source_rows": len(FIXTURE_ROWS),
        "selected_exposed": {
            "cohorts": len(exposed),
            "distinct_trials": 1,
            "distinct_inns": 1,
            "sum_ada_n": sum(row["n"] for row in exposed),
        },
        "selected_naive": {
            "cohorts": len(naive),
            "distinct_trials": 1,
            "distinct_inns": 1,
            "sum_ada_n": sum(row["n"] for row in naive),
        },
    }


def meta_payload(
    *,
    source_commit: str = measure.TRUSTED_SOURCE_COMMIT,
    dataset_version: str = VERSION,
    counts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "contract_version": 1,
        "dataset_version": dataset_version,
        "source_commit": source_commit,
        "license": measure.TRUSTED_LICENSE,
        "doi": measure.TRUSTED_DOI,
        "clinical_context_notice": "Rates are not comparable without context.",
        "controlled_values": {"route": {"values": ["Intravenous"]}},
        "column_definitions": {"Trial ID": {"definition": "trial identifier"}},
        "counts": counts if counts is not None else fixture_counts(),
    }


def cohorts_payload(
    *,
    rows: tuple[dict[str, Any], ...] = FIXTURE_ROWS,
    total_rows: int | None = None,
) -> dict[str, Any]:
    items = [
        {
            "source_index": row["source_index"],
            "clinical": _row_clinical(row),
            "therapeutic": None,
            "derived": _row_derived(row),
        }
        for row in rows
    ]
    return {
        "contract_version": 1,
        "dataset_version": VERSION,
        "total_rows": len(items) if total_rows is None else total_rows,
        "items": items,
    }


class FixtureTransport(measure.HttpTransport):
    """Controlled two-stage HTTP origin with identity and gzip representations."""

    def __init__(
        self,
        *,
        wrong_encoding: bool = False,
        summary_padding: int = 0,
        default_padding: int = 0,
        maximize_query: str | None = None,
        maximize_padding: int = 0,
        observations_rows: int = 3,
        fail_single_query: str | None = None,
        elapsed_ms: float = 2.0,
        no_narrower: bool = False,
        serve_default_for: frozenset[str] = frozenset(),
        stale_version_for: frozenset[str] = frozenset(),
        differ_encodings: bool = False,
        corrupt_gzip: bool = False,
        meta: dict[str, Any] | None = None,
        cohorts: dict[str, Any] | None = None,
        observations: dict[str, Any] | None = None,
        summary_mutator: Any = None,
    ) -> None:
        self.wrong_encoding = wrong_encoding
        self.summary_padding = summary_padding
        self.default_padding = default_padding
        self.maximize_query = maximize_query
        self.maximize_padding = maximize_padding
        self.observations_rows = observations_rows
        self.fail_single_query = fail_single_query
        self.elapsed_ms = elapsed_ms
        self.no_narrower = no_narrower
        self.serve_default_for = serve_default_for
        self.stale_version_for = stale_version_for
        self.differ_encodings = differ_encodings
        self.corrupt_gzip = corrupt_gzip
        self.meta = meta or meta_payload()
        self.cohorts = cohorts or cohorts_payload()
        self.observations = observations
        self.summary_mutator = summary_mutator
        self.calls: list[tuple[str, str]] = []

    def _summary(self, params: dict[str, str]) -> dict[str, Any]:
        query = measure.canonical_query(params)
        if query in self.serve_default_for:
            return summary_payload({})
        empty = False
        if "indication" in params and "route" in params:
            empty = (params["indication"], params["route"]) not in VALID_FACET_PAIRS
        padding = self.summary_padding
        if not params:
            padding += self.default_padding
        if self.maximize_query is not None and query == self.maximize_query:
            padding += self.maximize_padding
        version = VERSION if query not in self.stale_version_for else "0099.9.9"
        payload = summary_payload(params, padding=padding, empty=empty, version=version)
        if self.no_narrower:
            payload["panels"]["c1"]["cohorts"] = 6
        if self.summary_mutator is not None:
            self.summary_mutator(params, payload)
        return payload

    def get(self, path: str, *, encoding: str = "gzip", timeout: float) -> measure.HttpResult:
        self.calls.append((path, encoding))
        parts = urlsplit(path)
        params = dict(parse_qsl(parts.query, keep_blank_values=True))
        base = parts.path
        if (
            self.fail_single_query
            and base == "/overview/data"
            and params.get("ada_bin") == self.fail_single_query
        ):
            return measure.HttpResult(None, elapsed_ms=timeout * 1000 + 1, error="TimeoutError")
        if base == "/api/v2/meta":
            payload: object = self.meta
        elif base == "/api/v2/cohorts":
            payload = self.cohorts
        elif base == "/overview/observations":
            if params.get("dataset_version") != VERSION:
                return measure.HttpResult(409, {}, b'{"error":"overview_dataset_updated"}')
            payload = self.observations or observations_payload(rows=self.observations_rows)
        elif base == "/overview/data":
            payload = self._summary(params)
        else:
            return measure.HttpResult(404, {}, b"")
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if encoding == "gzip":
            if self.corrupt_gzip:
                return measure.HttpResult(
                    200, {"content-encoding": "gzip"}, b"\x1f\x8b\x08\x00broken", self.elapsed_ms
                )
            if self.differ_encodings:
                body = body + b" "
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


@pytest.fixture
def release_uid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(measure.os, "getuid", lambda: 65534)
    monkeypatch.setattr(measure.os, "getgid", lambda: 65534)


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def test_nearest_rank_p95_is_the_nearest_rank_not_an_interpolation() -> None:
    assert measure.nearest_rank_p95(list(range(1, 21))) == 19
    assert measure.nearest_rank_p95([50.0]) == 50.0
    with_failure = [*range(1, 20), 9000.0]
    assert measure.nearest_rank_p95(with_failure) == 19.0
    assert 9000.0 in with_failure


def test_cli_help_documents_a_runnable_private_unprivileged_invocation() -> None:
    text = measure.build_parser().format_help()
    assert "--base-url" in text and "--output" in text
    assert "--cold-instance" in text
    assert "65534:65534" in text
    assert "app-only" in text
    assert "--tmpfs /tmp" in text and "TMPDIR=/tmp" in text
    # The report directory is a persistent, explicitly writable bind mount owned
    # by UID/GID 65534 -- never container tmpfs that disappears with --rm.
    assert '"$PWD/release-evidence:/report:rw"' in text
    assert "chown 65534:65534 release-evidence" in text
    assert "--tmpfs /report" not in text
    assert "--output /report/release-evidence.json" in text
    # The script mount stays read-only and the network stays app-only.
    assert "/measure/measure_release.py:ro" in text
    assert "512 MB" in text and "0.5 CPU" in text
    assert "--memory-mb" in text and "--cpus" in text
    assert "--tester-memory-mb" in text and "--tester-cpus" in text
    # Separate tester limits, not the app limits applied to the tester.
    assert "--memory 2g --cpus 2" in text
    assert "<sha>" not in text
    assert "Exit 0 = all gates pass, 1 = a gate fails, 2 = evidence is incomplete." in text
    assert "docker run" in text


def test_absent_content_encoding_means_identity() -> None:
    assert measure.observed_encoding({}) == "identity"
    assert measure.observed_encoding({"content-encoding": "GZip"}) == "gzip"


def test_measure_release_stays_importable_on_the_python_310_tester_image() -> None:
    """The tester image runs Python 3.10; ``datetime.UTC`` only exists on 3.11+."""
    source = SCRIPT.read_text(encoding="utf-8")
    assert "from datetime import UTC" not in source
    assert "datetime.UTC" not in source
    assert not hasattr(measure, "UTC")


def test_release_timestamp_is_utc_aware_iso8601() -> None:
    stamp = measure.utc_now()
    assert isinstance(stamp, datetime)
    assert stamp.utcoffset() == timedelta(0)
    assert stamp.isoformat().endswith("+00:00")


def test_canonical_domain_enumerates_every_value_and_omission() -> None:
    options = measure.canonical_options(VOCABULARY)
    assert options["indication"] == VOCABULARY["indication"]
    assert options["ada_bin"] == list(measure.ADA_BINS)
    domain = list(measure.iter_canonical_domain(options))
    assert len(domain) == measure.canonical_domain_count(options)
    assert domain[0] == {}  # omission first, including the empty default query
    assert {"ada_bin": "zero"} in domain


# ---------------------------------------------------------------------------
# Payload validation
# ---------------------------------------------------------------------------


def test_missing_summary_fields_fail() -> None:
    payload = summary_payload({})
    payload.pop("vocabulary")
    payload["panels"].pop("c2")
    errors = measure.inspect_summary(payload)
    assert "summary:vocabulary" in errors
    assert "summary:panels:c2" in errors


def test_sampled_payload_requires_complete_c6_diagnostics() -> None:
    """A non-default sampled 200 with missing/malformed C6 fields is rejected."""

    def missing_c6(params: dict[str, str], payload: dict[str, Any]) -> None:
        if params.get("route") == "Intravenous":
            payload["panels"]["c6"] = {}

    def malformed_c6(params: dict[str, str], payload: dict[str, Any]) -> None:
        if params.get("route") == "Intravenous":
            payload["panels"]["c6"] = {
                "completeness": [
                    {
                        "key": "assay_description",
                        "share": {},
                        "states": [{"key": "reported", "cohorts": "many"}],
                    }
                ],
                "source_rows": {"missing_ada_n": "zero"},
            }

    for mutator in (missing_c6, malformed_c6):
        record = measure.validate_summary_measurement(
            measure.measure_query(
                FixtureTransport(summary_mutator=mutator),
                {"route": "Intravenous"},
                timeout=5.0,
            ),
            VERSION,
        )
        assert record["ok"] is False
        assert any("summary:panels:c6" in error for error in record["errors"]), record["errors"]

    gate = measure.sampled_size_gate(
        FixtureTransport(summary_mutator=missing_c6),
        VOCABULARY,
        timeout=5.0,
        expected_version=VERSION,
        random_samples=5,
    )
    assert gate["status"] == "fail"
    assert any("invalid-sampled-responses" in error for error in gate["errors"])


def test_valid_observation_snapshot_passes_and_corrupt_shapes_fail() -> None:
    payload = observations_payload()
    assert measure.inspect_observations(payload) == []

    empty_dictionaries = observations_payload()
    empty_dictionaries["dictionaries"] = {}
    assert any(
        error.startswith("observations:column:")
        for error in measure.inspect_observations(empty_dictionaries)
    )

    out_of_range = observations_payload()
    out_of_range["columns"]["trial_id"] = [9, 0, 0]
    assert "observations:dictionary-index:trial_id" in measure.inspect_observations(out_of_range)

    unsorted_dictionary = observations_payload()
    unsorted_dictionary["dictionaries"]["arm_id"] = ["3", "2", "1"]
    assert "observations:dictionary-order:arm_id" in measure.inspect_observations(
        unsorted_dictionary
    )

    bad_exposure = observations_payload()
    bad_exposure["dictionaries"]["exposure"] = ["exposed", "something"]
    assert "observations:exposure-value" in measure.inspect_observations(bad_exposure)

    wrong_length = observations_payload()
    wrong_length["rows"] = 4
    assert "observations:length:source_index" in measure.inspect_observations(wrong_length)

    null_identity = observations_payload()
    null_identity["columns"]["trial_id"] = [None, 0, 0]
    assert "observations:null-not-allowed:trial_id" in measure.inspect_observations(null_identity)

    bad_counts = observations_payload()
    bad_counts["columns"]["x"] = [100] * 3
    assert "observations:counts:x-greater-than-n" in measure.inspect_observations(bad_counts)


# ---------------------------------------------------------------------------
# Representations
# ---------------------------------------------------------------------------


def test_identity_and_gzip_representations_are_verified_and_equal() -> None:
    transport = FixtureTransport()
    identity = measure.fetch_json(transport, "/overview/data", encoding="identity", timeout=5.0)
    gzip_record = measure.fetch_json(transport, "/overview/data", encoding="gzip", timeout=5.0)
    assert identity["ok"] and gzip_record["ok"]
    assert identity["observed_content_encoding"] == "identity"
    assert gzip_record["observed_content_encoding"] == "gzip"
    assert identity["decoded_sha256"] == gzip_record["decoded_sha256"]
    assert gzip_record["body_bytes"] < gzip_record["decoded_bytes"]


def test_wrong_encoding_and_corrupt_gzip_are_structured_failures() -> None:
    wrong = FixtureTransport(wrong_encoding=True)
    identity = measure.fetch_json(wrong, "/overview/data", encoding="identity", timeout=5.0)
    gzip_record = measure.fetch_json(wrong, "/overview/data", encoding="gzip", timeout=5.0)
    assert not identity["ok"] and not gzip_record["ok"]
    assert any(error.startswith("wrong-encoding") for error in identity["errors"])
    assert measure.summary_size_check("default", {}, identity, gzip_record, VERSION)["status"] == (
        "fail"
    )

    corrupt = measure.fetch_json(
        FixtureTransport(corrupt_gzip=True), "/overview/data", encoding="gzip", timeout=5.0
    )
    assert corrupt["ok"] is False
    assert any(error.startswith("decompression:") for error in corrupt["errors"])


def test_encodings_with_different_decoded_payloads_fail() -> None:
    transport = FixtureTransport(differ_encodings=True)
    identity = measure.fetch_json(transport, "/overview/data", encoding="identity", timeout=5.0)
    gzip_record = measure.fetch_json(transport, "/overview/data", encoding="gzip", timeout=5.0)
    check = measure.summary_size_check("default", {}, identity, gzip_record, VERSION)
    assert check["status"] == "fail"
    assert "encodings-differ" in check["errors"]


# ---------------------------------------------------------------------------
# Provenance and snapshot reconciliation
# ---------------------------------------------------------------------------


def test_meta_must_match_the_trusted_pin() -> None:
    good = measure.fetch_json(FixtureTransport(), "/api/v2/meta", encoding="identity", timeout=5.0)
    assert measure.meta_provenance_check(good)["status"] == "pass"

    untrusted = measure.fetch_json(
        FixtureTransport(meta=meta_payload(source_commit="0" * 40)),
        "/api/v2/meta",
        encoding="identity",
        timeout=5.0,
    )
    check = measure.meta_provenance_check(untrusted)
    assert check["status"] == "fail"
    assert any("source_commit:untrusted" in error for error in check["errors"])


def test_snapshot_totals_and_gzip_transport_are_reconciled() -> None:
    transport = FixtureTransport()
    meta = measure.fetch_json(transport, "/api/v2/meta", encoding="identity", timeout=5.0)
    identity = measure.fetch_json(transport, "/api/v2/cohorts", encoding="identity", timeout=5.0)
    gzip_record = measure.fetch_json(transport, "/api/v2/cohorts", encoding="gzip", timeout=5.0)
    assert measure.snapshot_transport_check(meta, identity, gzip_record)["status"] == "pass"

    broken_payload = cohorts_payload(total_rows=3)
    broken_payload["total_rows"] = 2
    broken = FixtureTransport(cohorts=broken_payload)
    bad_identity = measure.fetch_json(broken, "/api/v2/cohorts", encoding="identity", timeout=5.0)
    bad_gzip = measure.fetch_json(broken, "/api/v2/cohorts", encoding="gzip", timeout=5.0)
    check = measure.snapshot_transport_check(meta, bad_identity, bad_gzip)
    assert check["status"] == "fail"
    assert any("total_rows-mismatch" in error for error in check["errors"])


def test_observation_snapshot_has_its_own_caps_and_validates_dictionaries() -> None:
    transport = FixtureTransport()
    path = f"/overview/observations?dataset_version={VERSION}"
    identity = measure.fetch_json(transport, path, encoding="identity", timeout=5.0)
    gzip_record = measure.fetch_json(transport, path, encoding="gzip", timeout=5.0)
    assert measure.observations_size_check(identity, gzip_record, VERSION)["status"] == "pass"

    invalid = FixtureTransport(
        observations={
            "observation_version": 1,
            "dataset_version": VERSION,
            "rows": 3,
            "dictionaries": {},
            "columns": {},
        }
    )
    invalid_identity = measure.fetch_json(invalid, path, encoding="identity", timeout=5.0)
    invalid_gzip = measure.fetch_json(invalid, path, encoding="gzip", timeout=5.0)
    assert measure.observations_size_check(invalid_identity, invalid_gzip, VERSION)["status"] == (
        "fail"
    )


def test_malformed_observation_dictionaries_are_structured_failures() -> None:
    unhashable = observations_payload()
    unhashable["dictionaries"]["trial_id"] = [{"bad": 1}]
    errors = measure.inspect_observations(unhashable)
    assert "observations:dictionary-type:trial_id" in errors

    mixed = observations_payload()
    mixed["dictionaries"]["arm_id"] = ["1", 2]
    errors = measure.inspect_observations(mixed)
    assert "observations:dictionary-type:arm_id" in errors


def test_detail_snapshot_reconciles_against_complete_A_and_metadata() -> None:
    meta = meta_payload()
    cohorts = cohorts_payload()
    observations = observations_payload()
    assert measure.reconcile_detail_snapshot(meta, cohorts, observations) == []

    # A consistently truncated detail snapshot (plausible shape, missing a row).
    truncated = observations_payload(rows=2)
    errors = measure.reconcile_detail_snapshot(meta, cohorts, truncated)
    assert any("detail-row-count" in error for error in errors)
    assert any("detail-source-index-membership" in error for error in errors)

    # Zero rows with empty dictionaries and columns is still not A's selected set.
    empty = observations_payload(rows=0)
    errors = measure.reconcile_detail_snapshot(meta, cohorts, empty)
    assert any("detail-row-count" in error for error in errors)

    # An internally consistent but different membership (source_index 1, 2, 4).
    other = observations_payload()
    other["columns"]["source_index"] = [1, 2, 4]
    errors = measure.reconcile_detail_snapshot(meta, cohorts, other)
    assert any("detail-source-index-membership" in error for error in errors)

    # A's total_rows must equal A's metadata counts.source_rows.
    counts = fixture_counts()
    counts["source_rows"] = 2
    errors = measure.reconcile_detail_snapshot(meta_payload(counts=counts), cohorts, observations)
    assert any("source-rows-mismatch" in error for error in errors)

    # A row projection that disagrees with the detail cells fails.
    mismatched = observations_payload()
    mismatched["columns"]["n"] = [11, 10, 20]
    errors = measure.reconcile_detail_snapshot(meta, cohorts, mismatched)
    assert any("detail-value:n:1" in error for error in errors)

    # A selected row must keep a valid list cohort key.
    null_selected = cohorts_payload()
    null_selected["items"][0]["derived"]["cohort_key"] = None
    errors = measure.reconcile_detail_snapshot(meta, null_selected, observations)
    assert any("cohort-key:1" in error for error in errors)


def test_real_overview_fixture_payloads_reconcile_with_legal_nulls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The actual FastAPI app's fixture payloads must pass with contract nulls.

    The public overview fixture has a selected row with a blank INN and selected
    rows with an absent source link, plus a retained diagnostic row whose
    ``cohort_key`` is null.  All are contract-valid and must reconcile.
    """
    import test_overview as public
    from fastapi.testclient import TestClient

    import ida.api_v2 as api_v2
    from ida.app import app

    directory = tmp_path / "overview-data"
    directory.mkdir()
    monkeypatch.setenv("IDA_DATA_DIR", str(directory))
    public._write_dataset(directory, clinical=public._rows())
    public._pin_manifest(monkeypatch, directory)
    api_v2.reset_v2_cache()
    client = TestClient(app)
    headers = {"Accept-Encoding": "identity"}
    try:
        meta = client.get("/api/v2/meta", headers=headers).json()
        cohorts = client.get("/api/v2/cohorts", headers=headers).json()
        observations = client.get(
            "/overview/observations?dataset_version=1.0.0", headers=headers
        ).json()
        summary = client.get("/overview/data", headers=headers).json()
    finally:
        api_v2.reset_v2_cache()

    assert measure.inspect_cohorts(cohorts) == []
    assert measure.inspect_observations(observations) == []
    assert measure.inspect_summary(summary) == []
    assert measure.reconcile_detail_snapshot(meta, cohorts, observations) == []
    # The fixture really carries the legal nulls the review exercised.
    assert (
        any(
            item["derived"]["selected_timepoint"] and item["derived"]["cohort_key"] is None
            for item in cohorts["items"]
        )
        is False
    )
    assert any(item["derived"]["cohort_key"] is None for item in cohorts["items"])


def test_malformed_referenced_dictionaries_are_structured_and_persisted(
    tmp_path: Path, release_uid: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A malformed referenced dictionary fails structurally and the JSON is written."""
    for column in ("trial_id", "inn"):
        observations = observations_payload()
        observations["dictionaries"][column] = [{}]
        # The index still resolves, but the referenced entry is malformed.
        errors = measure.reconcile_detail_snapshot(meta_payload(), cohorts_payload(), observations)
        assert any("dictionary-type" in error or "dictionary-index" in error for error in errors), (
            errors
        )

    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.48.0")

    def fake_browser(base_url: str, expected: Any, **kwargs: Any) -> dict[str, Any]:
        return {
            "status": "pass",
            "errors": [],
            "runner": {"playwright": "1.48.0", "chromium": "Chromium fake"},
            "pin_discrepancy": False,
            "build_gzip": {},
            "profiles": {
                profile: {
                    "status": "pass",
                    "p95_ms": 1.0,
                    "sample_count": 20,
                    "failures": [],
                    "errors": [],
                }
                for profile in measure.BROWSER_PROFILES
            },
        }

    monkeypatch.setattr(measure, "run_browser_series", fake_browser)
    for column in ("trial_id", "inn"):
        malformed = observations_payload()
        malformed["dictionaries"][column] = [{}]
        monkeypatch.setattr(
            measure,
            "UrllibTransport",
            lambda base, payload=malformed: FixtureTransport(observations=payload),
        )
        output = tmp_path / f"malformed-{column}-report.json"
        code = measure.main(
            [
                "--base-url",
                "http://127.0.0.1:8000",
                "--output",
                str(output),
                "--random-queries",
                "5",
                "--image",
                "immunogenicity-explorer:release",
                "--commit",
                "d5e5dffe4243f4a4b9f903f5a446097b14bbedda",
            ]
        )
        assert code == 1
        written = json.loads(output.read_text(encoding="utf-8"))
        checks = {check["id"]: check for check in written["checks"]}
        assert checks["observation-membership"]["status"] == "fail"
        assert any(
            "dictionary-type" in error for error in checks["observation-membership"]["errors"]
        )


def test_summary_and_observation_over_cap_measurements_fail() -> None:
    transport = FixtureTransport(summary_padding=SUMMARY_CAP + 10)
    identity = measure.fetch_json(transport, "/overview/data", encoding="identity", timeout=5.0)
    gzip_record = measure.fetch_json(transport, "/overview/data", encoding="gzip", timeout=5.0)
    check = measure.summary_size_check("default", {}, identity, gzip_record, VERSION)
    assert check["status"] == "fail"
    assert any("decoded-over-cap" in error for error in check["errors"])


# ---------------------------------------------------------------------------
# Canonical echo and measured-set maxima
# ---------------------------------------------------------------------------


def test_query_echo_mismatch_fails_even_for_a_valid_default_body() -> None:
    # The review probe: the default body served for ada_bin=zero would pass a
    # length-only check; the canonical echo check rejects it.
    transport = FixtureTransport(serve_default_for=frozenset({"ada_bin=zero"}))
    record = measure.validate_summary_measurement(
        measure.measure_query(transport, {"ada_bin": "zero"}, timeout=5.0), VERSION
    )
    assert record["ok"] is False
    assert any("query-echo-mismatch" in error for error in record["errors"])


def test_stale_dataset_version_fails() -> None:
    transport = FixtureTransport(stale_version_for=frozenset({"baseline=1"}))
    record = measure.validate_summary_measurement(
        measure.measure_query(transport, {"baseline": "1"}, timeout=5.0), VERSION
    )
    assert record["ok"] is False
    assert any("dataset-version" in error for error in record["errors"])


def test_sampled_selection_is_reproducible_and_reports_coverage_overlaps() -> None:
    options = measure.canonical_options(NO_MATCH_VOCABULARY)
    first = measure.sampled_selection(options, random_samples=20)
    again = measure.sampled_selection(options, random_samples=20)
    different = measure.sampled_selection(options, random_samples=20, seed=measure.SAMPLE_SEED + 1)
    assert [entry["query"] for entry in first["queries"]] == [
        entry["query"] for entry in again["queries"]
    ]
    assert [entry["query"] for entry in first["queries"]] != [
        entry["query"] for entry in different["queries"]
    ]
    assert first["seed"] == measure.SAMPLE_SEED
    assert first["random_samples_generated"] == 20
    classes = first["classes"]
    for label in (
        "mandated:default",
        "mandated:baseline",
        "mandated:route",
        "mandated:route_baseline_log",
        "single:ada_bin",
        "omission:year",
        "baseline_scale:baseline=1,scale=log",
        "random",
    ):
        assert label in classes, label
    assert classes["mandated:default"]["selected_cases"] == 1
    assert classes["omission:year"]["selected_cases"] == 1
    assert first["overlapping_queries"] >= 1
    queries = {entry["query"] for entry in first["queries"]}
    assert "" in queries  # the empty-string default query is part of the sample


def test_sampled_gate_measures_the_sample_and_keeps_the_default_maximum() -> None:
    transport = FixtureTransport(default_padding=1000)
    gate = measure.sampled_size_gate(
        transport,
        NO_MATCH_VOCABULARY,
        timeout=5.0,
        expected_version=VERSION,
        random_samples=100,
    )
    assert gate["status"] == "pass", gate["errors"]
    assert gate["coverage"]["sampled"] is True
    assert gate["coverage"]["exhaustive"] is False
    assert gate["all_query_bound_established"] is False
    assert gate["coverage"]["measured_queries"] == gate["coverage"]["unique_queries"]
    assert gate["coverage"]["random_samples_generated"] == 100
    assert gate["coverage"]["empty_state_queries"] >= 1
    assert gate["coverage"]["omissions"]
    assert gate["maxima"]["identity"]["query"] == ""
    assert gate["maxima"]["identity"]["decoded_bytes"] >= 1000
    assert gate["gate"]["owner_thresholds"]["identity_decoded_bytes"] == (
        measure.OWNER_OVERVIEW_DECODED_THRESHOLD
    )
    assert gate["gate"]["headroom_bytes"]["identity"] >= 0


def test_mandated_combination_can_drive_the_sampled_maximum() -> None:
    combination = measure.canonical_query({"route": "Intravenous", "baseline": "1", "scale": "log"})
    gate = measure.sampled_size_gate(
        FixtureTransport(maximize_query=combination, maximize_padding=4000),
        VOCABULARY,
        timeout=5.0,
        expected_version=VERSION,
        random_samples=50,
    )
    assert gate["status"] == "pass", gate["errors"]
    assert gate["maxima"]["identity"]["query"] == combination
    assert gate["maxima"]["gzip"]["query"] == combination


def test_owner_threshold_exceedance_fails_the_sampled_gate() -> None:
    padding = measure.OWNER_OVERVIEW_DECODED_THRESHOLD + 10
    gate = measure.sampled_size_gate(
        FixtureTransport(summary_padding=padding),
        VOCABULARY,
        timeout=5.0,
        expected_version=VERSION,
        random_samples=5,
    )
    assert gate["status"] == "fail"
    assert any("owner-threshold-exceeded:identity" in error for error in gate["errors"])
    assert gate["gate"]["headroom_bytes"]["identity"] < 0
    # The frozen cap is still larger than this body; the owner threshold is stricter.
    assert gate["maxima"]["identity"]["decoded_bytes"] <= measure.SUMMARY_DECODED_CAP


def test_over_cap_measurement_stays_the_measured_maximum() -> None:
    gate = measure.sampled_size_gate(
        FixtureTransport(summary_padding=measure.SUMMARY_DECODED_CAP + 10),
        VOCABULARY,
        timeout=5.0,
        expected_version=VERSION,
        random_samples=1,
    )
    maximum = gate["maxima"]["identity"]
    assert maximum["decoded_bytes"] > measure.SUMMARY_DECODED_CAP
    record = next(entry for entry in gate["measured"] if entry["query"] == maximum["query"])
    assert record["ok"] is False
    assert record["identity"]["decoded_bytes"] == maximum["decoded_bytes"]
    assert gate["status"] == "fail"


def test_invalid_sampled_response_fails_the_sampled_gate() -> None:
    counted = measure.sampled_size_gate(
        FixtureTransport(fail_single_query="zero"),
        VOCABULARY,
        timeout=5.0,
        expected_version=VERSION,
        random_samples=0,
    )
    assert counted["status"] == "fail"
    assert any("invalid-sampled-responses" in error for error in counted["errors"])


def test_verify_maximum_rechecks_echo_version_and_bytes() -> None:
    transport = FixtureTransport()
    record = measure.validate_summary_measurement(
        measure.measure_query(transport, {"route": "Intravenous"}, timeout=5.0), VERSION
    )
    maximum = {
        "query": "route=Intravenous",
        "decoded_bytes": record["identity"]["decoded_bytes"],
        "gzip_bytes": record["gzip"]["body_bytes"],
    }
    assert (
        measure.verify_maximum(
            transport, maximum, "identity", timeout=5.0, expected_version=VERSION
        )["status"]
        == "pass"
    )
    wrong_size = dict(maximum, decoded_bytes=1)
    failed = measure.verify_maximum(
        transport, wrong_size, "identity", timeout=5.0, expected_version=VERSION
    )
    assert failed["status"] == "fail"
    # A stale echo on the recheck fails even when the byte count matches.
    stale = FixtureTransport(serve_default_for=frozenset({"route=Intravenous"}))
    stale_record = measure.verify_maximum(
        stale, maximum, "identity", timeout=5.0, expected_version=VERSION
    )
    assert stale_record["status"] == "fail"
    assert any("query-echo-mismatch" in error for error in stale_record["errors"])

    # The empty string is the valid default maximum: re-fetched in both encodings.
    default_record = measure.validate_summary_measurement(
        measure.measure_query(transport, {}, timeout=5.0), VERSION
    )
    default_maximum = {
        "query": "",
        "decoded_bytes": default_record["identity"]["decoded_bytes"],
        "gzip_bytes": default_record["gzip"]["body_bytes"],
    }
    for encoding in ("identity", "gzip"):
        verified_default = measure.verify_maximum(
            transport, default_maximum, encoding, timeout=5.0, expected_version=VERSION
        )
        assert verified_default["status"] == "pass", verified_default["errors"]
        assert verified_default["query"] == ""


# ---------------------------------------------------------------------------
# API timing series
# ---------------------------------------------------------------------------


def test_timing_series_takes_20_valid_warm_samples_and_p95() -> None:
    series = measure.run_series(
        "api-meta",
        FixtureTransport(elapsed_ms=2.0),
        "/api/v2/meta",
        gate_ms=400.0,
        timeout=5.0,
    )
    assert series["sample_count"] == 20
    assert len(series["warmups"]) == 1
    assert series["p95_ms"] == 2.0
    assert series["status"] == "pass"
    assert series["cold"]["copied_into_series"] is False


def test_failed_warmup_cannot_produce_a_passing_series() -> None:
    transport = FixtureTransport(elapsed_ms=6000.0)
    series = measure.run_series("api-meta", transport, "/api/v2/meta", gate_ms=400.0, timeout=5.0)
    assert "warmup-failed" in series["errors"]
    assert series["status"] == "incomplete"


def test_timing_rejects_wrong_encoding_and_final_byte_deadline() -> None:
    # A wrong coding on the warm-up is an untrusted series, not a silent pass.
    warmup_wrong = measure.run_series(
        "api-meta",
        FixtureTransport(wrong_encoding=True),
        "/api/v2/meta",
        gate_ms=400.0,
        timeout=5.0,
    )
    assert warmup_wrong["status"] == "incomplete"
    assert "warmup-failed" in warmup_wrong["errors"]

    class _WrongAfterWarmup(FixtureTransport):
        def __init__(self) -> None:
            super().__init__(wrong_encoding=True)
            self.seen = 0

        def get(self, path: str, *, encoding: str = "gzip", timeout: float) -> Any:
            self.seen += 1
            if self.seen == 1:
                return FixtureTransport().get(path, encoding=encoding, timeout=timeout)
            return super().get(path, encoding=encoding, timeout=timeout)

    wrong = measure.run_series(
        "api-meta",
        _WrongAfterWarmup(),
        "/api/v2/meta",
        gate_ms=400.0,
        timeout=5.0,
    )
    assert wrong["status"] == "fail"
    assert wrong["failures"]
    assert all("wrong-encoding" in sample["errors"][0] for sample in wrong["failures"])
    assert all(sample["warmup"] is False for sample in wrong["failures"])

    slow = measure.run_series(
        "api-meta",
        FixtureTransport(elapsed_ms=6000.0),
        "/api/v2/meta",
        gate_ms=400.0,
        timeout=5.0,
    )
    assert slow["status"] == "incomplete"
    assert all("timeout" in sample["errors"] for sample in slow["failures"])


def test_fewer_than_20_samples_is_incomplete() -> None:
    series = measure.run_series(
        "api-meta",
        FixtureTransport(),
        "/api/v2/meta",
        gate_ms=400.0,
        samples=1,
        timeout=5.0,
    )
    assert series["status"] == "incomplete"
    assert any(error.startswith("insufficient-samples") for error in series["errors"])


# ---------------------------------------------------------------------------
# Transport boundary: redirects and cross-origin
# ---------------------------------------------------------------------------


class _OpenerResponse:
    status = 200
    headers = {"Content-Encoding": "gzip", "Content-Length": "3"}

    def __init__(self, url: str) -> None:
        self.url = url

    def read(self) -> bytes:
        return b"abc"

    def geturl(self) -> str:
        return self.url

    def __enter__(self) -> _OpenerResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class _FakeOpener:
    def __init__(self, *, url: str = "http://127.0.0.1:8000/ok", http_error: Any = None) -> None:
        self.url = url
        self.http_error = http_error

    def open(self, request: Any, timeout: float) -> _OpenerResponse:
        if self.http_error is not None:
            raise self.http_error
        return _OpenerResponse(self.url)


def test_redirect_handler_refuses_to_follow_and_cross_origin_is_rejected() -> None:
    handler = measure._NoRedirect()
    assert handler.redirect_request(None, None, 302, "Found", {}, "http://elsewhere/") is None

    redirect_error = urllib.error.HTTPError(
        "http://127.0.0.1:8000/x", 302, "Found", {"Location": "http://elsewhere/"}, None
    )
    result = measure.UrllibTransport(
        "http://127.0.0.1:8000", opener=_FakeOpener(http_error=redirect_error)
    ).get("/x", encoding="gzip", timeout=5.0)
    assert result.status == 302 and not result.ok

    crossed = measure.UrllibTransport(
        "http://127.0.0.1:8000", opener=_FakeOpener(url="https://evil.example/x")
    ).get("/x", encoding="gzip", timeout=5.0)
    assert not crossed.ok
    assert crossed.error and crossed.error.startswith("cross-origin-redirect")

    refused = measure.UrllibTransport("http://127.0.0.1:8000").get(
        "http://evil.example/x", encoding="gzip", timeout=5.0
    )
    assert not refused.ok and refused.error and refused.error.startswith("refused cross-origin")


# ---------------------------------------------------------------------------
# First-view trace predicate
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
            "bins": [{"label": label, "count": str(count)} for label, count in EXPECTED["bins"]],
            "chartPopulated": True,
            "fallbackVisible": False,
            "readinessFrames": [10.0, 10.1],
        },
        "mark": 10.2,
        "mark_start": 10.2,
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
        (lambda trace: trace.update(mark_start=0.5), "mark-start-mismatch"),
        (lambda trace: trace.update(mark_start=None), "missing-mark-start"),
        (lambda trace: trace["snapshot"].update(ok=False), "visible-content"),
        (lambda trace: trace["snapshot"]["kpis"].update(cohorts="0"), "kpi-values"),
        (lambda trace: trace["snapshot"]["bins"][3].update(count="99"), "bin-counts"),
        (lambda trace: trace["frames"][0].update(visible=False), "readiness-callback-hidden"),
        (lambda trace: trace["frames"][1].update(executedAt=20.0), "readiness-execution-order"),
        (lambda trace: trace.update(witness=[10.0, 10.5, 10.1]), "witness-intervening-frame"),
    ],
)
def test_invalid_timing_mark_and_readiness_traces_fail(mutate: Any, clause: str) -> None:
    trace = _valid_trace()
    mutate(trace)
    assert measure.first_view_failure(trace, EXPECTED) == clause


# ---------------------------------------------------------------------------
# AC22 readiness hook contract (behavioral execution)
# ---------------------------------------------------------------------------


_NODE_ENV = r"""
const EXPECTED = __EXPECTED__;
const mode = process.argv[2] || "closed-table";
const marks = [];
let clock = 0;
const nodes = {};
function rect(left, top, width, height) {
  return {left, top, right: left + width, bottom: top + height, width, height};
}
function makeNode(options) {
  const opts = options || {};
  const node = {
    textContent: opts.text || "",
    dataset: opts.dataset || {},
    clientWidth: opts.clientWidth || 0,
    ownerSVGElement: opts.ownerSVGElement || null,
    parentElement: opts.parentElement || null,
    _visible: opts.visible !== false,
    _computed: opts.computed || null,
    _children: opts.children || {},
    _attrs: opts.attrs || {},
    _rect: opts.rect || rect(0, 0, 10, 10),
    checkVisibility: () => node._visible,
    getBoundingClientRect: () => ({...node._rect}),
    getAttribute: (name) => Object.prototype.hasOwnProperty.call(node._attrs, name)
      ? node._attrs[name] : null,
    querySelector: (sel) => (node._children[sel] || [])[0] || null,
    querySelectorAll: (sel) => node._children[sel] || [],
  };
  return node;
}
function chartGeometry() {
  return EXPECTED.bins.map(([key, cohorts], index) => ({
    key,
    cohorts,
    x: 40 + index * 50,
    y: cohorts > 0 ? 200 - cohorts * 20 : null,
    base: 200,
  }));
}
function textComputed() {
  return {visibility: "visible", display: "block", opacity: "1"};
}
function barComputed() {
  return {
    visibility: "visible", display: "block", opacity: "1",
    fill: "rgb(0, 0, 0)", fillOpacity: "1",
  };
}
function chartNode() {
  const geometry = chartGeometry();
  const bars = [];
  if (mode !== "empty-chart") {
    for (const entry of geometry) {
      if (entry.cohorts > 0) {
        // "wrong-bar" keeps the accepted labels and recorded metadata but
        // displaces one drawn bar, so only the paint/geometry check rejects it.
        const barRect = mode === "wrong-bar" && entry.x === 190
          ? rect(entry.x + 40 - 10, entry.y, 20, entry.base - entry.y)
          : rect(entry.x - 10, entry.y, 20, entry.base - entry.y);
        // "unpainted-bars" draws the data bars at the correct geometry but
        // with a transparent fill, so they are not painted evidence.
        const computed = mode === "unpainted-bars"
          ? {...barComputed(), fill: "transparent"}
          : barComputed();
        bars.push(makeNode({
          attrs: {d: "M0 0 L1 1 Z"},
          rect: barRect,
          computed,
        }));
      }
    }
  }
  // "unpainted-bars" also carries a nonempty, painted, non-data path (an axis
  // line without a close command): any-path witnesses accept the SVG, the real
  // predicate does not treat it as a painted data bar.
  const extras = mode === "unpainted-bars"
    ? [makeNode({attrs: {d: "M0 200 L800 200"}, computed: barComputed()})]
    : [];
  const texts = EXPECTED.bins.map(([key]) => makeNode({text: key, computed: textComputed()}));
  const svg = makeNode({children: {text: texts, path: bars.concat(extras)}});
  for (const bar of bars) bar.ownerSVGElement = svg;
  for (const extra of extras) extra.ownerSVGElement = svg;
  let bins = EXPECTED.bins.map(([key, cohorts]) => ({key, cohorts}));
  let recorded = geometry;
  // "wrong-bin" is a recorded-metadata mismatch. "stale" keeps the accepted
  // metadata and instead moves a drawn bar after valid readiness callbacks, so
  // the mark has to evaluate the current geometry rather than stale metadata.
  if (mode === "wrong-bin") {
    bins = bins.map((entry, index) => (
      index === 3 ? {key: entry.key, cohorts: entry.cohorts + 1} : entry
    ));
    recorded = geometry.map((entry, index) => (
      index === 3 ? {...entry, cohorts: entry.cohorts + 1} : entry
    ));
  }
  return makeNode({
    dataset: {
      c2State: "ready",
      c2Bins: JSON.stringify(bins),
      c2Geometry: JSON.stringify(recorded),
    },
    clientWidth: 800,
    rect: rect(0, 0, 800, 300),
    children: {svg: [svg]},
    visible: mode !== "hidden-chart",
  });
}
function fallbackNode(isVisible) {
  const items = EXPECTED.bins.map(([key, cohorts]) => makeNode({
    attrs: {"data-c2-bin": key, "data-c2-count": String(cohorts)},
    text: key + ": " + cohorts + " cohorts",
  }));
  if (mode === "wrong-fallback") items[2].textContent = items[2].textContent + " extra";
  return makeNode({visible: isVisible, children: {"[data-c2-bin]": items}});
}
function tableNode() {
  const rows = EXPECTED.bins.map(([label, count]) => {
    const th = makeNode({text: label});
    const td = makeNode({text: String(count)});
    return makeNode({children: {th: [th], td: [td]}});
  });
  return makeNode({children: {"tbody tr": rows}});
}
for (const [id, value] of Object.entries(EXPECTED.kpis)) {
  nodes["#kpi-" + id] = makeNode({text: value});
}
if (mode === "fallback" || mode === "hidden-fallback" || mode === "wrong-fallback") {
  nodes["#c2-fallback"] = fallbackNode(mode !== "hidden-fallback");
} else if (mode === "table-only") {
  nodes["#c2-table"] = tableNode();
} else {
  nodes["#c2-chart"] = chartNode();
}
function legacyRowsOk() {
  const table = document.querySelector("#c2-table");
  const rows = table ? [...table.querySelectorAll("tbody tr")] : [];
  return rows.length === EXPECTED.bins.length && rows.every((row, index) => {
    const th = row.querySelector("th");
    const td = row.querySelector("td");
    return th && td && th.textContent === EXPECTED.bins[index][0]
      && td.textContent === String(EXPECTED.bins[index][1]);
  });
}
globalThis.window = globalThis;
globalThis.__releaseExpected = EXPECTED;
globalThis.document = {
  querySelector: (sel) => nodes[sel] || null,
  querySelectorAll: (sel) => {
    if (sel !== "#c2-table tbody tr") return [];
    const table = nodes["#c2-table"];
    return table ? table.querySelectorAll(sel) : [];
  },
};
globalThis.getComputedStyle = (node) => node._computed || textComputed();
globalThis.performance = {now: () => clock, mark: (name) => marks.push({name, startTime: clock})};
globalThis.fetch = () => Promise.resolve({ok: true});
let rafQueue = [];
globalThis.requestAnimationFrame = (cb) => { rafQueue.push(cb); return rafQueue.length; };
"""


_NODE_DRIVER = r"""
function flush() { const cb = rafQueue.shift(); cb(clock); }
function schedule(cb, phase) {
  if (mode === "wrong-phase" && phase) cb.__releasePhase = phase;
  else if (phase) cb.__overviewPhase = phase;
  window.requestAnimationFrame(cb);
}
clock = 10.0;
schedule(() => {}, "ready-first");
flush(); flush();
clock = 10.1;
schedule(() => {}, "ready-second");
flush(); flush();
clock = 10.15;
if (mode === "stale") {
  // The view was valid at both readiness callbacks; displace a drawn data bar
  // before the mark so the mark must evaluate the current geometry instead of
  // trusting the recorded metadata.
  const chart = nodes["#c2-chart"];
  const svg = chart.querySelector("svg");
  const bars = svg.querySelectorAll("path");
  if (bars.length) {
    bars[0]._rect = rect(bars[0]._rect.left + 60, bars[0]._rect.top,
      bars[0]._rect.width, bars[0]._rect.height);
  }
}
if (mode === "request-before-mark") {
  globalThis.fetch("/overview/observations?dataset_version=1.0.0");
}
clock = 10.2;
performance.mark("overview-first-meaningful-view", {detail: {readinessFrames: [10.0, 10.1]}});
globalThis.fetch("/overview/observations?dataset_version=1.0.0");
const events = globalThis.__releaseEvents;
console.log(JSON.stringify({
  snapshot: globalThis.__releaseSnapshot,
  mark: (events.find((e) => e.type === "mark") || {}).at,
  mark_start: marks.length ? marks[0].startTime : null,
  observations: events.filter((e) => e.type === "observation-request").map((e) => e.at),
  frames: events.filter((e) => e.type === "frame"),
  witness: globalThis.__releaseFrames.filter((f) => f.type === "witness").map((f) => f.frameTime),
  legacy_rows_ok: legacyRowsOk(),
}));
"""


def _execute_injected_hook(tmp_path: Path, mode: str) -> dict[str, Any]:
    """Run the real injected hook in Node with tagged callbacks and a clock."""
    import shutil
    import subprocess

    node = shutil.which("node")
    assert node, "Node.js is required to exercise the injected browser hook"
    expected_json = json.dumps(EXPECTED)
    script = (
        _NODE_ENV.replace("__EXPECTED__", expected_json)
        + measure._READY_SCRIPT.replace("__EXPECTED__", expected_json)
        + _NODE_DRIVER
    )
    path = tmp_path / "overview-hook.js"
    path.write_text(script, encoding="utf-8")
    completed = subprocess.run(
        [node, str(path), mode], capture_output=True, text=True, check=True, timeout=30
    )
    return json.loads(completed.stdout)


def test_ready_script_reads_the_shipped_overview_phase_hook(tmp_path: Path) -> None:
    """Behaviorally execute the injected hook with the app's ``__overviewPhase`` tags.

    The genuine hook is evaluated in a deterministic JavaScript harness; the
    tagged readiness callbacks and the real mark/observation ordering are then
    checked by ``first_view_failure``.  A negative control with the wrong phase
    property and one with the observation request before the mark must both
    fail, so the regression cannot pass merely because a string is present.
    """
    valid = _execute_injected_hook(tmp_path, "closed-table")
    assert measure.first_view_failure(valid, EXPECTED) is None
    assert [frame["phase"] for frame in valid["frames"]] == ["ready-first", "ready-second"]
    assert valid["witness"] == [10.0, 10.1]
    assert valid["mark"] == 10.2
    assert valid["observations"][0] == 10.2

    wrong_phase = _execute_injected_hook(tmp_path, "wrong-phase")
    assert measure.first_view_failure(wrong_phase, EXPECTED) == "readiness-callback-identity"

    early_request = _execute_injected_hook(tmp_path, "request-before-mark")
    assert measure.first_view_failure(early_request, EXPECTED) == (
        "observation-request-before-mark"
    )


def test_old_rows_rule_false_rejects_the_real_closed_table_ready_ui(tmp_path: Path) -> None:
    """The pre-fix tool required visible ``#c2-table`` rows and so rejected Slice 1.

    The harness models the shipped default overview: the C2 chart is ready with
    its public exact bin evidence while the chart-data disclosure is closed and
    no table rows are mounted.  The legacy rows rule rejects that state; the
    accepted first-view predicate must accept it.
    """
    closed = _execute_injected_hook(tmp_path, "closed-table")
    snapshot = closed["snapshot"]
    assert closed["legacy_rows_ok"] is False
    assert "rows" not in snapshot
    assert snapshot["chartPopulated"] is True
    assert snapshot["fallbackVisible"] is False
    assert snapshot["bins"] == [
        {"label": label, "count": str(count), "visible": True} for label, count in EXPECTED["bins"]
    ]
    assert measure.first_view_failure(closed, EXPECTED) is None


def test_chart_init_fallback_is_accepted_without_opening_a_disclosure(tmp_path: Path) -> None:
    """The visible compact fallback list proves the view when the chart failed."""
    fallback = _execute_injected_hook(tmp_path, "fallback")
    snapshot = fallback["snapshot"]
    assert fallback["legacy_rows_ok"] is False
    assert snapshot["chartPopulated"] is False
    assert snapshot["fallbackVisible"] is True
    assert snapshot["ok"] is True
    assert measure.first_view_failure(fallback, EXPECTED) is None


@pytest.mark.parametrize(
    "mode",
    [
        "hidden-chart",
        "empty-chart",
        "wrong-bar",
        "unpainted-bars",
        "wrong-bin",
        "stale",
        "hidden-fallback",
        "wrong-fallback",
        "table-only",
    ],
)
def test_unaccepted_c2_evidence_never_qualifies(tmp_path: Path, mode: str) -> None:
    """Hidden, empty, wrong, stale and table-only states cannot prove the view.

    ``table-only`` models a programmatically opened disclosure: its exact rows
    are visible and satisfy the legacy rows rule, yet an opened table is not
    evidence of the accepted summary at the mark.
    """
    trace = _execute_injected_hook(tmp_path, mode)
    assert trace["snapshot"]["ok"] is False, trace
    assert measure.first_view_failure(trace, EXPECTED) == "visible-content", trace
    if mode == "table-only":
        assert trace["legacy_rows_ok"] is True


@pytest.mark.parametrize("mode", ["wrong-bar", "unpainted-bars", "stale"])
def test_painted_bin_geometry_at_the_mark_is_required(tmp_path: Path, mode: str) -> None:
    """Accepted metadata and visible labels alone cannot prove the first view.

    Each control keeps the exact accepted ``c2Bins``/``c2Geometry`` metadata and
    the visible class labels, and fails only through the drawn-bar evidence:
    ``wrong-bar`` displaces one painted data bar, ``unpainted-bars`` paints the
    data bars transparent beside a painted non-data axis path, and ``stale``
    starts valid and moves a bar before the mark.  A witness reduced to any SVG
    path would accept all three, so the rejection must come from the real
    paint/geometry predicate through ``first_view_failure``.
    """
    trace = _execute_injected_hook(tmp_path, mode)
    snapshot = trace["snapshot"]
    expected_bins = [
        {"label": label, "count": str(count), "visible": True} for label, count in EXPECTED["bins"]
    ]
    # The recorded metadata and labels were accepted; only the painted bars fail.
    assert snapshot["bins"] == expected_bins, trace
    assert snapshot["chartPopulated"] is False, trace
    assert snapshot["fallbackVisible"] is False, trace
    assert snapshot["ok"] is False, trace
    assert measure.first_view_failure(trace, EXPECTED) == "visible-content", trace
    if mode == "stale":
        # Both readiness callbacks ran while the view was still valid; the
        # rejection is the geometry at the mark, not a metadata mismatch.
        assert [frame["visible"] for frame in trace["frames"]] == [True, True], trace


@pytest.mark.parametrize(
    ("mutate", "clause"),
    [
        (
            lambda snapshot: snapshot.update(chartPopulated=False, fallbackVisible=False),
            "c2-evidence",
        ),
        (
            lambda snapshot: snapshot.update(chartPopulated=False, fallbackVisible=True),
            None,
        ),
        (lambda snapshot: snapshot["bins"][0].update(label="wrong"), "bin-labels"),
        (lambda snapshot: snapshot["bins"][0].update(count="9"), "bin-counts"),
    ],
)
def test_first_view_predicate_binds_the_mark_to_the_accepted_bin_evidence(
    mutate: Any, clause: str | None
) -> None:
    trace = _valid_trace()
    mutate(trace["snapshot"])
    assert measure.first_view_failure(trace, EXPECTED) == clause


# ---------------------------------------------------------------------------
# Fake Playwright runner
# ---------------------------------------------------------------------------


class FakePlaywrightModule:
    """Bundled-runner stand-in exposing the sync_playwright shape."""

    def __init__(self, *, config: dict[str, Any] | None = None, launch_error: bool = False):
        self.config = config or {}
        self.launch_error = launch_error

    def sync_playwright(self) -> Any:
        return _PlaywrightContext(self.config, self.launch_error)


class _PlaywrightContext:
    def __init__(self, config: dict[str, Any], launch_error: bool) -> None:
        self.config = config
        self.launch_error = launch_error

    def __enter__(self) -> Any:
        return _FakePlaywright(self.config, self.launch_error)

    def __exit__(self, *exc: object) -> None:
        return None


class _FakePlaywright:
    devices = {
        "Pixel 7": {"has_touch": True, "is_mobile": True, "default_browser_type": "chromium"}
    }

    def __init__(self, config: dict[str, Any], launch_error: bool) -> None:
        self.chromium = _FakeChromium(config, launch_error)


class _FakeChromium:
    def __init__(self, config: dict[str, Any], launch_error: bool) -> None:
        self.config = config
        self.launch_error = launch_error

    def launch(self) -> Any:
        if self.launch_error:
            raise RuntimeError("browser launch failed")
        return _FakeBrowser(self.config)


class _FakeBrowser:
    version = "Chromium 145.0.7632.6"

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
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
        self.origin = ""
        self.handlers: dict[str, list[Any]] = {}

    def add_init_script(self, script: str) -> None:
        self.init_script = script

    def on(self, event: str, callback: Any) -> None:
        self.handlers.setdefault(event, []).append(callback)

    @property
    def config(self) -> dict[str, Any]:
        return self.context.browser.config

    def goto(self, url: str, wait_until: str) -> None:
        origin = urlsplit(url)
        self.origin = f"{origin.scheme}://{origin.netloc}"
        index = self.context.browser.sample_index
        self.context.browser.sample_index += 1
        fail_on = self.config.get("fail_on_sample")
        if fail_on is not None and index == fail_on:
            raise RuntimeError("navigation crashed")
        js_url = f"{self.origin}/assets/overview/entry-abc.js"
        for callback in self.handlers.get("request", []):
            callback(_FakeRequest(f"{self.origin}/overview"))
            callback(_FakeRequest(f"{self.origin}/api/v2/meta"))
            if self.config.get("assets", True):
                callback(_FakeRequest(js_url))
        if self.config.get("assets", True):
            for callback in self.handlers.get("response", []):
                callback(
                    _FakeResponse(
                        js_url,
                        status=200,
                        encoding=self.config.get("encoding", "gzip"),
                    )
                )

    def wait_for_function(self, expression: str, timeout: int) -> None:
        return None

    def evaluate(self, expression: str) -> dict[str, Any]:
        expected = json.loads(
            self.init_script.split("__releaseExpected = ", 1)[1].split(";\n", 1)[0]
        )
        assets = self.config.get("assets", True)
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
                "bins": [
                    {"label": label, "count": str(count)} for label, count in expected["bins"]
                ],
                "chartPopulated": True,
                "fallbackVisible": False,
                "readinessFrames": [10.0, 10.1],
            },
            "markStart": self.config.get("mark_start", 10.2),
            "resources": (
                [
                    {
                        "name": f"{self.origin}/assets/overview/entry-abc.js",
                        "initiatorType": "script",
                        "encodedBodySize": 182_850,
                        "decodedBodySize": 534_806,
                        "transferSize": 183_100,
                    }
                ]
                if assets
                else []
            ),
        }


class _FakeRequest:
    def __init__(self, url: str) -> None:
        self.url = url


class _FakeResponse:
    def __init__(self, url: str, *, status: int = 200, encoding: str | None = "gzip") -> None:
        self.url = url
        self.status = status
        self.headers = {"content-encoding": encoding} if encoding else {}


def test_browser_series_uses_20_fresh_contexts_per_profile_and_reports_assets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.48.0")
    fake = FakePlaywrightModule()
    result = measure.run_browser_series("http://127.0.0.1:8000", EXPECTED, playwright_module=fake)
    assert result["status"] == "pass", result
    assert result["build_gzip"]["substituted_for_network_bytes"] is False
    assert result["build_gzip"]["collected_by_this_tool"] is False
    assert set(result["profiles"]) == {"desktop-chromium", "android-chromium"}
    assert result["pin_discrepancy"] is False
    assert result["runner"]["playwright"] == "1.48.0"
    for profile in result["profiles"].values():
        assert profile["sample_count"] == 20
        assert profile["fresh_contexts"] == 21
        assert profile["browser_warmup"]["counted"] is False
        assert "not cold-server evidence" in profile["browser_warmup"]["note"]
        assert profile["p95_ms"] <= measure.FIRST_VIEW_GATE_MS
        asset = profile["samples"][0]["assets"][0]
        assert asset["content_encoding"] == "gzip"
        assert asset["encoded_body_bytes"] == 182_850
        assert asset["observed_status"] == 200

    contexts = fake  # keep the runner object alive for clarity
    assert contexts is not None


def test_browser_contexts_are_fresh_and_android_is_390_css_px() -> None:
    fake_browser = _FakeBrowser({})
    measure._new_context(fake_browser, _FakePlaywright({}, False), "android-chromium")
    options = fake_browser.contexts[-1]
    assert options["viewport"] == {"width": 390, "height": 844}
    assert options["java_script_enabled"] is True
    assert not {"extra_http_headers", "offline", "bypass_csp"} & set(options)


def test_backdated_mark_start_and_missing_asset_evidence_fail_a_sample() -> None:
    for config, clause in (
        ({"mark_start": 0.5}, "mark-start-mismatch"),
        ({"assets": False}, "missing-asset-evidence"),
    ):
        result = measure.run_browser_series(
            "http://127.0.0.1:8000",
            EXPECTED,
            samples=1,
            playwright_module=FakePlaywrightModule(config=config),
        )
        sample = next(iter(result["profiles"].values()))["samples"][0]
        assert sample["ok"] is False
        assert sample["failure"] == clause


def test_unobserved_asset_response_is_distinguished_from_identity() -> None:
    class _UnobservedPage(_FakePage):
        def goto(self, url: str, wait_until: str) -> None:
            origin = urlsplit(url)
            self.origin = f"{origin.scheme}://{origin.netloc}"
            for callback in self.handlers.get("request", []):
                callback(_FakeRequest(f"{self.origin}/assets/overview/entry-abc.js"))
            # A resource entry exists, but no response was ever observed.

    class _UnobservedContext(_FakeContext):
        def new_page(self) -> Any:
            return _UnobservedPage(self)

    class _UnobservedBrowser(_FakeBrowser):
        def new_context(self, **options: Any) -> Any:
            self.contexts.append(options)
            return _UnobservedContext(self)

    class _UnobservedChromium:
        def launch(self) -> Any:
            return _UnobservedBrowser({})

    class _Module:
        def sync_playwright(self) -> Any:
            return _Ctx()

    class _Ctx:
        def __enter__(self) -> Any:
            class _P:
                devices = {"Pixel 7": {"default_browser_type": "chromium"}}
                chromium = _UnobservedChromium()

            return _P()

        def __exit__(self, *exc: object) -> None:
            return None

    sample = measure.measure_browser_sample(
        _UnobservedBrowser({}),
        _FakePlaywright({}, False),
        "http://127.0.0.1:8000",
        EXPECTED,
        "desktop-chromium",
    )
    assert sample["failure"] == "unobserved-asset-response"
    assert sample["unobserved_assets"]

    # An observed response without Content-Encoding is identity, not missing.
    identity_result = measure.run_browser_series(
        "http://127.0.0.1:8000",
        EXPECTED,
        playwright_module=FakePlaywrightModule(config={"encoding": None}),
    )
    assert identity_result["status"] == "pass"
    asset = identity_result["profiles"]["desktop-chromium"]["samples"][0]["assets"][0]
    assert asset["content_encoding"] == "identity"
    assert asset["encoding_observed"] is True


def test_fewer_than_20_browser_samples_is_incomplete_not_green() -> None:
    monkeypatch_version = "1.48.0"
    import importlib.metadata

    original = importlib.metadata.version
    try:
        importlib.metadata.version = lambda name: monkeypatch_version  # type: ignore[assignment]
        result = measure.run_browser_series(
            "http://127.0.0.1:8000",
            EXPECTED,
            samples=1,
            playwright_module=FakePlaywrightModule(),
        )
    finally:
        importlib.metadata.version = original  # type: ignore[assignment]
    assert result["status"] == "incomplete"
    assert all(
        any(error.startswith("insufficient-browser-samples") for error in profile["errors"])
        for profile in result["profiles"].values()
    )
    assert all(profile["status"] != "pass" for profile in result["profiles"].values())


def test_browser_sample_failures_are_preserved_and_runner_errors_are_incomplete() -> None:
    result = measure.run_browser_series(
        "http://127.0.0.1:8000",
        EXPECTED,
        playwright_module=FakePlaywrightModule(config={"fail_on_sample": 3}),
    )
    profile = result["profiles"]["desktop-chromium"]
    assert profile["sample_count"] == 20
    assert len(profile["failures"]) == 1
    assert profile["failures"][0]["failure"] == "browser-error:RuntimeError"
    assert profile["status"] == "fail"

    crashed = measure.run_browser_series(
        "http://127.0.0.1:8000",
        EXPECTED,
        playwright_module=FakePlaywrightModule(launch_error=True),
    )
    assert crashed["status"] == "incomplete"
    assert any(error.startswith("browser-run:") for error in crashed["errors"])


# ---------------------------------------------------------------------------
# Runtime provenance
# ---------------------------------------------------------------------------


def test_runtime_rejects_nonconforming_app_bounds_and_foreign_uid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    args = args_for(Path("/tmp"), "--memory-mb", "999", "--cpus", "8")
    runtime = measure.runtime_evidence(args)
    errors = measure.runtime_conformance(runtime)
    assert any(error.startswith("app-memory-declaration") for error in errors)
    assert any(error.startswith("app-cpu-declaration") for error in errors)

    monkeypatch.setattr(measure.os, "getuid", lambda: 10000)
    monkeypatch.setattr(measure.os, "getgid", lambda: 10000)
    foreign = measure.runtime_evidence(args_for(Path("/tmp")))
    assert foreign["observed_uid_gid"] == [10000, 10000]
    assert any(
        error.startswith("runtime-uid-gid") for error in measure.runtime_conformance(foreign)
    )


def test_runtime_evidence_keeps_tester_and_app_bounds_separate() -> None:
    runtime = measure.runtime_evidence(args_for(Path("/tmp")))
    assert runtime["app_bounds"]["source"] == "operator-supplied declaration"
    assert runtime["app_bounds"]["verified_in_process"] is False
    assert runtime["tester_bounds"]["source"] == "measured from this process's cgroup"
    assert runtime["tester_bounds"]["note"] == "tester limits are not the app's limits"
    assert runtime["smoke"]["status"] == "not-requested"


def test_container_smoke_launches_a_browser_and_writes_a_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_run(command: list[str], **kwargs: Any) -> Any:
        captured["command"] = command

        class _Completed:
            returncode = 0
            stdout = '{"smoke":"pass"}'
            stderr = ""

        return _Completed()

    monkeypatch.setattr("subprocess.run", fake_run)
    args = args_for(Path("/tmp"), "--runtime-smoke-image", "sf-accept-tester:2")
    runtime = measure.runtime_evidence(args)
    command = captured["command"]
    assert runtime["smoke"]["status"] == "pass"
    assert "--smoke" in command
    assert "--help" not in command
    assert "--tmpfs" in command and "/tmp:rw,exec,size=1g" in command
    assert "--memory" in command and "2048m" in command
    assert "--read-only" in command and "65534:65534" in command


def test_container_smoke_unavailable_records_the_exact_blocker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing(*args: Any, **kwargs: Any) -> Any:
        raise FileNotFoundError("docker: no such file or directory")

    monkeypatch.setattr("subprocess.run", missing)
    runtime = measure.runtime_evidence(
        args_for(Path("/tmp"), "--runtime-smoke-image", "sf-accept-tester:2")
    )
    assert runtime["smoke"]["status"] == "incomplete"
    assert "no such file" in runtime["smoke"]["blocker"]
    assert runtime["smoke"]["command"][:3] == ["docker", "run", "--rm"]


# ---------------------------------------------------------------------------
# Representative query
# ---------------------------------------------------------------------------


def test_missing_narrower_filtered_view_is_none_not_an_unfiltered_fallback() -> None:
    transport = FixtureTransport(no_narrower=True)
    default = json.loads(json.dumps(summary_payload({})))
    representative = measure._representative_query(
        transport, VOCABULARY, default, timeout=5.0, expected_version=VERSION
    )
    assert representative is None


def test_selector_rejects_a_larger_ready_candidate_and_keeps_searching() -> None:
    """A pair-validated ready view larger than the default must not be selected.

    Regression for a ``!=`` comparison: the preferred route view is ready and
    pair-validated but has more cohorts than the accepted default, so the
    search must continue and pick the genuinely narrower later candidate.
    """

    def mutator(params: dict[str, str], payload: dict[str, Any]) -> None:
        if params == {"route": "Intravenous"}:
            payload["panels"]["c1"]["cohorts"] = 9
        elif params == {"year": "2026"}:
            payload["panels"]["c1"]["cohorts"] = 3

    transport = FixtureTransport(summary_mutator=mutator)
    default = json.loads(json.dumps(summary_payload({})))
    assert default["panels"]["c1"]["cohorts"] == 6

    larger = measure.validate_summary_measurement(
        measure.measure_query(transport, {"route": "Intravenous"}, timeout=5.0), VERSION
    )
    assert larger["ok"], larger["errors"]
    assert larger["identity"]["payload"]["panels"]["c1"]["cohorts"] == 9

    selection = measure._select_representative_query(
        transport, VOCABULARY, default, timeout=5.0, expected_version=VERSION
    )
    assert selection.params == {"year": "2026"}
    assert selection.record is not None
    assert selection.record["identity"]["payload"]["panels"]["c1"]["cohorts"] == 3


def test_no_selection_diagnostic_distinguishes_rejected_from_non_narrower() -> None:
    """The miss reason must not claim 'non-narrower' when candidates were rejected."""
    default = json.loads(json.dumps(summary_payload({})))
    candidates = {
        measure.canonical_query({name: value})
        for name, value in measure._representative_candidates(VOCABULARY)
    }
    rejected = measure._select_representative_query(
        FixtureTransport(stale_version_for=frozenset(candidates)),
        VOCABULARY,
        default,
        timeout=5.0,
        expected_version=VERSION,
    )
    assert rejected.params is None
    assert "failed identity/gzip validation" in rejected.detail
    assert "not a ready, nonempty" not in rejected.detail

    non_narrower = measure._select_representative_query(
        FixtureTransport(no_narrower=True),
        VOCABULARY,
        default,
        timeout=5.0,
        expected_version=VERSION,
    )
    assert non_narrower.params is None
    assert "not a ready, nonempty" in non_narrower.detail
    assert "failed identity/gzip validation" not in non_narrower.detail


FRONTEND_CONFTEST = Path(__file__).resolve().parents[1] / "tests" / "frontend" / "conftest.py"


def _frontend_live_server_fixture() -> Any:
    """Load the shared pytest-managed loopback fixture from `tests/frontend`.

    The fixture module is loaded by file path so this suite reuses the existing
    server startup, teardown and dependency-override handling without editing
    it or importing any browser plugin.  No response body is patched.
    """
    spec = importlib.util.spec_from_file_location("measure_frontend_conftest", FRONTEND_CONFTEST)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.live_server._get_wrapped_function()


@contextmanager
def _real_overview_origin(
    monkeypatch: pytest.MonkeyPatch, directory: Path, rows: list[dict[str, str]]
) -> Iterator[str]:
    """Serve the actual FastAPI app on loopback with the public overview fixture.

    The data files are the public `tests/test_overview.py` fixture, written and
    pinned exactly as that suite does, and the loopback server is the shared
    `tests/frontend/conftest.py` `live_server` fixture.  Nothing patches
    response bodies: the release tool talks to genuine FastAPI responses over
    `UrllibTransport`.
    """
    import test_overview as public

    import ida.api_v2 as api_v2

    directory.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("IDA_DATA_DIR", str(directory))
    public._write_dataset(directory, clinical=rows)
    public._pin_manifest(monkeypatch, directory)
    api_v2.reset_v2_cache()
    server = _frontend_live_server_fixture()()
    try:
        origin = next(server)
        yield origin
    finally:
        server.close()
        api_v2.reset_v2_cache()


def _default_summary(transport: Any) -> tuple[dict[str, Any], str]:
    identity = measure.fetch_json(transport, "/overview/data", encoding="identity", timeout=5.0)
    gzip_record = measure.fetch_json(transport, "/overview/data", encoding="gzip", timeout=5.0)
    assert measure.summary_pair_errors({}, identity, gzip_record, "1.0.0") == []
    payload = identity["payload"]
    assert isinstance(payload, dict)
    return payload, payload["dataset_version"]


def test_public_overview_fixture_needs_the_year_view_the_preferred_facets_miss(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Comment 151: the real fixture has no narrower route/indication view.

    The default C1 population is 11, every ready route/indication view keeps all
    11, and only ``year`` is strictly narrower (1999 -> 10, 2026 -> 1).  The
    selector must find that valid candidate using the real, unchanged
    identity/gzip validation -- not return None as the pinned tool does.
    """
    import test_overview as public

    with _real_overview_origin(monkeypatch, tmp_path / "overview-data", public._rows()) as origin:
        transport = measure.UrllibTransport(origin)
        payload, version = _default_summary(transport)
        default_cohorts = payload["panels"]["c1"]["cohorts"]
        assert default_cohorts == 11
        vocabulary = payload["vocabulary"]

        ready_counts: dict[tuple[str, str], int] = {}
        preferred = [("route", value) for value in vocabulary["route"]] + [
            ("indication", value) for value in vocabulary["indication"]
        ]
        for name, value in preferred:
            record = measure.validate_summary_measurement(
                measure.measure_query(transport, {name: value}, timeout=5.0), version
            )
            assert record["ok"], record["errors"]
            candidate = record["identity"]["payload"]
            if candidate["state"] == "ready":
                ready_counts[(name, value)] = candidate["panels"]["c1"]["cohorts"]
        assert ready_counts, "the fixture must exercise ready preferred views"
        assert set(ready_counts.values()) == {default_cohorts}

        # The remaining vocabulary genuinely contains ready, strictly narrower views.
        for year, expected in (("1999", 10), ("2026", 1)):
            record = measure.validate_summary_measurement(
                measure.measure_query(transport, {"year": year}, timeout=5.0), version
            )
            assert record["ok"], record["errors"]
            candidate = record["identity"]["payload"]
            assert candidate["state"] == "ready"
            assert candidate["panels"]["c1"]["cohorts"] == expected

        representative = measure._representative_query(
            transport, vocabulary, payload, timeout=5.0, expected_version=version
        )
        assert representative is not None
        params, record = representative
        assert set(params) == {"year"}, params
        assert params["year"] in {"1999", "2026"}
        selected = record["identity"]["payload"]
        assert selected["state"] == "ready"
        assert 0 < selected["panels"]["c1"]["cohorts"] < default_cohorts
        # Re-measure the selection through the unchanged pair validator.
        recheck = measure.validate_summary_measurement(
            measure.measure_query(transport, params, timeout=5.0), version
        )
        assert recheck["ok"], recheck["errors"]


class _RecordingTransport(measure.UrllibTransport):
    """The real loopback transport, recording every request it makes."""

    def __init__(self, base_url: str) -> None:
        super().__init__(base_url)
        self.calls: list[tuple[str, str]] = []

    def get(self, path: str, *, encoding: str = "gzip", timeout: float) -> Any:
        self.calls.append((path, encoding))
        return super().get(path, encoding=encoding, timeout=timeout)


def test_report_uses_the_selected_narrower_year_for_the_fourth_timing_series(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, release_uid: None
) -> None:
    """The report must time the actual selected query with all 20 samples."""
    import test_overview as public

    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.48.0")
    with _real_overview_origin(monkeypatch, tmp_path / "overview-data", public._rows()) as origin:
        transport = _RecordingTransport(origin)
        args = args_for(tmp_path, "--samples", "20", "--random-queries", "5")
        report = measure.build_report(args, transport, playwright_module=FakePlaywrightModule())

        series = report["api"]["series"]
        assert series[3]["name"] == "overview-representative"
        representative = series[3]
        selected = report["api"]["representative_query"]
        params = dict(parse_qsl(selected, keep_blank_values=True))
        assert set(params) == {"year"}, params
        assert params["year"] in {"1999", "2026"}
        assert representative["path"] == measure.query_path("/overview/data", params)

        assert representative["sample_count"] == measure.SAMPLES == 20
        assert len(representative["samples"]) == 20
        assert len(representative["warmups"]) == measure.WARMUPS
        assert representative["status"] == "pass", representative["errors"]
        assert representative["failures"] == []
        assert representative["errors"] == []
        assert all(record["ok"] for record in representative["samples"])

        checks = {check["id"]: check for check in report["checks"]}
        assert checks["timing:overview-representative"]["status"] == "pass"
        assert checks["timing:overview-representative"]["query"] == selected
        assert checks["timing:overview-representative"]["sample_count"] == 20
        assert checks["summary-size:representative"]["status"] == "pass"
        assert checks["summary-size:representative"]["errors"] == []
        assert checks["summary-size:representative"]["query"] == selected

        # The fourth series really requested this path many times, in both
        # encodings, rather than merely attempting one extra query.
        encodings = [
            encoding for path, encoding in transport.calls if path == representative["path"]
        ]
        assert encodings.count("gzip") >= measure.WARMUPS + measure.SAMPLES
        assert "identity" in encodings and "gzip" in encodings


def test_no_qualifying_view_fails_closed_at_the_report_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, release_uid: None
) -> None:
    """With one value per facet no view is narrower: exit 2, no series, no PASS."""
    import test_overview as public

    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.48.0")
    rows = [dict(row) for row in public._rows()]
    for row in rows:
        row["Trial Start Date"] = "1999-05-01"

    with _real_overview_origin(monkeypatch, tmp_path / "uniform-data", rows) as origin:
        transport = measure.UrllibTransport(origin)
        payload, version = _default_summary(transport)
        vocabulary = payload["vocabulary"]
        assert (
            measure._representative_query(
                transport, vocabulary, payload, timeout=5.0, expected_version=version
            )
            is None
        )

        args = args_for(tmp_path, "--samples", "20", "--random-queries", "2000")
        report = measure.build_report(args, transport, playwright_module=FakePlaywrightModule())
        assert report["status"]["status"] == "incomplete", report["status"]
        assert report["status"]["exit_code"] == 2
        # Run the full protocol so the representative query is the sole reason
        # for the incomplete result, not a deliberately under-sampled run.
        assert report["status"]["failed_checks"] == []
        assert report["status"]["incomplete_checks"] == ["representative-query"]
        check = next(c for c in report["checks"] if c["id"] == "representative-query")
        assert check["status"] == "incomplete"
        assert "no unfiltered fallback" in check["detail"]
        assert "representative_query" not in report["api"]
        assert len(report["api"]["series"]) == 3
        assert "timing:overview-representative" not in {item["id"] for item in report["checks"]}


def test_rejected_default_voids_the_representative_series_and_stays_incomplete(
    tmp_path: Path, release_uid: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A default that fails pair validation cannot back a passing representative."""
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.48.0")
    transport = FixtureTransport(stale_version_for=frozenset({""}))
    args = args_for(tmp_path, "--random-queries", "5")
    report = measure.build_report(args, transport, playwright_module=FakePlaywrightModule())

    # The overall result stays the genuine failure of the rejected default.
    assert report["status"]["status"] == "fail", report["status"]
    default_check = next(c for c in report["checks"] if c["id"] == "default-summary")
    assert default_check["status"] == "fail"
    assert any("dataset-version" in error for error in default_check["errors"])

    check = next(c for c in report["checks"] if c["id"] == "representative-query")
    assert check["status"] == "incomplete"
    assert "failed identity/gzip validation" in check["detail"]
    assert "no unfiltered fallback" in check["detail"]
    assert "representative_query" not in report["api"]
    assert len(report["api"]["series"]) == 3
    ids = {item["id"] for item in report["checks"]}
    assert "timing:overview-representative" not in ids
    assert "summary-size:representative" not in ids


class _UnavailableSummaryTransport(FixtureTransport):
    """The controlled fixture transport with `/overview/data` answering 503."""

    def get(self, path: str, *, encoding: str = "gzip", timeout: float) -> Any:
        if urlsplit(path).path == "/overview/data":
            self.calls.append((path, encoding))
            return measure.HttpResult(503, {}, b"")
        return super().get(path, encoding=encoding, timeout=timeout)


def test_absent_default_payload_keeps_the_early_report_boundary(
    tmp_path: Path, release_uid: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 503 default must finalize the report, not start later sizing checks."""
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.48.0")
    transport = _UnavailableSummaryTransport()
    args = args_for(tmp_path, "--random-queries", "5")
    report = measure.build_report(args, transport, playwright_module=FakePlaywrightModule())

    assert report["status"]["status"] == "fail", report["status"]
    default_check = next(c for c in report["checks"] if c["id"] == "default-summary")
    assert default_check["status"] == "fail"
    check = next(c for c in report["checks"] if c["id"] == "representative-query")
    assert check["status"] == "incomplete"
    assert check["detail"] == "default summary unavailable"
    # The report returns at the original boundary: no coverage, sizing or
    # reconciliation evidence is produced with an empty vocabulary.
    assert report["checks"][-1]["id"] == "representative-query"
    assert report["coverage"] == {}
    assert report["sizes"] == {}
    assert "representative_query" not in report["api"]
    assert len(report["api"]["series"]) == 3
    ids = {item["id"] for item in report["checks"]}
    assert "timing:overview-representative" not in ids
    assert "query-coverage-and-bounds" not in ids
    requested = {urlsplit(path).path for path, _ in transport.calls}
    assert "/overview/observations" not in requested


def test_unavailable_meta_version_blocks_the_representative_series(
    tmp_path: Path, release_uid: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An accepted default without a metadata version cannot be narrowed."""
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.48.0")
    meta = meta_payload()
    del meta["dataset_version"]
    transport = FixtureTransport(meta=meta)
    args = args_for(tmp_path, "--random-queries", "5")
    report = measure.build_report(args, transport, playwright_module=FakePlaywrightModule())

    default_check = next(c for c in report["checks"] if c["id"] == "default-summary")
    assert default_check["status"] == "pass", default_check["errors"]
    check = next(c for c in report["checks"] if c["id"] == "representative-query")
    assert check["status"] == "incomplete"
    assert "the expected dataset version is unavailable from GET /api/v2/meta" in check["detail"]
    assert "no unfiltered fallback" in check["detail"]
    assert "representative_query" not in report["api"]
    assert len(report["api"]["series"]) == 3
    ids = {item["id"] for item in report["checks"]}
    assert "timing:overview-representative" not in ids
    assert "summary-size:representative" not in ids


# ---------------------------------------------------------------------------
# End-to-end report and exit codes
# ---------------------------------------------------------------------------


def test_public_fixture_success_reports_every_gate_and_exits_zero(
    tmp_path: Path, release_uid: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = args_for(tmp_path, "--cold-instance", "--samples", "20", "--random-queries", "2000")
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
        "observation-size-sampled-gate",
        "observation-membership",
        "snapshot-maxima-verified:identity",
        "snapshot-maxima-verified:gzip",
        "a-snapshot-transport",
        "stable-dataset-version",
        "runtime-provenance",
        "browser-first-view",
        "browser-first-view:desktop-chromium",
        "browser-first-view:android-chromium",
        "dataset-provenance",
    } <= ids
    assert report["api"]["representative_query"] == "route=Intravenous"
    assert report["inputs"]["dataset"]["identity_source"] == "measured from GET /api/v2/meta"
    assert report["inputs"]["dataset"]["source_commit"] == measure.TRUSTED_SOURCE_COMMIT
    assert report["inputs"]["image"]["source"] == "operator-supplied"
    assert report["browser"]["runner"]["chromium"] == "Chromium 145.0.7632.6"
    assert report["runtime"]["invocation"]["user"] == "65534:65534"
    # The report timestamp is UTC-aware ISO 8601, not a naive local time.
    generated_at = datetime.fromisoformat(report["tool"]["generated_at"])
    assert generated_at.utcoffset() == timedelta(0)
    assert report["tool"]["generated_at"].endswith("+00:00")
    # PASS is explicitly the owner-approved sampled size gate, not full compliance.
    assert report["owner_decision"]["sampled_size_gate"] is True
    assert report["coverage"]["coverage"]["sampled"] is True
    assert report["coverage"]["coverage"]["exhaustive"] is False
    assert report["coverage"]["all_query_bound_established"] is False
    assert (
        report["coverage"]["coverage"]["measured_queries"]
        == report["coverage"]["coverage"]["unique_queries"]
    )
    assert report["coverage"]["gate"]["status"] == "pass"
    maximum_query = report["coverage"]["maxima"]["identity"]["query"]
    assert maximum_query in {entry["query"] for entry in report["coverage"]["measured"]}
    checks = {check["id"]: check for check in report["checks"]}
    assert checks["maxima-verified:identity"]["status"] == "pass"
    assert checks["maxima-verified:gzip"]["status"] == "pass"
    assert checks["observation-membership"]["errors"] == []
    assert checks["observation-size-sampled-gate"]["headroom_bytes"]["identity"] > 0
    # The single cold diagnostic lives at report level, not copied per series.
    assert report["api"]["cold"]["observation"]["cold"] is True
    assert all(item["cold"]["copied_into_series"] is False for item in series_checks(report))


def series_checks(report: dict[str, Any]) -> list[dict[str, Any]]:
    return report["api"]["series"]


def test_sampled_gate_exceedance_fails_the_report(
    tmp_path: Path, release_uid: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.48.0")
    args = args_for(tmp_path, "--random-queries", "5")
    report = measure.build_report(
        args,
        FixtureTransport(summary_padding=measure.OWNER_OVERVIEW_DECODED_THRESHOLD + 10),
        playwright_module=FakePlaywrightModule(),
    )
    assert report["status"]["status"] == "fail"
    assert "query-coverage-and-bounds" in report["status"]["failed_checks"]
    assert report["coverage"]["all_query_bound_established"] is False
    assert report["status"]["exit_code"] == 1


def test_missing_detail_snapshot_membership_fails_the_report(
    tmp_path: Path, release_uid: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.48.0")
    args = args_for(tmp_path, "--random-queries", "5")
    report = measure.build_report(
        args,
        FixtureTransport(observations=observations_payload(rows=2)),
        playwright_module=FakePlaywrightModule(),
    )
    assert report["status"]["status"] == "fail"
    assert "observation-membership" in report["status"]["failed_checks"]


def test_missing_representative_view_and_too_few_samples_are_incomplete(
    tmp_path: Path, release_uid: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.48.0")
    args = args_for(tmp_path, "--random-queries", "5", "--samples", "1")
    report = measure.build_report(
        args, FixtureTransport(no_narrower=True), playwright_module=FakePlaywrightModule()
    )
    assert report["status"]["status"] == "incomplete"
    assert "representative-query" in report["status"]["incomplete_checks"]
    assert "timing:overview-default" in report["status"]["incomplete_checks"]
    assert "browser-first-view:desktop-chromium" in report["status"]["incomplete_checks"]
    assert "timing:overview-representative" not in {check["id"] for check in report["checks"]}


def test_release_protocol_requires_exact_counts_and_reduced_mode_cannot_pass(
    tmp_path: Path, release_uid: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exactly 20 samples per series/profile and 2,000 fixed-seed draws."""
    assert measure.SAMPLES == 20
    assert measure.RANDOM_SAMPLES == 2000
    assert measure.SAMPLE_SEED == 0x5EED_004
    parsed = measure.build_parser().parse_args(
        [
            "--base-url",
            "http://127.0.0.1:8000",
            "--output",
            str(tmp_path / "x.json"),
        ]
    )
    assert parsed.samples == 20
    assert parsed.random_queries == 2000

    for samples, status in ((19, "incomplete"), (20, "pass"), (21, "incomplete")):
        series = measure.run_series(
            "api-meta",
            FixtureTransport(),
            "/api/v2/meta",
            gate_ms=400.0,
            samples=samples,
            timeout=5.0,
        )
        assert series["status"] == status
    over = measure.run_series(
        "api-meta",
        FixtureTransport(),
        "/api/v2/meta",
        gate_ms=400.0,
        samples=21,
        timeout=5.0,
    )
    assert any(error.startswith("unexpected-samples") for error in over["errors"])

    asserted_browser = measure.run_browser_series(
        "http://127.0.0.1:8000",
        EXPECTED,
        samples=21,
        playwright_module=FakePlaywrightModule(),
    )
    assert asserted_browser["status"] == "incomplete"
    assert all(
        any(error.startswith("unexpected-browser-samples") for error in profile["errors"])
        for profile in asserted_browser["profiles"].values()
    )

    # The exact review reproduction: one random draw and 21 samples must not pass.
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.48.0")
    report = measure.build_report(
        args_for(tmp_path, "--random-queries", "1", "--samples", "21"),
        FixtureTransport(),
        playwright_module=FakePlaywrightModule(),
    )
    assert report["status"]["status"] == "incomplete"
    assert report["status"]["exit_code"] == 2
    assert "release-protocol" in report["status"]["incomplete_checks"]
    protocol = next(check for check in report["checks"] if check["id"] == "release-protocol")
    assert any("sample-count" in error for error in protocol["errors"])
    assert any("random-query-count" in error for error in protocol["errors"])
    assert report["coverage"]["release_protocol"]["conforms"] is False


def test_untrusted_dataset_pin_fails_the_report(
    tmp_path: Path, release_uid: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.48.0")
    args = args_for(tmp_path, "--random-queries", "5")
    transport = FixtureTransport(meta=meta_payload(source_commit="1" * 40))
    report = measure.build_report(args, transport, playwright_module=FakePlaywrightModule())
    assert report["status"]["status"] == "fail"
    assert "dataset-provenance" in report["status"]["failed_checks"]


def test_wrong_encoding_fails_the_report(
    tmp_path: Path, release_uid: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.48.0")
    args = args_for(tmp_path, "--random-queries", "5")
    report = measure.build_report(
        args, FixtureTransport(wrong_encoding=True), playwright_module=FakePlaywrightModule()
    )
    assert report["status"]["status"] == "fail"
    assert report["status"]["exit_code"] == 1


def test_main_writes_the_report_without_raw_payloads_and_returns_the_exit_code(
    tmp_path: Path, release_uid: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(measure, "UrllibTransport", lambda base: FixtureTransport())
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.48.0")

    def fake_browser(base_url: str, expected: Any, **kwargs: Any) -> dict[str, Any]:
        return {
            "status": "pass",
            "errors": [],
            "runner": {"playwright": "1.48.0", "chromium": "Chromium fake"},
            "pin_discrepancy": False,
            "build_gzip": {},
            "profiles": {
                profile: {
                    "status": "pass",
                    "p95_ms": 1.0,
                    "sample_count": 20,
                    "failures": [],
                    "errors": [],
                }
                for profile in measure.BROWSER_PROFILES
            },
        }

    monkeypatch.setattr(measure, "run_browser_series", fake_browser)
    output = tmp_path / "report.json"
    code = measure.main(
        [
            "--base-url",
            "http://127.0.0.1:8000",
            "--output",
            str(output),
            "--cold-instance",
            "--random-queries",
            "2000",
            "--image",
            "immunogenicity-explorer:release",
            "--commit",
            "d5e5dffe4243f4a4b9f903f5a446097b14bbedda",
        ]
    )
    assert code == 0
    written = json.loads(output.read_text(encoding="utf-8"))
    assert written["schema"] == "ida-release-measurement/1"
    assert written["status"]["exit_code"] == 0
    assert written["owner_decision"]["sampled_size_gate"] is True
    assert "payload" not in written


# ---------------------------------------------------------------------------
# Spec 005: Therapeutic Evidence release measurement mode
# ---------------------------------------------------------------------------
#
# Positive evidence runs against the genuine FastAPI app on loopback (the same
# public origin fixture the Spec 004 tests use); no app response is replaced.
# The browser runner is a test double because the offline gate has no browser,
# but every expected value it returns is derived from the real application
# payload and the readiness predicate is also checked against the real rendered
# HTML.


def _spec005_row(
    index: int,
    inn: str,
    *,
    trial: str,
    indication: str,
    route: str,
    n: int = 100,
    x: int = 10,
    exposure: str = "Therapeutic Exposed",
    target: str = "Anti-Zeta Antibodies",
) -> dict[str, str]:
    """One controlled clinical row for the real application snapshot."""
    import test_overview as public

    return dict(
        public._clinical(
            **{
                "Trial ID": trial,
                "IDC Row identifier": f"{trial}_A1_{index:03d}",
                "Molecule Assessed for ADA INN Name": inn,
                "Therapeutic Exposure Status": exposure,
                "Disease Indication Category": indication,
                "Therapeutic Route of Administration": route,
                "Immunogenicity testing": target,
                "Number of Patients analyzed for ADA": str(n),
                "Number of ADA+ patients": str(x),
                "Frequency of ADA+ patients": str(x),
            }
        )
    )


def _spec005_rows() -> list[dict[str, str]]:
    """Zetamab has the largest initial projection and is genuinely filterable."""
    return [
        _spec005_row(
            1, "Zetamab", trial="CT9001", indication="Disease A", route="Intravenous", x=10
        ),
        _spec005_row(
            2, "Zetamab", trial="CT9002", indication="Disease A", route="Subcutaneous", x=20
        ),
        _spec005_row(
            3, "Zetamab", trial="CT9003", indication="Disease B", route="Intravenous", x=30
        ),
        _spec005_row(
            4, "Zetamab", trial="CT9004", indication="Disease B", route="Subcutaneous", x=40
        ),
        _spec005_row(5, "Alphamab", trial="CT9101", indication="Disease A", route="Intravenous"),
    ]


def _spec005_origin(monkeypatch: pytest.MonkeyPatch, directory: Path) -> Any:
    """Serve the genuine app with the controlled Spec 005 snapshot."""
    return _real_overview_origin(monkeypatch, directory, _spec005_rows())


def _spec005_default(
    transport: Any,
) -> tuple[str, dict[str, Any], Any, dict[str, Any]]:
    """Return the selected path, real payload, validated facts and expectation."""
    directory = measure.fetch_text(transport, "/therapeutics", encoding="identity", timeout=5.0)
    assert directory["ok"], directory
    selection = measure.select_largest_projection(transport, directory["text"], timeout=5.0)
    assert selection.path is not None, selection
    assert selection.facts is not None
    record = measure.fetch_json(
        transport, measure.spec_005_detail_path(selection.path), encoding="identity", timeout=5.0
    )
    errors, facts = measure.spec_005_detail_errors(
        record["payload"], path=selection.path, expected_query={}
    )
    assert errors == [] and facts is not None
    expected = measure.expected_therapeutic_first_view(facts)
    return selection.path, record["payload"], facts, expected


class _Spec005Page:
    def __init__(self, context: _Spec005Context) -> None:
        self.context = context
        self.owner = context.owner
        self.url = ""

    def add_init_script(self, script: str) -> None:
        self.script = script

    def goto(self, url: str, wait_until: str | None = None) -> None:
        self.url = url
        if (
            self.context.options.get("java_script_enabled", True)
            and self.owner.enhanced_pages <= self.owner.fail_samples
        ):
            raise RuntimeError("controlled sample failure")

    def wait_for_function(self, expression: str, timeout: float | None = None) -> None:
        return None

    def evaluate(self, expression: str) -> dict[str, Any]:
        owner = self.owner
        expected = owner.expected
        witness = owner.witness or [100.0, 100.1]
        first_time, second_time = witness[0], witness[-1]
        snapshot = {
            "kpis": dict(expected["kpis"]),
            "summaryVisible": True,
            "summaryCohorts": expected["cohorts"],
            "rows": list(expected["refs"]),
            "rowCount": len(expected["refs"]),
            "chartExposed": True,
            "chartVisible": True,
            "chartMarks": len(expected["refs"]),
            "enhancedAttribute": True,
            "enhancedStatus": "Enhanced charts are ready. 3 referenced source rows are documented.",
            "enhancedReady": True,
            "path": urlsplit(self.url).path,
            "readyState": "complete",
        }
        if owner.mode == "shell":
            snapshot.update(
                kpis={"trials": None, "exposed_cohorts": None, "patients_analyzed": None},
                summaryVisible=False,
                summaryCohorts=None,
                rows=[],
                rowCount=0,
                chartExposed=False,
                chartVisible=False,
                chartMarks=0,
                enhancedAttribute=False,
                enhancedStatus="",
                enhancedReady=False,
            )
        elif owner.mode == "hidden":
            snapshot.update(
                summaryVisible=False, chartExposed=False, chartVisible=False, chartMarks=0
            )
        elif owner.mode == "jinja-fallback":
            # The native page has the exact KPI and summary, but the enhanced
            # entry never wrote its ready status (slow or failed /data fetch).
            snapshot.update(
                enhancedAttribute=True,
                enhancedStatus="",
                enhancedReady=False,
                chartExposed=False,
                chartVisible=False,
                chartMarks=0,
            )
        elif owner.mode == "chart-only":
            snapshot.update(summaryVisible=False)
        elif owner.mode == "bad-kpi":
            snapshot["kpis"] = {**expected["kpis"], "trials": "0"}
        events = [
            {
                "type": "frame",
                "phase": "ready-first",
                "frameTime": first_time,
                "executedAt": first_time + 0.05,
                "at": first_time + 0.05,
                "visible": not owner.hidden_callback,
            },
            {
                "type": "frame",
                "phase": "ready-second",
                "frameTime": second_time,
                "executedAt": second_time + 0.05,
                "at": second_time + 0.05,
                "visible": not owner.hidden_callback,
            },
        ]
        if owner.mode != "missing-mark":
            events.append({"type": "mark", "at": owner.mark_start})
        return {
            "events": events,
            "witness": witness,
            "snapshot": snapshot,
            "markStart": owner.mark_start,
            "resources": (
                []
                if owner.mode == "no-data-resource"
                else [
                    {
                        "name": f"{urlsplit(self.url).scheme}://{urlsplit(self.url).netloc}"
                        f"{urlsplit(self.url).path}/data",
                        "initiatorType": "fetch",
                        "encodedBodySize": 512,
                        "decodedBodySize": 2048,
                        "transferSize": 600,
                    }
                ]
            ),
        }

    def content(self) -> str:
        owner = self.owner
        expected = owner.expected
        kpis = dict(expected["kpis"])
        if owner.jinja_mode == "wrong":
            kpis["trials"] = "0"
        elements = "".join(
            f'<li id="kpi-{key}"><span class="kpi-value">{value}</span></li>'
            for key, value in (
                ("trials", kpis["trials"]),
                ("exposed-cohorts", kpis["exposed_cohorts"]),
                ("patients-analyzed", kpis["patients_analyzed"]),
            )
        )
        if owner.jinja_mode == "hidden":
            return f"<html><ul>{elements}</ul><section></section></html>"
        rows = "".join(
            f'<tr class="e3-row" data-ref="{ref}"><td>x</td></tr>' for ref in expected["refs"]
        )
        return (
            f"<html><ul>{elements}</ul>"
            f'<p id="e3-exposed-summary" data-cohorts="{expected["cohorts"]}">summary</p>'
            f'<table id="e3-exposed-marks"><tbody>{rows}</tbody></table></html>'
        )


class _Spec005Context:
    def __init__(self, owner: Spec005PlaywrightModule, options: dict[str, Any]) -> None:
        self.owner = owner
        self.options = options

    def new_page(self) -> _Spec005Page:
        if self.options.get("java_script_enabled", True):
            self.owner.enhanced_pages += 1
        return _Spec005Page(self)

    def close(self) -> None:
        return None


class _Spec005Browser:
    version = "145.0.7632.6"

    def __init__(self, owner: Spec005PlaywrightModule) -> None:
        self.owner = owner
        self.version = owner.browser_version

    def new_context(self, **options: Any) -> _Spec005Context:
        return _Spec005Context(self.owner, options)

    def close(self) -> None:
        return None


class _Spec005Chromium:
    def __init__(self, owner: Spec005PlaywrightModule) -> None:
        self.owner = owner

    def launch(self) -> _Spec005Browser:
        return _Spec005Browser(self.owner)


class _Spec005Playwright:
    def __init__(self, owner: Spec005PlaywrightModule) -> None:
        self.owner = owner
        self.chromium = _Spec005Chromium(owner)
        self.devices = {
            "Pixel 7": {
                "viewport": {"width": 412, "height": 915},
                "device_scale_factor": 2.625,
                "is_mobile": True,
                "has_touch": True,
                "default_browser_type": "chromium",
            }
        }

    def __enter__(self) -> _Spec005Playwright:
        return self

    def __exit__(self, *args: Any) -> bool:
        return False


class Spec005PlaywrightModule:
    """Deterministic browser double with a real derived expectation."""

    def __init__(
        self,
        expected: dict[str, Any],
        *,
        mode: str = "ready",
        mark_start: float = 120.0,
        witness: list[float] | None = None,
        fail_samples: int = 0,
        jinja_mode: str = "ready",
        hidden_callback: bool = False,
        browser_version: str = "145.0.7632.6",
        playwright_version: str = "1.58.0",
    ) -> None:
        self.expected = expected
        self.mode = mode
        self.mark_start = mark_start
        self.witness = witness
        self.fail_samples = fail_samples
        self.jinja_mode = jinja_mode
        self.hidden_callback = hidden_callback
        self.browser_version = browser_version
        self.playwright_version = playwright_version
        self.enhanced_pages = 0

    def sync_playwright(self) -> _Spec005Playwright:
        return _Spec005Playwright(self)


def _measure_spec005_payload(
    *,
    slug: str = "zetamab",
    query: dict[str, str] | None = None,
    refs: tuple[int, ...] = (1, 2, 3),
    state: str = "ready",
) -> dict[str, Any]:
    selected = list(refs)
    return {
        "view_version": 1,
        "dataset_version": VERSION,
        "slug": slug,
        "query": dict(query or {}),
        "state": state,
        "observations": [{"source_index": ref} for ref in selected],
        "panels": {
            "kpi": {
                "trials": 2,
                "exposed_cohorts": len(selected),
                "patients_analyzed": 300,
                "naive_cohorts": None,
                "exposed": selected,
                "naive": [],
            },
            "e3": {
                "tier": "within-product",
                "baseline_enabled": False,
                "exposed": {"cohorts": len(selected), "observations": selected},
                "naive": {"cohorts": 0, "observations": []},
            },
            "controls": {"exploratory": False, "facets": [], "chips": [], "reset_href": "/"},
        },
    }


def _spec005_expected() -> dict[str, Any]:
    facts = measure._Spec005DetailFacts(
        kpis={"trials": "2", "exposed_cohorts": "3", "patients_analyzed": "300"},
        exposed=[1, 2, 3],
        refs=[1, 2, 3],
        cohorts=3,
        dataset_version=VERSION,
    )
    return measure.expected_therapeutic_first_view(facts)


# --- CLI and legacy compatibility ------------------------------------------


def test_spec_005_mode_is_opt_in_and_default_invocation_is_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parser = measure.build_parser()
    default = parser.parse_args(["--base-url", "http://127.0.0.1:8000", "--output", "r.json"])
    enabled = parser.parse_args(
        ["--base-url", "http://127.0.0.1:8000", "--output", "r.json", "--spec-005"]
    )
    assert default.spec_005 is False
    assert enabled.spec_005 is True

    help_text = parser.format_help()
    assert "--spec-005" in help_text
    assert "measure the three Spec 005 Therapeutic Evidence gates" in help_text
    assert "--output /report/spec-005-evidence.json" in help_text
    assert "therapeutic evidence" in help_text.lower()

    calls: list[str] = []

    def fake_spec(args: Any, transport: Any) -> dict[str, Any]:
        calls.append("spec-005")
        return {
            "status": {
                "status": "pass",
                "exit_code": 0,
                "checks": 1,
                "failed_checks": [],
                "incomplete_checks": [],
            }
        }

    def fake_legacy(args: Any, transport: Any, *, playwright_module: Any = None) -> dict[str, Any]:
        calls.append("spec-004")
        return {
            "status": {
                "status": "pass",
                "exit_code": 0,
                "checks": 1,
                "failed_checks": [],
                "incomplete_checks": [],
            }
        }

    monkeypatch.setattr(measure, "build_spec_005_report", fake_spec)
    monkeypatch.setattr(measure, "build_report", fake_legacy)
    assert (
        measure.main(["--base-url", "http://127.0.0.1:8000", "--output", str(tmp_path / "a.json")])
        == 0
    )
    assert (
        measure.main(
            [
                "--base-url",
                "http://127.0.0.1:8000",
                "--output",
                str(tmp_path / "b.json"),
                "--spec-005",
            ]
        )
        == 0
    )
    assert calls == ["spec-004", "spec-005"]
    assert (tmp_path / "b.json").exists()


def _spec_005_help_block() -> list[str]:
    """The rendered Spec 005 runner section of the public CLI help."""
    text = measure.build_parser().format_help()
    marker = "Spec 005 mode (three Therapeutic Evidence gates; same image and protocol):"
    assert marker in text
    section = text.split(marker, 1)[1]
    assert "Exit 0 = all gates pass" in section
    return section.split("Exit 0 = all gates pass", 1)[0].splitlines()


def _shell_commands(lines: list[str]) -> list[str]:
    """Join backslash continuations so each entry is one runnable command."""
    commands: list[str] = []
    current = ""
    for line in lines:
        stripped = line.rstrip()
        if stripped.endswith("\\"):
            current += stripped[:-1].strip() + " "
            continue
        current += stripped.strip()
        if current.strip():
            commands.append(current.strip())
        current = ""
    if current.strip():
        commands.append(current.strip())
    return commands


def test_spec_005_help_builds_the_runner_from_the_pinned_digest() -> None:
    lines = _spec_005_help_block()
    # The digest-pinned upstream runner is the build base of a local derivative.
    from_lines = [line.strip() for line in lines if line.strip().startswith("FROM ")]
    assert from_lines == [f"FROM {measure.SPEC_005_EXPECTED_RUNNER_IMAGE}"]
    assert (
        "@sha256:cd8493e380df200a471821e2690b710eab8d793dde3c0946fd0a39a961022914" in from_lines[0]
    )
    # The absent Python binding is installed once at build time; the bundled
    # browser payload is reused, never downloaded or installed again.
    build_steps = [line.strip() for line in lines if line.strip().startswith("RUN ")]
    assert any(
        step.startswith("RUN python -m pip install")
        and "--no-cache-dir" in step
        and f"playwright=={measure.SPEC_005_EXPECTED_PLAYWRIGHT}" in step
        for step in build_steps
    )
    assert not any("playwright install" in step for step in build_steps)


def test_spec_005_help_runs_the_probe_through_the_built_local_tag() -> None:
    lines = _spec_005_help_block()
    commands = _shell_commands(lines)
    tags = [command.split()[3] for command in commands if command.startswith("docker build -t ")]
    assert len(tags) == 1
    tag = tags[0]
    runs = [command for command in commands if command.startswith("docker run ")]
    assert len(runs) == 1
    run = runs[0]
    # One consistent local tag: built by the documented build, used by the probe.
    assert f" {tag} python /measure/measure_release.py " in run
    # The digest-pinned upstream image is never run directly.
    assert "mcr.microsoft.com" not in run
    assert "sha256:" not in run
    assert "playwright/python" not in run
    # The measurement runner stays distinct from the measured app image.
    assert "--image immunogenicity-explorer:release" in run
    # Everything else of the frozen invocation is retained unchanged.
    for fragment in (
        "--rm",
        "--user 65534:65534",
        "--network app-only",
        "--read-only",
        "--tmpfs /tmp:rw,exec,size=1g",
        "-e TMPDIR=/tmp",
        '-v "$PWD/release-evidence:/report:rw"',
        "--memory 2g --cpus 2",
        '-v "$PWD/scripts/measure_release.py:/measure/measure_release.py:ro"',
        "--base-url http://app:8000",
        "--output /report/spec-005-evidence.json",
        "--commit 0123456789abcdef0123456789abcdef01234567",
        "--cold-instance",
        "--app-bounds-evidence /report/app-bounds.json",
        "--spec-005",
    ):
        assert fragment in run
    # A persistent, explicitly writable report directory stays documented.
    assert "chown 65534:65534 release-evidence" in "\n".join(lines)


def test_spec_005_help_explains_the_added_binding_without_changing_identity() -> None:
    text = measure.build_parser().format_help()
    # The explanation is part of the rendered help, not only of a module string.
    assert measure.SPEC_005_RUNNER_NOTE in text
    note = measure.SPEC_005_RUNNER_NOTE
    prose = " ".join(note.split())
    assert measure.SPEC_005_EXPECTED_RUNNER_IMAGE in note
    assert measure.SPEC_005_EXPECTED_PLAYWRIGHT in note
    assert measure.SPEC_005_EXPECTED_CHROMIUM in note
    # Bundled browsers are distinguished from the absent Python binding.
    assert (
        "bundles Chromium and its system dependencies but not the Python playwright package"
        in prose
    )
    # The local build adds only the matching binding on the same browser payload.
    assert "adds only the matching Python binding" in prose
    assert "without a browser download or a runtime package install" in prose
    # The local tag never becomes or replaces the recorded runner identity.
    assert "spec-005-runner:1.58.0" in prose
    assert "does not change or replace the runner identity" in prose
    assert "spec-005-runner" not in measure.SPEC_005_EXPECTED_RUNNER_IMAGE
    assert measure.SPEC_005_EXPECTED_RUNNER_IMAGE == (
        "mcr.microsoft.com/playwright/python:v1.58.0-noble"
        "@sha256:cd8493e380df200a471821e2690b710eab8d793dde3c0946fd0a39a961022914"
    )


# --- Pure helpers ----------------------------------------------------------


def test_spec_005_directory_parser_is_attribute_order_agnostic() -> None:
    html = (
        '<a class="directory-link" href="/therapeutics/adalimumab">A</a>'
        '<a href="/therapeutics/zetamab" class="directory-link other">Z</a>'
        '<a href="https://elsewhere.example/therapeutics/x" class="directory-link">X</a>'
        '<a href="/overview" class="directory-link">O</a>'
    )
    assert measure.spec_005_directory_paths(html) == [
        "/therapeutics/adalimumab",
        "/therapeutics/zetamab",
    ]


def test_spec_005_inline_bootstrap_json_is_budgeted_and_html_is_separate() -> None:
    html = (
        '<html><script type="application/json">{"payload": 1}</script>'
        "<script>var x = 1;</script>"
        '<script src="/assets/x.js"></script></html>'
    )
    evidence = measure.inline_bootstrap_evidence(html)
    assert evidence["script_count"] == 2
    assert evidence["json_bytes"] == len('{"payload": 1}')
    assert evidence["inline_bytes"] == len('{"payload": 1}') + len("var x = 1;")
    assert measure.inline_bootstrap_evidence("<html></html>")["json_bytes"] == 0


def test_spec_005_detail_validation_rejects_invalid_and_empty_bodies() -> None:
    valid = _measure_spec005_payload()
    errors, facts = measure.spec_005_detail_errors(
        valid, path="/therapeutics/zetamab", expected_query={}
    )
    assert errors == []
    assert facts is not None and facts.refs == [1, 2, 3] and facts.cohorts == 3

    empty = _measure_spec005_payload(state="empty", refs=())
    empty["panels"]["e3"]["exposed"] = {"cohorts": 0, "observations": []}
    errors, facts = measure.spec_005_detail_errors(
        empty, path="/therapeutics/zetamab", expected_query={}
    )
    assert facts is None
    assert "state:empty" in errors and "e3:cohorts" in errors

    allowed, allowed_facts = measure.spec_005_detail_errors(
        empty, path="/therapeutics/zetamab", expected_query={}, allow_empty=True
    )
    assert allowed == [] and allowed_facts is not None
    assert allowed_facts.exposed == [] and allowed_facts.refs == [] and allowed_facts.cohorts == 0

    wrong_query = _measure_spec005_payload(query={"indication": "Disease A"})
    errors, facts = measure.spec_005_detail_errors(
        wrong_query, path="/therapeutics/zetamab", expected_query={}
    )
    assert facts is None and "query" in errors

    missing_ref = _measure_spec005_payload()
    missing_ref["observations"] = []
    errors, facts = measure.spec_005_detail_errors(
        missing_ref, path="/therapeutics/zetamab", expected_query={}
    )
    assert facts is None and "observations" in errors


def test_spec_005_readiness_rejects_shell_and_hidden_only_views() -> None:
    expected = _spec005_expected()
    ready = {
        "kpis": dict(expected["kpis"]),
        "summaryVisible": True,
        "summaryCohorts": expected["cohorts"],
        "rows": list(expected["refs"]),
        "chartExposed": False,
        "chartVisible": False,
        "chartMarks": 0,
        "enhancedReady": True,
    }
    assert measure.spec_005_readiness_errors(ready, expected) == []
    assert measure.spec_005_readiness_errors({**ready, "kpis": {}}, expected) == ["kpi-values"]
    # The native Jinja page renders the same KPI and summary before the
    # enhanced fetch; it must never satisfy the enhanced readiness predicate.
    native = {**ready, "enhancedReady": False}
    assert measure.spec_005_readiness_errors(native, expected) == ["enhanced-not-ready"]
    hidden = {**ready, "summaryVisible": False}
    assert measure.spec_005_readiness_errors(hidden, expected) == ["distribution-evidence"]
    wrong_rows = {**ready, "rows": [1, 2]}
    assert measure.spec_005_readiness_errors(wrong_rows, expected) == ["summary-rows"]
    chart_only = {
        **ready,
        "summaryVisible": False,
        "chartExposed": True,
        "chartVisible": True,
        "chartMarks": 3,
    }
    assert measure.spec_005_readiness_errors(chart_only, expected) == []
    hidden_chart = {**chart_only, "chartVisible": False}
    assert measure.spec_005_readiness_errors(hidden_chart, expected) == ["distribution-evidence"]


# --- Genuine application evidence -----------------------------------------


def test_spec_005_selection_uses_the_real_directory_and_largest_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _spec005_origin(monkeypatch, tmp_path / "spec005-data") as origin:
        transport = measure.UrllibTransport(origin)
        directory = measure.fetch_text(transport, "/therapeutics", encoding="identity", timeout=5.0)
        assert directory["ok"]
        paths = measure.spec_005_directory_paths(directory["text"])
        assert paths
        selection = measure.select_largest_projection(transport, directory["text"], timeout=5.0)
        assert selection.path is not None and selection.facts is not None
        assert selection.failures == [] and selection.errors == []

        sizes: dict[str, int] = {}
        for path in paths:
            record = measure.fetch_json(
                transport, measure.spec_005_detail_path(path), encoding="identity", timeout=5.0
            )
            sizes[path] = record["decoded_bytes"]
        assert selection.path == "/therapeutics/zetamab"
        assert sizes[selection.path] == max(sizes.values())
        assert (
            max(selection.candidates, key=lambda item: item["decoded_bytes"])["path"]
            == selection.path
        )
        expected_digest = hashlib.sha256(
            json.dumps(
                sorted((path, size) for path, size in sizes.items()), separators=(",", ":")
            ).encode()
        ).hexdigest()
        assert selection.digest == expected_digest
        evidence = measure._spec_005_selection_evidence(selection)
        assert evidence["assumed_slug"] is False
        assert evidence["candidates_considered"] == len(paths)


def test_spec_005_first_view_evidence_exists_on_the_real_rendered_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import re

    with _spec005_origin(monkeypatch, tmp_path / "spec005-data") as origin:
        transport = measure.UrllibTransport(origin)
        path, _payload, _facts, expected = _spec005_default(transport)
        page = measure.fetch_text(transport, path, encoding="identity", timeout=5.0)
        assert page["ok"]
        html = page["text"]
        assert 'id="therapeutic-charts" hidden' in html

        kpis = {
            name: re.search(
                rf'id="kpi-{element}".*?<span class="kpi-value">([^<]+)</span>', html, re.S
            ).group(1)
            for name, element in (
                ("trials", "trials"),
                ("exposed_cohorts", "exposed-cohorts"),
                ("patients_analyzed", "patients-analyzed"),
            )
        }
        cohorts = re.search(r'id="e3-exposed-summary" data-cohorts="(\d+)"', html).group(1)
        rows = [int(value) for value in re.findall(r'class="e3-row" data-ref="(\d+)"', html)]
        snapshot = {
            "kpis": kpis,
            "summaryVisible": True,
            "summaryCohorts": cohorts,
            "rows": rows,
            "chartExposed": False,
            "chartVisible": False,
            "chartMarks": 0,
            "enhancedAttribute": True,
            "enhancedStatus": "",
            "enhancedReady": False,
        }
        # The real detail template renders the exact KPI and E3 summary before
        # the enhancement's /data fetch. That native-only state is not first
        # meaningful enhanced view readiness; it is measured separately as the
        # Jinja-only view.
        assert measure.spec_005_readiness_errors(snapshot, expected) == ["enhanced-not-ready"]
        assert (
            measure.spec_005_readiness_errors({**snapshot, "enhancedReady": True}, expected) == []
        )
        assert measure.inline_bootstrap_evidence(html)["json_bytes"] == 0


def test_spec_005_positive_report_measures_all_three_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, release_uid: None
) -> None:
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.58.0")
    bounds_path = tmp_path / "app-bounds.json"
    bounds_path.write_text(
        json.dumps(
            {
                "image": "immunogenicity-explorer:release",
                "commit": "d5e5dffe4243f4a4b9f903f5a446097b14bbedda",
                "memory_bytes": 512 * 1024 * 1024,
                "cpus": 0.5,
            }
        ),
        encoding="utf-8",
    )
    with _spec005_origin(monkeypatch, tmp_path / "spec005-data") as origin:
        transport = measure.UrllibTransport(origin)
        path, _payload, _facts, expected = _spec005_default(transport)
        args = args_for(
            tmp_path,
            "--spec-005",
            "--cold-instance",
            "--app-bounds-evidence",
            str(bounds_path),
        )
        report = measure.build_spec_005_report(
            args,
            transport,
            playwright_module=Spec005PlaywrightModule(expected, mark_start=1200.0),
        )
    assert report["mode"] == "spec-005"
    assert report["tool"]["duration_ms"] > 0
    assert report["tool"]["started_at"].endswith("+00:00")
    assert report["status"]["status"] == "pass", {
        check["id"]: check.get("errors") for check in report["checks"] if check["status"] != "pass"
    }
    assert report["status"]["exit_code"] == 0
    checks = {check["id"]: check for check in report["checks"]}
    assert checks["therapeutic-selection"]["chosen_path"] == path
    assert checks["first-view-data-budget"]["status"] == "pass"
    assert checks["first-view-data-budget"]["decoded_json_bytes"] > 0
    assert checks["default-detail-body"]["status"] == "pass"
    assert checks["timing:detail-default"]["status"] == "pass"
    assert checks["timing:detail-representative"]["status"] == "pass"
    assert checks["timing:detail-representative"]["query"]
    assert checks["therapeutic-first-view:desktop-chromium"]["status"] == "pass"
    assert checks["therapeutic-first-view:android-chromium"]["status"] == "pass"
    assert checks["cold-observation"]["status"] == "pass"
    assert report["spec_005"]["cold"]["operation"].startswith("GET /therapeutics")
    assert report["spec_005"]["cold"]["per_operation_cold"] is False
    assert report["spec_005"]["selection"]["assumed_slug"] is False
    assert report["spec_005"]["default"]["slug"] == "zetamab"
    filter_check = checks["therapeutic-representative-filter"]
    assert filter_check["status"] == "pass"
    assert filter_check["default_substitution"] is False
    assert report["spec_005"]["representative_filter"]["strictly_narrower"] is True
    assert report["spec_005"]["representative_filter"]["populated"] is True
    jinja = report["browser"]["jinja_only"]["desktop-chromium"]
    assert jinja["status"] == "measured" and jinja["p95_ms"] is not None
    # Jinja-only first view is reported separately without a performance gate,
    # but its complete measured evidence is a protocol obligation.
    assert checks["jinja-only-evidence"]["status"] == "pass"
    assert checks["jinja-only-evidence"]["note"].startswith("separate Jinja-only")
    assert checks["runner-identity"]["status"] == "pass"
    assert checks["host-identity"]["status"] == "pass"
    assert report["runtime"]["host"]["hostname"]
    assert report["runtime"]["app_bounds"]["verified_external"] is True
    assert report["runtime"]["required_runner"]["playwright"] == "1.58.0"
    assert report["runtime"]["required_runner"]["chromium"] == "145.0.7632.6"


def test_spec_005_budget_breach_and_missing_data_never_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, release_uid: None
) -> None:
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.58.0")
    with _spec005_origin(monkeypatch, tmp_path / "spec005-data") as origin:
        transport = measure.UrllibTransport(origin)
        _path, _payload, _facts, expected = _spec005_default(transport)
        incomplete = measure.build_spec_005_report(
            args_for(tmp_path, "--spec-005", "--samples", "3"),
            transport,
            playwright_module=Spec005PlaywrightModule(expected),
        )
        monkeypatch.setattr(measure, "SPEC_005_DATA_CAP_BYTES", 1)
        args = args_for(tmp_path, "--spec-005")
        report = measure.build_spec_005_report(
            args, transport, playwright_module=Spec005PlaywrightModule(expected)
        )
        checks = {check["id"]: check for check in report["checks"]}
        assert checks["first-view-data-budget"]["status"] == "fail"
        assert report["status"]["status"] == "fail"
        assert report["status"]["exit_code"] == 1
    statuses = {check["id"]: check["status"] for check in incomplete["checks"]}
    assert statuses["release-protocol"] == "incomplete"
    assert incomplete["status"]["status"] == "incomplete"


def test_spec_005_threshold_breaches_are_reported_and_retained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = _spec005_expected()
    slow = measure.run_spec_005_browser_series(
        "http://127.0.0.1:8000",
        "/therapeutics/zetamab",
        expected,
        playwright_module=Spec005PlaywrightModule(expected, mark_start=2600.0),
    )
    assert slow["status"] == "fail"
    assert slow["profiles"]["desktop-chromium"]["p95_ms"] > 2500
    assert slow["profiles"]["android-chromium"]["p95_ms"] > 2500

    # A real nearest-rank p95 just above the hard limit must fail even though
    # three-decimal presentation rounds it down to the limit.
    edge = measure.run_spec_005_browser_series(
        "http://127.0.0.1:8000",
        "/therapeutics/zetamab",
        expected,
        playwright_module=Spec005PlaywrightModule(expected, mark_start=2500.0004),
    )
    assert edge["status"] == "fail"
    desktop = edge["profiles"]["desktop-chromium"]
    assert desktop["p95_ms"] == 2500.0
    assert desktop["p95_exact_ms"] == 2500.0004
    assert desktop["status"] == "fail"

    with _spec005_origin(monkeypatch, tmp_path / "spec005-data") as origin:
        transport = measure.UrllibTransport(origin)
        path, _payload, _facts, _expected = _spec005_default(transport)
        series = measure.run_spec_005_detail_series(
            "detail-default",
            transport,
            measure.spec_005_detail_path(path),
            slug="zetamab",
            expected_query={},
            gate_ms=0.0,
        )
    assert series["status"] == "fail"
    assert len(series["samples"]) == measure.SAMPLES == 20
    assert series["p95_ms"] > 0.0

    body = json.dumps(_measure_spec005_payload()).encode("utf-8")

    def detail_edge(path: str, encoding: str) -> Any:
        return measure.HttpResult(200, {}, body, 900.0004)

    edge_series = measure.run_spec_005_detail_series(
        "detail-edge",
        _StubTransport(detail_edge),
        "/therapeutics/zetamab/data",
        slug="zetamab",
        expected_query={},
    )
    assert edge_series["status"] == "fail"
    assert edge_series["p95_ms"] == 900.0
    assert edge_series["p95_exact_ms"] == 900.0004


def test_spec_005_browser_shell_hidden_and_broken_marks_are_rejected() -> None:
    expected = _spec005_expected()
    path = "/therapeutics/zetamab"
    shell = measure.run_spec_005_browser_series(
        "http://127.0.0.1:8000",
        path,
        expected,
        playwright_module=Spec005PlaywrightModule(expected, mode="shell"),
    )
    assert shell["status"] == "fail"
    assert shell["profiles"]["desktop-chromium"]["samples"][0]["failure"] == "kpi-values"

    hidden = measure.run_spec_005_browser_series(
        "http://127.0.0.1:8000",
        path,
        expected,
        playwright_module=Spec005PlaywrightModule(expected, mode="hidden"),
    )
    assert (
        hidden["profiles"]["desktop-chromium"]["samples"][0]["failure"] == "distribution-evidence"
    )

    nonconsecutive = measure.run_spec_005_browser_series(
        "http://127.0.0.1:8000",
        path,
        expected,
        playwright_module=Spec005PlaywrightModule(
            expected, witness=[100.0, 100.5, 100.1], mark_start=101.0
        ),
    )
    assert nonconsecutive["profiles"]["desktop-chromium"]["samples"][0]["failure"] == (
        "witness-intervening-frame"
    )

    missing_mark = measure.run_spec_005_browser_series(
        "http://127.0.0.1:8000",
        path,
        expected,
        playwright_module=Spec005PlaywrightModule(expected, mode="missing-mark"),
    )
    assert missing_mark["profiles"]["desktop-chromium"]["samples"][0]["failure"] == "missing-mark"

    hidden_callback = measure.run_spec_005_browser_series(
        "http://127.0.0.1:8000",
        path,
        expected,
        playwright_module=Spec005PlaywrightModule(expected, hidden_callback=True),
    )
    assert hidden_callback["profiles"]["desktop-chromium"]["samples"][0]["failure"] == (
        "readiness-callback-hidden"
    )

    # The native Jinja fallback already carries the exact KPI and E3 summary;
    # it must not supply a passing first-view time while the enhanced fetch is
    # slow or failed and charts are still absent.
    fallback = measure.run_spec_005_browser_series(
        "http://127.0.0.1:8000",
        path,
        expected,
        playwright_module=Spec005PlaywrightModule(expected, mode="jinja-fallback"),
    )
    assert fallback["status"] == "fail"
    assert fallback["profiles"]["desktop-chromium"]["samples"][0]["failure"] == (
        "enhanced-not-ready"
    )

    no_data = measure.run_spec_005_browser_series(
        "http://127.0.0.1:8000",
        path,
        expected,
        playwright_module=Spec005PlaywrightModule(expected, mode="no-data-resource"),
    )
    assert no_data["profiles"]["desktop-chromium"]["samples"][0]["failure"] == (
        "enhanced-data-request-missing"
    )


def test_spec_005_browser_failures_and_short_runs_stay_incomplete() -> None:
    expected = _spec005_expected()
    path = "/therapeutics/zetamab"
    short = measure.run_spec_005_browser_series(
        "http://127.0.0.1:8000",
        path,
        expected,
        samples=5,
        playwright_module=Spec005PlaywrightModule(expected),
    )
    assert short["status"] == "incomplete"
    assert "insufficient-browser-samples:5<20" in short["profiles"]["desktop-chromium"]["errors"]

    missing_runner = measure.run_spec_005_browser_series(
        "http://127.0.0.1:8000", path, expected, playwright_module=None
    )
    assert missing_runner["status"] == "incomplete"

    empty = measure.run_spec_005_browser_series(
        "http://127.0.0.1:8000",
        path,
        expected,
        samples=0,
        playwright_module=Spec005PlaywrightModule(expected),
    )
    assert empty["profiles"]["desktop-chromium"]["sample_count"] == 0
    assert empty["profiles"]["desktop-chromium"]["status"] == "incomplete"

    jinja_unready = measure.run_spec_005_browser_series(
        "http://127.0.0.1:8000",
        path,
        expected,
        playwright_module=Spec005PlaywrightModule(expected, jinja_mode="hidden"),
    )
    assert jinja_unready["status"] == "pass"
    assert jinja_unready["jinja_only"]["desktop-chromium"]["status"] == "not-ready"

    runner_mismatch = measure.run_spec_005_browser_series(
        "http://127.0.0.1:8000",
        path,
        expected,
        playwright_module=Spec005PlaywrightModule(expected, playwright_version="1.57.0"),
    )
    assert runner_mismatch["status"] == "incomplete"
    assert runner_mismatch["runner_errors"] == ["runner-version-mismatch:1.57.0!=1.58.0"]

    browser_mismatch = measure.run_spec_005_browser_series(
        "http://127.0.0.1:8000",
        path,
        expected,
        playwright_module=Spec005PlaywrightModule(expected, browser_version="144.0.0.0"),
    )
    assert browser_mismatch["status"] == "incomplete"
    assert browser_mismatch["runner_errors"] == ["browser-version-mismatch:144.0.0.0!=145.0.7632.6"]

    warmup_failed = measure.run_spec_005_browser_series(
        "http://127.0.0.1:8000",
        path,
        expected,
        playwright_module=Spec005PlaywrightModule(expected, fail_samples=1),
    )
    assert warmup_failed["status"] == "incomplete"
    assert "browser-warmup-failed" in warmup_failed["profiles"]["desktop-chromium"]["errors"]


class _StubTransport:
    """Minimal transport for negative contract responses."""

    def __init__(self, handler: Any) -> None:
        self.handler = handler

    def get(self, path: str, *, encoding: str = "gzip", timeout: float) -> Any:
        return self.handler(path, encoding)


def test_spec_005_unavailable_directory_and_rejected_filters_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, release_uid: None
) -> None:
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.58.0")
    unavailable = _StubTransport(
        lambda path, encoding: measure.HttpResult(503, {}, b'{"error":"unavailable"}', 1.0)
    )
    args = args_for(tmp_path, "--spec-005")
    report = measure.build_spec_005_report(
        args, unavailable, playwright_module=Spec005PlaywrightModule(_spec005_expected())
    )
    checks = {check["id"]: check for check in report["checks"]}
    assert checks["therapeutic-selection"]["status"] == "incomplete"
    assert report["status"]["status"] != "pass"
    assert report["status"]["exit_code"] != 0

    with _spec005_origin(monkeypatch, tmp_path / "spec005-data") as origin:
        transport = measure.UrllibTransport(origin)
        directory = measure.fetch_text(transport, "/therapeutics", encoding="identity", timeout=5.0)
        selection = measure.select_largest_projection(transport, directory["text"], timeout=5.0)
        assert selection.path is not None and selection.facts is not None
        default = measure.fetch_json(
            transport,
            measure.spec_005_detail_path(selection.path),
            encoding="identity",
            timeout=5.0,
        )
        payload = default["payload"]

        def reject_filter(path: str, encoding: str) -> Any:
            if "/data?" in path:
                return measure.HttpResult(422, {}, b'{"error":"invalid_filters"}', 1.0)
            return transport.get(path, encoding=encoding, timeout=5.0)

        representative = measure.select_spec_005_representative(
            _StubTransport(reject_filter),
            selection.path,
            payload,
            selection.facts,
            timeout=5.0,
        )
        assert representative.params is None
        assert representative.failures
        assert representative.errors == []

        # A body that echoes the default query (a fallback) is never accepted as
        # the representative filtered view, even when it is populated and ready.
        def fallback_filter(path: str, encoding: str) -> Any:
            if "/data?" in path:
                body = json.dumps(payload).encode()
                return measure.HttpResult(200, {"content-encoding": "identity"}, body, 1.0)
            return transport.get(path, encoding=encoding, timeout=5.0)

        fallback = measure.select_spec_005_representative(
            _StubTransport(fallback_filter),
            selection.path,
            payload,
            selection.facts,
            timeout=5.0,
        )
        assert fallback.params is None
        assert fallback.failures or fallback.non_qualifying


def test_spec_005_app_bounds_evidence_is_validated_against_the_target(tmp_path: Path) -> None:
    image = "immunogenicity-explorer:release"
    commit = "d5e5dffe4243f4a4b9f903f5a446097b14bbedda"
    missing = measure.app_bounds_evidence(None, image=image, commit=commit)
    assert missing["verified"] is False
    assert missing["errors"] == ["missing-app-bounds-evidence"]

    path = tmp_path / "bounds.json"
    path.write_text(
        json.dumps(
            {
                "image": image,
                "commit": commit,
                "memory_bytes": 512 * 1024 * 1024,
                "cpus": 0.5,
            }
        ),
        encoding="utf-8",
    )
    valid = measure.app_bounds_evidence(str(path), image=image, commit=commit)
    assert valid["verified"] is True and valid["errors"] == []

    path.write_text(
        json.dumps(
            {
                "image": image,
                "commit": commit,
                "memory_bytes": 1024 * 1024 * 1024,
                "cpus": 0.5,
            }
        ),
        encoding="utf-8",
    )
    over = measure.app_bounds_evidence(str(path), image=image, commit=commit)
    assert over["verified"] is False
    assert "app-bounds-memory-mismatch:1073741824!=536870912" in over["errors"]

    path.write_text(
        json.dumps(
            {
                "image": image,
                "commit": "0000000000000000000000000000000000000000",
                "memory_bytes": 512 * 1024 * 1024,
                "cpus": 0.5,
            }
        ),
        encoding="utf-8",
    )
    wrong_target = measure.app_bounds_evidence(str(path), image=image, commit=commit)
    assert wrong_target["verified"] is False
    assert "app-bounds-commit-mismatch" in wrong_target["errors"]


def test_spec_005_incomplete_protocol_evidence_never_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, release_uid: None
) -> None:
    monkeypatch.setattr("importlib.metadata.version", lambda name: "1.58.0")
    bounds_path = tmp_path / "app-bounds.json"
    bounds_path.write_text(
        json.dumps(
            {
                "image": "immunogenicity-explorer:release",
                "commit": "d5e5dffe4243f4a4b9f903f5a446097b14bbedda",
                "memory_bytes": 512 * 1024 * 1024,
                "cpus": 0.5,
            }
        ),
        encoding="utf-8",
    )
    with _spec005_origin(monkeypatch, tmp_path / "spec005-data") as origin:
        transport = measure.UrllibTransport(origin)
        _path, _payload, _facts, expected = _spec005_default(transport)

        no_cold = measure.build_spec_005_report(
            args_for(tmp_path, "--spec-005", "--app-bounds-evidence", str(bounds_path)),
            transport,
            playwright_module=Spec005PlaywrightModule(expected),
        )
        no_cold_checks = {check["id"]: check for check in no_cold["checks"]}
        assert no_cold_checks["cold-observation"]["status"] == "incomplete"
        assert no_cold_checks["cold-observation"]["errors"] == ["cold-instance-not-declared"]
        assert no_cold["status"]["status"] == "incomplete"

        no_bounds = measure.build_spec_005_report(
            args_for(tmp_path, "--spec-005", "--cold-instance"),
            transport,
            playwright_module=Spec005PlaywrightModule(expected),
        )
        no_bounds_checks = {check["id"]: check for check in no_bounds["checks"]}
        assert no_bounds_checks["runtime-provenance"]["status"] == "incomplete"
        assert "missing-app-bounds-evidence" in no_bounds_checks["runtime-provenance"]["errors"]
        assert no_bounds["status"]["status"] == "incomplete"

        # A Jinja-only browser failure leaves the enhanced series passing but
        # removes required separate first-view evidence, so the run cannot pass.
        no_jinja = measure.build_spec_005_report(
            args_for(
                tmp_path,
                "--spec-005",
                "--cold-instance",
                "--app-bounds-evidence",
                str(bounds_path),
            ),
            transport,
            playwright_module=Spec005PlaywrightModule(expected, jinja_mode="hidden"),
        )
        no_jinja_checks = {check["id"]: check for check in no_jinja["checks"]}
        assert no_jinja_checks["jinja-only-evidence"]["status"] == "incomplete"
        assert (
            "jinja-only-series-not-ready:desktop-chromium"
            in no_jinja_checks["jinja-only-evidence"]["errors"]
        )
        assert no_jinja["status"]["status"] == "incomplete"

        # A failed or missing host identity cannot identify the run.
        monkeypatch.setattr(measure.platform, "node", lambda: "")
        no_host = measure.build_spec_005_report(
            args_for(
                tmp_path,
                "--spec-005",
                "--cold-instance",
                "--app-bounds-evidence",
                str(bounds_path),
            ),
            transport,
            playwright_module=Spec005PlaywrightModule(expected),
        )
        no_host_checks = {check["id"]: check for check in no_host["checks"]}
        assert no_host_checks["host-identity"]["status"] == "incomplete"
        assert "host-identity-missing:hostname" in no_host_checks["host-identity"]["errors"]
        assert no_host["status"]["status"] == "incomplete"
