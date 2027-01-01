"""Phase 11 (G13): the test database must end with ``_test`` and never be DB_NAME.

Also covers G4 (``--log-file`` for init_db, verify_schema and check_connection) and the
G8 skip rule for tests that need the real source file.
"""

from __future__ import annotations

import logging
from pathlib import Path

import psycopg
import pytest

from src.analytics import run_report
from src.database import check_connection, init_db, verify_schema
from src.database.config import (
    DEFAULT_PREFIX,
    TEST_PREFIX,
    ConfigurationError,
    load_database_config,
    validate_test_database_name,
)
from src.etl import accept_quality_baseline, extract_stage, load_warehouse, reconcile_warehouse
from src.pipeline import run_pipeline
from tests.integration.real_file import SIMULATE_MISSING_ENV, real_file_skip_reason

PASSWORD = "S3cret-G13-Unit-Pw"


def _env(test_name: str, main_name: str = "sales_warehouse") -> dict[str, str]:
    return {
        "DB_HOST": "localhost", "DB_PORT": "5433", "DB_NAME": main_name, "DB_USER": "u", "DB_PASSWORD": PASSWORD,
        "TEST_DB_HOST": "localhost", "TEST_DB_PORT": "5433", "TEST_DB_NAME": test_name, "TEST_DB_USER": "u",
    }


# --- validate_test_database_name / load_database_config ----------------------------------------


@pytest.mark.parametrize("name", ["sales_warehouse_test", "sales_warehouse_restore_test", "a_test", "x1_test"])
def test_valid_test_database_names_are_accepted(name):
    assert validate_test_database_name(name, "TEST_DB_NAME", "sales_warehouse") == name
    assert load_database_config(prefix=TEST_PREFIX, environ=_env(name)).dbname == name


@pytest.mark.parametrize("name", ["sales_warehouse", "sales_warehouse_tst", "sales_warehouse_test2", "test",
                                  "sales_test_warehouse", "_test"])
def test_names_without_the_test_suffix_are_rejected(name):
    with pytest.raises(ConfigurationError, match="_test"):
        load_database_config(prefix=TEST_PREFIX, environ=_env(name))


@pytest.mark.parametrize(("test_name", "main_name"), [("sales_warehouse_test", "sales_warehouse_test"),
                                                      ("Sales_Warehouse_Test", "sales_warehouse_test")])
def test_test_database_equal_to_db_name_is_rejected(test_name, main_name):
    with pytest.raises(ConfigurationError, match="DB_NAME"):
        load_database_config(prefix=TEST_PREFIX, environ=_env(test_name, main_name))


@pytest.mark.parametrize("name", ["sales-warehouse_test", "drop table_test", "x;y_test", "1abc_test",
                                  'sales"_test', "a" * 60 + "_test"])
def test_invalid_identifiers_are_rejected(name):
    with pytest.raises(ConfigurationError):
        load_database_config(prefix=TEST_PREFIX, environ=_env(name))


def test_reserved_names_are_rejected_even_with_production_unknown():
    for name in ("postgres", "template0", "template1"):
        with pytest.raises(ConfigurationError):
            validate_test_database_name(name, "TEST_DB_NAME")


def test_main_database_configuration_is_unchanged():
    """DB_NAME itself is not required to end with _test (production keeps its name)."""
    assert load_database_config(prefix=DEFAULT_PREFIX, environ=_env("sales_warehouse_test")).dbname == "sales_warehouse"


def test_error_message_never_contains_the_password():
    with pytest.raises(ConfigurationError) as exc:
        load_database_config(prefix=TEST_PREFIX, environ=_env("sales_warehouse"))
    assert PASSWORD not in str(exc.value)


def test_process_environment_overrides_the_env_file(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("\n".join(f"{k}={v}" for k, v in _env("from_file_test").items()) + "\n", encoding="utf-8")
    for key in _env("x"):
        monkeypatch.delenv(key, raising=False)
    assert load_database_config(prefix=TEST_PREFIX, env_file=env_file).dbname == "from_file_test"
    monkeypatch.setenv("TEST_DB_NAME", "sales_warehouse")  # unsafe value from the environment wins → refused
    with pytest.raises(ConfigurationError, match="_test"):
        load_database_config(prefix=TEST_PREFIX, env_file=env_file)
    monkeypatch.setenv("TEST_DB_NAME", "from_env_test")
    assert load_database_config(prefix=TEST_PREFIX, env_file=env_file).dbname == "from_env_test"


# --- every --test command refuses before connecting ---------------------------------------------


COMMANDS = {
    "init_db": (init_db.main, []),
    "verify_schema": (verify_schema.main, []),
    "extract_stage": (extract_stage.main, []),
    "load_warehouse": (load_warehouse.main, []),
    "reconcile_warehouse": (reconcile_warehouse.main, []),
    "accept_quality_baseline": (accept_quality_baseline.main, ["--reason", "unit test"]),
    "run_report": (run_report.main, ["kpi/01_kpi_scorecard"]),
    "run_pipeline": (run_pipeline.main, []),
}


@pytest.mark.parametrize("command", sorted(COMMANDS))
@pytest.mark.parametrize(("test_name", "main_name"), [("sales_warehouse", "sales_warehouse"),
                                                      ("sales_warehouse_test", "sales_warehouse_test"),
                                                      ("bad-name_test", "sales_warehouse")])
def test_unsafe_test_database_fails_before_any_connection(command, test_name, main_name, tmp_path, monkeypatch):
    for key, value in _env(test_name, main_name).items():
        monkeypatch.setenv(key, value)
    attempts: list = []

    def refuse(*args, **kwargs):
        attempts.append(kwargs.get("dbname"))
        raise AssertionError("no connection may be opened")

    monkeypatch.setattr(psycopg, "connect", refuse)
    main, extra = COMMANDS[command]
    code = main(["--test", "--env-file", str(tmp_path / "absent.env"), "--log-file", str(tmp_path / "c.log"), *extra])
    assert code == 1
    assert attempts == []


# --- G4: --log-file for init_db, verify_schema and check_connection -----------------------------


@pytest.mark.parametrize("module", [init_db, verify_schema, check_connection])
def test_default_log_file_is_under_logs(module):
    # (the unit-test conftest redirects DEFAULT_LOG_FILE, so check the definition itself)
    name = module.__name__.rsplit(".", 1)[-1]
    definition = f'DEFAULT_LOG_FILE = PROJECT_ROOT / "logs" / "{name}.log"'
    assert definition in Path(module.__file__).read_text(encoding="utf-8")


@pytest.mark.parametrize("module", [init_db, verify_schema, check_connection])
def test_log_file_is_created_with_console_output_kept_and_password_masked(module, tmp_path, monkeypatch, capsys):
    for key, value in _env("sales_warehouse_test").items():
        monkeypatch.setenv(key, value)

    def unreachable(*args, **kwargs):
        raise psycopg.OperationalError(f'connection failed: password "{PASSWORD}" rejected')

    monkeypatch.setattr(psycopg, "connect", unreachable)
    log = tmp_path / "nested" / "cmd.log"
    code = module.main(["--env-file", str(tmp_path / "absent.env"), "--log-file", str(log)])
    for handler in logging.getLogger().handlers:
        handler.flush()
    assert code == 2
    text = log.read_text(encoding="utf-8")
    assert "localhost" in text and PASSWORD not in text
    assert PASSWORD not in capsys.readouterr().err


@pytest.mark.parametrize("module", [init_db, verify_schema, check_connection])
def test_configuration_errors_are_logged_to_the_file_too(module, tmp_path, monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "LOUD")
    log = tmp_path / "cmd.log"
    assert module.main(["--env-file", str(tmp_path / "absent.env"), "--log-file", str(log)]) == 1
    for handler in logging.getLogger().handlers:
        handler.flush()
    assert "LOG_LEVEL" in log.read_text(encoding="utf-8")


# --- G8: skip only when the real file is absent -------------------------------------------------


def test_real_file_tests_are_not_skipped_when_the_file_exists(tmp_path):
    present = tmp_path / "superstore_raw.csv"
    present.write_text("x", encoding="utf-8")  # wrong content: must NOT skip (the checksum test fails instead)
    assert real_file_skip_reason(present, {}) is None


def test_real_file_tests_are_skipped_when_the_file_is_absent(tmp_path):
    reason = real_file_skip_reason(tmp_path / "missing.csv", {})
    assert reason is not None and "missing.csv" in reason


def test_missing_file_can_be_simulated_for_the_guard_test(tmp_path):
    present = tmp_path / "superstore_raw.csv"
    present.write_text("x", encoding="utf-8")
    assert real_file_skip_reason(present, {SIMULATE_MISSING_ENV: "1"}) is not None
    assert real_file_skip_reason(present, {SIMULATE_MISSING_ENV: "0"}) is None


def test_every_known_real_file_test_carries_the_marker():
    root = Path(__file__).resolve().parents[1] / "integration"
    for name in ("test_incremental_loading.py", "test_load_warehouse.py", "test_performance_optimizations.py",
                 "test_reconcile_warehouse.py", "test_reports_real_file.py"):
        assert "needs_real_file" in (root / name).read_text(encoding="utf-8"), name
