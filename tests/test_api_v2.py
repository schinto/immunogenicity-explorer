"""Public HTTP and wire tests for the v2 contract (spec 002, slice 3).

Every test builds its own synthetic CSV inputs under `tmp_path` and supplies
matching digests through a patched loader, so no test reads `data/idc/` or the
network. Structural failures are checksum-matched for the bytes on disk and
therefore reach the strict CSV parser exactly like a tampered pinned source.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import re
from collections.abc import Iterator, Sequence
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import ida.api_v2 as api_v2
from ida.app import app, get_cohorts, reset_cohorts_cache
from ida.data_v2 import CLINICAL_FIELDS, THERAPEUTIC_FIELDS
from ida.idc_manifest import PINNED_REF, V2_RUNTIME_FILES
from ida.models import Cohort

client = TestClient(app)

CONTROLLED_FIELDS = ["Table", "Column Header", "Allowed Value", "Value Order"]
VARIABLES_FIELDS = ["Table", "Column Header", "Explanation"]

#: The derived keys frozen by the spec; written out independently.
DERIVED_FIELDS = {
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
}

WILSON_TOKEN = re.compile(r'"wilson95":\[\d+\.\d{6},\d+\.\d{6}\]')
COHORT_WILSON_TOKEN = re.compile(r'"cohort_wilson95":\[\d+\.\d{6},\d+\.\d{6}\]')

#: The frozen field allowlist, written out here independently of the producer.
CLINICAL_ALLOWLIST = [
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
THERAPEUTIC_ALLOWLIST = [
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


@pytest.fixture(autouse=True)
def v2_data_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    """Reset both v2 caches and point `IDA_DATA_DIR` at an isolated directory."""
    directory = tmp_path / "v2-data"
    directory.mkdir()
    monkeypatch.setenv("IDA_DATA_DIR", str(directory))
    api_v2.reset_v2_cache()
    yield directory
    api_v2.reset_v2_cache()


def _clinical(**overrides: str) -> dict[str, str]:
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
    values = dict.fromkeys(THERAPEUTIC_FIELDS, "")
    values["Therapeutic ID"] = "T1"
    values.update(overrides)
    return values


def _csv_bytes(fields: Sequence[str], records: list[dict[str, str]]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(fields)
    writer.writerows([[record[field] for field in fields] for record in records])
    return buffer.getvalue().encode("utf-8")


def _write_dataset(
    directory: Path,
    *,
    clinical: list[dict[str, str]],
    therapeutic: list[dict[str, str]] | None = None,
) -> None:
    """Write the four runtime inputs with controlled metadata."""
    therapeutic = [_therapeutic()] if therapeutic is None else therapeutic
    (directory / "clinical_trials.csv").write_bytes(_csv_bytes(CLINICAL_FIELDS, clinical))
    (directory / "therapeutics.csv").write_bytes(_csv_bytes(THERAPEUTIC_FIELDS, therapeutic))
    (directory / "controlled_language.csv").write_bytes(
        _csv_bytes(
            CONTROLLED_FIELDS,
            [
                {
                    "Table": "clinical_trials",
                    "Column Header": "Disease Indication Category",
                    "Allowed Value": "B",
                    "Value Order": "2",
                },
                {
                    "Table": "clinical_trials",
                    "Column Header": "Disease Indication Category",
                    "Allowed Value": "A",
                    "Value Order": "1",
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
        )
    )
    (directory / "variables_explained.csv").write_bytes(
        _csv_bytes(
            VARIABLES_FIELDS,
            [
                {
                    "Table": "clinical_trials",
                    "Column Header": "Trial ID",
                    "Explanation": "Trial identifier.",
                },
                {
                    "Table": "therapeutics",
                    "Column Header": "Therapeutic ID",
                    "Explanation": "Unique therapeutic identifier.",
                },
                {
                    "Table": "sequences",
                    "Column Header": "Species",
                    "Explanation": "Should not appear.",
                },
            ],
        )
    )


def _fixture_digests(directory: Path) -> dict[str, str]:
    """SHA-256 of the current fixture bytes, fixed once at the manifest boundary."""
    return {
        name: hashlib.sha256((directory / name).read_bytes()).hexdigest()
        for name in V2_RUNTIME_FILES
    }


def _pin_manifest(monkeypatch: pytest.MonkeyPatch, directory: Path) -> None:
    """Pin the trusted manifest to the fixture digests.

    Only the trusted-digest map is replaced; the router and the real loader
    (digest verification, strict parsing, lazy cache) stay in place, so these
    tests exercise the production wiring between router and manifest.
    """
    from ida import data_v2

    monkeypatch.setattr(data_v2, "FILES", {**data_v2.FILES, **_fixture_digests(directory)})


def _rewrite(directory: Path, name: str, payload: bytes) -> None:
    (directory / name).write_bytes(payload)


def _fixture_rows() -> list[dict[str, str]]:
    """A controlled dataset covering identity, exposure, counts, selection and AC5."""
    target = {"Immunogenicity testing": "Anti-Testmab Antibodies"}
    rows = [
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_001",
                "Therapeutic Assessed for ADA ID": "T1",
                "Molecule Assessed for ADA INN Name": "Alpha",
                "Number of Patients analyzed for ADA": "3",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "33.333333333333",
                **target,
            }
        ),
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_002",
                "Molecule Assessed for ADA INN Name": "Alpha",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "5",
                "Frequency of ADA+ patients": "50",
                "ADA detection assay used": "Assay A",
                "Number of patients analyzed for nADA": "10",
                "Number of patients with nADAs": "0",
                "Average ADA titers": "100",
                "ADA assay sensitivity or calculation": "0.5",
                "ADA interpreted to impact PK": "Yes",
                "ADA interpreted to impact Efficacy": "No",
                "Frequency of patients with hypersensitivity or injection site reactions": "0",
                **target,
            }
        ),
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_003",
                "Therapeutic Exposure Status": "Therapeutic Naive",
                "Molecule Assessed for ADA INN Name": "  Alpha  ",
                "Number of Patients analyzed for ADA": "4",
                "Number of ADA+ patients": "3",
                "Frequency of ADA+ patients": "75",
                **target,
            }
        ),
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_004",
                "Therapeutic Exposure Status": "Therapeutic Naïve",
                "Molecule Assessed for ADA INN Name": "Beta",
                "Number of Patients analyzed for ADA": "8",
                "Number of ADA+ patients": "6",
                "Frequency of ADA+ patients": "75",
                **target,
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT0002",
                "IDC Row identifier": "CT0002_A1_001",
                "Therapeutic Assessed for ADA ID": "T9",
                "Molecule Assessed for ADA INN Name": "Gamma",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "0",
                "Frequency of ADA+ patients": "0",
                **target,
            }
        ),
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_005",
                "Therapeutic Assessed for ADA ID": "T2",
                "Molecule Assessed for ADA INN Name": "Alpha",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "10",
                **target,
            }
        ),
        _clinical(
            **{
                "IDC Row identifier": "CT0009_A1_006",
                "Molecule Assessed for ADA INN Name": "Delta",
                "Number of Patients analyzed for ADA": "",
                "Number of ADA+ patients": "2",
                **target,
            }
        ),
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_007",
                "Number of Patients analyzed for ADA": "1/2",
                "Number of ADA+ patients": "1",
                **target,
            }
        ),
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_008",
                "Number of Patients analyzed for ADA": "5",
                "Number of ADA+ patients": "",
                **target,
            }
        ),
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_009",
                "Number of Patients analyzed for ADA": "5",
                "Number of ADA+ patients": "9",
                **target,
            }
        ),
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_010",
                "Therapeutic Exposure Status": "Other",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "10",
                **target,
            }
        ),
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_011",
                "Molecule Assessed for ADA INN Name": "Alpha",
                "Number of Patients analyzed for ADA": " 010 ",
                "Number of ADA+ patients": " 005 ",
                "Frequency of ADA+ patients": "50",
                **target,
            }
        ),
        # Exact duplicate of row 2: retained, never selected over the earlier row.
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_002",
                "Molecule Assessed for ADA INN Name": "Alpha",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "5",
                "Frequency of ADA+ patients": "50",
                **target,
            }
        ),
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_012",
                "Therapeutic Assessed for ADA ID": "T1",
                "Number of Patients analyzed for ADA": "1000",
                "Number of ADA+ patients": "480",
                "Frequency of ADA+ patients": "46.5",
                **target,
            }
        ),
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_013",
                "Therapeutic Assessed for ADA ID": "T1",
                "Number of Patients analyzed for ADA": "200",
                "Number of ADA+ patients": "98",
                "Frequency of ADA+ patients": "46",
                **target,
            }
        ),
    ]
    return rows


def _prepare(monkeypatch: pytest.MonkeyPatch, directory: Path) -> None:
    """Write the controlled dataset and make the router verify it."""
    _write_dataset(
        directory,
        clinical=_fixture_rows(),
        therapeutic=[
            _therapeutic(),
            _therapeutic(**{"Therapeutic ID": "T2"}),
            _therapeutic(**{"Therapeutic ID": "T2", "Species": "Human"}),
        ],
    )
    _pin_manifest(monkeypatch, directory)


def test_cohorts_returns_the_complete_source_order_snapshot(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path
) -> None:
    """AC2/AC3: contract keys, allowlist, raw text, duplicates and nulls."""
    _prepare(monkeypatch, v2_data_dir)

    response = client.get("/api/v2/cohorts", headers={"Accept-Encoding": "identity"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    payload = response.json()
    assert list(payload) == ["contract_version", "dataset_version", "total_rows", "items"]
    assert payload["contract_version"] == 1
    assert payload["dataset_version"] == "1.0.0"
    assert payload["total_rows"] == 15
    items = payload["items"]
    assert len(items) == 15
    assert [item["source_index"] for item in items] == list(range(1, 16))
    for item in items:
        assert set(item) == {"source_index", "clinical", "therapeutic", "derived"}
        assert list(item["clinical"]) == CLINICAL_ALLOWLIST
        assert set(item["derived"]) == DERIVED_FIELDS
        if item["therapeutic"] is not None:
            assert list(item["therapeutic"]) == THERAPEUTIC_ALLOWLIST
    # Raw source text stays verbatim and duplicate rows are both present.
    assert items[2]["clinical"]["Molecule Assessed for ADA INN Name"] == "  Alpha  "
    assert items[11]["clinical"]["Number of Patients analyzed for ADA"] == " 010 "
    assert items[1]["clinical"]["IDC Row identifier"] == "CT0001_A1_002"
    assert items[12]["clinical"]["IDC Row identifier"] == "CT0001_A1_002"
    assert items[1]["derived"]["cohort_key"] == items[12]["derived"]["cohort_key"]
    assert items[12]["derived"]["selected_timepoint"] is False
    # Join diagnostics: unmatched and ambiguous both yield null therapeutic.
    assert items[4]["therapeutic"] is None
    assert items[4]["derived"]["therapeutic_join_issue"] == "unmatched"
    assert items[5]["therapeutic"] is None
    assert items[5]["derived"]["therapeutic_join_issue"] == "ambiguous"
    assert items[1]["therapeutic"]["Therapeutic ID"] == "T1"
    # No sequence or patient-level data leaks into a response.
    assert '"sequences"' not in response.text


def test_identity_exposure_selection_and_wire_numbers(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path
) -> None:
    """AC3/AC4: keys, partitions, diagnostics, selection and exact numerals."""
    _prepare(monkeypatch, v2_data_dir)

    payload = client.get("/api/v2/cohorts", headers={"Accept-Encoding": "identity"}).json()
    items = payload["items"]
    derived = [item["derived"] for item in items]

    assert derived[0]["cohort_key"] == ["CT0001", "A1", "Anti-Testmab Antibodies"]
    assert derived[0]["row_sequence"] == 1
    assert derived[2]["cohort_key"] == ["CT0001", "A1", "Anti-Testmab Antibodies"]
    assert derived[2]["row_sequence"] == 3
    assert derived[6]["cohort_key"] is None
    assert derived[6]["identity_issue"] == "trial_mismatch"
    assert derived[6]["row_sequence"] == 6

    assert [row["exposure"] for row in derived] == [
        "exposed",
        "exposed",
        "naive",
        "naive",
        "exposed",
        "exposed",
        "exposed",
        "exposed",
        "exposed",
        "exposed",
        "excluded",
        "exposed",
        "exposed",
        "exposed",
        "exposed",
    ]
    assert derived[2]["is_exposed"] is False
    assert derived[3]["is_exposed"] is False
    assert derived[10]["is_exposed"] is False

    assert [row["count_issue"] for row in derived] == [
        None,
        None,
        None,
        None,
        None,
        None,
        "missing_n",
        "invalid_n",
        "missing_x",
        "invalid_x",
        None,
        None,
        None,
        None,
        None,
    ]
    assert derived[7]["has_ada_n"] is True
    assert derived[7]["ada_n"] is None
    assert derived[8]["ada_n"] == 5
    assert derived[8]["ada_x"] is None
    assert derived[10]["ada_n"] == 10

    # One selected row per valid key and partition; ties break on source order.
    selected = [row["selected_timepoint"] for row in derived]
    assert [index + 1 for index, flag in enumerate(selected) if flag] == [2, 4, 5]
    assert derived[1]["cohort_wilson95"] == derived[1]["wilson95"]
    assert derived[0]["cohort_wilson95"] is None

    # Exact wire tokens: 12-place rates, six-place Wilson bounds, endpoint zero.
    text = client.get("/api/v2/cohorts", headers={"Accept-Encoding": "identity"}).text
    assert '"ada_rate_percent":33.333333333333' in text
    assert '"ada_rate_percent":50,' in text
    assert '"source_ada_percent":33.333333333333' in text
    assert '"wilson95":[0.000000,' in text
    assert len(WILSON_TOKEN.findall(text)) == 11
    # Only the three selected rows carry a cohort interval.
    assert len(COHORT_WILSON_TOKEN.findall(text)) == 3
    assert '"cohort_wilson95":null' in text


def test_reporting_and_impact_wire_states(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path
) -> None:
    """AC5: reporting/impact states, zero NAb and raw values on the wire."""
    _prepare(monkeypatch, v2_data_dir)

    items = client.get("/api/v2/cohorts", headers={"Accept-Encoding": "identity"}).json()["items"]
    reported = items[1]["derived"]
    untested = items[2]["derived"]

    assert reported["has_assay_description"] is True
    assert reported["assay_reporting"] == "reported"
    assert reported["nab_reporting"] == "zero_positive"
    assert reported["has_nab"] is True
    assert reported["has_titer"] is True
    assert reported["pk_impact"] == "documented"
    assert reported["efficacy_impact"] == "investigated_without_effect"
    assert items[1]["clinical"]["ADA interpreted to impact PK"] == "Yes"

    assert untested["assay_reporting"] == "not_reported"
    assert untested["nab_reporting"] == "not_reported"
    assert untested["has_nab"] is False
    assert untested["has_titer"] is False
    assert untested["pk_impact"] == "not_reported"
    assert untested["efficacy_impact"] == "not_reported"


def test_meta_returns_provenance_metadata_and_same_snapshot_counts(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path
) -> None:
    """AC6: provenance, exact dictionaries and independently derived counts."""
    _prepare(monkeypatch, v2_data_dir)

    response = client.get("/api/v2/meta", headers={"Accept-Encoding": "identity"})

    assert response.status_code == 200
    payload = response.json()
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
    assert payload["contract_version"] == 1
    assert payload["dataset_version"] == "1.0.0"
    assert payload["source_commit"] == PINNED_REF
    assert payload["license"] == "CC BY 4.0"
    assert payload["doi"] == "10.3389/fimmu.2026.1816949"
    assert payload["clinical_context_notice"].startswith(
        "ADA rates of different therapeutics are not comparable"
    )

    controlled = payload["controlled_values"]
    assert list(controlled) == ["clinical", "therapeutic"]
    assert list(controlled["clinical"]) == list(CLINICAL_FIELDS)
    assert list(controlled["therapeutic"]) == list(THERAPEUTIC_FIELDS)
    assert controlled["clinical"]["Disease Indication Category"] == ["A", "B"]
    assert controlled["clinical"]["Trial ID"] is None
    assert controlled["therapeutic"]["Species"] == ["Human"]
    assert "Mouse" not in json.dumps(controlled)

    definitions = payload["column_definitions"]
    assert list(definitions) == ["clinical", "therapeutic"]
    assert list(definitions["clinical"]) == list(CLINICAL_FIELDS)
    assert list(definitions["therapeutic"]) == list(THERAPEUTIC_FIELDS)
    assert definitions["clinical"]["Trial ID"] == "Trial identifier."
    assert definitions["therapeutic"]["Therapeutic ID"] == ("Unique therapeutic identifier.")
    assert definitions["therapeutic"]["Species"] is None
    assert "Should not appear." not in json.dumps(definitions)

    assert payload["counts"] == {
        "source_rows": 15,
        "rows_with_ada_n": 14,
        "rows_by_exposure": {"exposed": 12, "naive": 2, "excluded": 1},
        "exposed_count_issues": {
            "missing_n": 1,
            "invalid_n": 1,
            "missing_x": 1,
            "invalid_x": 1,
        },
        "invalid_identity_by_exposure": {
            "exposed": {"malformed_id": 0, "trial_mismatch": 1, "missing_ada_target": 0},
            "naive": {"malformed_id": 0, "trial_mismatch": 0, "missing_ada_target": 0},
            "excluded": {"malformed_id": 0, "trial_mismatch": 0, "missing_ada_target": 0},
        },
        "selected_exposed": {
            "cohorts": 2,
            "distinct_trials": 2,
            "distinct_inns": 2,
            "sum_ada_n": 20,
            "with_assay_description": 1,
            "with_nab": 1,
            "with_titer": 1,
            "with_assay_sensitivity": 1,
            "with_pk_impact": 1,
            "with_efficacy_impact": 1,
            "with_hypersensitivity": 1,
        },
        "selected_naive": {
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
        },
        "source_discrepancies_exposed": {
            "over_0_5_through_2_pp": 1,
            "over_2_pp": 1,
        },
    }


@pytest.mark.parametrize(
    ("path", "query"),
    [
        ("/api/v2/cohorts", "page=1"),
        ("/api/v2/cohorts", "inn=Alpha"),
        ("/api/v2/meta", "x=1"),
        ("/api/v2/meta", "page=2&inn=Alpha"),
    ],
)
def test_any_query_parameter_is_rejected_with_the_fixed_422(path: str, query: str) -> None:
    """AC7: query keys are rejected before any data access."""
    response = client.get(f"{path}?{query}")

    assert response.status_code == 422
    assert response.json() == {"detail": "Unsupported query parameter"}


def test_gzip_and_identity_are_equivalent_with_representation_etags(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path
) -> None:
    """AC7: complete gzip/identity equivalence, Vary and per-representation ETag."""
    _prepare(monkeypatch, v2_data_dir)

    identity = client.get("/api/v2/cohorts", headers={"Accept-Encoding": "identity"})
    gzipped = client.get("/api/v2/cohorts", headers={"Accept-Encoding": "gzip"})

    assert identity.status_code == gzipped.status_code == 200
    assert "content-encoding" not in identity.headers
    assert gzipped.headers["content-encoding"] == "gzip"
    assert identity.headers["vary"] == "Accept-Encoding"
    assert gzipped.headers["vary"] == "Accept-Encoding"
    assert identity.json() == gzipped.json()
    assert gzipped.content == identity.content
    assert identity.headers["etag"] != gzipped.headers["etag"]

    # The router compresses exactly the identity bytes.
    assert (
        gzip.decompress(api_v2._cohorts_representation(True)[1])
        == (api_v2._cohorts_representation(False)[1])
    )

    # An explicit `q=0` refuses gzip even when it is listed.
    refused = client.get("/api/v2/cohorts", headers={"Accept-Encoding": "gzip;q=0"})
    assert "content-encoding" not in refused.headers
    assert refused.json() == identity.json()

    # An explicit gzip refusal outranks a positive wildcard.
    refused_wildcard = client.get("/api/v2/cohorts", headers={"Accept-Encoding": "gzip;q=0, *;q=1"})
    assert "content-encoding" not in refused_wildcard.headers
    assert refused_wildcard.json() == identity.json()

    # Positive control: the wildcard alone still selects gzip.
    wildcard = client.get("/api/v2/cohorts", headers={"Accept-Encoding": "*;q=1"})
    assert wildcard.status_code == 200
    assert wildcard.headers["content-encoding"] == "gzip"
    assert wildcard.json() == identity.json()

    # An explicit gzip quality beats a refusal in the wildcard.
    explicit_wins = client.get("/api/v2/cohorts", headers={"Accept-Encoding": "gzip;q=0.5, *;q=0"})
    assert explicit_wins.headers["content-encoding"] == "gzip"


@pytest.mark.parametrize("path", ["/api/v2/cohorts", "/api/v2/meta"])
def test_split_accept_encoding_field_lines_are_combined(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path, path: str
) -> None:
    """AC7: an explicit refusal in a later `Accept-Encoding` line is honored.

    HTTP permits the header to be split across repeated field lines. The
    negotiation must combine them in order, so a separately delivered
    `gzip;q=0` outranks an earlier positive wildcard instead of being ignored.
    """
    _prepare(monkeypatch, v2_data_dir)

    def get(*fields: str):
        return client.get(path, headers=[("Accept-Encoding", field) for field in fields])

    # Split refusal: wildcard first, explicit gzip refusal second.
    refused = get("*;q=1", "gzip;q=0")
    assert refused.status_code == 200
    assert "content-encoding" not in refused.headers
    assert refused.json() == get("identity").json()

    # Order does not matter: explicit refusal first, wildcard second.
    refused_reversed = get("gzip;q=0", "*;q=1")
    assert "content-encoding" not in refused_reversed.headers
    assert refused_reversed.json() == refused.json()

    # Positive control: split fields that accept gzip still select gzip.
    accepted = get("identity;q=1", "gzip;q=1")
    assert accepted.status_code == 200
    assert accepted.headers["content-encoding"] == "gzip"


def test_gzip_bytes_are_deterministic_and_meta_revalidates_across_encodes(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path
) -> None:
    """AC7: gzip headers carry mtime 0 and uncached `/meta` keeps its strong ETag."""
    _prepare(monkeypatch, v2_data_dir)

    cohorts = client.get("/api/v2/cohorts", headers={"Accept-Encoding": "gzip"})
    meta_first = client.get("/api/v2/meta", headers={"Accept-Encoding": "gzip"})
    meta_second = client.get("/api/v2/meta", headers={"Accept-Encoding": "gzip"})

    # Both handlers emit a fixed zero timestamp instead of a current-time header.
    # The test client decodes the body, so the encoded bytes are checked directly.
    cohorts_body = api_v2._cohorts_representation(True)[1]
    assert gzip.decompress(cohorts_body) == api_v2._cohorts_representation(False)[1]
    for body in (cohorts_body, api_v2._gzip(b"{}")):
        assert body[4:8] == b"\x00\x00\x00\x00"
    assert cohorts.status_code == meta_first.status_code == 200
    # `/meta` is encoded per request, so two encodes must produce one ETag.
    assert meta_first.headers["etag"] == meta_second.headers["etag"]
    revalidated = client.get(
        "/api/v2/meta",
        headers={"Accept-Encoding": "gzip", "If-None-Match": meta_first.headers["etag"]},
    )
    assert revalidated.status_code == 304
    assert revalidated.content == b""


def test_matching_validator_returns_an_empty_304(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path
) -> None:
    """AC7: a matching validator on an available representation is an empty 304."""
    _prepare(monkeypatch, v2_data_dir)
    first = client.get("/api/v2/cohorts", headers={"Accept-Encoding": "gzip"})
    etag = first.headers["etag"]

    revalidated = client.get(
        "/api/v2/cohorts",
        headers={"Accept-Encoding": "gzip", "If-None-Match": etag},
    )

    assert revalidated.status_code == 304
    assert revalidated.content == b""
    assert revalidated.headers["etag"] == etag
    assert revalidated.headers["vary"] == "Accept-Encoding"

    # The validator belongs to one representation only.
    other_representation = client.get(
        "/api/v2/cohorts",
        headers={"Accept-Encoding": "identity", "If-None-Match": etag},
    )
    assert other_representation.status_code == 200
    assert other_representation.json() == first.json()


@pytest.mark.parametrize("path", ["/api/v2/cohorts", "/api/v2/meta"])
def test_split_if_none_match_field_lines_are_combined(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path, path: str
) -> None:
    """AC7: a validator in a later `If-None-Match` field line still matches.

    `If-None-Match` is a list-valued request field and HTTP permits it to be
    split across repeated field lines. Reading only the first line would answer
    200 even though a later line carries the current strong ETag.
    """
    _prepare(monkeypatch, v2_data_dir)
    first = client.get(path, headers={"Accept-Encoding": "identity"})
    assert first.status_code == 200
    etag = first.headers["etag"]

    def get(*fields: str):
        headers = [("Accept-Encoding", "identity")]
        headers += [("If-None-Match", field) for field in fields]
        return client.get(path, headers=headers)

    # The matching validator arrives in the second field line only.
    revalidated = get('"sha256-not-the-current-body"', etag)
    assert revalidated.status_code == 304
    assert revalidated.content == b""
    assert revalidated.headers["etag"] == etag
    assert revalidated.headers["vary"] == "Accept-Encoding"

    # Field-line order does not matter for a match.
    revalidated_first = get(etag, '"sha256-not-the-current-body"')
    assert revalidated_first.status_code == 304
    assert revalidated_first.content == b""

    # Control: two nonmatching field lines must still produce a full 200.
    unmatched = get('"sha256-not-the-current-body"', '"sha256-not-the-current-body-either"')
    assert unmatched.status_code == 200
    assert unmatched.content
    assert unmatched.json() == first.json()


@pytest.mark.parametrize("path", ["/api/v2/cohorts", "/api/v2/meta"])
def test_quoted_entity_tag_with_comma_and_asterisk_is_not_the_wildcard(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path, path: str
) -> None:
    """AC7: list separators only count outside quoted entity tags.

    A quoted entity tag is opaque: `"other,*,tag"` is one nonmatching validator,
    not the wildcard plus extra text. Only a standalone `*` field value matches
    every representation.
    """
    _prepare(monkeypatch, v2_data_dir)
    first = client.get(path, headers={"Accept-Encoding": "identity"})
    assert first.status_code == 200
    etag = first.headers["etag"]

    def get(field: str):
        return client.get(path, headers={"Accept-Encoding": "identity", "If-None-Match": field})

    # One quoted opaque tag whose text contains a comma and an asterisk.
    quoted = get('"other,*,tag"')
    assert quoted.status_code == 200
    assert quoted.content
    assert quoted.json() == first.json()

    # A quoted asterisk is still an opaque tag, not the wildcard.
    quoted_wildcard = get('"*"')
    assert quoted_wildcard.status_code == 200
    assert quoted_wildcard.json() == first.json()

    # The quoted tag, then a real list separator, then the current validator.
    mixed = get(f'"other,*,tag", {etag}')
    assert mixed.status_code == 304
    assert mixed.content == b""

    # An actual validator match is an empty 304.
    actual = get(etag)
    assert actual.status_code == 304
    assert actual.content == b""

    # A standalone wildcard still matches every available representation.
    wildcard = get("*")
    assert wildcard.status_code == 304
    assert wildcard.content == b""


@pytest.mark.parametrize("path", ["/api/v2/cohorts", "/api/v2/meta"])
def test_wildcard_is_only_the_standalone_field_value(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path, path: str
) -> None:
    """AC7: a bare `*` inside a list is not the wildcard.

    Only an `If-None-Match` field whose entire combined value is `*` matches
    every representation. A `*` token next to another entity tag is not a
    wildcard, so a list of nonmatching validators must return the full 200.
    """
    _prepare(monkeypatch, v2_data_dir)
    first = client.get(path, headers={"Accept-Encoding": "identity"})
    assert first.status_code == 200
    etag = first.headers["etag"]

    def get(field: str):
        return client.get(path, headers={"Accept-Encoding": "identity", "If-None-Match": field})

    # A bare wildcard mixed with a nonmatching tag is not a wildcard match.
    listed = get('"other", *')
    assert listed.status_code == 200
    assert listed.content
    assert listed.json() == first.json()

    # Position inside the list does not turn the bare asterisk into the wildcard.
    listed_first = get('*, "other"')
    assert listed_first.status_code == 200
    assert listed_first.content
    assert listed_first.json() == first.json()

    # Repeated field lines that combine into a list are not standalone either.
    split = client.get(
        path,
        headers=[
            ("Accept-Encoding", "identity"),
            ("If-None-Match", '"other"'),
            ("If-None-Match", "*"),
        ],
    )
    assert split.status_code == 200
    assert split.content
    assert split.json() == first.json()

    # The standalone wildcard still matches, alone in one field.
    standalone = get("*")
    assert standalone.status_code == 304
    assert standalone.content == b""

    # A real validator inside a list with an asterisk is still a match.
    listed_match = get(f"*, {etag}")
    assert listed_match.status_code == 304
    assert listed_match.content == b""


def _row(
    identifier: str, *, target: str = "Anti-Testmab Antibodies", **overrides: str
) -> dict[str, str]:
    """One clinical row whose trial prefix matches its row identifier."""
    values = {
        "Trial ID": identifier.split("_", 1)[0],
        "IDC Row identifier": identifier,
        "Immunogenicity testing": target,
        "Therapeutic Assessed for ADA ID": "T1",
    }
    values.update(overrides)
    return _clinical(**values)


def _prepare_rows(
    monkeypatch: pytest.MonkeyPatch, directory: Path, rows: list[dict[str, str]]
) -> None:
    _write_dataset(directory, clinical=rows)
    _pin_manifest(monkeypatch, directory)


def test_identity_and_exposure_diagnostics_on_the_wire(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path
) -> None:
    """AC3: malformed IDs, trial mismatch, blank/distinct targets, blank status."""
    rows = [
        _row("CT0001_A1_001"),
        _row("not-a-row-id"),
        _row("CT0002_A1_001", **{"Trial ID": "CT0001"}),
        _row("CT0001_A1_002", target=""),
        _row("bad", target="", **{"Trial ID": "CT9999"}),
        _row("CT0001_A2_001", **{"Trial Arm Description": "Arm one"}),
        _row(
            "CT0001_A2_002",
            target="Anti-Other Antibodies",
            **{"Trial Arm Description": "Arm two"},
        ),
        _row(
            "CT0001_A2_003",
            **{"Trial Arm Description": "Arm one, worded differently"},
        ),
        _row("CT0001_A3_001", **{"Therapeutic Exposure Status": ""}),
        _row("CT0001_A4_001", **{"Therapeutic Exposure Status": "Therapeutic Naïve"}),
        _row("CT0001_A5_001", **{"Therapeutic Exposure Status": "Unknown"}),
    ]
    _prepare_rows(monkeypatch, v2_data_dir, rows)

    payload = client.get("/api/v2/cohorts", headers={"Accept-Encoding": "identity"}).json()
    items = payload["items"]
    derived = [item["derived"] for item in items]

    # Every row is retained; identity failures null the key and set the issue.
    assert payload["total_rows"] == 11
    assert derived[1]["cohort_key"] is None
    assert derived[1]["identity_issue"] == "malformed_id"
    assert derived[2]["identity_issue"] == "trial_mismatch"
    assert derived[3]["identity_issue"] == "missing_ada_target"
    assert derived[3]["cohort_key"] is None
    # Precedence: malformed identifier outranks the trial mismatch and blank target.
    assert derived[4]["identity_issue"] == "malformed_id"

    # The arm ID is parsed, and the ADA target (not the arm text) is the key.
    assert derived[5]["cohort_key"] == ["CT0001", "A2", "Anti-Testmab Antibodies"]
    assert derived[6]["cohort_key"] == ["CT0001", "A2", "Anti-Other Antibodies"]
    assert derived[7]["cohort_key"] == derived[5]["cohort_key"]
    assert derived[5]["row_sequence"] == 1
    assert derived[7]["row_sequence"] == 3

    # Blank/unknown status is excluded; the accented naive spelling is naive.
    assert derived[8]["exposure"] == "excluded"
    assert derived[8]["is_exposed"] is False
    assert derived[9]["exposure"] == "naive"
    assert derived[9]["is_exposed"] is False
    assert derived[10]["exposure"] == "excluded"

    counts = client.get("/api/v2/meta", headers={"Accept-Encoding": "identity"}).json()["counts"]
    assert counts["rows_by_exposure"] == {"exposed": 8, "naive": 1, "excluded": 2}
    assert counts["invalid_identity_by_exposure"] == {
        "exposed": {"malformed_id": 2, "trial_mismatch": 1, "missing_ada_target": 1},
        "naive": {"malformed_id": 0, "trial_mismatch": 0, "missing_ada_target": 0},
        "excluded": {"malformed_id": 0, "trial_mismatch": 0, "missing_ada_target": 0},
    }


def _expected_wilson(x: int, n: int) -> tuple[str, str]:
    """An independent two-sided 95% Wilson interval, six places half-even."""
    with localcontext() as context:
        context.prec = 80
        z = Decimal("1.959963984540054")
        count = Decimal(n)
        proportion = Decimal(x) / count
        z_squared = z * z
        denominator = 1 + z_squared / count
        center = (proportion + z_squared / (2 * count)) / denominator
        variance = proportion * (1 - proportion) / count + z_squared / (4 * count * count)
        margin = z * variance.sqrt() / denominator
        lower = max(Decimal(0), 100 * (center - margin))
        upper = min(Decimal(100), 100 * (center + margin))
        step = Decimal("0.000001")
        return (
            format(lower.quantize(step, rounding=ROUND_HALF_EVEN), "f"),
            format(upper.quantize(step, rounding=ROUND_HALF_EVEN), "f"),
        )


def test_count_discrepancy_and_wilson_wire_values(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path
) -> None:
    """AC4: typed nulls, discrepancy boundaries and exact Wilson tokens over HTTP."""
    rows = [
        _row(
            "CT0001_A1_001",
            **{
                "Number of Patients analyzed for ADA": "200",
                "Number of ADA+ patients": "101",
                "Frequency of ADA+ patients": "50",
            },
        ),
        _row(
            "CT0002_A1_001",
            **{
                "Number of Patients analyzed for ADA": "2000",
                "Number of ADA+ patients": "1011",
                "Frequency of ADA+ patients": "50",
            },
        ),
        _row(
            "CT0003_A1_001",
            **{
                "Number of Patients analyzed for ADA": "100",
                "Number of ADA+ patients": "5",
                "Frequency of ADA+ patients": "2",
            },
        ),
        _row(
            "CT0004_A1_001",
            **{
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "5",
                "Frequency of ADA+ patients": "",
            },
        ),
        _row(
            "CT0005_A1_001",
            **{
                "Number of Patients analyzed for ADA": "",
                "Number of ADA+ patients": "2",
                "Frequency of ADA+ patients": "50",
            },
        ),
        _row(
            "CT0006_A1_001",
            **{
                "Number of Patients analyzed for ADA": "-1",
                "Number of ADA+ patients": "2",
                "Frequency of ADA+ patients": "",
            },
        ),
        _row(
            "CT0007_A1_001",
            **{
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "",
                "Frequency of ADA+ patients": "",
            },
        ),
        _row(
            "CT0008_A1_001",
            **{
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "11",
                "Frequency of ADA+ patients": "",
            },
        ),
        _row(
            "CT0009_A1_001",
            **{
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "0",
                "Frequency of ADA+ patients": "0",
            },
        ),
        _row(
            "CT0010_A1_001",
            **{
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "10",
                "Frequency of ADA+ patients": "100",
            },
        ),
        _row(
            "CT0011_A1_001",
            **{
                "Number of Patients analyzed for ADA": "7",
                "Number of ADA+ patients": "2",
                "Frequency of ADA+ patients": "",
            },
        ),
    ]
    _prepare_rows(monkeypatch, v2_data_dir, rows)

    response = client.get("/api/v2/cohorts", headers={"Accept-Encoding": "identity"})
    derived = [item["derived"] for item in response.json()["items"]]

    # Exactly 0.5 pp is not a discrepancy; above it falls in the first band.
    assert '"ada_discrepancy_pp":0.5,"ada_discrepancy_flag":false' in response.text
    assert derived[1]["ada_discrepancy_flag"] is True
    assert float(derived[1]["ada_discrepancy_pp"]) == 0.55
    assert derived[2]["ada_discrepancy_flag"] is True
    assert float(derived[2]["ada_discrepancy_pp"]) == 3.0
    # A blank source percentage leaves both discrepancy fields null.
    assert derived[3]["ada_discrepancy_pp"] is None
    assert derived[3]["ada_discrepancy_flag"] is None

    # Typed nulls accompany every count diagnostic.
    assert derived[4]["count_issue"] == "missing_n"
    assert derived[4]["has_ada_n"] is False
    assert (derived[4]["ada_n"], derived[4]["ada_x"], derived[4]["ada_rate_percent"]) == (
        None,
        None,
        None,
    )
    assert derived[4]["source_ada_percent"] == 50
    assert derived[5]["count_issue"] == "invalid_n"
    assert derived[5]["ada_n"] is None
    assert derived[6]["count_issue"] == "missing_x"
    assert derived[6]["ada_n"] == 10 and derived[6]["ada_x"] is None
    assert derived[6]["ada_rate_percent"] is None
    assert derived[7]["count_issue"] == "invalid_x"
    assert derived[7]["ada_n"] == 10 and derived[7]["ada_x"] is None

    text = response.text
    for index, (x, n) in [(8, (0, 10)), (9, (10, 10)), (10, (2, 7))]:
        lower, upper = _expected_wilson(x, n)
        token = f'"wilson95":[{lower},{upper}]'
        assert token in text, token
        assert derived[index]["wilson95"] == [float(f"{lower}"), float(f"{upper}")]
    assert '"ada_n":null,"ada_x":null,"ada_rate_percent":null' in text

    counts = client.get("/api/v2/meta", headers={"Accept-Encoding": "identity"}).json()["counts"]
    assert counts["source_discrepancies_exposed"] == {
        "over_0_5_through_2_pp": 1,
        "over_2_pp": 1,
    }


#: The four owner-confirmed impact narratives, verbatim from the frozen spec.
PINNED_PK_INFLIXIMAB_LOW = (
    "antibodies to infliximab was associated with low serum infliximab "
    "concentrations over time and undetectable steady-state trough "
    "concentrations at week 22"
)
PINNED_PK_INFLIXIMAB_RAPID = (
    "In ATI-positive patients, infliximab was rapidly eliminated from the serum, "
    "and had fallen below the limit of quantitation (0.1μg/mL) at the time of 8 "
    "weeks postinfusion"
)
PINNED_EFFICACY_INFLIXIMAB = (
    "Among patients who achieved PASI 75 at week 10, 39% (20) who were positive "
    "for antibodies to infliximab maintained this response through week 50 "
    "compared with 81% (106) and 96% (22) of antibody-negative and inconclusive "
    "patients, respectively."
)
PINNED_PK_INFLIXIMAB_TROUGH = (
    "Trough levels of patients with  anti-infliximab antibodies were significantly "
    "lower than those without the antibodies"
)


def test_reporting_and_impact_wire_matrix(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path
) -> None:
    """AC5: explicit untested, bare `No`, zero positives, all states and exceptions."""
    rows = [
        _row(
            "CT0001_A1_001",
            **{
                "ADA detection assay used": "Not tested",
                "nADAs detected": "Not tested",
                "ADA interpreted to impact PK": "",
                "ADA interpreted to impact Efficacy": "Not reported",
            },
        ),
        _row(
            "CT0002_A1_001",
            **{
                "nADAs detected": "No",
                "ADA interpreted to impact PK": "Yes",
                "ADA interpreted to impact Efficacy": "No",
            },
        ),
        _row(
            "CT0003_A1_001",
            **{
                "Number of patients analyzed for nADA": "10",
                "Number of patients with nADAs": "0",
                "ADA interpreted to impact PK": "Inconclusive",
                "ADA interpreted to impact Efficacy": "Investigator narrative",
            },
        ),
        _row(
            "CT0004_A1_001",
            **{
                "Number of patients analyzed for nADA": "10",
                "Number of patients with nADAs": "3",
                "Average ADA titers": "100",
                "ADA interpreted to impact PK": "  yes  ",
                "ADA interpreted to impact Efficacy": "NO",
            },
        ),
        _row(
            "CT0684_A1_001",
            **{"ADA interpreted to impact PK": PINNED_PK_INFLIXIMAB_LOW},
        ),
        _row(
            "CT0714_A1_001",
            **{"ADA interpreted to impact PK": PINNED_PK_INFLIXIMAB_RAPID},
        ),
        _row(
            "CT0717_A1_001",
            **{"ADA interpreted to impact Efficacy": PINNED_EFFICACY_INFLIXIMAB},
        ),
        _row(
            "CT0719_A2_001",
            **{"ADA interpreted to impact PK": PINNED_PK_INFLIXIMAB_TROUGH},
        ),
        # Changed-text control on a pinned identifier.
        _row(
            "CT0684_A1_001",
            **{
                "ADA interpreted to impact PK": "antibodies to infliximab were "
                "associated with low serum concentrations"
            },
        ),
        # Exact pinned text on a different identifier.
        _row(
            "CT0685_A1_001",
            **{"ADA interpreted to impact PK": PINNED_PK_INFLIXIMAB_LOW},
        ),
        # Pinned identifier and field, text changed by one trailing space.
        _row(
            "CT0717_A1_001",
            **{"ADA interpreted to impact Efficacy": PINNED_EFFICACY_INFLIXIMAB + " "},
        ),
        # A recorded result outranks an explicit `Not tested` marker.
        _row(
            "CT0005_A1_001",
            **{
                "nADAs detected": "Not tested",
                "Number of patients analyzed for nADA": "10",
                "Number of patients with nADAs": "2",
            },
        ),
        # A valid quantitative frequency alone counts as reported.
        _row(
            "CT0006_A1_001",
            **{"Frequency nADA+ patients reported": "5"},
        ),
    ]
    _prepare_rows(monkeypatch, v2_data_dir, rows)

    response = client.get("/api/v2/cohorts", headers={"Accept-Encoding": "identity"})
    items = response.json()["items"]
    derived = [item["derived"] for item in items]

    assert derived[0]["assay_reporting"] == "not_tested"
    assert derived[0]["nab_reporting"] == "not_tested"
    assert derived[0]["has_nab"] is False
    assert derived[0]["has_titer"] is False
    assert derived[0]["pk_impact"] == "not_reported"
    assert derived[0]["efficacy_impact"] == "not_reported"

    # A bare `No` detection is a recorded result, never zero positives.
    assert derived[1]["nab_reporting"] == "reported"
    assert derived[1]["has_nab"] is True
    assert derived[1]["pk_impact"] == "documented"
    assert derived[1]["efficacy_impact"] == "investigated_without_effect"

    assert derived[2]["nab_reporting"] == "zero_positive"
    assert derived[2]["has_nab"] is True
    assert derived[2]["has_titer"] is False
    assert derived[2]["pk_impact"] == "inconclusive"
    assert derived[2]["efficacy_impact"] == "inconclusive"

    # Trimmed/case-folded classification keeps the raw text.
    assert derived[3]["nab_reporting"] == "reported"
    assert derived[3]["has_titer"] is True
    assert derived[3]["pk_impact"] == "documented"
    assert items[3]["clinical"]["ADA interpreted to impact PK"] == "  yes  "
    assert derived[3]["efficacy_impact"] == "investigated_without_effect"
    assert items[3]["clinical"]["ADA interpreted to impact Efficacy"] == "NO"

    # The four pinned exceptions are documented and keep their exact text.
    for index, field, raw in [
        (4, "ADA interpreted to impact PK", PINNED_PK_INFLIXIMAB_LOW),
        (5, "ADA interpreted to impact PK", PINNED_PK_INFLIXIMAB_RAPID),
        (6, "ADA interpreted to impact Efficacy", PINNED_EFFICACY_INFLIXIMAB),
        (7, "ADA interpreted to impact PK", PINNED_PK_INFLIXIMAB_TROUGH),
    ]:
        state = "pk_impact" if field.endswith("PK") else "efficacy_impact"
        assert derived[index][state] == "documented"
        assert items[index]["clinical"][field] == raw

    # Changed text controls: same ID different text, other ID same text,
    # and a trailing space all fail the exact exception match.
    assert derived[8]["pk_impact"] == "inconclusive"
    assert derived[9]["pk_impact"] == "inconclusive"
    assert derived[10]["efficacy_impact"] == "inconclusive"

    # A recorded result takes precedence; a valid frequency is reported.
    assert derived[11]["nab_reporting"] == "reported"
    assert derived[12]["nab_reporting"] == "reported"

    assert PINNED_PK_INFLIXIMAB_TROUGH.encode("utf-8") in response.content
    assert PINNED_EFFICACY_INFLIXIMAB.encode("utf-8") in response.content


@pytest.mark.parametrize("missing", V2_RUNTIME_FILES)
def test_a_missing_required_input_returns_the_fixed_503(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path, missing: str
) -> None:
    """AC7: each missing runtime input is the fixed 503 with no paths."""
    _prepare(monkeypatch, v2_data_dir)
    (v2_data_dir / missing).unlink()

    response = client.get("/api/v2/cohorts")

    assert response.status_code == 503
    assert response.json() == {"detail": "Data not available"}
    assert missing not in response.text
    assert str(v2_data_dir) not in response.text


def test_a_digest_mismatch_returns_the_fixed_503_and_recovers_after_restore(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path
) -> None:
    """AC7: bytes changed after pinning are the fixed 503; restoring recovers.

    The tampered file stays structurally valid (one cell changes), so a router
    that skipped digest verification and only relied on CSV parsing would
    answer 200. The expected digest is never repinned: restoring the original
    bytes alone must bring both routes back.
    """
    _prepare(monkeypatch, v2_data_dir)
    original = (v2_data_dir / "clinical_trials.csv").read_bytes()
    tampered = original.replace(b"33.333333333333", b"44.444444444444", 1)
    assert tampered != original
    _rewrite(v2_data_dir, "clinical_trials.csv", tampered)
    # The tampered bytes are still a structurally valid CSV with one changed cell.
    parsed = list(csv.DictReader(io.StringIO(tampered.decode("utf-8"))))
    assert parsed and parsed[0]["Frequency of ADA+ patients"] == "44.444444444444"

    for path in ("/api/v2/cohorts", "/api/v2/meta"):
        response = client.get(path)
        assert response.status_code == 503
        assert response.json() == {"detail": "Data not available"}
        assert "clinical_trials.csv" not in response.text
        assert str(v2_data_dir) not in response.text

    # Restore the original bytes; the manifest is untouched, so no repinning.
    _rewrite(v2_data_dir, "clinical_trials.csv", original)
    recovered = client.get("/api/v2/cohorts")
    assert recovered.status_code == 200
    etag = recovered.headers["etag"]
    meta = client.get("/api/v2/meta")
    assert meta.status_code == 200
    assert meta.json()["counts"]["source_rows"] == len(_fixture_rows())
    assert client.get("/api/v2/cohorts", headers={"If-None-Match": etag}).status_code == 304


@pytest.mark.parametrize(
    "case",
    ["invalid_utf8", "short_record", "wide_record", "missing_header", "duplicate_definition"],
)
def test_structural_failures_return_the_fixed_503(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path, case: str
) -> None:
    """AC7: checksum-matched structural failures reach the parser and 503."""
    _prepare(monkeypatch, v2_data_dir)
    valid = _csv_bytes(CLINICAL_FIELDS, [_clinical()])
    header, _, record = valid.partition(b"\r\n")
    record = record.rstrip(b"\r\n")
    if case == "invalid_utf8":
        payload = b"\xff\xfe\x00bad"
    elif case == "short_record":
        payload = header + b"\r\n" + b",".join(record.split(b",")[:-1]) + b"\r\n"
    elif case == "wide_record":
        payload = header + b"\r\n" + record + b",extra\r\n"
    elif case == "missing_header":
        payload = (
            ",".join(field for field in CLINICAL_FIELDS if field != "Trial ID").encode()
            + b"\r\n"
            + ",".join(
                _clinical()[field] for field in CLINICAL_FIELDS if field != "Trial ID"
            ).encode()
            + b"\r\n"
        )
    else:
        # A repeated definition for the same mapped (Table, Column Header).
        _rewrite(
            v2_data_dir,
            "variables_explained.csv",
            _csv_bytes(
                VARIABLES_FIELDS,
                [
                    {
                        "Table": "clinical_trials",
                        "Column Header": "Trial ID",
                        "Explanation": "Trial identifier.",
                    },
                    {
                        "Table": "clinical_trials",
                        "Column Header": "Trial ID",
                        "Explanation": "Trial identifier, repeated.",
                    },
                ],
            ),
        )
        payload = None
    if payload is not None:
        _rewrite(v2_data_dir, "clinical_trials.csv", payload)
    # The manifest is checksum-matched to the broken fixture bytes, so the
    # failure comes from strict parsing and not from digest verification.
    _pin_manifest(monkeypatch, v2_data_dir)

    for path in ("/api/v2/cohorts", "/api/v2/meta"):
        response = client.get(path)
        assert response.status_code == 503
        assert response.json() == {"detail": "Data not available"}


def test_a_failed_load_is_not_cached_and_cross_route_reuses_the_snapshot(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path
) -> None:
    """AC7: a failure retries, a later success is cached and shared by both routes."""
    _prepare(monkeypatch, v2_data_dir)
    valid = (v2_data_dir / "clinical_trials.csv").read_bytes()
    _rewrite(v2_data_dir, "clinical_trials.csv", b"\xff\xfe\x00bad")
    _pin_manifest(monkeypatch, v2_data_dir)

    assert client.get("/api/v2/cohorts").status_code == 503
    assert client.get("/api/v2/meta").status_code == 503

    # Restore a valid fixture and pin it, without restarting the application.
    _rewrite(v2_data_dir, "clinical_trials.csv", valid)
    _pin_manifest(monkeypatch, v2_data_dir)
    recovered = client.get("/api/v2/cohorts")
    assert recovered.status_code == 200
    etag = recovered.headers["etag"]

    # The successful snapshot is reused across routes: deleting every input
    # leaves both endpoints serving the cached snapshot.
    for name in V2_RUNTIME_FILES:
        (v2_data_dir / name).unlink()
    meta = client.get("/api/v2/meta")
    assert meta.status_code == 200
    assert meta.json()["counts"]["source_rows"] == len(_fixture_rows())
    cached = client.get("/api/v2/cohorts", headers={"If-None-Match": etag})
    assert cached.status_code == 304
    again = client.get("/api/v2/cohorts")
    assert again.status_code == 200
    assert again.headers["etag"] == etag


def test_v2_failure_leaves_v1_and_health_unchanged(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path
) -> None:
    """AC1/AC7: an unavailable v2 snapshot never changes v1 or `/health`."""
    (v2_data_dir / "clinical_trials.csv").unlink(missing_ok=True)
    cohorts = [
        Cohort(
            row_id="CT9999_A1_001",
            trial_id="CT9999",
            inn_name="Testmab",
            indication_category="Healthy volunteers",
            route="Subcutaneous",
            n_analyzed=100,
            n_ada_positive=5,
            ada_frequency_percent=5.0,
        )
    ]
    app.dependency_overrides[get_cohorts] = lambda: cohorts
    try:
        assert client.get("/api/cohorts").status_code == 200
        assert client.get("/api/cohorts").json()["total"] == 1
        assert client.get("/api/v2/cohorts").status_code == 503
        assert client.get("/api/v2/meta").status_code == 503
        assert client.get("/health").json()["status"] == "ok"
    finally:
        app.dependency_overrides.pop(get_cohorts, None)
        reset_cohorts_cache()


def test_openapi_documents_v2_provenance_and_comparability() -> None:
    """AC1/AC7: both v2 operations carry provenance and comparability limits."""
    schema = client.get("/openapi.json").json()

    assert "/api/cohorts" in schema["paths"]
    for path in ("/api/v2/cohorts", "/api/v2/meta"):
        operation = schema["paths"][path]["get"]
        description = operation["description"]
        assert "CC BY 4.0" in description
        assert PINNED_REF in description
        assert "clinical context" in description
        assert "not directly comparable" in description
