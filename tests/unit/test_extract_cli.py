"""Unit tests for the extract_stage CLI, configuration and the test-only cleanup guards."""

from __future__ import annotations

import logging
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest

from src.database.config import ConfigurationError
from src.database.connection import DatabaseConnectionError
from src.etl import extract_stage
from src.etl.extract_stage import ExtractResult, load_max_reject_pct, main
from tests.csv_factory import HEADER, valid_rows, write_csv
from tests.integration.cleanup import UnsafeDatabaseError, assert_safe_test_database, cleanup_batches


@pytest.fixture
def log_args(tmp_path):
    env_file = tmp_path / "missing.env"
    return ["--env-file", str(env_file), "--log-file", str(tmp_path / "extract.log")]


# ---- dry run (no database) ----


def test_dry_run_passes_on_valid_file(tmp_path, log_args, monkeypatch):
    monkeypatch.setattr(extract_stage, "get_connection", lambda *a, **k: pytest.fail("no database in dry run"))
    path = write_csv(tmp_path / "ok.csv", valid_rows(4))
    assert main(["--dry-run", "--file", str(path), *log_args]) == 0
    assert "Dry run PASSED: 4 records" in (tmp_path / "extract.log").read_text(encoding="utf-8")


def test_dry_run_blocking_on_bad_header(tmp_path, log_args):
    path = write_csv(tmp_path / "bad.csv", valid_rows(1), header=HEADER[:-1])
    assert main(["--dry-run", "--file", str(path), *log_args]) == 3


def test_dry_run_blocking_on_missing_file(tmp_path, log_args):
    assert main(["--dry-run", "--file", str(tmp_path / "none.csv"), *log_args]) == 3


# ---- exit codes with the database layer stubbed ----


@pytest.fixture
def stub_config(monkeypatch):
    stub = SimpleNamespace(safe_target="stub", password="")
    monkeypatch.setattr(extract_stage, "load_database_config", lambda **k: stub)
    monkeypatch.setattr(extract_stage, "load_max_reject_pct", lambda env_file=None: Decimal(5))


@pytest.mark.parametrize(
    ("result", "code"),
    [
        (ExtractResult("SUCCESS", batch_id=1), 0),
        (ExtractResult("SKIPPED", batch_id=2, skipped_because_of=1), 0),
        (ExtractResult("LOCKED", message="busy"), 5),
        (ExtractResult("FAILED", batch_id=3, failure_kind="BLOCKING"), 3),
        (ExtractResult("FAILED", batch_id=4, failure_kind="UNEXPECTED"), 4),
    ],
)
def test_exit_codes(tmp_path, log_args, monkeypatch, stub_config, result, code):
    monkeypatch.setattr(extract_stage, "run_extract", lambda *a, **k: result)
    assert main(["--file", str(tmp_path / "x.csv"), *log_args]) == code


def test_connection_error_exit_2(tmp_path, log_args, monkeypatch, stub_config):
    def refuse(*args, **kwargs):
        raise DatabaseConnectionError("cannot connect")

    monkeypatch.setattr(extract_stage, "run_extract", refuse)
    assert main(["--file", str(tmp_path / "x.csv"), *log_args]) == 2


@pytest.mark.parametrize(
    "error",
    [
        psycopg.errors.UndefinedTable('relation "audit.batch_log" does not exist'),
        RuntimeError("unexpected failure"),
    ],
    ids=["missing-audit-tables", "runtime-error"],
)
def test_unexpected_errors_exit_4(tmp_path, log_args, monkeypatch, stub_config, error):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(extract_stage, "run_extract", fail)
    assert main(["--file", str(tmp_path / "x.csv"), *log_args]) == 4
    log = (tmp_path / "extract.log").read_text(encoding="utf-8")
    assert f"Unexpected error: {type(error).__name__}:" in log
    assert "Traceback" not in log  # full traceback only at DEBUG level


def test_unexpected_error_message_hides_password(tmp_path, log_args, monkeypatch):
    secret = "Pw-Very-Secret-42"
    stub = SimpleNamespace(safe_target="stub", password=secret)
    monkeypatch.setattr(extract_stage, "load_database_config", lambda **k: stub)
    monkeypatch.setattr(extract_stage, "load_max_reject_pct", lambda env_file=None: Decimal(5))

    def fail(*args, **kwargs):
        raise RuntimeError(f"connection string contained password={secret}")

    monkeypatch.setattr(extract_stage, "run_extract", fail)
    assert main(["--file", str(tmp_path / "x.csv"), *log_args]) == 4
    log = (tmp_path / "extract.log").read_text(encoding="utf-8")
    assert secret not in log and "password=***" in log


def test_traceback_at_debug_hides_password(caplog):
    secret = "Pw-Very-Secret-42"
    try:
        raise RuntimeError(f"failed with {secret}")
    except RuntimeError as exc:
        error = exc
    with caplog.at_level(logging.DEBUG, logger="src.etl.extract_stage"):
        extract_stage._log_traceback(error, SimpleNamespace(password=secret))
    assert "Traceback" in caplog.text and "RuntimeError: failed with ***" in caplog.text
    assert secret not in caplog.text


def test_unlock_failure_does_not_mask_original_error(monkeypatch):
    class FakeConnection:
        closed = False

        def close(self):
            self.closed = True

    conn = FakeConnection()
    monkeypatch.setattr(extract_stage, "get_connection", lambda *a, **k: conn)
    monkeypatch.setattr(extract_stage.batch_log, "try_lock", lambda c, s: True)

    def original(c, s):
        raise RuntimeError("original error")

    def unlock_fails(c, s):
        raise OSError("connection lost while unlocking")

    monkeypatch.setattr(extract_stage.batch_log, "mark_abandoned", original)
    monkeypatch.setattr(extract_stage.batch_log, "unlock", unlock_fails)
    with pytest.raises(RuntimeError, match="original error"):
        extract_stage.run_extract(SimpleNamespace(password=""), Path("x.csv"))
    assert conn.closed


def test_configuration_error_exit_1(tmp_path, log_args, monkeypatch):
    def bad_config(**kwargs):
        raise ConfigurationError("DB_NAME is not set")

    monkeypatch.setattr(extract_stage, "load_database_config", bad_config)
    assert main(["--file", str(tmp_path / "x.csv"), *log_args]) == 1


def test_test_flag_uses_test_prefix(tmp_path, log_args, monkeypatch):
    seen = {}

    def capture(**kwargs):
        seen.update(kwargs)
        raise ConfigurationError("stop here")

    monkeypatch.setattr(extract_stage, "load_database_config", capture)
    main(["--test", "--file", str(tmp_path / "x.csv"), *log_args])
    assert seen["prefix"] == "TEST_DB_"


# ---- ETL_MAX_REJECT_PCT ----


@pytest.mark.parametrize(("raw", "value"), [(None, Decimal(5)), ("", Decimal(5)), ("0", Decimal(0)),
                                           ("2.5", Decimal("2.5")), ("100", Decimal(100))])
def test_max_reject_pct_values(raw, value):
    environ = {} if raw is None else {"ETL_MAX_REJECT_PCT": raw}
    assert load_max_reject_pct(environ=environ) == value


@pytest.mark.parametrize("raw", ["abc", "-1", "100.01", "NaN", "Infinity", "sNaN"])
def test_max_reject_pct_invalid(raw):
    with pytest.raises(ConfigurationError):
        load_max_reject_pct(environ={"ETL_MAX_REJECT_PCT": raw})


# ---- test-only cleanup guards ----


@pytest.mark.parametrize(
    ("configured", "main_db", "live"),
    [
        ("sales_warehouse", "sales_warehouse", None),
        ("sales_warehouse", None, None),
        ("test_sales", "sales_warehouse", None),
        ("sales_warehouse_TEST", "sales_warehouse", None),
        ("sales_warehouse_test", "sales_warehouse_test", None),
        ("sales_warehouse_test", "sales_warehouse", "sales_warehouse"),
        ("sales_warehouse_test", "sales_warehouse", "postgres"),
    ],
    ids=["main", "main-no-db-name", "prefix-only", "upper-case", "equals-DB_NAME", "live-main", "live-postgres"],
)
def test_cleanup_guard_refuses(configured, main_db, live):
    with pytest.raises(UnsafeDatabaseError):
        assert_safe_test_database(configured, main_db, live)


def test_cleanup_guard_accepts_test_database():
    assert_safe_test_database("sales_warehouse_test", "sales_warehouse", "sales_warehouse_test")


def test_cleanup_with_empty_list_runs_no_sql():
    class NoSql:
        def execute(self, *args, **kwargs):
            raise AssertionError("no SQL expected")

    assert cleanup_batches(NoSql(), [], configured_name="sales_warehouse_test", main_db_name="sales_warehouse") == {}


def test_cleanup_refuses_before_any_sql():
    class NoSql:
        def execute(self, *args, **kwargs):
            raise AssertionError("no SQL expected")

    with pytest.raises(UnsafeDatabaseError):
        cleanup_batches(NoSql(), [1, 2], configured_name="sales_warehouse", main_db_name="sales_warehouse")
