"""Loads the public IDC dataset from a pinned commit into data/idc/.

Verifies every file via SHA-256. On a mismatch the script aborts with exit code 1,
so that a silently changed data basis is noticed.

Source and license (CC BY 4.0): see DATA.md
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

from ida import idc_manifest

REPO = idc_manifest.REPO
PINNED_REF = idc_manifest.PINNED_REF
BASE_URL = idc_manifest.BASE_URL

# File name -> SHA-256 of the content in the pinned commit
FILES = idc_manifest.FILES

TARGET_DIR = Path(__file__).resolve().parent.parent / "data" / "idc"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch(name: str, expected: str, target_dir: Path) -> None:
    target = target_dir / name
    if target.exists() and sha256(target.read_bytes()) == expected:
        print(f"ok (present)    {name}")
        return

    url = f"{BASE_URL}/data/{name}"
    with urllib.request.urlopen(url, timeout=120) as response:  # noqa: S310 - fixed HTTPS URL
        payload = response.read()

    actual = sha256(payload)
    if actual != expected:
        raise SystemExit(
            f"ERROR: checksum of {name} differs.\n  expected: {expected}\n  received: {actual}"
        )

    target.write_bytes(payload)
    print(f"ok (loaded)     {name}  {len(payload) / 1_000_000:.1f} MB")


def main() -> int:
    TARGET_DIR.mkdir(parents=True, exist_ok=True)
    for name, expected in FILES.items():
        fetch(name, expected, TARGET_DIR)
    print(f"\nDataset is in {TARGET_DIR}")
    print("License CC BY 4.0, citation requirement see DATA.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
