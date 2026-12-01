"""Tests for the verified v2 data projection (spec 002, slice 1).

Every test builds its own synthetic CSV files under `tmp_path`; no test reads
`data/idc/` or the network. Expected digests are supplied for the synthetic
bytes, so a malformed fixture reaches the structural parser exactly like a
checksum-matched tampered source would.
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import io
import sys
from collections.abc import Iterator
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

from ida.data_v2 import (
    CLINICAL_CONTEXT_NOTICE,
    CONTRACT_VERSION,
    DOI,
    LICENSE,
    Snapshot,
    SourceStructureError,
    SourceVerificationError,
    _fraction_to_decimal,
    compute_counts,
    dumps_json,
    load_snapshot,
    metadata_payload,
)
from ida.idc_manifest import PINNED_REF, V2_RUNTIME_FILES

#: The spec's clinical allowlist, written out independently of the implementation
#: so a missing or added field fails the projection test.
CLINICAL_FIELDS = [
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
]

#: The spec's joined therapeutic allowlist, independent of the implementation.
THERAPEUTIC_FIELDS = [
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
]

CONTROLLED_FIELDS = ["Table", "Column Header", "Allowed Value", "Value Order"]
VARIABLES_FIELDS = ["Table", "Column Header", "Explanation"]


def _clinical(**overrides: str) -> dict[str, str]:
    """A complete clinical row; only identity, exposure and join fields are set."""
    values = dict.fromkeys(CLINICAL_FIELDS, "")
    values.update(
        {
            "Trial ID": "CT0001",
            "IDC Row identifier": "CT0001_A1_001",
            "Immunogenicity testing": "Anti-Testmab Antibodies",
            "Therapeutic Assessed for ADA ID": "T1",
            "Therapeutic Exposure Status": "Therapeutic Exposed",
        }
    )
    values.update(overrides)
    return values


def _therapeutic(**overrides: str) -> dict[str, str]:
    """A complete therapeutic row with the id used by the default clinical row."""
    values = dict.fromkeys(THERAPEUTIC_FIELDS, "")
    values["Therapeutic ID"] = "T1"
    values.update(overrides)
    return values


def _csv_bytes(fields: list[str], records: list[list[str]]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(fields)
    writer.writerows(records)
    return buffer.getvalue().encode("utf-8")


def _write_records(path: Path, fields: list[str], records: list[dict[str, str]]) -> None:
    rows = [[record[field] for field in fields] for record in records]
    path.write_bytes(_csv_bytes(fields, rows))


def _write_dataset(
    tmp_path: Path,
    *,
    clinical: list[dict[str, str]] | None = None,
    therapeutic: list[dict[str, str]] | None = None,
) -> None:
    """Write the four required inputs as small, structurally valid CSV files."""
    clinical = [_clinical()] if clinical is None else clinical
    therapeutic = [_therapeutic()] if therapeutic is None else therapeutic
    _write_records(tmp_path / "clinical_trials.csv", CLINICAL_FIELDS, clinical)
    _write_records(tmp_path / "therapeutics.csv", THERAPEUTIC_FIELDS, therapeutic)
    _write_records(
        tmp_path / "controlled_language.csv",
        CONTROLLED_FIELDS,
        [
            {
                "Table": "clinical_trials",
                "Column Header": "Trial ID",
                "Allowed Value": "CT0001",
                "Value Order": "1",
            }
        ],
    )
    _write_records(
        tmp_path / "variables_explained.csv",
        VARIABLES_FIELDS,
        [
            {
                "Table": "clinical_trials",
                "Column Header": "Trial ID",
                "Explanation": "Trial identifier.",
            }
        ],
    )


def _expected_digests(tmp_path: Path) -> dict[str, str]:
    """Digest the current bytes of every runtime input, as a tamper would."""
    return {
        name: hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()
        for name in V2_RUNTIME_FILES
    }


def _load(tmp_path: Path) -> Snapshot:
    """Load the dataset currently on disk, with checksum-matched digests."""
    return load_snapshot(tmp_path, expected_digests=_expected_digests(tmp_path))


@contextlib.contextmanager
def _int_string_limit(limit: int | None) -> Iterator[None]:
    """Apply a supported CPython int-string conversion limit for one test."""
    if limit is None:
        yield
        return
    original = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(limit)
    try:
        yield
    finally:
        sys.set_int_max_str_digits(original)


def test_snapshot_projects_allowlisted_fields_in_source_order(tmp_path: Path) -> None:
    """AC2: every allowlisted field is projected verbatim, in file order."""
    first = _clinical(
        **{
            "IDC Row identifier": "CT0001_A2_007",
            "Molecule Assessed for ADA INN Name": "  Testmab  ",
            "Dosing Description": "None",
            "Disease Indication Description": "line one\nline two",
        }
    )
    second = _clinical(**{"IDC Row identifier": "CT0001_A1_001"})
    _write_dataset(
        tmp_path,
        clinical=[first, second],
        therapeutic=[_therapeutic(**{"Species": "  Human  "})],
    )

    snapshot = _load(tmp_path)

    assert snapshot.dataset_version == "1.0.0"
    assert snapshot.source_commit == PINNED_REF
    assert len(snapshot.rows) == 2
    assert [row.source_index for row in snapshot.rows] == [1, 2]
    assert [row.clinical["IDC Row identifier"] for row in snapshot.rows] == [
        "CT0001_A2_007",
        "CT0001_A1_001",
    ]
    assert list(snapshot.rows[0].clinical) == list(CLINICAL_FIELDS)
    assert snapshot.rows[0].clinical["Molecule Assessed for ADA INN Name"] == "  Testmab  "
    assert snapshot.rows[0].clinical["Dosing Description"] == "None"
    assert snapshot.rows[0].clinical["Disease Indication Description"] == "line one\nline two"
    assert snapshot.rows[0].clinical["Manually Audited"] == ""
    assert snapshot.rows[0].therapeutic is not None
    assert list(snapshot.rows[0].therapeutic) == list(THERAPEUTIC_FIELDS)
    assert snapshot.rows[0].therapeutic["Therapeutic ID"] == "T1"
    assert snapshot.rows[0].therapeutic["Species"] == "  Human  "


def test_projection_drops_source_columns_outside_the_allowlist(tmp_path: Path) -> None:
    """AC2: extra source columns are dropped, not passed through to the projection."""
    _write_dataset(tmp_path)
    clinical_fields = [*CLINICAL_FIELDS, "Clinical Sentinel"]
    _write_records(
        tmp_path / "clinical_trials.csv",
        clinical_fields,
        [{**_clinical(), "Clinical Sentinel": "CLINICAL-SENTINEL"}],
    )
    therapeutic_fields = [*THERAPEUTIC_FIELDS, "Therapeutic Sentinel"]
    _write_records(
        tmp_path / "therapeutics.csv",
        therapeutic_fields,
        [{**_therapeutic(), "Therapeutic Sentinel": "THERAPEUTIC-SENTINEL"}],
    )

    row = _load(tmp_path).rows[0]

    assert list(row.clinical) == CLINICAL_FIELDS
    assert "CLINICAL-SENTINEL" not in row.clinical.values()
    assert row.therapeutic is not None
    assert list(row.therapeutic) == THERAPEUTIC_FIELDS
    assert "THERAPEUTIC-SENTINEL" not in row.therapeutic.values()


def test_derived_object_exposes_identity_and_exposure_keys(tmp_path: Path) -> None:
    """AC2/AC3/AC4/AC5: every derived key is present with its default state."""
    _write_dataset(tmp_path)

    row = _load(tmp_path).rows[0]

    assert list(row.derived) == [
        "cohort_key",
        "row_sequence",
        "identity_issue",
        "exposure",
        "is_exposed",
        "has_ada_n",
        "ada_n",
        "ada_x",
        "ada_rate_percent",
        "source_ada_percent",
        "ada_discrepancy_pp",
        "ada_discrepancy_flag",
        "count_issue",
        "selected_timepoint",
        "wilson95",
        "cohort_wilson95",
        "has_assay_description",
        "has_nab",
        "has_titer",
        "assay_reporting",
        "nab_reporting",
        "therapeutic_join_issue",
        "pk_impact",
        "efficacy_impact",
    ]
    assert row.derived == {
        "cohort_key": ["CT0001", "A1", "Anti-Testmab Antibodies"],
        "row_sequence": 1,
        "identity_issue": None,
        "exposure": "exposed",
        "is_exposed": True,
        "has_ada_n": False,
        "ada_n": None,
        "ada_x": None,
        "ada_rate_percent": None,
        "source_ada_percent": None,
        "ada_discrepancy_pp": None,
        "ada_discrepancy_flag": None,
        "count_issue": "missing_n",
        "selected_timepoint": False,
        "wilson95": None,
        "cohort_wilson95": None,
        "has_assay_description": False,
        "has_nab": False,
        "has_titer": False,
        "assay_reporting": "not_reported",
        "nab_reporting": "not_reported",
        "therapeutic_join_issue": None,
        "pk_impact": "not_reported",
        "efficacy_impact": "not_reported",
    }


@pytest.mark.parametrize(
    ("overrides", "expected_key", "expected_sequence", "expected_issue"),
    [
        ({}, ["CT0001", "A1", "Anti-Testmab Antibodies"], 1, None),
        (
            {"IDC Row identifier": "  CT0001_A12_003  ", "Trial ID": "  CT0001  "},
            ["CT0001", "A12", "Anti-Testmab Antibodies"],
            3,
            None,
        ),
        ({"Trial ID": "CT0002"}, None, 1, "trial_mismatch"),
        ({"IDC Row identifier": "CT0001-A1-001"}, None, None, "malformed_id"),
        ({"IDC Row identifier": "ct0001_A1_001"}, None, None, "malformed_id"),
        ({"IDC Row identifier": "CT0001_A1_001x"}, None, None, "malformed_id"),
        ({"Immunogenicity testing": "   "}, None, 1, "missing_ada_target"),
        (
            {"IDC Row identifier": "broken", "Trial ID": "CT0002", "Immunogenicity testing": ""},
            None,
            None,
            "malformed_id",
        ),
        ({"Trial ID": "CT0002", "Immunogenicity testing": ""}, None, 1, "trial_mismatch"),
    ],
)
def test_identity_rules(
    tmp_path: Path,
    overrides: dict[str, str],
    expected_key: list[str] | None,
    expected_sequence: int | None,
    expected_issue: str | None,
) -> None:
    """AC3: keys, row sequence and the documented diagnostic priority."""
    _write_dataset(tmp_path, clinical=[_clinical(**overrides)])

    derived = _load(tmp_path).rows[0].derived

    assert derived["cohort_key"] == expected_key
    assert derived["row_sequence"] == expected_sequence
    assert derived["identity_issue"] == expected_issue


def test_identity_keys_distinguish_targets_and_parsed_arms(tmp_path: Path) -> None:
    """AC3: repeated arm descriptions never merge rows with distinct keys.

    The arm comes from the row identifier, not the free-text description, and
    the ADA target joins the key, so rows that only differ by target or parsed
    arm stay distinct and all of them survive projection.
    """
    _write_dataset(
        tmp_path,
        clinical=[
            _clinical(
                **{
                    "IDC Row identifier": "CT0001_A1_001",
                    "Trial Arm Description": "Arm Z free text",
                    "Immunogenicity testing": "Anti-Alpha Antibodies",
                }
            ),
            _clinical(
                **{
                    "IDC Row identifier": "CT0001_A1_002",
                    "Trial Arm Description": "Arm Z free text",
                    "Immunogenicity testing": "Anti-Beta Antibodies",
                }
            ),
            _clinical(
                **{
                    "IDC Row identifier": "CT0001_A2_003",
                    "Trial Arm Description": "Arm Z free text",
                    "Immunogenicity testing": "Anti-Alpha Antibodies",
                }
            ),
        ],
    )

    rows = _load(tmp_path).rows

    keys = [row.derived["cohort_key"] for row in rows]
    assert keys == [
        ["CT0001", "A1", "Anti-Alpha Antibodies"],
        ["CT0001", "A1", "Anti-Beta Antibodies"],
        ["CT0001", "A2", "Anti-Alpha Antibodies"],
    ]
    assert keys[0] != keys[1]
    assert keys[0] != keys[2]
    assert keys[1] != keys[2]
    assert [row.source_index for row in rows] == [1, 2, 3]
    assert [row.derived["identity_issue"] for row in rows] == [None, None, None]


def test_identity_uses_the_parsed_arm_and_preserves_ada_target_text(tmp_path: Path) -> None:
    """AC3: the arm comes from the row id; the ADA target keeps its source text."""
    _write_dataset(
        tmp_path,
        clinical=[
            _clinical(
                **{
                    "IDC Row identifier": "CT0001_A3_004",
                    "Trial Arm Description": "Arm Z free text",
                    "Immunogenicity testing": "  Anti-Testmab Antibodies  ",
                }
            )
        ],
    )

    derived = _load(tmp_path).rows[0].derived

    assert derived["cohort_key"] == ["CT0001", "A3", "  Anti-Testmab Antibodies  "]
    assert derived["row_sequence"] == 4
    assert derived["identity_issue"] is None


@pytest.mark.parametrize("int_limit", [None, 640])
def test_long_digit_row_sequence_does_not_abort_the_projection(
    tmp_path: Path, int_limit: int | None
) -> None:
    """AC3: an arbitrary-length digit sequence parses as an integer, rows retained.

    Runs once at the interpreter default and once at CPython's minimum supported
    nonzero int-string limit, so the conversion cannot silently depend on it.
    """
    leading_zero = "0" * 4999 + "7"
    long_value = "1" + "0" * 4999
    clinical = [
        _clinical(**{"IDC Row identifier": f"CT0001_A1_{leading_zero}"}),
        _clinical(**{"IDC Row identifier": f"CT0001_A2_{long_value}"}),
        _clinical(**{"IDC Row identifier": "CT0001_A1_001"}),
    ]
    _write_dataset(tmp_path, clinical=clinical)

    with _int_string_limit(int_limit):
        rows = _load(tmp_path).rows

    assert len(rows) == 3
    assert [row.derived["row_sequence"] for row in rows] == [7, 10**4999, 1]
    assert [row.derived["identity_issue"] for row in rows] == [None, None, None]
    assert [row.derived["cohort_key"] for row in rows] == [
        ["CT0001", "A1", "Anti-Testmab Antibodies"],
        ["CT0001", "A2", "Anti-Testmab Antibodies"],
        ["CT0001", "A1", "Anti-Testmab Antibodies"],
    ]


@pytest.mark.parametrize(
    ("status", "expected_state", "expected_exposed"),
    [
        ("Therapeutic Exposed", "exposed", True),
        ("Therapeutic Naive", "naive", False),
        ("Therapeutic Naïve", "naive", False),
        ("", "excluded", False),
        ("Unknown status", "excluded", False),
        ("therapeutic exposed", "excluded", False),
    ],
)
def test_exposure_partition(
    tmp_path: Path, status: str, expected_state: str, expected_exposed: bool
) -> None:
    """AC3: exact exposed/naive spellings; every other value is excluded."""
    _write_dataset(tmp_path, clinical=[_clinical(**{"Therapeutic Exposure Status": status})])

    derived = _load(tmp_path).rows[0].derived

    assert derived["exposure"] == expected_state
    assert derived["is_exposed"] is expected_exposed


def test_join_matches_one_therapeutic_on_the_trimmed_identifier(tmp_path: Path) -> None:
    """AC2: the join trims surrounding whitespace and keeps the source record."""
    _write_dataset(
        tmp_path,
        clinical=[_clinical(**{"Therapeutic Assessed for ADA ID": " T1 "})],
        therapeutic=[_therapeutic(**{"Species": "Human", "FDA approved": "Yes"})],
    )

    row = _load(tmp_path).rows[0]

    assert row.therapeutic == {
        **_therapeutic(**{"Species": "Human", "FDA approved": "Yes"}),
    }
    assert row.derived["therapeutic_join_issue"] is None


def test_join_reports_unmatched_for_blank_missing_and_case_mismatched_ids(tmp_path: Path) -> None:
    """AC2: blank, unknown and case-mismatched identifiers are unmatched."""
    clinical = [
        _clinical(**{"IDC Row identifier": "CT0001_A1_001", "Therapeutic Assessed for ADA ID": ""}),
        _clinical(
            **{"IDC Row identifier": "CT0001_A1_002", "Therapeutic Assessed for ADA ID": "T404"}
        ),
        _clinical(
            **{"IDC Row identifier": "CT0001_A1_003", "Therapeutic Assessed for ADA ID": "t1"}
        ),
    ]
    _write_dataset(tmp_path, clinical=clinical, therapeutic=[_therapeutic()])

    rows = _load(tmp_path).rows

    assert [row.therapeutic for row in rows] == [None, None, None]
    assert [row.derived["therapeutic_join_issue"] for row in rows] == [
        "unmatched",
        "unmatched",
        "unmatched",
    ]


def test_join_reports_ambiguous_for_repeated_nonblank_ids(tmp_path: Path) -> None:
    """AC2: a repeated therapeutic id is ambiguous even when records are identical."""
    _write_dataset(tmp_path, therapeutic=[_therapeutic(), _therapeutic()])

    row = _load(tmp_path).rows[0]

    assert row.therapeutic is None
    assert row.derived["therapeutic_join_issue"] == "ambiguous"


def test_join_ignores_blank_therapeutic_lookup_ids(tmp_path: Path) -> None:
    """AC2: blank lookup ids never match and never make a row ambiguous."""
    _write_dataset(
        tmp_path,
        clinical=[_clinical(**{"Therapeutic Assessed for ADA ID": "   "})],
        therapeutic=[_therapeutic(**{"Therapeutic ID": "   "})],
    )

    row = _load(tmp_path).rows[0]

    assert row.therapeutic is None
    assert row.derived["therapeutic_join_issue"] == "unmatched"


def test_join_never_falls_back_to_inn_or_trade_name(tmp_path: Path) -> None:
    """AC2: only the ADA therapeutic id joins, never a name column.

    The INN name and trade name both exist as possible therapeutic lookup ids,
    so a fallback join would find a record; the row's actual ADA id is unmatched
    and must stay null with an `unmatched` diagnostic.
    """
    _write_dataset(
        tmp_path,
        clinical=[
            _clinical(
                **{
                    "Therapeutic Assessed for ADA ID": "T404",
                    "Molecule Assessed for ADA INN Name": "Testmab",
                    "Therapeutic Assessed for ADA Trade name": "Testbrand",
                }
            )
        ],
        therapeutic=[
            _therapeutic(**{"Therapeutic ID": "Testmab"}),
            _therapeutic(**{"Therapeutic ID": "Testbrand"}),
        ],
    )

    row = _load(tmp_path).rows[0]

    assert row.therapeutic is None
    assert row.derived["therapeutic_join_issue"] == "unmatched"


def test_snapshot_retains_duplicate_invalid_and_excluded_rows_in_order(tmp_path: Path) -> None:
    """AC3: no row is removed; duplicates and diagnostics stay in source order."""
    clinical = [
        _clinical(**{"IDC Row identifier": "CT0001_A1_001", "Therapeutic Exposure Status": ""}),
        _clinical(**{"IDC Row identifier": "CT0001_A1_001", "Therapeutic Exposure Status": ""}),
        _clinical(**{"IDC Row identifier": "not-an-id", "Therapeutic Exposure Status": "Other"}),
    ]
    _write_dataset(tmp_path, clinical=clinical)

    rows = _load(tmp_path).rows

    assert len(rows) == 3
    assert [row.source_index for row in rows] == [1, 2, 3]
    assert [row.derived["cohort_key"] for row in rows] == [
        ["CT0001", "A1", "Anti-Testmab Antibodies"],
        ["CT0001", "A1", "Anti-Testmab Antibodies"],
        None,
    ]
    assert [row.derived["exposure"] for row in rows] == ["excluded", "excluded", "excluded"]
    assert [row.derived["identity_issue"] for row in rows] == [None, None, "malformed_id"]


def test_digest_mismatch_is_a_verification_failure(tmp_path: Path) -> None:
    """AC7: expected digests are trusted input, never derived from the files."""
    _write_dataset(tmp_path)
    digests = _expected_digests(tmp_path)
    digests["therapeutics.csv"] = "0" * 64

    with pytest.raises(SourceVerificationError):
        load_snapshot(tmp_path, expected_digests=digests)


@pytest.mark.parametrize("missing", V2_RUNTIME_FILES)
def test_missing_required_input_is_a_verification_failure(tmp_path: Path, missing: str) -> None:
    """AC7: each of the four runtime inputs is independently required."""
    _write_dataset(tmp_path)
    digests = _expected_digests(tmp_path)
    (tmp_path / missing).unlink()

    with pytest.raises(SourceVerificationError) as excinfo:
        load_snapshot(tmp_path, expected_digests=digests)
    assert excinfo.value.file_name == missing


def test_unreadable_input_is_a_verification_failure(tmp_path: Path) -> None:
    """AC7: an unreadable path is a verification failure, not a parser crash."""
    _write_dataset(tmp_path)
    digests = _expected_digests(tmp_path)
    path = tmp_path / "clinical_trials.csv"
    path.unlink()
    path.mkdir()

    with pytest.raises(SourceVerificationError):
        load_snapshot(tmp_path, expected_digests=digests)


def test_expected_digests_must_cover_every_runtime_input(tmp_path: Path) -> None:
    """The verifier refuses an incomplete digest map instead of skipping files."""
    _write_dataset(tmp_path)

    with pytest.raises(ValueError):
        load_snapshot(tmp_path, expected_digests={"clinical_trials.csv": "0" * 64})


def test_reference_and_sequence_files_are_not_required(tmp_path: Path) -> None:
    """AC7: only the four runtime inputs are read, checked or required."""
    _write_dataset(tmp_path)

    assert not (tmp_path / "aggregated_ada_values.csv").exists()
    assert not (tmp_path / "sequences.csv").exists()

    snapshot = _load(tmp_path)

    assert len(snapshot.rows) == 1


def test_invalid_utf8_in_a_checksum_matched_file_is_a_structural_failure(
    tmp_path: Path,
) -> None:
    """AC7: strict UTF-8 is enforced after the digest matched."""
    _write_dataset(tmp_path)
    (tmp_path / "clinical_trials.csv").write_bytes(b"\xff\xfe\x00")

    with pytest.raises(SourceStructureError):
        _load(tmp_path)


def test_short_record_is_a_structural_failure(tmp_path: Path) -> None:
    """AC7: every record width must match the header width."""
    _write_dataset(tmp_path)
    (tmp_path / "clinical_trials.csv").write_bytes(_csv_bytes(CLINICAL_FIELDS, [[""] * 3]))

    with pytest.raises(SourceStructureError):
        _load(tmp_path)


def test_wide_record_is_a_structural_failure(tmp_path: Path) -> None:
    """AC7: an extra cell is a structural failure, not an ignored column."""
    _write_dataset(tmp_path)
    record = [_clinical()[field] for field in CLINICAL_FIELDS] + ["extra"]
    (tmp_path / "clinical_trials.csv").write_bytes(_csv_bytes(CLINICAL_FIELDS, [record]))

    with pytest.raises(SourceStructureError):
        _load(tmp_path)


def test_missing_required_header_is_a_structural_failure(tmp_path: Path) -> None:
    """AC7: every allowlisted clinical header is required exactly once."""
    _write_dataset(tmp_path)
    fields = [field for field in CLINICAL_FIELDS if field != "Trial ID"]
    record = [_clinical()[field] for field in fields]
    (tmp_path / "clinical_trials.csv").write_bytes(_csv_bytes(fields, [record]))

    with pytest.raises(SourceStructureError):
        _load(tmp_path)


def test_repeated_required_header_is_a_structural_failure(tmp_path: Path) -> None:
    """AC7: a duplicate required header is rejected instead of silently resolved."""
    _write_dataset(tmp_path)
    fields = [*CLINICAL_FIELDS, "Trial ID"]
    record = [_clinical()[field] for field in fields]
    (tmp_path / "clinical_trials.csv").write_bytes(_csv_bytes(fields, [record]))

    with pytest.raises(SourceStructureError):
        _load(tmp_path)


def test_invalid_csv_quoting_is_a_structural_failure(tmp_path: Path) -> None:
    """AC7: unparsable quoting is rejected after the digest matched."""
    _write_dataset(tmp_path)
    payload = _csv_bytes(CLINICAL_FIELDS, []) + b'"unterminated\n'
    (tmp_path / "clinical_trials.csv").write_bytes(payload)

    with pytest.raises(SourceStructureError):
        _load(tmp_path)


def test_bare_quote_in_an_unquoted_cell_is_a_structural_failure(tmp_path: Path) -> None:
    """AC7: a bare double quote inside an unquoted cell is invalid CSV framing."""
    _write_dataset(tmp_path)
    record = [_clinical()[field] for field in CLINICAL_FIELDS]
    record[CLINICAL_FIELDS.index("Molecule Assessed for ADA INN Name")] = 'hel"lo'
    payload = _csv_bytes(CLINICAL_FIELDS, []) + (",".join(record) + "\n").encode("utf-8")
    (tmp_path / "clinical_trials.csv").write_bytes(payload)

    with pytest.raises(SourceStructureError):
        _load(tmp_path)


def test_quoted_cell_with_escaped_quotes_is_accepted(tmp_path: Path) -> None:
    """AC7: RFC 4180 escaped quotes inside a quoted cell stay valid."""
    _write_dataset(
        tmp_path,
        clinical=[_clinical(**{"Molecule Assessed for ADA INN Name": 'hel"lo'})],
    )

    row = _load(tmp_path).rows[0]

    assert row.clinical["Molecule Assessed for ADA INN Name"] == 'hel"lo'


def test_missing_metadata_header_is_a_structural_failure(tmp_path: Path) -> None:
    """AC7: the metadata inputs need their documented headers as well."""
    _write_dataset(tmp_path)
    fields = [field for field in CONTROLLED_FIELDS if field != "Value Order"]
    record = {
        "Table": "clinical_trials",
        "Column Header": "Trial ID",
        "Allowed Value": "CT0001",
    }
    _write_records(tmp_path / "controlled_language.csv", fields, [record])

    with pytest.raises(SourceStructureError):
        _load(tmp_path)


def test_invalid_utf8_in_a_metadata_input_is_a_structural_failure(tmp_path: Path) -> None:
    """AC7: every runtime input is decoded strictly, not only the clinical file."""
    _write_dataset(tmp_path)
    (tmp_path / "variables_explained.csv").write_bytes(b"\xff")

    with pytest.raises(SourceStructureError):
        _load(tmp_path)


def test_empty_file_is_a_structural_failure(tmp_path: Path) -> None:
    """AC7: a file without a header cannot be projected."""
    _write_dataset(tmp_path)
    (tmp_path / "clinical_trials.csv").write_bytes(b"")

    with pytest.raises(SourceStructureError):
        _load(tmp_path)


def test_optional_utf8_bom_is_accepted_and_stripped(tmp_path: Path) -> None:
    """AC7: an optional UTF-8 BOM is allowed without leaking into the header."""
    _write_dataset(tmp_path)
    payload = (tmp_path / "clinical_trials.csv").read_bytes()
    (tmp_path / "clinical_trials.csv").write_bytes(b"\xef\xbb\xbf" + payload)

    row = _load(tmp_path).rows[0]

    assert row.clinical["Trial ID"] == "CT0001"


def test_a_failed_load_is_not_cached_and_a_repaired_source_succeeds(tmp_path: Path) -> None:
    """AC7: failure is not cached; the next call parses the repaired source."""
    _write_dataset(tmp_path)
    digests = _expected_digests(tmp_path)
    (tmp_path / "clinical_trials.csv").write_bytes(b"\xff")
    with pytest.raises(SourceStructureError):
        load_snapshot(tmp_path, expected_digests=_expected_digests(tmp_path))

    _write_dataset(tmp_path)
    snapshot = load_snapshot(tmp_path, expected_digests=digests)

    assert len(snapshot.rows) == 1


# --- Slice 2: counts, selection, Wilson and reporting (AC4-AC5) --------------


def _derived(tmp_path: Path, **overrides: str) -> dict[str, object]:
    """Load one synthetic row and return its derived object."""
    _write_dataset(tmp_path, clinical=[_clinical(**overrides)])
    return _load(tmp_path).rows[0].derived


@pytest.mark.parametrize(
    (
        "denominator",
        "numerator",
        "expected_n",
        "expected_x",
        "expected_rate",
        "expected_issue",
        "has_n",
    ),
    [
        ("", "5", None, None, None, "missing_n", False),
        ("   ", "5", None, None, None, "missing_n", False),
        ("abc", "5", None, None, None, "invalid_n", True),
        ("12.0", "5", None, None, None, "invalid_n", True),
        ("-1", "5", None, None, None, "invalid_n", True),
        ("+5", "5", None, None, None, "invalid_n", True),
        ("1e3", "5", None, None, None, "invalid_n", True),
        ("1/2", "5", None, None, None, "invalid_n", True),
        ("\u0661\u0662", "5", None, None, None, "invalid_n", True),
        ("0", "5", None, None, None, "invalid_n", True),
        (" 10 ", "", 10, None, None, "missing_x", True),
        ("10", "x", 10, None, None, "invalid_x", True),
        ("10", "1/2", 10, None, None, "invalid_x", True),
        ("10", "3.0", 10, None, None, "invalid_x", True),
        ("10", "11", 10, None, None, "invalid_x", True),
        ("10", "-1", 10, None, None, "invalid_x", True),
        (" 0010 ", " 0003 ", 10, 3, Decimal("30"), None, True),
        ("000000000000000010", "000000000000000003", 10, 3, Decimal("30"), None, True),
        ("10", "0", 10, 0, Decimal("0"), None, True),
        ("10", "10", 10, 10, Decimal("100"), None, True),
        ("3", "1", 3, 1, Decimal("33.333333333333"), None, True),
    ],
)
def test_ada_count_diagnostics(
    tmp_path: Path,
    denominator: str,
    numerator: str,
    expected_n: int | None,
    expected_x: int | None,
    expected_rate: Decimal | None,
    expected_issue: str | None,
    has_n: bool,
) -> None:
    """AC4: count problems have exact diagnostics and typed null fields."""
    derived = _derived(
        tmp_path,
        **{
            "Number of Patients analyzed for ADA": denominator,
            "Number of ADA+ patients": numerator,
        },
    )

    assert derived["has_ada_n"] is has_n
    assert derived["ada_n"] == expected_n
    assert derived["ada_x"] == expected_x
    assert derived["ada_rate_percent"] == expected_rate
    assert derived["count_issue"] == expected_issue
    if expected_rate is None:
        assert derived["source_ada_percent"] is None
        assert derived["ada_discrepancy_pp"] is None
        assert derived["ada_discrepancy_flag"] is None


@pytest.mark.parametrize(
    ("denominator", "numerator", "source", "expected_source", "expected_pp", "expected_flag"),
    [
        ("10", "5", "50", Decimal("50"), Decimal("0"), False),
        ("10", "5", "49.5", Decimal("49.5"), Decimal("0.5"), False),
        ("10", "5", " 49.4999 ", Decimal("49.4999"), Decimal("0.5001"), True),
        ("10", "5", ".5", Decimal("0.5"), Decimal("49.5"), True),
        ("10", "5", "47.9", Decimal("47.9"), Decimal("2.1"), True),
        ("10", "5", "0", Decimal("0"), Decimal("50"), True),
        ("10", "5", "", None, None, None),
        ("10", "5", "n/a", None, None, None),
        ("10", "5", "100.5", None, None, None),
        ("", "5", "50", Decimal("50"), None, None),
    ],
)
def test_ada_source_percentage_and_discrepancy_boundaries(
    tmp_path: Path,
    denominator: str,
    numerator: str,
    source: str,
    expected_source: Decimal | None,
    expected_pp: Decimal | None,
    expected_flag: bool | None,
) -> None:
    """AC4: exact decimal comparison with a strict 0.5 pp boundary."""
    derived = _derived(
        tmp_path,
        **{
            "Number of Patients analyzed for ADA": denominator,
            "Number of ADA+ patients": numerator,
            "Frequency of ADA+ patients": source,
        },
    )

    assert derived["source_ada_percent"] == expected_source
    assert derived["ada_discrepancy_pp"] == expected_pp
    assert derived["ada_discrepancy_flag"] is expected_flag


def test_source_percentage_never_fills_missing_counts(tmp_path: Path) -> None:
    """AC4: a reported source frequency cannot rescue unusable counts."""
    derived = _derived(
        tmp_path,
        **{
            "Number of Patients analyzed for ADA": "",
            "Number of ADA+ patients": "5",
            "Frequency of ADA+ patients": "50",
        },
    )

    assert derived["count_issue"] == "missing_n"
    assert derived["ada_n"] is None
    assert derived["source_ada_percent"] == Decimal("50")
    assert derived["ada_discrepancy_pp"] is None
    assert derived["ada_discrepancy_flag"] is None


def test_large_denominator_keeps_the_exact_terminating_rate(tmp_path: Path) -> None:
    """AC4: a terminating value beyond 12 places is emitted exactly, not rounded to 0."""
    derived = _derived(
        tmp_path,
        **{
            "Number of Patients analyzed for ADA": "1000000000000000",
            "Number of ADA+ patients": "1",
            "Frequency of ADA+ patients": "0",
        },
    )

    assert format(derived["ada_rate_percent"], "f") == "0.0000000000001"
    assert derived["ada_rate_percent"] == Decimal("0.0000000000001")
    assert format(derived["ada_discrepancy_pp"], "f") == "0.0000000000001"
    assert derived["ada_discrepancy_flag"] is False


def test_terminating_values_beyond_context_precision_stay_exact(tmp_path: Path) -> None:
    """AC4: terminating values with more than 28 significant digits are not rounded."""
    derived = _derived(
        tmp_path,
        **{
            "Number of Patients analyzed for ADA": "1" + "0" * 31,
            "Number of ADA+ patients": "123456789012345678901234567891",
            "Frequency of ADA+ patients": "1",
        },
    )

    assert format(derived["ada_rate_percent"], "f") == "1.23456789012345678901234567891"
    assert format(derived["ada_discrepancy_pp"], "f") == "0.23456789012345678901234567891"
    assert derived["ada_discrepancy_flag"] is False


def test_terminating_rate_beyond_the_integer_string_limit(tmp_path: Path) -> None:
    """AC4: a valid 4311-digit count keeps its exact rate without str conversion.

    The count parser deliberately bypasses CPython's int-to-string digit limit,
    so rendering the exact terminating fraction must not reintroduce it by
    converting the scaled integer to text. The rate and discrepancy are checked
    as exact rationals against the source counts.
    """
    denominator = "1" + "0" * 4310
    numerator = "1" * 4310
    derived = _derived(
        tmp_path,
        **{
            "Number of Patients analyzed for ADA": denominator,
            "Number of ADA+ patients": numerator,
            "Frequency of ADA+ patients": "1",
        },
    )

    n = 10**4310
    x = (10**4310 - 1) // 9
    expected_rate = Fraction(100 * x, n)
    rate = derived["ada_rate_percent"]
    discrepancy = derived["ada_discrepancy_pp"]
    assert isinstance(rate, Decimal)
    assert isinstance(discrepancy, Decimal)
    assert derived["ada_n"] == n
    assert derived["ada_x"] == x
    assert derived["count_issue"] is None
    assert Fraction(rate) == expected_rate
    assert Fraction(discrepancy) == abs(expected_rate - 1)
    assert derived["ada_discrepancy_flag"] is True


def test_discrepancy_flag_uses_the_exact_rate_not_the_rounded_rate(tmp_path: Path) -> None:
    """AC4: a difference just above 0.5 pp stays flagged even though the rate displays as 50."""
    derived = _derived(
        tmp_path,
        **{
            "Number of Patients analyzed for ADA": "1000000000000001",
            "Number of ADA+ patients": "500000000000001",
            "Frequency of ADA+ patients": "49.5",
        },
    )

    assert format(derived["ada_rate_percent"], "f") == "50.000000000000"
    assert derived["ada_discrepancy_pp"] == Decimal("0.500000000000")
    assert derived["ada_discrepancy_flag"] is True


def test_fraction_rendering_rounds_the_exact_rational_once() -> None:
    """AC4: nonterminating fractions round half-even from the rational, no double rounding."""
    just_above_midpoint = Fraction(3 * 10**33 + 1, 6 * 10**45 + 1)
    assert just_above_midpoint > Fraction(1, 2 * 10**12)
    assert format(_fraction_to_decimal(just_above_midpoint), "f") == "0.000000000001"

    below_midpoint = Fraction(3 * 10**33 - 1, 6 * 10**45 + 1)
    assert format(_fraction_to_decimal(below_midpoint), "f") == "0.000000000000"

    # Terminating values keep every place, including beyond the 12-place bound.
    assert format(_fraction_to_decimal(Fraction(1, 10**15)), "f") == "0.000000000000001"
    assert format(_fraction_to_decimal(Fraction(1, 8)), "f") == "0.125"


def _count_row(
    identifier: str,
    denominator: str,
    numerator: str,
    *,
    source: str = "",
    exposure: str = "Therapeutic Exposed",
    **overrides: str,
) -> dict[str, str]:
    return _clinical(
        **{
            "Trial ID": identifier.split("_")[0],
            "IDC Row identifier": identifier,
            "Therapeutic Exposure Status": exposure,
            "Number of Patients analyzed for ADA": denominator,
            "Number of ADA+ patients": numerator,
            "Frequency of ADA+ patients": source,
            **overrides,
        }
    )


def test_selection_uses_counts_over_misleading_source_percentages(tmp_path: Path) -> None:
    """AC4: exact x/n ranks first, with larger n and not source percentages."""
    clinical = [
        _count_row("CT0001_A1_001", "2", "1", source="50"),
        _count_row("CT0001_A1_002", "4", "2", source="100"),
        _count_row("CT0001_A1_003", "10", "1", source="99"),
        _count_row("CT0001_A1_004", "100", "50", source="1"),
    ]
    _write_dataset(tmp_path, clinical=clinical)

    rows = _load(tmp_path).rows
    derived = [row.derived for row in rows]

    assert [item["ada_discrepancy_flag"] for item in derived] == [False, True, True, True]
    assert [item["wilson95"] is not None for item in derived] == [True, True, True, True]
    assert [item["selected_timepoint"] for item in derived] == [False, False, False, True]
    assert [item["cohort_wilson95"] is not None for item in derived] == [
        False,
        False,
        False,
        True,
    ]
    assert derived[3]["cohort_wilson95"] == derived[3]["wilson95"]


def test_selection_tie_breaks_on_row_sequence_then_source_index(tmp_path: Path) -> None:
    """AC4: equal ratios prefer the lower parsed sequence, then source order."""
    clinical = [
        _count_row("CT0001_A1_005", "2", "1"),
        _count_row("CT0001_A1_002", "2", "1"),
        _count_row("CT0001_A1_002", "2", "1"),
    ]
    _write_dataset(tmp_path, clinical=clinical)

    rows = _load(tmp_path).rows

    assert [row.derived["selected_timepoint"] for row in rows] == [False, True, False]
    assert rows[1].derived["cohort_wilson95"] == rows[1].derived["wilson95"]
    assert rows[0].derived["cohort_wilson95"] is None
    assert rows[2].derived["cohort_wilson95"] is None


def test_selection_ranks_exact_ratios_that_display_the_same(tmp_path: Path) -> None:
    """AC4: the exact rational decides, even when the displayed rates coincide.

    The first row has the strictly larger exact ratio but the smaller denominator
    and the higher row sequence, so every rounded-rate tie-break would pick the
    second row instead.
    """
    clinical = [
        _count_row("CT0001_A1_009", "1000000000000001", "500000000000001"),
        _count_row("CT0001_A1_001", "1000000000000003", "500000000000002"),
    ]
    _write_dataset(tmp_path, clinical=clinical)

    rows = _load(tmp_path).rows

    assert rows[0].derived["ada_rate_percent"] == rows[1].derived["ada_rate_percent"]
    assert rows[0].derived["ada_rate_percent"] == Decimal("50.000000000000")
    assert [row.derived["selected_timepoint"] for row in rows] == [True, False]


def test_selection_tie_breaks_on_numeric_row_sequence(tmp_path: Path) -> None:
    """AC4: identical 1/2 ratios rank by parsed sequence, not its text width.

    `_10` sorts before `_2` as text, so a lexicographic comparison would select
    the first row; the numeric sequence must select `_2`. The duplicate `_2`
    keeps the equal-sequence/source-order control.
    """
    clinical = [
        _count_row("CT0001_A1_10", "2", "1"),
        _count_row("CT0001_A1_2", "2", "1"),
        _count_row("CT0001_A1_2", "2", "1"),
    ]
    _write_dataset(tmp_path, clinical=clinical)

    rows = _load(tmp_path).rows

    assert [row.derived["row_sequence"] for row in rows] == [10, 2, 2]
    assert [row.derived["ada_rate_percent"] for row in rows] == [Decimal("50")] * 3
    assert [row.derived["selected_timepoint"] for row in rows] == [False, True, False]


def test_selection_ranks_equivalent_fractions_by_larger_denominator(
    tmp_path: Path,
) -> None:
    """AC4: equal exact ratios (`1/2` and `2/4`) tie, then the larger n wins."""
    clinical = [
        _count_row("CT0001_A1_001", "2", "1"),
        _count_row("CT0001_A1_009", "4", "2"),
    ]
    _write_dataset(tmp_path, clinical=clinical)

    rows = _load(tmp_path).rows

    assert [row.derived["ada_rate_percent"] for row in rows] == [Decimal("50")] * 2
    assert rows[1].derived["ada_n"] == 4
    assert [row.derived["selected_timepoint"] for row in rows] == [False, True]


def test_selection_runs_per_exposure_partition(tmp_path: Path) -> None:
    """AC4: exposed and naive partitions each select their own timepoint."""
    clinical = [
        _count_row("CT0001_A1_001", "2", "1"),
        _count_row("CT0001_A1_002", "4", "3", exposure="Therapeutic Naive"),
        _count_row("CT0001_A1_003", "10", "10", exposure="Other"),
    ]
    _write_dataset(tmp_path, clinical=clinical)

    rows = _load(tmp_path).rows

    assert [row.derived["selected_timepoint"] for row in rows] == [True, True, False]
    assert rows[2].derived["cohort_wilson95"] is None


def test_invalid_counts_and_null_keys_are_never_selected(tmp_path: Path) -> None:
    """AC4: every count error is excluded from selection, as is a null key."""
    clinical = [
        _count_row("CT0001_A1_001", "10", ""),
        _count_row("CT0001_A1_002", "0", "0"),
        _count_row("CT0001_A1_003", "10", "11"),
        _count_row("CT0001_A1_004", "2", "2", **{"Immunogenicity testing": "   "}),
        _count_row("CT0001_A1_005", "10", "1"),
    ]
    _write_dataset(tmp_path, clinical=clinical)

    rows = _load(tmp_path).rows

    assert [row.derived["count_issue"] for row in rows] == [
        "missing_x",
        "invalid_n",
        "invalid_x",
        None,
        None,
    ]
    assert [row.derived["selected_timepoint"] for row in rows] == [False, False, False, False, True]
    assert [row.derived["wilson95"] is not None for row in rows] == [
        False,
        False,
        False,
        True,
        True,
    ]


def test_fractional_count_cells_are_rejected_and_never_selected(tmp_path: Path) -> None:
    """AC4: a literal `1/2` patient-count cell is invalid, not a ratio of 1 and 2.

    Fractional count syntax must be rejected in either cell and must never
    contribute a ranking ratio, so the valid row wins the selection.
    """
    clinical = [
        _count_row("CT0001_A1_001", "1/2", "5"),
        _count_row("CT0001_A1_002", "10", "1/2"),
        _count_row("CT0001_A1_003", "10", "5"),
    ]
    _write_dataset(tmp_path, clinical=clinical)

    rows = _load(tmp_path).rows

    assert [row.derived["count_issue"] for row in rows] == [
        "invalid_n",
        "invalid_x",
        None,
    ]
    assert rows[0].derived["ada_n"] is None
    assert rows[0].derived["ada_x"] is None
    assert rows[0].derived["ada_rate_percent"] is None
    assert rows[1].derived["ada_n"] == 10
    assert rows[1].derived["ada_x"] is None
    assert rows[1].derived["ada_rate_percent"] is None
    assert [row.derived["selected_timepoint"] for row in rows] == [False, False, True]
    assert rows[2].derived["cohort_wilson95"] == rows[2].derived["wilson95"]
    assert rows[0].derived["cohort_wilson95"] is None
    assert rows[1].derived["cohort_wilson95"] is None


@pytest.mark.parametrize(
    ("denominator", "numerator", "expected"),
    [
        ("10", "0", ["0.000000", "27.753280"]),
        ("10", "10", ["72.246720", "100.000000"]),
        ("2", "1", ["9.453121", "90.546879"]),
        ("10", "3", ["10.779127", "60.322185"]),
        ("1", "1", ["20.654931", "100.000000"]),
        ("1", "0", ["0.000000", "79.345069"]),
    ],
)
def test_wilson_bounds_match_independent_references(
    tmp_path: Path, denominator: str, numerator: str, expected: list[str]
) -> None:
    """AC4: independent Wilson references, six decimals, endpoint zeros."""
    derived = _derived(
        tmp_path,
        **{
            "Number of Patients analyzed for ADA": denominator,
            "Number of ADA+ patients": numerator,
        },
    )

    bounds = derived["wilson95"]
    assert isinstance(bounds, list)
    assert [str(bound) for bound in bounds] == expected
    for bound in bounds:
        assert str(bound).partition(".")[2].__len__() == 6


def test_wilson_bounds_round_six_places_across_a_midpoint(tmp_path: Path) -> None:
    """AC4: large counts whose interval straddles a rounding midpoint keep the width.

    The true bounds sit immediately below and above 50.0000005, so a six-place
    half-even rounding yields distinct endpoints; a context with too little
    precision collapses both onto the midpoint and loses the width.
    """
    denominator = "1" + "0" * 150
    n = 10**150
    numerator = str(n * 100000001 // 200000000)
    derived = _derived(
        tmp_path,
        **{
            "Number of Patients analyzed for ADA": denominator,
            "Number of ADA+ patients": numerator,
        },
    )

    assert derived["ada_n"] == n
    assert derived["ada_x"] == int(numerator)
    bounds = derived["wilson95"]
    assert isinstance(bounds, list)
    assert [format(bound, "f") for bound in bounds] == ["50.000000", "50.000001"]


def test_wilson_bounds_are_null_without_a_valid_pair(tmp_path: Path) -> None:
    """AC4: unusable counts never produce an interval."""
    derived = _derived(
        tmp_path,
        **{"Number of Patients analyzed for ADA": "10", "Number of ADA+ patients": "11"},
    )

    assert derived["wilson95"] is None
    assert derived["cohort_wilson95"] is None


def test_large_valid_counts_do_not_abort_the_wilson_interval(tmp_path: Path) -> None:
    """AC4: a huge but valid ASCII pair keeps its typed counts and an interval."""
    denominator = "1" + "0" * 308
    derived = _derived(
        tmp_path,
        **{
            "Number of Patients analyzed for ADA": denominator,
            "Number of ADA+ patients": "1",
        },
    )

    assert derived["ada_n"] == 10**308
    assert derived["ada_x"] == 1
    assert derived["count_issue"] is None
    bounds = derived["wilson95"]
    assert isinstance(bounds, list)
    assert len(bounds) == 2
    for bound in bounds:
        assert isinstance(bound, Decimal)
        assert str(bound).partition(".")[2].__len__() == 6
    assert bounds[0] == Decimal("0.000000")
    assert bounds[1] == Decimal("0.000000")


@pytest.mark.parametrize(
    ("description", "expected_state", "expected_present"),
    [
        ("ADA bridging assay", "reported", True),
        ("  ADA bridging assay  ", "reported", True),
        ("", "not_reported", False),
        ("   ", "not_reported", False),
        ("Not reported", "not_reported", False),
        ("NOT REPORTED", "not_reported", False),
        (" Not tested ", "not_tested", False),
        ("not TESTED", "not_tested", False),
    ],
)
def test_assay_reporting_states(
    tmp_path: Path, description: str, expected_state: str, expected_present: bool
) -> None:
    """AC5: assay description presence and the explicit missing markers."""
    derived = _derived(tmp_path, **{"ADA detection assay used": description})

    assert derived["assay_reporting"] == expected_state
    assert derived["has_assay_description"] is expected_present


@pytest.mark.parametrize(
    ("overrides", "expected_state", "expected_has_nab"),
    [
        (
            {"Number of patients analyzed for nADA": "10", "Number of patients with nADAs": "2"},
            "reported",
            True,
        ),
        (
            {"Number of patients analyzed for nADA": "10", "Number of patients with nADAs": "0"},
            "zero_positive",
            True,
        ),
        (
            {"Number of patients analyzed for nADA": "0", "Number of patients with nADAs": "0"},
            "not_reported",
            False,
        ),
        (
            {"Number of patients analyzed for nADA": "", "Number of patients with nADAs": "3"},
            "not_reported",
            False,
        ),
        ({"nADAs detected": "Yes"}, "reported", True),
        ({"nADAs detected": "No"}, "reported", True),
        ({"nADAs detected": "no"}, "reported", True),
        ({"Frequency nADA+ patients reported": "12.5"}, "reported", True),
        ({"Frequency nADA+ patients reported": ".5"}, "reported", True),
        ({"Frequency nADA+ patients reported": "0"}, "reported", True),
        ({"Frequency nADA+ patients reported": "abc"}, "not_reported", False),
        ({"nADAs detected": "Not tested"}, "not_tested", False),
        ({"Frequency nADA+ patients reported": " NOT TESTED "}, "not_tested", False),
        (
            {"nADAs detected": "No", "Frequency nADA+ patients reported": "Not tested"},
            "reported",
            True,
        ),
        ({}, "not_reported", False),
    ],
)
def test_nab_reporting_states(
    tmp_path: Path, overrides: dict[str, str], expected_state: str, expected_has_nab: bool
) -> None:
    """AC5: a recorded result wins; detection No is never zero_positive."""
    derived = _derived(tmp_path, **overrides)

    assert derived["nab_reporting"] == expected_state
    assert derived["has_nab"] is expected_has_nab


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1000", True),
        (" 1000 ", True),
        ("0", True),
        ("<1000", True),
        (">1000", True),
        ("\u22641000", True),
        ("\u22651000", True),
        ("< 1000", True),
        ("12.5", True),
        (".5", True),
        ("<.5", True),
        ("\u2264.5", True),
        ("", False),
        ("   ", False),
        ("Not reported", False),
        ("NOT REPORTED", False),
        ("ND", False),
        ("-5", False),
        ("1e3", False),
        ("<", False),
        ("1,000", False),
        ("Not tested", False),
    ],
)
def test_has_titer_recognizes_numeric_and_censored_results(
    tmp_path: Path, value: str, expected: bool
) -> None:
    """AC5: the owner clarification for reported quantitative titers."""
    derived = _derived(tmp_path, **{"Average ADA titers": value})

    assert derived["has_titer"] is expected


def test_has_titer_uses_either_titer_column_and_ignores_denominators(tmp_path: Path) -> None:
    """AC5: a NAb titer counts; a titer denominator alone does not."""
    from_nab = _derived(tmp_path, **{"Average nADA's titers": "44"})
    assert from_nab["has_titer"] is True

    _write_dataset(
        tmp_path,
        clinical=[
            _clinical(
                **{
                    "Number of patients analyzed for ADA titers": "10",
                    "Number of patients analyzed for nADAs titers": "10",
                }
            )
        ],
    )
    denominator_only = _load(tmp_path).rows[0].derived

    assert denominator_only["has_titer"] is False


def test_titer_source_text_is_preserved(tmp_path: Path) -> None:
    """AC5: classification trims, the projection keeps the original text."""
    _write_dataset(tmp_path, clinical=[_clinical(**{"Average ADA titers": " <1000 "})])

    row = _load(tmp_path).rows[0]

    assert row.derived["has_titer"] is True
    assert row.clinical["Average ADA titers"] == " <1000 "


@pytest.mark.parametrize(
    ("value", "expected_state"),
    [
        ("Yes", "documented"),
        ("  yes  ", "documented"),
        ("No", "investigated_without_effect"),
        ("NO", "investigated_without_effect"),
        ("", "not_reported"),
        ("Not reported", "not_reported"),
        ("NOT REPORTED", "not_reported"),
        ("Inconclusive", "inconclusive"),
        ("Unclear narrative result", "inconclusive"),
    ],
)
def test_impact_states_for_pk_and_efficacy(tmp_path: Path, value: str, expected_state: str) -> None:
    """AC5: the four-state mapping, applied to both impact fields."""
    pk = _derived(tmp_path, **{"ADA interpreted to impact PK": value})
    assert pk["pk_impact"] == expected_state

    efficacy = _derived(tmp_path, **{"ADA interpreted to impact Efficacy": value})
    assert efficacy["efficacy_impact"] == expected_state


PINNED_IMPACT_EXCEPTIONS = [
    (
        "CT0684_A1_001",
        "ADA interpreted to impact PK",
        "antibodies to infliximab was associated with low serum infliximab concentrations "
        "over time and undetectable steady-state trough concentrations at week 22",
    ),
    (
        "CT0714_A1_001",
        "ADA interpreted to impact PK",
        "In ATI-positive patients, infliximab was rapidly eliminated from the serum, and had "
        "fallen below the limit of quantitation (0.1\u03bcg/mL) at the time of 8 "
        "weeks postinfusion",
    ),
    (
        "CT0717_A1_001",
        "ADA interpreted to impact Efficacy",
        "Among patients who achieved PASI 75 at week 10, 39% (20) who were positive for "
        "antibodies to infliximab maintained this response through week 50 compared with 81% "
        "(106) and 96% (22) of antibody-negative and inconclusive patients, respectively.",
    ),
    (
        "CT0719_A2_001",
        "ADA interpreted to impact PK",
        "Trough levels of patients with  anti-infliximab antibodies were significantly lower "
        "than those without the antibodies",
    ),
]


@pytest.mark.parametrize(("identifier", "field", "text"), PINNED_IMPACT_EXCEPTIONS)
def test_pinned_impact_exceptions_are_documented(
    tmp_path: Path, identifier: str, field: str, text: str
) -> None:
    """AC5: the four owner-confirmed row/field/text triples map to documented."""
    trial_id = identifier.split("_")[0]
    _write_dataset(
        tmp_path,
        clinical=[
            _clinical(
                **{
                    "Trial ID": trial_id,
                    "IDC Row identifier": identifier,
                    field: text,
                }
            )
        ],
    )

    derived = _load(tmp_path).rows[0].derived

    state_key = "pk_impact" if field.endswith("PK") else "efficacy_impact"
    other_key = "efficacy_impact" if state_key == "pk_impact" else "pk_impact"
    assert derived[state_key] == "documented"
    assert derived[other_key] == "not_reported"


@pytest.mark.parametrize(("identifier", "field", "text"), PINNED_IMPACT_EXCEPTIONS)
def test_changed_impact_text_is_not_an_exception(
    tmp_path: Path, identifier: str, field: str, text: str
) -> None:
    """AC5: the exception is an exact text match, not a keyword search."""
    trial_id = identifier.split("_")[0]
    _write_dataset(
        tmp_path,
        clinical=[
            _clinical(
                **{
                    "Trial ID": trial_id,
                    "IDC Row identifier": identifier,
                    field: text + " ",
                }
            )
        ],
    )

    derived = _load(tmp_path).rows[0].derived

    state_key = "pk_impact" if field.endswith("PK") else "efficacy_impact"
    assert derived[state_key] == "inconclusive"


def test_exception_text_in_the_other_impact_field_is_not_documented(tmp_path: Path) -> None:
    """AC5: the exception is bound to the named source field as well."""
    identifier, field, text = PINNED_IMPACT_EXCEPTIONS[0]
    other_field = "ADA interpreted to impact Efficacy"
    _write_dataset(
        tmp_path,
        clinical=[
            _clinical(
                **{
                    "Trial ID": identifier.split("_")[0],
                    "IDC Row identifier": identifier,
                    other_field: text,
                }
            )
        ],
    )

    derived = _load(tmp_path).rows[0].derived

    assert derived["efficacy_impact"] == "inconclusive"
    assert derived["pk_impact"] == "not_reported"


def test_impact_source_text_is_preserved(tmp_path: Path) -> None:
    """AC5: the raw narrative stays on the clinical projection."""
    text = PINNED_IMPACT_EXCEPTIONS[0][2]
    _write_dataset(
        tmp_path,
        clinical=[
            _clinical(
                **{
                    "Trial ID": "CT0684",
                    "IDC Row identifier": "CT0684_A1_001",
                    "ADA interpreted to impact PK": text,
                }
            )
        ],
    )

    row = _load(tmp_path).rows[0]

    assert row.clinical["ADA interpreted to impact PK"] == text


def test_compute_counts_derives_ac6_inputs_from_one_snapshot(tmp_path: Path) -> None:
    """AC4/AC5 + AC6 inputs: diagnostics, selections and discrepancy bands."""
    clinical = [
        _count_row(
            "CT0001_A1_001",
            "10",
            "2",
            source="20",
            **{
                "Molecule Assessed for ADA INN Name": "Alpha",
                "ADA detection assay used": "Assay A",
                "Number of patients analyzed for nADA": "10",
                "Number of patients with nADAs": "1",
                "Average ADA titers": "100",
                "ADA assay sensitivity or calculation": "0.5",
                "ADA interpreted to impact PK": "Yes",
                "ADA interpreted to impact Efficacy": "No",
                "Frequency of patients with hypersensitivity or injection site reactions": "0",
            },
        ),
        _count_row(
            "CT0001_A1_002",
            "5",
            "1",
            source="1",
            **{"Molecule Assessed for ADA INN Name": "Alpha"},
        ),
        _count_row(
            "CT0002_A1_001",
            "20",
            "10",
            source="48.5",
            **{"Molecule Assessed for ADA INN Name": "Beta"},
        ),
        _count_row(
            "CT0001_A1_006",
            "10",
            "0",
            source="0.5",
            **{"Molecule Assessed for ADA INN Name": "Gamma"},
        ),
        _count_row(
            "CT0001_A1_003",
            "4",
            "3",
            exposure="Therapeutic Naive",
            **{"Molecule Assessed for ADA INN Name": "Alpha"},
        ),
        _count_row(
            "CT0001_A1_004",
            "8",
            "6",
            exposure="Therapeutic Naive",
            **{"Molecule Assessed for ADA INN Name": "Alpha"},
        ),
        _count_row(
            "CT0001_A1_005",
            "10",
            "10",
            exposure="Other",
            **{"Molecule Assessed for ADA INN Name": "Alpha"},
        ),
        _count_row("CT0004_A1_001", "ten", "2"),
        _count_row("CT0005_A1_001", "", "2"),
        _count_row(
            "CT0006_A1_001",
            "1",
            "1",
            exposure="Therapeutic Naive",
            **{"Immunogenicity testing": "   "},
        ),
        _count_row("broken", "1", "1", exposure="Other"),
        _count_row("CT0007_A1_001", "10", ""),
        _count_row("CT0008_A1_001", "10", "11"),
        _count_row("CT0001_A1_007", "10", "0", source="n/a"),
        _count_row("CT0009_A1_001", "10", "5", **{"Trial ID": "CT0010"}),
    ]
    _write_dataset(tmp_path, clinical=clinical)

    snapshot = _load(tmp_path)
    counts = compute_counts(snapshot)

    assert counts["source_rows"] == 15
    assert counts["rows_with_ada_n"] == 14
    assert counts["rows_by_exposure"] == {"exposed": 10, "naive": 3, "excluded": 2}
    assert counts["exposed_count_issues"] == {
        "missing_n": 1,
        "invalid_n": 1,
        "missing_x": 1,
        "invalid_x": 1,
    }
    assert counts["invalid_identity_by_exposure"] == {
        "exposed": {"malformed_id": 0, "trial_mismatch": 1, "missing_ada_target": 0},
        "naive": {"malformed_id": 0, "trial_mismatch": 0, "missing_ada_target": 1},
        "excluded": {"malformed_id": 1, "trial_mismatch": 0, "missing_ada_target": 0},
    }
    assert counts["selected_exposed"] == {
        "cohorts": 2,
        "distinct_trials": 2,
        "distinct_inns": 2,
        "sum_ada_n": 30,
        "with_assay_description": 1,
        "with_nab": 1,
        "with_titer": 1,
        "with_assay_sensitivity": 1,
        "with_pk_impact": 1,
        "with_efficacy_impact": 1,
        "with_hypersensitivity": 1,
    }
    assert counts["selected_naive"] == {
        "cohorts": 1,
        "distinct_trials": 1,
        "distinct_inns": 1,
        "sum_ada_n": 8,
        "with_assay_description": 0,
        "with_nab": 0,
        "with_titer": 0,
        "with_assay_sensitivity": 0,
        "with_pk_impact": 0,
        "with_efficacy_impact": 0,
        "with_hypersensitivity": 0,
    }
    assert counts["source_discrepancies_exposed"] == {
        "over_0_5_through_2_pp": 1,
        "over_2_pp": 1,
    }


def test_discrepancy_bands_use_exact_rational_boundaries(tmp_path: Path) -> None:
    """AC4: 0.5 and 2 pp boundaries are exact; a rounded rate would move rows.

    The last row is nonterminating and displays as exactly ``2.000000000000``
    while its exact difference is above 2 pp, so a band computed from the
    displayed discrepancy would count it in the lower band.
    """
    clinical = [
        _count_row("CT0001_A1_001", "2", "1", source="48"),  # exactly 2 pp
        _count_row(
            "CT0002_A1_001", "1000000000000000", "500000000000001", source="48"
        ),  # 2.0000000000001 pp
        _count_row("CT0003_A1_001", "2", "1", source="50.5"),  # exactly 0.5 pp
        _count_row(
            "CT0004_A1_001", "1000000000000001", "500000000000001", source="49.5"
        ),  # 0.50000000000005 pp
        _count_row(
            "CT0005_A1_001", "1000000000000001", "500000000000001", source="48"
        ),  # 2.00000000000005 pp, displayed as 2.000000000000
    ]
    _write_dataset(tmp_path, clinical=clinical)

    rows = _load(tmp_path).rows
    assert format(rows[0].derived["ada_discrepancy_pp"], "f") == "2"
    assert format(rows[1].derived["ada_discrepancy_pp"], "f") == "2.0000000000001"
    assert format(rows[2].derived["ada_discrepancy_pp"], "f") == "0.5"
    assert format(rows[3].derived["ada_discrepancy_pp"], "f") == "0.500000000000"
    assert format(rows[4].derived["ada_discrepancy_pp"], "f") == "2.000000000000"
    assert Fraction(100 * 500000000000001, 1000000000000001) - 48 > 2

    counts = compute_counts(_load(tmp_path))
    assert counts["source_discrepancies_exposed"] == {
        "over_0_5_through_2_pp": 2,
        "over_2_pp": 2,
    }


def _write_metadata(
    tmp_path: Path,
    *,
    controlled: list[dict[str, str]],
    variables: list[dict[str, str]],
) -> None:
    """Replace the two metadata inputs with controlled synthetic records."""
    _write_records(tmp_path / "controlled_language.csv", CONTROLLED_FIELDS, controlled)
    _write_records(tmp_path / "variables_explained.csv", VARIABLES_FIELDS, variables)


def test_metadata_maps_only_the_two_tables_and_allowlisted_headers(tmp_path: Path) -> None:
    """AC6: exact Table/header mapping, omissions, nulls and value order."""
    _write_dataset(tmp_path)
    _write_metadata(
        tmp_path,
        controlled=[
            {
                "Table": "clinical_trials",
                "Column Header": "Disease Indication Category",
                "Allowed Value": "Beta",
                "Value Order": "2",
            },
            {
                "Table": "clinical_trials",
                "Column Header": "Disease Indication Category",
                "Allowed Value": "Alpha",
                "Value Order": "1",
            },
            {
                "Table": "clinical_trials",
                "Column Header": "Disease Indication Category",
                "Allowed Value": "Gamma",
                "Value Order": "2",
            },
            {
                "Table": "therapeutics",
                "Column Header": "Species",
                "Allowed Value": "Human",
                "Value Order": "1",
            },
            {
                "Table": "sequences",
                "Column Header": "Species",
                "Allowed Value": "Mouse",
                "Value Order": "1",
            },
            {
                "Table": "clinical_trials",
                "Column Header": "Not A Header",
                "Allowed Value": "ignored",
                "Value Order": "1",
            },
        ],
        variables=[
            {
                "Table": "clinical_trials",
                "Column Header": "Trial ID",
                "Explanation": "Trial identifier.",
            },
            {
                "Table": "clinical_trials",
                "Column Header": "Disease Indication Category",
                "Explanation": "Category of disease.",
            },
            {
                "Table": "therapeutics",
                "Column Header": "Therapeutic ID",
                "Explanation": "Unique identifier.",
            },
            {"Table": "sequences", "Column Header": "Species", "Explanation": "Sequence species."},
            {"Table": "clinical_trials", "Column Header": "Not A Header", "Explanation": "ignored"},
        ],
    )

    snapshot = _load(tmp_path)

    assert set(snapshot.controlled_values) == {"clinical", "therapeutic"}
    assert list(snapshot.controlled_values["clinical"]) == CLINICAL_FIELDS
    assert list(snapshot.controlled_values["therapeutic"]) == THERAPEUTIC_FIELDS
    assert snapshot.controlled_values["clinical"]["Disease Indication Category"] == [
        "Alpha",
        "Beta",
        "Gamma",
    ]
    assert snapshot.controlled_values["clinical"]["Trial ID"] is None
    assert snapshot.controlled_values["therapeutic"]["Species"] == ["Human"]
    assert snapshot.controlled_values["therapeutic"]["Therapeutic ID"] is None

    assert set(snapshot.column_definitions) == {"clinical", "therapeutic"}
    assert list(snapshot.column_definitions["clinical"]) == CLINICAL_FIELDS
    assert list(snapshot.column_definitions["therapeutic"]) == THERAPEUTIC_FIELDS
    assert snapshot.column_definitions["clinical"]["Trial ID"] == "Trial identifier."
    assert (
        snapshot.column_definitions["clinical"]["Disease Indication Category"]
        == "Category of disease."
    )
    assert snapshot.column_definitions["therapeutic"]["Therapeutic ID"] == "Unique identifier."
    # Another table's definitions and non-allowlisted headers never leak in.
    assert snapshot.column_definitions["therapeutic"]["Species"] is None
    assert snapshot.column_definitions["clinical"]["Trial External Source"] is None
    assert "Not A Header" not in snapshot.column_definitions["clinical"]
    assert "Mouse" not in dumps_json(snapshot.controlled_values)


def test_repeated_definition_is_a_metadata_structural_failure(tmp_path: Path) -> None:
    """AC6/AC7: a repeated mapped definition fails the whole snapshot."""
    _write_dataset(tmp_path)
    _write_metadata(
        tmp_path,
        controlled=[
            {
                "Table": "clinical_trials",
                "Column Header": "Trial ID",
                "Allowed Value": "CT0001",
                "Value Order": "1",
            },
        ],
        variables=[
            {"Table": "clinical_trials", "Column Header": "Trial ID", "Explanation": "First."},
            {"Table": "clinical_trials", "Column Header": "Trial ID", "Explanation": "Second."},
        ],
    )

    with pytest.raises(SourceStructureError) as error:
        _load(tmp_path)

    assert error.value.file_name == "variables_explained.csv"
    assert error.value.reason == "repeated definition"


def test_metadata_payload_carries_provenance_and_same_snapshot_counts(
    tmp_path: Path,
) -> None:
    """AC6: the metadata object is exactly the frozen contract, one snapshot."""
    _write_dataset(tmp_path)
    snapshot = _load(tmp_path)

    payload = metadata_payload(snapshot)

    assert list(payload) == [
        "contract_version",
        "dataset_version",
        "source_commit",
        "license",
        "doi",
        "clinical_context_notice",
        "controlled_values",
        "column_definitions",
        "counts",
    ]
    assert payload["contract_version"] == CONTRACT_VERSION == 1
    assert payload["dataset_version"] == "1.0.0"
    assert payload["source_commit"] == PINNED_REF
    assert payload["license"] == LICENSE == "CC BY 4.0"
    assert payload["doi"] == DOI == "10.3389/fimmu.2026.1816949"
    assert payload["clinical_context_notice"] == CLINICAL_CONTEXT_NOTICE
    assert payload["counts"] == compute_counts(snapshot)
    assert payload["controlled_values"] is snapshot.controlled_values
    assert payload["column_definitions"] is snapshot.column_definitions


def test_json_serialization_emits_exact_numbers_and_survives_the_int_limit() -> None:
    """AC6/AC7 wire: decimals stay exact; large integers never hit `str(int)`."""
    payload = {
        "rate": Decimal("33.333333333333"),
        "bound": Decimal("0.500000"),
        "exact": Decimal("20"),
        "none": None,
        "flag": True,
        "text": 'Grüße\n"quoted"',
        "big": 10**700,
    }
    expected = (
        '{"rate":33.333333333333,"bound":0.500000,"exact":20,"none":null,'
        '"flag":true,"text":"Grüße\\n\\"quoted\\"","big":1' + "0" * 700 + "}"
    )

    with _int_string_limit(640):
        assert dumps_json(payload) == expected
