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


def _patch_loader(monkeypatch: pytest.MonkeyPatch, digests: dict[str, str] | None = None) -> None:
    """Make the router verify the current bytes (or an explicit digest map)."""
    from ida.data_v2 import load_snapshot as real_load

    def _current(directory: Path) -> dict[str, str]:
        if digests is not None:
            return dict(digests)
        return {
            name: (
                hashlib.sha256((directory / name).read_bytes()).hexdigest()
                if (directory / name).exists()
                else "0" * 64
            )
            for name in V2_RUNTIME_FILES
        }

    def _load(directory: Path) -> object:
        return real_load(Path(directory), expected_digests=_current(Path(directory)))

    monkeypatch.setattr(api_v2, "load_snapshot", _load)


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
    _patch_loader(monkeypatch)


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
        assert list(item["clinical"]) == list(CLINICAL_FIELDS)
        assert set(item["derived"]) == DERIVED_FIELDS
        if item["therapeutic"] is not None:
            assert list(item["therapeutic"]) == list(THERAPEUTIC_FIELDS)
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


def test_a_digest_mismatch_returns_the_fixed_503(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path
) -> None:
    """AC7: a checksum mismatch is the fixed 503, not a partial snapshot."""
    _prepare(monkeypatch, v2_data_dir)
    digests = {
        name: hashlib.sha256((v2_data_dir / name).read_bytes()).hexdigest()
        for name in V2_RUNTIME_FILES
    }
    digests["clinical_trials.csv"] = hashlib.sha256(b"tampered").hexdigest()
    _patch_loader(monkeypatch, digests)

    for path in ("/api/v2/cohorts", "/api/v2/meta"):
        response = client.get(path)
        assert response.status_code == 503
        assert response.json() == {"detail": "Data not available"}


def _rewrite_clinical(payload: bytes, v2_data_dir: Path) -> None:
    (v2_data_dir / "clinical_trials.csv").write_bytes(payload)


@pytest.mark.parametrize("case", ["invalid_utf8", "short_record", "wide_record", "missing_header"])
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
    else:
        payload = (
            ",".join(field for field in CLINICAL_FIELDS if field != "Trial ID").encode()
            + b"\r\n"
            + ",".join(
                _clinical()[field] for field in CLINICAL_FIELDS if field != "Trial ID"
            ).encode()
            + b"\r\n"
        )
    _rewrite_clinical(payload, v2_data_dir)

    response = client.get("/api/v2/cohorts")

    assert response.status_code == 503
    assert response.json() == {"detail": "Data not available"}


def test_a_failed_load_is_not_cached_and_a_successful_snapshot_is(
    monkeypatch: pytest.MonkeyPatch, v2_data_dir: Path
) -> None:
    """AC7: failures are retried; a later success is reused without re-reading."""
    _prepare(monkeypatch, v2_data_dir)
    valid = (v2_data_dir / "clinical_trials.csv").read_bytes()
    _rewrite_clinical(b"\xff\xfe\x00bad", v2_data_dir)

    first = client.get("/api/v2/cohorts")
    assert first.status_code == 503

    _rewrite_clinical(valid, v2_data_dir)
    recovered = client.get("/api/v2/cohorts")
    assert recovered.status_code == 200
    etag = recovered.headers["etag"]

    # The successful snapshot is cached: deleting every input keeps serving it.
    for name in V2_RUNTIME_FILES:
        (v2_data_dir / name).unlink()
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
    _patch_loader(monkeypatch)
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
