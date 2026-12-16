"""Browser evidence for the Spec 005 release-measurement observer.

The release tool measures the Therapeutic Evidence page with its own read-only
observer.  This module is the positive evidence that the observer accepts the
genuine, unmodified application: it launches the pinned Chromium against the
real FastAPI app, lets the shipped enhancement bundle complete its detail
``/data`` request and requires the enhanced first meaningful view to be ready.

The dataset, the manifest pinning and the snapshot cache are dedicated to this
module, so the shared ``tests/frontend`` fixtures and the offline gate keep
their behavior.  Nothing substitutes an application response and nothing is
skipped: the pinned browser job runs exactly this module with
``tests/frontend/ -m browser``.
"""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import io
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

import ida.api_v2 as api_v2
from ida import data_v2
from ida.data_v2 import CLINICAL_FIELDS, THERAPEUTIC_FIELDS
from ida.idc_manifest import V2_RUNTIME_FILES

pytestmark = pytest.mark.browser

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "measure_release.py"


def _load_measure() -> Any:
    """Load the standalone release tool by path, reusing a loaded module."""
    loaded = sys.modules.get("measure_release")
    if loaded is not None:
        return loaded
    spec = importlib.util.spec_from_file_location("measure_release", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["measure_release"] = module
    spec.loader.exec_module(module)
    return module


measure = _load_measure()

CONTROLLED_FIELDS = ["Table", "Column Header", "Allowed Value", "Value Order"]
VARIABLES_FIELDS = ["Table", "Column Header", "Explanation"]


def _clinical(**overrides: str) -> dict[str, str]:
    """One clinical source row with only the input cells this module needs."""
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


def _spec005_row(
    index: int,
    inn: str,
    *,
    trial: str,
    indication: str,
    route: str,
    n: int = 100,
    x: int = 10,
    exposure: str = "Therapeutic Exposed",
    target: str = "Anti-Zeta Antibodies",
) -> dict[str, str]:
    """One controlled clinical row for the real application snapshot."""
    return _clinical(
        **{
            "Trial ID": trial,
            "IDC Row identifier": f"{trial}_A1_{index:03d}",
            "Molecule Assessed for ADA INN Name": inn,
            "Therapeutic Exposure Status": exposure,
            "Disease Indication Category": indication,
            "Therapeutic Route of Administration": route,
            "Immunogenicity testing": target,
            "Number of Patients analyzed for ADA": str(n),
            "Number of ADA+ patients": str(x),
            "Frequency of ADA+ patients": str(x),
        }
    )


def _spec005_rows() -> list[dict[str, str]]:
    """Zetamab has the largest initial projection and is genuinely filterable."""
    return [
        _spec005_row(
            1, "Zetamab", trial="CT9001", indication="Disease A", route="Intravenous", x=10
        ),
        _spec005_row(
            2, "Zetamab", trial="CT9002", indication="Disease A", route="Subcutaneous", x=20
        ),
        _spec005_row(
            3, "Zetamab", trial="CT9003", indication="Disease B", route="Intravenous", x=30
        ),
        _spec005_row(
            4, "Zetamab", trial="CT9004", indication="Disease B", route="Subcutaneous", x=40
        ),
        _spec005_row(5, "Alphamab", trial="CT9101", indication="Disease A", route="Intravenous"),
    ]


def _write_dataset(directory: Path) -> None:
    """Write the four pinned runtime inputs the real app verifies."""
    (directory / "clinical_trials.csv").write_bytes(_csv_bytes(CLINICAL_FIELDS, _spec005_rows()))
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


@pytest.fixture
def spec_005_origin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, live_server: str
) -> Iterator[str]:
    """Point the session loopback server at the controlled Spec 005 snapshot.

    `tests/conftest.py` points `IDA_DATA_DIR` at an empty directory per test.
    Re-point it at this module's dataset and pin the manifest digests at the
    boundary the real application verifies, so `/therapeutics` and its
    `/data` route answer from genuine responses.  The snapshot cache is emptied
    on teardown because the dataset lives in the per-test directory.
    """
    directory = tmp_path / "spec005-data"
    directory.mkdir(parents=True, exist_ok=True)
    _write_dataset(directory)
    monkeypatch.setenv("IDA_DATA_DIR", str(directory))
    digests = {
        name: hashlib.sha256((directory / name).read_bytes()).hexdigest()
        for name in V2_RUNTIME_FILES
    }
    monkeypatch.setattr(data_v2, "FILES", {**data_v2.FILES, **digests})
    api_v2.reset_v2_cache()
    try:
        yield live_server
    finally:
        api_v2.reset_v2_cache()


def test_spec_005_observer_accepts_the_real_enhanced_detail_page(
    spec_005_origin: str, browser: Any, playwright_session: Any
) -> None:
    """Positive evidence from the real unmodified app and the real observer.

    The genuine Chromium launches against the genuine FastAPI app, the genuine
    enhancement bundle completes its ``/data`` request, and the observer must
    reach the enhanced first meaningful view.  No response is substituted.
    """
    transport = measure.UrllibTransport(spec_005_origin)
    directory = measure.fetch_text(transport, "/therapeutics", encoding="identity", timeout=5.0)
    assert directory["ok"], directory
    selection = measure.select_largest_projection(transport, directory["text"], timeout=5.0)
    assert selection.path is not None, selection
    assert selection.facts is not None
    record = measure.fetch_json(
        transport, measure.spec_005_detail_path(selection.path), encoding="identity", timeout=5.0
    )
    errors, facts = measure.spec_005_detail_errors(
        record["payload"], path=selection.path, expected_query={}
    )
    assert errors == [] and facts is not None
    expected = measure.expected_therapeutic_first_view(facts)

    sample = measure.measure_spec_005_browser_sample(
        browser, playwright_session, spec_005_origin, selection.path, expected, "desktop-chromium"
    )
    assert sample["ok"], sample
    assert sample["failure"] is None
    assert sample["snapshot"]["enhancedReady"] is True
    assert sample["snapshot"]["enhancedStatus"].startswith("Enhanced charts are ready")
    assert sample["data_resources"]
    assert sample["first_view_ms"] is not None
