"""Read-only v2 HTTP contract over the verified snapshot (spec 002).

Both routes build their answer from one lazily verified snapshot of the four
runtime inputs under `IDA_DATA_DIR` (default `data/idc`). Only a successfully
verified and parsed snapshot is cached; a failure answers the fixed 503 and the
next request tries again.

Responses are serialized with exact number tokens (`ida.data_v2.dumps_json`),
negotiate gzip, carry representation-specific ETags plus `Vary:
Accept-Encoding`, and answer a matching `If-None-Match` with an empty 304. Any
query key on either route is rejected with 422 before any data access.
"""

from __future__ import annotations

import gzip
import hashlib
import logging
import os
from pathlib import Path

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from ida.data_v2 import (
    LICENSE,
    DataSnapshotError,
    Snapshot,
    encode_json,
    load_snapshot,
    metadata_payload,
    snapshot_payload,
)

logger = logging.getLogger(__name__)

#: Default data directory, shared with v1.
DEFAULT_DATA_DIR = "data/idc"

COHORTS_PATH = "/api/v2/cohorts"
META_PATH = "/api/v2/meta"

#: Fixed error bodies of the frozen contract.
UNSUPPORTED_QUERY_DETAIL = "Unsupported query parameter"
UNAVAILABLE_DETAIL = "Data not available"

#: gzip level 6, the level measured for the spec's size baseline.
_GZIP_LEVEL = 6

#: Provenance and comparability text shared by both OpenAPI operations.
_PROVENANCE = (
    "Source: Immunogenicity Database Collaborative (IDC) Dataset V1 1.0.0, "
    "pinned source commit f5a381206c37585b1fd2f120d9b188c86360534a, licensed "
    f"{LICENSE} (https://creativecommons.org/licenses/by/4.0/). Citation: "
    "Agnihotri S et al. Frontiers in Immunology 17:1816949, "
    "doi:10.3389/fimmu.2026.1816949."
)
_COMPARABILITY = (
    "ADA rates of different therapeutics are not directly comparable; they are "
    "only comparable together with their clinical context (assay, indication, "
    "dose and concomitant medication). The data serves research only and makes "
    "no medical or regulatory statement."
)

router = APIRouter()

#: Successful snapshot, kept for the lifetime of the process.
_snapshot_cache: Snapshot | None = None

#: Encoded cohorts bodies per representation: gzip flag -> (ETag, body bytes).
_cohorts_representations: dict[bool, tuple[str, bytes]] = {}


def reset_v2_cache() -> None:
    """Empty the snapshot and representation caches; tests call it per test."""
    global _snapshot_cache
    _snapshot_cache = None
    _cohorts_representations.clear()


def _data_dir() -> Path:
    """The runtime data directory, read per request for testability."""
    return Path(os.environ.get("IDA_DATA_DIR", DEFAULT_DATA_DIR))


def _snapshot() -> Snapshot:
    """Return the verified snapshot, loading and caching it on first success.

    A verification, structural or metadata failure propagates; nothing is
    cached then, so the next request retries the complete verification.
    """
    global _snapshot_cache
    snapshot = _snapshot_cache
    if snapshot is None:
        snapshot = load_snapshot(_data_dir())
        _snapshot_cache = snapshot
    return snapshot


def _reject_query(request: Request) -> Response | None:
    """Reject any query key on a v2 route with the fixed 422 body."""
    if request.query_params:
        return JSONResponse({"detail": UNSUPPORTED_QUERY_DETAIL}, status_code=422)
    return None


def _unavailable() -> JSONResponse:
    """The fixed 503 body; no path, raw row or exception text is exposed."""
    return JSONResponse({"detail": UNAVAILABLE_DETAIL}, status_code=503)


def _accept_encoding(request: Request) -> str:
    """Combine every `Accept-Encoding` field line, in order.

    HTTP allows the header to be split across repeated field lines. Reading
    only the first (`Headers.get`) would silently drop a later explicit
    `gzip;q=0`, so all values are joined before negotiation.
    """
    return ", ".join(request.headers.getlist("accept-encoding"))


def _accepts_gzip(accept_encoding: str) -> bool:
    """True when the client accepts gzip with a positive quality value.

    An explicit `gzip` coding always outranks the `*` wildcard, so
    `gzip;q=0, *;q=1` is an explicit refusal. The wildcard only decides when
    gzip itself is not named.
    """
    explicit: float | None = None
    wildcard: float | None = None
    for token in accept_encoding.split(","):
        coding, _, parameters = token.partition(";")
        coding = coding.strip().lower()
        if coding not in {"gzip", "*"}:
            continue
        quality = 1.0
        for parameter in parameters.split(";"):
            name, _, value = parameter.partition("=")
            if name.strip().lower() == "q":
                try:
                    quality = float(value.strip())
                except ValueError:
                    quality = 0.0
        if coding == "gzip":
            explicit = quality
        else:
            wildcard = quality
    quality = explicit if explicit is not None else wildcard
    return quality is not None and quality > 0


def _gzip(payload: bytes) -> bytes:
    """Deterministic gzip bytes with a zero header timestamp.

    `gzip.compress()` writes the current time into the header on some supported
    Python versions, which would make strong ETags change between requests for
    uncached representations; `mtime=0` fixes the header.
    """
    return gzip.compress(payload, compresslevel=_GZIP_LEVEL, mtime=0)


def _if_none_match_candidates(header: str) -> list[str]:
    """Split an `If-None-Match` field on commas outside quoted entity tags.

    A quoted entity tag is opaque: `"other,*,tag"` is one validator, and the
    comma and asterisk inside the quotes are not list syntax.
    """
    candidates: list[str] = []
    current: list[str] = []
    quoted = False
    for character in header:
        if character == '"':
            quoted = not quoted
            current.append(character)
        elif character == "," and not quoted:
            candidates.append("".join(current).strip())
            current = []
        else:
            current.append(character)
    candidates.append("".join(current).strip())
    return [candidate for candidate in candidates if candidate]


def _if_none_match_matches(header: str, etag: str) -> bool:
    """True if an `If-None-Match` header lists this strong ETag.

    `*` is the wildcard only when it is the entire combined field value; a bare
    asterisk inside an entity-tag list is not a wildcard, and an asterisk inside
    a quoted tag is opaque text. Only real entity tags are compared.
    """
    if header.strip() == "*":
        return True
    for candidate in _if_none_match_candidates(header):
        if candidate == etag or candidate == f"W/{etag}":
            return True
    return False


def _etag(body: bytes) -> str:
    """A strong, representation-specific ETag derived from the encoded body."""
    return f'"sha256-{hashlib.sha256(body).hexdigest()}"'


def _cohorts_representation(gzip_encoded: bool) -> tuple[str, bytes]:
    """Return the encoded cohorts body and ETag for one representation."""
    cached = _cohorts_representations.get(gzip_encoded)
    if cached is None:
        payload = encode_json(snapshot_payload(_snapshot()))
        body = _gzip(payload) if gzip_encoded else payload
        cached = (_etag(body), body)
        _cohorts_representations[gzip_encoded] = cached
    return cached


def _respond(request: Request, gzip_encoded: bool, etag: str, body: bytes) -> Response:
    """Send a representation, or an empty 304 for a matching validator."""
    headers = {"ETag": etag, "Vary": "Accept-Encoding"}
    # `If-None-Match` is list-valued and may be split across repeated field
    # lines; every line must be considered, not only the first one.
    if_none_match = ", ".join(request.headers.getlist("if-none-match"))
    if _if_none_match_matches(if_none_match, etag):
        return Response(status_code=304, headers=headers)
    if gzip_encoded:
        headers["Content-Encoding"] = "gzip"
    return Response(content=body, media_type="application/json", headers=headers)


@router.get(
    COHORTS_PATH,
    response_class=Response,
    summary="Complete v2 cohort snapshot",
    description=(
        "One complete snapshot of the pinned IDC source rows in source order, "
        "with typed measurements, diagnostics and tested cohort-level "
        "selection. Supports gzip. " + _PROVENANCE + " " + _COMPARABILITY
    ),
)
def cohorts_v2(request: Request) -> Response:
    """Serve the complete source-order snapshot with negotiated encoding."""
    rejected = _reject_query(request)
    if rejected is not None:
        return rejected
    try:
        _snapshot()
    except DataSnapshotError as error:
        logger.error("v2 snapshot unavailable: %s", type(error).__name__)
        return _unavailable()
    gzip_encoded = _accepts_gzip(_accept_encoding(request))
    etag, body = _cohorts_representation(gzip_encoded)
    return _respond(request, gzip_encoded, etag, body)


@router.get(
    META_PATH,
    response_class=Response,
    summary="v2 metadata, provenance and derived counts",
    description=(
        "Contract metadata for the pinned source: version, license, DOI, "
        "clinical-context notice, controlled values, column definitions and "
        "counts derived from the same verified snapshot. " + _PROVENANCE + " " + _COMPARABILITY
    ),
)
def meta_v2(request: Request) -> Response:
    """Serve provenance, the two metadata dictionaries and the derived counts."""
    rejected = _reject_query(request)
    if rejected is not None:
        return rejected
    try:
        snapshot = _snapshot()
    except DataSnapshotError as error:
        logger.error("v2 snapshot unavailable: %s", type(error).__name__)
        return _unavailable()
    gzip_encoded = _accepts_gzip(_accept_encoding(request))
    payload = encode_json(metadata_payload(snapshot))
    body = _gzip(payload) if gzip_encoded else payload
    return _respond(request, gzip_encoded, _etag(body), body)
