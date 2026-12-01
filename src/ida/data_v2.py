"""Verified, source-order projection of the pinned IDC data for the v2 contract.

The runtime reads exactly the four files in `ida.idc_manifest.V2_RUNTIME_FILES`.
Original bytes are hashed before decoding, so the verified content is exactly
what the trusted manifest describes; expected digests are never derived from the
supplied files. Verified bytes are then decoded as strict UTF-8 (an optional BOM
is accepted) and parsed as strict CSV.

The projection keeps every source row in file order, including duplicate,
invalid and unselected rows. Diagnostics live in the derived object instead of
removing a row. Selection, count reconciliation, reporting states, metadata and
HTTP routing belong to later slices of spec 002.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from ida.idc_manifest import DATASET_VERSION, FILES, PINNED_REF, V2_RUNTIME_FILES

#: Exact clinical headers, in the order of the spec's field allowlist.
CLINICAL_FIELDS: tuple[str, ...] = (
    "Trial ID",
    "Trial External Source",
    "External Source Identifier",
    "Molecule Assessed for ADA INN Name",
    "Therapeutic Assessed for ADA Trade name",
    "Therapeutic Assessed for ADA ID",
    "IDC Row identifier",
    "Immunogenicity testing",
    "Manually Audited",
    "Therapeutic Exposure Status",
    "Randomized or Not Randomized",
    "Trial Blinding Type",
    "Therapeutic Comparator",
    "Prospective or Retrospective",
    "Disease Indication Category",
    "Disease Indication Description",
    "Therapeutic Route of Administration",
    "Dosing Description",
    "Therapeutic Dosing Schedule Description",
    "Co-administered drugs",
    "Patient Population",
    "Trial Start Date",
    "Trial End Date",
    "Trial Arm Description",
    "Trial Arm Timepoint Description",
    "Immunogenicity Assessment Reported Up To (Days)",
    "Number of Patients analyzed for ADA",
    "Number of ADA+ patients",
    "Frequency of ADA+ patients",
    "ADA detection assay used",
    "ADA assay sensitivity or calculation",
    "nADAs detected",
    "Number of patients analyzed for nADA",
    "Number of patients with nADAs",
    "Frequency nADA+ patients reported",
    "Number of patients analyzed for ADA titers",
    "Average ADA titers",
    "Number of patients analyzed for nADAs titers",
    "Average nADA's titers",
    "Frequency of patients with hypersensitivity or injection site reactions",
    "ADA interpreted to impact PK",
    "ADA interpreted to impact Efficacy",
)

#: Exact joined therapeutic headers, in the order of the spec's allowlist.
THERAPEUTIC_FIELDS: tuple[str, ...] = (
    "Therapeutic ID",
    "Protein Modality",
    "Species",
    "Antibody Backbone",
    "Fc Modifications",
    "Conjugate Modification",
    "Conjugate Description",
    "Expression System",
    "Target(s) (Protein/Molecule)",
    "Mechanism of Action",
    "Labelled as Biosimilar?",
    "Progeny of",
    "FDA approved",
    "First FDA approval",
    "EU approval",
    "First EU approval",
)

#: Headers the metadata inputs must carry (their content is packaged later).
_CONTROLLED_LANGUAGE_FIELDS: tuple[str, ...] = (
    "Table",
    "Column Header",
    "Allowed Value",
    "Value Order",
)
_VARIABLES_EXPLAINED_FIELDS: tuple[str, ...] = ("Table", "Column Header", "Explanation")

#: The row identifier must be `(CT[0-9]+)_(A[0-9]+)_([0-9]+)` in full.
_ROW_IDENTIFIER = re.compile(r"(CT[0-9]+)_(A[0-9]+)_([0-9]+)")

#: Exact exposure spellings. Everything else, including blanks, is excluded.
_EXPOSURE_STATES: dict[str, tuple[str, bool]] = {
    "Therapeutic Exposed": ("exposed", True),
    "Therapeutic Naive": ("naive", False),
    "Therapeutic Naïve": ("naive", False),
}


class DataSnapshotError(RuntimeError):
    """Base class for every failure to build a verified snapshot."""


class SourceVerificationError(DataSnapshotError):
    """A required file is missing, unreadable or differs from the manifest."""

    def __init__(self, file_name: str, reason: str) -> None:
        self.file_name = file_name
        self.reason = reason
        super().__init__(f"Cannot verify source file {file_name!r}: {reason}")


class SourceStructureError(DataSnapshotError):
    """Verified bytes are not strict UTF-8 CSV with the required shape."""

    def __init__(self, file_name: str, reason: str) -> None:
        self.file_name = file_name
        self.reason = reason
        super().__init__(f"Invalid source file {file_name!r}: {reason}")


@dataclass(frozen=True)
class ProjectedRow:
    """One source row: one-based index, raw field groups and derived diagnostics."""

    source_index: int
    clinical: dict[str, str]
    therapeutic: dict[str, str] | None
    derived: dict[str, object]


@dataclass(frozen=True)
class Snapshot:
    """A complete, verified projection of the pinned source rows."""

    dataset_version: str
    source_commit: str
    rows: tuple[ProjectedRow, ...]


def read_verified_bytes(path: str | Path, expected_sha256: str, *, file_name: str) -> bytes:
    """Read a file and require its SHA-256 to equal the trusted digest."""
    try:
        payload = Path(path).read_bytes()
    except OSError as error:
        raise SourceVerificationError(file_name, "unreadable") from error
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise SourceVerificationError(file_name, "digest mismatch")
    return payload


#: Digits converted per `int()` call. Nine digits are far below CPython's minimum
#: supported nonzero int-string limit (640), so conversion never depends on the
#: process-wide `sys.set_int_max_str_digits` setting; multi-digit arithmetic in
#: between is unaffected by that limit.
_DIGITS_PER_CHUNK = 9


def _parse_row_sequence(digits: str) -> int:
    """Convert any-length ASCII digits without the process-wide int-string limit."""
    digits = digits.lstrip("0") or "0"
    value = 0
    for start in range(0, len(digits), _DIGITS_PER_CHUNK):
        chunk = digits[start : start + _DIGITS_PER_CHUNK]
        value = value * 10 ** len(chunk) + int(chunk)
    return value


def _validate_csv_quoting(text: str, *, file_name: str) -> None:
    """Require RFC 4180 framing: quotes only delimit whole quoted cells.

    `csv.reader(strict=True)` reports unterminated quotes but silently accepts a
    bare quote inside an unquoted cell. Walk the text once, tracking whether a
    cell starts with a quote, so every `"` is either a cell delimiter, an
    escaped `""` or part of nothing at all.
    """
    index = 0
    length = len(text)
    at_field_start = True
    while index < length:
        char = text[index]
        if at_field_start and char == '"':
            index += 1
            while True:
                if index >= length:
                    raise SourceStructureError(file_name, "invalid CSV quoting")
                char = text[index]
                if char == '"':
                    if index + 1 < length and text[index + 1] == '"':
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            if index < length:
                char = text[index]
                if char == ",":
                    index += 1
                    continue
                if char in "\r\n":
                    index += 2 if char == "\r" and text[index + 1 : index + 2] == "\n" else 1
                    continue
                raise SourceStructureError(file_name, "invalid CSV quoting")
            continue
        at_field_start = False
        if char == '"':
            raise SourceStructureError(file_name, "invalid CSV quoting")
        if char == ",":
            index += 1
            at_field_start = True
            continue
        if char in "\r\n":
            index += 2 if char == "\r" and text[index + 1 : index + 2] == "\n" else 1
            at_field_start = True
            continue
        index += 1


def _parse_strict_csv(
    payload: bytes, *, file_name: str, required_fields: Sequence[str]
) -> list[list[str]]:
    """Decode strict UTF-8 and return the header plus every record.

    Structural failures are rejected before any projection: invalid UTF-8,
    invalid quoting, a missing header, a repeated required header and any
    record whose width differs from the header width.
    """
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise SourceStructureError(file_name, "invalid UTF-8") from error

    _validate_csv_quoting(text, file_name=file_name)

    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        records = list(reader)
    except csv.Error as error:
        raise SourceStructureError(file_name, "invalid CSV quoting") from error

    if not records:
        raise SourceStructureError(file_name, "missing header")

    header = records[0]
    for field in required_fields:
        if header.count(field) != 1:
            raise SourceStructureError(
                file_name, f"required header {field!r} is missing or repeated"
            )

    width = len(header)
    for record in records[1:]:
        if len(record) != width:
            raise SourceStructureError(file_name, "record width does not match the header")
    return records


def _project_records(records: list[list[str]], fields: Sequence[str]) -> list[dict[str, str]]:
    """Map records to the exact allowlisted headers, keeping the raw text."""
    header, rows = records[0], records[1:]
    indexes = {field: header.index(field) for field in fields}
    return [{field: row[indexes[field]] for field in fields} for row in rows]


def _therapeutic_index(
    records: list[dict[str, str]],
) -> dict[str, list[dict[str, str]]]:
    """Index nonblank therapeutic ids; blank lookup ids never match anything."""
    index: dict[str, list[dict[str, str]]] = {}
    for record in records:
        lookup_id = record["Therapeutic ID"].strip()
        if lookup_id:
            index.setdefault(lookup_id, []).append(record)
    return index


def _join_therapeutic(
    clinical: dict[str, str], index: Mapping[str, list[dict[str, str]]]
) -> tuple[dict[str, str] | None, str | None]:
    """Join on the trimmed ADA therapeutic id; repeated ids are ambiguous."""
    lookup_id = clinical["Therapeutic Assessed for ADA ID"].strip()
    if not lookup_id:
        return None, "unmatched"
    matches = index.get(lookup_id)
    if not matches:
        return None, "unmatched"
    if len(matches) > 1:
        return None, "ambiguous"
    return matches[0], None


def _identity(clinical: dict[str, str]) -> tuple[list[str] | None, int | None, str | None]:
    """Derive `cohort_key`, `row_sequence` and `identity_issue`.

    Diagnostic priority is `malformed_id`, then `trial_mismatch`, then
    `missing_ada_target`. The ADA target keeps its original source text.
    """
    row_identifier = clinical["IDC Row identifier"].strip()
    trial_id = clinical["Trial ID"].strip()
    ada_target = clinical["Immunogenicity testing"]

    match = _ROW_IDENTIFIER.fullmatch(row_identifier)
    if match is None:
        return None, None, "malformed_id"
    row_sequence = _parse_row_sequence(match.group(3))
    if match.group(1) != trial_id:
        return None, row_sequence, "trial_mismatch"
    if not ada_target.strip():
        return None, row_sequence, "missing_ada_target"
    return [trial_id, match.group(2), ada_target], row_sequence, None


def _exposure(status: str) -> tuple[str, bool]:
    """Classify the exact exposure status; everything else is excluded."""
    return _EXPOSURE_STATES.get(status, ("excluded", False))


def _expected_digests(expected: Mapping[str, str] | None) -> dict[str, str]:
    """Select the trusted digests for the four runtime inputs."""
    if expected is None:
        return {file_name: FILES[file_name] for file_name in V2_RUNTIME_FILES}
    missing = [file_name for file_name in V2_RUNTIME_FILES if file_name not in expected]
    if missing:
        raise ValueError(f"Missing expected digest for: {', '.join(missing)}")
    return {file_name: expected[file_name] for file_name in V2_RUNTIME_FILES}


def load_snapshot(
    data_dir: str | Path,
    *,
    expected_digests: Mapping[str, str] | None = None,
) -> Snapshot:
    """Verify, parse and project the four v2 runtime inputs.

    `expected_digests` defaults to the trusted manifest. Tests pass digests for
    synthetic bytes so checksum-matched malformed fixtures reach the parser.
    """
    digests = _expected_digests(expected_digests)
    directory = Path(data_dir)
    payloads = {
        file_name: read_verified_bytes(
            directory / file_name, digests[file_name], file_name=file_name
        )
        for file_name in V2_RUNTIME_FILES
    }

    clinical_records = _parse_strict_csv(
        payloads["clinical_trials.csv"],
        file_name="clinical_trials.csv",
        required_fields=CLINICAL_FIELDS,
    )
    therapeutic_records = _parse_strict_csv(
        payloads["therapeutics.csv"],
        file_name="therapeutics.csv",
        required_fields=THERAPEUTIC_FIELDS,
    )
    _parse_strict_csv(
        payloads["controlled_language.csv"],
        file_name="controlled_language.csv",
        required_fields=_CONTROLLED_LANGUAGE_FIELDS,
    )
    _parse_strict_csv(
        payloads["variables_explained.csv"],
        file_name="variables_explained.csv",
        required_fields=_VARIABLES_EXPLAINED_FIELDS,
    )

    clinical_rows = _project_records(clinical_records, CLINICAL_FIELDS)
    therapeutic_rows = _project_records(therapeutic_records, THERAPEUTIC_FIELDS)
    index = _therapeutic_index(therapeutic_rows)

    projected: list[ProjectedRow] = []
    for source_index, clinical in enumerate(clinical_rows, start=1):
        therapeutic, join_issue = _join_therapeutic(clinical, index)
        cohort_key, row_sequence, identity_issue = _identity(clinical)
        exposure, is_exposed = _exposure(clinical["Therapeutic Exposure Status"])
        projected.append(
            ProjectedRow(
                source_index=source_index,
                clinical=clinical,
                therapeutic=therapeutic,
                derived={
                    "cohort_key": cohort_key,
                    "row_sequence": row_sequence,
                    "identity_issue": identity_issue,
                    "exposure": exposure,
                    "is_exposed": is_exposed,
                    "therapeutic_join_issue": join_issue,
                },
            )
        )

    return Snapshot(
        dataset_version=DATASET_VERSION,
        source_commit=PINNED_REF,
        rows=tuple(projected),
    )
