"""Unit tests for the Phase 11 (G9) read-only test-database health check."""

from __future__ import annotations

import hashlib
from pathlib import Path

import psycopg
import pytest

from src.database import check_test_database as hc


def test_real_file_status_absent_present_and_changed(tmp_path):
    path = tmp_path / "superstore_raw.csv"
    ok, text = hc.real_file_status(path)
    assert not ok and "SKIPPED" in text
    path.write_bytes(b"data")
    ok, text = hc.real_file_status(path)
    assert not ok and "missing" in text
    sidecar = tmp_path / "superstore_raw.csv.sha256"
    sidecar.write_text(f"{hashlib.sha256(b'data').hexdigest()}  superstore_raw.csv\n", encoding="utf-8")
    assert hc.real_file_status(path)[0]
    path.write_bytes(b"changed")
    ok, text = hc.real_file_status(path)
    assert not ok and "FAIL" in text


def test_verdicts_and_exit_codes():
    report = hc.HealthReport("t")
    assert (report.verdict, report.exit_code) == ("CLEAN", hc.EXIT_CLEAN)
    report.findings.append("leftover")
    assert (report.verdict, report.exit_code) == ("REVIEW", hc.EXIT_REVIEW)
    report.schema_problems.append("missing table")
    assert report.exit_code == hc.EXIT_SCHEMA


def test_the_check_only_reads():
    source = Path(hc.__file__).read_text(encoding="utf-8").upper()
    for verb in ("INSERT ", "UPDATE ", "DELETE ", "TRUNCATE", "DROP ", "VACUUM", "ALTER "):
        assert verb not in source.split('"""', 2)[2], verb
    assert "READ_ONLY = TRUE" in source


@pytest.mark.parametrize("name", ["sales_warehouse", "sales-warehouse_test"])
def test_unsafe_test_database_is_refused_before_connecting(name, tmp_path, monkeypatch):
    for key, value in {"DB_NAME": "sales_warehouse", "TEST_DB_HOST": "h", "TEST_DB_PORT": "5433",
                       "TEST_DB_NAME": name, "TEST_DB_USER": "u"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: pytest.fail("must not connect"))
    assert hc.main(["--env-file", str(tmp_path / "absent.env"), "--log-file", str(tmp_path / "h.log")]) == 1
