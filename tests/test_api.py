"""Tests for the JSON interface (spec 001, AC17 to AC19 and AC25, JSON part of AC22).

The endpoint `GET /api/cohorts` serves the same filtered, paginated cohorts as
the web interface, but with the numbers as loaded (no rounding) and `null` for
missing values. Tests never read `data/idc/`: the dependency is replaced with
fixture or synthetic cohorts.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections.abc import Callable, Iterator
from dataclasses import asdict
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ida.app import app, get_cohorts, reset_cohorts_cache
from ida.data import load_cohorts
from ida.models import Cohort

#: The field names from AC2, in the order of the `Cohort` dataclass.
COHORT_FIELDS = {
    "row_id",
    "trial_id",
    "inn_name",
    "indication_category",
    "route",
    "n_analyzed",
    "n_ada_positive",
    "ada_frequency_percent",
}

client = TestClient(app)


@pytest.fixture
def use_cohorts() -> Iterator[Callable[[list[Cohort]], TestClient]]:
    """Replace the `get_cohorts` dependency with the given cohorts."""

    def _use(cohorts: list[Cohort]) -> TestClient:
        app.dependency_overrides[get_cohorts] = lambda: cohorts
        return client

    yield _use
    app.dependency_overrides.pop(get_cohorts, None)


def synthetic_cohorts(
    make_cohort: Callable[..., Cohort], count: int, **overrides: object
) -> list[Cohort]:
    """Return `count` distinct synthetic cohorts in file order."""
    return [
        make_cohort(row_id=f"CT{index:04d}_A1_001", trial_id=f"CT{index:04d}", **overrides)
        for index in range(count)
    ]


def test_ac17_serves_all_fixture_cohorts_with_the_contract_keys(
    use_cohorts: Callable[[list[Cohort]], TestClient], cohorts_csv: Path
) -> None:
    """AC17: 200, the four response keys and 30 items with exactly the AC2 fields."""
    cohorts = load_cohorts(cohorts_csv)
    response = use_cohorts(cohorts).get("/api/cohorts")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    payload = response.json()
    assert set(payload) == {"total", "page", "page_size", "items"}
    assert payload["total"] == 30
    assert payload["page"] == 1
    assert payload["page_size"] == 50

    items = payload["items"]
    assert len(items) == 30
    for item in items:
        assert set(item) == COHORT_FIELDS
    # File order and values as loaded, not re-formatted.
    assert items == [asdict(cohort) for cohort in cohorts]


def test_ac18_inn_filter_narrows_the_json_items(
    use_cohorts: Callable[[list[Cohort]], TestClient], cohorts_csv: Path
) -> None:
    """AC18: `inn=adalimumab` gives total 4 and the 4 Adalimumab items."""
    cohorts = load_cohorts(cohorts_csv)
    payload = use_cohorts(cohorts).get("/api/cohorts", params={"inn": "adalimumab"}).json()

    items = payload["items"]
    assert payload["total"] == 4
    assert len(items) == 4
    assert all("adalimumab" in item["inn_name"].lower() for item in items)
    expected = [asdict(cohort) for cohort in cohorts if "adalimumab" in cohort.inn_name.lower()]
    assert items == expected


def test_ac18_unfiltered_120_synthetic_cohorts_hold_one_page(
    use_cohorts: Callable[[list[Cohort]], TestClient], make_cohort: Callable[..., Cohort]
) -> None:
    """AC18: 120 cohorts without a filter give total 120 and 50 items."""
    payload = use_cohorts(synthetic_cohorts(make_cohort, 120)).get("/api/cohorts").json()

    assert payload["total"] == 120
    items = payload["items"]
    assert len(items) == 50
    assert items[0]["row_id"] == "CT0000_A1_001"
    assert items[-1]["row_id"] == "CT0049_A1_001"


def test_ac18_second_page_holds_the_51st_to_100th_cohort(
    use_cohorts: Callable[[list[Cohort]], TestClient], make_cohort: Callable[..., Cohort]
) -> None:
    """AC18: page 2 holds the next 50 cohorts and keeps the real total."""
    payload = (
        use_cohorts(synthetic_cohorts(make_cohort, 120))
        .get("/api/cohorts", params={"page": 2})
        .json()
    )

    assert payload["total"] == 120
    assert payload["page"] == 2
    assert payload["page_size"] == 50
    items = payload["items"]
    assert len(items) == 50
    assert items[0]["row_id"] == "CT0050_A1_001"
    assert items[-1]["row_id"] == "CT0099_A1_001"


def test_indication_and_route_filters_apply_to_the_json_interface(
    use_cohorts: Callable[[list[Cohort]], TestClient], make_cohort: Callable[..., Cohort]
) -> None:
    """The indication and route rules of the filter contract also hold for the API."""
    matching = synthetic_cohorts(
        make_cohort, 3, indication_category="Cancer and neoplasms", route="Subcutaneous"
    )
    decoys = [
        # Right route, wrong indication: fails if `indication` is ignored.
        make_cohort(
            row_id="DECOY1_A1_001",
            trial_id="DECOY1",
            indication_category="Healthy volunteers",
            route="Subcutaneous",
        ),
        # Right indication, wrong route: fails if `route` is ignored.
        make_cohort(
            row_id="DECOY2_A1_001",
            trial_id="DECOY2",
            indication_category="Cancer and neoplasms",
            route="Intravenous",
        ),
    ]

    payload = (
        use_cohorts([*matching, *decoys])
        .get(
            "/api/cohorts", params={"indication": " Cancer and neoplasms ", "route": "Subcutaneous"}
        )
        .json()
    )

    assert payload["total"] == 3
    assert [item["row_id"] for item in payload["items"]] == [cohort.row_id for cohort in matching]


def test_ac19_missing_values_are_json_null(
    use_cohorts: Callable[[list[Cohort]], TestClient], make_cohort: Callable[..., Cohort]
) -> None:
    """AC19: a missing ADA rate and ADA+ count are `null`, never 0 or a string."""
    cohort = make_cohort(n_ada_positive=None, ada_frequency_percent=None)
    response = use_cohorts([cohort]).get("/api/cohorts")

    item = response.json()["items"][0]
    assert item["n_ada_positive"] is None
    assert item["ada_frequency_percent"] is None
    assert '"n_ada_positive":null' in response.text
    assert '"ada_frequency_percent":null' in response.text


def test_numbers_are_served_as_loaded_without_rounding(
    use_cohorts: Callable[[list[Cohort]], TestClient], make_cohort: Callable[..., Cohort]
) -> None:
    """A non-whole ADA+ count and rate keep every digit; the HTML rounding does not apply."""
    cohort = make_cohort(n_ada_positive=41.76, ada_frequency_percent=2.36)
    response = use_cohorts([cohort]).get("/api/cohorts")

    item = response.json()["items"][0]
    assert item["n_ada_positive"] == 41.76
    assert item["ada_frequency_percent"] == 2.36
    assert '"n_ada_positive":41.76' in response.text
    assert '"ada_frequency_percent":2.36' in response.text
    assert "41.8" not in response.text


@pytest.mark.parametrize("query", ["page=0", "page=-1", "page=abc"])
def test_ac25_invalid_page_is_rejected_with_422(
    use_cohorts: Callable[[list[Cohort]], TestClient], cohorts_csv: Path, query: str
) -> None:
    """AC25: `page` below 1 or not an integer is answered with 422."""
    response = use_cohorts(load_cohorts(cohorts_csv)).get(f"/api/cohorts?{query}")

    assert response.status_code == 422


def test_ac25_page_size_is_fixed_and_cannot_be_set_by_the_client(
    use_cohorts: Callable[[list[Cohort]], TestClient], make_cohort: Callable[..., Cohort]
) -> None:
    """AC25: `page_size` is always 50, even when the client sends another value."""
    cohorts = synthetic_cohorts(make_cohort, 120)

    first = use_cohorts(cohorts).get("/api/cohorts", params={"page_size": 5}).json()
    assert first["page_size"] == 50
    assert len(first["items"]) == 50

    second = use_cohorts(cohorts).get("/api/cohorts", params={"page": 2, "page_size": 10}).json()
    assert second["page_size"] == 50
    assert len(second["items"]) == 50
    assert second["items"][0]["row_id"] == "CT0050_A1_001"


def test_ac22_json_interface_answers_503_with_the_detail_object(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC22 (JSON): no data file, fresh cache, no override: 503 with the exact body."""
    data_dir = tmp_path / "no-csv"
    data_dir.mkdir()
    monkeypatch.setenv("IDA_DATA_DIR", str(data_dir))
    reset_cohorts_cache()

    response = client.get("/api/cohorts")

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"detail": "Data not available"}
    # A JSON response is not a page: neither the HTML error page nor the notice.
    assert "<html" not in response.text
    assert "Immunogenicity Database Collaborative" not in response.text
    assert client.get("/health").status_code == 200


def test_spec007_html_sort_leaves_v1_wire_order_and_shape_unchanged(
    tmp_path: Path,
    use_cohorts: Callable[[list[Cohort]], TestClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Spec 007: HTML sorting leaves the v1 and v2 wire contracts unchanged."""
    api_columns = [
        "IDC Row identifier",
        "Trial ID",
        "Molecule Assessed for ADA INN Name",
        "Disease Indication Category",
        "Therapeutic Route of Administration",
        "Number of Patients analyzed for ADA",
        "Number of ADA+ patients",
        "Frequency of ADA+ patients",
        "Trial Arm Description",
        "Trial Arm Timepoint Description",
        "Immunogenicity Assessment Reported Up To (Days)",
        "Dosing Description",
        "ADA detection assay used",
    ]

    def raw_row(
        row_id: str,
        trial_id: str,
        inn_name: str,
        indication: str,
        route: str,
        n_analyzed: str,
        n_ada_positive: str,
        frequency: str,
        arm: str = "Arm A",
        horizon: str = "0",
    ) -> dict[str, str]:
        return {
            "IDC Row identifier": row_id,
            "Trial ID": trial_id,
            "Molecule Assessed for ADA INN Name": inn_name,
            "Disease Indication Category": indication,
            "Therapeutic Route of Administration": route,
            "Number of Patients analyzed for ADA": n_analyzed,
            "Number of ADA+ patients": n_ada_positive,
            "Frequency of ADA+ patients": frequency,
            "Trial Arm Description": arm,
            "Trial Arm Timepoint Description": "Day 1\nDay 2",
            "Immunogenicity Assessment Reported Up To (Days)": horizon,
            "Dosing Description": "Dose line",
            "ADA detection assay used": "Assay text",
        }

    all_rows = [
        raw_row(
            "CT0999_A1_001",
            "TRIAL-DECOY",
            "Othermab",
            "Other",
            "Subcutaneous",
            "10",
            "1",
            "10.0",
        )
    ]
    for index in range(52):
        trial_id = f"TRIAL-{51 - index:04d}"
        all_rows.append(
            raw_row(
                f"CT{index:04d}_A1_001",
                trial_id,
                "Testmab",
                "Healthy volunteers",
                "Subcutaneous",
                "100",
                "" if index == 0 else "5",
                "" if index == 0 else "5.0",
                arm=f"Arm {index % 2}",
                horizon=str(index),
            )
        )
    csv_path = tmp_path / "clinical_trials.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(api_columns)
        writer.writerows([[row[column] for column in api_columns] for row in all_rows])

    def expected_wire(row: dict[str, str]) -> dict[str, object]:
        return {
            "row_id": row["IDC Row identifier"],
            "trial_id": row["Trial ID"],
            "inn_name": row["Molecule Assessed for ADA INN Name"],
            "indication_category": row["Disease Indication Category"],
            "route": row["Therapeutic Route of Administration"],
            "n_analyzed": int(row["Number of Patients analyzed for ADA"]),
            "n_ada_positive": (
                None
                if row["Number of ADA+ patients"] == ""
                else int(row["Number of ADA+ patients"])
            ),
            "ada_frequency_percent": (
                None
                if row["Frequency of ADA+ patients"] == ""
                else float(row["Frequency of ADA+ patients"])
            ),
        }

    expected_all = [expected_wire(row) for row in all_rows]
    expected_matching = [
        expected_wire(row)
        for row in all_rows
        if row["Molecule Assessed for ADA INN Name"] == "Testmab"
    ]
    cohorts = load_cohorts(csv_path)
    http = use_cohorts(cohorts)

    first = http.get("/api/cohorts")
    assert first.status_code == 200
    payload = first.json()
    assert list(payload) == ["total", "page", "page_size", "items"]
    assert payload["total"] == 53
    assert payload["page"] == 1
    assert payload["page_size"] == 50
    assert payload["items"] == expected_all[:50]
    for item in payload["items"]:
        assert set(item) == COHORT_FIELDS
        assert "Trial Arm Description" not in item
        assert "Immunogenicity Assessment Reported Up To (Days)" not in item
    assert first.json()["items"][0]["trial_id"] == "TRIAL-DECOY"
    assert payload["items"][1]["trial_id"] == "TRIAL-0051"
    assert payload["items"][1]["n_ada_positive"] is None
    assert payload["items"][1]["ada_frequency_percent"] is None

    second = http.get("/api/cohorts", params={"page": "2"}).json()
    assert second["total"] == 53
    assert second["page"] == 2
    assert second["page_size"] == 50
    assert second["items"] == expected_all[50:]

    filtered = http.get("/api/cohorts", params={"inn": "testmab"}).json()
    assert filtered["total"] == 52
    assert filtered["page_size"] == 50
    assert filtered["items"] == expected_matching[:50]

    filtered_second = http.get("/api/cohorts", params={"inn": "testmab", "page": "2"}).json()
    assert filtered_second["total"] == 52
    assert filtered_second["page"] == 2
    assert filtered_second["items"] == expected_matching[50:]
    filtered_route = http.get(
        "/api/cohorts", params={"inn": "testmab", "route": "Subcutaneous", "page": "2"}
    ).json()
    assert filtered_route == filtered_second

    html_response = http.get("/cohorts", params={"inn": "testmab"})
    table = re.search(r'<table id="cohorts">(.*?)</table>', html_response.text, re.S)
    assert table is not None
    body = re.search(r"<tbody>(.*?)</tbody>", table.group(1), re.S)
    assert body is not None
    first_row = re.search(r"<tr>(.*?)</tr>", body.group(1), re.S)
    assert first_row is not None
    first_cells = [
        cell.strip() for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", first_row.group(1), re.S)
    ]
    assert first_cells[0] == "TRIAL-0000"
    assert second["items"][-1]["trial_id"] == "TRIAL-0000"
    assert first.json()["items"][1]["trial_id"] == "TRIAL-0051"

    # Independent pinned v2 baseline on a separate local dataset.
    expected_v2_clinical = [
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
    expected_v2_therapeutic = [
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
    expected_v2_derived = {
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

    def v2_clinical(**overrides: str) -> dict[str, str]:
        row = dict.fromkeys(expected_v2_clinical, "")
        row.update(overrides)
        return row

    v2_dir = tmp_path / "v2-data"
    v2_dir.mkdir()
    v2_rows = [
        v2_clinical(
            **{
                "IDC Row identifier": "CT0001_A1_002",
                "Trial ID": "CT0001",
                "Molecule Assessed for ADA INN Name": "Zetamab",
                "Therapeutic Assessed for ADA ID": "T1",
                "Immunogenicity testing": "Anti-Testmab Antibodies",
                "Therapeutic Exposure Status": "Therapeutic Exposed",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "5",
                "Frequency of ADA+ patients": "50",
                "Trial Arm Description": "Arm Z",
                "Immunogenicity Assessment Reported Up To (Days)": "9",
            }
        ),
        v2_clinical(
            **{
                "IDC Row identifier": "CT0001_A1_001",
                "Trial ID": "CT0001",
                "Molecule Assessed for ADA INN Name": "Adalmab",
                "Therapeutic Assessed for ADA ID": "T1",
                "Immunogenicity testing": "Anti-Testmab Antibodies",
                "Therapeutic Exposure Status": "Therapeutic Exposed",
                "Number of Patients analyzed for ADA": "20",
                "Number of ADA+ patients": "4",
                "Frequency of ADA+ patients": "20",
                "Trial Arm Description": "Arm A",
                "Immunogenicity Assessment Reported Up To (Days)": "1",
            }
        ),
        v2_clinical(
            **{
                "IDC Row identifier": "CT0001_A1_003",
                "Trial ID": "CT0001",
                "Molecule Assessed for ADA INN Name": "Adalmab",
                "Therapeutic Assessed for ADA ID": "T1",
                "Immunogenicity testing": "Anti-Testmab Antibodies",
                "Therapeutic Exposure Status": "Therapeutic Exposed",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "6",
                "Frequency of ADA+ patients": "60",
                "Trial Arm Description": "Arm A",
                "Immunogenicity Assessment Reported Up To (Days)": "0",
            }
        ),
        v2_clinical(
            **{
                "IDC Row identifier": "CT0002_A2_001",
                "Trial ID": "CT0002",
                "Molecule Assessed for ADA INN Name": "Beta",
                "Therapeutic Assessed for ADA ID": "T1",
                "Immunogenicity testing": "Anti-Other Antibodies",
                "Therapeutic Exposure Status": "Therapeutic Naive",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "10",
                "Trial Arm Description": "Arm B",
                "Immunogenicity Assessment Reported Up To (Days)": "2",
            }
        ),
    ]
    therapeutic_row = dict.fromkeys(expected_v2_therapeutic, "")
    therapeutic_row["Therapeutic ID"] = "T1"
    v2_files = {
        "clinical_trials.csv": (expected_v2_clinical, v2_rows),
        "therapeutics.csv": (expected_v2_therapeutic, [therapeutic_row]),
        "controlled_language.csv": (
            ["Table", "Column Header", "Allowed Value", "Value Order"],
            [],
        ),
        "variables_explained.csv": (
            ["Table", "Column Header", "Explanation"],
            [],
        ),
    }
    for name, (fields, rows) in v2_files.items():
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer)
        writer.writerow(fields)
        writer.writerows([[row[field] for field in fields] for row in rows])
        (v2_dir / name).write_bytes(buffer.getvalue().encode("utf-8"))

    from ida import api_v2, data_v2
    from ida.idc_manifest import V2_RUNTIME_FILES

    monkeypatch.setenv("IDA_DATA_DIR", str(v2_dir))
    monkeypatch.setattr(
        data_v2,
        "FILES",
        {
            **data_v2.FILES,
            **{
                name: hashlib.sha256((v2_dir / name).read_bytes()).hexdigest()
                for name in V2_RUNTIME_FILES
            },
        },
    )
    api_v2.reset_v2_cache()
    try:
        v2_response = client.get("/api/v2/cohorts", headers={"Accept-Encoding": "identity"})
        assert v2_response.status_code == 200
        v2_payload = v2_response.json()
        assert list(v2_payload) == ["contract_version", "dataset_version", "total_rows", "items"]
        assert v2_payload["contract_version"] == 1
        assert v2_payload["dataset_version"] == "1.0.0"
        assert v2_payload["total_rows"] == 4
        items = v2_payload["items"]
        assert [item["source_index"] for item in items] == [1, 2, 3, 4]
        for item in items:
            assert list(item) == ["source_index", "clinical", "therapeutic", "derived"]
            assert list(item["clinical"]) == expected_v2_clinical
            assert set(item["derived"]) == expected_v2_derived
            assert item["therapeutic"] is not None
            assert list(item["therapeutic"]) == expected_v2_therapeutic
        assert [item["clinical"]["Molecule Assessed for ADA INN Name"] for item in items] == [
            "Zetamab",
            "Adalmab",
            "Adalmab",
            "Beta",
        ]
        assert items[0]["clinical"]["Trial Arm Description"] == "Arm Z"
        assert items[0]["clinical"]["Immunogenicity Assessment Reported Up To (Days)"] == "9"
        assert items[1]["clinical"]["IDC Row identifier"] == "CT0001_A1_001"
        assert items[0]["therapeutic"]["Therapeutic ID"] == "T1"
        derived = [item["derived"] for item in items]
        assert [entry["selected_timepoint"] for entry in derived] == [
            False,
            False,
            True,
            True,
        ]
        assert [entry["exposure"] for entry in derived] == [
            "exposed",
            "exposed",
            "exposed",
            "naive",
        ]
        assert [entry["cohort_key"] for entry in derived] == [
            ["CT0001", "A1", "Anti-Testmab Antibodies"],
            ["CT0001", "A1", "Anti-Testmab Antibodies"],
            ["CT0001", "A1", "Anti-Testmab Antibodies"],
            ["CT0002", "A2", "Anti-Other Antibodies"],
        ]
        assert [entry["ada_rate_percent"] for entry in derived] == [50, 20, 60, 10]

        rejected = client.get("/api/v2/cohorts?page=1")
        assert rejected.status_code == 422
        assert rejected.json() == {"detail": "Unsupported query parameter"}

        (v2_dir / "therapeutics.csv").unlink()
        api_v2.reset_v2_cache()
        missing = client.get("/api/v2/cohorts")
        assert missing.status_code == 503
        assert missing.json() == {"detail": "Data not available"}
    finally:
        api_v2.reset_v2_cache()
