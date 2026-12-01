"""Tests for the shared pinned IDC manifest (spec 002, slice 1).

The manifest is the single trusted source for the pinned commit and the file
digests. The fetch script must import it instead of carrying its own copy, and
the v2 runtime must require exactly its four runtime inputs.
"""

from __future__ import annotations

import hashlib
import importlib.util
import re
from pathlib import Path
from types import ModuleType

import pytest

from ida import idc_manifest

REPO_ROOT = Path(__file__).resolve().parent.parent

#: The six files pinned by DATA.md, with the digests that were verified before
#: the manifest was extracted. The fetch behaviour must not change.
EXPECTED_DIGESTS = {
    "therapeutics.csv": "6641dc2fa89fa4cebe6453658351d7a3e222f26e292a826a19e4b87741ded5d7",
    "clinical_trials.csv": "5b6433c2378cf1e3787253eea4b24eed7eccb2aaf5e932d69516258ad87d4c3f",
    "aggregated_ada_values.csv": "ff8cf45392beffebad5d4b7670285ae6c72abee917a7e478d6d325b0f55a4390",
    "sequences.csv": "115d19b9a28707ed09f92942288cdc4d1f5b211b13cc54e55c947fb99f2d7c31",
    "variables_explained.csv": "4905933aa12fa1076b8c011d4306e421b3301ade0247579160dc9e225dcdf5a0",
    "controlled_language.csv": "e802bd047407f8c7ef48bf975781942faaf8c69288665f201c461925e553804e",
}


def _load_fetch_module() -> ModuleType:
    """Import `scripts/fetch_data.py` without running `main()`."""
    path = REPO_ROOT / "scripts" / "fetch_data.py"
    spec = importlib.util.spec_from_file_location("fetch_data", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_pinned_commit_and_dataset_version_match_data_documentation() -> None:
    """DATA.md and the manifest name the same dataset version and commit."""
    text = (REPO_ROOT / "DATA.md").read_text(encoding="utf-8")
    commit = re.search(r"Pinned commit: `([0-9a-f]{40})`", text)
    version = re.search(r"Dataset version: \*\*([0-9.]+)\*\*", text)

    assert commit is not None
    assert version is not None
    assert commit.group(1) == idc_manifest.PINNED_REF
    assert version.group(1) == idc_manifest.DATASET_VERSION


def test_manifest_pins_the_unchanged_source_and_digests() -> None:
    """The extracted manifest keeps every pinned file and digest unchanged."""
    assert idc_manifest.REPO == "Immunogenicity-Database-Collaborative/IDC-DB"
    assert idc_manifest.PINNED_REF == "f5a381206c37585b1fd2f120d9b188c86360534a"
    assert (
        idc_manifest.BASE_URL == "https://raw.githubusercontent.com/"
        "Immunogenicity-Database-Collaborative/IDC-DB/"
        "f5a381206c37585b1fd2f120d9b188c86360534a"
    )
    assert idc_manifest.FILES == EXPECTED_DIGESTS
    assert all(re.fullmatch(r"[0-9a-f]{64}", digest) for digest in idc_manifest.FILES.values())


def test_v2_runtime_requires_exactly_the_four_documented_inputs() -> None:
    """Only the four v2 inputs are required; reference and sequence files are not."""
    assert idc_manifest.V2_RUNTIME_FILES == (
        "clinical_trials.csv",
        "therapeutics.csv",
        "controlled_language.csv",
        "variables_explained.csv",
    )
    assert set(idc_manifest.V2_RUNTIME_FILES) <= set(idc_manifest.FILES)
    assert "aggregated_ada_values.csv" not in idc_manifest.V2_RUNTIME_FILES
    assert "sequences.csv" not in idc_manifest.V2_RUNTIME_FILES


def test_fetch_script_imports_the_shared_manifest() -> None:
    """The fetch script reuses the manifest objects instead of copying them."""
    module = _load_fetch_module()

    assert module.REPO == idc_manifest.REPO
    assert module.PINNED_REF == idc_manifest.PINNED_REF
    assert module.BASE_URL == idc_manifest.BASE_URL
    assert module.FILES is idc_manifest.FILES


def test_fetch_reuses_a_present_file_with_the_expected_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A matching local file is accepted without any network access."""
    module = _load_fetch_module()
    payload = b"pinned bytes"
    target = tmp_path / "therapeutics.csv"
    target.write_bytes(payload)

    def _unexpected_network(*args: object, **kwargs: object) -> None:
        raise AssertionError("network access is not allowed")

    monkeypatch.setattr(module.urllib.request, "urlopen", _unexpected_network)

    module.fetch("therapeutics.csv", hashlib.sha256(payload).hexdigest(), tmp_path)

    assert target.read_bytes() == payload


def test_fetch_writes_a_verified_download(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A downloaded file is written only after its digest matched."""
    module = _load_fetch_module()
    payload = b"downloaded bytes"
    remote = tmp_path / "remote" / "data"
    remote.mkdir(parents=True)
    (remote / "therapeutics.csv").write_bytes(payload)
    monkeypatch.setattr(module, "BASE_URL", (tmp_path / "remote").as_uri())
    target_dir = tmp_path / "target"
    target_dir.mkdir()

    module.fetch("therapeutics.csv", hashlib.sha256(payload).hexdigest(), target_dir)

    assert (target_dir / "therapeutics.csv").read_bytes() == payload


def test_fetch_aborts_without_writing_on_a_digest_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A changed remote file aborts the fetch and leaves no target file."""
    module = _load_fetch_module()
    remote = tmp_path / "remote" / "data"
    remote.mkdir(parents=True)
    (remote / "therapeutics.csv").write_bytes(b"changed bytes")
    monkeypatch.setattr(module, "BASE_URL", (tmp_path / "remote").as_uri())
    target_dir = tmp_path / "target"
    target_dir.mkdir()

    with pytest.raises(SystemExit):
        module.fetch("therapeutics.csv", hashlib.sha256(b"expected bytes").hexdigest(), target_dir)

    assert not (target_dir / "therapeutics.csv").exists()
