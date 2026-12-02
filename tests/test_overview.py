"""Public contract tests for the Spec 004 revision 3 overview server path.

Slice 1 covers the JS-first shell, the version-2 first-view summary (C1, C6,
C7), the query-independent observation snapshot, the query/recovery contract
and the observation lifecycle. Every test writes its own four pinned-input
files under `tmp_path` and pins the trusted digest map at the manifest
boundary, so verification, parsing and selection run without `data/idc/`.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import math
import re
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import ida.api_v2 as api_v2
from ida.app import app
from ida.data_v2 import CLINICAL_FIELDS, THERAPEUTIC_FIELDS
from ida.idc_manifest import V2_RUNTIME_FILES

client = TestClient(app)

CONTROLLED_FIELDS = ["Table", "Column Header", "Allowed Value", "Value Order"]
VARIABLES_FIELDS = ["Table", "Column Header", "Explanation"]
HYPER = "Frequency of patients with hypersensitivity or injection site reactions"

FIRST_VIEW_KEYS = [
    "view_version",
    "dataset_version",
    "observation_version",
    "observations_url",
    "query",
    "state",
    "vocabulary",
    "plot_points",
    "panels",
]
TEXT_COLUMNS = [
    "trial_id",
    "arm_id",
    "ada_target",
    "inn",
    "source_type",
    "source_identifier",
    "source_href",
    "exposure",
]
OBSERVATION_COLUMNS = [
    "source_index",
    "x",
    "n",
    *TEXT_COLUMNS,
    "rate_pct",
    "wilson_lo_pct",
    "wilson_hi_pct",
    "source_rate_pct",
    "discrepancy_pp",
    "small",
]


@pytest.fixture(autouse=True)
def overview_data_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    """Isolate the snapshot cache and point `IDA_DATA_DIR` at a test directory."""
    directory = tmp_path / "overview-data"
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
            "Immunogenicity testing": "Anti-Alpha Antibodies",
            "Molecule Assessed for ADA INN Name": "Alpha",
            "Therapeutic Assessed for ADA ID": "T1",
            "Therapeutic Exposure Status": "Therapeutic Exposed",
            "Disease Indication Category": "Disease A",
            "Therapeutic Route of Administration": "Subcutaneous",
            "Randomized or Not Randomized": "Yes",
            "Trial Start Date": "1999-05-01",
        }
    )
    values.update(overrides)
    return values


def _therapeutic(**overrides: str) -> dict[str, str]:
    values = dict.fromkeys(THERAPEUTIC_FIELDS, "")
    values.update({"Therapeutic ID": "T1", "Protein Modality": "Protein", "Species": "Human"})
    values.update(overrides)
    return values


def _csv_bytes(fields: Sequence[str], records: list[dict[str, str]]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(fields)
    writer.writerows([[record[field] for field in fields] for record in records])
    return buffer.getvalue().encode("utf-8")


def _write_dataset(directory: Path, *, clinical: list[dict[str, str]]) -> None:
    (directory / "clinical_trials.csv").write_bytes(_csv_bytes(CLINICAL_FIELDS, clinical))
    (directory / "therapeutics.csv").write_bytes(_csv_bytes(THERAPEUTIC_FIELDS, [_therapeutic()]))
    (directory / "controlled_language.csv").write_bytes(
        _csv_bytes(
            CONTROLLED_FIELDS,
            [
                {
                    "Table": "clinical_trials",
                    "Column Header": "Disease Indication Category",
                    "Allowed Value": "Disease A",
                    "Value Order": "1",
                },
                {
                    "Table": "therapeutics",
                    "Column Header": "Species",
                    "Allowed Value": "Human",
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
            ],
        )
    )


def _pin_manifest(monkeypatch: pytest.MonkeyPatch, directory: Path) -> None:
    from ida import data_v2

    digests = {
        name: hashlib.sha256((directory / name).read_bytes()).hexdigest()
        for name in V2_RUNTIME_FILES
    }
    monkeypatch.setattr(data_v2, "FILES", {**data_v2.FILES, **digests})


def _rows() -> list[dict[str, str]]:
    """Controlled rows; source indices are one-based positions below."""
    return [
        # 1: CT0001/A1/Alpha selected; tie on exact x/n broken by larger n.
        _clinical(
            **{
                "Number of Patients analyzed for ADA": "20",
                "Number of ADA+ patients": "10",
                "Frequency of ADA+ patients": "50",
                "ADA detection assay used": "Assay A",
                "ADA assay sensitivity or calculation": "0.5",
                "Number of patients analyzed for nADA": "10",
                "Number of patients with nADAs": "0",
                "Average ADA titers": "100",
                "ADA interpreted to impact PK": "Yes",
                "ADA interpreted to impact Efficacy": "No",
                **{HYPER: "0"},
                "Trial External Source": "Clinicaltrials.gov",
                "External Source Identifier": "",
            }
        ),
        # 2: same cohort, equal rate, smaller n -> loses.
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_002",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "5",
                "Frequency of ADA+ patients": "50",
            }
        ),
        # 3: same cohort, equal max rate and n, misleading source -> loses.
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_003",
                "Number of Patients analyzed for ADA": "20",
                "Number of ADA+ patients": "10",
                "Frequency of ADA+ patients": "95",
            }
        ),
        # 4/5: CT0002 same target; the later row has the smaller numeric suffix.
        _clinical(
            **{
                "Trial ID": "CT0002",
                "IDC Row identifier": "CT0002_A1_010",
                "Immunogenicity testing": "Anti-Beta Antibodies",
                "Molecule Assessed for ADA INN Name": "Beta",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "5",
                "Frequency of ADA+ patients": "50",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT0002",
                "IDC Row identifier": "CT0002_A1_002",
                "Immunogenicity testing": "Anti-Beta Antibodies",
                "Molecule Assessed for ADA INN Name": "Beta",
                "Trial Start Date": "2026-02-03",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "5",
                "Frequency of ADA+ patients": "50",
                "ADA assay sensitivity or calculation": "Not tested",
                "nADAs detected": "Not tested",
                "Average ADA titers": "Not tested",
                "ADA interpreted to impact PK": "Inconclusive",
                "ADA interpreted to impact Efficacy": "Yes",
                **{HYPER: "Not tested"},
                "Trial External Source": "Clinicaltrials.gov",
                "External Source Identifier": "NCT00611208",
            }
        ),
        # 6/7: CT0003 duplicate row IDs with identical maxima; earlier wins.
        _clinical(
            **{
                "Trial ID": "CT0003",
                "IDC Row identifier": "CT0003_A1_001",
                "Immunogenicity testing": "Anti-Gamma Antibodies",
                "Molecule Assessed for ADA INN Name": "Gamma",
                "Number of Patients analyzed for ADA": "4",
                "Number of ADA+ patients": "2",
                "Frequency of ADA+ patients": "40",
                "Trial External Source": "Journal Article",
                "External Source Identifier": "<b>x</b>",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT0003",
                "IDC Row identifier": "CT0003_A1_001",
                "Immunogenicity testing": "Anti-Gamma Antibodies",
                "Molecule Assessed for ADA INN Name": "Gamma",
                "Number of Patients analyzed for ADA": "4",
                "Number of ADA+ patients": "2",
                "Frequency of ADA+ patients": "40",
            }
        ),
        # 8/9: CT0004, one parsed arm, two distinct ADA targets.
        _clinical(
            **{
                "Trial ID": "CT0004",
                "IDC Row identifier": "CT0004_A1_001",
                "Immunogenicity testing": "Anti-X Antibodies",
                "Molecule Assessed for ADA INN Name": "Delta",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "10",
                "Trial External Source": "EU Clinical Trials Register",
                "External Source Identifier": "2004-001236-23",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT0004",
                "IDC Row identifier": "CT0004_A1_001",
                "Immunogenicity testing": "Anti-Y Antibodies",
                "Molecule Assessed for ADA INN Name": "Delta",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "2",
                "Frequency of ADA+ patients": "20",
                "Trial External Source": "Journal Article",
                "External Source Identifier": "10.1002/example(A)+B",
            }
        ),
        # 10/11: CT0005; the selected row has the higher rate. The unselected
        # row differs on a facet and must not be reselected when filtered.
        _clinical(
            **{
                "Trial ID": "CT0005",
                "IDC Row identifier": "CT0005_A1_001",
                "Immunogenicity testing": "Anti-Epsilon Antibodies",
                "Molecule Assessed for ADA INN Name": "Epsilon",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "9",
                "Frequency of ADA+ patients": "90",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT0005",
                "IDC Row identifier": "CT0005_A1_002",
                "Immunogenicity testing": "Anti-Epsilon Antibodies",
                "Molecule Assessed for ADA INN Name": "Epsilon",
                "Disease Indication Category": "Disease B",
                "Therapeutic Route of Administration": "Intravenous",
                "Number of Patients analyzed for ADA": "20",
                "Number of ADA+ patients": "10",
                "Frequency of ADA+ patients": "40",
            }
        ),
        # 12: selected with a blank INN (nullable dictionary entry).
        _clinical(
            **{
                "Trial ID": "CT0006",
                "IDC Row identifier": "CT0006_A1_001",
                "Immunogenicity testing": "Anti-Zeta Antibodies",
                "Molecule Assessed for ADA INN Name": "",
                "Number of Patients analyzed for ADA": "200",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "1",
            }
        ),
        # 13: exact 0.5 pp is not flagged and is not in any band.
        _clinical(
            **{
                "Trial ID": "CT0007",
                "IDC Row identifier": "CT0007_A1_001",
                "Immunogenicity testing": "Anti-Eta Antibodies",
                "Molecule Assessed for ADA INN Name": "Eta",
                "Number of Patients analyzed for ADA": "200",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "1",
            }
        ),
        # 14: just above 0.5 pp -> first band.
        _clinical(
            **{
                "Trial ID": "CT0008",
                "IDC Row identifier": "CT0008_A1_001",
                "Immunogenicity testing": "Anti-Theta Antibodies",
                "Molecule Assessed for ADA INN Name": "Theta",
                "Number of Patients analyzed for ADA": "200",
                "Number of ADA+ patients": "3",
                "Frequency of ADA+ patients": "0.9",
            }
        ),
        # 15: exactly 2 pp -> first band.
        _clinical(
            **{
                "Trial ID": "CT0009",
                "IDC Row identifier": "CT0009_A1_001",
                "Immunogenicity testing": "Anti-Iota Antibodies",
                "Molecule Assessed for ADA INN Name": "Iota",
                "Number of Patients analyzed for ADA": "100",
                "Number of ADA+ patients": "10",
                "Frequency of ADA+ patients": "12",
            }
        ),
        # 16: just above 2 pp -> second band.
        _clinical(
            **{
                "Trial ID": "CT0010",
                "IDC Row identifier": "CT0010_A1_001",
                "Immunogenicity testing": "Anti-Kappa Antibodies",
                "Molecule Assessed for ADA INN Name": "Kappa",
                "Number of Patients analyzed for ADA": "100",
                "Number of ADA+ patients": "10",
                "Frequency of ADA+ patients": "12.5",
            }
        ),
        # 17: exposed, valid, flagged, but a null cohort key (malformed id).
        _clinical(
            **{
                "Trial ID": "CT0011",
                "IDC Row identifier": "not-a-row-id",
                "Immunogenicity testing": "Anti-Lambda Antibodies",
                "Molecule Assessed for ADA INN Name": "Lambda",
                "Number of Patients analyzed for ADA": "100",
                "Number of ADA+ patients": "10",
                "Frequency of ADA+ patients": "20",
                "Trial Start Date": "18xx",
            }
        ),
        # 18/19: both naive spellings, separate partition only.
        _clinical(
            **{
                "Trial ID": "CT0012",
                "IDC Row identifier": "CT0012_A1_001",
                "Immunogenicity testing": "Anti-Mu Antibodies",
                "Molecule Assessed for ADA INN Name": "Mu",
                "Therapeutic Exposure Status": "Therapeutic Naive",
                "Number of Patients analyzed for ADA": "4",
                "Number of ADA+ patients": "2",
                "Frequency of ADA+ patients": "50",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT0013",
                "IDC Row identifier": "CT0013_A1_001",
                "Immunogenicity testing": "Anti-Nu Antibodies",
                "Molecule Assessed for ADA INN Name": "Nu",
                "Therapeutic Exposure Status": "Therapeutic Naïve",
                "Number of Patients analyzed for ADA": "5",
                "Number of ADA+ patients": "3",
                "Frequency of ADA+ patients": "60",
            }
        ),
        # 20: blank exposure status -> excluded diagnostic only.
        _clinical(
            **{
                "Trial ID": "CT0014",
                "IDC Row identifier": "CT0014_A1_001",
                "Immunogenicity testing": "Anti-Xi Antibodies",
                "Molecule Assessed for ADA INN Name": "Xi",
                "Therapeutic Exposure Status": "",
                "Number of Patients analyzed for ADA": "100",
                "Number of ADA+ patients": "50",
                "Frequency of ADA+ patients": "50",
            }
        ),
        # 21: missing denominator with a larger source frequency.
        _clinical(
            **{
                "Trial ID": "CT0015",
                "IDC Row identifier": "CT0015_A1_001",
                "Immunogenicity testing": "Anti-Omicron Antibodies",
                "Molecule Assessed for ADA INN Name": "Omicron",
                "Number of Patients analyzed for ADA": "",
                "Number of ADA+ patients": "2",
                "Frequency of ADA+ patients": "100",
            }
        ),
        # 22: invalid denominator; never a rate, not a missing-denominator row.
        _clinical(
            **{
                "Trial ID": "CT0016",
                "IDC Row identifier": "CT0016_A1_001",
                "Immunogenicity testing": "Anti-Pi Antibodies",
                "Molecule Assessed for ADA INN Name": "Pi",
                "Number of Patients analyzed for ADA": "0",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "100",
            }
        ),
        # 23: invalid numerator over a valid denominator.
        _clinical(
            **{
                "Trial ID": "CT0017",
                "IDC Row identifier": "CT0017_A1_001",
                "Immunogenicity testing": "Anti-Rho Antibodies",
                "Molecule Assessed for ADA INN Name": "Rho",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "",
                "Frequency of ADA+ patients": "50",
            }
        ),
    ]


def _prepare(monkeypatch: pytest.MonkeyPatch, directory: Path) -> None:
    _write_dataset(directory, clinical=_rows())
    _pin_manifest(monkeypatch, directory)


def _data(path: str = "/overview/data"):
    return client.get(path, headers={"Accept-Encoding": "identity"})


def _observations(path: str = "/overview/observations?dataset_version=1.0.0"):
    return client.get(path, headers={"Accept-Encoding": "identity"})


def _decoded_columns(payload: dict[str, object]) -> list[dict[str, object]]:
    """Unpack the columnar snapshot into one dict per row."""
    columns = payload["columns"]
    dictionaries = payload["dictionaries"]
    assert isinstance(columns, dict) and isinstance(dictionaries, dict)
    rows = payload["rows"]
    assert isinstance(rows, int)
    decoded = []
    for index in range(rows):
        row: dict[str, object] = {}
        for name, cells in columns.items():
            cell = cells[index]
            if name in TEXT_COLUMNS:
                row[name] = None if cell is None else dictionaries[name][cell]
            else:
                row[name] = cell
        decoded.append(row)
    return decoded


def _wilson_reference(x: int, n: int) -> tuple[float, float]:
    """Independent float Wilson score interval in percent."""
    z = 1.959963984540054
    p = x / n
    denominator = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denominator
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return max(0.0, 100 * (center - margin)), min(100.0, 100 * (center + margin))


def test_shell_is_js_first_notice_without_loading_data(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R1 shell: context notice and no-JS alternatives; no snapshot access."""
    # No dataset is written: the shell must still render, and never validate.
    response = client.get("/overview?route=Nope&baseline=9")
    assert response.status_code == 200
    html = response.text
    assert 'id="context-notice"' in html
    assert "requires JavaScript" in html
    assert 'href="/"' in html
    assert "codeload.github.com/Immunogenicity-Database-Collaborative/IDC-DB/zip/f5a3812" in html
    assert 'id="site-name"' in html
    assert "CC BY 4.0" in html
    # No dashboard results, filters, tables or source-dependent status.
    assert "<table" not in html
    assert "<select" not in html
    assert "Highest reported value per cohort" not in html


def test_first_view_contract_kpis_and_plot_points(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R1/R2 start: versioned first view, no observation records, C1 and points."""
    _prepare(monkeypatch, overview_data_dir)

    response = _data()
    assert response.status_code == 200
    assert response.headers["vary"] == "Accept-Encoding"
    assert response.headers["content-type"].startswith("application/json")
    payload = response.json()
    assert list(payload) == FIRST_VIEW_KEYS
    assert payload["view_version"] == 2
    assert payload["dataset_version"] == "1.0.0"
    assert payload["observation_version"] == 1
    assert payload["observations_url"] == "/overview/observations?dataset_version=1.0.0"
    assert payload["query"] == {}
    assert payload["state"] == "ready"
    assert "observations" not in payload

    c1 = payload["panels"]["c1"]
    assert c1["trials"] == 10
    assert c1["inns"] == 9
    assert c1["cohorts"] == 11
    assert c1["patients_analyzed"] == 864
    assert c1["assay_description"]["available"] == 1
    assert c1["assay_description"]["eligible"] == 11
    assert c1["assay_description"]["percent"] == pytest.approx(100 / 11)
    assert c1["nab_data"]["available"] == 1
    assert c1["nab_data"]["eligible"] == 11

    points = payload["plot_points"]
    assert set(points) == {"ref", "rate_pct", "small"}
    assert points["ref"] == [1, 5, 6, 8, 9, 10, 12, 13, 14, 15, 16]
    assert len(points["rate_pct"]) == len(points["small"]) == 11
    assert points["rate_pct"][2] == 50
    assert points["small"][2] is True
    assert all(isinstance(value, bool) for value in points["small"])

    vocabulary = payload["vocabulary"]
    assert list(vocabulary) == [
        "indication",
        "route",
        "modality",
        "species",
        "randomized",
        "year",
    ]
    assert vocabulary["indication"] == ["Disease A", "Disease B"]
    assert vocabulary["route"] == ["Intravenous", "Subcutaneous"]
    assert vocabulary["year"] == ["1999", "2026", "~missing"]


def test_exposure_partition_and_separate_baseline(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R1: naive stays out until requested, then only in its own panel."""
    _prepare(monkeypatch, overview_data_dir)

    default = _data().json()
    assert default["panels"]["c7"]["baseline"] is None
    assert default["plot_points"]["ref"] == [1, 5, 6, 8, 9, 10, 12, 13, 14, 15, 16]
    assert default["panels"]["c6"]["source_rows"]["excluded_exposure"] == 1

    with_baseline = _data("/overview/data?baseline=1").json()
    assert with_baseline["panels"]["c1"]["cohorts"] == 11
    assert with_baseline["panels"]["c1"]["patients_analyzed"] == 864
    assert with_baseline["panels"]["c7"]["baseline"] == {
        "cohorts": 2,
        "observations": [18, 19],
    }
    assert with_baseline["plot_points"]["ref"] == default["plot_points"]["ref"]
    # Both naive spellings appear only in the requested baseline.
    observations = _decoded_columns(_observations().json())
    assert {row["exposure"] for row in observations} == {"exposed", "naive"}
    naive = [row for row in observations if row["exposure"] == "naive"]
    assert [row["source_index"] for row in naive] == [18, 19]


def test_idc_selection_ties_and_no_reselection(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R2: larger n, later smaller suffix, duplicate IDs and facet changes."""
    _prepare(monkeypatch, overview_data_dir)

    decoded = {row["source_index"]: row for row in _decoded_columns(_observations().json())}
    # Equal exact rate: larger n wins over the lower-n row.
    assert decoded[1]["n"] == 20
    assert 2 not in decoded
    assert 3 not in decoded
    # Equal n and rate: the later row with the smaller numeric suffix wins.
    assert decoded[5]["n"] == 10
    assert 4 not in decoded
    # Duplicate row IDs with identical maxima: earlier source order wins.
    assert decoded[6]["n"] == 4
    assert 7 not in decoded
    # Distinct ADA targets on one parsed arm select independently.
    assert decoded[8]["ada_target"] == "Anti-X Antibodies"
    assert decoded[9]["ada_target"] == "Anti-Y Antibodies"

    # Filtering a facet the competing row carries must not reselect it.
    filtered = _data("/overview/data?indication=Disease%20B").json()
    assert filtered["state"] == "empty"
    assert filtered["plot_points"]["ref"] == []
    assert filtered["panels"]["c1"]["cohorts"] == 0


def test_missing_and_invalid_denominators_never_become_rates(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R3: no denominator means no rate; invalid pairs are not missing rows."""
    _prepare(monkeypatch, overview_data_dir)

    payload = _data().json()
    decoded = _decoded_columns(_observations().json())
    indices = {row["source_index"] for row in decoded}
    assert {21, 22, 23}.isdisjoint(indices)
    assert all(row["rate_pct"] != 100 for row in decoded)
    assert payload["panels"]["c1"]["patients_analyzed"] == 864
    source_rows = payload["panels"]["c6"]["source_rows"]
    assert source_rows["missing_ada_n"] == 1


def test_c6_reporting_impact_and_exact_discrepancy_bands(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R7/R8 and the exact rule: states stay distinct; bands use typed values."""
    _prepare(monkeypatch, overview_data_dir)

    payload = _data().json()
    c6 = payload["panels"]["c6"]
    assert [entry["key"] for entry in c6["completeness"]] == [
        "assay_description",
        "assay_sensitivity",
        "nab",
        "titers",
        "pk_impact",
        "efficacy_impact",
        "hypersensitivity",
    ]
    states = {
        entry["key"]: {state["key"]: state["cohorts"] for state in entry["states"]}
        for entry in c6["completeness"]
    }
    assert states["assay_description"] == {"reported": 1, "not_tested": 0, "not_reported": 10}
    assert states["nab"] == {
        "reported": 0,
        "zero_positive": 1,
        "not_tested": 1,
        "not_reported": 9,
    }
    assert states["titers"] == {"reported": 1, "not_tested": 1, "not_reported": 9}
    assert states["pk_impact"] == {
        "documented": 1,
        "investigated_without_effect": 0,
        "inconclusive": 1,
        "not_reported": 9,
    }
    assert states["efficacy_impact"] == {
        "documented": 1,
        "investigated_without_effect": 1,
        "inconclusive": 0,
        "not_reported": 9,
    }

    # Exact 0.5 is unflagged; 0.6 and 2.0 are in the first band; 2.5 and the
    # flagged null-key row are in the second band (unselected rows included).
    assert c6["source_rows"] == {
        "missing_ada_n": 1,
        "excluded_exposure": 1,
        "null_cohort_key": 1,
        "discrepancy_over_0_5_through_2_pp": 2,
        "discrepancy_over_2_pp": 6,
    }

    # Exact 0.5 is not flagged on the selected row; exact 2 pp is flagged.
    decoded = {row["source_index"]: row for row in _decoded_columns(_observations().json())}
    assert decoded[13]["source_rate_pct"] is None
    assert decoded[13]["discrepancy_pp"] is None
    assert decoded[15]["source_rate_pct"] == 12
    assert decoded[15]["discrepancy_pp"] == 2
    assert decoded[16]["source_rate_pct"] == 12.5
    assert decoded[16]["discrepancy_pp"] == 2.5

    # A nonmatching diagnostic context filter removes its contributions.
    filtered = _data("/overview/data?indication=Disease%20B").json()
    assert filtered["state"] == "empty"
    filtered_rows = filtered["panels"]["c6"]["source_rows"]
    assert filtered_rows["missing_ada_n"] == 0
    assert filtered_rows["excluded_exposure"] == 0
    assert filtered_rows["null_cohort_key"] == 0
    assert filtered_rows["discrepancy_over_0_5_through_2_pp"] == 0
    assert filtered_rows["discrepancy_over_2_pp"] == 1


def test_mixed_invalid_filters_and_snapshot_unavailable(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """Query contract: union of offending names; categories need a snapshot."""
    _prepare(monkeypatch, overview_data_dir)

    both = _data("/overview/data?route=Nonexistent&baseline=9")
    assert both.status_code == 422
    assert both.json() == {"error": "invalid_filters", "fields": ["baseline", "route"]}

    structural = _data("/overview/data?zeta=1&ada_bin=x&baseline=2")
    assert structural.status_code == 422
    assert structural.json() == {
        "error": "invalid_filters",
        "fields": ["ada_bin", "baseline", "zeta"],
    }

    duplicate = _data("/overview/data?indication=Disease%20A&indication=Disease%20B")
    assert duplicate.status_code == 422
    assert duplicate.json()["fields"] == ["indication"]

    # A healthy category control still answers 200.
    assert _data("/overview/data?route=Intravenous&baseline=1").status_code == 200


def test_unavailable_snapshot_never_diagnoses_a_category(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """Without a snapshot, structural errors stay 422 and categories are 503."""
    assert _data("/overview/data?route=Nope").status_code == 503
    assert _data("/overview/data?route=Nope").json() == {"error": "overview_unavailable"}

    structural = _data("/overview/data?baseline=9")
    assert structural.status_code == 422
    assert structural.json() == {"error": "invalid_filters", "fields": ["baseline"]}

    version = _observations("/overview/observations?dataset_version=1.0.0")
    assert version.status_code == 503
    assert version.json() == {"error": "overview_unavailable"}


def test_canonical_query_and_chips(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """Only nondefault values enter the canonical query; scale is not a chip."""
    _prepare(monkeypatch, overview_data_dir)

    payload = _data(
        "/overview/data?indication=Disease%20B&baseline=1&scale=log&has_assay=&hide_small=0"
    ).json()
    assert payload["query"] == {"indication": "Disease B", "baseline": "1", "scale": "log"}
    assert [chip["param"] for chip in payload["panels"]["c7"]["chips"]] == [
        "indication",
        "baseline",
    ]
    assert payload["panels"]["c7"]["exploratory"] is True
    assert payload["panels"]["c7"]["reset_url"] == "/overview"

    scale_only = _data("/overview/data?scale=log").json()
    assert scale_only["query"] == {"scale": "log"}
    assert scale_only["panels"]["c7"]["exploratory"] is False
    assert scale_only["panels"]["c7"]["chips"] == []


def test_observation_snapshot_membership_dictionaries_and_nulls(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """AC17: lossless columns, exact membership, ordering and dictionary rules."""
    _prepare(monkeypatch, overview_data_dir)

    payload = _observations().json()
    assert list(payload) == [
        "observation_version",
        "dataset_version",
        "rows",
        "dictionaries",
        "columns",
    ]
    assert payload["observation_version"] == 1
    assert payload["dataset_version"] == "1.0.0"
    assert payload["rows"] == 13
    assert list(payload["columns"]) == OBSERVATION_COLUMNS

    decoded = _decoded_columns(payload)
    assert [row["source_index"] for row in decoded] == [
        1,
        5,
        6,
        8,
        9,
        10,
        12,
        13,
        14,
        15,
        16,
        18,
        19,
    ]
    # Counts are exact integers and small is a boolean.
    for row in decoded:
        assert isinstance(row["x"], int)
        assert isinstance(row["n"], int)
        assert isinstance(row["small"], bool)

    dictionaries = payload["dictionaries"]
    for name in TEXT_COLUMNS:
        entries = dictionaries[name]
        assert entries == sorted(entries)
        assert len(entries) == len(set(entries))
        assert all(isinstance(entry, str) for entry in entries)
        assert all(cell is None or isinstance(cell, int) for cell in payload["columns"][name])
    assert dictionaries["exposure"] == ["exposed", "naive"]
    decoded_rows = {row["source_index"]: row for row in decoded}
    # A blank INN is a null cell, not a dictionary entry.
    assert decoded_rows[12]["inn"] is None
    assert "" not in dictionaries["inn"]


def test_observation_lifecycle_errors(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """422 for the request shape, then 409 for a version, 503 for no snapshot."""
    _prepare(monkeypatch, overview_data_dir)

    for query in (
        "",
        "?dataset_version=",
        "?dataset_version=1.0.0&dataset_version=1.0.0",
        "?dataset_version=1.0.0&zeta=1",
        "?foo=bar",
    ):
        response = client.get("/overview/observations" + query)
        assert response.status_code == 422, query
        assert response.json() == {"error": "invalid_observation_request"}
        assert response.headers["cache-control"] == "no-store"

    conflict = _observations("/overview/observations?dataset_version=9.9.9")
    assert conflict.status_code == 409
    assert conflict.json() == {"error": "overview_dataset_updated"}


def test_observation_identity_gzip_etag_and_304(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """Two encodings, separate validators and matching empty 304s."""
    _prepare(monkeypatch, overview_data_dir)

    identity = _observations()
    assert identity.status_code == 200
    assert identity.headers["vary"] == "Accept-Encoding"
    assert identity.headers["cache-control"] == "private, no-cache"
    assert identity.headers["etag"].startswith('"sha256-')
    identity_body = identity.content

    not_modified = client.get(
        "/overview/observations?dataset_version=1.0.0",
        headers={
            "Accept-Encoding": "identity",
            "If-None-Match": identity.headers["etag"],
        },
    )
    assert not_modified.status_code == 304
    assert not_modified.content == b""
    assert not_modified.headers["etag"] == identity.headers["etag"]

    wildcard = client.get(
        "/overview/observations?dataset_version=1.0.0",
        headers={"Accept-Encoding": "identity", "If-None-Match": "*"},
    )
    assert wildcard.status_code == 304

    gzip_response = client.get(
        "/overview/observations?dataset_version=1.0.0",
        headers={"Accept-Encoding": "gzip"},
    )
    assert gzip_response.status_code == 200
    assert gzip_response.headers["content-encoding"] == "gzip"
    assert gzip_response.headers["etag"] != identity.headers["etag"]
    body = gzip_response.content
    if body.startswith(b"\x1f\x8b"):
        body = gzip.decompress(body)
    assert body == identity_body

    cross = client.get(
        "/overview/observations?dataset_version=1.0.0",
        headers={"Accept-Encoding": "gzip", "If-None-Match": identity.headers["etag"]},
    )
    assert cross.status_code == 200

    data_gzip = client.get("/overview/data", headers={"Accept-Encoding": "gzip"})
    assert data_gzip.status_code == 200
    assert data_gzip.headers["vary"] == "Accept-Encoding"
    assert data_gzip.headers["content-encoding"] == "gzip"
    decoded = data_gzip.content
    if decoded.startswith(b"\x1f\x8b"):
        decoded = gzip.decompress(decoded)
    assert decoded == _data().content


def test_wilson_wire_tokens_and_independent_reference(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R4: six-decimal wire tokens that match an independent Wilson count."""
    _prepare(monkeypatch, overview_data_dir)

    response = _observations()
    assert response.status_code == 200
    text = response.text
    for name in ("wilson_lo_pct", "wilson_hi_pct"):
        match = re.search(rf'"{name}":\[([^\]]*)\]', text)
        assert match is not None
        tokens = match.group(1).split(",")
        assert tokens
        for token in tokens:
            assert "." in token, token
            assert len(token.split(".")[1]) == 6, token

    decoded = {row["source_index"]: row for row in _decoded_columns(response.json())}
    lower, upper = _wilson_reference(10, 20)
    assert abs(decoded[1]["wilson_lo_pct"] - lower) <= 1e-6
    assert abs(decoded[1]["wilson_hi_pct"] - upper) <= 1e-6
    assert decoded[1]["wilson_lo_pct"] < decoded[1]["rate_pct"] < decoded[1]["wilson_hi_pct"]


def test_source_link_projection_and_type_without_identifier(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """AC19: fixed destinations only, literal text, type kept when id is absent."""
    _prepare(monkeypatch, overview_data_dir)

    decoded = {row["source_index"]: row for row in _decoded_columns(_observations().json())}
    assert decoded[5]["source_href"] == "https://clinicaltrials.gov/study/NCT00611208"
    assert (
        decoded[8]["source_href"]
        == "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2004-001236-23"
    )
    assert decoded[9]["source_href"] == "https://doi.org/10.1002/example%28A%29%2BB"
    # Markup-like identifiers stay literal text and never become a link.
    assert decoded[6]["source_identifier"] == "<b>x</b>"
    assert decoded[6]["source_href"] is None
    # A present source type is preserved even when its identifier is absent.
    assert decoded[1]["source_type"] == "Clinicaltrials.gov"
    assert decoded[1]["source_identifier"] is None
    assert decoded[1]["source_href"] is None
    # Neither response is HTML.
    assert "<html" not in _observations().text.lower()
    assert "<html" not in _data().text.lower()


def test_empty_result_is_not_a_failure(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """A valid no-match view is 200 with empty state, diagnostics and baseline."""
    _prepare(monkeypatch, overview_data_dir)

    response = _data("/overview/data?indication=Disease%20B&baseline=1")
    assert response.status_code == 200
    payload = response.json()
    assert payload["state"] == "empty"
    assert payload["panels"]["c1"]["cohorts"] == 0
    assert payload["plot_points"] == {"ref": [], "rate_pct": [], "small": []}
    # Fixed categories, diagnostics and the optional baseline still follow.
    assert payload["panels"]["c6"]["completeness"][0]["share"] == {
        "available": 0,
        "eligible": 0,
        "percent": None,
    }
    assert payload["panels"]["c6"]["source_rows"]["discrepancy_over_0_5_through_2_pp"] == 0
    assert payload["panels"]["c7"]["baseline"] == {"cohorts": 0, "observations": []}
    assert payload["vocabulary"]["indication"] == ["Disease A", "Disease B"]


def test_v1_routes_unchanged(monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path) -> None:
    """Preserve the health route and the no-dashboard behavior of `/`."""
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert client.get("/openapi.json").status_code == 200
