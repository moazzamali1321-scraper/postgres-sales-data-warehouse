"""Phase 11 (G8): real-file tests skip only when the file is absent; a changed file fails.

The skip itself is exercised in a nested pytest run with
``SALES_DWH_SIMULATE_MISSING_REAL_FILE=1``, so this test works whether or not the
real CSV is present on the machine.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from src.database.config import PROJECT_ROOT
from tests.integration.real_file import (
    CHECKSUM_FILE,
    MARKER,
    REAL_FILE,
    SIMULATE_MISSING_ENV,
    pinned_checksum,
    real_file_skip_reason,
    sha256_of,
)

pytestmark = pytest.mark.integration


@pytest.mark.needs_real_file  # Phase 11 (G8): skipped only when the real CSV is absent
def test_present_real_file_matches_the_pinned_checksum():
    """Runs whenever the file exists: a changed file FAILS here instead of being skipped."""
    assert CHECKSUM_FILE.is_file(), "the pinned SHA-256 sidecar is committed with the project"
    assert sha256_of(REAL_FILE) == pinned_checksum()


def test_checksum_mismatch_is_a_failure_not_a_skip(tmp_path):
    changed = tmp_path / "superstore_raw.csv"
    changed.write_bytes(b"Row ID,Order ID\r\n1,X\r\n")
    sidecar = tmp_path / "superstore_raw.csv.sha256"
    sidecar.write_text(f"{'0' * 64}  superstore_raw.csv\n", encoding="utf-8")
    assert real_file_skip_reason(changed, {}) is None  # present → the tests run ...
    assert sha256_of(changed) != pinned_checksum(sidecar)  # ... and the checksum comparison fails them


def _nested_pytest(tmp_path: Path, *targets: str) -> subprocess.CompletedProcess:
    env = {**os.environ, SIMULATE_MISSING_ENV: "1"}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider", f"--basetemp={tmp_path / 'inner'}",
         *targets],
        cwd=PROJECT_ROOT, env=env, capture_output=True, text=True, timeout=600, check=False,
    )


def test_absent_file_skips_only_marked_tests_and_synthetic_tests_still_run(tmp_path):
    marked = "tests/integration/test_reports_real_file.py"
    synthetic = "tests/integration/test_pipeline_end_to_end.py::test_without_record_nothing_is_recorded"
    result = _nested_pytest(tmp_path, marked, synthetic)
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    counts = dict((kind, int(n)) for n, kind in re.findall(r"(\d+) (passed|skipped|failed|error)", output))
    assert counts.get("passed") == 1, output
    assert counts.get("skipped", 0) >= 20 and "failed" not in counts and "error" not in counts, output
    assert SIMULATE_MISSING_ENV in output  # the skip reason names why
    assert MARKER == "needs_real_file"
