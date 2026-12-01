"""Verified, source-order projection of the pinned IDC data for the v2 contract.

The runtime reads exactly the four files in `ida.idc_manifest.V2_RUNTIME_FILES`.
Original bytes are hashed before decoding, so the verified content is exactly
what the trusted manifest describes; expected digests are never derived from the
supplied files. Verified bytes are then decoded as strict UTF-8 (an optional BOM
is accepted) and parsed as strict CSV.

The projection keeps every source row in file order, including duplicate,
invalid and unselected rows. Diagnostics live in the derived object instead of
removing a row. This module also derives the count diagnostics, the per-partition
selection with exact rational maxima, the Wilson intervals and the reporting and
impact states of spec 002. Metadata packaging and HTTP routing belong to later
slices.

Fractional derived values are exact `decimal.Decimal` numerals rounded half-even
to at most 12 decimal places (or exactly six for Wilson bounds, which keep their
trailing zeros as JSON number tokens). Selection, discrepancy flags and band
counts are decided from exact integers and `fractions.Fraction` values before any
serialization.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction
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

#: ASCII-only full match for patient counts; signs, dots, exponents and Unicode
#: digits are rejected by construction.
_ASCII_INTEGER = re.compile(r"[0-9]+")

#: A finite nonnegative decimal percentage literal, exactly as the spec parses it.
#: The spec restricts ASCII-digit syntax to patient counts, so a decimal result may
#: omit its leading zero (`.5`).
_DECIMAL_PERCENT = re.compile(r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)")

#: A reported quantitative titer: a nonnegative number, optionally censored.
_TITER_RESULT = re.compile(r"(?:[<>≤≥]\s*)?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)")

#: Two-sided 95% standard-normal quantile fixed by the spec, kept exact.
_WILSON_Z = Decimal("1.959963984540054")

#: Baseline Wilson precision; the actual precision grows with the count size.
_WILSON_PRECISION = 60

#: Strict discrepancy boundary in percentage points, compared exactly.
_HALF_PERCENTAGE_POINT = Fraction(1, 2)

#: Explicit non-result markers, after trimming and case-folding.
_MISSING_MARKERS = frozenset({"", "not reported", "not tested"})

#: Owner-confirmed (IDC row identifier, impact field, exact original text) triples.
_IMPACT_EXCEPTIONS = frozenset(
    {
        (
            "CT0684_A1_001",
            "ADA interpreted to impact PK",
            "antibodies to infliximab was associated with low serum infliximab "
            "concentrations over time and undetectable steady-state trough "
            "concentrations at week 22",
        ),
        (
            "CT0714_A1_001",
            "ADA interpreted to impact PK",
            "In ATI-positive patients, infliximab was rapidly eliminated from the "
            "serum, and had fallen below the limit of quantitation (0.1μg/mL) at the "
            "time of 8 weeks postinfusion",
        ),
        (
            "CT0717_A1_001",
            "ADA interpreted to impact Efficacy",
            "Among patients who achieved PASI 75 at week 10, 39% (20) who were "
            "positive for antibodies to infliximab maintained this response through "
            "week 50 compared with 81% (106) and 96% (22) of antibody-negative and "
            "inconclusive patients, respectively.",
        ),
        (
            "CT0719_A2_001",
            "ADA interpreted to impact PK",
            "Trough levels of patients with  anti-infliximab antibodies were "
            "significantly lower than those without the antibodies",
        ),
    }
)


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


def _parse_ascii_count(raw: str) -> int | None:
    """Parse a trimmed ASCII digit run, or return None for anything else."""
    text = raw.strip()
    if _ASCII_INTEGER.fullmatch(text) is None:
        return None
    return _parse_row_sequence(text)


def _parse_source_percent(raw: str) -> Decimal | None:
    """Parse a finite decimal source percentage in [0, 100] exactly."""
    text = raw.strip()
    if _DECIMAL_PERCENT.fullmatch(text) is None:
        return None
    value = Decimal(text)
    if value > 100:
        return None
    return value


def _decimal_from_scaled(scaled: int, places: int) -> Decimal:
    """Render `scaled / 10**places` exactly, independent of the ambient context.

    The exponent is replaced on the exact decimal tuple, so neither the ambient
    precision nor CPython's int-to-string conversion limit applies: the integer
    is never rendered as text, keeping valid counts beyond the default limit.
    """
    sign, digits, exponent = Decimal(scaled).as_tuple()
    return Decimal((sign, digits, exponent - places))


def _fraction_to_decimal(value: Fraction) -> Decimal:
    """Render an exact fraction without double rounding.

    Terminating fractions are emitted exactly, however many decimal places they
    need. Nonterminating fractions are rounded half-even once, directly from the
    exact numerator and denominator, to at most 12 decimal places.
    """
    numerator, denominator = value.numerator, value.denominator
    residual = denominator
    twos = fives = 0
    while residual % 2 == 0:
        residual //= 2
        twos += 1
    while residual % 5 == 0:
        residual //= 5
        fives += 1
    if residual == 1:
        places = max(twos, fives)
        return _decimal_from_scaled(numerator * (10**places // denominator), places)

    places = 12
    scaled_numerator = numerator * 10**places
    sign = -1 if scaled_numerator < 0 else 1
    magnitude = abs(scaled_numerator)
    quotient, remainder = divmod(magnitude, denominator)
    twice_remainder = 2 * remainder
    if twice_remainder > denominator or (twice_remainder == denominator and quotient % 2 == 1):
        quotient += 1
    return _decimal_from_scaled(sign * quotient, places)


def _six_places(value: Decimal) -> Decimal:
    """Render a Wilson bound with exactly six decimal places, half-even."""
    return value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_EVEN)


def _decimal_digit_count(value: int) -> int:
    """Approximate the decimal digit count without a process-wide string limit."""
    if value <= 0:
        return 1
    return (value.bit_length() * 30103) // 100000 + 1


def _wilson_interval(x: int, n: int, precision: int) -> tuple[Decimal, Decimal]:
    """Two-sided 95% Wilson score interval in percent at a given precision.

    The interval is computed from bounded ratios in `Decimal`, so arbitrarily
    large valid ASCII counts never overflow a float conversion.
    """
    with localcontext() as context:
        context.prec = precision
        z = _WILSON_Z
        denominator_count = Decimal(n)
        proportion = Decimal(x) / denominator_count
        z_squared = z * z
        denominator = 1 + z_squared / denominator_count
        center = (proportion + z_squared / (2 * denominator_count)) / denominator
        variance = proportion * (1 - proportion) / denominator_count + z_squared / (
            4 * denominator_count * denominator_count
        )
        margin = z * variance.sqrt() / denominator
        lower = max(Decimal(0), 100 * (center - margin))
        upper = min(Decimal(100), 100 * (center + margin))
        return lower, upper


def _wilson_percent(x: int, n: int) -> tuple[Decimal, Decimal] | None:
    """Two-sided 95% Wilson score interval in percent, or None if unusable.

    Precision tracks the input size so the interval width survives far below one
    percentage point even for very large counts, and the six-place rounding is
    only accepted once two successive precisions agree. This resolves a bound
    that straddles a rounding midpoint instead of collapsing both endpoints.
    """
    if n <= 0 or x < 0 or x > n:
        return None
    precision = max(_WILSON_PRECISION, _decimal_digit_count(n) + 80)
    rounded: tuple[Decimal, Decimal] | None = None
    for _ in range(5):
        lower, upper = _wilson_interval(x, n, precision)
        with localcontext() as context:
            context.prec = precision
            candidate = (_six_places(lower), _six_places(upper))
        if candidate == rounded:
            return candidate
        rounded = candidate
        precision *= 2
    return rounded


def _ada_counts(
    denominator_raw: str, numerator_raw: str
) -> tuple[bool, int | None, int | None, str | None]:
    """Derive the ADA denominator/numerator diagnostics.

    Missing denominator -> `missing_n`; malformed or nonpositive denominator ->
    `invalid_n`; otherwise a missing numerator -> `missing_x` and a malformed or
    out-of-range numerator -> `invalid_x`. A valid denominator is retained when
    only the numerator fails.
    """
    has_n = bool(denominator_raw.strip())
    if not has_n:
        return False, None, None, "missing_n"
    n = _parse_ascii_count(denominator_raw)
    if n is None or n <= 0:
        return True, None, None, "invalid_n"
    if not numerator_raw.strip():
        return True, n, None, "missing_x"
    x = _parse_ascii_count(numerator_raw)
    if x is None or x > n:
        return True, n, None, "invalid_x"
    return True, n, x, None


def _assay_reporting(raw: str) -> str:
    """Classify the assay description: reported, not_reported or not_tested."""
    text = raw.strip().casefold()
    if text in {"", "not reported"}:
        return "not_reported"
    if text == "not tested":
        return "not_tested"
    return "reported"


def _nab_reporting(clinical: Mapping[str, str]) -> str:
    """Classify NAb evidence; a recorded result takes precedence.

    A valid count pair is reported, and a numeric zero numerator over a positive
    denominator is `zero_positive`. A valid quantitative frequency or an explicit
    `Yes`/`No` detection is reported but never `zero_positive`. Only then do the
    explicit `Not tested` and `Not reported` markers apply.
    """
    _, _, x, issue = _ada_counts(
        clinical["Number of patients analyzed for nADA"],
        clinical["Number of patients with nADAs"],
    )
    if issue is None:
        return "zero_positive" if x == 0 else "reported"
    if _parse_source_percent(clinical["Frequency nADA+ patients reported"]) is not None:
        return "reported"
    detection = clinical["nADAs detected"].strip().casefold()
    frequency = clinical["Frequency nADA+ patients reported"].strip().casefold()
    if detection in {"yes", "no"}:
        return "reported"
    if "not tested" in (detection, frequency):
        return "not_tested"
    return "not_reported"


def _has_titer(clinical: Mapping[str, str]) -> bool:
    """A titer is reported for a numeric or censored result, never a denominator."""
    return any(
        _TITER_RESULT.fullmatch(clinical[field].strip()) is not None
        for field in ("Average ADA titers", "Average nADA's titers")
    )


def _has_free_text(raw: str) -> bool:
    """Presence of free text, excluding explicit missing and untested markers."""
    return raw.strip().casefold() not in _MISSING_MARKERS


def _impact_state(clinical: Mapping[str, str], field: str) -> str:
    """Map an impact field to its four-state classification.

    The owner-confirmed exceptions match the row identifier, the named field and
    the exact original text; everything else is classified from trimmed,
    case-folded text.
    """
    raw = clinical[field]
    if (clinical["IDC Row identifier"].strip(), field, raw) in _IMPACT_EXCEPTIONS:
        return "documented"
    text = raw.strip().casefold()
    if text in {"", "not reported"}:
        return "not_reported"
    if text == "yes":
        return "documented"
    if text == "no":
        return "investigated_without_effect"
    return "inconclusive"


def _routed_derived(clinical: Mapping[str, str], join_issue: str | None) -> dict[str, object]:
    """Build the row-local derived values before selection is known."""
    cohort_key, row_sequence, identity_issue = _identity(dict(clinical))
    exposure, is_exposed = _exposure(clinical["Therapeutic Exposure Status"])
    has_ada_n, ada_n, ada_x, count_issue = _ada_counts(
        clinical["Number of Patients analyzed for ADA"],
        clinical["Number of ADA+ patients"],
    )
    source_percent = _parse_source_percent(clinical["Frequency of ADA+ patients"])

    ada_rate: Decimal | None = None
    discrepancy: Decimal | None = None
    discrepancy_flag: bool | None = None
    wilson: list[Decimal] | None = None
    if count_issue is None:
        assert isinstance(ada_n, int)
        assert isinstance(ada_x, int)
        exact_rate = Fraction(100 * ada_x, ada_n)
        ada_rate = _fraction_to_decimal(exact_rate)
        if source_percent is not None:
            exact_difference = abs(exact_rate - Fraction(source_percent))
            discrepancy = _fraction_to_decimal(exact_difference)
            discrepancy_flag = exact_difference > _HALF_PERCENTAGE_POINT
        bounds = _wilson_percent(ada_x, ada_n)
        assert bounds is not None
        wilson = [bounds[0], bounds[1]]

    assay_state = _assay_reporting(clinical["ADA detection assay used"])
    nab_state = _nab_reporting(clinical)
    return {
        "cohort_key": cohort_key,
        "row_sequence": row_sequence,
        "identity_issue": identity_issue,
        "exposure": exposure,
        "is_exposed": is_exposed,
        "has_ada_n": has_ada_n,
        "ada_n": ada_n,
        "ada_x": ada_x,
        "ada_rate_percent": ada_rate,
        "source_ada_percent": source_percent,
        "ada_discrepancy_pp": discrepancy,
        "ada_discrepancy_flag": discrepancy_flag,
        "count_issue": count_issue,
        "selected_timepoint": False,
        "wilson95": wilson,
        "cohort_wilson95": None,
        "has_assay_description": assay_state == "reported",
        "has_nab": nab_state in {"reported", "zero_positive"},
        "has_titer": _has_titer(clinical),
        "assay_reporting": assay_state,
        "nab_reporting": nab_state,
        "therapeutic_join_issue": join_issue,
        "pk_impact": _impact_state(clinical, "ADA interpreted to impact PK"),
        "efficacy_impact": _impact_state(clinical, "ADA interpreted to impact Efficacy"),
    }


def _ranks_above(
    candidate: tuple[dict[str, object], int], current: tuple[dict[str, object], int]
) -> bool:
    """True if the candidate wins the count-first selection ordering.

    Highest exact x/n by cross-multiplication, then larger n, then lower parsed
    row sequence, then earlier source order. Wilson bounds never participate.
    """
    candidate_row, candidate_index = candidate
    current_row, current_index = current
    candidate_x = candidate_row["ada_x"]
    candidate_n = candidate_row["ada_n"]
    current_x = current_row["ada_x"]
    current_n = current_row["ada_n"]
    assert isinstance(candidate_x, int)
    assert isinstance(candidate_n, int)
    assert isinstance(current_x, int)
    assert isinstance(current_n, int)
    left = candidate_x * current_n
    right = current_x * candidate_n
    if left != right:
        return left > right
    if candidate_n != current_n:
        return candidate_n > current_n
    candidate_sequence = candidate_row["row_sequence"]
    current_sequence = current_row["row_sequence"]
    assert isinstance(candidate_sequence, int)
    assert isinstance(current_sequence, int)
    if candidate_sequence != current_sequence:
        return candidate_sequence < current_sequence
    return candidate_index < current_index


def _select_timepoints(derived_rows: Sequence[dict[str, object]]) -> None:
    """Mark one selected row per valid key and exposure partition, in place."""
    winners: dict[tuple[str, tuple[str, ...]], int] = {}
    for index, derived in enumerate(derived_rows):
        if derived["count_issue"] is not None:
            continue
        key = derived["cohort_key"]
        exposure = derived["exposure"]
        if not isinstance(key, list) or exposure not in {"exposed", "naive"}:
            continue
        group = (str(exposure), tuple(key))
        current = winners.get(group)
        if current is None or _ranks_above((derived, index), (derived_rows[current], current)):
            winners[group] = index
    for index in winners.values():
        derived_rows[index]["selected_timepoint"] = True
        derived_rows[index]["cohort_wilson95"] = derived_rows[index]["wilson95"]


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
    derived_rows: list[dict[str, object]] = []
    therapeutics: list[dict[str, str] | None] = []
    for clinical in clinical_rows:
        therapeutic, join_issue = _join_therapeutic(clinical, index)
        therapeutics.append(therapeutic)
        derived_rows.append(_routed_derived(clinical, join_issue))

    _select_timepoints(derived_rows)

    for source_index, (clinical, therapeutic, derived) in enumerate(
        zip(clinical_rows, therapeutics, derived_rows, strict=True),
        start=1,
    ):
        projected.append(
            ProjectedRow(
                source_index=source_index,
                clinical=clinical,
                therapeutic=therapeutic,
                derived=derived,
            )
        )

    return Snapshot(
        dataset_version=DATASET_VERSION,
        source_commit=PINNED_REF,
        rows=tuple(projected),
    )


def _selected_group_counts(rows: Sequence[ProjectedRow]) -> dict[str, int]:
    """Aggregate one exposure partition of selected rows for the metadata counts."""
    trials = {row.clinical["Trial ID"].strip() for row in rows if row.clinical["Trial ID"].strip()}
    inns = {
        row.clinical["Molecule Assessed for ADA INN Name"].strip()
        for row in rows
        if row.clinical["Molecule Assessed for ADA INN Name"].strip()
    }
    return {
        "cohorts": len(rows),
        "distinct_trials": len(trials),
        "distinct_inns": len(inns),
        "sum_ada_n": sum(
            row.derived["ada_n"] for row in rows if isinstance(row.derived["ada_n"], int)
        ),
        "with_assay_description": sum(bool(row.derived["has_assay_description"]) for row in rows),
        "with_nab": sum(bool(row.derived["has_nab"]) for row in rows),
        "with_titer": sum(bool(row.derived["has_titer"]) for row in rows),
        "with_assay_sensitivity": sum(
            _has_free_text(row.clinical["ADA assay sensitivity or calculation"]) for row in rows
        ),
        "with_pk_impact": sum(row.derived["pk_impact"] != "not_reported" for row in rows),
        "with_efficacy_impact": sum(
            row.derived["efficacy_impact"] != "not_reported" for row in rows
        ),
        "with_hypersensitivity": sum(
            _has_free_text(
                row.clinical[
                    "Frequency of patients with hypersensitivity or injection site reactions"
                ]
            )
            for row in rows
        ),
    }


def compute_counts(snapshot: Snapshot) -> dict[str, object]:
    """Derive the v2 metadata counts from one verified snapshot (AC6 inputs).

    Every value is derived from the same snapshot. Discrepancy bands use exact
    rational rates and only count exposed rows with a valid pair and a parseable
    source percentage; unparseable values are never counted as zero.
    """
    rows = snapshot.rows
    by_exposure = {"exposed": 0, "naive": 0, "excluded": 0}
    exposed_issues = {"missing_n": 0, "invalid_n": 0, "missing_x": 0, "invalid_x": 0}
    invalid_identity = {"exposed": 0, "naive": 0, "excluded": 0}
    discrepancies = {"over_0_5_through_2_pp": 0, "over_2_pp": 0}

    for row in rows:
        derived = row.derived
        exposure = str(derived["exposure"])
        by_exposure[exposure] += 1
        if derived["identity_issue"] is not None:
            invalid_identity[exposure] += 1
        if exposure != "exposed":
            continue
        count_issue = derived["count_issue"]
        if count_issue is not None:
            exposed_issues[str(count_issue)] += 1
            continue
        ada_n = derived["ada_n"]
        ada_x = derived["ada_x"]
        assert isinstance(ada_n, int)
        assert isinstance(ada_x, int)
        source = _parse_source_percent(row.clinical["Frequency of ADA+ patients"])
        if source is None:
            continue
        difference = abs(Fraction(100 * ada_x, ada_n) - Fraction(source))
        if difference > 2:
            discrepancies["over_2_pp"] += 1
        elif difference > _HALF_PERCENTAGE_POINT:
            discrepancies["over_0_5_through_2_pp"] += 1

    selected_exposed = [
        row
        for row in rows
        if row.derived["selected_timepoint"] and row.derived["exposure"] == "exposed"
    ]
    selected_naive = [
        row
        for row in rows
        if row.derived["selected_timepoint"] and row.derived["exposure"] == "naive"
    ]
    return {
        "source_rows": len(rows),
        "rows_with_ada_n": sum(bool(row.derived["has_ada_n"]) for row in rows),
        "rows_by_exposure": by_exposure,
        "exposed_count_issue_rows": exposed_issues,
        "invalid_identity_rows_by_exposure": invalid_identity,
        "selected_exposed": _selected_group_counts(selected_exposed),
        "selected_naive": _selected_group_counts(selected_naive),
        "source_discrepancies_exposed": discrepancies,
    }
