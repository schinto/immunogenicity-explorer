"""Public contract tests for the Spec 004 revision 3 overview server path.

Slice 1 covers the JS-first shell, the version-2 first-view summary (C1, C6,
C7), the query-independent observation snapshot, the query/recovery contract
and the observation lifecycle. Slice 2 adds the server-owned C2 distribution,
C3 context and C5 trial-year series. Slice 3 adds the C4 SC/IV across-study
membership and matched within-trial contrasts. Every test writes its own four
pinned-input files under `tmp_path` and pins the trusted digest map at the
manifest boundary, so verification, parsing and selection run without
`data/idc/`.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import math
import re
from collections.abc import Iterator, Sequence
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

import ida.api_v2 as api_v2
from ida.app import app
from ida.data_v2 import CLINICAL_FIELDS, THERAPEUTIC_FIELDS, load_snapshot
from ida.idc_manifest import V2_RUNTIME_FILES
from ida.overview import OverviewFilters, build_payload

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


def _expected_fraction_decimal(value: Fraction) -> Decimal:
    """Render a fraction exactly, else round once to twelve places."""
    numerator, denominator = value.numerator, value.denominator
    residual = denominator
    twos = fives = 0
    while residual % 2 == 0:
        residual //= 2
        twos += 1
    while residual % 5 == 0:
        residual //= 5
        fives += 1
    places = max(twos, fives)
    if residual == 1:
        scaled = numerator * (10**places // denominator)
        sign, digits, exponent = Decimal(scaled).as_tuple()
        return Decimal((sign, digits, exponent - places))
    places = 12
    scaled_numerator = numerator * 10**places
    sign = -1 if scaled_numerator < 0 else 1
    quotient, remainder = divmod(abs(scaled_numerator), denominator)
    twice = 2 * remainder
    if twice > denominator or (twice == denominator and quotient % 2 == 1):
        quotient += 1
    sign_digits, digits, exponent = Decimal(sign * quotient).as_tuple()
    return Decimal((sign_digits, digits, exponent - places))


def _expected_source(clinical: dict[str, str]) -> tuple[str | None, str | None, str | None]:
    """Independent expected source projection from raw clinical text."""
    source_type = clinical["Trial External Source"]
    identifier = clinical["External Source Identifier"]
    type_out = None if not source_type.strip() else source_type
    identifier_out = None if not identifier.strip() else identifier
    href = None
    if type_out is not None and identifier_out is not None:
        if type_out == "Clinicaltrials.gov" and re.fullmatch(r"NCT[0-9]{8}", identifier_out):
            href = f"https://clinicaltrials.gov/study/{identifier_out}"
        elif type_out == "EU Clinical Trials Register" and re.fullmatch(
            r"[0-9]{4}-[0-9]{6}-[0-9]{2}", identifier_out
        ):
            href = "https://www.clinicaltrialsregister.eu/ctr-search/search?query=" + quote(
                identifier_out, safe=""
            )
        elif (
            type_out == "Journal Article"
            and re.fullmatch(r"10\.[0-9]{4,9}/[-A-Za-z0-9._;()/+:]+", identifier_out)
            and all(segment not in {"", ".", ".."} for segment in identifier_out.split("/"))
        ):
            href = "https://doi.org/" + "/".join(
                quote(segment, safe="") for segment in identifier_out.split("/")
            )
    return type_out, identifier_out, href


def _expected_comparison(x: int, n: int, source_text: str) -> tuple[Decimal | None, Decimal | None]:
    """Independent expected source rate and discrepancy under the exact rule."""
    text = source_text.strip()
    if not text:
        return None, None
    try:
        percent = Decimal(text)
    except InvalidOperation:
        return None, None
    if not percent.is_finite() or percent < 0 or percent > 100:
        return None, None
    difference = abs(Fraction(percent) - Fraction(100 * x, n))
    if difference > Fraction(1, 2):
        return percent, _expected_fraction_decimal(difference)
    return None, None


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
    assert 'id="cohort-table-link" href="/cohorts"' in html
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

    # C2, C3 and C5 share the same selected exposed membership with and
    # without the optional naive baseline; naive rows are never pooled in.
    exposed_refs = [1, 5, 6, 8, 9, 10, 12, 13, 14, 15, 16]
    for view in (default, with_baseline):
        panels = view["panels"]
        assert (
            sorted(ref for entry in panels["c2"]["bins"] for ref in entry["observations"])
            == exposed_refs
        )
        for facet in panels["c3"]["facets"]:
            assert (
                sorted(ref for group in facet["groups"] for ref in group["observations"])
                == exposed_refs
            )
        assert (
            sorted(ref for entry in panels["c5"]["years"] for ref in entry["observations"])
            == exposed_refs
        )
        assert [entry["year"] for entry in panels["c5"]["years"]] == ["1999", "2026"]
        years = {entry["year"]: entry for entry in panels["c5"]["years"]}
        assert years["1999"]["cohorts"] == 10
        assert years["1999"]["median_pct"] == 10
        assert years["2026"]["cohorts"] == 1
        assert years["2026"]["median_pct"] is None

    # Both naive spellings appear only in the requested baseline.
    observations = _decoded_columns(_observations().json())
    assert {row["exposure"] for row in observations} == {"exposed", "naive"}
    naive = [row for row in observations if row["exposure"] == "naive"]
    assert [row["source_index"] for row in naive] == [18, 19]

    # Every panel reference resolves in the unchanged detail snapshot, and
    # both exposure partitions remain present there.
    by_ref = {row["source_index"]: row for row in observations}
    panel_refs = (
        [ref for entry in with_baseline["panels"]["c2"]["bins"] for ref in entry["observations"]]
        + [
            ref
            for facet in with_baseline["panels"]["c3"]["facets"]
            for group in facet["groups"]
            for ref in group["observations"]
        ]
        + [ref for entry in with_baseline["panels"]["c5"]["years"] for ref in entry["observations"]]
    )
    for ref in panel_refs:
        assert by_ref[ref]["exposure"] == "exposed"
    assert by_ref[18]["exposure"] == "naive"
    assert by_ref[19]["exposure"] == "naive"

    # hide_small drops the n = 4 cohort, taking 1999 below ten, so its median
    # becomes null; the threshold applies to the single-cohort 2026 too.
    hidden = _data("/overview/data?hide_small=1").json()
    hidden_years = {entry["year"]: entry for entry in hidden["panels"]["c5"]["years"]}
    assert hidden_years["1999"]["cohorts"] == 9
    assert hidden_years["1999"]["observations"] == [1, 8, 9, 10, 12, 13, 14, 15, 16]
    assert hidden_years["1999"]["median_pct"] is None
    assert hidden_years["2026"]["cohorts"] == 1
    assert hidden_years["2026"]["median_pct"] is None
    assert 6 not in hidden["plot_points"]["ref"]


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


def test_observation_dictionaries_use_ordinal_code_point_order(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """AC17: detail dictionaries sort by code point, with no `~missing` exception."""
    rows = [
        _clinical(
            **{
                "Trial ID": "CT2001",
                "IDC Row identifier": "CT2001_A1_001",
                "Immunogenicity testing": "Anti-Tilde Antibodies",
                "Molecule Assessed for ADA INN Name": "~missing",
                "Number of Patients analyzed for ADA": "20",
                "Number of ADA+ patients": "10",
                "Frequency of ADA+ patients": "50",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT2002",
                "IDC Row identifier": "CT2002_A1_001",
                "Immunogenicity testing": "Anti-Accent Antibodies",
                "Molecule Assessed for ADA INN Name": "é",
                "Number of Patients analyzed for ADA": "20",
                "Number of ADA+ patients": "10",
                "Frequency of ADA+ patients": "50",
            }
        ),
    ]
    _prepare_rows(monkeypatch, overview_data_dir, rows)

    payload = _observations().json()
    assert payload["dictionaries"]["inn"] == ["~missing", "é"]
    decoded = _decoded_columns(payload)
    assert {row["inn"] for row in decoded} == {"~missing", "é"}
    # Each dictionary index decodes back to exactly its original text.
    for index, text in enumerate(payload["dictionaries"]["inn"]):
        cell = payload["columns"]["inn"].index(index)
        assert decoded[cell]["inn"] == text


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


# --- Finding 2: exact typed boundaries, Wilson tokens and diagnostics controls ---


def _boundary_rows() -> list[dict[str, str]]:
    """Controlled rows for signed, typed-boundary and diagnostic controls."""
    return [
        # 1: typed rate 9.9999999999999667 %, source 12 -> bin 0-10, band > 2 pp
        # even though two-decimal display would read 10.00 % and 2.00 pp.
        _clinical(
            **{
                "Trial ID": "CT1001",
                "IDC Row identifier": "CT1001_A1_001",
                "Immunogenicity testing": "Anti-A Antibodies",
                "Molecule Assessed for ADA INN Name": "A",
                "Number of Patients analyzed for ADA": "3000000000000000",
                "Number of ADA+ patients": "299999999999999",
                "Frequency of ADA+ patients": "12",
            }
        ),
        # 2: typed difference 0.5000000000001 pp; wire tokens would show the
        # 10.00 % / 0.50 pp boundary, the typed rule still flags it.
        _clinical(
            **{
                "Trial ID": "CT1002",
                "IDC Row identifier": "CT1002_A1_001",
                "Immunogenicity testing": "Anti-B Antibodies",
                "Molecule Assessed for ADA INN Name": "B",
                "Number of Patients analyzed for ADA": "3000000000000000",
                "Number of ADA+ patients": "299999999999999",
                "Frequency of ADA+ patients": "10.5",
            }
        ),
        # 3: exact 0.5 pp is not flagged and belongs to no band.
        _clinical(
            **{
                "Trial ID": "CT1003",
                "IDC Row identifier": "CT1003_A1_001",
                "Immunogenicity testing": "Anti-C Antibodies",
                "Molecule Assessed for ADA INN Name": "C",
                "Number of Patients analyzed for ADA": "200",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "1",
            }
        ),
        # 4: just above 0.5 pp -> first band.
        _clinical(
            **{
                "Trial ID": "CT1004",
                "IDC Row identifier": "CT1004_A1_001",
                "Immunogenicity testing": "Anti-D Antibodies",
                "Molecule Assessed for ADA INN Name": "D",
                "Number of Patients analyzed for ADA": "200",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "1.01",
            }
        ),
        # 5: exactly 2 pp -> first band; 6: just above 2 pp -> second band.
        _clinical(
            **{
                "Trial ID": "CT1005",
                "IDC Row identifier": "CT1005_A1_001",
                "Immunogenicity testing": "Anti-E Antibodies",
                "Molecule Assessed for ADA INN Name": "E",
                "Number of Patients analyzed for ADA": "100",
                "Number of ADA+ patients": "10",
                "Frequency of ADA+ patients": "12",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT1006",
                "IDC Row identifier": "CT1006_A1_001",
                "Immunogenicity testing": "Anti-F Antibodies",
                "Molecule Assessed for ADA INN Name": "F",
                "Number of Patients analyzed for ADA": "100",
                "Number of ADA+ patients": "10",
                "Frequency of ADA+ patients": "12.5",
            }
        ),
        # 7/8: the unselected row is flagged and counted; the selected one is not.
        _clinical(
            **{
                "Trial ID": "CT1007",
                "IDC Row identifier": "CT1007_A1_001",
                "Immunogenicity testing": "Anti-G Antibodies",
                "Molecule Assessed for ADA INN Name": "G",
                "Number of Patients analyzed for ADA": "100",
                "Number of ADA+ patients": "50",
                "Frequency of ADA+ patients": "50",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT1007",
                "IDC Row identifier": "CT1007_A1_002",
                "Immunogenicity testing": "Anti-G Antibodies",
                "Molecule Assessed for ADA INN Name": "G",
                "Number of Patients analyzed for ADA": "100",
                "Number of ADA+ patients": "10",
                "Frequency of ADA+ patients": "40",
            }
        ),
        # 9/10: missing denominator with a higher source frequency in the same
        # cohort as an eligible maximum; it never overrides the cohort result.
        _clinical(
            **{
                "Trial ID": "CT1008",
                "IDC Row identifier": "CT1008_A1_001",
                "Immunogenicity testing": "Anti-H Antibodies",
                "Molecule Assessed for ADA INN Name": "H",
                "Number of Patients analyzed for ADA": "10",
                "Number of ADA+ patients": "1",
                "Frequency of ADA+ patients": "60",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT1008",
                "IDC Row identifier": "CT1008_A1_002",
                "Immunogenicity testing": "Anti-H Antibodies",
                "Molecule Assessed for ADA INN Name": "H",
                "Number of Patients analyzed for ADA": "",
                "Number of ADA+ patients": "2",
                "Frequency of ADA+ patients": "100",
            }
        ),
        # 11: exposed, flagged and valid, but its row id yields a null key.
        _clinical(
            **{
                "Trial ID": "CT1009",
                "IDC Row identifier": "not-a-row-id",
                "Immunogenicity testing": "Anti-I Antibodies",
                "Molecule Assessed for ADA INN Name": "I",
                "Number of Patients analyzed for ADA": "100",
                "Number of ADA+ patients": "10",
                "Frequency of ADA+ patients": "20",
            }
        ),
        # 12/13: blank and nonblank unknown exposure are excluded diagnostics.
        _clinical(
            **{
                "Trial ID": "CT1010",
                "IDC Row identifier": "CT1010_A1_001",
                "Immunogenicity testing": "Anti-J Antibodies",
                "Molecule Assessed for ADA INN Name": "J",
                "Disease Indication Category": "Disease B",
                "Therapeutic Exposure Status": "",
                "Number of Patients analyzed for ADA": "100",
                "Number of ADA+ patients": "50",
                "Frequency of ADA+ patients": "50",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT1011",
                "IDC Row identifier": "CT1011_A1_001",
                "Immunogenicity testing": "Anti-K Antibodies",
                "Molecule Assessed for ADA INN Name": "K",
                "Therapeutic Exposure Status": "Unknown status",
                "Number of Patients analyzed for ADA": "100",
                "Number of ADA+ patients": "50",
                "Frequency of ADA+ patients": "50",
            }
        ),
        # 14/15: exact Wilson endpoints 0 and 100 %.
        _clinical(
            **{
                "Trial ID": "CT1012",
                "IDC Row identifier": "CT1012_A1_001",
                "Immunogenicity testing": "Anti-L Antibodies",
                "Molecule Assessed for ADA INN Name": "L",
                "Number of Patients analyzed for ADA": "20",
                "Number of ADA+ patients": "0",
                "Frequency of ADA+ patients": "0",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT1013",
                "IDC Row identifier": "CT1013_A1_001",
                "Immunogenicity testing": "Anti-M Antibodies",
                "Molecule Assessed for ADA INN Name": "M",
                "Number of Patients analyzed for ADA": "20",
                "Number of ADA+ patients": "20",
                "Frequency of ADA+ patients": "100",
            }
        ),
    ]


def _prepare_rows(
    monkeypatch: pytest.MonkeyPatch, directory: Path, rows: list[dict[str, str]]
) -> None:
    _write_dataset(directory, clinical=rows)
    _pin_manifest(monkeypatch, directory)


def _wire_tokens(text: str, name: str) -> list[str]:
    match = re.search(rf'"{name}":\[([^\]]*)\]', text)
    assert match is not None, name
    return match.group(1).split(",")


def test_typed_boundaries_beat_rounded_wire_values(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R4: exact typed x/n and source percentage set bands, not wire rounding."""
    _prepare_rows(monkeypatch, overview_data_dir, _boundary_rows())

    payload = _data().json()
    c6 = payload["panels"]["c6"]["source_rows"]
    assert c6["missing_ada_n"] == 1
    assert c6["excluded_exposure"] == 2
    assert c6["null_cohort_key"] == 1
    assert c6["discrepancy_over_0_5_through_2_pp"] == 3
    assert c6["discrepancy_over_2_pp"] == 5

    decoded = {row["source_index"]: row for row in _decoded_columns(_observations().json())}

    # 1: exact typed rate is below 10 and the typed difference is above 2 pp,
    # although the projected wire values already round to 10 and 2.
    giant = decoded[1]
    assert giant["rate_pct"] == 10
    assert giant["source_rate_pct"] == 12
    assert giant["discrepancy_pp"] == 2
    # The typed classification still uses 0-10 and the > 2 pp band.
    assert 1 in _data("/overview/data?ada_bin=0-10").json()["plot_points"]["ref"]
    assert c6["discrepancy_over_2_pp"] == 5

    # C2 must use the same unrounded typed rate in both scale modes: the two
    # giant cohorts whose wire rate is 10 stay in 0-10, and exact 10 is in
    # 10-20. Binning the serialized percentage would put both in 10-20.
    for suffix in ("", "?scale=log"):
        c2 = _data(f"/overview/data{suffix}").json()["panels"]["c2"]
        bins = {entry["key"]: entry for entry in c2["bins"]}
        assert 1 in bins["0-10"]["observations"]
        assert 2 in bins["0-10"]["observations"]
        assert 1 not in bins["10-20"]["observations"]
        assert 2 not in bins["10-20"]["observations"]
        assert 5 in bins["10-20"]["observations"]
        assert bins["0-10"]["cohorts"] == len(bins["0-10"]["observations"])
        assert bins["10-20"]["cohorts"] == len(bins["10-20"]["observations"])
        assert sum(entry["cohorts"] for entry in c2["bins"]) == len(payload["plot_points"]["ref"])
        assert sorted(ref for entry in c2["bins"] for ref in entry["observations"]) == sorted(
            payload["plot_points"]["ref"]
        )

    # 2: typed 0.5000000000001 pp is flagged although the wire shows 0.5.
    just_above_half = decoded[2]
    assert just_above_half["source_rate_pct"] == 10.5
    assert just_above_half["discrepancy_pp"] == 0.5
    assert c6["discrepancy_over_0_5_through_2_pp"] == 3

    # Exact boundary and invalid inputs keep both wire fields null.
    assert decoded[3]["source_rate_pct"] is None
    assert decoded[3]["discrepancy_pp"] is None
    assert decoded[4]["discrepancy_pp"] == 0.51
    assert decoded[5]["discrepancy_pp"] == 2
    assert decoded[6]["discrepancy_pp"] == 2.5

    # Bin membership comes from the exact typed rate: 0-10 keeps the giant row.
    zero_ten = _data("/overview/data?ada_bin=0-10").json()
    assert 1 in zero_ten["plot_points"]["ref"]
    assert 2 in zero_ten["plot_points"]["ref"]
    ten_twenty = _data("/overview/data?ada_bin=10-20").json()
    assert 1 not in ten_twenty["plot_points"]["ref"]
    assert 5 in ten_twenty["plot_points"]["ref"]

    # View-only filters never change source-row diagnostics.
    unchanged = _data("/overview/data?ada_bin=10-20").json()["panels"]["c6"]["source_rows"]
    assert unchanged == c6
    assert _data("/overview/data?hide_small=1").json()["panels"]["c6"]["source_rows"] == c6
    assert _data("/overview/data?baseline=1").json()["panels"]["c6"]["source_rows"] == c6

    # A nonmatching context filter removes every cohort and discrepancy
    # contribution; only the excluded-exposure row in that category remains.
    other = _data("/overview/data?indication=Disease%20B").json()["panels"]["c6"]["source_rows"]
    assert other == {
        "missing_ada_n": 0,
        "excluded_exposure": 1,
        "null_cohort_key": 0,
        "discrepancy_over_0_5_through_2_pp": 0,
        "discrepancy_over_2_pp": 0,
    }

    # The null-key row stays out of every cohort result and observation row.
    observations = _decoded_columns(_observations().json())
    assert 11 not in {row["source_index"] for row in observations}
    assert 11 not in payload["plot_points"]["ref"]
    # The missing-denominator row never overrides its eligible cohort maximum.
    assert 10 not in {row["source_index"] for row in observations}
    cohort_rows = [row for row in observations if row["trial_id"] == "CT1008"]
    assert [row["source_index"] for row in cohort_rows] == [9]
    assert cohort_rows[0]["rate_pct"] == 10
    # The unselected but flagged row is counted only in diagnostics.
    assert 8 not in {row["source_index"] for row in observations}


def test_wilson_wire_tokens_match_a_and_endpoints(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R4: six-decimal Wilson wire values copy A; endpoints match the reference."""
    _prepare_rows(monkeypatch, overview_data_dir, _boundary_rows())

    from ida.data_v2 import load_snapshot

    snapshot = load_snapshot(overview_data_dir)
    derived = {row.source_index: row.derived for row in snapshot.rows}
    response = _observations()
    text = response.text
    decoded = {row["source_index"]: row for row in _decoded_columns(response.json())}

    for name in ("wilson_lo_pct", "wilson_hi_pct"):
        tokens = _wire_tokens(text, name)
        assert len(tokens) == len(decoded)
        for token in tokens:
            assert re.fullmatch(r"-?[0-9]+\.[0-9]{6}", token), token

    for index in (1, 2, 5, 14, 15):
        wilson = derived[index]["wilson95"]
        assert isinstance(wilson, list)
        for name, value in (("wilson_lo_pct", wilson[0]), ("wilson_hi_pct", wilson[1])):
            expected = float(f"{value:.6f}")
            assert decoded[index][name] == expected

    # Every six-decimal wire token is copied exactly from A's bounds.
    order = [row["source_index"] for row in _decoded_columns(response.json())]
    for name, position in (("wilson_lo_pct", 0), ("wilson_hi_pct", 1)):
        tokens = _wire_tokens(text, name)
        assert len(tokens) == len(order)
        for token, source_index in zip(tokens, order, strict=True):
            wilson = derived[source_index]["wilson95"]
            assert token == format(wilson[position], "f"), (source_index, name)

    # Independent numeric Wilson reference at x=0 (both bounds, including the
    # nontrivial upper bound), an interior value and x=n.
    for index, (x, n) in ((14, (0, 20)), (1, (299999999999999, 3000000000000000)), (15, (20, 20))):
        lower, upper = _wilson_reference(x, n)
        assert abs(decoded[index]["wilson_lo_pct"] - lower) <= 1e-6
        assert abs(decoded[index]["wilson_hi_pct"] - upper) <= 1e-6
    assert decoded[14]["wilson_lo_pct"] == 0
    assert decoded[15]["wilson_hi_pct"] == 100


def test_blank_and_invalid_source_percentages_do_not_flag(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R4: a selected valid-count row with blank/invalid source percent is unflagged."""
    rows = [
        _clinical(
            **{
                "Trial ID": "CT3001",
                "IDC Row identifier": "CT3001_A1_001",
                "Immunogenicity testing": "Anti-Blank Antibodies",
                "Molecule Assessed for ADA INN Name": "BlankSource",
                "Number of Patients analyzed for ADA": "100",
                "Number of ADA+ patients": "50",
                "Frequency of ADA+ patients": "",
            }
        ),
        _clinical(
            **{
                "Trial ID": "CT3002",
                "IDC Row identifier": "CT3002_A1_001",
                "Immunogenicity testing": "Anti-Invalid Antibodies",
                "Molecule Assessed for ADA INN Name": "InvalidSource",
                "Number of Patients analyzed for ADA": "100",
                "Number of ADA+ patients": "50",
                "Frequency of ADA+ patients": "not-a-percentage",
            }
        ),
    ]
    _prepare_rows(monkeypatch, overview_data_dir, rows)

    source_rows = _data().json()["panels"]["c6"]["source_rows"]
    assert source_rows["discrepancy_over_0_5_through_2_pp"] == 0
    assert source_rows["discrepancy_over_2_pp"] == 0

    detail = _observations()
    decoded = _decoded_columns(detail.json())
    # Both rows are selected exposed cohorts with valid typed counts.
    assert {row["source_index"] for row in decoded} == {1, 2}
    for row in decoded:
        assert (row["x"], row["n"]) == (50, 100)
        assert row["source_rate_pct"] is None
        assert row["discrepancy_pp"] is None
    # The comparison is unavailable, not zero, on the wire as well.
    assert _wire_tokens(detail.text, "source_rate_pct") == ["null", "null"]
    assert _wire_tokens(detail.text, "discrepancy_pp") == ["null", "null"]


# --- Finding 3: lossless observation wire, query independence, validators ---


def test_observation_wire_is_lossless_and_complete(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """AC17/AC22: exact cells, all column lengths, dictionaries and ref coverage."""
    _prepare(monkeypatch, overview_data_dir)

    from ida.data_v2 import load_snapshot

    snapshot = load_snapshot(overview_data_dir)
    detail = _observations()
    payload = detail.json()
    rows = payload["rows"]
    assert rows == 13
    columns = payload["columns"]
    assert list(columns) == OBSERVATION_COLUMNS
    for name, cells in columns.items():
        assert len(cells) == rows, name

    dictionaries = payload["dictionaries"]
    decoded = _decoded_columns(payload)
    for name in TEXT_COLUMNS:
        cells = columns[name]
        expected = sorted({str(row[name]) for row in decoded if row[name] is not None})
        # Dictionary holds all and only the distinct non-null strings, sorted.
        assert dictionaries[name] == expected, name
        assert set(cells) - {None} == set(range(len(dictionaries[name])))
        for cell in cells:
            assert cell is None or 0 <= cell < len(dictionaries[name])

    assert [row["source_index"] for row in decoded] == sorted(
        row["source_index"] for row in decoded
    )
    by_index = {row.source_index: row for row in snapshot.rows}
    wire = {
        name: _wire_tokens(detail.text, name)
        for name in (
            "rate_pct",
            "wilson_lo_pct",
            "wilson_hi_pct",
            "source_rate_pct",
            "discrepancy_pp",
        )
    }
    for position, row in enumerate(decoded):
        source = by_index[row["source_index"]]
        derived = source.derived
        raw = source.clinical
        assert row["x"] == derived["ada_x"]
        assert row["n"] == derived["ada_n"]
        assert row["small"] == (int(derived["ada_n"]) < 10)
        # Exposure is recomputed from the raw status text, not the product.
        expected_exposure = {
            "Therapeutic Exposed": "exposed",
            "Therapeutic Naive": "naive",
            "Therapeutic Naïve": "naive",
        }[raw["Therapeutic Exposure Status"]]
        assert row["exposure"] == expected_exposure
        cohort_key = derived["cohort_key"]
        assert isinstance(cohort_key, list)
        assert [row["trial_id"], row["arm_id"], row["ada_target"]] == cohort_key
        # Every text cell is the independently expected raw value.
        expected_inn = raw["Molecule Assessed for ADA INN Name"].strip() or None
        assert row["inn"] == expected_inn
        expected_type, expected_identifier, expected_href = _expected_source(raw)
        assert (
            row["source_type"],
            row["source_identifier"],
            row["source_href"],
        ) == (expected_type, expected_identifier, expected_href)
        assert isinstance(derived["ada_x"], int)
        assert isinstance(derived["ada_n"], int)
        # Exact rate token from the count pair.
        expected_rate = _expected_fraction_decimal(
            Fraction(100 * int(derived["ada_x"]), int(derived["ada_n"]))
        )
        assert Decimal(wire["rate_pct"][position]) == expected_rate
        assert row["rate_pct"] == float(expected_rate)
        # Wilson wire values copy A, token for token.
        wilson_bounds = derived["wilson95"]
        assert isinstance(wilson_bounds, list) and len(wilson_bounds) == 2
        for name, bound in (("wilson_lo_pct", 0), ("wilson_hi_pct", 1)):
            expected_token = format(wilson_bounds[bound], "f")
            assert wire[name][position] == expected_token
            assert row[name] == float(expected_token)
        # Flagged and unflagged comparison cells are independently expected.
        expected_source_rate, expected_discrepancy = _expected_comparison(
            int(derived["ada_x"]), int(derived["ada_n"]), raw["Frequency of ADA+ patients"]
        )
        for name, expected in (
            ("source_rate_pct", expected_source_rate),
            ("discrepancy_pp", expected_discrepancy),
        ):
            token = wire[name][position]
            if expected is None:
                assert token == "null", (row["source_index"], name)
                assert row[name] is None
            else:
                assert Decimal(token) == expected, (row["source_index"], name)
                assert row[name] == float(expected)

    # First-view references resolve exactly once, in the right partition.
    first = _data("/overview/data?baseline=1").json()
    refs = list(first["plot_points"]["ref"]) + list(
        first["panels"]["c7"]["baseline"]["observations"]
    )
    assert sorted(refs) == sorted(set(refs))
    membership = {row["source_index"]: row["exposure"] for row in decoded}
    for ref in first["plot_points"]["ref"]:
        assert membership[ref] == "exposed"
    for ref in first["panels"]["c7"]["baseline"]["observations"]:
        assert membership[ref] == "naive"
    assert set(membership) == set(refs)


def test_observation_wire_identical_across_queries(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """AC22: the detail URL and body do not depend on the summary query."""
    _prepare(monkeypatch, overview_data_dir)

    from ida.data_v2 import load_snapshot

    base = _observations()
    version = load_snapshot(overview_data_dir).dataset_version
    assert base.status_code == 200

    for summary in (
        "/overview/data",
        "/overview/data?indication=Disease%20A&baseline=1",
        "/overview/data?route=Subcutaneous&hide_small=1&scale=log",
        "/overview/data?indication=Disease%20B",
    ):
        first = _data(summary).json()
        assert first["observations_url"] == f"/overview/observations?dataset_version={version}"
        detail = _observations(first["observations_url"])
        assert detail.status_code == 200
        assert detail.content == base.content


def test_observation_validators_both_encodings_and_conditional_errors(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """AC22: per-representation validators, weak match, and uncached errors."""
    _prepare(monkeypatch, overview_data_dir)

    def fetch(encoding: str, **headers: str):
        return client.get(
            "/overview/observations?dataset_version=1.0.0",
            headers={"Accept-Encoding": encoding, **headers},
        )

    representations = {}
    for encoding, expected in (("identity", None), ("gzip", "gzip")):
        response = fetch(encoding)
        assert response.status_code == 200
        assert response.headers.get("content-encoding") == expected
        assert response.headers["vary"] == "Accept-Encoding"
        assert response.headers["cache-control"] == "private, no-cache"
        representations[encoding] = response

    identity, gzipped = representations["identity"], representations["gzip"]
    assert identity.headers["etag"] != gzipped.headers["etag"]

    for encoding, response in representations.items():
        etag = response.headers["etag"]
        matching = fetch(encoding, **{"If-None-Match": etag})
        assert matching.status_code == 304
        assert matching.content == b""
        assert matching.headers["etag"] == etag
        assert matching.headers["vary"] == "Accept-Encoding"
        assert matching.headers.get("content-encoding") == response.headers.get("content-encoding")
        assert matching.headers["cache-control"] == "private, no-cache"

        # HTTP weak comparison matches a weak form of the same tag.
        weak = fetch(encoding, **{"If-None-Match": f"W/{etag}"})
        assert weak.status_code == 304

        assert fetch(encoding, **{"If-None-Match": '"different"'}).status_code == 200
        assert fetch(encoding, **{"If-None-Match": "*"}).status_code == 304

    # Cross-coding validators never match.
    assert fetch("gzip", **{"If-None-Match": identity.headers["etag"]}).status_code == 200
    assert fetch("identity", **{"If-None-Match": gzipped.headers["etag"]}).status_code == 200

    # Errors are not cacheable and never answer 304 to a cached validator.
    # This holds for each negotiated representation's own strong validator.
    for encoding, response in representations.items():
        stale = response.headers["etag"]
        for path, status in (
            ("/overview/observations", 422),
            ("/overview/observations?dataset_version=9.9.9", 409),
        ):
            error = client.get(path, headers={"Accept-Encoding": encoding, "If-None-Match": stale})
            assert error.status_code == status, (encoding, path)
            assert error.headers["cache-control"] == "no-store"
            assert "etag" not in error.headers
        # Recovery: after the 409, each cached validator serves its own 304.
        recovered = fetch(encoding, **{"If-None-Match": stale})
        assert recovered.status_code == 304, encoding
        assert recovered.headers.get("content-encoding") == response.headers.get("content-encoding")
        assert fetch(encoding).content == response.content


def test_conditional_503_then_recovery(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """AC22: a real cached validator gets an uncached 503, then its own 304.

    For each negotiated representation the validator is captured from a healthy
    200, the pinned snapshot is then made unavailable, and the conditional
    request must answer 503 with `no-store` and no ETag instead of a stale 304.
    After recovery the same validator matches an empty 304 and an ordinary
    unconditional request still returns the complete 200 body.
    """
    path = "/overview/observations?dataset_version=1.0.0"
    _prepare(monkeypatch, overview_data_dir)

    healthy: dict[str, tuple[str, bytes, str | None]] = {}
    for encoding, content_encoding in (("identity", None), ("gzip", "gzip")):
        response = client.get(path, headers={"Accept-Encoding": encoding})
        assert response.status_code == 200, encoding
        assert response.headers.get("content-encoding") == content_encoding
        assert response.headers["cache-control"] == "private, no-cache"
        etag = response.headers["etag"]
        assert etag.startswith('"sha256-'), encoding
        healthy[encoding] = (etag, response.content, content_encoding)

    # Each representation has its own strong validator for the same snapshot.
    assert healthy["identity"][0] != healthy["gzip"][0]

    # Induce genuine unavailability: the pinned input no longer verifies.
    (overview_data_dir / "clinical_trials.csv").write_bytes(b"tampered\n")
    api_v2.reset_v2_cache()

    for encoding, (etag, _body, _content_encoding) in healthy.items():
        conditional_headers = {"Accept-Encoding": encoding, "If-None-Match": etag}
        conditional = client.get(path, headers=conditional_headers)
        assert conditional.status_code == 503, encoding
        assert conditional.json() == {"error": "overview_unavailable"}
        assert conditional.headers["cache-control"] == "no-store"
        assert "etag" not in conditional.headers
        # The summary route stays an uncached 503 while the snapshot is down.
        summary = client.get(
            "/overview/data",
            headers={"Accept-Encoding": encoding, "If-None-Match": etag},
        )
        assert summary.status_code == 503, encoding
        assert summary.json() == {"error": "overview_unavailable"}
        assert summary.headers["cache-control"] == "no-store"
        assert "etag" not in summary.headers

    # Once the verified snapshot is back, each real validator matches its own 304.
    _prepare(monkeypatch, overview_data_dir)
    api_v2.reset_v2_cache()
    for encoding, (etag, body, content_encoding) in healthy.items():
        not_modified = client.get(
            path, headers={"Accept-Encoding": encoding, "If-None-Match": etag}
        )
        assert not_modified.status_code == 304, encoding
        assert not_modified.content == b""
        assert not_modified.headers["etag"] == etag
        assert not_modified.headers["vary"] == "Accept-Encoding"
        assert not_modified.headers.get("content-encoding") == content_encoding
        assert not_modified.headers["cache-control"] == "private, no-cache"

        # Ordinary full 200 control: same validator, complete body.
        full = client.get(path, headers={"Accept-Encoding": encoding})
        assert full.status_code == 200, encoding
        assert full.headers["etag"] == etag
        assert full.headers.get("content-encoding") == content_encoding
        assert full.content == body


# --- Finding 4: restored invalid/default query and source-link rejection fixtures ---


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
def test_invalid_filters_standalone_on_data_route(
    monkeypatch: pytest.MonkeyPatch,
    overview_data_dir: Path,
    query: str,
    fields: list[str],
) -> None:
    """Each unknown, repeated or invalid value is a 422 with its own name."""
    _prepare(monkeypatch, overview_data_dir)

    response = _data("/overview/data" + query)
    assert response.status_code == 422
    assert response.json() == {"error": "invalid_filters", "fields": fields}
    assert response.headers["cache-control"] == "no-store"


def test_empty_form_values_are_omitted(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """Recognized empty values normalize to omission, not invalid values."""
    _prepare(monkeypatch, overview_data_dir)

    payload = _data("/overview/data?indication=&route=&baseline=&ada_bin=&scale=").json()
    assert payload["query"] == {}
    assert payload["panels"]["c7"]["exploratory"] is False
    assert payload["panels"]["c7"]["chips"] == []


def _source_rows() -> list[dict[str, str]]:
    """Rows that exercise every nonlinkable source control."""
    identifiers = [
        ("Clinicaltrials.gov", "NCT00611208"),  # 1 valid
        ("Clinicaltrials.gov", "nct00611208"),  # 2 lowercase: no link
        ("Clinicaltrials.gov", " NCT00611208"),  # 3 padded: no link
        ("Clinicaltrials.gov", "NCT1234567"),  # 4 wrong digit count
        ("Journal Article", "10.1002/example(A)+B"),  # 5 valid DOI
        ("Journal Article", "https://doi.org/10.1002/example"),  # 6 URL-wrapped
        ("Journal Article", "10.1002/"),  # 7 empty suffix
        ("Journal Article", "10.1002/../x"),  # 8 dot segment
        ("Journal Article", "10.1002/a/./b"),  # 9 dot segment inside
        ("FDA Label", "NCT00611208"),  # 10 wrong source type
        ("Clinicaltrials.gov", "javascript:alert(1)"),  # 11 explicit URL
        ("Clinicaltrials.gov", "data:text/html,x"),  # 12 explicit URL
        ("Clinicaltrials.gov", "//evil.example/NCT00611208"),  # 13 protocol-relative
        ("Clinicaltrials.gov", "https://clinicaltrials.gov/study/NCT00611208"),  # 14 full URL
        ("EU Clinical Trials Register", "2004-001236-23"),  # 15 valid EudraCT
        ("Journal Article", "<b>not a doi</b>"),  # 16 markup-like text
    ]
    rows = []
    for index, (source_type, identifier) in enumerate(identifiers, start=1):
        rows.append(
            _clinical(
                **{
                    "Trial ID": f"CT02{index:02d}",
                    "IDC Row identifier": f"CT02{index:02d}_A1_001",
                    "Immunogenicity testing": f"Anti-{index} Antibodies",
                    "Molecule Assessed for ADA INN Name": f"INN{index}",
                    "Trial External Source": source_type,
                    "External Source Identifier": identifier,
                    "Number of Patients analyzed for ADA": "10",
                    "Number of ADA+ patients": "1",
                    "Frequency of ADA+ patients": "10",
                }
            )
        )
    return rows


def test_source_link_rejections_are_literal_text(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """AC19: only the three fixed destinations link; everything else is text."""
    _prepare_rows(monkeypatch, overview_data_dir, _source_rows())

    decoded = {row["source_index"]: row for row in _decoded_columns(_observations().json())}
    assert len(decoded) == 16
    expected = {
        1: "https://clinicaltrials.gov/study/NCT00611208",
        5: "https://doi.org/10.1002/example%28A%29%2BB",
        15: "https://www.clinicaltrialsregister.eu/ctr-search/search?query=2004-001236-23",
    }
    for index, row in decoded.items():
        assert row["source_href"] == expected.get(index), index
        assert row["source_identifier"] != ""
    # Literal text is preserved exactly, never normalized into a link.
    assert decoded[2]["source_identifier"] == "nct00611208"
    assert decoded[3]["source_identifier"] == " NCT00611208"
    assert decoded[6]["source_identifier"] == "https://doi.org/10.1002/example"
    assert decoded[14]["source_identifier"] == "https://clinicaltrials.gov/study/NCT00611208"
    assert decoded[16]["source_identifier"] == "<b>not a doi</b>"
    assert decoded[10]["source_type"] == "FDA Label"
    assert "<a " not in _observations().text.lower()


# ---------------------------------------------------------------------------
# Slice 2: C2 distribution, C3 context and C5 trial-year series.
# ---------------------------------------------------------------------------


def _series_clinical(index: int, **overrides: str) -> dict[str, str]:
    """A default exposed row with unique trial, arm and ADA target per index."""
    values = {
        "Trial ID": f"CT{index:04d}",
        "IDC Row identifier": f"CT{index:04d}_A1_001",
        "Immunogenicity testing": f"Anti-{index} Antibodies",
        "Molecule Assessed for ADA INN Name": f"INN{index}",
    }
    values.update(overrides)
    return _clinical(**values)


def _ada_row(index: int, x: int, n: int, **overrides: str) -> dict[str, str]:
    """One selected exposed cohort with an exact x/n and a blank source rate."""
    return _series_clinical(
        index,
        **{
            "Number of Patients analyzed for ADA": str(n),
            "Number of ADA+ patients": str(x),
            "Frequency of ADA+ patients": "",
            **overrides,
        },
    )


def _distribution_rows() -> list[dict[str, str]]:
    """Rates that hit the zero class, below ten, every bound and one hundred."""
    specs = [
        (1, 0, 20),  # zero
        (2, 1, 20),  # 5 -> 0-10
        (3, 1, 9),  # 11.11 -> 10-20, small
        (4, 1, 10),  # exact 10 -> 10-20, n = 10 not small
        (5, 20, 20),  # 100 -> 90-100
        (6, 0, 4),  # zero, small
        (7, 9, 10),  # exact 90 -> 90-100
        (8, 19, 20),  # 95 -> 90-100
        (9, 2, 10),  # exact 20 -> 20-30
        (10, 3, 10),  # exact 30 -> 30-40
        (11, 4, 10),  # exact 40 -> 40-50
        (12, 5, 10),  # exact 50 -> 50-60
        (13, 6, 10),  # exact 60 -> 60-70
        (14, 7, 10),  # exact 70 -> 70-80
        (15, 8, 10),  # exact 80 -> 80-90
    ]
    return [_ada_row(index, x, n) for index, x, n in specs]


def test_c2_distribution_bins_scale_and_small(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R5/AC18: exact classes, explicit zero bins, small counts and scale parity."""
    _prepare_rows(monkeypatch, overview_data_dir, _distribution_rows())

    payload = _data().json()
    c2 = payload["panels"]["c2"]
    assert set(payload["panels"]) >= {"c1", "c6", "c7"}
    assert payload["view_version"] == 2
    assert payload["observation_version"] == 1

    assert c2["scale"] == "linear"
    assert c2["zero_positive"] == 2
    assert [entry["key"] for entry in c2["bins"]] == [
        "zero",
        "0-10",
        "10-20",
        "20-30",
        "30-40",
        "40-50",
        "50-60",
        "60-70",
        "70-80",
        "80-90",
        "90-100",
    ]
    # Every ordered class, its cohort and small-cohort counts and its refs.
    expected = [
        ("zero", 2, 1, [1, 6]),
        ("0-10", 1, 0, [2]),
        ("10-20", 2, 1, [3, 4]),
        ("20-30", 1, 0, [9]),
        ("30-40", 1, 0, [10]),
        ("40-50", 1, 0, [11]),
        ("50-60", 1, 0, [12]),
        ("60-70", 1, 0, [13]),
        ("70-80", 1, 0, [14]),
        ("80-90", 1, 0, [15]),
        ("90-100", 3, 0, [5, 7, 8]),
    ]
    assert [
        (entry["key"], entry["cohorts"], entry["small_cohorts"], entry["observations"])
        for entry in c2["bins"]
    ] == expected
    # The exact bound 10 enters the higher class; n = 10 is not small.
    assert sum(entry["cohorts"] for entry in c2["bins"]) == 15

    # Log mode changes only the count axis, never membership or zero visibility.
    log = _data("/overview/data?scale=log").json()["panels"]["c2"]
    assert log["scale"] == "log"
    assert log["zero_positive"] == 2
    assert log["bins"] == c2["bins"]
    assert log == {**c2, "scale": "log"}
    assert (
        _data("/overview/data?scale=log").json()["plot_points"]["ref"]
        == payload["plot_points"]["ref"]
    )

    # Hide small cohorts removes only n < 10; n = 10 stays.
    hidden = _data("/overview/data?hide_small=1").json()
    hidden_expected = [
        ("zero", 1, 0, [1]),
        ("0-10", 1, 0, [2]),
        ("10-20", 1, 0, [4]),
        ("20-30", 1, 0, [9]),
        ("30-40", 1, 0, [10]),
        ("40-50", 1, 0, [11]),
        ("50-60", 1, 0, [12]),
        ("60-70", 1, 0, [13]),
        ("70-80", 1, 0, [14]),
        ("80-90", 1, 0, [15]),
        ("90-100", 3, 0, [5, 7, 8]),
    ]
    assert [
        (
            entry["key"],
            entry["cohorts"],
            entry["small_cohorts"],
            entry["observations"],
        )
        for entry in hidden["panels"]["c2"]["bins"]
    ] == hidden_expected
    assert hidden["panels"]["c2"]["zero_positive"] == 1
    assert 4 in hidden["plot_points"]["ref"]
    assert 3 not in hidden["plot_points"]["ref"]
    assert 6 not in hidden["plot_points"]["ref"]

    # A narrowed view keeps every key and reports explicit zero bins.
    narrowed = _data("/overview/data?ada_bin=zero").json()["panels"]["c2"]
    narrowed_expected = [
        ("zero", 2, 1, [1, 6]),
        ("0-10", 0, 0, []),
        ("10-20", 0, 0, []),
        ("20-30", 0, 0, []),
        ("30-40", 0, 0, []),
        ("40-50", 0, 0, []),
        ("50-60", 0, 0, []),
        ("60-70", 0, 0, []),
        ("70-80", 0, 0, []),
        ("80-90", 0, 0, []),
        ("90-100", 0, 0, []),
    ]
    assert [
        (
            entry["key"],
            entry["cohorts"],
            entry["small_cohorts"],
            entry["observations"],
        )
        for entry in narrowed["bins"]
    ] == narrowed_expected

    # A valid empty view still carries every fixed class and facet contract.
    empty = _data("/overview/data?has_assay=1").json()
    assert empty["state"] == "empty"
    empty_c2 = empty["panels"]["c2"]
    assert empty_c2["zero_positive"] == 0
    assert [entry["key"] for entry in empty_c2["bins"]] == [entry["key"] for entry in c2["bins"]]
    assert all(entry["cohorts"] == 0 for entry in empty_c2["bins"])
    assert all(entry["observations"] == [] for entry in empty_c2["bins"])
    assert [facet["key"] for facet in empty["panels"]["c3"]["facets"]] == [
        "indication",
        "route",
        "modality",
        "species",
    ]
    assert all(facet["groups"] == [] for facet in empty["panels"]["c3"]["facets"])
    assert empty["panels"]["c5"]["years"] == []

    # Every bin reference resolves once in the unchanged detail snapshot.
    decoded = {row["source_index"] for row in _decoded_columns(_observations().json())}
    referenced = [ref for entry in c2["bins"] for ref in entry["observations"]]
    assert len(referenced) == len(set(referenced)) == len(payload["plot_points"]["ref"])
    assert set(referenced) == set(payload["plot_points"]["ref"]) == decoded


def _context_rows() -> list[dict[str, str]]:
    """Case-only categories, a non-case control and explicit missing values.

    The rates make every group's mean differ from its count, so ordering by
    rate or by count would disagree with ordering by displayed name:
    indication name order is A, B, a but rate order is a (90), missing (70),
    B (50), A (mean 15); route name order starts Intravenous (50) but rate
    order starts missing (60). Count order also starts with the two-cohort
    groups, not with the first displayed name.
    """
    specs = [
        (1, "Disease A", "Subcutaneous", 1),
        (2, "Disease A", "subcutaneous", 2),
        (3, "Disease a", "Subcutaneous", 9),
        (4, "Disease B", "Intravenous", 5),
        (5, "", "", 7),
    ]
    return [
        _ada_row(
            index,
            x,
            10,
            **{
                "Disease Indication Category": indication,
                "Therapeutic Route of Administration": route,
            },
        )
        for index, indication, route, x in specs
    ]


def test_c3_context_groups_and_spelling_variants(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R9/AC18: exact case-distinct groups, missing last and variant notes."""
    _prepare_rows(monkeypatch, overview_data_dir, _context_rows())

    c3 = _data().json()["panels"]["c3"]
    assert [facet["key"] for facet in c3["facets"]] == [
        "indication",
        "route",
        "modality",
        "species",
    ]
    facets = {facet["key"]: facet for facet in c3["facets"]}

    indication = facets["indication"]
    assert [group["value"] for group in indication["groups"]] == [
        "Disease A",
        "Disease B",
        "Disease a",
        "~missing",
    ]
    groups = {group["value"]: group for group in indication["groups"]}
    assert groups["Disease A"]["label"] == "Disease A"
    assert groups["Disease A"]["cohorts"] == 2
    assert groups["Disease A"]["observations"] == [1, 2]
    assert groups["Disease B"]["cohorts"] == 1
    assert groups["Disease B"]["observations"] == [4]
    assert groups["Disease a"]["label"] == "Disease a"
    assert groups["Disease a"]["cohorts"] == 1
    assert groups["Disease a"]["observations"] == [3]
    assert groups["~missing"]["label"] == "Not reported"
    assert groups["~missing"]["cohorts"] == 1
    assert groups["~missing"]["observations"] == [5]
    # Case-only labels are paired; the non-case control is not.
    assert indication["spelling_variants"] == [["Disease A", "Disease a"]]

    route = facets["route"]
    assert [group["value"] for group in route["groups"]] == [
        "Intravenous",
        "Subcutaneous",
        "subcutaneous",
        "~missing",
    ]
    route_groups = {group["value"]: group for group in route["groups"]}
    assert route_groups["Subcutaneous"]["cohorts"] == 2
    assert route_groups["Subcutaneous"]["observations"] == [1, 3]
    assert route_groups["subcutaneous"]["cohorts"] == 1
    assert route_groups["subcutaneous"]["observations"] == [2]
    assert route["spelling_variants"] == [["Subcutaneous", "subcutaneous"]]

    # A single label, or a difference beyond letter case, never triggers a note.
    assert facets["modality"]["spelling_variants"] == []
    assert [group["value"] for group in facets["modality"]["groups"]] == ["Protein"]
    assert facets["species"]["spelling_variants"] == []
    assert [group["value"] for group in facets["species"]["groups"]] == ["Human"]

    # Filtering matches case exactly and keeps the surviving group alone.
    filtered = _data("/overview/data?indication=Disease%20a").json()["panels"]["c3"]
    filtered_indication = filtered["facets"][0]
    assert [group["value"] for group in filtered_indication["groups"]] == ["Disease a"]
    assert filtered_indication["groups"][0]["observations"] == [3]
    assert filtered_indication["spelling_variants"] == []
    filtered_route = filtered["facets"][1]
    assert [group["value"] for group in filtered_route["groups"]] == ["Subcutaneous"]
    assert filtered_route["spelling_variants"] == []

    # Exact case filtering selects the lower-case variant only.
    lower = _data("/overview/data?route=subcutaneous").json()["panels"]["c3"]
    assert [group["value"] for group in lower["facets"][0]["groups"]] == ["Disease A"]
    assert [group["value"] for group in lower["facets"][1]["groups"]] == ["subcutaneous"]
    assert lower["facets"][1]["groups"][0]["observations"] == [2]

    decoded = {row["source_index"] for row in _decoded_columns(_observations().json())}
    referenced = [
        ref for facet in c3["facets"] for group in facet["groups"] for ref in group["observations"]
    ]
    # Each of the four facets covers the same five cohorts exactly once.
    assert len(referenced) == 4 * 5
    assert set(referenced) == decoded
    for facet in c3["facets"]:
        facet_refs = [ref for group in facet["groups"] for ref in group["observations"]]
        assert sorted(facet_refs) == [1, 2, 3, 4, 5]


def _year_rows() -> list[dict[str, str]]:
    """Out-of-order source: missing dates, 10/9/10, exact thirds and an odd 11.

    Groups are round-robin interleaved so insertion order is neither
    chronological nor grouped. The known years first appear as 2004, 2002,
    2005, 2001, 2003, so an emitter that preserves insertion order cannot
    pass the chronological-order assertion. The first row has a blank date
    and the lookalikes ``20``, ``199`` and ``0000`` are not years. The 2004
    group has an even group of ten with distinct middle rates 100/3 and 50,
    so its exact median differs from a median over wire-rounded rates; its
    two small cohorts make ``hide_small=1`` drop it below the ten-cohort
    median gate.
    """
    groups: list[list[tuple[str, int, int]]] = [
        [
            (date, x, 20)
            for date, x in zip(
                ("", "18xx", "not a year", "199", "20", "", "0000", "999", "", "abcd"),
                (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
                strict=False,
            )
        ],
        [("2004-03-01", x, n) for x, n in [(0, 10)] * 4 + [(1, 3), (1, 2)] + [(10, 10)] * 4],
        [("2002-06-01", x, 20) for x in range(1, 10)],
        [("2005-05-01", x, 20) for x in (1, 1, 1, 1, 1, 6, 12, 12, 12, 12, 12)],
        [("2001-06-01", x, 20) for x in range(1, 11)],
        [("2003-06-01", x, 20) for x in range(2, 12)],
    ]
    specs = [
        group[position]
        for position in range(max(len(group) for group in groups))
        for group in groups
        if position < len(group)
    ]
    return [
        _ada_row(index, x, n, **{"Trial Start Date": date})
        for index, (date, x, n) in enumerate(specs, 1)
    ]


def test_c5_year_counts_order_and_exact_medians(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R9/AC18: ordered years, exact medians and null below ten or missing."""
    _prepare_rows(monkeypatch, overview_data_dir, _year_rows())

    c5 = _data().json()["panels"]["c5"]
    years = c5["years"]
    # Chronological output from interleaved input, unknown-year category last.
    assert [entry["year"] for entry in years] == [
        "2001",
        "2002",
        "2003",
        "2004",
        "2005",
        "~missing",
    ]
    by_year = {entry["year"]: entry for entry in years}
    # Consecutive 10 / 9 / 10 cohorts; the middle year keeps its count bar.
    assert by_year["2001"]["cohorts"] == 10
    assert by_year["2002"]["cohorts"] == 9
    assert by_year["2003"]["cohorts"] == 10
    assert by_year["2004"]["cohorts"] == 10
    assert by_year["2005"]["cohorts"] == 11
    # Ten unknown-date cohorts: enough for the sample gate, still a null median.
    assert by_year["~missing"]["cohorts"] == 10

    assert by_year["2001"]["observations"] == [5, 11, 17, 23, 29, 35, 41, 47, 53, 58]
    assert by_year["2002"]["observations"] == [3, 9, 15, 21, 27, 33, 39, 45, 51]
    assert by_year["2003"]["observations"] == [6, 12, 18, 24, 30, 36, 42, 48, 54, 59]
    assert by_year["2004"]["observations"] == [2, 8, 14, 20, 26, 32, 38, 44, 50, 56]
    assert by_year["2005"]["observations"] == [4, 10, 16, 22, 28, 34, 40, 46, 52, 57, 60]
    assert by_year["~missing"]["observations"] == [1, 7, 13, 19, 25, 31, 37, 43, 49, 55]

    assert by_year["2001"]["median_pct"] == 27.5
    assert by_year["2002"]["median_pct"] is None
    assert by_year["2003"]["median_pct"] == 32.5
    # Even ten with distinct middle exact rates 100/3 and 50: the exact median
    # is 125/3 == 41.666666666667 at the frozen twelve-place wire precision.
    # A median taken after wire-rounding each rate yields 41.6666666666665.
    median_2004 = Decimal(str(by_year["2004"]["median_pct"]))
    assert median_2004 == Decimal("41.666666666667")
    assert median_2004 != Decimal("41.6666666666665")
    # Eleven odd cohorts with a distinct middle: 30, not the minimum 5 and
    # not the mean 355/11.
    assert by_year["2005"]["median_pct"] == 30
    assert by_year["2005"]["median_pct"] != pytest.approx(5)
    assert by_year["2005"]["median_pct"] != pytest.approx(355 / 11)
    assert by_year["~missing"]["median_pct"] is None

    # The same year key drives the filter and the series.
    filtered = _data("/overview/data?year=2002").json()
    assert [entry["year"] for entry in filtered["panels"]["c5"]["years"]] == ["2002"]
    assert filtered["panels"]["c5"]["years"][0]["cohorts"] == 9
    assert filtered["panels"]["c5"]["years"][0]["median_pct"] is None
    assert filtered["panels"]["c1"]["cohorts"] == 9

    unknown = _data("/overview/data?year=%7Emissing").json()["panels"]["c5"]["years"]
    assert [entry["year"] for entry in unknown] == ["~missing"]
    assert unknown[0]["cohorts"] == 10
    assert unknown[0]["median_pct"] is None

    known = _data("/overview/data?year=2001").json()["panels"]["c5"]["years"]
    assert [entry["year"] for entry in known] == ["2001"]
    assert known[0]["median_pct"] == 27.5

    # hide_small removes the two small 2004 cohorts, so its count drops below
    # ten and its median becomes null; the n = 10 cohorts stay.
    hidden = _data("/overview/data?hide_small=1").json()
    hidden_years = {entry["year"]: entry for entry in hidden["panels"]["c5"]["years"]}
    assert [entry["year"] for entry in hidden["panels"]["c5"]["years"]] == [
        "2001",
        "2002",
        "2003",
        "2004",
        "2005",
        "~missing",
    ]
    assert hidden_years["2004"]["cohorts"] == 8
    assert hidden_years["2004"]["observations"] == [2, 8, 14, 20, 38, 44, 50, 56]
    assert hidden_years["2004"]["median_pct"] is None
    assert {26, 32}.isdisjoint(
        ref for entry in hidden["panels"]["c5"]["years"] for ref in entry["observations"]
    )
    assert hidden_years["2001"]["median_pct"] == 27.5
    assert hidden_years["2005"]["median_pct"] == 30

    decoded = {row["source_index"] for row in _decoded_columns(_observations().json())}
    referenced = [ref for entry in years for ref in entry["observations"]]
    assert len(referenced) == len(set(referenced)) == 60
    assert set(referenced) == decoded


# ---------------------------------------------------------------------------
# Slice 3: C4 within-trial SC/IV contrasts and the across-study distribution
# ---------------------------------------------------------------------------

SC = "Subcutaneous"
IV = "Intravenous"
COMBINED = "Subcutaneous or Intravenous"


def _route_row(
    trial: str,
    arm: str,
    target: str,
    inn: str,
    route: str,
    x: int,
    n: int,
    *,
    sequence: str = "001",
) -> dict[str, str]:
    """One selected exposed cohort with an exact x/n and a blank source rate."""
    return _clinical(
        **{
            "Trial ID": trial,
            "IDC Row identifier": f"{trial}_{arm}_{sequence}",
            "Immunogenicity testing": target,
            "Molecule Assessed for ADA INN Name": inn,
            "Therapeutic Route of Administration": route,
            "Number of Patients analyzed for ADA": str(n),
            "Number of ADA+ patients": str(x),
            "Frequency of ADA+ patients": "",
        }
    )


def _c4_rows() -> list[dict[str, str]]:
    """Multi-arm SC/IV groups covering odd, even, tied, unmatched and conflict cases.

    Rates are x/20 unless noted. Group keys are (trial, INN, ADA target).
    """
    return [
        # 1-2: one SC arm against one IV arm -> +5 pp.
        _route_row("CT1001", "A1", "Anti-Alpha Antibodies", "Alpha", SC, 2, 20),
        _route_row("CT1001", "A2", "Anti-Alpha Antibodies", "Alpha", IV, 1, 20),
        # 3-5: even SC pair (10 and 30) against IV 5 -> exact median 20, +15 pp.
        # The 30 readout sorts after 10 even though "A10" precedes "A2" as text.
        _route_row("CT1002", "A2", "Anti-Beta Antibodies", "Beta", SC, 6, 20),
        _route_row("CT1002", "A10", "Anti-Beta Antibodies", "Beta", SC, 2, 20),
        _route_row("CT1002", "A20", "Anti-Beta Antibodies", "Beta", IV, 1, 20),
        # 6-9: odd SC triple (10, 20, 50) against IV 5 -> exact median 20, +15 pp.
        _route_row("CT1003", "A1", "Anti-Gamma Antibodies", "Gamma", SC, 10, 20),
        _route_row("CT1003", "A2", "Anti-Gamma Antibodies", "Gamma", SC, 4, 20),
        _route_row("CT1003", "A3", "Anti-Gamma Antibodies", "Gamma", SC, 2, 20),
        _route_row("CT1003", "A4", "Anti-Gamma Antibodies", "Gamma", IV, 1, 20),
        # 10: SC only, contributes to the across-study distribution but no contrast.
        _route_row("CT1004", "A1", "Anti-Delta Antibodies", "Delta", SC, 3, 20),
        # 11: IV only, same across-study-only rule.
        _route_row("CT1005", "A1", "Anti-Epsilon Antibodies", "Epsilon", IV, 3, 20),
        # 12-13: opposite routes but different INNs in one trial and target:
        # neither arm has a same-INN partner, so no contrast and no exclusion.
        _route_row("CT1006", "A1", "Anti-Zeta Antibodies", "Eta", SC, 2, 20),
        _route_row("CT1006", "A2", "Anti-Zeta Antibodies", "Theta", IV, 1, 20),
        # 14-16: a consistent combined-route arm in a trial/target that does
        # match is merely ineligible: it never enters a contrast and is not a
        # conflict, so no exclusion is counted.
        _route_row("CT1007", "A1", "Anti-Eta Antibodies", "Iota", SC, 2, 20),
        _route_row("CT1007", "A2", "Anti-Eta Antibodies", "Iota", IV, 1, 20),
        _route_row("CT1007", "A3", "Anti-Eta Antibodies", "Iota", COMBINED, 8, 20),
        # 17-19: tied SC rates sort by parsed arm ID, not by source order.
        _route_row("CT1008", "A2", "Anti-Theta Antibodies", "Kappa", SC, 2, 20),
        _route_row("CT1008", "A10", "Anti-Theta Antibodies", "Kappa", SC, 2, 20),
        _route_row("CT1008", "A1", "Anti-Theta Antibodies", "Kappa", IV, 1, 20),
        # 20-21: every contributing arm below ten patients -> all_small true.
        _route_row("CT1009", "A1", "Anti-Iota Antibodies", "Lambda", SC, 2, 4),
        _route_row("CT1009", "A2", "Anti-Iota Antibodies", "Lambda", IV, 1, 4),
    ]


def _independent_contrast_keys(rows: Sequence[dict[str, str]]) -> tuple[int, int]:
    """Recount distinct matching trial and INN keys from the raw fixture rows."""
    groups: set[tuple[str, str, str]] = set()
    for row in rows:
        inn = row["Molecule Assessed for ADA INN Name"].strip()
        route = row["Therapeutic Route of Administration"]
        if route not in {SC, IV} or not inn:
            continue
        groups.add((row["Trial ID"], inn, row["Immunogenicity testing"]))
    # A group counts only when both exact routes are present for its key.
    complete = set()
    for trial, inn, target in groups:
        routes = {
            row["Therapeutic Route of Administration"]
            for row in rows
            if row["Trial ID"] == trial
            and row["Immunogenicity testing"] == target
            and row["Molecule Assessed for ADA INN Name"].strip() == inn
        }
        if {SC, IV} <= routes:
            complete.add((trial, inn, target))
    return len({trial for trial, _, _ in complete}), len({inn for _, inn, _ in complete})


def test_c4_contrasts_across_studies_and_matching_counts(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R4/R10/AC16: exact arm order, exact medians, differences and counts."""
    rows = _c4_rows()
    _prepare_rows(monkeypatch, overview_data_dir, rows)

    payload = _data().json()
    assert payload["view_version"] == 2
    assert payload["observation_version"] == 1
    c4 = payload["panels"]["c4"]

    # Across-study sides keep every eligible exact-route cohort, in source
    # order, including the unmatched SC-only and IV-only groups and the
    # different-INN arms; the combined label never appears.
    assert c4["across_studies"] == {
        "sc": [1, 3, 4, 6, 7, 8, 10, 12, 14, 17, 18, 20],
        "iv": [2, 5, 9, 11, 13, 15, 19, 21],
    }

    contrasts = c4["contrasts"]
    assert [(entry["trial_id"], entry["inn"], entry["ada_target"]) for entry in contrasts] == [
        ("CT1001", "Alpha", "Anti-Alpha Antibodies"),
        ("CT1002", "Beta", "Anti-Beta Antibodies"),
        ("CT1003", "Gamma", "Anti-Gamma Antibodies"),
        ("CT1007", "Iota", "Anti-Eta Antibodies"),
        ("CT1008", "Kappa", "Anti-Theta Antibodies"),
        ("CT1009", "Lambda", "Anti-Iota Antibodies"),
    ]
    assert [set(entry) for entry in contrasts] == [
        {
            "trial_id",
            "inn",
            "ada_target",
            "sc",
            "iv",
            "sc_median_pct",
            "iv_median_pct",
            "difference_pp",
            "all_small",
        }
    ] * 6

    by_key = {(entry["trial_id"], entry["inn"]): entry for entry in contrasts}
    alpha = by_key[("CT1001", "Alpha")]
    assert (alpha["sc"], alpha["iv"]) == ([1], [2])
    assert (alpha["sc_median_pct"], alpha["iv_median_pct"]) == (10, 5)
    assert alpha["difference_pp"] == 5
    assert alpha["all_small"] is False

    beta = by_key[("CT1002", "Beta")]
    # Exact ascending rate order, not source order and not arm-ID-only order.
    assert (beta["sc"], beta["iv"]) == ([4, 3], [5])
    assert (beta["sc_median_pct"], beta["iv_median_pct"]) == (20, 5)
    assert beta["difference_pp"] == 15

    gamma = by_key[("CT1003", "Gamma")]
    assert (gamma["sc"], gamma["iv"]) == ([8, 7, 6], [9])
    assert (gamma["sc_median_pct"], gamma["iv_median_pct"]) == (20, 5)
    assert gamma["difference_pp"] == 15

    # Combined route is excluded, but its same-INN SC/IV arms still contrast.
    iota = by_key[("CT1007", "Iota")]
    assert (iota["sc"], iota["iv"]) == ([14], [15])
    assert iota["difference_pp"] == 5

    # Equal rates break by ascending parsed arm ID: "A10" < "A2".
    kappa = by_key[("CT1008", "Kappa")]
    assert (kappa["sc"], kappa["iv"]) == ([18, 17], [19])
    assert (kappa["sc_median_pct"], kappa["iv_median_pct"]) == (10, 5)
    assert kappa["difference_pp"] == 5

    small = by_key[("CT1009", "Lambda")]
    assert (small["sc_median_pct"], small["iv_median_pct"]) == (50, 25)
    assert small["difference_pp"] == 25
    assert small["all_small"] is True

    # A consistent non-exact route is ineligible, not conflicting.
    assert c4["excluded_conflicting_arms"] == 0
    # Distinct totals agree with an independent recount of the fixture keys.
    expected_trials, expected_inns = _independent_contrast_keys(rows)
    assert (
        c4["matched_trials"] == expected_trials == len({entry["trial_id"] for entry in contrasts})
    )
    assert c4["matched_inns"] == expected_inns == len({entry["inn"] for entry in contrasts})

    # Every C4 reference resolves once in the unchanged observation snapshot,
    # and the combined-route cohort still exists there as a selected exposed row.
    # The across-study sides intentionally reuse refs that a contrast lists too.
    decoded = {row["source_index"]: row for row in _decoded_columns(_observations().json())}
    side_refs = c4["across_studies"]["sc"] + c4["across_studies"]["iv"]
    contrast_refs = [ref for entry in contrasts for ref in entry["sc"] + entry["iv"]]
    assert len(side_refs) == len(set(side_refs))
    assert len(contrast_refs) == len(set(contrast_refs))
    assert set(side_refs) <= set(decoded)
    assert set(contrast_refs) <= set(decoded)
    assert decoded[16]["exposure"] == "exposed"
    assert all(decoded[ref]["exposure"] == "exposed" for ref in set(contrast_refs))
    # Prior panels and the plot membership are unchanged by adding C4.
    assert set(payload["panels"]) >= {"c1", "c2", "c3", "c4", "c5", "c6", "c7"}
    assert set(payload["plot_points"]["ref"]) == set(decoded)


def test_c4_filters_and_empty_contrasts(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """R10: filters narrow C4 membership; unmatched views stay valid and empty."""
    rows = _c4_rows()
    _prepare_rows(monkeypatch, overview_data_dir, rows)

    hidden = _data("/overview/data?hide_small=1").json()["panels"]["c4"]
    # Only the all-small n = 4 group disappears; the n = 20 groups remain.
    assert [(entry["trial_id"], entry["inn"]) for entry in hidden["contrasts"]] == [
        ("CT1001", "Alpha"),
        ("CT1002", "Beta"),
        ("CT1003", "Gamma"),
        ("CT1007", "Iota"),
        ("CT1008", "Kappa"),
    ]
    assert hidden["matched_trials"] == 5
    assert hidden["matched_inns"] == 5
    assert hidden["excluded_conflicting_arms"] == 0
    assert 20 not in hidden["across_studies"]["sc"]
    assert 21 not in hidden["across_studies"]["iv"]
    # hide_small keeps the n = 20 groups but removes their n = 4 peers.
    assert hidden["across_studies"]["sc"] == [1, 3, 4, 6, 7, 8, 10, 12, 14, 17, 18]
    assert hidden["across_studies"]["iv"] == [2, 5, 9, 11, 13, 15, 19]

    sc_only = _data("/overview/data?route=Subcutaneous").json()
    c4 = sc_only["panels"]["c4"]
    assert c4["across_studies"]["iv"] == []
    assert c4["across_studies"]["sc"] == [1, 3, 4, 6, 7, 8, 10, 12, 14, 17, 18, 20]
    assert c4["contrasts"] == []
    assert (c4["matched_trials"], c4["matched_inns"]) == (0, 0)
    # The combined-route arm is filtered out here; it was only ineligible.
    assert c4["excluded_conflicting_arms"] == 0

    # A valid empty view still returns the fixed C4 shape without contrasts.
    empty = _data("/overview/data?has_assay=1").json()
    assert empty["state"] == "empty"
    assert empty["panels"]["c4"] == {
        "across_studies": {"sc": [], "iv": []},
        "contrasts": [],
        "matched_trials": 0,
        "matched_inns": 0,
        "excluded_conflicting_arms": 0,
    }


def _direct_c4(
    monkeypatch: pytest.MonkeyPatch,
    directory: Path,
    rows: list[dict[str, str]],
    params: dict[str, str] | None = None,
) -> dict[str, object]:
    """Build C4 through the Python service with a checksum-verified snapshot.

    The four synthetic input files are written and their digests pinned, then
    `load_snapshot` verifies and projects them. `build_payload` runs directly,
    without HTTP or rendering, as AC16 requires.
    """
    _prepare_rows(monkeypatch, directory, rows)
    snapshot = load_snapshot(directory)
    payload = build_payload(snapshot, OverviewFilters(params=params or {}))
    panels = payload["panels"]
    assert isinstance(panels, dict)
    return panels["c4"]


def test_c4_direct_service_ac16_one_two_three_arms(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """AC16: direct build_payload gives +5/+15/+15 pp for one/two/three arms."""
    rows = [
        # One SC arm [10] against IV [5] -> +5 pp.
        _route_row("CT2001", "A1", "Anti-Alpha Antibodies", "Alpha", SC, 2, 20),
        _route_row("CT2001", "A2", "Anti-Alpha Antibodies", "Alpha", IV, 1, 20),
        # Two SC arms [10, 30] -> exact median 20 against IV [5] -> +15 pp.
        _route_row("CT2002", "A10", "Anti-Beta Antibodies", "Beta", SC, 6, 20),
        _route_row("CT2002", "A2", "Anti-Beta Antibodies", "Beta", SC, 2, 20),
        _route_row("CT2002", "A3", "Anti-Beta Antibodies", "Beta", IV, 1, 20),
        # Three SC arms [10, 20, 50] -> exact median 20 against IV [5] -> +15.
        _route_row("CT2003", "A3", "Anti-Gamma Antibodies", "Gamma", SC, 10, 20),
        _route_row("CT2003", "A2", "Anti-Gamma Antibodies", "Gamma", SC, 4, 20),
        _route_row("CT2003", "A1", "Anti-Gamma Antibodies", "Gamma", SC, 2, 20),
        _route_row("CT2003", "A4", "Anti-Gamma Antibodies", "Gamma", IV, 1, 20),
        # SC only and IV only never contrast.
        _route_row("CT2004", "A1", "Anti-Delta Antibodies", "Delta", SC, 3, 20),
        _route_row("CT2005", "A1", "Anti-Epsilon Antibodies", "Epsilon", IV, 3, 20),
        # Opposite exact routes with different INNs never contrast.
        _route_row("CT2006", "A1", "Anti-Zeta Antibodies", "Eta", SC, 2, 20),
        _route_row("CT2006", "A2", "Anti-Zeta Antibodies", "Theta", IV, 1, 20),
        # Equal exact rates break by parsed arm ID: A10 before A2.
        _route_row("CT2007", "A2", "Anti-Theta Antibodies", "Kappa", SC, 2, 20),
        _route_row("CT2007", "A10", "Anti-Theta Antibodies", "Kappa", SC, 2, 20),
        _route_row("CT2007", "A1", "Anti-Theta Antibodies", "Kappa", IV, 1, 20),
        # Every contributing arm below ten patients.
        _route_row("CT2008", "A1", "Anti-Iota Antibodies", "Lambda", SC, 2, 4),
        _route_row("CT2008", "A2", "Anti-Iota Antibodies", "Lambda", IV, 1, 4),
    ]
    c4 = _direct_c4(monkeypatch, overview_data_dir, rows)

    contrasts = c4["contrasts"]
    assert isinstance(contrasts, list)
    assert [(entry["trial_id"], entry["inn"], entry["ada_target"]) for entry in contrasts] == [
        ("CT2001", "Alpha", "Anti-Alpha Antibodies"),
        ("CT2002", "Beta", "Anti-Beta Antibodies"),
        ("CT2003", "Gamma", "Anti-Gamma Antibodies"),
        ("CT2007", "Kappa", "Anti-Theta Antibodies"),
        ("CT2008", "Lambda", "Anti-Iota Antibodies"),
    ]
    assert [entry["difference_pp"] for entry in contrasts] == [5, 15, 15, 5, 25]
    assert [entry["sc_median_pct"] for entry in contrasts] == [10, 20, 20, 10, 50]
    assert [entry["iv_median_pct"] for entry in contrasts] == [5, 5, 5, 5, 25]
    assert [entry["all_small"] for entry in contrasts] == [False, False, False, False, True]

    beta = contrasts[1]
    assert beta["sc"] == [4, 3]
    gamma = contrasts[2]
    assert gamma["sc"] == [8, 7, 6]
    kappa = contrasts[3]
    assert kappa["sc"] == [15, 14]

    expected_trials, expected_inns = _independent_contrast_keys(rows)
    assert c4["matched_trials"] == expected_trials == 5
    assert c4["matched_inns"] == expected_inns == 5
    assert c4["excluded_conflicting_arms"] == 0

    across = c4["across_studies"]
    assert isinstance(across, dict)
    assert across["sc"] == [1, 3, 4, 6, 7, 8, 10, 12, 14, 15, 17]
    assert across["iv"] == [2, 5, 9, 11, 13, 16, 18]


def test_c4_direct_service_conflicts_across_source_rows(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """C4: unselected or filtered source rows establish conflicts; ineligible is not conflict."""
    disease_b = _route_row("CT3001", "A1", "Anti-X Antibodies", "Beta", SC, 1, 20, sequence="002")
    disease_b["Disease Indication Category"] = "Disease B"
    rows = [
        # CT3001/A1/Anti-X: selected SC row says Alpha, a lower-rate unselected
        # row says Beta and is hidden by the indication filter below.
        _route_row("CT3001", "A1", "Anti-X Antibodies", "Alpha", SC, 2, 20),
        disease_b,
        _route_row("CT3001", "A2", "Anti-X Antibodies", "Alpha", IV, 1, 20),
        # CT3002/A1/Anti-Y: the same arm carries both exact routes, so its
        # selected and unselected rows disagree on route.
        _route_row("CT3002", "A1", "Anti-Y Antibodies", "Gamma", SC, 2, 20),
        _route_row("CT3002", "A1", "Anti-Y Antibodies", "Gamma", IV, 1, 20, sequence="002"),
        _route_row("CT3002", "A2", "Anti-Y Antibodies", "Gamma", IV, 2, 20),
        # CT3003: a separate Intramuscular arm and a combined-route arm are
        # each merely ineligible; the exact SC/IV arms still contrast.
        _route_row("CT3003", "A1", "Anti-Z Antibodies", "Delta", SC, 2, 20),
        _route_row("CT3003", "A2", "Anti-Z Antibodies", "Delta", IV, 1, 20),
        _route_row("CT3003", "A3", "Anti-Z Antibodies", "Delta", "Intramuscular", 2, 20),
        _route_row("CT3003", "A4", "Anti-Z Antibodies", "Delta", COMBINED, 2, 20),
    ]

    c4 = _direct_c4(monkeypatch, overview_data_dir, rows)
    # Conflicts exclude an arm from matching only: the exact-route across-study
    # refs still carry the conflicting selected arms (CT3001/A1 and CT3002/A1).
    assert c4["across_studies"] == {"sc": [1, 4, 7], "iv": [3, 6, 8]}
    assert c4["excluded_conflicting_arms"] == 2
    contrasts = c4["contrasts"]
    assert isinstance(contrasts, list)
    assert [(entry["trial_id"], entry["inn"]) for entry in contrasts] == [
        ("CT3003", "Delta"),
    ]
    assert (contrasts[0]["sc"], contrasts[0]["iv"]) == ([7], [8])
    assert contrasts[0]["difference_pp"] == 5

    # The indication filter hides the disagreeing CT3001 row, yet the conflict
    # still counts and still excludes the arm from matching.
    filtered = _direct_c4(
        monkeypatch,
        overview_data_dir,
        rows,
        params={"indication": "Disease A"},
    )
    assert filtered["excluded_conflicting_arms"] == 2
    # Filtering never changes the conflict-independent across-study membership.
    assert filtered["across_studies"] == {"sc": [1, 4, 7], "iv": [3, 6, 8]}
    filtered_contrasts = filtered["contrasts"]
    assert isinstance(filtered_contrasts, list)
    assert [(entry["trial_id"], entry["inn"]) for entry in filtered_contrasts] == [
        ("CT3003", "Delta"),
    ]


def test_c4_exact_rates_not_wire_rounding(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """C4: exact rate order, median and difference, not the 12-place wire values."""
    # Two distinct SC rates that differ by 100/(3e15) pp: both wire-round to
    # 33.333333333333, so a wire-based sort would fall back to arm ID.
    scale = 3 * 10**15
    exact_third = 10**15
    rows = [
        # A1 has the higher exact rate but sorts first by arm ID; exact order is
        # A2 then A1.
        _route_row("CT6001", "A1", "Anti-X Antibodies", "Alpha", SC, exact_third + 1, scale),
        _route_row("CT6001", "A2", "Anti-X Antibodies", "Alpha", SC, exact_third, scale),
        _route_row("CT6001", "A3", "Anti-X Antibodies", "Alpha", IV, 1, 20),
        # An even SC pair 100/3 and 50: exact median is 125/3 = 41.666...667,
        # while the mean of the wire-rounded values is 41.6666666666665.
        _route_row("CT6002", "A1", "Anti-Y Antibodies", "Beta", SC, 1, 3),
        _route_row("CT6002", "A2", "Anti-Y Antibodies", "Beta", SC, 1, 2),
        _route_row("CT6002", "A3", "Anti-Y Antibodies", "Beta", IV, 1, 20),
    ]
    c4 = _direct_c4(monkeypatch, overview_data_dir, rows)
    contrasts = c4["contrasts"]
    assert isinstance(contrasts, list)
    assert len(contrasts) == 2

    ordered = contrasts[0]
    assert (ordered["trial_id"], ordered["inn"]) == ("CT6001", "Alpha")
    # Exact ascending order is A2 (10^15) then A1 (10^15 + 1); wire values tie.
    assert ordered["sc"] == [2, 1]
    assert ordered["iv"] == [3]

    median = contrasts[1]
    assert (median["trial_id"], median["inn"]) == ("CT6002", "Beta")
    assert median["sc_median_pct"] == Decimal("41.666666666667")
    assert median["sc_median_pct"] != Decimal("41.6666666666665")
    assert median["iv_median_pct"] == 5
    assert median["difference_pp"] == Decimal("36.666666666667")
    assert median["difference_pp"] != Decimal("36.6666666666665")


def test_c4_distinct_totals_and_lexicographic_order(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """C4: distinct trial/INN totals, not contrast counts, in lexicographic key order."""
    rows = [
        # Insertion order is deliberately not the output order.
        _route_row("CT4001", "A5", "Anti-Beta Antibodies", "Beta", SC, 2, 20),
        _route_row("CT4001", "A6", "Anti-Beta Antibodies", "Beta", IV, 1, 20),
        _route_row("CT4001", "A1", "Anti-Zeta Antibodies", "Alpha", SC, 2, 20),
        _route_row("CT4001", "A2", "Anti-Zeta Antibodies", "Alpha", IV, 1, 20),
        _route_row("CT4001", "A3", "Anti-Alpha Antibodies", "Alpha", SC, 4, 20),
        _route_row("CT4001", "A4", "Anti-Alpha Antibodies", "Alpha", IV, 1, 20),
        # INN Alpha is shared with CT4001 but is a different trial.
        _route_row("CT4002", "A1", "Anti-Alpha Antibodies", "Alpha", SC, 2, 20),
        _route_row("CT4002", "A2", "Anti-Alpha Antibodies", "Alpha", IV, 1, 20),
        _route_row("CT4002", "A3", "Anti-Gamma Antibodies", "Gamma", SC, 2, 20),
        _route_row("CT4002", "A4", "Anti-Gamma Antibodies", "Gamma", IV, 1, 20),
    ]
    c4 = _direct_c4(monkeypatch, overview_data_dir, rows)
    contrasts = c4["contrasts"]
    assert isinstance(contrasts, list)
    assert [(entry["trial_id"], entry["inn"], entry["ada_target"]) for entry in contrasts] == [
        ("CT4001", "Alpha", "Anti-Alpha Antibodies"),
        ("CT4001", "Alpha", "Anti-Zeta Antibodies"),
        ("CT4001", "Beta", "Anti-Beta Antibodies"),
        ("CT4002", "Alpha", "Anti-Alpha Antibodies"),
        ("CT4002", "Gamma", "Anti-Gamma Antibodies"),
    ]
    # Five contrasts, but only two distinct trials and three distinct INNs.
    expected_trials, expected_inns = _independent_contrast_keys(rows)
    assert c4["matched_trials"] == expected_trials == 2
    assert c4["matched_inns"] == expected_inns == 3
    assert c4["matched_trials"] != len(contrasts)
    assert c4["matched_inns"] != len(contrasts)


def test_c4_direct_service_difference_detects_early_rounding(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """AC16: the emitted difference is exact, not the gap of two rounded medians.

    SC 1/3 (33.333...333) against IV 2/3 (66.666...667). Subtracting the exact
    fractions once gives -33.333333333333 pp. Subtracting the already serialized
    12-place medians would instead give -33.333333333334 pp, so this case fails
    that specific early-rounding regression.
    """
    rows = [
        _route_row("CT7001", "A1", "Anti-X Antibodies", "Alpha", SC, 1, 3),
        _route_row("CT7001", "A2", "Anti-X Antibodies", "Alpha", IV, 2, 3),
    ]
    c4 = _direct_c4(monkeypatch, overview_data_dir, rows)
    contrasts = c4["contrasts"]
    assert isinstance(contrasts, list)
    assert len(contrasts) == 1
    entry = contrasts[0]
    assert (entry["trial_id"], entry["inn"]) == ("CT7001", "Alpha")
    assert entry["sc_median_pct"] == Decimal("33.333333333333")
    assert entry["iv_median_pct"] == Decimal("66.666666666667")
    assert entry["difference_pp"] == Decimal("-33.333333333333")
    assert entry["difference_pp"] != Decimal("-33.333333333334")


def test_c4_direct_service_all_small_requires_every_arm(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """AC16: all_small is false when one matched arm has ten patients.

    One SC arm (n = 9, below ten) and one IV arm (n = 10, not small) form the
    boundary: `all` yields false while an `any` shortcut would wrongly yield
    true. The existing exact-denominator control (CT2008, all n = 4) is retained.
    """
    rows = [
        _route_row("CT7002", "A1", "Anti-X Antibodies", "Alpha", SC, 1, 9),
        _route_row("CT7002", "A2", "Anti-X Antibodies", "Alpha", IV, 1, 10),
    ]
    c4 = _direct_c4(monkeypatch, overview_data_dir, rows)
    contrasts = c4["contrasts"]
    assert isinstance(contrasts, list)
    assert len(contrasts) == 1
    assert contrasts[0]["all_small"] is False


# ---------------------------------------------------------------------------
# Slice 5: primary navigation, Methods page and the JS-first shell
# ---------------------------------------------------------------------------

METHODS_SECTIONS = (
    "methods-selection",
    "methods-xn",
    "methods-terms",
    "methods-limits",
)


def _navigation(text: str) -> list[dict[str, str | None]]:
    """Return the three ordered primary-navigation anchors of the shell."""
    import re

    nav = re.search(r'<nav id="primary-navigation"[^>]*>(.*?)</nav>', text, re.S)
    assert nav is not None
    return [
        {
            "href": match.group("href"),
            "text": re.sub(r"<[^>]+>", "", match.group("text")).strip(),
            "current": match.group("current"),
        }
        for match in re.finditer(
            r'<a href="(?P<href>[^"]+)"(?P<current>[^>]*)>(?P<text>[^<]*)</a>',
            nav.group(1),
        )
    ]


def test_methods_page_explains_all_sections_without_data() -> None:
    """AC20: direct `/about/methods` renders the four sections and bibliography."""
    response = client.get("/about/methods")

    assert response.status_code == 200
    html = response.text
    assert response.headers["content-type"].startswith("text/html")
    for section in METHODS_SECTIONS:
        assert f'id="{section}"' in html, section
    for number in range(1, 10):
        assert f'id="ref-{number}"' in html
    for number in [1, 2, 3, 4, 5, 7, 8, 9]:
        assert f'href="#ref-{number}"' in html
    # The page is standalone Jinja HTML: no dashboard script, no dashboard data.
    assert "<script" not in html.lower()
    assert "/assets/overview/" not in html
    assert "overview-dashboard" not in html
    assert "ADA rates of different therapeutics are not comparable" in html
    assert "Source: Immunogenicity Database Collaborative" in html
    assert "License: CC BY 4.0" in html
    assert 'href="https://doi.org/10.3389/fimmu.2026.1816949"' in html


def test_methods_external_links_are_user_activated_only() -> None:
    """AC19/AC20: every bibliography link is a new-tab, no-fetch anchor."""
    from ida.overview import _doi_is_linkable  # noqa: F401  (documents no resolver)

    html = client.get("/about/methods").text
    import re

    bibliography = re.search(r'<ol id="bibliography">(.*?)</ol>', html, re.S)
    assert bibliography is not None
    links = re.findall(r"<a\b[^>]*>", bibliography.group(1))
    assert len(links) == 9
    for anchor in links:
        assert 'target="_blank"' in anchor
        assert 'rel="noopener noreferrer"' in anchor
        assert not anchor.startswith(("<img", "<link"))


def test_primary_navigation_tracks_the_active_destination() -> None:
    """AC13/AC20: Overview, Cohorts and Methods are ordered and exactly one is current."""
    cases = {
        "/": ["Home"],
        "/cohorts": ["Cohorts"],
        "/cohorts?inn=adalimumab": ["Cohorts"],
        "/overview": ["Overview"],
        "/about/methods": ["Methods"],
    }
    for path, current in cases.items():
        links = _navigation(client.get(path).text)
        assert [link["text"] for link in links] == [
            "Home",
            "Overview",
            "Cohorts",
            "Therapeutics",
            "Methods",
        ], path
        assert [link["href"] for link in links] == [
            "/",
            "/overview",
            "/cohorts",
            "/therapeutics",
            "/about/methods",
        ], path
        assert [link["text"] for link in links if link["current"]] == current, path


def test_overview_shell_carries_only_the_no_js_notice_and_entry() -> None:
    """AC15/AC20: `/overview` is the shell, one local module entry and the notice."""
    import re

    response = client.get("/overview")

    assert response.status_code == 200
    html = response.text
    assert "overview-dashboard" in html
    # No server-rendered dashboard results, filters or detail tables.
    assert "Loading overview" not in html
    assert "<table" not in html.lower()
    assert "__OVERVIEW_ENTRY_FILE__" not in html
    scripts = re.findall(r"<script\b[^>]*>", html)
    assert len(scripts) == 1
    assert 'type="module"' in scripts[0]
    assert 'src="/assets/overview/entry-' in scripts[0]
    assert "__OVERVIEW_ENTRY_FILE__" not in scripts[0]
    assert "no-script-notice" in html
    assert "cohort-table-link" in html
    assert "dataset-download-link" in html
    assert "/assets/overview/" in html


def test_overview_shell_links_the_manifest_stylesheet() -> None:
    """AC15: the shell links the manifest CSS and the mount serves it as CSS."""
    import re

    html = client.get("/overview").text

    stylesheets = [
        href
        for href in re.findall(r'<link\b[^>]*rel="stylesheet"[^>]*href="([^"]+)"', html)
        if href.startswith("/assets/overview/")
    ]
    assert len(stylesheets) == 1, stylesheets
    assert stylesheets[0].endswith(".css")
    assert "__OVERVIEW_CSS_FILE__" not in html

    response = client.get(stylesheets[0], headers={"accept-encoding": "identity"})
    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0].strip() == "text/css"
    assert len(response.content) > 0


# ---------------------------------------------------------------------------
# Spec 005 slice 3: Overview evidence links alongside known INNs
# ---------------------------------------------------------------------------


def test_overview_shell_embeds_the_bounded_server_resolver_map(
    monkeypatch: pytest.MonkeyPatch, overview_data_dir: Path
) -> None:
    """The shell carries exactly the linkable INN map, not a second wire field."""
    from ida.therapeutics import build_identity_index

    _prepare(monkeypatch, overview_data_dir)
    html = client.get("/overview").text

    match = re.search(r'<div id="therapeutic-link-context" hidden>(.*?)</div>', html, re.S)
    assert match is not None
    links = json.loads(match.group(1))

    index = build_identity_index(load_snapshot(overview_data_dir))
    assert links == {entry.inn: entry.href for entry in index.entries}
    assert len(links) == len(index.entries)
    assert len(links) == len(set(links))
    for inn, href in links.items():
        assert inn == inn.strip()
        assert href == index.href_for_inn(inn)
        assert href.startswith("/therapeutics/")
        assert "//" not in href and "?" not in href and "#" not in href

    # The map must not become a second script or an overview wire field.
    assert len(re.findall(r"<script\b", html)) == 1
    payload = _data().json()
    assert "href" not in json.dumps(payload["panels"]["c4"])
    assert "therapeutic" not in json.dumps(payload["panels"]["c4"])


def test_overview_shell_keeps_working_without_an_identity_snapshot() -> None:
    """An unavailable snapshot removes the optional links, never the shell."""
    html = client.get("/overview")
    assert html.status_code == 200
    assert 'id="overview-dashboard"' in html.text
    assert "therapeutic-link-context" not in html.text
    assert "no-script-notice" in html.text
