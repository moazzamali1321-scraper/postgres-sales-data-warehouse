"""Unit tests for the connectivity check script and setup SQL (no database needed)."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.database import check_connection as cc
from src.database.config import PROJECT_ROOT
from src.database.connection import DatabaseConnectionError

ENV_VARS = ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD", "LOG_LEVEL")


@pytest.fixture
def empty_env_file(tmp_path: Path, monkeypatch) -> Path:
    for var in ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    path = tmp_path / ".env"
    path.write_text("", encoding="utf-8")
    return path


@pytest.fixture
def complete_env_file(tmp_path: Path, monkeypatch) -> Path:
    for var in ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    path = tmp_path / ".env"
    path.write_text(
        "DB_HOST=localhost\nDB_PORT=5432\nDB_NAME=sales_warehouse\nDB_USER=u\n"
        "DB_PASSWORD=Hidden-Pw-123\n",
        encoding="utf-8",
    )
    return path


def test_result_success_flag():
    ok = cc.ConnectionCheckResult("PostgreSQL 16", 160016, "db", ["audit", "staging", "warehouse"], [])
    bad = cc.ConnectionCheckResult("PostgreSQL 16", 160016, "db", ["staging"], ["audit", "warehouse"])
    assert ok.success and not bad.success


def test_main_returns_config_error_code(empty_env_file, caplog):
    assert cc.main(["--env-file", str(empty_env_file)]) == cc.EXIT_CONFIG
    assert "Missing required database setting" in caplog.text


def test_main_returns_connect_error_code_without_leaking_password(
    complete_env_file, monkeypatch, caplog
):
    def _fail(config, required_schemas=cc.REQUIRED_SCHEMAS):
        raise DatabaseConnectionError("Could not connect to PostgreSQL at u@localhost:5432/sales_warehouse")

    monkeypatch.setattr(cc, "run_checks", _fail)
    assert cc.main(["--env-file", str(complete_env_file)]) == cc.EXIT_CONNECT
    assert "Hidden-Pw-123" not in caplog.text


def test_main_reports_missing_schemas(complete_env_file, monkeypatch, caplog):
    monkeypatch.setattr(
        cc,
        "run_checks",
        lambda config: cc.ConnectionCheckResult(
            "PostgreSQL 16.16", 160016, "sales_warehouse", ["staging"], ["warehouse", "audit"]
        ),
    )
    assert cc.main(["--env-file", str(complete_env_file)]) == cc.EXIT_SCHEMAS
    assert "Missing schema(s): warehouse, audit" in caplog.text


def test_main_success_and_eol_warning(complete_env_file, monkeypatch, caplog):
    monkeypatch.setattr(
        cc,
        "run_checks",
        lambda config: cc.ConnectionCheckResult(
            "PostgreSQL 14.25", 140025, "sales_warehouse", ["audit", "staging", "warehouse"], []
        ),
    )
    assert cc.main(["--env-file", str(complete_env_file)]) == cc.EXIT_OK
    assert "out of community support" in caplog.text
    assert "Connection check PASSED" in caplog.text
    assert "Hidden-Pw-123" not in caplog.text


def test_required_schemas_match_spec():
    assert cc.REQUIRED_SCHEMAS == ("staging", "warehouse", "audit")


def test_schema_script_is_idempotent_and_creates_no_tables():
    text = (PROJECT_ROOT / "sql" / "setup" / "02_create_schemas.sql").read_text(encoding="utf-8").upper()
    for schema in ("STAGING", "WAREHOUSE", "AUDIT"):
        assert f"CREATE SCHEMA IF NOT EXISTS {schema};" in text
    assert "CREATE TABLE" not in text
    assert "DROP " not in text


def test_database_script_guards_against_existing_database():
    text = (PROJECT_ROOT / "sql" / "setup" / "01_create_database.sql").read_text(encoding="utf-8")
    assert "WHERE NOT EXISTS" in text
    assert "\\gexec" in text
    assert "DROP " not in text.upper()
