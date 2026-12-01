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
from pathlib import Path

import pytest

from ida.data_v2 import (
    Snapshot,
    SourceStructureError,
    SourceVerificationError,
    load_snapshot,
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
    """AC2/AC3: slice 1 derives exactly the identity and exposure fields."""
    _write_dataset(tmp_path)

    row = _load(tmp_path).rows[0]

    assert list(row.derived) == [
        "cohort_key",
        "row_sequence",
        "identity_issue",
        "exposure",
        "is_exposed",
        "therapeutic_join_issue",
    ]
    assert row.derived == {
        "cohort_key": ["CT0001", "A1", "Anti-Testmab Antibodies"],
        "row_sequence": 1,
        "identity_issue": None,
        "exposure": "exposed",
        "is_exposed": True,
        "therapeutic_join_issue": None,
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
