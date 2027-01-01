"""Phase 11 (G8): availability of the real Superstore file for the integration tests.

The raw CSV is intentionally not committed (no stated licence), so a fresh clone
or CI does not have it. Tests that need it carry the ``needs_real_file`` marker;
``tests/integration/conftest.py`` skips exactly those tests, with a clear
reason, when the file is absent.

Only ABSENCE skips. A file that is present but changed is not skipped: the
tests run and fail (extraction check F02 compares the SHA-256 with the pinned
``superstore_raw.csv.sha256`` sidecar, and ``test_real_file_guard`` checks it
directly), so a genuine problem is never hidden.

``SALES_DWH_SIMULATE_MISSING_REAL_FILE=1`` makes the guard behave as if the file
were absent. It exists only so the skip behaviour itself can be tested; it can
only ever skip tests, never make one pass.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from pathlib import Path

from src.etl.source_spec import DEFAULT_SOURCE_FILE

REAL_FILE: Path = DEFAULT_SOURCE_FILE
CHECKSUM_FILE: Path = REAL_FILE.with_name(REAL_FILE.name + ".sha256")
MARKER = "needs_real_file"
SIMULATE_MISSING_ENV = "SALES_DWH_SIMULATE_MISSING_REAL_FILE"


def real_file_skip_reason(path: Path = REAL_FILE, environ: Mapping[str, str] | None = None) -> str | None:
    """The reason to skip real-file tests, or ``None`` when the file is present (checksum NOT consulted)."""
    env = os.environ if environ is None else environ
    if env.get(SIMULATE_MISSING_ENV, "").strip() == "1":
        return f"real Superstore file treated as absent ({SIMULATE_MISSING_ENV}=1)"
    if not path.is_file():
        return (f"real Superstore file not present at {path.as_posix()} (not committed; see docs/source_data.md §6 "
                "to download it and verify its SHA-256)")
    return None


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def pinned_checksum(checksum_file: Path = CHECKSUM_FILE) -> str:
    """The SHA-256 recorded in the ``sha256sum``-format sidecar."""
    return checksum_file.read_text(encoding="utf-8").split()[0].lower()
