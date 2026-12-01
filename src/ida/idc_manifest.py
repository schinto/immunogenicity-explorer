"""Trusted manifest of the pinned public IDC dataset.

`scripts/fetch_data.py` and the v2 runtime both import this module. The expected
digests live here and are never derived from the files they verify.

Source and license (CC BY 4.0): see `DATA.md`.
"""

from __future__ import annotations

#: Dataset version documented in `DATA.md`.
DATASET_VERSION = "1.0.0"

REPO = "Immunogenicity-Database-Collaborative/IDC-DB"
PINNED_REF = "f5a381206c37585b1fd2f120d9b188c86360534a"
BASE_URL = f"https://raw.githubusercontent.com/{REPO}/{PINNED_REF}"

#: File name -> SHA-256 of the content in the pinned commit.
FILES: dict[str, str] = {
    "therapeutics.csv": "6641dc2fa89fa4cebe6453658351d7a3e222f26e292a826a19e4b87741ded5d7",
    "clinical_trials.csv": "5b6433c2378cf1e3787253eea4b24eed7eccb2aaf5e932d69516258ad87d4c3f",
    "aggregated_ada_values.csv": "ff8cf45392beffebad5d4b7670285ae6c72abee917a7e478d6d325b0f55a4390",
    "sequences.csv": "115d19b9a28707ed09f92942288cdc4d1f5b211b13cc54e55c947fb99f2d7c31",
    "variables_explained.csv": "4905933aa12fa1076b8c011d4306e421b3301ade0247579160dc9e225dcdf5a0",
    "controlled_language.csv": "e802bd047407f8c7ef48bf975781942faaf8c69288665f201c461925e553804e",
}

#: The four inputs the v2 runtime reads, verifies and parses, in read order.
V2_RUNTIME_FILES: tuple[str, ...] = (
    "clinical_trials.csv",
    "therapeutics.csv",
    "controlled_language.csv",
    "variables_explained.csv",
)
