"""Public contract tests for the Spec 004 overview server path (slice 1).

The fixtures are synthetic but shaped exactly like the pinned IDC inputs. Every
test writes its own four runtime inputs under `tmp_path` and pins the trusted
digest map at the manifest boundary, so the real verification, parsing and
selection code runs without reading `data/idc/` or the network.
"""

from __future__ import annotations

import csv
import hashlib
import io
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

OBSERVATION_FIELDS = {
    "source_index",
    "cohort_key",
    "inn",
    "x",
    "n",
    "rate_pct",
    "wilson95_pct",
    "source_rate_pct",
    "discrepancy_pp",
    "small",
    "source",
}
SOURCE_FIELDS = {"type", "identifier", "href"}
HYPER_FIELD = "Frequency of patients with hypersensitivity or injection site reactions"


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
            "Trial Arm Description": "Shared arm description",
        }
    )
    values.update(overrides)
    return values


def _therapeutic(**overrides: str) -> dict[str, str]:
    values = dict.fromkeys(THERAPEUTIC_FIELDS, "")
    values.update(
        {
            "Therapeutic ID": "T1",
            "Protein Modality": "Protein",
            "Species": "Human",
        }
    )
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


def _fixture_digests(directory: Path) -> dict[str, str]:
    return {
        name: hashlib.sha256((directory / name).read_bytes()).hexdigest()
        for name in V2_RUNTIME_FILES
    }


def _pin_manifest(monkeypatch: pytest.MonkeyPatch, directory: Path) -> None:
    from ida import data_v2

    monkeypatch.setattr(data_v2, "FILES", {**data_v2.FILES, **_fixture_digests(directory)})


def _fixture_rows() -> list[dict[str, str]]:
    """Controlled rows for exposure, selection, gaps, states and diagnostics.

    Source indices (one-based) are: 2 the selected CT0001 row, 7 and 8 the two
    CT0002 arms, 9/10 the two naive spellings, 11 the excluded status, 12 the
    eligible CT0006 row, 13 its missing-denominator sibling and 14 a malformed
    row identifier. Sources 1-6, 9, 10, 11, 13 and 14 are unselected rows.
    """
    return [
        # Cohort CT0001/A1: a tie on exact x/n, resolved by larger n.
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_001",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "5",
                "Frequency of ADA+ patients": "50",
                "ADA detection assay used": "Assay A",
                "ADA assay sensitivity or calculation": "0.5",
                "Number of patients analyzed for nADA": "10",
                "Number of patients with nADAs": "0",
                "Average ADA titers": "100",
                "ADA interpreted to impact PK": "Yes",
                "ADA interpreted to impact Efficacy": "No",
                "Frequency of patients with hypersensitivity or injection site reactions": "0",
            }
        ),
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_002",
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
                "Frequency of patients with hypersensitivity or injection site reactions": "0",
            }
        ),
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_003",
                "Number of Patients analyzed for ADA": "20",
                "Number of ADA+ patients": "10",
                "Frequency of ADA+ patients": "50",
            }
        ),
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_004",
                "Number of Patients analyzed for ADA": "40",
                "Number of ADA+ patients": "2",
                "Frequency of ADA+ patients": "95",
            }
        ),
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_005",
                "Number of Patients analyzed for ADA": "40",
                "Number of ADA+ patients": "9",
                "Frequency of ADA+ patients": "21",
            }
        ),
        _clinical(
            **{
                "IDC Row identifier": "CT0001_A1_006",
                "Number of Patients analyzed for ADA": "2",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "49.5",
            }
        ),
        # CT0002/A1: small cohort, blank assay, explicitly untested NAb.
        _clinical(
            **{
                "Trial ID": "CT0002",
                "IDC Row identifier": "CT0002_A1_001",
                "Immunogenicity testing": "Anti-Beta Antibodies",
                "Molecule Assessed for ADA INN Name": "Beta",
                "Therapeutic Assessed for ADA ID": "T2",
                "Disease Indication Category": "Disease B",
                "Therapeutic Route of Administration": "Intravenous",
                "Randomized or Not Randomized": "No",
                "Trial Start Date": "2026-02-03",
                "Number of Patients analyzed for ADA": "3",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "35",
                "nADAs detected": "Not tested",
                "ADA interpreted to impact Efficacy": "Inconclusive",
            }
        ),
        # CT0002/A2: a different arm of the same trial and target, selected apart.
        _clinical(
            **{
                "Trial ID": "CT0002",
                "IDC Row identifier": "CT0002_A2_001",
                "Immunogenicity testing": "Anti-Beta Antibodies",
                "Molecule Assessed for ADA INN Name": "Beta",
                "Therapeutic Assessed for ADA ID": "T2",
                "Disease Indication Category": "Disease B",
                "Randomized or Not Randomized": "No",
                "Trial Start Date": "2026-02-03",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "0",
                "Frequency of ADA+ patients": "0",
                "ADA detection assay used": "Assay B",
                "ADA assay sensitivity or calculation": "Not tested",
                "Number of patients analyzed for nADA": "5",
                "Number of patients with nADAs": "0",
                "Average ADA titers": "Not tested",
                "ADA interpreted to impact PK": "Inconclusive",
                "ADA interpreted to impact Efficacy": "Yes",
                **{HYPER_FIELD: "Not tested"},
            }
        ),
        # Both controlled naive spellings.
        _clinical(
            **{
                "Trial ID": "CT0003",
                "IDC Row identifier": "CT0003_A1_001",
                "Immunogenicity testing": "Anti-Gamma Antibodies",
                "Molecule Assessed for ADA INN Name": "Gamma",
                "Therapeutic Assessed for ADA ID": "T3",
                "Therapeutic Exposure Status": "Therapeutic Naive",
                "Number of Patients analyzed for ADA": "4",
                "Number of ADA+ patients": "2",
                "Frequency of ADA+ patients": "50",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT0004",
                "IDC Row identifier": "CT0004_A1_001",
                "Immunogenicity testing": "Anti-Delta Antibodies",
                "Molecule Assessed for ADA INN Name": "Delta",
                "Therapeutic Assessed for ADA ID": "T4",
                "Therapeutic Exposure Status": "Therapeutic Naïve",
                "Number of Patients analyzed for ADA": "5",
                "Number of ADA+ patients": "3",
                "Frequency of ADA+ patients": "60",
            }
        ),
        # Excluded status: only the C6 source-row diagnostic may see it.
        _clinical(
            **{
                "Trial ID": "CT0005",
                "IDC Row identifier": "CT0005_A1_001",
                "Immunogenicity testing": "Anti-Epsilon Antibodies",
                "Molecule Assessed for ADA INN Name": "Epsilon",
                "Therapeutic Assessed for ADA ID": "T5",
                "Therapeutic Exposure Status": "Other",
                "Number of Patients analyzed for ADA": "100",
                "Number of ADA+ patients": "50",
                "Frequency of ADA+ patients": "50",
            }
        ),
        # CT0006: an eligible row and a missing-denominator sibling with a larger
        # source frequency; the missing row never becomes a rate or a maximum.
        _clinical(
            **{
                "Trial ID": "CT0006",
                "IDC Row identifier": "CT0006_A1_001",
                "Immunogenicity testing": "Anti-Zeta Antibodies",
                "Molecule Assessed for ADA INN Name": "Zeta",
                "Therapeutic Assessed for ADA ID": "T6",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "10",
                "ADA interpreted to impact PK": "No",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT0006",
                "IDC Row identifier": "CT0006_A1_002",
                "Immunogenicity testing": "Anti-Zeta Antibodies",
                "Molecule Assessed for ADA INN Name": "Zeta",
                "Therapeutic Assessed for ADA ID": "T6",
                "Number of Patients analyzed for ADA": "",
                "Number of ADA+ patients": "2",
                "Frequency of ADA+ patients": "100",
            }
        ),
        # Malformed identifier: null cohort key, C6 diagnostic only.
        _clinical(
            **{
                "Trial ID": "CT0007",
                "IDC Row identifier": "not-a-row-id",
                "Immunogenicity testing": "Anti-Eta Antibodies",
                "Molecule Assessed for ADA INN Name": "Eta",
                "Therapeutic Assessed for ADA ID": "T7",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "10",
            }
        ),
    ]


def _prepare(monkeypatch: pytest.MonkeyPatch, directory: Path) -> None:
    _write_dataset(
        directory,
        clinical=_fixture_rows(),
        therapeutic=[_therapeutic(**{"Therapeutic ID": f"T{index}"}) for index in range(1, 8)],
    )
    _pin_manifest(monkeypatch, directory)


def _data(path: str = "/overview/data"):
    return client.get(path, headers={"Accept-Encoding": "identity"})


def _by_source(payload: dict[str, object], source_index: int) -> dict[str, object]:
    observations = payload["observations"]
    assert isinstance(observations, list)
    matches = [item for item in observations if item["source_index"] == source_index]
    assert len(matches) == 1
    return matches[0]


def test_data_contract_c1_c6_and_diagnostics(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R1/R3/R7: one payload over one snapshot, KPI shares and gap diagnostics."""
    _prepare(monkeypatch, overview_data_dir)

    response = _data()

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    payload = response.json()
    assert list(payload) == [
        "view_version",
        "dataset_version",
        "query",
        "state",
        "observations",
        "panels",
    ]
    assert payload["view_version"] == 1
    assert payload["dataset_version"] == "1.0.0"
    assert payload["query"] == {}
    assert payload["state"] == "ready"

    # Selected exposed rows only, ascending source_index.
    assert [item["source_index"] for item in payload["observations"]] == [2, 7, 8, 12]
    for observation in payload["observations"]:
        assert set(observation) == OBSERVATION_FIELDS
        assert set(observation["source"]) == SOURCE_FIELDS
        assert isinstance(observation["source_index"], int)
        assert isinstance(observation["cohort_key"], list)
        assert len(observation["cohort_key"]) == 3
        assert isinstance(observation["small"], bool)
        if observation["rate_pct"] is not None:
            assert isinstance(observation["wilson95_pct"], list)
            assert len(observation["wilson95_pct"]) == 2

    assert set(payload["panels"]) == {"c1", "c6", "c7"}
    assert payload["panels"]["c1"] == {
        "trials": 3,
        "inns": 3,
        "cohorts": 4,
        "patients_analyzed": 43,
        "assay_description": {"available": 2, "eligible": 4, "percent": 50.0},
        "nab_data": {"available": 2, "eligible": 4, "percent": 50.0},
    }

    c6 = payload["panels"]["c6"]
    assert list(c6) == ["completeness", "source_rows"]
    assert [entry["key"] for entry in c6["completeness"]] == [
        "assay_description",
        "assay_sensitivity",
        "nab",
        "titers",
        "pk_impact",
        "efficacy_impact",
        "hypersensitivity",
    ]
    expected_states = {
        "assay_description": {
            "reported": 2,
            "not_tested": 0,
            "not_reported": 2,
        },
        "assay_sensitivity": {
            "reported": 1,
            "not_tested": 1,
            "not_reported": 2,
        },
        "nab": {
            "reported": 0,
            "zero_positive": 2,
            "not_tested": 1,
            "not_reported": 1,
        },
        "titers": {
            "reported": 1,
            "not_tested": 1,
            "not_reported": 2,
        },
        "pk_impact": {
            "documented": 1,
            "investigated_without_effect": 1,
            "inconclusive": 1,
            "not_reported": 1,
        },
        "efficacy_impact": {
            "documented": 1,
            "investigated_without_effect": 1,
            "inconclusive": 1,
            "not_reported": 1,
        },
        "hypersensitivity": {
            "reported": 1,
            "not_tested": 1,
            "not_reported": 2,
        },
    }
    for entry in c6["completeness"]:
        assert entry["share"]["eligible"] == 4
        assert entry["share"]["available"] == sum(
            count
            for key, count in expected_states[entry["key"]].items()
            if key != "not_reported" and key != "not_tested"
        )
        assert [state["key"] for state in entry["states"]] == list(expected_states[entry["key"]])
        assert {state["key"]: state["cohorts"] for state in entry["states"]} == expected_states[
            entry["key"]
        ]

    assert c6["source_rows"] == {
        "missing_ada_n": 1,
        "excluded_exposure": 1,
        "null_cohort_key": 1,
        "discrepancy_over_0_5_through_2_pp": 2,
        "discrepancy_over_2_pp": 1,
    }


def test_exposure_partition_and_separate_baseline(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R1: naive stays out of exposed aggregates until its own separate panel."""
    _prepare(monkeypatch, overview_data_dir)

    exposed = _data().json()
    assert exposed["panels"]["c7"] == {
        "exploratory": False,
        "chips": [],
        "reset_url": "/overview",
        "baseline": None,
    }
    assert [item["source_index"] for item in exposed["observations"]] == [2, 7, 8, 12]
    assert exposed["panels"]["c1"]["cohorts"] == 4

    with_baseline = _data("/overview/data?baseline=1").json()
    assert with_baseline["panels"]["c1"]["cohorts"] == 4
    assert with_baseline["panels"]["c1"]["patients_analyzed"] == 43
    assert with_baseline["panels"]["c7"]["baseline"] == {
        "cohorts": 2,
        "observations": [9, 10],
    }
    assert [item["source_index"] for item in with_baseline["observations"]] == [
        2,
        7,
        8,
        9,
        10,
        12,
    ]
    assert with_baseline["panels"]["c6"]["source_rows"]["excluded_exposure"] == 1

    # Reset drops the baseline again.
    assert _data().json()["panels"]["c7"]["baseline"] is None


def test_one_idc_maximum_per_cohort_and_flagged_source_rate(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R2/R4 input side: exact x/n selection, tie-breaks and labeled discrepancy."""
    _prepare(monkeypatch, overview_data_dir)

    payload = _data().json()
    selected = _by_source(payload, 2)
    assert selected["x"] == 10
    assert selected["n"] == 20
    assert selected["rate_pct"] == 50.0
    assert selected["source_rate_pct"] is None
    assert selected["discrepancy_pp"] is None

    # A later facet change must not reselect another timepoint for the cohort.
    filtered = _data("/overview/data?indication=Disease%20A").json()
    assert _by_source(filtered, 2)["n"] == 20

    # The misleading source percentage on an unselected row never selects and
    # the selected CT0002/A1 row still carries its flagged source comparison.
    small = _by_source(payload, 7)
    assert small["n"] == 3
    assert small["small"] is True
    assert small["source_rate_pct"] == 35.0
    assert small["discrepancy_pp"] == pytest.approx(1.666666666667, abs=5e-13)

    unflagged = _by_source(payload, 12)
    assert unflagged["source_rate_pct"] is None
    assert unflagged["discrepancy_pp"] is None

    html = client.get("/overview").text
    assert "Highest reported value per cohort (IDC rule)" in html


def test_missing_denominator_never_becomes_a_rate(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R3: no denominator means no rate and a separate source-row count."""
    _prepare(monkeypatch, overview_data_dir)

    payload = _data().json()
    sources = {item["source_index"] for item in payload["observations"]}
    assert 13 not in sources
    assert all(item["rate_pct"] != 100.0 for item in payload["observations"])
    assert payload["panels"]["c1"]["patients_analyzed"] == 43
    assert payload["panels"]["c6"]["source_rows"]["missing_ada_n"] == 1


def test_reporting_and_impact_states_stay_distinct(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R7/R8: reported, untested and zero-positive, plus the four impact states."""
    _prepare(monkeypatch, overview_data_dir)

    payload = _data().json()
    completeness = {
        entry["key"]: {state["key"]: state["cohorts"] for state in entry["states"]}
        for entry in payload["panels"]["c6"]["completeness"]
    }
    assert completeness["nab"]["zero_positive"] == 2
    assert completeness["nab"]["not_tested"] == 1
    assert completeness["nab"]["not_reported"] == 1
    assert completeness["assay_description"]["not_reported"] == 2
    assert completeness["titers"]["not_tested"] == 1
    for field in ("pk_impact", "efficacy_impact"):
        assert completeness[field] == {
            "documented": 1,
            "investigated_without_effect": 1,
            "inconclusive": 1,
            "not_reported": 1,
        }

    html = client.get("/overview").text
    for label in ("Not reported", "Not tested", "0 positive", "Documented"):
        assert label in html
    for label in ("Investigated without effect", "Inconclusive"):
        assert label in html


def test_canonical_query_chips_and_exploratory_state(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """Query contract: empty values vanish, defaults are omitted, order is fixed."""
    _prepare(monkeypatch, overview_data_dir)

    response = _data(
        "/overview/data?indication=Disease%20B&baseline=1&scale=log&has_assay=&hide_small=0"
        "&ada_bin="
    )
    payload = response.json()
    assert response.status_code == 200
    assert payload["query"] == {
        "indication": "Disease B",
        "baseline": "1",
        "scale": "log",
    }
    assert [chip["param"] for chip in payload["panels"]["c7"]["chips"]] == [
        "indication",
        "baseline",
    ]
    assert payload["panels"]["c7"]["exploratory"] is True
    assert payload["panels"]["c7"]["reset_url"] == "/overview"
    assert payload["panels"]["c1"]["cohorts"] == 2

    scale_only = _data("/overview/data?scale=log").json()
    assert scale_only["query"] == {"scale": "log"}
    assert scale_only["panels"]["c7"]["exploratory"] is False
    assert scale_only["panels"]["c7"]["chips"] == []

    empty_form = _data("/overview/data?indication=&route=&baseline=").json()
    assert empty_form["query"] == {}


@pytest.mark.parametrize(
    ("query", "fields"),
    [
        ("?foo=1", ["foo"]),
        ("?indication=Disease%20A&indication=Disease%20B", ["indication"]),
        ("?indication=Nope", ["indication"]),
        ("?ada_bin=5-10", ["ada_bin"]),
        ("?baseline=2", ["baseline"]),
        ("?scale=log2", ["scale"]),
        ("?has_assay=yes", ["has_assay"]),
        ("?hide_small=2", ["hide_small"]),
        ("?zeta=1&ada_bin=x&baseline=2", ["ada_bin", "baseline", "zeta"]),
        ("?foo=1&foo=2", ["foo"]),
    ],
)
def test_invalid_filters_are_recognized_422_on_both_routes(
    monkeypatch: pytest.MonkeyPatch,
    overview_data_dir: Path,
    query: str,
    fields: list[str],
) -> None:
    """Unknown, repeated and invalid values are a contract error, not no-match."""
    _prepare(monkeypatch, overview_data_dir)

    data_response = _data("/overview/data" + query)
    assert data_response.status_code == 422
    assert data_response.json() == {"error": "invalid_filters", "fields": fields}

    html_response = client.get("/overview" + query)
    assert html_response.status_code == 422
    assert "Invalid overview filters" in html_response.text
    assert 'href="/overview"' in html_response.text
    for field in fields:
        assert field in html_response.text


def test_unavailable_source_is_503_on_both_routes_and_never_guessed() -> None:
    """A missing snapshot is unavailable, never an invalid category or zeroes."""
    data_response = _data("/overview/data?indication=Nope")
    assert data_response.status_code == 503
    assert data_response.json() == {"error": "overview_unavailable"}
    assert "detail" not in data_response.text

    html_response = client.get("/overview?indication=Disease%20A")
    assert html_response.status_code == 503
    assert "Overview unavailable" in html_response.text
    assert 'href="/overview?indication=Disease%20A"' in html_response.text
    assert "Traceback" not in html_response.text


def test_native_page_renders_c1_c6_and_escapes_source_text(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """Native Jinja path uses the same projection, with escaped dataset text."""
    rows = _fixture_rows()
    rows[1]["Trial External Source"] = "Journal Article"
    rows[1]["External Source Identifier"] = '<script>alert("x")</script>'
    _write_dataset(
        overview_data_dir,
        clinical=rows,
        therapeutic=[_therapeutic(**{"Therapeutic ID": f"T{index}"}) for index in range(1, 8)],
    )
    _pin_manifest(monkeypatch, overview_data_dir)

    response = client.get("/overview")
    assert response.status_code == 200
    html = response.text
    assert "Overview" in html
    assert "Highest reported value per cohort (IDC rule)" in html
    assert "Data gaps" in html
    assert "43" in html
    assert "<script>alert" not in html
    assert "&lt;script&gt;" in html

    # The API keeps the literal source text and gives no link for that type.
    observation = _by_source(_data().json(), 2)
    assert observation["source"] == {
        "type": "Journal Article",
        "identifier": '<script>alert("x")</script>',
        "href": None,
    }


def test_source_link_projection_uses_only_fixed_destinations(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """Revision 2 source projection: three exact templates, else plain text."""
    rows = [
        _clinical(
            **{
                "Trial ID": "CT0100",
                "IDC Row identifier": "CT0100_A1_001",
                "Trial External Source": "Clinicaltrials.gov",
                "External Source Identifier": "NCT00611208",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "10",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT0101",
                "IDC Row identifier": "CT0101_A1_001",
                "Trial External Source": "EU Clinical Trials Register",
                "External Source Identifier": "2004-001236-23",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "2",
                "Frequency of ADA+ patients": "20",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT0102",
                "IDC Row identifier": "CT0102_A1_001",
                "Trial External Source": "Journal Article",
                "External Source Identifier": "10.1002/example(A)+B",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "3",
                "Frequency of ADA+ patients": "30",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT0103",
                "IDC Row identifier": "CT0103_A1_001",
                "Trial External Source": "Clinicaltrials.gov",
                "External Source Identifier": "nct00611208",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "4",
                "Frequency of ADA+ patients": "40",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT0104",
                "IDC Row identifier": "CT0104_A1_001",
                "Trial External Source": "Journal Article",
                "External Source Identifier": "https://doi.org/10.1002/example",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "5",
                "Frequency of ADA+ patients": "50",
            }
        ),
    ]
    _write_dataset(
        overview_data_dir,
        clinical=rows,
        therapeutic=[_therapeutic(**{"Therapeutic ID": f"T{index}"}) for index in range(1, 8)],
    )
    _pin_manifest(monkeypatch, overview_data_dir)

    payload = _data().json()
    hrefs = {item["source_index"]: item["source"]["href"] for item in payload["observations"]}
    assert hrefs == {
        1: "https://clinicaltrials.gov/study/NCT00611208",
        2: "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2004-001236-23",
        3: "https://doi.org/10.1002/example%28A%29%2BB",
        4: None,
        5: None,
    }
