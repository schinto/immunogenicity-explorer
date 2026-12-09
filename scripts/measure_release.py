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
* Sampled size gate (owner decision for this release decision, not exhaustive
  proof): the four frozen sample queries, every single-option value and its
  omission, all canonical ``baseline`` x ``scale`` combinations, 2,000 random
  valid canonical queries from a fixed recorded seed, and the full versioned
  observation snapshot are measured over HTTP in identity and gzip on this
  image.  The report records the reproducible selection, coverage classes with
  their unique cases and overlaps, the exact maxima and their queries per
  endpoint and encoding, the frozen cap, the owner threshold (80% of the frozen
  cap, floored, never rounded upward) and the headroom.  A maximum above the
  owner threshold is not releasable and returns to the owner.  The report says
  explicitly that PASS is a pass of this sampled size gate and that the frozen
  all-query bound was **not** established; it never asserts full Spec 004 size
  compliance.  No exhaustive sweep and no heuristic ceiling is produced.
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

Operator invocation (read-only script mount, persistent writable report
directory, writable browser temp, unprivileged UID/GID 65534, app-only private
network, no internet, no package installation, complete pinned data, one
client):::

    mkdir -p release-evidence
    chown 65534:65534 release-evidence  # writable by the tester UID/GID
    docker run --rm \\
      --user 65534:65534 \\
      --network app-only \\
      --read-only \\
      --tmpfs /tmp:rw,exec,size=1g \\
      -e TMPDIR=/tmp \\
      -v "$PWD/release-evidence:/report:rw" \\
      --memory 2g --cpus 2 \\
      -v "$PWD/scripts/measure_release.py:/measure/measure_release.py:ro" \\
      sf-accept-tester:2 \\
      python /measure/measure_release.py \\
        --base-url http://app:8000 \\
        --output /report/release-evidence.json \\
        --image immunogenicity-explorer:release \\
        --commit 0123456789abcdef0123456789abcdef01234567 \\
        --cold-instance

``/report`` is a persistent bind mount, never container tmpfs and never removed
with the container, so the JSON report survives the run for the owner.  The
script mount stays read-only and the network stays app-only.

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
import random
import re
import sys
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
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
MARK_TOLERANCE_MS = 2.0

#: Owner decision for this release decision (PR #51, review run 170): a sampled
#: size gate, not exhaustive proof.  The seed and count are recorded verbatim in
#: the report so the selection is reproducible.  There is deliberately no
#: exhaustive sweep and no heuristic ceiling.
SAMPLE_SEED = 0x5EED_004
RANDOM_SAMPLES = 2000
#: ``<= 80% of the frozen cap`` floored, never rounded upward.
OWNER_THRESHOLD_RATIO = 0.8
OWNER_OVERVIEW_DECODED_THRESHOLD = int(SUMMARY_DECODED_CAP * OWNER_THRESHOLD_RATIO)
OWNER_OVERVIEW_GZIP_THRESHOLD = int(SUMMARY_GZIP_CAP * OWNER_THRESHOLD_RATIO)
OWNER_OBSERVATIONS_DECODED_THRESHOLD = int(OBSERVATIONS_DECODED_CAP * OWNER_THRESHOLD_RATIO)
OWNER_OBSERVATIONS_GZIP_THRESHOLD = int(OBSERVATIONS_GZIP_CAP * OWNER_THRESHOLD_RATIO)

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
GAP_FIELDS = (
    "assay_description",
    "assay_sensitivity",
    "nab",
    "titers",
    "pk_impact",
    "efficacy_impact",
    "hypersensitivity",
)
GAP_STATES: dict[str, tuple[str, ...]] = {
    "assay_description": ("reported", "not_tested", "not_reported"),
    "assay_sensitivity": ("reported", "not_tested", "not_reported"),
    "nab": ("reported", "zero_positive", "not_tested", "not_reported"),
    "titers": ("reported", "not_tested", "not_reported"),
    "pk_impact": (
        "documented",
        "investigated_without_effect",
        "inconclusive",
        "not_reported",
    ),
    "efficacy_impact": (
        "documented",
        "investigated_without_effect",
        "inconclusive",
        "not_reported",
    ),
    "hypersensitivity": ("reported", "not_tested", "not_reported"),
}
DIAGNOSTIC_KEYS = (
    "missing_ada_n",
    "excluded_exposure",
    "null_cohort_key",
    "discrepancy_over_0_5_through_2_pp",
    "discrepancy_over_2_pp",
)


# ---------------------------------------------------------------------------
# Small shared helpers
# ---------------------------------------------------------------------------


def utc_now() -> datetime:
    """Return the current UTC-aware timestamp.

    ``timezone.utc`` rather than the 3.11-only ``UTC`` alias keeps the
    standalone tool importable on the Python 3.10 tester image.
    """
    return datetime.now(timezone.utc)  # noqa: UP017 - the UTC alias needs Python 3.11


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


def _inspect_share(value: object) -> list[str]:
    errors: list[str] = []
    if not isinstance(value, dict):
        return ["share:not-an-object"]
    available = _safe_int(value.get("available"))
    eligible = _safe_int(value.get("eligible"))
    if available is None or available < 0:
        errors.append("share:available")
    if eligible is None or eligible < 0:
        errors.append("share:eligible")
    if available is not None and eligible is not None and available > eligible:
        errors.append("share:available-greater-than-eligible")
    percent = value.get("percent")
    if percent is not None and not _is_number(percent):
        errors.append("share:percent")
    return errors


def _inspect_c6(value: object) -> list[str]:
    """Validate the complete C6 diagnostics contract, including empty states."""
    errors: list[str] = []
    if not isinstance(value, dict):
        return ["c6:not-an-object"]
    completeness = value.get("completeness")
    if not isinstance(completeness, list):
        errors.append("c6:completeness")
    else:
        keys = [entry.get("key") for entry in completeness if isinstance(entry, dict)]
        if len(completeness) != len(GAP_FIELDS) or keys != list(GAP_FIELDS):
            errors.append("c6:completeness-keys")
        for position, entry in enumerate(completeness):
            if not isinstance(entry, dict):
                errors.append(f"c6:completeness:{position}:not-an-object")
                continue
            field = entry.get("key")
            if field not in GAP_STATES:
                errors.append(f"c6:completeness:{position}:key")
                continue
            errors.extend(f"c6:{field}:{error}" for error in _inspect_share(entry.get("share")))
            states = entry.get("states")
            expected_states = GAP_STATES[field]
            if not isinstance(states, list):
                errors.append(f"c6:{field}:states")
                continue
            state_keys = [state.get("key") for state in states if isinstance(state, dict)]
            if len(states) != len(expected_states) or state_keys != list(expected_states):
                errors.append(f"c6:{field}:state-keys")
            for state in states:
                if not isinstance(state, dict):
                    errors.append(f"c6:{field}:state-not-an-object")
                    continue
                cohorts = _safe_int(state.get("cohorts"))
                if cohorts is None or cohorts < 0:
                    errors.append(f"c6:{field}:state-cohorts")
    source_rows = value.get("source_rows")
    if not isinstance(source_rows, dict):
        errors.append("c6:source_rows")
    else:
        for key in DIAGNOSTIC_KEYS:
            count = _safe_int(source_rows.get(key))
            if count is None or count < 0:
                errors.append(f"c6:source_rows:{key}")
    return errors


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
        errors.extend(f"summary:panels:{error}" for error in _inspect_c6(panels.get("c6")))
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
        # Malformed dictionaries are reported structurally and never sorted:
        # sorting mixed or unhashable JSON entries would raise instead.
        errors.append(f"observations:dictionary-type:{column}")
        return errors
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
        clinical = item.get("clinical")
        if not isinstance(clinical, dict):
            errors.append(f"cohorts:item:{index}:clinical")
        if item.get("therapeutic") is not None and not isinstance(item.get("therapeutic"), dict):
            errors.append(f"cohorts:item:{index}:therapeutic")
        derived = item.get("derived")
        if not isinstance(derived, dict):
            errors.append(f"cohorts:item:{index}:derived")
            continue
        for key in ("selected_timepoint", "exposure", "ada_x", "ada_n", "cohort_key"):
            if key not in derived:
                errors.append(f"cohorts:item:{index}:derived:{key}")
        if not isinstance(derived.get("selected_timepoint"), bool):
            errors.append(f"cohorts:item:{index}:derived:selected_timepoint")
        if derived.get("exposure") not in {"exposed", "naive", "excluded"}:
            errors.append(f"cohorts:item:{index}:derived:exposure")
        # A retains diagnostic not-selected rows with a null cohort key; a
        # selected row must still carry a list key (checked by reconciliation).
        if derived.get("cohort_key") is not None and not isinstance(
            derived.get("cohort_key"), list
        ):
            errors.append(f"cohorts:item:{index}:derived:cohort_key")
        for key in ("ada_x", "ada_n"):
            if derived.get(key) is not None and _safe_int(derived.get(key)) is None:
                errors.append(f"cohorts:item:{index}:derived:{key}")
    return errors


# ---------------------------------------------------------------------------
# Complete A / detail reconciliation
# ---------------------------------------------------------------------------

_NCT = re.compile(r"NCT[0-9]{8}")
_EUDRACT = re.compile(r"[0-9]{4}-[0-9]{6}-[0-9]{2}")
_DOI = re.compile(r"10\.[0-9]{4,9}/[-A-Za-z0-9._;()/+:]+")
_NCT_SOURCE = "Clinicaltrials.gov"
_EUDRACT_SOURCE = "EU Clinical Trials Register"
_DOI_SOURCE = "Journal Article"


def _linkable_doi(identifier: str) -> bool:
    if not _DOI.fullmatch(identifier):
        return False
    return all(segment not in {"", ".", ".."} for segment in identifier.split("/"))


def _projected_source(clinical: Mapping[str, Any]) -> tuple[str | None, str | None, str | None]:
    """Mirror the shipped source projection for reconciliation only."""
    raw_type = clinical.get("Trial External Source")
    raw_identifier = clinical.get("External Source Identifier")
    source_type = raw_type if isinstance(raw_type, str) and raw_type.strip() else None
    identifier = (
        raw_identifier if isinstance(raw_identifier, str) and raw_identifier.strip() else None
    )
    href = None
    if source_type is not None and identifier is not None:
        if source_type == _NCT_SOURCE and _NCT.fullmatch(identifier):
            href = f"https://clinicaltrials.gov/study/{identifier}"
        elif source_type == _EUDRACT_SOURCE and _EUDRACT.fullmatch(identifier):
            href = "https://www.clinicaltrialsregister.eu/ctr-search/search?query=" + quote(
                identifier, safe=""
            )
        elif source_type == _DOI_SOURCE and _linkable_doi(identifier):
            href = "https://doi.org/" + "/".join(
                quote(segment, safe="") for segment in identifier.split("/")
            )
    return source_type, identifier, href


def _close_number(value: object, expected: object, *, tolerance: float = 1e-9) -> bool:
    if value is None and expected is None:
        return True
    if not _is_number(value) or not _is_number(expected):
        return False
    scale = max(1.0, abs(float(expected)))
    return abs(float(value) - float(expected)) <= tolerance * scale


def _text_at(observations: Mapping[str, Any], column: str, row: int) -> object:
    """Resolve one dictionary-indexed text cell to its text value.

    A JSON null cell is a legal null for a nullable text column and resolves to
    ``None``.  A missing column, an invalid index or a non-string dictionary
    entry resolves to the ``MISSING`` sentinel, never to an unhashable value.
    """
    dictionaries = observations.get("dictionaries")
    columns = observations.get("columns")
    if not isinstance(dictionaries, Mapping) or not isinstance(columns, Mapping):
        return MISSING
    dictionary = dictionaries.get(column)
    cells = columns.get(column)
    if not isinstance(dictionary, list) or not isinstance(cells, list) or row >= len(cells):
        return MISSING
    cell = cells[row]
    if cell is None:
        return None
    index = _safe_int(cell)
    if index is None or index < 0 or index >= len(dictionary):
        return MISSING
    value = dictionary[index]
    return value if isinstance(value, str) else MISSING


def _referenced_text_errors(observations: Mapping[str, Any]) -> list[str]:
    """Validate every referenced text dictionary before any hashing/aggregation."""
    errors: list[str] = []
    dictionaries = observations.get("dictionaries")
    columns = observations.get("columns")
    if not isinstance(dictionaries, Mapping) or not isinstance(columns, Mapping):
        return ["reconcile:detail-dictionaries"]
    for column in OBSERVATION_TEXT_COLUMNS:
        dictionary = dictionaries.get(column)
        cells = columns.get(column)
        if not isinstance(dictionary, list):
            errors.append(f"reconcile:detail-dictionary:{column}")
            continue
        if not all(isinstance(value, str) for value in dictionary):
            errors.append(f"reconcile:detail-dictionary-type:{column}")
            continue
        if not isinstance(cells, list):
            errors.append(f"reconcile:detail-cells:{column}")
            continue
        for cell in cells:
            if cell is None:
                continue
            index = _safe_int(cell)
            if index is None or index < 0 or index >= len(dictionary):
                errors.append(f"reconcile:detail-dictionary-index:{column}")
                break
    return errors


def _cell_at(observations: Mapping[str, Any], column: str, row: int) -> object:
    columns = observations.get("columns")
    if not isinstance(columns, Mapping):
        return MISSING
    cells = columns.get(column)
    if not isinstance(cells, list) or row >= len(cells):
        return MISSING
    return cells[row]


def reconcile_detail_snapshot(
    meta_payload: object,
    cohorts_payload: object,
    observations_payload: object,
) -> list[str]:
    """Reconcile complete A metadata, A rows and the detail snapshot membership.

    Everything is derived from the measured payloads: A's ``total_rows`` must be
    A's metadata ``counts.source_rows``; the detail snapshot must contain exactly
    A's pre-filter selected rows (``selected_timepoint`` and an exposed/naive
    exposure), in ascending ``source_index`` order, with text dictionaries and
    typed projections that match each A row.  A consistently truncated but
    internally plausible detail snapshot therefore fails.  Malformed shapes are
    returned as structured errors, never raised.
    """
    errors: list[str] = []
    if not isinstance(meta_payload, Mapping):
        return ["reconcile:meta-not-an-object"]
    if not isinstance(cohorts_payload, Mapping):
        return ["reconcile:cohorts-not-an-object"]
    if not isinstance(observations_payload, Mapping):
        return ["reconcile:observations-not-an-object"]

    # Validate referenced dictionaries before any hashing or aggregation; a
    # malformed entry becomes a structured failure instead of raising.
    dictionary_errors = _referenced_text_errors(observations_payload)
    if dictionary_errors:
        return dictionary_errors

    counts = meta_payload.get("counts")
    if not isinstance(counts, Mapping):
        return ["reconcile:meta-counts"]
    source_rows = _safe_int(counts.get("source_rows"))
    total_rows = _safe_int(cohorts_payload.get("total_rows"))
    items = cohorts_payload.get("items")
    if source_rows is None or source_rows < 0:
        errors.append("reconcile:meta-counts:source_rows")
    if total_rows is None or total_rows < 0:
        errors.append("reconcile:cohorts:total_rows")
    if not isinstance(items, list):
        return [*errors, "reconcile:cohorts:items"]
    if source_rows is not None and total_rows is not None and source_rows != total_rows:
        errors.append(f"reconcile:source-rows-mismatch:{source_rows}!={total_rows}")

    selected: list[tuple[int, Mapping[str, Any]]] = []
    for item in items:
        if not isinstance(item, Mapping) or not isinstance(item.get("derived"), Mapping):
            errors.append("reconcile:cohorts:malformed-item")
            continue
        derived = item["derived"]
        if derived.get("selected_timepoint") is True and derived.get("exposure") in {
            "exposed",
            "naive",
        }:
            index = _safe_int(item.get("source_index"))
            if index is None:
                errors.append("reconcile:cohorts:selected-without-index")
                continue
            selected.append((index, item))
    selected.sort(key=lambda pair: pair[0])
    expected_indexes = [index for index, _ in selected]

    rows = _safe_int(observations_payload.get("rows"))
    if rows is None or rows < 0:
        errors.append("reconcile:observations:rows")
    if rows is not None and rows != len(selected):
        errors.append(f"reconcile:detail-row-count:{rows}!={len(selected)}")
    columns = observations_payload.get("columns")
    actual_indexes = columns.get("source_index") if isinstance(columns, Mapping) else None
    if not isinstance(actual_indexes, list):
        errors.append("reconcile:detail:source_index")
        actual_indexes = []
    if actual_indexes != expected_indexes:
        errors.append("reconcile:detail-source-index-membership")

    for position, (source_index, item) in enumerate(selected):
        if position >= len(actual_indexes):
            break
        clinical = item.get("clinical") if isinstance(item.get("clinical"), Mapping) else {}
        derived = item["derived"]
        cohort_key = derived.get("cohort_key")
        if not isinstance(cohort_key, list) or len(cohort_key) != 3:
            errors.append(f"reconcile:cohorts:cohort-key:{source_index}")
            continue
        expected_trial, expected_arm, expected_target = (
            cohort_key[0],
            cohort_key[1],
            cohort_key[2],
        )
        inn_raw = clinical.get("Molecule Assessed for ADA INN Name")
        expected_inn = inn_raw.strip() if isinstance(inn_raw, str) and inn_raw.strip() else None
        source_type, source_identifier, source_href = _projected_source(clinical)
        expected = {
            "trial_id": expected_trial,
            "arm_id": expected_arm,
            "ada_target": expected_target,
            "inn": expected_inn,
            "source_type": source_type,
            "source_identifier": source_identifier,
            "source_href": source_href,
            "exposure": derived.get("exposure"),
        }
        for column, value in expected.items():
            actual = _text_at(observations_payload, column, position)
            if actual is MISSING:
                errors.append(f"reconcile:detail-missing:{column}:{source_index}")
            elif actual != value:
                errors.append(f"reconcile:detail-value:{column}:{source_index}")
        pairs = {
            "x": derived.get("ada_x"),
            "n": derived.get("ada_n"),
            "small": (
                derived.get("ada_n") < 10
                if _safe_int(derived.get("ada_n")) is not None
                else MISSING
            ),
            "rate_pct": derived.get("ada_rate_percent"),
        }
        wilson = derived.get("wilson95")
        if isinstance(wilson, list) and len(wilson) == 2:
            pairs["wilson_lo_pct"] = wilson[0]
            pairs["wilson_hi_pct"] = wilson[1]
        flagged = derived.get("ada_discrepancy_flag") is True
        pairs["source_rate_pct"] = derived.get("source_ada_percent") if flagged else None
        pairs["discrepancy_pp"] = derived.get("ada_discrepancy_pp") if flagged else None
        for column, value in pairs.items():
            actual = _cell_at(observations_payload, column, position)
            if actual is MISSING:
                errors.append(f"reconcile:detail-missing:{column}:{source_index}")
            elif _is_number(value):
                if not _close_number(actual, value):
                    errors.append(f"reconcile:detail-value:{column}:{source_index}")
            elif actual != value:
                errors.append(f"reconcile:detail-value:{column}:{source_index}")

    # Membership/count reconciliation against A's metadata projections.
    for partition, exposure in (("selected_exposed", "exposed"), ("selected_naive", "naive")):
        group = counts.get(partition)
        if not isinstance(group, Mapping):
            errors.append(f"reconcile:meta-counts:{partition}")
            continue
        member_positions = [
            position
            for position, (_, item) in enumerate(selected)
            if item["derived"].get("exposure") == exposure
        ]
        if _safe_int(group.get("cohorts")) != len(member_positions):
            errors.append(f"reconcile:counts:{partition}:cohorts")
        expected_sum = sum(
            _safe_int(selected[position][1]["derived"].get("ada_n")) or 0
            for position in member_positions
        )
        if _safe_int(group.get("sum_ada_n")) != expected_sum:
            errors.append(f"reconcile:counts:{partition}:sum_ada_n")
        trials = {
            _text_at(observations_payload, "trial_id", position) for position in member_positions
        }
        inns = {_text_at(observations_payload, "inn", position) for position in member_positions}
        trials.discard(None)
        inns.discard(None)
        if _safe_int(group.get("distinct_trials")) != len(trials):
            errors.append(f"reconcile:counts:{partition}:distinct_trials")
        if _safe_int(group.get("distinct_inns")) != len(inns):
            errors.append(f"reconcile:counts:{partition}:distinct_inns")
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
    if samples != SAMPLES:
        if samples < SAMPLES:
            series["errors"].append(f"insufficient-samples:{samples}<{SAMPLES}")
        else:
            series["errors"].append(f"unexpected-samples:{samples}>{SAMPLES}")
    if "warmup-failed" in series["errors"] or samples != SAMPLES:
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


def sampled_selection(
    options: Mapping[str, Sequence[str]],
    *,
    random_samples: int = RANDOM_SAMPLES,
    seed: int = SAMPLE_SEED,
) -> dict[str, Any]:
    """Build the owner-approved, reproducible sampled query selection.

    Classes: the four frozen sample queries, every single-option value, every
    parameter omission, every canonical ``baseline`` x ``scale`` combination and
    ``random_samples`` random valid canonical queries drawn from the fixed
    recorded seed.  Every canonical combination is valid by construction,
    including no-match combinations.  Returns the unique queries together with
    the classes that selected them, so overlaps are visible.
    """
    selected: dict[str, dict[str, Any]] = {}
    classes: dict[str, list[str]] = {}

    def add(label: str, params: dict[str, str]) -> str:
        query = canonical_query(params)
        entry = selected.setdefault(query, {"params": params, "classes": []})
        if label not in entry["classes"]:
            entry["classes"].append(label)
        classes.setdefault(label, []).append(query)
        return query

    for name, params in MANDATED_QUERIES:
        add(f"mandated:{name}", dict(params))
    for name in PARAM_ORDER:
        add(f"omission:{name}", {})
        for value in options[name]:
            add(f"single:{name}", {name: value})
    for baseline in (None, *options["baseline"]):
        for scale in (None, *options["scale"]):
            params: dict[str, str] = {}
            if baseline is not None:
                params["baseline"] = baseline
            if scale is not None:
                params["scale"] = scale
            add(
                f"baseline_scale:baseline={baseline or 'omitted'},scale={scale or 'omitted'}",
                params,
            )

    rng = random.Random(seed)
    random_generated = 0
    for _ in range(max(0, random_samples)):
        params = {}
        for name in PARAM_ORDER:
            values = options[name]
            choice = rng.randrange(len(values) + 1)
            if choice:
                params[name] = values[choice - 1]
        add("random", params)
        random_generated += 1

    return {
        "seed": seed,
        "seed_hex": hex(seed),
        "random_samples_requested": random_samples,
        "random_samples_generated": random_generated,
        "algorithm": (
            "frozen samples + every single-option value + every parameter omission + "
            "every baseline x scale combination + random.Random(seed) draws where each "
            "parameter is independently chosen from its canonical values or omission"
        ),
        "queries": [
            {"query": query, "params": entry["params"], "classes": entry["classes"]}
            for query, entry in selected.items()
        ],
        "classes": {
            label: {
                "selected_cases": len(queries),
                "unique_queries": len(set(queries)),
            }
            for label, queries in classes.items()
        },
        "unique_queries": len(selected),
        "overlapping_queries": sum(1 for entry in selected.values() if len(entry["classes"]) > 1),
    }


def _retain_measurement(record: dict[str, Any]) -> dict[str, Any]:
    """Strip raw payloads after validation so a large sample stays bounded in memory."""
    payload = record.get("identity", {}).get("payload")
    record["empty_state"] = isinstance(payload, Mapping) and payload.get("state") == "empty"
    for section in ("identity", "gzip"):
        if isinstance(record.get(section), dict):
            record[section].pop("payload", None)
    return record


def _max_record(
    measured: Sequence[Mapping[str, Any]], section: str, field: str
) -> Mapping[str, Any] | None:
    best: Mapping[str, Any] | None = None
    best_value = -1
    for record in measured:
        value = record.get(section, {}).get(field)
        if _safe_int(value) is not None and value > best_value:
            best, best_value = record, value
    return best


def sampled_size_gate(
    transport: HttpTransport,
    vocabulary: Mapping[str, Any],
    *,
    timeout: float,
    expected_version: str | None,
    random_samples: int = RANDOM_SAMPLES,
) -> dict[str, Any]:
    """Measure the owner-approved sample in identity and gzip and gate its maxima.

    No exhaustive sweep and no heuristic ceiling: every retained measurement is
    a fully validated identity/gzip pair, maxima are computed over the complete
    measured sample (over-cap but otherwise valid records included), and both
    maxima must be re-verified over HTTP by the caller.  PASS means the sampled
    size gate passed; the frozen all-query bound is explicitly not established.
    """
    try:
        options = canonical_options(vocabulary)
    except ValueError as error:
        return {
            "status": "incomplete",
            "errors": [str(error)],
            "selection": {},
            "coverage": {},
            "maxima": {},
            "measured": [],
        }
    selection = sampled_selection(options, random_samples=random_samples)
    domain_count = canonical_domain_count(options)
    measured: list[dict[str, Any]] = []
    for entry in selection["queries"]:
        record = validate_summary_measurement(
            measure_query(transport, entry["params"], timeout=timeout), expected_version
        )
        record["selection_classes"] = list(entry["classes"])
        measured.append(_retain_measurement(record))

    failures = [record for record in measured if not record["ok"]]
    identity_max = _max_record(measured, "identity", "decoded_bytes")
    gzip_max = _max_record(measured, "gzip", "body_bytes")
    empty_states = sum(1 for record in measured if record["empty_state"])

    def maximum(record: Mapping[str, Any] | None, field: str) -> dict[str, Any] | None:
        if record is None:
            return None
        section = "identity" if field == "decoded_bytes" else "gzip"
        out_key = "decoded_bytes" if field == "decoded_bytes" else "gzip_bytes"
        return {
            "query": record["query"],
            "params": record["params"],
            out_key: record[section].get(field),
        }

    maxima = {
        "identity": maximum(identity_max, "decoded_bytes"),
        "gzip": maximum(gzip_max, "body_bytes"),
    }
    errors: list[str] = []
    if failures:
        errors.append(f"invalid-sampled-responses:{len(failures)}")
    gate_errors: list[str] = []
    for encoding, threshold in (
        ("identity", OWNER_OVERVIEW_DECODED_THRESHOLD),
        ("gzip", OWNER_OVERVIEW_GZIP_THRESHOLD),
    ):
        measured_max = maxima[encoding]
        key = "decoded_bytes" if encoding == "identity" else "gzip_bytes"
        value = measured_max.get(key) if measured_max else None
        if not _safe_int(value):
            errors.append(f"no-valid-maximum:{encoding}")
            gate_errors.append(f"no-valid-maximum:{encoding}")
        elif value > threshold:
            gate_errors.append(f"owner-threshold-exceeded:{encoding}:{value}>{threshold}")
    gate_errors.extend(errors)
    status = "fail" if gate_errors else "pass"

    def headroom(value: object, threshold: int) -> int | None:
        return threshold - value if _safe_int(value) is not None else None

    return {
        "status": status,
        "errors": gate_errors,
        "owner_decision": (
            "Owner-approved sampled size gate for this release decision, not exhaustive "
            "proof. Maxima are gated at <=80% of the frozen caps, floored, never rounded "
            "upward. The frozen all-query bound is NOT established and full Spec 004 "
            "size compliance is not asserted."
        ),
        "all_query_bound_established": False,
        "frozen_all_query_compliance": "not established",
        "release_protocol": {
            "required_random_samples": RANDOM_SAMPLES,
            "requested_random_samples": random_samples,
            "conforms": random_samples == RANDOM_SAMPLES,
        },
        "selection": selection,
        "coverage": {
            "sampled": True,
            "exhaustive": False,
            "domain_canonical_queries": domain_count,
            "measured_queries": len(measured),
            "unique_queries": selection["unique_queries"],
            "overlapping_queries": selection["overlapping_queries"],
            "random_samples_requested": selection["random_samples_requested"],
            "random_samples_generated": selection["random_samples_generated"],
            "seed": selection["seed"],
            "empty_state_queries": empty_states,
            "classes": selection["classes"],
            "invalid_queries": len(failures),
            "omissions": [
                "the frozen all-query domain was not exhaustively measured; this is a "
                "sampled size gate only"
            ],
        },
        "maxima": maxima,
        "gate": {
            "status": status,
            "threshold_ratio": OWNER_THRESHOLD_RATIO,
            "frozen_caps": {
                "identity_decoded_bytes": SUMMARY_DECODED_CAP,
                "gzip_bytes": SUMMARY_GZIP_CAP,
            },
            "owner_thresholds": {
                "identity_decoded_bytes": OWNER_OVERVIEW_DECODED_THRESHOLD,
                "gzip_bytes": OWNER_OVERVIEW_GZIP_THRESHOLD,
            },
            "maxima": maxima,
            "headroom_bytes": {
                "identity": headroom(
                    (maxima["identity"] or {}).get("decoded_bytes"),
                    OWNER_OVERVIEW_DECODED_THRESHOLD,
                ),
                "gzip": headroom(
                    (maxima["gzip"] or {}).get("gzip_bytes"),
                    OWNER_OVERVIEW_GZIP_THRESHOLD,
                ),
            },
            "errors": gate_errors,
        },
        "measured": measured,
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

    The empty string is the valid default query (``params == {}``) and is
    re-fetched like any other maximum.  The recheck is not a byte-count
    comparison alone: the response must still be a valid identity/gzip pair with
    the matching canonical echo and dataset identity, and its measured size must
    equal the recorded maximum.
    """
    query = maximum.get("query")
    if not isinstance(query, str):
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


def verify_snapshot_maximum(
    transport: HttpTransport,
    maximum: Mapping[str, Any],
    encoding: str,
    *,
    path: str,
    timeout: float,
    expected_version: str | None,
) -> dict[str, Any]:
    """Re-fetch the snapshot maximum over HTTP with both-representation validation."""
    expected_bytes = (
        maximum.get("decoded_bytes") if encoding == "identity" else maximum.get("gzip_bytes")
    )
    if not _safe_int(expected_bytes):
        return {
            "encoding": encoding,
            "status": "incomplete",
            "errors": ["no-recorded-maximum"],
        }
    identity = fetch_json(transport, path, encoding="identity", timeout=timeout)
    gzip_record = fetch_json(transport, path, encoding="gzip", timeout=timeout)
    errors = observations_pair_errors(identity, gzip_record, expected_version)
    actual_bytes = (
        identity.get("decoded_bytes") if encoding == "identity" else gzip_record.get("body_bytes")
    )
    matches = not errors and actual_bytes == expected_bytes
    return {
        "encoding": encoding,
        "status": "pass" if matches else "fail",
        "expected_bytes": expected_bytes,
        "actual_bytes": actual_bytes,
        "errors": errors,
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
  const expectedBins = () => window.__releaseExpected.bins.map(
    ([label, count]) => ({label: String(label), count: String(count)})
  );
  // Exact accepted C2 bin evidence: the populated, visible chart must carry
  // every exact accepted class label and its drawn bars must match the bin
  // evidence recorded at render time, or the visible compact fallback list must
  // carry the same exact labels and counts. The closed chart-data disclosure
  // and its unmounted table are never required.
  const binsMatch = (entries) => {
    const bins = expectedBins();
    return entries.length === bins.length && entries.every((entry, index) =>
      entry.visible && entry.label === bins[index].label
        && entry.count === bins[index].count);
  };
  const textVisible = (root) => [...root.querySelectorAll('text')]
    .filter(visible)
    .map((node) => (node.textContent || '').trim());
  // A drawn mark can legitimately be zero-height (a log axis minimum), so mark
  // visibility ignores the element's pixel height while still rejecting hidden
  // or unpainted marks.
  const markVisible = (node) => {
    if (!node) return false;
    if (node.checkVisibility && !node.checkVisibility({
      checkOpacity: true, checkVisibilityCSS: true,
    })) return false;
    const style = getComputedStyle(node);
    return style.visibility !== 'hidden' && style.display !== 'none'
      && Number(style.opacity) !== 0;
  };
  // Effective painted SVG fill: resolved fill alpha plus the product of the
  // element's own and ancestor fill-opacity/opacity. Chromium resolves SVG
  // `fill="transparent"` to a zero-alpha colour, so the resolved alpha is
  // parsed rather than the literal spelling.
  const colorAlpha = (value) => {
    const text = (value || '').trim().toLowerCase();
    if (!text || text === 'none' || text === 'transparent') return 0;
    const match = text.match(/^(?:rgba?|hsla?)\\(([^)]*)\\)$/);
    if (!match) return 1;
    const parts = match[1].split(/[,\\s/]+/).filter(Boolean);
    if (parts.length >= 4) {
      const parsed = parseFloat(parts[3]);
      return Number.isFinite(parsed) ? parsed : 1;
    }
    return 1;
  };
  const paintedFillVisible = (node) => {
    const style = getComputedStyle(node);
    const fill = (style.fill || node.getAttribute('fill') || '')
      .trim().toLowerCase();
    const fillAlpha = colorAlpha(fill);
    if (fillAlpha <= 0) return false;
    let alpha = fillAlpha;
    let current = node;
    const svg = node.ownerSVGElement;
    while (current && current !== svg) {
      const computed = getComputedStyle(current);
      const fillOpacity = parseFloat(computed.fillOpacity);
      if (Number.isFinite(fillOpacity)) alpha *= fillOpacity;
      const opacity = parseFloat(computed.opacity);
      if (Number.isFinite(opacity)) alpha *= opacity;
      current = current.parentElement;
    }
    return alpha > 0;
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
    const bins = expectedBins();
    const nonZero = bins.filter((bin) => bin.count !== '0').length;
    const chart = document.querySelector('#c2-chart');
    const svg = chart ? chart.querySelector('svg') : null;
    let evidence = [];
    let chartPopulated = false;
    if (chart && visible(chart) && chart.clientWidth > 0 && svg && visible(svg)
        && chart.dataset && chart.dataset.c2State === 'ready') {
      try {
        evidence = JSON.parse(chart.dataset.c2Bins || '[]').map((entry) => ({
          label: String(entry.key),
          count: String(entry.cohorts),
          visible: visible(chart),
        }));
      } catch (error) {
        evidence = [];
      }
      const labels = textVisible(svg);
      const labelsOk = bins.every((bin) => labels.includes(bin.label));
      let geometryOk = false;
      try {
        const geometry = JSON.parse(chart.dataset.c2Geometry || 'null');
        geometryOk = Array.isArray(geometry) && geometry.length === bins.length
          && geometry.every((entry, index) => entry
            && entry.key === bins[index].label
            && String(entry.cohorts) === bins[index].count);
        if (geometryOk) {
          const chartRect = chart.getBoundingClientRect();
          const bars = [...svg.querySelectorAll('path')]
            .filter((node) => markVisible(node) && paintedFillVisible(node)
              && /z/i.test(node.getAttribute('d') || ''))
            .map((node) => {
              const rect = node.getBoundingClientRect();
              return {
                left: rect.left - chartRect.left,
                right: rect.right - chartRect.left,
                top: rect.top - chartRect.top,
                bottom: rect.bottom - chartRect.top,
                width: rect.width,
                height: rect.height,
              };
            });
          const used = new Set();
          let matched = 0;
          for (const entry of geometry) {
            if (typeof entry.x !== 'number') continue;
            if (String(entry.cohorts) === '0') {
              if (bars.some((bar) => bar.height > 2
                && Math.abs((bar.left + bar.right) / 2 - entry.x) <= 2.5)) {
                geometryOk = false;
                break;
              }
              continue;
            }
            if (typeof entry.y !== 'number') { geometryOk = false; break; }
            const match = bars.findIndex((bar, index) => !used.has(index)
              && bar.width > 0 && bar.height >= 0
              && Math.abs((bar.left + bar.right) / 2 - entry.x) <= 2.5
              && Math.abs(bar.top - entry.y) <= 2.5
              && (typeof entry.base !== 'number'
                || Math.abs(bar.bottom - entry.base) <= 2.5));
            if (match < 0) { geometryOk = false; break; }
            used.add(match);
            matched += 1;
          }
          geometryOk = geometryOk && matched === nonZero;
        }
      } catch (error) {
        geometryOk = false;
      }
      chartPopulated = binsMatch(evidence) && labelsOk && geometryOk;
    }
    let fallbackVisible = false;
    if (!chartPopulated) {
      const fallback = document.querySelector('#c2-fallback');
      if (fallback && visible(fallback)) {
        evidence = [...fallback.querySelectorAll('[data-c2-bin]')].map((node) => ({
          label: node.getAttribute('data-c2-bin'),
          count: node.getAttribute('data-c2-count'),
          text: (node.textContent || '').trim(),
          visible: visible(node),
        }));
        fallbackVisible = binsMatch(evidence) && evidence.every((entry, index) =>
          entry.text === bins[index].label + ': ' + bins[index].count + ' cohorts');
      }
    }
    return {
      ok: kpisOk && (chartPopulated || fallbackVisible),
      kpis, bins: evidence, chartPopulated, fallbackVisible,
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
      phase: callback.__overviewPhase || null,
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
    # The mark is only meaningful when the accepted C2 evidence is visible as
    # the populated chart (exact recorded bins plus drawn bars) or as the
    # visible compact fallback list. A closed disclosure, an empty or painted
    # container alone, a hidden fallback or an opened data table is not
    # evidence of the accepted summary at the mark.
    if not (snapshot.get("chartPopulated") or snapshot.get("fallbackVisible")):
        return "c2-evidence"
    bins = snapshot.get("bins") or []
    expected_bins = expected.get("bins", [])
    if [entry.get("label") for entry in bins] != [str(bin[0]) for bin in expected_bins]:
        return "bin-labels"
    if [entry.get("count") for entry in bins] != [str(bin[1]) for bin in expected_bins]:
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
                    elif len(measured) > SAMPLES:
                        profile_errors.append(
                            f"unexpected-browser-samples:{len(measured)}>{SAMPLES}"
                        )
                    if failures:
                        profile_errors.append(f"failed-browser-samples:{len(failures)}")
                    if len(measured) != SAMPLES or p95 is None:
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
    if samples != SAMPLES:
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


def _representative_candidates(vocabulary: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Single-facet values in deterministic order, route/indication first.

    The route/indication preference is kept because it selects a clinically
    meaningful filtered view.  When neither yields a strictly narrower ready
    view, every remaining canonical vocabulary facet is considered in frozen
    parameter order (modality, species, randomized, year), so a valid year view
    is not missed merely because the preferred facets are too wide.
    """
    candidates: list[tuple[str, str]] = []
    for facet in ("route", "indication"):
        values = vocabulary.get(facet)
        if isinstance(values, list):
            candidates.extend(
                (facet, value) for value in values if isinstance(value, str) and value
            )
    for facet in FACET_PARAMS:
        if facet in {"route", "indication"}:
            continue
        values = vocabulary.get(facet)
        if isinstance(values, list):
            candidates.extend(
                (facet, value) for value in values if isinstance(value, str) and value
            )
    return candidates


@dataclass
class _RepresentativeSelection:
    """Outcome of the representative-view search with a truthful diagnostic."""

    params: dict[str, str] | None
    record: dict[str, Any] | None
    detail: str


def _representative_miss_detail(
    default_cohorts: int,
    validation_failures: Sequence[str],
    non_qualifying: Sequence[str],
) -> str:
    """Explain why no view qualified, distinguishing why each candidate missed."""
    parts: list[str] = []
    if validation_failures:
        shown = ", ".join(validation_failures[:3])
        if len(validation_failures) > 3:
            shown += ", ..."
        parts.append(
            f"{len(validation_failures)} canonical single-facet candidate(s) failed "
            f"identity/gzip validation at the expected dataset version: {shown}"
        )
    if non_qualifying:
        shown = ", ".join(non_qualifying[:3])
        if len(non_qualifying) > 3:
            shown += ", ..."
        parts.append(
            f"{len(non_qualifying)} validated candidate(s) were not a ready, nonempty, "
            f"strictly narrower view than the default C1 population ({default_cohorts}): "
            f"{shown}"
        )
    if not parts:
        parts.append("no canonical single-facet candidate exists in the vocabulary")
    return "; ".join(parts) + "; no unfiltered fallback is substituted"


def _select_representative_query(
    transport: HttpTransport,
    vocabulary: Mapping[str, Any],
    default_payload: Mapping[str, Any],
    *,
    timeout: float,
    expected_version: str | None,
) -> _RepresentativeSelection:
    """Pick a valid nonempty filtered view strictly narrower than the default.

    A candidate must be a canonical single-facet query whose own identity and
    gzip responses pass the unchanged summary validation at the expected
    dataset version, whose state is ready, and whose C1 cohort population is
    positive and strictly smaller than the accepted default.  No unfiltered or
    empty substitute is ever returned.  The miss diagnostic distinguishes
    candidates rejected by validation from valid views that were empty or not
    strictly narrower.
    """
    default_cohorts: int | None = None
    panels = default_payload.get("panels")
    if isinstance(panels, Mapping):
        c1 = panels.get("c1")
        if isinstance(c1, Mapping):
            value = c1.get("cohorts")
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                default_cohorts = value
    if default_cohorts is None:
        return _RepresentativeSelection(
            None,
            None,
            "the accepted default summary has no positive C1 cohort population; "
            "no unfiltered fallback is substituted",
        )
    seen: set[str] = set()
    validation_failures: list[str] = []
    non_qualifying: list[str] = []
    for name, value in _representative_candidates(vocabulary):
        params = {name: value}
        query = canonical_query(params)
        if query in seen:
            continue
        seen.add(query)
        record = validate_summary_measurement(
            measure_query(transport, params, timeout=timeout), expected_version
        )
        if not record["ok"]:
            validation_failures.append(query)
            continue
        payload = record["identity"].get("payload")
        if not isinstance(payload, Mapping) or payload.get("state") != "ready":
            non_qualifying.append(query)
            continue
        panels = payload.get("panels")
        c1 = panels.get("c1") if isinstance(panels, Mapping) else None
        cohorts = c1.get("cohorts") if isinstance(c1, Mapping) else None
        if (
            isinstance(cohorts, int)
            and not isinstance(cohorts, bool)
            and 0 < cohorts < default_cohorts
        ):
            return _RepresentativeSelection(params, record, "")
        non_qualifying.append(query)
    return _RepresentativeSelection(
        None,
        None,
        _representative_miss_detail(default_cohorts, validation_failures, non_qualifying),
    )


def _representative_query(
    transport: HttpTransport,
    vocabulary: Mapping[str, Any],
    default_payload: Mapping[str, Any],
    *,
    timeout: float,
    expected_version: str | None,
) -> tuple[dict[str, str], dict[str, Any]] | None:
    """Backwards-compatible wrapper returning only a successful selection."""
    selection = _select_representative_query(
        transport,
        vocabulary,
        default_payload,
        timeout=timeout,
        expected_version=expected_version,
    )
    if selection.params is None or selection.record is None:
        return None
    return selection.params, selection.record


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
            "generated_at": utc_now().isoformat(),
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
        "owner_decision": {
            "sampled_size_gate": True,
            "description": (
                "Owner-approved sampled size gate for this release decision, not "
                "exhaustive proof. PASS is a pass of the sampled size gate only; the "
                "frozen all-query bound was NOT established and full Spec 004 size "
                "compliance is not asserted."
            ),
        },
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

    # The release protocol is exact: 20 measured samples per series/profile and
    # 2,000 fixed-seed random canonical draws.  A reduced invocation stays
    # useful for diagnosis but can never produce a passing release report.
    protocol_errors: list[str] = []
    if args.samples != SAMPLES:
        protocol_errors.append(f"sample-count:{args.samples}!={SAMPLES}")
    if args.random_queries != RANDOM_SAMPLES:
        protocol_errors.append(f"random-query-count:{args.random_queries}!={RANDOM_SAMPLES}")
    report["checks"].append(
        _check(
            "release-protocol",
            "incomplete" if protocol_errors else "pass",
            required_samples=SAMPLES,
            required_random_queries=RANDOM_SAMPLES,
            requested_samples=args.samples,
            requested_random_queries=args.random_queries,
            errors=protocol_errors,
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
    vocabulary = default_payload.get("vocabulary") if isinstance(default_payload, Mapping) else None
    if not isinstance(vocabulary, Mapping):
        vocabulary = {}
    # Without a usable default payload there is nothing to narrow and nothing to
    # reconcile; finalize at the original boundary instead of starting the later
    # sizing and coverage checks against an empty vocabulary.
    if not isinstance(default_payload, Mapping):
        report["checks"].append(
            _check("representative-query", "incomplete", detail="default summary unavailable")
        )
        report["status"] = _overall(report["checks"])
        return report
    # The representative series may only be selected and timed against an
    # accepted default pair at a known expected dataset version.  A rejected
    # default keeps its failure status, but no passing representative series is
    # fabricated on top of it.
    prerequisite_errors: list[str] = []
    if default_errors:
        prerequisite_errors.append(
            "the default summary failed identity/gzip validation at the expected "
            "dataset version: " + ", ".join(default_errors)
        )
    if not meta_version:
        prerequisite_errors.append(
            "the expected dataset version is unavailable from GET /api/v2/meta"
        )
    if prerequisite_errors:
        report["checks"].append(
            _check(
                "representative-query",
                "incomplete",
                detail=(
                    "cannot select a representative filtered view because "
                    + "; ".join(prerequisite_errors)
                    + "; no unfiltered fallback is substituted"
                ),
            )
        )
    else:
        selection = _select_representative_query(
            transport,
            vocabulary,
            default_payload,
            timeout=timeout,
            expected_version=meta_version,
        )
        if selection.params is None or selection.record is None:
            default_count = None
            panels = default_payload.get("panels")
            c1 = panels.get("c1") if isinstance(panels, Mapping) else None
            if isinstance(c1, Mapping):
                value = c1.get("cohorts")
                if isinstance(value, int) and not isinstance(value, bool):
                    default_count = value
            report["checks"].append(
                _check(
                    "representative-query",
                    "incomplete",
                    default_cohorts=default_count,
                    detail=selection.detail,
                )
            )
        else:
            representative_params, representative_record = selection.params, selection.record
            representative_path = query_path("/overview/data", representative_params)
            representative_series = run_series(
                "overview-representative",
                transport,
                representative_path,
                gate_ms=OVERVIEW_GATE_MS,
                samples=args.samples,
                timeout=timeout,
                gate_note=(
                    f"representative filtered query: {canonical_query(representative_params)}"
                ),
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

    # Owner-approved sampled size gate: no exhaustive sweep, no heuristic ceiling.
    coverage = sampled_size_gate(
        transport,
        vocabulary,
        timeout=timeout,
        expected_version=meta_version,
        random_samples=args.random_queries,
    )
    report["coverage"] = coverage
    report["checks"].append(
        _check(
            "query-coverage-and-bounds",
            coverage["status"],
            errors=coverage["errors"],
            sampled=coverage.get("coverage", {}).get("sampled"),
            unique_queries=coverage.get("coverage", {}).get("unique_queries"),
            domain=coverage.get("coverage", {}).get("domain_canonical_queries"),
            maxima=coverage.get("maxima", {}),
            gate=coverage.get("gate", {}),
            all_query_bound_established=coverage.get("all_query_bound_established"),
            owner_decision=coverage.get("owner_decision"),
        )
    )

    # Mandated sample queries are measured again with full payloads (the retained
    # sample records intentionally drop payloads to stay bounded in memory).
    mandated_records: list[dict[str, Any]] = []
    for name, params in MANDATED_QUERIES:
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
                    detail="no sampled maximum is available",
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

    # A's own snapshot transport gate, reported independently.
    cohorts_identity = fetch_json(
        transport, "/api/v2/cohorts", encoding="identity", timeout=timeout
    )
    cohorts_gzip = fetch_json(transport, "/api/v2/cohorts", encoding="gzip", timeout=timeout)
    report["sizes"]["cohorts"] = {"identity": cohorts_identity, "gzip": cohorts_gzip}
    report["checks"].append(snapshot_transport_check(meta_identity, cohorts_identity, cohorts_gzip))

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

    # Owner-approved sampled gate for the full snapshot, separate from the frozen cap.
    snapshot_identity_bytes = observations_identity.get("decoded_bytes")
    snapshot_gzip_bytes = observations_gzip.get("body_bytes")
    snapshot_gate_errors: list[str] = []
    for encoding, value, threshold in (
        ("identity", snapshot_identity_bytes, OWNER_OBSERVATIONS_DECODED_THRESHOLD),
        ("gzip", snapshot_gzip_bytes, OWNER_OBSERVATIONS_GZIP_THRESHOLD),
    ):
        if not _safe_int(value):
            snapshot_gate_errors.append(f"no-valid-snapshot-measurement:{encoding}")
        elif value > threshold:
            snapshot_gate_errors.append(f"owner-threshold-exceeded:{encoding}:{value}>{threshold}")
    report["sizes"]["observations_sampled_gate"] = {
        "status": "fail" if snapshot_gate_errors else "pass",
        "threshold_ratio": OWNER_THRESHOLD_RATIO,
        "frozen_caps": {
            "identity_decoded_bytes": OBSERVATIONS_DECODED_CAP,
            "gzip_bytes": OBSERVATIONS_GZIP_CAP,
        },
        "owner_thresholds": {
            "identity_decoded_bytes": OWNER_OBSERVATIONS_DECODED_THRESHOLD,
            "gzip_bytes": OWNER_OBSERVATIONS_GZIP_THRESHOLD,
        },
        "measured_bytes": {
            "identity_decoded_bytes": snapshot_identity_bytes,
            "gzip_bytes": snapshot_gzip_bytes,
        },
        "headroom_bytes": {
            "identity": (
                OWNER_OBSERVATIONS_DECODED_THRESHOLD - snapshot_identity_bytes
                if _safe_int(snapshot_identity_bytes) is not None
                else None
            ),
            "gzip": (
                OWNER_OBSERVATIONS_GZIP_THRESHOLD - snapshot_gzip_bytes
                if _safe_int(snapshot_gzip_bytes) is not None
                else None
            ),
        },
        "errors": snapshot_gate_errors,
        "all_query_bound_established": False,
    }
    report["checks"].append(
        _check(
            "observation-size-sampled-gate",
            report["sizes"]["observations_sampled_gate"]["status"],
            errors=snapshot_gate_errors,
            owner_thresholds=report["sizes"]["observations_sampled_gate"]["owner_thresholds"],
            measured_bytes=report["sizes"]["observations_sampled_gate"]["measured_bytes"],
            headroom_bytes=report["sizes"]["observations_sampled_gate"]["headroom_bytes"],
        )
    )

    # Reconcile complete A metadata, A rows and the detail snapshot membership.
    reconciliation_errors = reconcile_detail_snapshot(
        meta_identity.get("payload"),
        cohorts_identity.get("payload"),
        observations_identity.get("payload"),
    )
    report["checks"].append(
        _check(
            "observation-membership",
            "fail" if reconciliation_errors else "pass",
            errors=reconciliation_errors,
        )
    )

    snapshot_maxima = {
        "identity": {
            "query": observations_path,
            "decoded_bytes": snapshot_identity_bytes,
        },
        "gzip": {
            "query": observations_path,
            "gzip_bytes": snapshot_gzip_bytes,
        },
    }
    report["sizes"]["observations_maxima"] = snapshot_maxima
    verified_snapshot_maxima: list[dict[str, Any]] = []
    for encoding in ("identity", "gzip"):
        verified_snapshot = verify_snapshot_maximum(
            transport,
            snapshot_maxima[encoding],
            encoding,
            path=observations_path,
            timeout=timeout,
            expected_version=meta_version,
        )
        verified_snapshot_maxima.append(verified_snapshot)
        report["checks"].append(
            _check(
                f"snapshot-maxima-verified:{encoding}",
                verified_snapshot["status"],
                expected_bytes=verified_snapshot.get("expected_bytes"),
                actual_bytes=verified_snapshot.get("actual_bytes"),
                errors=verified_snapshot.get("errors", []),
            )
        )
    report["sizes"]["observations_verified_maxima"] = verified_snapshot_maxima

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
        expected = expected_first_view(
            default_payload if isinstance(default_payload, Mapping) else {}
        )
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
    "mkdir -p release-evidence && chown 65534:65534 release-evidence\n"
    "docker run --rm --user 65534:65534 --network app-only --read-only \\\n"
    "  --tmpfs /tmp:rw,exec,size=1g -e TMPDIR=/tmp \\\n"
    '  -v "$PWD/release-evidence:/report:rw" --memory 2g --cpus 2 \\\n'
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
        "--random-queries",
        type=int,
        default=RANDOM_SAMPLES,
        help=(
            "random valid canonical queries in the owner-approved sampled size gate, "
            f"drawn from fixed seed {SAMPLE_SEED} (default: {RANDOM_SAMPLES})"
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
    if args.random_queries <= 0:
        parser.error("--random-queries must be positive")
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
