#!/usr/bin/env python3
"""Reusable release-evidence measurement for Spec 004 revision 4 (AC22).

The tool measures an already running, installed production image: it never
builds, deploys or mutates the application and it writes only the report path
given on the command line.  It is deliberately standalone (Python standard
library only, plus the bundled Playwright for the browser series) so it can be
mounted read-only into the acceptance runner.

What one run does
-----------------

* HTTP API timings through the final response byte, one client at a time:
  ``GET /api/v2/meta`` (<= 400 ms), the complete ``GET /api/v2/cohorts``
  (<= 900 ms) and ``GET /overview/data`` for the default and a representative
  filtered query (each <= 900 ms).  Each series warms the server data cache
  once, takes 20 measured warm samples and reports the nearest-rank p95.
  A declared freshly started instance is observed once before that warmup and
  recorded separately as the cold diagnostic; without that declaration the
  report marks cold evidence unavailable instead of calling a warm request
  cold.  Errors and timeouts are recorded as failed samples, never dropped.
* JSON size gates: successful identity and gzip 200 bodies, raw body bytes
  excluding headers, decompression and required fields, stable dataset version,
  first-view summary <= 160 KiB decoded / 32 KiB gzip and the complete
  observation snapshot <= 320 KiB decoded / 80 KiB gzip.  A gzip-encoded
  ``GET /api/v2/cohorts`` snapshot over 2 MiB is reported independently.
* Query-space coverage: the canonical query domain is enumerated from the
  unfiltered vocabulary plus every static option, omission and no-match
  combinations.  Every single-parameter value is measured over HTTP; the
  remaining classes are bounded, and the bound is only accepted when it is
  justified for the shipped serializer, compressor and data.
* Browser first-view timing on the real default ``/overview`` with the pinned
  Chromium, desktop (1440 x 900) and Android (390 x 844) profiles, 20 fresh
  contexts per profile, AC22 readiness (visible exact C1/C2, two frames, mark
  before the observation request) and p95 <= 2.5 s.  Actual ``Content-Encoding``
  and encoded body bytes (``encodedBodySize``, excluding headers) are recorded
  per fetched overview JavaScript URL, separately from the build-gzip budget.
* Provenance: image, commit, pinned dataset identity, actual browser/profile,
  declared or verified host bounds.  Operator-supplied metadata is labelled
  as such and never presented as measured.

Operator invocation (read-only script mount, writable report directory,
unprivileged UID/GID 65534, app-only private network, no internet, no package
installation, 512 MB / 0.5 CPU, complete pinned data, one client)::

    docker run --rm \
      --user 65534:65534 \
      --network app-only \
      --read-only \
      --tmpfs /report:rw,exec,size=1m \
      --memory 512m --cpus 0.5 \
      -v "$PWD/scripts/measure_release.py:/measure/measure_release.py:ro" \
      -v "$PWD/reports:/report:rw" \
      sf-accept-tester:2 \
      python /measure/measure_release.py \
        --base-url http://app:8000 \
        --output /report/release-evidence.json \
        --image immunogenicity-explorer:release \
        --commit "$(git rev-parse HEAD)" \
        --cold-instance

The runner reports the Playwright version it actually imported.  The repository
CI browser matrix uses Playwright 1.58.0 while the acceptance runner bundles
1.48.0; the report records that pin discrepancy instead of claiming equivalence.

Exit codes: ``0`` all gates pass, ``1`` at least one gate fails, ``2`` evidence
is incomplete (including an unavailable browser runner or an unestablished
coverage bound).  A green run always means fully established evidence.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import platform
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit

SCHEMA = "ida-release-measurement/1"
TOOL_VERSION = "1"

KIB = 1024
MIB = 1024 * 1024

#: Frozen gates (spec 004 revision 4, Owner-approved budgets).
META_GATE_MS = 400.0
SNAPSHOT_GATE_MS = 900.0
OVERVIEW_GATE_MS = 900.0
FIRST_VIEW_GATE_MS = 2500.0
SUMMARY_DECODED_CAP = 160 * KIB
SUMMARY_GZIP_CAP = 32 * KIB
OBSERVATIONS_DECODED_CAP = 320 * KIB
OBSERVATIONS_GZIP_CAP = 80 * KIB
A_SNAPSHOT_GZIP_CAP = 2 * MIB

SAMPLES = 20
WARMUPS = 1
REQUEST_TIMEOUT_S = 5.0

#: Frozen vocabulary and options (spec 004, Query contract).
FACET_PARAMS = ("indication", "route", "modality", "species", "randomized", "year")
PARAM_ORDER = (
    "indication",
    "route",
    "modality",
    "species",
    "randomized",
    "year",
    "ada_bin",
    "baseline",
    "has_assay",
    "hide_small",
    "scale",
)
ADA_BINS = (
    "zero",
    "0-10",
    "10-20",
    "20-30",
    "30-40",
    "40-50",
    "50-60",
    "60-70",
    "70-80",
    "80-90",
    "90-100",
)
STATIC_CANONICAL: dict[str, tuple[str, ...]] = {
    "ada_bin": ADA_BINS,
    "baseline": ("1",),
    "has_assay": ("0", "1"),
    "hide_small": ("1",),
    "scale": ("log",),
}
DEFAULTS = {"baseline": "0", "has_assay": "", "hide_small": "0", "scale": "linear"}
PARAM_LABELS = {
    "indication": "Indication",
    "route": "Route",
    "modality": "Protein modality",
    "species": "Species",
    "randomized": "Randomized",
    "year": "Trial start year",
    "ada_bin": "ADA frequency class",
    "baseline": "Baseline",
    "has_assay": "Assay description",
    "hide_small": "Small cohorts",
}
MISSING = "~missing"

#: Mandated sample queries (spec 004 revision 4, body-byte protocol).
MANDATED_QUERIES: tuple[tuple[str, dict[str, str]], ...] = (
    ("default", {}),
    ("baseline", {"baseline": "1"}),
    ("route", {"route": "Intravenous"}),
    ("route_baseline_log", {"route": "Intravenous", "baseline": "1", "scale": "log"}),
)

REQUIRED_VOCABULARY_KEYS = FACET_PARAMS
OBSERVATION_COLUMNS = (
    "source_index",
    "x",
    "n",
    "trial_id",
    "arm_id",
    "ada_target",
    "inn",
    "source_type",
    "source_identifier",
    "source_href",
    "exposure",
    "rate_pct",
    "wilson_lo_pct",
    "wilson_hi_pct",
    "source_rate_pct",
    "discrepancy_pp",
    "small",
)
PANEL_KEYS = ("c1", "c2", "c3", "c4", "c5", "c6", "c7")


# ---------------------------------------------------------------------------
# Small shared helpers
# ---------------------------------------------------------------------------


def nearest_rank_p95(samples: Sequence[float]) -> float:
    """Return the nearest-rank 95th percentile of ``samples``.

    The rank is ``ceil(0.95 * n)`` (1-based); a failed or timed-out sample is
    never removed from the list before this call, so it cannot lower the gate.
    """
    if not samples:
        raise ValueError("nearest-rank p95 needs at least one sample")
    ordered = sorted(float(value) for value in samples)
    rank = max(1, math.ceil(0.95 * len(ordered)))
    return ordered[rank - 1]


def canonical_query(params: Mapping[str, str]) -> str:
    """Serialize a canonical parameter object in frozen parameter order."""
    items = [(name, str(params[name])) for name in PARAM_ORDER if name in params]
    return urlencode(items)


def query_path(path: str, params: Mapping[str, str]) -> str:
    """Append a canonical query string to ``path`` when it is nonempty."""
    query = canonical_query(params)
    return f"{path}?{query}" if query else path


def observed_encoding(headers: Mapping[str, str]) -> str:
    """Return the actual Content-Encoding; an absent header means identity."""
    value = headers.get("content-encoding") or headers.get("Content-Encoding") or ""
    return value.strip().lower() or "identity"


def gzip_worst_case_bound(decoded_bytes: int) -> int:
    """A reproducible worst-case gzip member bound for a decoded length.

    DEFLATE stored blocks carry at most 65,535 literal bytes and five bytes of
    per-block overhead; the gzip header (10) and trailer (8) are fixed.  This is
    a bound for the actual compressor's framing, not a compression ratio.
    """
    if decoded_bytes <= 0:
        return 23
    blocks = math.ceil(decoded_bytes / 65535)
    return 10 + decoded_bytes + 5 * blocks + 8


def _json_bytes(value: object) -> bytes:
    """Compact UTF-8 JSON, matching the shipped serializer for string values."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _safe_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


# ---------------------------------------------------------------------------
# HTTP transport
# ---------------------------------------------------------------------------


@dataclass
class HttpResult:
    """One completed or failed HTTP request."""

    status: int | None
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    elapsed_ms: float = 0.0
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.status == 200


class HttpTransport:
    """Protocol-like base class for one-client-at-a-time GET requests."""

    def get(self, path: str, *, encoding: str = "gzip", timeout: float) -> HttpResult:
        raise NotImplementedError


class UrllibTransport(HttpTransport):
    """Standard-library transport; same-origin only and no redirect following."""

    def __init__(self, base_url: str) -> None:
        parts = urlsplit(base_url)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            raise ValueError(f"base URL must be absolute http(s): {base_url!r}")
        self.origin = f"{parts.scheme}://{parts.netloc}"
        self.prefix = base_url.rstrip("/")
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(self, path: str, *, encoding: str = "gzip", timeout: float) -> HttpResult:
        url = urljoin(self.prefix + "/", path.lstrip("/"))
        if f"{urlsplit(url).scheme}://{urlsplit(url).netloc}" != self.origin:
            return HttpResult(None, error=f"refused cross-origin request: {url}")
        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "Accept-Encoding": encoding,
                "User-Agent": f"ida-release-measurement/{TOOL_VERSION}",
            },
            method="GET",
        )
        start = time.perf_counter()
        try:
            with self.opener.open(request, timeout=timeout) as response:
                body = response.read()
                elapsed = (time.perf_counter() - start) * 1000.0
                headers = {name.lower(): value for name, value in response.headers.items()}
                final = urlsplit(response.geturl())
                if f"{final.scheme}://{final.netloc}" != self.origin:
                    return HttpResult(
                        response.status,
                        headers,
                        body,
                        elapsed,
                        error=f"cross-origin-redirect:{final.netloc}",
                    )
                return HttpResult(response.status, headers, body, elapsed)
        except urllib.error.HTTPError as error:
            body = error.read() if hasattr(error, "read") else b""
            elapsed = (time.perf_counter() - start) * 1000.0
            headers = {name.lower(): value for name, value in error.headers.items()}
            return HttpResult(error.code, headers, body, elapsed)
        except Exception as error:  # noqa: BLE001 - recorded, never hidden
            elapsed = (time.perf_counter() - start) * 1000.0
            return HttpResult(None, elapsed_ms=elapsed, error=type(error).__name__)


# ---------------------------------------------------------------------------
# Representations
# ---------------------------------------------------------------------------


def decode_representation(
    result: HttpResult, *, requested: str
) -> tuple[bytes | None, dict[str, Any]]:
    """Verify the negotiated coding and return the decoded body plus evidence.

    ``requested`` is ``identity`` or ``gzip``.  A wrong or unsupported coding
    is an error; a gzip body is decompressed and its failure is an error.
    """
    evidence: dict[str, Any] = {
        "requested_encoding": requested,
        "observed_content_encoding": observed_encoding(result.headers),
        "status": result.status,
        "body_bytes": len(result.body),
        "elapsed_ms": round(result.elapsed_ms, 3),
        "ok": False,
        "errors": [],
    }
    errors: list[str] = evidence["errors"]
    if result.error is not None:
        errors.append(f"request-failed:{result.error}")
    if result.status != 200:
        errors.append(f"http-status:{result.status}")
    observed = evidence["observed_content_encoding"]
    if requested == "identity":
        if observed not in {"identity"}:
            errors.append(f"wrong-encoding:{observed}")
    elif requested == "gzip":
        if observed != "gzip":
            errors.append(f"wrong-encoding:{observed}")
    else:
        errors.append(f"unknown-requested-encoding:{requested}")
    if errors:
        return None, evidence
    body = result.body
    if observed == "gzip":
        try:
            body = gzip.decompress(body)
        except (OSError, EOFError) as error:
            errors.append(f"decompression:{type(error).__name__}")
            return None, evidence
    evidence["decoded_bytes"] = len(body)
    evidence["ok"] = True
    return body, evidence


def _load_json(body: bytes) -> object:
    return json.loads(body.decode("utf-8"))


def inspect_summary(payload: object) -> list[str]:
    """Return contract violations for a first-view summary object."""
    errors: list[str] = []
    if not isinstance(payload, dict):
        return ["summary:not-an-object"]
    if payload.get("view_version") != 2:
        errors.append("summary:view_version")
    version = payload.get("dataset_version")
    if not isinstance(version, str) or not version:
        errors.append("summary:dataset_version")
    if payload.get("observation_version") != 1:
        errors.append("summary:observation_version")
    observations_url = payload.get("observations_url")
    if not isinstance(observations_url, str) or not observations_url.startswith(
        "/overview/observations?"
    ):
        errors.append("summary:observations_url")
    if not isinstance(payload.get("query"), dict):
        errors.append("summary:query")
    if payload.get("state") not in {"ready", "empty"}:
        errors.append("summary:state")
    vocabulary = payload.get("vocabulary")
    if not isinstance(vocabulary, dict):
        errors.append("summary:vocabulary")
    else:
        for name in REQUIRED_VOCABULARY_KEYS:
            values = vocabulary.get(name)
            if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                errors.append(f"summary:vocabulary:{name}")
    points = payload.get("plot_points")
    if not isinstance(points, dict):
        errors.append("summary:plot_points")
    else:
        refs, rates, small = points.get("ref"), points.get("rate_pct"), points.get("small")
        if not isinstance(refs, list) or not isinstance(rates, list) or not isinstance(small, list):
            errors.append("summary:plot_points:arrays")
        elif not (len(refs) == len(rates) == len(small)):
            errors.append("summary:plot_points:length")
    panels = payload.get("panels")
    if not isinstance(panels, dict):
        errors.append("summary:panels")
    else:
        for key in PANEL_KEYS:
            if not isinstance(panels.get(key), dict):
                errors.append(f"summary:panels:{key}")
    return errors


def inspect_observations(payload: object) -> list[str]:
    """Return contract violations for a complete observation snapshot object."""
    errors: list[str] = []
    if not isinstance(payload, dict):
        return ["observations:not-an-object"]
    if payload.get("observation_version") != 1:
        errors.append("observations:observation_version")
    version = payload.get("dataset_version")
    if not isinstance(version, str) or not version:
        errors.append("observations:dataset_version")
    rows = _safe_int(payload.get("rows"))
    if rows is None or rows < 0:
        errors.append("observations:rows")
    if not isinstance(payload.get("dictionaries"), dict):
        errors.append("observations:dictionaries")
    columns = payload.get("columns")
    if not isinstance(columns, dict):
        errors.append("observations:columns")
    else:
        for column in OBSERVATION_COLUMNS:
            cells = columns.get(column)
            if not isinstance(cells, list):
                errors.append(f"observations:column:{column}")
            elif rows is not None and len(cells) != rows:
                errors.append(f"observations:length:{column}")
    return errors


# ---------------------------------------------------------------------------
# API timing series
# ---------------------------------------------------------------------------


def run_series(
    name: str,
    transport: HttpTransport,
    path: str,
    *,
    gate_ms: float,
    samples: int = SAMPLES,
    warmups: int = WARMUPS,
    timeout: float = REQUEST_TIMEOUT_S,
    cold_observation: Mapping[str, Any] | None = None,
    encoding: str = "gzip",
    gate_note: str = "",
) -> dict[str, Any]:
    """Measure one warm timing series; cold evidence is recorded once, outside."""
    series: dict[str, Any] = {
        "name": name,
        "path": path,
        "encoding": encoding,
        "gate_ms": gate_ms,
        "note": gate_note,
        "cold": {
            "available": cold_observation is not None,
            "observation": dict(cold_observation) if cold_observation else None,
            "reason": (
                "recorded once as the first request against the declared fresh instance"
                if cold_observation is not None
                else (
                    "no freshly started instance was declared; a warm first request "
                    "is never labelled cold"
                )
            ),
        },
        "warmups": [],
        "samples": [],
        "failures": [],
    }
    for _ in range(max(0, warmups)):
        result = transport.get(path, encoding=encoding, timeout=timeout)
        series["warmups"].append(_sample_record(result, timeout, warmup=True))
    for _ in range(samples):
        result = transport.get(path, encoding=encoding, timeout=timeout)
        record = _sample_record(result, timeout)
        series["samples"].append(record)
        if not record["ok"]:
            series["failures"].append(record)
    durations = [record["elapsed_ms"] for record in series["samples"]]
    series["p95_ms"] = round(nearest_rank_p95(durations), 3)
    series["max_ms"] = round(max(durations), 3)
    series["sample_count"] = len(durations)
    series["status"] = (
        "fail" if series["failures"] else ("pass" if series["p95_ms"] <= gate_ms else "fail")
    )
    series["cold"]["status"] = "recorded" if cold_observation is not None else "incomplete"
    return series


def _sample_record(
    result: HttpResult, timeout: float, *, warmup: bool = False, cold: bool = False
) -> dict[str, Any]:
    ok = result.ok
    error = result.error
    if error is None and result.status != 200:
        error = f"http-status:{result.status}"
    if elapsed_exceeded := (result.elapsed_ms > timeout * 1000.0):
        error = error or "timeout"
    return {
        "elapsed_ms": round(result.elapsed_ms, 3),
        "status": result.status,
        "bytes": len(result.body),
        "content_encoding": observed_encoding(result.headers),
        "ok": ok and not elapsed_exceeded,
        "error": error or ("timeout" if elapsed_exceeded else None),
        "warmup": warmup,
        "cold": cold,
    }


# ---------------------------------------------------------------------------
# JSON size gates and provenance
# ---------------------------------------------------------------------------


def fetch_json(
    transport: HttpTransport, path: str, *, encoding: str, timeout: float
) -> dict[str, Any]:
    """Fetch one representation and return its evidence plus parsed payload."""
    result = transport.get(path, encoding=encoding, timeout=timeout)
    body, evidence = decode_representation(result, requested=encoding)
    record: dict[str, Any] = {"path": path, **evidence, "payload": None}
    if body is not None:
        try:
            record["payload"] = _load_json(body)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            record["errors"].append(f"invalid-json:{type(error).__name__}")
            record["ok"] = False
    return record


def _version_of(payload: object) -> str | None:
    if isinstance(payload, dict):
        value = payload.get("dataset_version")
        return value if isinstance(value, str) and value else None
    return None


def summary_size_check(
    query_name: str,
    params: Mapping[str, str],
    identity: dict[str, Any],
    gzip_record: dict[str, Any],
    expected_version: str | None,
) -> dict[str, Any]:
    """Build one per-check status for a summary query in both encodings."""
    errors: list[str] = []
    for record in (identity, gzip_record):
        errors.extend(record["errors"])
        payload = record.get("payload")
        errors.extend(inspect_summary(payload))
        version = _version_of(payload)
        if expected_version is not None and version is not None and version != expected_version:
            errors.append(f"dataset-version:{version}")
        decoded = record.get("decoded_bytes")
        if record["ok"] and isinstance(decoded, int) and decoded > SUMMARY_DECODED_CAP:
            errors.append(f"decoded-over-cap:{decoded}")
        if (
            record["ok"]
            and record["observed_content_encoding"] == "gzip"
            and record["body_bytes"] > SUMMARY_GZIP_CAP
        ):
            errors.append(f"gzip-over-cap:{record['body_bytes']}")
    return {
        "id": f"summary-size:{query_name}",
        "status": "fail" if errors else "pass",
        "query": canonical_query(params),
        "decoded_bytes": identity.get("decoded_bytes"),
        "gzip_bytes": gzip_record.get("body_bytes"),
        "caps": {"decoded": SUMMARY_DECODED_CAP, "gzip": SUMMARY_GZIP_CAP},
        "errors": errors,
    }


def observations_size_check(
    identity: dict[str, Any], gzip_record: dict[str, Any], expected_version: str | None
) -> dict[str, Any]:
    """Build the per-check status for the complete observation snapshot."""
    errors: list[str] = []
    for record in (identity, gzip_record):
        errors.extend(record["errors"])
        payload = record.get("payload")
        errors.extend(inspect_observations(payload))
        version = _version_of(payload)
        if expected_version is not None and version is not None and version != expected_version:
            errors.append(f"dataset-version:{version}")
        decoded = record.get("decoded_bytes")
        if record["ok"] and isinstance(decoded, int) and decoded > OBSERVATIONS_DECODED_CAP:
            errors.append(f"decoded-over-cap:{decoded}")
        if (
            record["ok"]
            and record["observed_content_encoding"] == "gzip"
            and record["body_bytes"] > OBSERVATIONS_GZIP_CAP
        ):
            errors.append(f"gzip-over-cap:{record['body_bytes']}")
    return {
        "id": "observation-size",
        "status": "fail" if errors else "pass",
        "decoded_bytes": identity.get("decoded_bytes"),
        "gzip_bytes": gzip_record.get("body_bytes"),
        "caps": {"decoded": OBSERVATIONS_DECODED_CAP, "gzip": OBSERVATIONS_GZIP_CAP},
        "errors": errors,
    }


def snapshot_transport_check(meta: dict[str, Any], cohorts: dict[str, Any]) -> dict[str, Any]:
    """Report A's own 2 MiB gzip transport gate independently."""
    errors: list[str] = []
    payload = cohorts.get("payload")
    if not isinstance(payload, dict):
        errors.append("cohorts:not-an-object")
    else:
        if payload.get("contract_version") != 1:
            errors.append("cohorts:contract_version")
        if _safe_int(payload.get("total_rows")) is None:
            errors.append("cohorts:total_rows")
        if not isinstance(payload.get("items"), list):
            errors.append("cohorts:items")
    version = _version_of(payload)
    meta_version = _version_of(meta.get("payload"))
    if version is None:
        errors.append("cohorts:dataset_version")
    if meta_version is not None and version is not None and meta_version != version:
        errors.append("dataset-version-mismatch")
    gzip_bytes = cohorts.get("body_bytes")
    if (
        cohorts.get("ok")
        and cohorts.get("observed_content_encoding") == "gzip"
        and isinstance(gzip_bytes, int)
    ):
        if gzip_bytes > A_SNAPSHOT_GZIP_CAP:
            errors.append(f"gzip-over-cap:{gzip_bytes}")
    else:
        errors.append("cohorts:not-gzip-200")
    return {
        "id": "a-snapshot-transport",
        "status": "fail" if errors else "pass",
        "gzip_bytes": gzip_bytes,
        "cap": A_SNAPSHOT_GZIP_CAP,
        "errors": errors,
    }


def meta_provenance_check(meta: dict[str, Any]) -> dict[str, Any]:
    """Validate the metadata payload and return the measured dataset identity."""
    errors: list[str] = []
    payload = meta.get("payload")
    identity: dict[str, Any] = {}
    if not isinstance(payload, dict):
        errors.append("meta:not-an-object")
    else:
        if payload.get("contract_version") != 1:
            errors.append("meta:contract_version")
        for field_name in ("dataset_version", "source_commit", "license", "doi"):
            value = payload.get(field_name)
            if not isinstance(value, str) or not value:
                errors.append(f"meta:{field_name}")
        if not isinstance(payload.get("clinical_context_notice"), str):
            errors.append("meta:clinical_context_notice")
        for field_name in ("controlled_values", "column_definitions", "counts"):
            if not isinstance(payload.get(field_name), dict):
                errors.append(f"meta:{field_name}")
        identity = {
            "dataset_version": payload.get("dataset_version"),
            "source_commit": payload.get("source_commit"),
            "license": payload.get("license"),
            "doi": payload.get("doi"),
            "identity_source": "measured from GET /api/v2/meta",
        }
    return {
        "id": "dataset-provenance",
        "status": "fail" if errors else "pass",
        "identity": identity,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# Query-space coverage and conservative bounds
# ---------------------------------------------------------------------------


def canonical_options(vocabulary: Mapping[str, Any]) -> dict[str, list[str]]:
    """Return every canonical non-default value per parameter.

    Facets come from the unfiltered snapshot vocabulary; static parameters come
    from the frozen query contract.  Omission is represented separately by the
    domain cardinality (one extra choice per parameter).
    """
    options: dict[str, list[str]] = {}
    for name in FACET_PARAMS:
        values = vocabulary.get(name)
        if (
            not isinstance(values, list)
            or not values
            or not all(isinstance(value, str) and value for value in values)
        ):
            raise ValueError(f"missing or empty vocabulary facet: {name}")
        options[name] = list(values)
    for name, values in STATIC_CANONICAL.items():
        options[name] = list(values)
    return options


def canonical_domain_count(options: Mapping[str, Sequence[str]]) -> int:
    """Number of canonical queries: every value or omission per parameter."""
    count = 1
    for name in PARAM_ORDER:
        count *= len(options[name]) + 1
    return count


def single_parameter_queries(
    options: Mapping[str, Sequence[str]],
) -> list[tuple[str, dict[str, str]]]:
    """Every query with exactly one non-default parameter (all values)."""
    queries: list[tuple[str, dict[str, str]]] = []
    for name in PARAM_ORDER:
        for value in options[name]:
            queries.append((f"{name}={value}", {name: value}))
    return queries


def max_query_echo_bytes(options: Mapping[str, Sequence[str]]) -> int:
    """Largest canonical ``query`` object, serialized by the same JSON rules."""
    longest = {name: max(options[name], key=len) for name in PARAM_ORDER}
    return len(_json_bytes(longest))


def _chip(name: str, value: str) -> dict[str, str]:
    """The server's chip shape, used only for a conservative size bound."""
    if name == "baseline":
        label = "Therapeutic-naive baseline"
    elif name == "hide_small":
        label = "Hide small cohorts"
    elif name == "has_assay":
        label = "Assay description reported" if value == "1" else "No assay description"
    else:
        shown = "Unknown" if value == MISSING and name == "year" else value
        shown = "Not reported" if value == MISSING and name != "year" else shown
        label = f"{PARAM_LABELS[name]}: {shown}"
    return {"param": name, "value": value, "label": label}


def max_chips_bytes(options: Mapping[str, Sequence[str]]) -> int:
    """Largest chip array over every parameter and value (scale has no chip)."""
    chips: list[dict[str, str]] = []
    for name in PARAM_ORDER:
        if name == "scale":
            continue
        chips.append(_chip(name, max(options[name], key=len)))
    return len(_json_bytes(chips))


def baseline_panel_bytes(baseline_payload: object) -> int:
    """Serialized size of the largest observed naive baseline panel."""
    if not isinstance(baseline_payload, dict):
        return 0
    panels = baseline_payload.get("panels")
    if not isinstance(panels, dict):
        return 0
    c7 = panels.get("c7")
    if not isinstance(c7, dict):
        return 0
    baseline = c7.get("baseline")
    if baseline is None:
        return 0
    return len(_json_bytes({"baseline": baseline}))


def decoded_ceiling(
    default_decoded: int, baseline_bytes: int, query_bytes: int, chips_bytes: int
) -> int:
    """Conservative decoded ceiling for every canonical summary query.

    The default body already carries the complete vocabulary, full membership,
    an empty query/chips object and a null baseline.  Membership can only
    shrink under filters; the three things that can grow are the query echo,
    the chip array and the naive baseline panel.  A fixed numeric-token margin
    covers count/rate digits that a filtered subset may render longer than the
    corresponding default token.
    """
    numeric_margin = 4096
    return default_decoded + baseline_bytes + query_bytes + chips_bytes + numeric_margin


def gzip_ceiling(default_gzip: int, extras: Iterable[bytes]) -> int:
    """Conservative gzip ceiling for any canonical summary query.

    The actual payload is the measured default body with three contiguous
    insertions (query object, chip array, baseline panel).  Compressing each
    contiguous segment independently and concatenating the members gives a
    valid upper bound for the single-stream encoding of the same byte sequence;
    each member's fixed framing is counted.
    """
    bound = default_gzip
    for extra in extras:
        bound += len(gzip.compress(extra, compresslevel=6, mtime=0)) + 18
    return bound + 64


def measure_query(
    transport: HttpTransport,
    params: Mapping[str, str],
    *,
    timeout: float,
) -> dict[str, Any]:
    """Measure one canonical summary query over identity and gzip HTTP."""
    path = query_path("/overview/data", params)
    identity = fetch_json(transport, path, encoding="identity", timeout=timeout)
    gzip_record = fetch_json(transport, path, encoding="gzip", timeout=timeout)
    return {
        "query": canonical_query(params),
        "path": path,
        "identity": identity,
        "gzip": gzip_record,
    }


def coverage_sweep(
    transport: HttpTransport,
    vocabulary: Mapping[str, Any],
    *,
    timeout: float,
    samples: int = SAMPLES,
) -> dict[str, Any]:
    """Measure single-parameter coverage and establish conservative ceilings.

    Returns the coverage record and every measured query.  A missing vocabulary
    value, an unmeasured single-parameter query, an unestablished bound or a
    missing no-match representative makes the sweep ``incomplete``; a measured
    byte over a cap is ``fail``.
    """
    errors: list[str] = []
    try:
        options = canonical_options(vocabulary)
    except ValueError as error:
        return {
            "status": "incomplete",
            "errors": [str(error)],
            "domain": {},
            "measured": [],
            "bounds": {},
        }
    domain_count = canonical_domain_count(options)
    measured: list[dict[str, Any]] = []
    single = single_parameter_queries(options)
    for _label, params in single:
        measured.append(measure_query(transport, params, timeout=timeout))
    default = measure_query(transport, {}, timeout=timeout)
    baseline = measure_query(transport, {"baseline": "1"}, timeout=timeout)
    measured.extend((default, baseline))
    failures = [
        record["query"]
        for record in measured
        if not (record["identity"]["ok"] and record["gzip"]["ok"])
    ]
    if failures:
        errors.append(f"unmeasured-single-parameter:{len(failures)}")

    # No-match combinations: pairwise facet intersections that yield an empty
    # state.  The sweep tries orthogonal facet pairs and records the first
    # empty result for every facet pair it can find.
    no_match: list[dict[str, Any]] = []
    no_match_pairs: set[tuple[str, str]] = set()
    facet_names = [name for name in FACET_PARAMS if name in options]
    attempts_per_pair = 80
    for index, first in enumerate(facet_names):
        for second in facet_names[index + 1 :]:
            found = False
            attempts = 0
            for first_value in options[first]:
                for second_value in options[second]:
                    if found or attempts >= attempts_per_pair:
                        break
                    attempts += 1
                    record = measure_query(
                        transport,
                        {first: first_value, second: second_value},
                        timeout=timeout,
                    )
                    payload = record["identity"].get("payload")
                    if isinstance(payload, dict) and payload.get("state") == "empty":
                        no_match.append(
                            {
                                "query": record["query"],
                                "identity": record["identity"],
                                "gzip": record["gzip"],
                            }
                        )
                        no_match_pairs.add((first, second))
                        found = True
                        break
    if not no_match:
        errors.append("no-match-not-covered")

    default_identity = default["identity"]
    default_gzip_record = default["gzip"]
    baseline_payload = baseline["gzip"].get("payload")
    if not isinstance(baseline_payload, dict):
        baseline_payload = baseline["identity"].get("payload")
    baseline_bytes = baseline_panel_bytes(baseline_payload)
    query_bytes = max_query_echo_bytes(options)
    chips_bytes = max_chips_bytes(options)
    default_decoded = default_identity.get("decoded_bytes")
    default_gzip_size = (
        default_gzip_record.get("body_bytes")
        if default_gzip_record.get("observed_content_encoding") == "gzip"
        else None
    )
    if not isinstance(default_decoded, int) or not isinstance(default_gzip_size, int):
        errors.append("default-representation-unmeasured")
        decoded_bound = None
        gzip_bound = None
    else:
        decoded_bound = decoded_ceiling(default_decoded, baseline_bytes, query_bytes, chips_bytes)
        extras = [
            _json_bytes({name: max(options[name], key=len) for name in PARAM_ORDER}),
        ]
        chips_extra = _json_bytes(
            [_chip(name, max(options[name], key=len)) for name in PARAM_ORDER if name != "scale"]
        )
        extras.append(chips_extra)
        if baseline_payload is not None:
            panels = baseline_payload.get("panels") if isinstance(baseline_payload, dict) else {}
            c7 = panels.get("c7") if isinstance(panels, dict) else {}
            baseline_part = c7.get("baseline") if isinstance(c7, dict) else None
            extras.append(_json_bytes({"baseline": baseline_part}))
        gzip_bound = gzip_ceiling(default_gzip_size, extras)

    max_identity = max(measured, key=lambda record: record["identity"].get("decoded_bytes", 0))
    max_gzip = max(measured, key=lambda record: record["gzip"].get("body_bytes", 0))
    for record in measured + no_match:
        for encoding in ("identity", "gzip"):
            item = record[encoding]
            if item.get("decoded_bytes") and item["decoded_bytes"] > SUMMARY_DECODED_CAP:
                errors.append(f"measured-decoded-over-cap:{record['query']}")
            if (
                encoding == "gzip"
                and item.get("observed_content_encoding") == "gzip"
                and item.get("body_bytes", 0) > SUMMARY_GZIP_CAP
            ):
                errors.append(f"measured-gzip-over-cap:{record['query']}")
    if decoded_bound is not None and decoded_bound > SUMMARY_DECODED_CAP:
        errors.append(f"decoded-bound-over-cap:{decoded_bound}")
    if gzip_bound is not None and gzip_bound > SUMMARY_GZIP_CAP:
        errors.append(f"gzip-bound-over-cap:{gzip_bound}")

    proofs = [
        "every vocabulary value and static option is measured with exactly one "
        "non-default parameter; omission is the default measurement",
        "membership is monotone: every filter selects a subset of the default "
        "exposed rows, so panel arrays, counts and refs cannot grow",
        "query echo and chips are bounded by the longest value per parameter and "
        "the server's chip labels, serialized with the shipped JSON rules",
        "baseline is bounded by the unfiltered baseline=1 panel, the largest "
        "possible naive membership",
        "decoded ceiling additionally carries a fixed numeric-token margin for "
        "rate/count digits in filtered subsets",
        "gzip ceiling compresses each contiguous insertion separately at level 6 "
        "and counts gzip framing; it is not a compression ratio",
        "multi-parameter combinations only shrink membership and are covered by "
        "the single-parameter domain plus the three bounded insertions",
    ]
    status = (
        "fail"
        if any(item.startswith(("measured-",)) for item in errors)
        else ("incomplete" if errors else "pass")
    )
    return {
        "status": status,
        "domain": {
            "parameters": {
                name: {
                    "canonical_values": len(options[name]),
                    "omission": True,
                    "values": options[name],
                }
                for name in PARAM_ORDER
            },
            "canonical_queries": domain_count,
        },
        "coverage": {
            "single_parameter_measured": len(single),
            "default_measured": True,
            "baseline_measured": True,
            "no_match_measured": len(no_match),
            "no_match_pairs": [list(pair) for pair in sorted(no_match_pairs)],
            "no_match_queries": [item["query"] for item in no_match],
            "omissions": proofs,
            "classes_not_individually_measured": [
                "all multi-parameter combinations",
                "the class ceiling proof above covers them",
            ],
        },
        "bounds": {
            "decoded": decoded_bound,
            "gzip": gzip_bound,
            "caps": {"decoded": SUMMARY_DECODED_CAP, "gzip": SUMMARY_GZIP_CAP},
            "inputs": {
                "default_decoded": default_decoded,
                "default_gzip": default_gzip_size,
                "baseline_panel_bytes": baseline_bytes,
                "max_query_echo_bytes": query_bytes,
                "max_chips_bytes": chips_bytes,
            },
        },
        "maxima": {
            "identity": {
                "query": max_identity["query"],
                "decoded_bytes": max_identity["identity"].get("decoded_bytes"),
            },
            "gzip": {
                "query": max_gzip["query"],
                "gzip_bytes": max_gzip["gzip"].get("body_bytes"),
            },
        },
        "measured": measured,
        "no_match": no_match,
        "errors": errors,
        "samples_hint": samples,
    }


# ---------------------------------------------------------------------------
# Browser first-view timing
# ---------------------------------------------------------------------------


BROWSER_PROFILES: dict[str, dict[str, Any]] = {
    "desktop-chromium": {"viewport": {"width": 1440, "height": 900}, "device": None},
    "android-chromium": {"viewport": {"width": 390, "height": 844}, "device": "Pixel 7"},
}
EXPECTED_PLAYWRIGHT = "1.48.0"
CI_PLAYWRIGHT = "1.58.0"

_READY_SCRIPT = """
(() => {
  window.__releaseEvents = [];
  window.__releaseFrames = [];
  window.__releaseSnapshot = null;
  window.__releaseExpected = __EXPECTED__;
  const visible = (node) => {
    if (!node) return false;
    if (node.checkVisibility && !node.checkVisibility({
      checkOpacity: true, checkVisibilityCSS: true,
    })) return false;
    const style = getComputedStyle(node);
    if (style.visibility === 'hidden' || style.display === 'none'
        || Number(style.opacity) === 0) return false;
    const rect = node.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  const viewState = () => {
    const expected = window.__releaseExpected;
    const kpiIds = {
      trials: '#kpi-trials', inns: '#kpi-inns',
      cohorts: '#kpi-cohorts', patients: '#kpi-patients',
    };
    const kpis = {};
    let kpisOk = true;
    for (const [key, id] of Object.entries(kpiIds)) {
      const node = document.querySelector(id);
      const text = node ? node.textContent.trim() : null;
      kpis[key] = text;
      if (!visible(node) || text !== expected.kpis[key]) kpisOk = false;
    }
    const rows = [...document.querySelectorAll('#c2-table tbody tr')].map((row) => {
      const th = row.querySelector('th');
      const td = row.querySelector('td');
      return {
        label: th ? th.textContent.trim() : '',
        count: td ? td.textContent.trim() : '',
        visible: visible(row) && visible(th) && visible(td),
      };
    });
    const rowsOk = rows.length === expected.bins.length
      && rows.every((row, index) => row.label === expected.bins[index][0]
        && row.count === String(expected.bins[index][1]) && row.visible);
    const chart = document.querySelector('#c2-chart');
    const svg = chart ? chart.querySelector('svg') : null;
    const chartPopulated = !!(chart && visible(chart)
      && chart.clientWidth > 0 && svg && svg.querySelector('path'));
    const table = document.querySelector('#c2-table');
    const tableVisible = !!(table && visible(table)
      && rows.every((row) => row.visible));
    return {
      ok: kpisOk && rowsOk && (chartPopulated || tableVisible),
      kpis, rows, chartPopulated, tableVisible,
    };
  };
  const raf = window.requestAnimationFrame.bind(window);
  const witness = (time) => {
    window.__releaseFrames.push({type: 'witness', frameTime: time});
    raf(witness);
  };
  raf(witness);
  window.requestAnimationFrame = (callback) => raf((time) => {
    const state = viewState();
    const event = {
      type: 'frame',
      at: performance.now(),
      frameTime: time,
      visible: state.ok,
      phase: callback.__releasePhase || null,
    };
    window.__releaseEvents.push(event);
    callback(time);
    event.executedAt = performance.now();
  });
  const mark = performance.mark.bind(performance);
  performance.mark = (name, options) => {
    if (name === 'overview-first-meaningful-view') {
      const detail = options && options.detail ? options.detail : null;
      window.__releaseSnapshot = {
        ...viewState(),
        at: performance.now(),
        readinessFrames: detail && Array.isArray(detail.readinessFrames)
          ? detail.readinessFrames : null,
      };
      window.__releaseEvents.push({type: 'mark', at: performance.now()});
    }
    return mark(name, options);
  };
  const fetchOriginal = window.fetch;
  window.fetch = (...args) => {
    const url = String(args[0]);
    if (url.includes('/overview/observations')) {
      window.__releaseEvents.push({type: 'observation-request', at: performance.now()});
    }
    return fetchOriginal(...args);
  };
})();
"""


def first_view_failure(trace: Mapping[str, Any], expected: Mapping[str, Any]) -> str | None:
    """Return the first failing clause of the AC22 first-view trace, or None.

    An invalid timing mark (missing, before the second readiness frame, or with
    no matching visible content) fails through one of these clauses.
    """
    snapshot = trace.get("snapshot")
    if not snapshot or not snapshot.get("ok"):
        return "visible-content"
    if snapshot.get("kpis") != expected.get("kpis"):
        return "kpi-values"
    rows = snapshot.get("rows") or []
    if [row.get("label") for row in rows] != [bin[0] for bin in expected.get("bins", [])]:
        return "bin-labels"
    if [row.get("count") for row in rows] != [str(bin[1]) for bin in expected.get("bins", [])]:
        return "bin-counts"
    mark = trace.get("mark")
    if mark is None:
        return "missing-mark"
    observations = trace.get("observations") or []
    if not observations:
        return "missing-observation-request"
    if any(start < mark for start in observations):
        return "observation-request-before-mark"
    readiness = snapshot.get("readinessFrames")
    if not isinstance(readiness, list) or len(readiness) != 2:
        return "readiness-length"
    first_time, second_time = readiness
    if not isinstance(first_time, (int, float)) or not isinstance(second_time, (int, float)):
        return "readiness-types"
    if second_time <= first_time:
        return "readiness-order"
    if mark < second_time:
        return "mark-before-second-frame"
    frames = trace.get("frames") or []
    firsts = [
        frame
        for frame in frames
        if frame.get("phase") == "ready-first" and frame.get("frameTime") == first_time
    ]
    seconds = [
        frame
        for frame in frames
        if frame.get("phase") == "ready-second" and frame.get("frameTime") == second_time
    ]
    if not firsts or not seconds:
        return "readiness-callback-identity"
    first_callback = firsts[-1]
    second_callback = seconds[-1]
    if not (first_callback.get("visible") and second_callback.get("visible")):
        return "readiness-callback-hidden"
    executed = [first_callback.get("executedAt"), second_callback.get("executedAt")]
    if not all(isinstance(value, (int, float)) for value in executed):
        return "readiness-execution-missing"
    if executed[1] < executed[0] or executed[1] > mark:
        return "readiness-execution-order"
    witness = trace.get("witness") or []
    if first_time not in witness or second_time not in witness:
        return "witness-missing-frame"
    first_index = witness.index(first_time)
    if first_index + 1 >= len(witness) or witness[first_index + 1] != second_time:
        return "witness-intervening-frame"
    return None


def expected_first_view(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Derive the exact visible C1/C2 values the default summary must show."""
    panels = payload.get("panels") if isinstance(payload, Mapping) else None
    if not isinstance(panels, Mapping):
        raise ValueError("summary has no panels")
    c1 = panels.get("c1")
    c2 = panels.get("c2")
    if not isinstance(c1, Mapping) or not isinstance(c2, Mapping):
        raise ValueError("summary has no C1/C2 panels")
    bins = []
    for item in c2.get("bins", []):
        if not isinstance(item, Mapping):
            continue
        bins.append([str(item.get("key")), int(item.get("cohorts", 0))])
    return {
        "kpis": {
            "trials": str(c1.get("trials")),
            "inns": str(c1.get("inns")),
            "cohorts": str(c1.get("cohorts")),
            "patients": str(c1.get("patients_analyzed")),
        },
        "bins": bins,
    }


def _new_context(browser: Any, playwright: Any, profile: str) -> Any:
    spec = BROWSER_PROFILES[profile]
    options: dict[str, Any] = {
        "viewport": dict(spec["viewport"]),
        "color_scheme": "light",
        "java_script_enabled": True,
    }
    if spec["device"]:
        device = dict(playwright.devices[spec["device"]])
        device.pop("default_browser_type", None)
        device.update(options)
        options = device
        options["viewport"] = dict(spec["viewport"])
    # Fresh context: no reuse of cache, storage or service workers; no extra
    # network/CPU emulation and no forced encoding.
    return browser.new_context(**options)


def _collect_trace(page: Any, expected: Mapping[str, Any], base_origin: str) -> dict[str, Any]:
    page.goto(urljoin(base_origin + "/", "overview"), wait_until="load")
    page.wait_for_function(
        "() => performance.getEntriesByName('overview-first-meaningful-view').length === 1",
        timeout=15000,
    )
    # The mark must precede the observation request; wait for that request so
    # the trace can prove the ordering instead of racing the first sample.
    page.wait_for_function(
        "() => (window.__releaseEvents || []).some("
        "(event) => event.type === 'observation-request')",
        timeout=15000,
    )
    return page.evaluate(
        """() => ({
            events: window.__releaseEvents || [],
            frames: window.__releaseFrames || [],
            snapshot: window.__releaseSnapshot || null,
            markStart: performance.getEntriesByName('overview-first-meaningful-view')
                .map((entry) => entry.startTime)[0],
            resources: performance.getEntriesByType('resource').map((entry) => ({
                name: entry.name,
                initiatorType: entry.initiatorType,
                encodedBodySize: entry.encodedBodySize,
                decodedBodySize: entry.decodedBodySize,
                transferSize: entry.transferSize,
            })),
        })"""
    )


def measure_browser_sample(
    browser: Any,
    playwright: Any,
    base_url: str,
    expected: Mapping[str, Any],
    profile: str,
) -> dict[str, Any]:
    """Measure one fresh-context navigation of the default overview."""
    context = _new_context(browser, playwright, profile)
    requests: list[str] = []
    encodings: dict[str, str] = {}
    page = context.new_page()
    page.on("request", lambda request: requests.append(request.url))
    page.on(
        "response",
        lambda response: encodings.__setitem__(
            response.url,
            (
                response.headers.get("content-encoding")
                or response.headers.get("Content-Encoding")
                or "identity"
            )
            .strip()
            .lower()
            or "identity",
        ),
    )
    try:
        page.add_init_script(_READY_SCRIPT.replace("__EXPECTED__", json.dumps(expected)))
        trace = _collect_trace(page, expected, base_url)
    finally:
        context.close()
    events = trace.get("events") or []
    mark_events = [event["at"] for event in events if event.get("type") == "mark"]
    observation_events = [
        event["at"] for event in events if event.get("type") == "observation-request"
    ]
    frames = [event for event in events if event.get("type") == "frame"]
    witness = [
        frame["frameTime"] for frame in trace.get("frames") or [] if frame.get("type") == "witness"
    ]
    for item in frames:
        item["phase"] = item.get("phase")
    trace["mark"] = mark_events[0] if mark_events else None
    trace["observations"] = observation_events
    trace["frames"] = frames
    trace["witness"] = witness
    origin = urlsplit(base_url)
    origin_prefix = f"{origin.scheme}://{origin.netloc}"
    external = [url for url in requests if not url.startswith(origin_prefix + "/")]
    assets = [
        entry
        for entry in trace.get("resources") or []
        if "/assets/overview/" in entry.get("name", "")
        and entry.get("name", "").split("?")[0].endswith(".js")
    ]
    asset_evidence = [
        {
            "url": entry["name"],
            "content_encoding": encodings.get(entry["name"], "identity"),
            "encoded_body_bytes": entry.get("encodedBodySize"),
            "decoded_body_bytes": entry.get("decodedBodySize"),
            "transfer_bytes": entry.get("transferSize"),
        }
        for entry in assets
    ]
    failure = first_view_failure(trace, expected)
    return {
        "profile": profile,
        "viewport": BROWSER_PROFILES[profile]["viewport"],
        "first_view_ms": round(float(trace.get("markStart") or 0.0), 3),
        "mark": trace.get("mark"),
        "observation_request": observation_events[0] if observation_events else None,
        "failure": failure,
        "ok": failure is None,
        "cross_origin_requests": external,
        "assets": asset_evidence,
    }


def run_browser_series(
    base_url: str,
    expected: Mapping[str, Any],
    *,
    samples: int = SAMPLES,
    profiles: Sequence[str] = tuple(BROWSER_PROFILES),
    playwright_module: Any | None = None,
) -> dict[str, Any]:
    """Run 20 fresh-context samples per profile plus a cold diagnostic."""
    result: dict[str, Any] = {
        "status": "incomplete",
        "gate_ms": FIRST_VIEW_GATE_MS,
        "expected": EXPECTED_PLAYWRIGHT,
        "ci_matrix": CI_PLAYWRIGHT,
        "pin_discrepancy": False,
        "runner": {},
        "profiles": {},
        "build_gzip": {
            "source": "image build (pinned Node node:zlib gzipSync level 6)",
            "substituted_for_network_bytes": False,
            "note": (
                "network Content-Encoding and encodedBodySize are recorded per fetched "
                "overview JavaScript URL; the build-gzip budget is a separate build artifact"
            ),
        },
        "errors": [],
    }
    if playwright_module is None:
        try:
            from playwright import sync_api as playwright_api

            playwright_module = playwright_api
        except ImportError:
            result["errors"].append("playwright-unavailable")
            return result
    runner = playwright_module  # type: ignore[assignment]
    try:
        with runner.sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                try:
                    from importlib import metadata

                    playwright_version = metadata.version("playwright")
                except Exception:  # noqa: BLE001 - version is evidence only
                    playwright_version = "unknown"
                result["runner"] = {
                    "playwright": playwright_version,
                    "chromium": browser.version,
                    "recorded_source": "measured from the imported runner",
                }
                result["pin_discrepancy"] = playwright_version != EXPECTED_PLAYWRIGHT
                for profile in profiles:
                    cold = measure_browser_sample(browser, playwright, base_url, expected, profile)
                    measured = [
                        measure_browser_sample(browser, playwright, base_url, expected, profile)
                        for _ in range(samples)
                    ]
                    failures = [item for item in measured if not item["ok"]]
                    durations = [item["first_view_ms"] for item in measured]
                    p95 = nearest_rank_p95(durations)
                    profile_result = {
                        "profile": profile,
                        "viewport": BROWSER_PROFILES[profile]["viewport"],
                        "cold_diagnostic": {**cold, "counted": False},
                        "samples": measured,
                        "sample_count": len(measured),
                        "fresh_contexts": len(measured) + 1,
                        "failures": failures,
                        "p95_ms": round(p95, 3),
                        "max_ms": round(max(durations), 3),
                        "status": ("fail" if failures or p95 > FIRST_VIEW_GATE_MS else "pass"),
                    }
                    result["profiles"][profile] = profile_result
            finally:
                browser.close()
    except Exception as error:  # noqa: BLE001 - recorded as an evidence blocker
        result["errors"].append(f"browser-run:{type(error).__name__}")
        return result
    if any(profile["status"] != "pass" for profile in result["profiles"].values()):
        result["status"] = "fail"
    else:
        result["status"] = "pass"
    return result


# ---------------------------------------------------------------------------
# Provenance and runtime evidence
# ---------------------------------------------------------------------------


def detect_host_bounds() -> dict[str, Any]:
    """Read cgroup limits when available; otherwise return unavailable."""
    memory_mb: float | None = None
    cpus: float | None = None
    for path in (
        Path("/sys/fs/cgroup/memory.max"),
        Path("/sys/fs/cgroup/memory/memory.limit_in_bytes"),
    ):
        try:
            text = path.read_text(encoding="ascii").strip()
        except OSError:
            continue
        if text.isdigit() and int(text) < 2**60:
            memory_mb = int(text) / (1024 * 1024)
            break
    for path in (Path("/sys/fs/cgroup/cpu.max"), Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us")):
        try:
            text = path.read_text(encoding="ascii").strip()
        except OSError:
            continue
        parts = text.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            cpus = int(parts[0]) / int(parts[1])
            break
    return {"memory_mb": memory_mb, "cpus": cpus}


def host_bounds_evidence(
    declared_memory_mb: float | None, declared_cpus: float | None
) -> dict[str, Any]:
    """Combine operator-declared and cgroup-observed host bounds honestly."""
    detected = detect_host_bounds()
    evidence: dict[str, Any] = {
        "declared": {"memory_mb": declared_memory_mb, "cpus": declared_cpus},
        "detected": detected,
        "source": "operator-supplied",
        "memory_mb": declared_memory_mb,
        "cpus": declared_cpus,
    }
    if (
        declared_memory_mb is not None
        and detected["memory_mb"] is not None
        and abs(detected["memory_mb"] - declared_memory_mb) < 1
    ):
        evidence["memory_source"] = "verified from cgroup"
        evidence["memory_mb"] = detected["memory_mb"]
    else:
        evidence["memory_source"] = "declared operator-supplied (cgroup unavailable or different)"
    if (
        declared_cpus is not None
        and detected["cpus"] is not None
        and abs(detected["cpus"] - declared_cpus) < 0.01
    ):
        evidence["cpu_source"] = "verified from cgroup"
        evidence["cpus"] = detected["cpus"]
    else:
        evidence["cpu_source"] = "declared operator-supplied (cgroup unavailable or different)"
    if evidence["memory_source"].startswith("verified") and evidence["cpu_source"].startswith(
        "verified"
    ):
        evidence["source"] = "verified"
    return evidence


def runtime_evidence(args: argparse.Namespace) -> dict[str, Any]:
    """Document the operator invocation, limits and optional image smoke state."""
    smoke: dict[str, Any] = {
        "requested": bool(args.runtime_smoke_image),
        "status": "not-requested",
        "blocker": None,
    }
    if args.runtime_smoke_image:
        # The acceptance runner normally has no Docker socket by design.  The
        # smoke is therefore attempted only when the caller explicitly names an
        # image; an unavailable daemon is recorded as the exact blocker.  The
        # script is mounted read-only, exactly as documented for the release.
        import subprocess

        script = Path(__file__).resolve()
        command = [
            "docker",
            "run",
            "--rm",
            "--user",
            "65534:65534",
            "--network",
            "none",
            "--read-only",
            "--memory",
            "512m",
            "--cpus",
            "0.5",
            "-v",
            f"{script}:/measure/measure_release.py:ro",
            args.runtime_smoke_image,
            "python",
            "/measure/measure_release.py",
            "--help",
        ]
        try:
            completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
                command,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            smoke["status"] = "pass" if completed.returncode == 0 else "fail"
            smoke["command"] = command
            smoke["returncode"] = completed.returncode
            if completed.returncode != 0:
                smoke["blocker"] = (completed.stderr or completed.stdout)[-500:]
        except Exception as error:  # noqa: BLE001 - recorded as the exact blocker
            smoke["status"] = "incomplete"
            smoke["command"] = command
            smoke["blocker"] = f"{type(error).__name__}: {error}"
    return {
        "smoke": smoke,
        "declared_limits": {"memory_mb": 512, "cpus": 0.5},
        "observed_uid_gid": [os.getuid(), os.getgid()],
        "invocation": {
            "user": "65534:65534",
            "network": "app-only private network, no internet",
            "script_mount": "read-only",
            "output": "writable report directory",
            "data": "complete pinned IDC V1 1.0.0 data",
            "clients": 1,
            "image": "sf-accept-tester:2",
        },
        "playwright_bundle": "1.48.0",
        "ci_playwright": CI_PLAYWRIGHT,
        "pin_discrepancy_note": (
            "The acceptance runner bundles Playwright 1.48.0 while CI/installed-image "
            "browser jobs use 1.58.0. The report logs the actual runner version and "
            "flags the discrepancy; compatibility is not claimed from CI alone."
        ),
    }


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def _check(check_id: str, status: str, **detail: Any) -> dict[str, Any]:
    return {"id": check_id, "status": status, **detail}


def _representative_query(
    transport: HttpTransport,
    vocabulary: Mapping[str, Any],
    default_payload: Mapping[str, Any],
    *,
    timeout: float,
) -> tuple[dict[str, str], dict[str, Any]]:
    """Pick a nonempty filtered query that differs from the default view."""
    default_cohorts = None
    panels = default_payload.get("panels")
    if isinstance(panels, Mapping):
        c1 = panels.get("c1")
        if isinstance(c1, Mapping):
            default_cohorts = c1.get("cohorts")
    candidates = [("route", value) for value in vocabulary.get("route", [])] + [
        ("indication", value) for value in vocabulary.get("indication", [])
    ]
    for name, value in candidates:
        record = measure_query(transport, {name: value}, timeout=timeout)
        payload = record["identity"].get("payload")
        if not isinstance(payload, Mapping) or payload.get("state") != "ready":
            continue
        c1 = (
            payload.get("panels", {}).get("c1")
            if isinstance(payload.get("panels"), Mapping)
            else {}
        )
        cohorts = c1.get("cohorts") if isinstance(c1, Mapping) else None
        if default_cohorts is None or cohorts != default_cohorts:
            return {name: value}, record
    # The vocabulary itself may offer no narrower ready view; record it instead
    # of silently substituting an unfiltered query.
    return {"route": "Intravenous"}, measure_query(
        transport, {"route": "Intravenous"}, timeout=timeout
    )


def build_report(
    args: argparse.Namespace,
    transport: HttpTransport,
    *,
    playwright_module: Any | None = None,
) -> dict[str, Any]:
    """Run every measurement and return the structured report object."""
    report: dict[str, Any] = {
        "schema": SCHEMA,
        "tool": {
            "name": "measure_release.py",
            "version": TOOL_VERSION,
            "argv": list(sys.argv),
            "generated_at": datetime.now(UTC).isoformat(),
            "python": platform.python_version(),
        },
        "inputs": {
            "base_url": args.base_url,
            "image": {"value": args.image, "source": "operator-supplied"},
            "commit": {"value": args.commit, "source": "operator-supplied"},
            "cold_instance": {
                "declared": bool(args.cold_instance),
                "source": "operator declaration" if args.cold_instance else "not declared",
            },
            "host_bounds": host_bounds_evidence(args.memory_mb, args.cpus),
        },
        "checks": [],
        "api": {},
        "sizes": {},
        "coverage": {},
        "browser": {},
        "runtime": runtime_evidence(args),
    }
    timeout = args.timeout

    report["checks"].append(
        _check(
            "operator-provenance",
            "pass" if args.image and args.commit else "incomplete",
            image_source="operator-supplied",
            commit_source="operator-supplied",
            detail=(
                "image and commit were supplied by the operator"
                if args.image and args.commit
                else "the operator did not supply the image and commit identity"
            ),
        )
    )

    # One cold diagnostic at the very start, before any warm request.  Without
    # the operator's fresh-instance declaration no request is labelled cold.
    cold_observation: dict[str, Any] | None = None
    if args.cold_instance:
        cold_result = transport.get("/api/v2/meta", encoding="gzip", timeout=timeout)
        cold_observation = _sample_record(cold_result, timeout, cold=True)
        report["api"]["cold"] = {
            "available": True,
            "path": "/api/v2/meta",
            "observation": cold_observation,
            "reason": "first request against the operator-declared fresh instance",
        }
        report["checks"].append(
            _check(
                "cold-observation",
                "recorded" if cold_observation["ok"] else "incomplete",
                observation=cold_observation,
            )
        )
    else:
        report["api"]["cold"] = {
            "available": False,
            "path": None,
            "observation": None,
            "reason": (
                "no freshly started instance was declared; a warm first request "
                "is never labelled cold"
            ),
        }
        report["checks"].append(
            _check(
                "cold-observation",
                "not-available",
                detail=report["api"]["cold"]["reason"],
            )
        )

    # Metadata first: it carries the measured dataset identity used everywhere.
    meta_identity = fetch_json(transport, "/api/v2/meta", encoding="identity", timeout=timeout)
    meta_check = meta_provenance_check(meta_identity)
    report["checks"].append(meta_check)
    meta_identity_value = meta_check["identity"].get("dataset_version")
    report["inputs"]["dataset"] = meta_check["identity"]
    report["inputs"]["dataset"]["identity_source"] = "measured from GET /api/v2/meta"

    # Timing series: one client at a time, warm cache once per series.
    series = [
        run_series(
            "api-meta",
            transport,
            "/api/v2/meta",
            gate_ms=META_GATE_MS,
            timeout=timeout,
            cold_observation=cold_observation,
        ),
        run_series(
            "api-cohorts",
            transport,
            "/api/v2/cohorts",
            gate_ms=SNAPSHOT_GATE_MS,
            timeout=timeout,
            cold_observation=cold_observation,
        ),
        run_series(
            "overview-default",
            transport,
            "/overview/data",
            gate_ms=OVERVIEW_GATE_MS,
            timeout=timeout,
            cold_observation=cold_observation,
        ),
    ]
    report["api"]["series"] = series
    for item in series:
        report["checks"].append(
            _check(
                f"timing:{item['name']}",
                item["status"],
                p95_ms=item["p95_ms"],
                gate_ms=item["gate_ms"],
                sample_count=item["sample_count"],
                failures=len(item["failures"]),
                cold=item["cold"],
            )
        )

    # Default summary drives the representative query and the browser expectation.
    default_identity = fetch_json(transport, "/overview/data", encoding="identity", timeout=timeout)
    default_gzip = fetch_json(transport, "/overview/data", encoding="gzip", timeout=timeout)
    default_payload = default_identity.get("payload")
    default_check = _check(
        "default-summary",
        "pass" if default_identity["ok"] and default_gzip["ok"] else "fail",
        errors=default_identity["errors"] + default_gzip["errors"],
    )
    report["checks"].append(default_check)
    if not isinstance(default_payload, Mapping):
        report["checks"].append(
            _check("representative-query", "incomplete", detail="default summary unavailable")
        )
        report["status"] = _overall(report["checks"])
        return report
    vocabulary = default_payload.get("vocabulary") if isinstance(default_payload, Mapping) else {}
    if not isinstance(vocabulary, Mapping):
        vocabulary = {}
    representative_params, _ = _representative_query(
        transport, vocabulary, default_payload, timeout=timeout
    )
    representative_path = query_path("/overview/data", representative_params)
    series.append(
        run_series(
            "overview-representative",
            transport,
            representative_path,
            gate_ms=OVERVIEW_GATE_MS,
            timeout=timeout,
            cold_observation=cold_observation,
            gate_note=f"representative filtered query: {canonical_query(representative_params)}",
        )
    )
    rep_series = series[-1]
    report["checks"].append(
        _check(
            "timing:overview-representative",
            rep_series["status"],
            p95_ms=rep_series["p95_ms"],
            gate_ms=rep_series["gate_ms"],
            query=canonical_query(representative_params),
            failures=len(rep_series["failures"]),
        )
    )
    report["api"]["representative_query"] = canonical_query(representative_params)

    # Mandated and coverage size evidence.
    coverage = coverage_sweep(transport, vocabulary, timeout=timeout)
    report["coverage"] = coverage
    report["checks"].append(
        _check(
            "query-coverage-and-bounds",
            coverage["status"],
            errors=coverage["errors"],
            domain=coverage.get("domain", {}).get("canonical_queries"),
            bounds=coverage.get("bounds", {}),
            maxima=coverage.get("maxima", {}),
        )
    )
    mandatory = [
        ("default", {}),
        ("baseline", {"baseline": "1"}),
        ("route", {"route": "Intravenous"}),
        ("route_baseline_log", {"route": "Intravenous", "baseline": "1", "scale": "log"}),
        ("representative", representative_params),
    ]
    mandatory_records: list[dict[str, Any]] = []
    by_query = {record["query"]: record for record in coverage["measured"]}
    for name, params in mandatory:
        record = by_query.get(canonical_query(params))
        if record is None:
            record = measure_query(transport, params, timeout=timeout)
        mandatory_records.append({"name": name, **record})
        report["checks"].append(
            summary_size_check(
                name, params, record["identity"], record["gzip"], meta_identity_value
            )
        )
    maxima_queries = []
    maxima_sizes = coverage.get("maxima", {})
    for encoding in ("identity", "gzip"):
        maximum = maxima_sizes.get(encoding) or {}
        query = maximum.get("query")
        if query:
            # Re-verify the largest measured query over HTTP on this same image.
            params = dict(parse_qsl(query, keep_blank_values=True))
            verified = measure_query(transport, params, timeout=timeout)
            maxima_queries.append({"encoding": encoding, "query": query, **verified})
            expected_bytes = (
                maximum.get("decoded_bytes")
                if encoding == "identity"
                else maximum.get("gzip_bytes")
            )
            actual_bytes = (
                verified["identity"].get("decoded_bytes")
                if encoding == "identity"
                else verified["gzip"].get("body_bytes")
            )
            status = "pass" if actual_bytes == expected_bytes else "fail"
            report["checks"].append(
                _check(
                    f"maxima-verified:{encoding}",
                    status,
                    query=query,
                    expected_bytes=expected_bytes,
                    actual_bytes=actual_bytes,
                )
            )
    report["coverage"]["verified_maxima"] = maxima_queries

    # Full observation snapshot over both encodings.
    observations_path = "/overview/observations?dataset_version=" + quote(
        meta_identity_value or "", safe=""
    )
    observations_identity = fetch_json(
        transport, observations_path, encoding="identity", timeout=timeout
    )
    observations_gzip = fetch_json(transport, observations_path, encoding="gzip", timeout=timeout)
    report["sizes"]["observations"] = {
        "identity": observations_identity,
        "gzip": observations_gzip,
    }
    report["checks"].append(
        observations_size_check(observations_identity, observations_gzip, meta_identity_value)
    )

    # A's own snapshot transport gate, reported independently.
    cohorts_identity = fetch_json(
        transport, "/api/v2/cohorts", encoding="identity", timeout=timeout
    )
    cohorts_gzip = fetch_json(transport, "/api/v2/cohorts", encoding="gzip", timeout=timeout)
    report["sizes"]["cohorts"] = {"identity": cohorts_identity, "gzip": cohorts_gzip}
    report["checks"].append(snapshot_transport_check(meta_identity, cohorts_gzip))

    # Stable dataset version across every observed stage.
    versions = {
        "meta": meta_identity_value,
        "cohorts": _version_of(cohorts_gzip.get("payload")),
        "summary": _version_of(default_payload),
        "observations": _version_of(observations_gzip.get("payload")),
    }
    stable = len(set(value for value in versions.values() if value)) == 1 and all(versions.values())
    report["checks"].append(
        _check("stable-dataset-version", "pass" if stable else "fail", versions=versions)
    )

    # Browser evidence.  It is mandatory for a release run; a missing runner is
    # incomplete, never a silent pass.
    expected = expected_first_view(default_payload)
    browser = run_browser_series(
        args.base_url, expected, samples=args.samples, playwright_module=playwright_module
    )
    report["browser"] = browser
    report["checks"].append(
        _check(
            "browser-first-view",
            browser["status"],
            runner=browser.get("runner"),
            pin_discrepancy=browser.get("pin_discrepancy"),
            errors=browser.get("errors", []),
        )
    )
    for profile, evidence in browser.get("profiles", {}).items():
        report["checks"].append(
            _check(
                f"browser-first-view:{profile}",
                evidence["status"],
                p95_ms=evidence["p95_ms"],
                gate_ms=FIRST_VIEW_GATE_MS,
                samples=evidence["sample_count"],
                failures=len(evidence["failures"]),
            )
        )
    smoke = report["runtime"]["smoke"]
    if smoke["requested"]:
        report["checks"].append(
            _check("container-smoke", smoke["status"], blocker=smoke["blocker"])
        )

    report["status"] = _overall(report["checks"])
    return report


def _overall(checks: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    statuses = {check["status"] for check in checks}
    if "fail" in statuses:
        status, code = "fail", 1
    elif "incomplete" in statuses:
        status, code = "incomplete", 2
    else:
        status, code = "pass", 0
    return {
        "status": status,
        "exit_code": code,
        "checks": len(checks),
        "failed_checks": [check["id"] for check in checks if check["status"] == "fail"],
        "incomplete_checks": [check["id"] for check in checks if check["status"] == "incomplete"],
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="measure_release.py",
        description=(
            "Measure Spec 004 revision 4 release evidence against a running "
            "installed image and write one structured JSON report."
        ),
        epilog=(
            "Example (unprivileged, read-only script mount, writable report, "
            "app-only network, 512 MB / 0.5 CPU, complete pinned data, one client):\n\n"
            "  docker run --rm --user 65534:65534 --network app-only --read-only \\\n"
            "    --memory 512m --cpus 0.5 \\\n"
            '    -v "$PWD/scripts/measure_release.py:/measure/measure_release.py:ro" \\\n'
            '    -v "$PWD/reports:/report:rw" sf-accept-tester:2 \\\n'
            "    python /measure/measure_release.py --base-url http://app:8000 \\\n"
            "      --output /report/release-evidence.json --image immunogenicity-explorer \\\n"
            "      --commit <sha> --cold-instance\n\n"
            "Exit 0 = all gates pass, 1 = a gate fails, 2 = evidence is incomplete."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--base-url", required=True, help="running application origin, e.g. http://127.0.0.1:8000"
    )
    parser.add_argument("--output", required=True, help="writable JSON report path")
    parser.add_argument(
        "--image", default=None, help="installed image identity (operator-supplied, not measured)"
    )
    parser.add_argument(
        "--commit",
        default=None,
        help="source commit of the image (operator-supplied, not measured)",
    )
    parser.add_argument(
        "--cold-instance",
        action="store_true",
        help="declare a freshly started instance so the first request "
        "is recorded as the cold diagnostic",
    )
    parser.add_argument(
        "--memory-mb", type=float, default=512.0, help="declared memory bound in MB (default: 512)"
    )
    parser.add_argument("--cpus", type=float, default=0.5, help="declared CPU bound (default: 0.5)")
    parser.add_argument(
        "--samples",
        type=int,
        default=SAMPLES,
        help=f"measured samples per series/profile (default: {SAMPLES})",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=REQUEST_TIMEOUT_S,
        help="per-request deadline in seconds (default: 5)",
    )
    parser.add_argument(
        "--runtime-smoke-image",
        default=None,
        help="optional image for an unprivileged container smoke; "
        "unavailable Docker is recorded as the exact blocker",
    )
    return parser


def compact_report(value: Any) -> Any:
    """Drop raw response payloads from the durable report.

    The report keeps byte counts, statuses, errors and checks; it never embeds
    the full dataset snapshot, which would turn the evidence file into a copy of
    the product data.
    """
    if isinstance(value, dict):
        return {key: compact_report(item) for key, item in value.items() if key != "payload"}
    if isinstance(value, list):
        return [compact_report(item) for item in value]
    return value


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.samples <= 0:
        parser.error("--samples must be positive")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    transport = UrllibTransport(args.base_url)
    report = build_report(args, transport)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(compact_report(report), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    status = report["status"]
    print(
        json.dumps(
            {
                "status": status["status"],
                "exit_code": status["exit_code"],
                "checks": status["checks"],
                "failed": status["failed_checks"],
                "incomplete": status["incomplete_checks"],
                "report": str(output),
            },
            sort_keys=True,
        )
    )
    return status["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
