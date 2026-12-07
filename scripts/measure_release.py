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
  once, requires a valid warm-up, takes 20 measured warm samples and reports the
  nearest-rank p95.  A 200 with the wrong coding, a redirect, a timeout or any
  request error is a retained failed sample or a failed warm-up; nothing is
  silently dropped.  A declared freshly started instance is observed once at
  the very start and recorded at report level only; without that declaration the
  report marks cold evidence unavailable instead of calling a warm request cold.
* JSON size gates: successful identity and gzip 200 bodies, raw body bytes
  excluding headers, actual coding, decompression, contract fields, matching
  canonical query echoes, one stable pinned dataset version and byte-identical
  decoded payloads for both codings.  First-view summary <= 160 KiB decoded /
  32 KiB gzip and the complete observation snapshot <= 320 KiB decoded /
  80 KiB gzip.  A gzip-encoded ``GET /api/v2/cohorts`` snapshot over 2 MiB is
  reported independently (Spec 002 transport gate).
* Query-space coverage: the finite canonical domain is enumerated from the
  unfiltered snapshot vocabulary plus every static option and omission, and
  *every* canonical query is measured in both encodings when the domain fits
  ``--max-sweep-queries``.  Maxima therefore come from the complete measured
  set, not from a heuristic ceiling.  If the domain is larger than the guarded
  budget the coverage check is ``incomplete`` with the exact domain size: the
  tool never invents a conservative bound it cannot validate against the
  shipped serializer, compressor and data.
* Browser first-view timing on the real default ``/overview`` with the pinned
  Chromium, desktop (1440 x 900) and Android (390 x 844) profiles, 20 fresh
  contexts per profile, AC22 readiness (visible exact C1/C2, two frames, mark
  before the observation request) and p95 <= 2.5 s.  The measured User Timing
  entry itself must agree with the in-page mark event, and every fetched
  same-origin overview JavaScript URL must have an observed successful response
  with its actual ``Content-Encoding`` (absent means identity) and
  ``encodedBodySize`` (excluding headers).  Those network bytes are reported
  separately from the build-gzip budget.
* Provenance: image and commit are operator-supplied and labelled as such.  The
  pinned dataset identity is compared with the trusted pin (``1.0.0`` /
  ``f5a381206c37585b1fd2f120d9b188c86360534a`` / CC BY 4.0 /
  ``10.3389/fimmu.2026.1816949``) from ``DATA.md``.  The *tester* container's
  cgroup limits are measured from this process; the *app* bounds are an
  operator declaration and are never presented as measured.  A release run also
  requires UID/GID 65534:65534 and conforming declared app bounds.

Operator invocation (read-only script mount, writable report directory,
writable browser temp, unprivileged UID/GID 65534, app-only private network, no
internet, no package installation, complete pinned data, one client):::

    docker run --rm \\
      --user 65534:65534 \\
      --network app-only \\
      --read-only \\
      --tmpfs /tmp:rw,exec,size=1g \\
      -e TMPDIR=/tmp \\
      --tmpfs /report:rw,size=64m \\
      --memory 2g --cpus 2 \\
      -v "$PWD/scripts/measure_release.py:/measure/measure_release.py:ro" \\
      sf-accept-tester:2 \\
      python /measure/measure_release.py \\
        --base-url http://app:8000 \\
        --output /report/release-evidence.json \\
        --image immunogenicity-explorer:release \\
        --commit "$(git rev-parse HEAD)" \\
        --cold-instance

The measured app runs separately with 512 MB memory and 0.5 CPU and the
complete pinned IDC data; those are declared with ``--memory-mb`` and
``--cpus``.  The tester above deliberately has its own larger limits and a
writable browser temp directory, because Chromium cannot start inside a
completely read-only container without one.

The runner reports the Playwright version it actually imported.  The repository
CI browser matrix uses Playwright 1.58.0 while the acceptance runner bundles
1.48.0; the report records that pin discrepancy instead of claiming equivalence.

Exit codes: ``0`` all gates pass, ``1`` at least one gate fails, ``2`` evidence
is incomplete (including an unavailable browser runner, a partial coverage
sweep or an unestablished provenance).  A green run always means fully
established evidence.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import itertools
import json
import math
import os
import platform
import sys
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit

SCHEMA = "ida-release-measurement/1"
TOOL_VERSION = "2"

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

#: Frozen provenance (DATA.md / spec 004 context; not operator-supplied).
TRUSTED_DATASET_VERSION = "1.0.0"
TRUSTED_SOURCE_COMMIT = "f5a381206c37585b1fd2f120d9b188c86360534a"
TRUSTED_LICENSE = "CC BY 4.0"
TRUSTED_DOI = "10.3389/fimmu.2026.1816949"

SAMPLES = 20
WARMUPS = 1
REQUEST_TIMEOUT_S = 5.0
MAX_SWEEP_QUERIES = 50_000
MARK_TOLERANCE_MS = 2.0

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
OBSERVATION_TEXT_COLUMNS = (
    "trial_id",
    "arm_id",
    "ada_target",
    "inn",
    "source_type",
    "source_identifier",
    "source_href",
    "exposure",
)
OBSERVATION_NULLABLE_TEXT = frozenset({"inn", "source_type", "source_identifier", "source_href"})
OBSERVATION_COLUMNS = (
    "source_index",
    "x",
    "n",
    *OBSERVATION_TEXT_COLUMNS,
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


def canonical_echo(params: Mapping[str, str]) -> dict[str, str]:
    """The canonical ``query`` object: string values, defaults omitted."""
    return {name: str(value) for name, value in params.items() if value}


def observed_encoding(headers: Mapping[str, str]) -> str:
    """Return the actual Content-Encoding; an absent header means identity."""
    value = headers.get("content-encoding") or headers.get("Content-Encoding") or ""
    return value.strip().lower() or "identity"


def _json_bytes(value: object) -> bytes:
    """Compact UTF-8 JSON, matching the shipped serializer for string values."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _sha256(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def _safe_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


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


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse to follow redirects so the origin and URL cannot change silently."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        return None


class UrllibTransport(HttpTransport):
    """Standard-library transport; same-origin only and no redirect following."""

    def __init__(self, base_url: str, *, opener: Any | None = None) -> None:
        parts = urlsplit(base_url)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            raise ValueError(f"base URL must be absolute http(s): {base_url!r}")
        self.origin = f"{parts.scheme}://{parts.netloc}"
        self.prefix = base_url.rstrip("/")
        self.opener = opener or urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirect()
        )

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

    ``requested`` is ``identity`` or ``gzip``.  A wrong or unsupported coding is
    an error; a gzip body is decompressed and any corruption (including a
    ``zlib.error`` from a truncated DEFLATE member) becomes a structured error.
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
        except (OSError, EOFError, zlib.error) as error:
            errors.append(f"decompression:{type(error).__name__}")
            return None, evidence
    evidence["decoded_bytes"] = len(body)
    evidence["decoded_sha256"] = _sha256(body)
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
    query = payload.get("query")
    if not isinstance(query, dict) or not all(
        isinstance(name, str) and isinstance(value, str) for name, value in query.items()
    ):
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
        c1 = panels.get("c1")
        if isinstance(c1, dict):
            cohorts = c1.get("cohorts")
            if _safe_int(cohorts) is None or cohorts < 0:
                errors.append("summary:panels:c1:cohorts")
            if payload.get("state") == "empty" and cohorts not in {0, None}:
                errors.append("summary:state:empty-with-cohorts")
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
    dictionaries = payload.get("dictionaries")
    columns = payload.get("columns")
    if not isinstance(dictionaries, dict):
        errors.append("observations:dictionaries")
        dictionaries = {}
    if not isinstance(columns, dict):
        errors.append("observations:columns")
        columns = {}
    extra_dictionaries = set(dictionaries) - set(OBSERVATION_TEXT_COLUMNS)
    if extra_dictionaries:
        errors.append(f"observations:extra-dictionaries:{','.join(sorted(extra_dictionaries))}")

    for column in OBSERVATION_COLUMNS:
        cells = columns.get(column)
        if not isinstance(cells, list):
            errors.append(f"observations:column:{column}")
            continue
        if rows is not None and len(cells) != rows:
            errors.append(f"observations:length:{column}")

    for column in OBSERVATION_TEXT_COLUMNS:
        errors.extend(_inspect_text_column(column, dictionaries.get(column), columns.get(column)))

    errors.extend(_inspect_bool_column("small", columns.get("small")))
    errors.extend(_inspect_count_column("x", columns.get("x")))
    errors.extend(_inspect_count_column("n", columns.get("n")))
    errors.extend(_inspect_number_column("rate_pct", columns.get("rate_pct")))
    errors.extend(_inspect_number_column("wilson_lo_pct", columns.get("wilson_lo_pct")))
    errors.extend(_inspect_number_column("wilson_hi_pct", columns.get("wilson_hi_pct")))
    errors.extend(
        _inspect_nullable_number_column("source_rate_pct", columns.get("source_rate_pct"))
    )
    errors.extend(_inspect_nullable_number_column("discrepancy_pp", columns.get("discrepancy_pp")))

    source_index = columns.get("source_index")
    if isinstance(source_index, list):
        previous = 0
        seen: set[int] = set()
        for cell in source_index:
            index = _safe_int(cell)
            if index is None or index <= 0:
                errors.append("observations:source_index:invalid")
                break
            if index in seen or index < previous:
                errors.append("observations:source_index:not-ascending-unique")
                break
            seen.add(index)
            previous = index
    x_values = columns.get("x")
    n_values = columns.get("n")
    if isinstance(x_values, list) and isinstance(n_values, list) and len(x_values) == len(n_values):
        for x_cell, n_cell in zip(x_values, n_values, strict=True):
            x, n = _safe_int(x_cell), _safe_int(n_cell)
            if x is not None and n is not None and x > n:
                errors.append("observations:counts:x-greater-than-n")
                break
    return errors


def _inspect_text_column(column: str, dictionary: object, cells: object) -> list[str]:
    errors: list[str] = []
    if not isinstance(dictionary, list):
        errors.append(f"observations:column:{column}")
        return errors
    if not all(isinstance(value, str) for value in dictionary):
        errors.append(f"observations:dictionary-type:{column}")
    if dictionary != sorted(set(dictionary)):
        errors.append(f"observations:dictionary-order:{column}")
    if not isinstance(cells, list):
        errors.append(f"observations:column:{column}")
        return errors
    used: set[int] = set()
    for cell in cells:
        if cell is None:
            if column not in OBSERVATION_NULLABLE_TEXT:
                errors.append(f"observations:null-not-allowed:{column}")
            continue
        index = _safe_int(cell)
        if index is None or index < 0 or index >= len(dictionary):
            errors.append(f"observations:dictionary-index:{column}")
            continue
        used.add(index)
        if column == "exposure" and dictionary[index] not in {"exposed", "naive"}:
            errors.append("observations:exposure-value")
    if used != set(range(len(dictionary))):
        errors.append(f"observations:dictionary-coverage:{column}")
    return errors


def _inspect_bool_column(column: str, cells: object) -> list[str]:
    if not isinstance(cells, list):
        return [f"observations:column:{column}"]
    if not all(isinstance(cell, bool) for cell in cells):
        return [f"observations:boolean:{column}"]
    return []


def _inspect_count_column(column: str, cells: object) -> list[str]:
    if not isinstance(cells, list):
        return [f"observations:column:{column}"]
    for cell in cells:
        value = _safe_int(cell)
        if value is None or value < 0:
            return [f"observations:count:{column}"]
    return []


def _inspect_number_column(column: str, cells: object) -> list[str]:
    if not isinstance(cells, list):
        return [f"observations:column:{column}"]
    if not all(_is_number(cell) for cell in cells):
        return [f"observations:number:{column}"]
    return []


def _inspect_nullable_number_column(column: str, cells: object) -> list[str]:
    if not isinstance(cells, list):
        return [f"observations:column:{column}"]
    if not all(cell is None or _is_number(cell) for cell in cells):
        return [f"observations:number:{column}"]
    return []


def _version_of(payload: object) -> str | None:
    if isinstance(payload, dict):
        value = payload.get("dataset_version")
        return value if isinstance(value, str) and value else None
    return None


# ---------------------------------------------------------------------------
# Representation pair validation
# ---------------------------------------------------------------------------


def _representation_pair_errors(
    identity: Mapping[str, Any],
    gzip_record: Mapping[str, Any],
    expected_version: str | None,
    *,
    inspector: Any,
    decoded_cap: int,
    gzip_cap: int,
) -> list[str]:
    """Validate one identity/gzip pair of the same logical response."""
    errors: list[str] = []
    for record in (identity, gzip_record):
        errors.extend(list(record.get("errors") or []))
    if identity.get("ok") and gzip_record.get("ok"):
        if identity.get("decoded_sha256") != gzip_record.get("decoded_sha256"):
            errors.append("encodings-differ")
        for label, record in (("identity", identity), ("gzip", gzip_record)):
            payload = record.get("payload")
            errors.extend(f"{label}:{error}" for error in inspector(payload))
            version = _version_of(payload)
            if expected_version is not None and version != expected_version:
                errors.append(f"{label}:dataset-version:{version}")
    decoded = identity.get("decoded_bytes")
    if identity.get("ok") and isinstance(decoded, int) and decoded > decoded_cap:
        errors.append(f"decoded-over-cap:{decoded}")
    gzip_bytes = gzip_record.get("body_bytes")
    if (
        gzip_record.get("ok")
        and gzip_record.get("observed_content_encoding") == "gzip"
        and isinstance(gzip_bytes, int)
        and gzip_bytes > gzip_cap
    ):
        errors.append(f"gzip-over-cap:{gzip_bytes}")
    return errors


def summary_pair_errors(
    params: Mapping[str, str],
    identity: Mapping[str, Any],
    gzip_record: Mapping[str, Any],
    expected_version: str | None,
) -> list[str]:
    """Validate a summary pair including the canonical query echo."""
    errors = _representation_pair_errors(
        identity,
        gzip_record,
        expected_version,
        inspector=inspect_summary,
        decoded_cap=SUMMARY_DECODED_CAP,
        gzip_cap=SUMMARY_GZIP_CAP,
    )
    if identity.get("ok") and gzip_record.get("ok"):
        echo = canonical_echo(params)
        for label, record in (("identity", identity), ("gzip", gzip_record)):
            payload = record.get("payload")
            if isinstance(payload, dict) and payload.get("query") != echo:
                errors.append(f"{label}:query-echo-mismatch")
    return errors


def observations_pair_errors(
    identity: Mapping[str, Any],
    gzip_record: Mapping[str, Any],
    expected_version: str | None,
) -> list[str]:
    return _representation_pair_errors(
        identity,
        gzip_record,
        expected_version,
        inspector=inspect_observations,
        decoded_cap=OBSERVATIONS_DECODED_CAP,
        gzip_cap=OBSERVATIONS_GZIP_CAP,
    )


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


def meta_provenance_check(meta: Mapping[str, Any]) -> dict[str, Any]:
    """Validate metadata against the trusted pin and return measured identity."""
    errors: list[str] = []
    payload = meta.get("payload")
    identity: dict[str, Any] = {}
    if not isinstance(payload, dict):
        errors.append("meta:not-an-object")
    else:
        if payload.get("contract_version") != 1:
            errors.append("meta:contract_version")
        expected = {
            "dataset_version": TRUSTED_DATASET_VERSION,
            "source_commit": TRUSTED_SOURCE_COMMIT,
            "license": TRUSTED_LICENSE,
            "doi": TRUSTED_DOI,
        }
        for field_name, trusted in expected.items():
            value = payload.get(field_name)
            if not isinstance(value, str) or not value:
                errors.append(f"meta:{field_name}")
            elif value != trusted:
                errors.append(f"meta:{field_name}:untrusted:{value}")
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
            "trusted_pin": {
                "dataset_version": TRUSTED_DATASET_VERSION,
                "source_commit": TRUSTED_SOURCE_COMMIT,
                "license": TRUSTED_LICENSE,
                "doi": TRUSTED_DOI,
            },
        }
    return {
        "id": "dataset-provenance",
        "status": "fail" if errors else "pass",
        "identity": identity,
        "errors": errors,
    }


def snapshot_transport_check(
    meta: Mapping[str, Any],
    cohorts_identity: Mapping[str, Any],
    cohorts_gzip: Mapping[str, Any],
) -> dict[str, Any]:
    """Report A's own 2 MiB gzip transport gate independently."""
    errors = _representation_pair_errors(
        cohorts_identity,
        cohorts_gzip,
        None,
        inspector=inspect_cohorts,
        decoded_cap=1 << 62,
        gzip_cap=A_SNAPSHOT_GZIP_CAP,
    )
    meta_version = _version_of(meta.get("payload"))
    version = _version_of(cohorts_identity.get("payload"))
    if meta_version is not None and version is not None and meta_version != version:
        errors.append("dataset-version-mismatch")
    if cohorts_gzip.get("observed_content_encoding") != "gzip":
        errors.append("cohorts:not-gzip-200")
    return {
        "id": "a-snapshot-transport",
        "status": "fail" if errors else "pass",
        "gzip_bytes": cohorts_gzip.get("body_bytes"),
        "cap": A_SNAPSHOT_GZIP_CAP,
        "errors": errors,
    }


def inspect_cohorts(payload: object) -> list[str]:
    """Return contract violations for A's complete snapshot object."""
    errors: list[str] = []
    if not isinstance(payload, dict):
        return ["cohorts:not-an-object"]
    if payload.get("contract_version") != 1:
        errors.append("cohorts:contract_version")
    if _version_of(payload) is None:
        errors.append("cohorts:dataset_version")
    total_rows = _safe_int(payload.get("total_rows"))
    if total_rows is None or total_rows < 0:
        errors.append("cohorts:total_rows")
    items = payload.get("items")
    if not isinstance(items, list):
        errors.append("cohorts:items")
        return errors
    if total_rows is not None and total_rows != len(items):
        errors.append(f"cohorts:total_rows-mismatch:{total_rows}!={len(items)}")
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            errors.append(f"cohorts:item:{index}:not-an-object")
            continue
        if _safe_int(item.get("source_index")) is None:
            errors.append(f"cohorts:item:{index}:source_index")
        if not isinstance(item.get("clinical"), dict):
            errors.append(f"cohorts:item:{index}:clinical")
        if item.get("therapeutic") is not None and not isinstance(item.get("therapeutic"), dict):
            errors.append(f"cohorts:item:{index}:therapeutic")
        if not isinstance(item.get("derived"), dict):
            errors.append(f"cohorts:item:{index}:derived")
    return errors


# ---------------------------------------------------------------------------
# API timing series
# ---------------------------------------------------------------------------


def _sample_record(
    result: HttpResult,
    timeout: float,
    *,
    requested_encoding: str,
    warmup: bool = False,
    cold: bool = False,
) -> dict[str, Any]:
    """One timing sample; every failure reason is retained on the record."""
    errors: list[str] = []
    if result.error is not None:
        errors.append(result.error)
    if result.status != 200:
        errors.append(f"http-status:{result.status}")
    observed = observed_encoding(result.headers)
    if observed != requested_encoding:
        errors.append(f"wrong-encoding:{observed}")
    if result.elapsed_ms > timeout * 1000.0:
        errors.append("timeout")
    return {
        "elapsed_ms": round(result.elapsed_ms, 3),
        "status": result.status,
        "bytes": len(result.body),
        "content_encoding": observed,
        "ok": not errors,
        "errors": errors,
        "error": errors[0] if errors else None,
        "warmup": warmup,
        "cold": cold,
    }


def run_series(
    name: str,
    transport: HttpTransport,
    path: str,
    *,
    gate_ms: float,
    samples: int = SAMPLES,
    warmups: int = WARMUPS,
    timeout: float = REQUEST_TIMEOUT_S,
    encoding: str = "gzip",
    gate_note: str = "",
) -> dict[str, Any]:
    """Measure one warm timing series; failures are retained, never dropped."""
    series: dict[str, Any] = {
        "name": name,
        "path": path,
        "encoding": encoding,
        "gate_ms": gate_ms,
        "note": gate_note,
        "cold": {
            "recorded_at": "report.api.cold",
            "copied_into_series": False,
            "note": "the single cold diagnostic is recorded once at report level",
        },
        "warmups": [],
        "samples": [],
        "failures": [],
        "errors": [],
    }
    for _ in range(max(0, warmups)):
        result = transport.get(path, encoding=encoding, timeout=timeout)
        record = _sample_record(result, timeout, requested_encoding=encoding, warmup=True)
        series["warmups"].append(record)
        if not record["ok"]:
            series["errors"].append("warmup-failed")
    for _ in range(max(0, samples)):
        result = transport.get(path, encoding=encoding, timeout=timeout)
        record = _sample_record(result, timeout, requested_encoding=encoding)
        series["samples"].append(record)
        if not record["ok"]:
            series["failures"].append(record)
    durations = [record["elapsed_ms"] for record in series["samples"]]
    if not durations:
        series["p95_ms"] = None
        series["max_ms"] = None
        series["sample_count"] = 0
        series["errors"].append("no-samples")
    else:
        series["p95_ms"] = round(nearest_rank_p95(durations), 3)
        series["max_ms"] = round(max(durations), 3)
        series["sample_count"] = len(durations)
    if samples < SAMPLES:
        series["errors"].append(f"insufficient-samples:{samples}<{SAMPLES}")
    if "warmup-failed" in series["errors"] or any(
        error.startswith("insufficient-samples") for error in series["errors"]
    ):
        series["status"] = "incomplete"
    elif series["failures"] or (series["p95_ms"] is not None and series["p95_ms"] > gate_ms):
        series["status"] = "fail"
    else:
        series["status"] = "pass"
    return series


# ---------------------------------------------------------------------------
# Size checks for mandated queries
# ---------------------------------------------------------------------------


def summary_size_check(
    query_name: str,
    params: Mapping[str, str],
    identity: Mapping[str, Any],
    gzip_record: Mapping[str, Any],
    expected_version: str | None,
) -> dict[str, Any]:
    """Build one per-check status for a summary query in both encodings."""
    errors = summary_pair_errors(params, identity, gzip_record, expected_version)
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
    identity: Mapping[str, Any],
    gzip_record: Mapping[str, Any],
    expected_version: str | None,
) -> dict[str, Any]:
    """Build the per-check status for the complete observation snapshot."""
    errors = observations_pair_errors(identity, gzip_record, expected_version)
    return {
        "id": "observation-size",
        "status": "fail" if errors else "pass",
        "decoded_bytes": identity.get("decoded_bytes"),
        "gzip_bytes": gzip_record.get("body_bytes"),
        "caps": {"decoded": OBSERVATIONS_DECODED_CAP, "gzip": OBSERVATIONS_GZIP_CAP},
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# Query-space coverage: exhaustive measurement, never a heuristic ceiling
# ---------------------------------------------------------------------------


def canonical_options(vocabulary: Mapping[str, Any]) -> dict[str, list[str]]:
    """Return every canonical non-default value per parameter.

    Facets come from the unfiltered snapshot vocabulary; static parameters come
    from the frozen query contract.  Omission is represented separately by the
    domain enumeration (one extra choice per parameter).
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


def iter_canonical_domain(options: Mapping[str, Sequence[str]]) -> Any:
    """Yield every canonical parameter object, omission first, in frozen order."""
    choices = [[None, *options[name]] for name in PARAM_ORDER]
    for combo in itertools.product(*choices):
        yield {
            name: value for name, value in zip(PARAM_ORDER, combo, strict=True) if value is not None
        }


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
        "params": dict(params),
        "path": path,
        "identity": identity,
        "gzip": gzip_record,
    }


def validate_summary_measurement(
    record: dict[str, Any], expected_version: str | None
) -> dict[str, Any]:
    """Attach validated status to one measured summary query."""
    record["errors"] = summary_pair_errors(
        record["params"], record["identity"], record["gzip"], expected_version
    )
    record["ok"] = not record["errors"]
    return record


def coverage_sweep(
    transport: HttpTransport,
    vocabulary: Mapping[str, Any],
    *,
    timeout: float,
    expected_version: str | None,
    max_queries: int = MAX_SWEEP_QUERIES,
) -> dict[str, Any]:
    """Exhaustively measure every canonical query, or return incomplete.

    A partial sweep is never evidence: when the canonical domain is larger than
    ``max_queries`` the result is ``incomplete`` with the exact domain size and
    no maxima are claimed.  Every retained measurement is a fully validated
    identity/gzip pair (200s, coding, echo, dataset identity, payload contract,
    byte equality), and the maxima are computed over that complete measured set.
    """
    try:
        options = canonical_options(vocabulary)
    except ValueError as error:
        return {
            "status": "incomplete",
            "errors": [str(error)],
            "domain": {},
            "coverage": {},
            "maxima": {},
            "measured": [],
        }
    domain_count = canonical_domain_count(options)
    parameters = {
        name: {
            "canonical_values": len(options[name]),
            "omission": True,
            "values": options[name],
        }
        for name in PARAM_ORDER
    }
    if domain_count > max_queries:
        return {
            "status": "incomplete",
            "errors": [
                f"domain-not-exhaustively-measured:{domain_count}>{max_queries}",
                "no validated conservative ceiling is assumed; raise --max-sweep-queries "
                "or return to the owner for a contract decision",
            ],
            "domain": {"parameters": parameters, "canonical_queries": domain_count},
            "coverage": {
                "exhaustive": False,
                "measured_queries": 0,
                "omissions": ["every canonical query (domain exceeds the sweep budget)"],
            },
            "maxima": {},
            "measured": [],
        }

    measured: list[dict[str, Any]] = []
    for params in iter_canonical_domain(options):
        measured.append(
            validate_summary_measurement(
                measure_query(transport, params, timeout=timeout), expected_version
            )
        )
    return summarize_coverage(measured, options, domain_count)


def summarize_coverage(
    measured: Sequence[dict[str, Any]],
    options: Mapping[str, Sequence[str]],
    domain_count: int,
) -> dict[str, Any]:
    """Compute maxima, coverage counters and status from measured records.

    Separated from the sweep loop so the maxima logic is directly testable: it
    always covers the complete measured set it is given (including the
    empty-string default query and no-match records) and never excludes a
    retained measurement from the maxima.
    """
    failures = [record for record in measured if not record["ok"]]
    valid = [record for record in measured if record["ok"]]
    max_identity = (
        max(valid, key=lambda record: record["identity"].get("decoded_bytes") or 0)
        if valid
        else None
    )
    max_gzip = (
        max(valid, key=lambda record: record["gzip"].get("body_bytes") or 0) if valid else None
    )
    per_parameter = {
        name: sum(1 for record in measured if name in record["params"]) for name in PARAM_ORDER
    }
    empty_states = sum(
        1
        for record in measured
        if isinstance(record["identity"].get("payload"), dict)
        and record["identity"]["payload"].get("state") == "empty"
    )
    errors: list[str] = []
    if failures:
        errors.append(f"invalid-canonical-responses:{len(failures)}")
    return {
        "status": "fail" if failures else "pass",
        "errors": errors,
        "domain": {
            "parameters": {
                name: {
                    "canonical_values": len(options[name]),
                    "omission": True,
                    "values": list(options[name]),
                }
                for name in PARAM_ORDER
            },
            "canonical_queries": domain_count,
            "exhaustive": True,
        },
        "coverage": {
            "exhaustive": True,
            "measured_queries": len(measured),
            "identity_measured": len(measured),
            "gzip_measured": len(measured),
            "empty_state_queries": empty_states,
            "per_parameter": per_parameter,
            "omissions": [],
            "method": (
                "every canonical query (each option and omission, including no-match "
                "combinations) measured over HTTP in identity and gzip on this image"
            ),
        },
        "maxima": {
            "identity": (
                {
                    "query": max_identity["query"],
                    "decoded_bytes": max_identity["identity"].get("decoded_bytes"),
                }
                if max_identity
                else None
            ),
            "gzip": (
                {
                    "query": max_gzip["query"],
                    "gzip_bytes": max_gzip["gzip"].get("body_bytes"),
                }
                if max_gzip
                else None
            ),
        },
        "measured": list(measured),
    }


def verify_maximum(
    transport: HttpTransport,
    maximum: Mapping[str, Any],
    encoding: str,
    *,
    timeout: float,
    expected_version: str | None,
) -> dict[str, Any]:
    """Re-fetch one maxima-driving query over HTTP with full validation.

    The recheck is not a byte-count comparison alone: the response must still be
    a valid identity/gzip pair with the matching canonical echo and dataset
    identity, and its measured size must equal the recorded maximum.
    """
    query = maximum.get("query")
    if not query:
        return {
            "encoding": encoding,
            "query": None,
            "status": "incomplete",
            "errors": ["no-recorded-maximum"],
        }
    params = dict(parse_qsl(query, keep_blank_values=True))
    verified = validate_summary_measurement(
        measure_query(transport, params, timeout=timeout), expected_version
    )
    expected_bytes = (
        maximum.get("decoded_bytes") if encoding == "identity" else maximum.get("gzip_bytes")
    )
    actual_bytes = (
        verified["identity"].get("decoded_bytes")
        if encoding == "identity"
        else verified["gzip"].get("body_bytes")
    )
    matches = verified["ok"] and verified["query"] == query and actual_bytes == expected_bytes
    return {
        "encoding": encoding,
        "query": query,
        "status": "pass" if matches else "fail",
        "expected_bytes": expected_bytes,
        "actual_bytes": actual_bytes,
        "verified": verified,
        "errors": verified["errors"],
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

    An invalid timing mark (missing, before the second readiness frame, with no
    matching visible content, or a User Timing entry that disagrees with the
    in-page mark event) fails through one of these clauses.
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
    mark_start = trace.get("mark_start")
    if not _is_number(mark_start) or mark_start <= 0:
        return "missing-mark-start"
    if abs(float(mark_start) - float(mark)) > MARK_TOLERANCE_MS:
        return "mark-start-mismatch"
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


def _overview_js(url: str, origin_prefix: str) -> bool:
    if not url.startswith(origin_prefix + "/"):
        return False
    path = urlsplit(url).path
    return "/assets/overview/" in path and path.endswith(".js")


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
    responses: dict[str, dict[str, Any]] = {}

    def on_response(response: Any) -> None:
        headers = response.headers or {}
        raw = headers.get("content-encoding") or headers.get("Content-Encoding") or ""
        responses[response.url] = {
            "status": response.status,
            "content_encoding": raw.strip().lower() or "identity",
        }

    page = context.new_page()
    page.on("request", lambda request: requests.append(request.url))
    page.on("response", on_response)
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
    trace["mark"] = mark_events[0] if mark_events else None
    trace["observations"] = observation_events
    trace["frames"] = frames
    trace["witness"] = witness
    mark_start = trace.get("markStart")
    trace["mark_start"] = mark_start if _is_number(mark_start) else None

    origin = urlsplit(base_url)
    origin_prefix = f"{origin.scheme}://{origin.netloc}"
    external = [url for url in requests if not url.startswith(origin_prefix + "/")]
    resource_by_url = {
        entry.get("name"): entry
        for entry in trace.get("resources") or []
        if isinstance(entry.get("name"), str)
    }
    js_urls = {url for url in [*requests, *resource_by_url] if _overview_js(url, origin_prefix)}
    assets: list[dict[str, Any]] = []
    unobserved: list[str] = []
    invalid_sizes: list[str] = []
    for url in sorted(js_urls):
        response = responses.get(url)
        if response is None or response["status"] != 200:
            unobserved.append(url)
            continue
        entry = resource_by_url.get(url, {})
        encoded = entry.get("encodedBodySize")
        decoded = entry.get("decodedBodySize")
        if not _safe_int(encoded) or encoded < 0 or not _safe_int(decoded) or decoded < 0:
            invalid_sizes.append(url)
        assets.append(
            {
                "url": url,
                "observed_status": response["status"],
                "content_encoding": response["content_encoding"],
                "encoding_observed": True,
                "encoded_body_bytes": encoded,
                "decoded_body_bytes": decoded,
                "transfer_bytes": entry.get("transferSize"),
            }
        )

    failure = first_view_failure(trace, expected)
    if failure is None and external:
        failure = "cross-origin-request"
    if failure is None and unobserved:
        failure = "unobserved-asset-response"
    if failure is None and not js_urls:
        failure = "missing-asset-evidence"
    if failure is None and invalid_sizes:
        failure = "invalid-encoded-body-size"
    if failure is None and not assets:
        failure = "missing-asset-evidence"

    return {
        "profile": profile,
        "viewport": BROWSER_PROFILES[profile]["viewport"],
        "first_view_ms": (round(float(mark_start), 3) if _is_number(mark_start) else None),
        "mark": trace.get("mark"),
        "mark_start": trace.get("mark_start"),
        "observation_request": observation_events[0] if observation_events else None,
        "failure": failure,
        "ok": failure is None,
        "cross_origin_requests": external,
        "assets": assets,
        "unobserved_assets": unobserved,
        "invalid_asset_sizes": invalid_sizes,
    }


def _failed_sample(profile: str, error: Exception) -> dict[str, Any]:
    return {
        "profile": profile,
        "viewport": BROWSER_PROFILES[profile]["viewport"],
        "first_view_ms": None,
        "mark": None,
        "mark_start": None,
        "observation_request": None,
        "failure": f"browser-error:{type(error).__name__}",
        "ok": False,
        "cross_origin_requests": [],
        "assets": [],
        "unobserved_assets": [],
        "invalid_asset_sizes": [],
        "error": str(error),
    }


def _measure_sample_safe(
    browser: Any, playwright: Any, base_url: str, expected: Mapping[str, Any], profile: str
) -> dict[str, Any]:
    try:
        return measure_browser_sample(browser, playwright, base_url, expected, profile)
    except Exception as error:  # noqa: BLE001 - a per-sample failure is evidence
        return _failed_sample(profile, error)


def run_browser_series(
    base_url: str,
    expected: Mapping[str, Any],
    *,
    samples: int = SAMPLES,
    profiles: Sequence[str] = tuple(BROWSER_PROFILES),
    playwright_module: Any | None = None,
    build_gzip_evidence: str | None = None,
) -> dict[str, Any]:
    """Run 20 measured fresh-context samples per profile plus one warm-up."""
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
            "collected_by_this_tool": False,
            "operator_evidence_path": build_gzip_evidence,
            "substituted_for_network_bytes": False,
            "note": (
                "only actual network Content-Encoding and encodedBodySize per fetched "
                "overview JavaScript URL are measured here; the build-gzip budget is a "
                "separate build artifact and is never substituted for network bytes"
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
                    warmup = _measure_sample_safe(browser, playwright, base_url, expected, profile)
                    measured = [
                        _measure_sample_safe(browser, playwright, base_url, expected, profile)
                        for _ in range(samples)
                    ]
                    failures = [item for item in measured if not item["ok"]]
                    durations = [
                        item["first_view_ms"]
                        for item in measured
                        if _is_number(item["first_view_ms"])
                    ]
                    p95 = nearest_rank_p95(durations) if durations else None
                    profile_errors: list[str] = []
                    if len(measured) < SAMPLES:
                        profile_errors.append(
                            f"insufficient-browser-samples:{len(measured)}<{SAMPLES}"
                        )
                    if failures:
                        profile_errors.append(f"failed-browser-samples:{len(failures)}")
                    if len(measured) < SAMPLES or p95 is None:
                        status = "incomplete"
                    elif profile_errors or p95 > FIRST_VIEW_GATE_MS:
                        status = "fail"
                    else:
                        status = "pass"
                    result["profiles"][profile] = {
                        "profile": profile,
                        "viewport": BROWSER_PROFILES[profile]["viewport"],
                        "browser_warmup": {
                            **warmup,
                            "counted": False,
                            "note": (
                                "additional fresh-context navigation for browser warm-up "
                                "diagnosis; the server is already warm and this is not "
                                "cold-server evidence"
                            ),
                        },
                        "samples": measured,
                        "sample_count": len(measured),
                        "fresh_contexts": len(measured) + 1,
                        "failures": failures,
                        "errors": profile_errors,
                        "p95_ms": round(p95, 3) if p95 is not None else None,
                        "max_ms": round(max(durations), 3) if durations else None,
                        "status": status,
                    }
            finally:
                browser.close()
    except Exception as error:  # noqa: BLE001 - recorded as an evidence blocker
        result["errors"].append(f"browser-run:{type(error).__name__}")
        return result
    if samples < SAMPLES:
        result["status"] = "incomplete"
    elif any(profile["status"] == "fail" for profile in result["profiles"].values()):
        result["status"] = "fail"
    elif any(profile["status"] != "pass" for profile in result["profiles"].values()):
        result["status"] = "incomplete"
    else:
        result["status"] = "pass"
    return result


# ---------------------------------------------------------------------------
# Provenance and runtime evidence
# ---------------------------------------------------------------------------


def detect_self_bounds() -> dict[str, Any]:
    """Read this (tester) process's cgroup limits; otherwise return unavailable."""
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
    app_memory_mb: float, app_cpus: float, tester_memory_mb: float, tester_cpus: float
) -> dict[str, Any]:
    """Report app declarations separately from measured tester cgroup bounds."""
    observed = detect_self_bounds()
    return {
        "app": {
            "declared_memory_mb": app_memory_mb,
            "declared_cpus": app_cpus,
            "source": "operator-supplied declaration (not measurable from the tester)",
            "verified_in_process": False,
            "conforms": app_memory_mb == 512.0 and app_cpus == 0.5,
        },
        "tester": {
            "declared_memory_mb": tester_memory_mb,
            "declared_cpus": tester_cpus,
            "observed_memory_mb": observed["memory_mb"],
            "observed_cpus": observed["cpus"],
            "source": "measured from this process's cgroup",
            "note": "tester limits are not the app's limits",
        },
    }


def runtime_evidence(args: argparse.Namespace) -> dict[str, Any]:
    """Document the operator invocation, app vs tester limits and smoke state."""
    smoke = (
        run_container_smoke(args)
        if args.runtime_smoke_image
        else {
            "requested": False,
            "status": "not-requested",
            "blocker": None,
        }
    )
    uid_gid = [os.getuid(), os.getgid()]
    return {
        "smoke": smoke,
        "app_bounds": {
            "declared": {"memory_mb": args.memory_mb, "cpus": args.cpus},
            "source": "operator-supplied declaration",
            "verified_in_process": False,
        },
        "tester_bounds": {
            "declared": {
                "memory_mb": args.tester_memory_mb,
                "cpus": args.tester_cpus,
            },
            "observed": detect_self_bounds(),
            "source": "measured from this process's cgroup",
            "note": "tester limits are not the app's limits",
        },
        "observed_uid_gid": uid_gid,
        "expected_uid_gid": [65534, 65534],
        "uid_gid_conforms": uid_gid == [65534, 65534],
        "invocation": {
            "user": "65534:65534",
            "network": "app-only private network, no internet",
            "script_mount": "read-only",
            "output": "writable report directory (tmpfs or mounted volume)",
            "browser_temp": "writable tmpfs /tmp mounted exec, TMPDIR=/tmp",
            "tester_limits": "declared separately from the app's 512 MB / 0.5 CPU",
            "data": "complete pinned IDC V1 1.0.0 data",
            "clients": 1,
            "image": "sf-accept-tester:2",
        },
        "playwright_bundle": EXPECTED_PLAYWRIGHT,
        "ci_playwright": CI_PLAYWRIGHT,
        "pin_discrepancy_note": (
            "The acceptance runner bundles Playwright 1.48.0 while CI/installed-image "
            "browser jobs use 1.58.0. The report logs the actual runner version and "
            "flags the discrepancy; compatibility is not claimed from CI alone."
        ),
    }


def run_container_smoke(args: argparse.Namespace) -> dict[str, Any]:
    """Attempt a real browser-launch/report-write smoke in the target runtime."""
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
        "--tmpfs",
        "/tmp:rw,exec,size=1g",
        "-e",
        "TMPDIR=/tmp",
        "--memory",
        f"{args.tester_memory_mb:g}m",
        "--cpus",
        f"{args.tester_cpus:g}",
        "-v",
        f"{script}:/measure/measure_release.py:ro",
        args.runtime_smoke_image,
        "python",
        "/measure/measure_release.py",
        "--smoke",
        "--output",
        "/tmp/smoke.json",
    ]
    smoke: dict[str, Any] = {"requested": True, "command": command, "blocker": None}
    try:
        completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
            command,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        smoke["status"] = "pass" if completed.returncode == 0 else "fail"
        smoke["returncode"] = completed.returncode
        if completed.returncode != 0:
            smoke["blocker"] = (completed.stderr or completed.stdout)[-500:]
    except Exception as error:  # noqa: BLE001 - recorded as the exact blocker
        smoke["status"] = "incomplete"
        smoke["blocker"] = f"{type(error).__name__}: {error}"
    return smoke


def runtime_conformance(runtime: Mapping[str, Any]) -> list[str]:
    """Return release-blocking runtime provenance violations."""
    errors: list[str] = []
    app = runtime.get("app_bounds", {})
    if app.get("declared", {}).get("memory_mb") != 512.0:
        errors.append(f"app-memory-declaration:{app.get('declared', {}).get('memory_mb')}")
    if app.get("declared", {}).get("cpus") != 0.5:
        errors.append(f"app-cpu-declaration:{app.get('declared', {}).get('cpus')}")
    if not runtime.get("uid_gid_conforms"):
        errors.append(f"runtime-uid-gid:{runtime.get('observed_uid_gid')}")
    smoke = runtime.get("smoke", {})
    if smoke.get("requested") and smoke.get("status") != "pass":
        errors.append(f"container-smoke:{smoke.get('status')}")
    return errors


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
    expected_version: str | None,
) -> tuple[dict[str, str], dict[str, Any]] | None:
    """Pick a valid nonempty filtered view narrower than the default, or None."""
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
        record = validate_summary_measurement(
            measure_query(transport, {name: value}, timeout=timeout), expected_version
        )
        if not record["ok"]:
            continue
        payload = record["identity"].get("payload")
        if not isinstance(payload, Mapping) or payload.get("state") != "ready":
            continue
        panels = payload.get("panels")
        c1 = panels.get("c1") if isinstance(panels, Mapping) else None
        cohorts = c1.get("cohorts") if isinstance(c1, Mapping) else None
        if default_cohorts is None or cohorts != default_cohorts:
            return {name: value}, record
    return None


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
        },
        "checks": [],
        "api": {},
        "sizes": {},
        "coverage": {},
        "browser": {},
    }
    timeout = args.timeout
    report["runtime"] = runtime_evidence(args)
    report["inputs"]["host_bounds"] = host_bounds_evidence(
        args.memory_mb, args.cpus, args.tester_memory_mb, args.tester_cpus
    )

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
    if args.cold_instance:
        cold_result = transport.get("/api/v2/meta", encoding="gzip", timeout=timeout)
        cold_observation = _sample_record(
            cold_result, timeout, requested_encoding="gzip", cold=True
        )
        report["api"]["cold"] = {
            "available": True,
            "path": "/api/v2/meta",
            "observation": cold_observation,
            "reason": "first request against the operator-declared fresh instance",
        }
        report["checks"].append(
            _check(
                "cold-observation",
                "pass" if cold_observation["ok"] else "incomplete",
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
                "pass",
                available=False,
                detail=report["api"]["cold"]["reason"],
            )
        )

    # Metadata first: it carries the measured dataset identity used everywhere.
    meta_identity = fetch_json(transport, "/api/v2/meta", encoding="identity", timeout=timeout)
    meta_check = meta_provenance_check(meta_identity)
    report["checks"].append(meta_check)
    meta_version = meta_check["identity"].get("dataset_version")
    report["inputs"]["dataset"] = dict(meta_check["identity"])

    # Timing series: one client at a time, warm cache once per series.
    series = [
        run_series(
            "api-meta",
            transport,
            "/api/v2/meta",
            gate_ms=META_GATE_MS,
            samples=args.samples,
            timeout=timeout,
        ),
        run_series(
            "api-cohorts",
            transport,
            "/api/v2/cohorts",
            gate_ms=SNAPSHOT_GATE_MS,
            samples=args.samples,
            timeout=timeout,
        ),
        run_series(
            "overview-default",
            transport,
            "/overview/data",
            gate_ms=OVERVIEW_GATE_MS,
            samples=args.samples,
            timeout=timeout,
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
                warmup_ok=all(warmup["ok"] for warmup in item["warmups"]),
                cold=item["cold"],
                errors=item["errors"],
            )
        )

    # Default summary drives the representative query and the browser expectation.
    default_identity = fetch_json(transport, "/overview/data", encoding="identity", timeout=timeout)
    default_gzip = fetch_json(transport, "/overview/data", encoding="gzip", timeout=timeout)
    default_errors = summary_pair_errors({}, default_identity, default_gzip, meta_version)
    default_payload = default_identity.get("payload")
    report["checks"].append(
        _check("default-summary", "fail" if default_errors else "pass", errors=default_errors)
    )
    if not isinstance(default_payload, Mapping):
        report["checks"].append(
            _check("representative-query", "incomplete", detail="default summary unavailable")
        )
        report["status"] = _overall(report["checks"])
        return report
    vocabulary = default_payload.get("vocabulary")
    if not isinstance(vocabulary, Mapping):
        vocabulary = {}
    representative = _representative_query(
        transport, vocabulary, default_payload, timeout=timeout, expected_version=meta_version
    )
    if representative is None:
        report["checks"].append(
            _check(
                "representative-query",
                "incomplete",
                detail=(
                    "no valid narrower ready filtered view was found in the snapshot "
                    "vocabulary; no unfiltered fallback is substituted"
                ),
            )
        )
    else:
        representative_params, representative_record = representative
        representative_path = query_path("/overview/data", representative_params)
        representative_series = run_series(
            "overview-representative",
            transport,
            representative_path,
            gate_ms=OVERVIEW_GATE_MS,
            samples=args.samples,
            timeout=timeout,
            gate_note=f"representative filtered query: {canonical_query(representative_params)}",
        )
        series.append(representative_series)
        report["api"]["representative_query"] = canonical_query(representative_params)
        report["checks"].append(
            _check(
                "timing:overview-representative",
                representative_series["status"],
                p95_ms=representative_series["p95_ms"],
                gate_ms=representative_series["gate_ms"],
                query=canonical_query(representative_params),
                sample_count=representative_series["sample_count"],
                failures=len(representative_series["failures"]),
                warmup_ok=all(warmup["ok"] for warmup in representative_series["warmups"]),
                errors=representative_series["errors"],
            )
        )
        report["checks"].append(
            summary_size_check(
                "representative",
                representative_params,
                representative_record["identity"],
                representative_record["gzip"],
                meta_version,
            )
        )

    # Complete canonical query coverage.
    coverage = coverage_sweep(
        transport,
        vocabulary,
        timeout=timeout,
        expected_version=meta_version,
        max_queries=args.max_sweep_queries,
    )
    report["coverage"] = coverage
    report["checks"].append(
        _check(
            "query-coverage-and-bounds",
            coverage["status"],
            errors=coverage["errors"],
            domain=coverage.get("domain", {}).get("canonical_queries"),
            exhaustive=coverage.get("coverage", {}).get("exhaustive"),
            maxima=coverage.get("maxima", {}),
        )
    )

    # Mandated sample queries reuse the complete sweep where possible.
    by_query = {record["query"]: record for record in coverage.get("measured", [])}
    mandated_records: list[dict[str, Any]] = []
    for name, params in MANDATED_QUERIES:
        record = by_query.get(canonical_query(params))
        if record is None:
            record = validate_summary_measurement(
                measure_query(transport, params, timeout=timeout), meta_version
            )
        mandated_records.append({"name": name, **record})
    report["coverage"]["mandated"] = mandated_records
    for entry in mandated_records:
        params = {key: value for key, value in entry["params"].items() if value}
        report["checks"].append(
            summary_size_check(
                entry["name"], params, entry["identity"], entry["gzip"], meta_version
            )
        )

    # Verify both maxima-driving measured queries over HTTP with full validation.
    verified_maxima: list[dict[str, Any]] = []
    for encoding in ("identity", "gzip"):
        maximum = coverage.get("maxima", {}).get(encoding)
        if not isinstance(maximum, Mapping):
            report["checks"].append(
                _check(
                    f"maxima-verified:{encoding}",
                    "incomplete",
                    detail="no complete measured maximum is available",
                )
            )
            continue
        verified = verify_maximum(
            transport,
            maximum,
            encoding,
            timeout=timeout,
            expected_version=meta_version,
        )
        verified_maxima.append(verified)
        report["checks"].append(
            _check(
                f"maxima-verified:{encoding}",
                verified["status"],
                query=verified["query"],
                expected_bytes=verified.get("expected_bytes"),
                actual_bytes=verified.get("actual_bytes"),
                errors=verified.get("errors", []),
            )
        )
    report["coverage"]["verified_maxima"] = verified_maxima

    # Full observation snapshot over both encodings.
    observations_path = "/overview/observations?dataset_version=" + quote(
        meta_version or "", safe=""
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
        observations_size_check(observations_identity, observations_gzip, meta_version)
    )

    # A's own snapshot transport gate, reported independently.
    cohorts_identity = fetch_json(
        transport, "/api/v2/cohorts", encoding="identity", timeout=timeout
    )
    cohorts_gzip = fetch_json(transport, "/api/v2/cohorts", encoding="gzip", timeout=timeout)
    report["sizes"]["cohorts"] = {"identity": cohorts_identity, "gzip": cohorts_gzip}
    report["checks"].append(snapshot_transport_check(meta_identity, cohorts_identity, cohorts_gzip))

    # Stable dataset version across every observed stage.
    versions = {
        "meta": meta_version,
        "cohorts": _version_of(cohorts_identity.get("payload")),
        "summary": _version_of(default_payload),
        "observations": _version_of(observations_identity.get("payload")),
    }
    stable = all(versions.values()) and len(set(versions.values())) == 1
    report["checks"].append(
        _check("stable-dataset-version", "pass" if stable else "fail", versions=versions)
    )

    # Runtime provenance (tester vs app, UID/GID, optional container smoke).
    runtime_errors = runtime_conformance(report["runtime"])
    report["checks"].append(
        _check(
            "runtime-provenance",
            "fail" if runtime_errors else "pass",
            errors=runtime_errors,
            app_bounds=report["runtime"]["app_bounds"],
            tester_bounds=report["runtime"]["tester_bounds"],
            observed_uid_gid=report["runtime"]["observed_uid_gid"],
        )
    )

    # Browser evidence.  It is mandatory for a release run; a missing runner is
    # incomplete, never a silent pass.
    try:
        expected = expected_first_view(default_payload)
    except ValueError as error:
        report["checks"].append(_check("browser-first-view", "incomplete", errors=[str(error)]))
        report["status"] = _overall(report["checks"])
        return report
    browser = run_browser_series(
        args.base_url,
        expected,
        samples=args.samples,
        playwright_module=playwright_module,
        build_gzip_evidence=args.build_gzip_evidence,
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
                errors=evidence.get("errors", []),
            )
        )
    smoke = report["runtime"]["smoke"]
    if smoke.get("requested"):
        report["checks"].append(
            _check("container-smoke", smoke.get("status"), blocker=smoke.get("blocker"))
        )

    report["status"] = _overall(report["checks"])
    return report


def _overall(checks: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    statuses = {check["status"] for check in checks}
    if "fail" in statuses:
        status, code = "fail", 1
    elif statuses - {"pass"}:
        status, code = "incomplete", 2
    else:
        status, code = "pass", 0
    return {
        "status": status,
        "exit_code": code,
        "checks": len(checks),
        "failed_checks": [check["id"] for check in checks if check["status"] == "fail"],
        "incomplete_checks": [
            check["id"] for check in checks if check["status"] not in {"pass", "fail"}
        ],
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

INVOCATION_EXAMPLE = (
    "docker run --rm --user 65534:65534 --network app-only --read-only \\\n"
    "  --tmpfs /tmp:rw,exec,size=1g -e TMPDIR=/tmp \\\n"
    "  --tmpfs /report:rw,size=64m --memory 2g --cpus 2 \\\n"
    '  -v "$PWD/scripts/measure_release.py:/measure/measure_release.py:ro" \\\n'
    "  sf-accept-tester:2 python /measure/measure_release.py \\\n"
    "    --base-url http://app:8000 --output /report/release-evidence.json \\\n"
    "    --image immunogenicity-explorer:release \\\n"
    "    --commit 0123456789abcdef0123456789abcdef01234567 --cold-instance"
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="measure_release.py",
        description=(
            "Measure Spec 004 revision 4 release evidence against a running "
            "installed image and write one structured JSON report."
        ),
        epilog=(
            "The measured app runs separately with 512 MB memory, 0.5 CPU, the complete "
            "pinned IDC data and one client; declare those with --memory-mb and --cpus.  "
            "The tester below has its own larger limits and a writable browser temp:\n\n"
            f"{INVOCATION_EXAMPLE}\n\n"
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
        "--memory-mb",
        type=float,
        default=512.0,
        help="declared app memory bound in MB (default: 512)",
    )
    parser.add_argument(
        "--cpus", type=float, default=0.5, help="declared app CPU bound (default: 0.5)"
    )
    parser.add_argument(
        "--tester-memory-mb",
        type=float,
        default=2048.0,
        help="declared bound of the tester container, not the app (default: 2048)",
    )
    parser.add_argument(
        "--tester-cpus",
        type=float,
        default=2.0,
        help="declared CPU bound of the tester container, not the app (default: 2)",
    )
    parser.add_argument(
        "--samples",
        type=int,
        default=SAMPLES,
        help=f"measured samples per series/profile; release requires {SAMPLES}",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=REQUEST_TIMEOUT_S,
        help="per-request deadline in seconds (default: 5)",
    )
    parser.add_argument(
        "--max-sweep-queries",
        type=int,
        default=MAX_SWEEP_QUERIES,
        help=(
            "maximum canonical queries to measure exhaustively; a larger domain makes "
            f"coverage incomplete (default: {MAX_SWEEP_QUERIES})"
        ),
    )
    parser.add_argument(
        "--build-gzip-evidence",
        default=None,
        help="optional operator-supplied path to the separate build-gzip evidence",
    )
    parser.add_argument(
        "--runtime-smoke-image",
        default=None,
        help="optional image for an unprivileged browser-launch/report-write smoke; "
        "unavailable Docker is recorded as the exact blocker",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        help=argparse.SUPPRESS,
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


def _run_smoke(args: argparse.Namespace) -> int:
    """Inside the target runtime: launch Chromium and write a report file."""
    output = Path(args.output)
    try:
        from playwright import sync_api

        with sync_api.sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                version = browser.version
            finally:
                browser.close()
        payload = {"smoke": "pass", "chromium": version, "uid_gid": [os.getuid(), os.getgid()]}
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(payload) + "\n", encoding="utf-8")
        print(json.dumps(payload, sort_keys=True))
        return 0
    except Exception as error:  # noqa: BLE001 - reported by the caller
        print(f"smoke failed: {type(error).__name__}: {error}", file=sys.stderr)
        return 2


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.smoke:
        return _run_smoke(args)
    if args.samples <= 0:
        parser.error("--samples must be positive")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    if args.max_sweep_queries <= 0:
        parser.error("--max-sweep-queries must be positive")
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
