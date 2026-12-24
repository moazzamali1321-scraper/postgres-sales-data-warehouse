"""Unit tests for configuration loading (no database needed)."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.database.config import (
    ConfigurationError,
    DatabaseConfig,
    load_database_config,
    load_log_level,
    validate_identifier,
)


def test_loads_all_values(valid_env):
    config = load_database_config(environ=valid_env)
    assert config.host == "db.example.internal"
    assert config.port == 5433
    assert config.dbname == "sales_warehouse"
    assert config.user == "etl_user"
    assert config.password == "S3cret-Unit-Test-Pw"
    assert config.sslmode == "prefer"


def test_optional_defaults_applied(valid_env):
    config = load_database_config(environ=valid_env)
    assert config.connect_timeout == 10
    assert config.statement_timeout_ms == 0
    assert config.application_name == "sales_warehouse"
    assert config.maintenance_db == "postgres"


def test_missing_required_variables_are_all_reported():
    with pytest.raises(ConfigurationError) as excinfo:
        load_database_config(environ={"DB_HOST": "localhost"})
    message = str(excinfo.value)
    for name in ("DB_PORT", "DB_NAME", "DB_USER"):
        assert name in message
    assert "DB_HOST" not in message.split(":", 1)[1].split(".")[0]
    assert ".env.example" in message


def test_blank_required_value_counts_as_missing(valid_env):
    valid_env["DB_NAME"] = "   "
    with pytest.raises(ConfigurationError, match="DB_NAME"):
        load_database_config(environ=valid_env)


def test_empty_password_is_allowed(valid_env):
    valid_env["DB_PASSWORD"] = ""
    config = load_database_config(environ=valid_env)
    assert config.password is None
    assert "password" not in config.connection_kwargs()


@pytest.mark.parametrize("port", ["abc", "0", "70000"])
def test_invalid_port_rejected(valid_env, port):
    valid_env["DB_PORT"] = port
    with pytest.raises(ConfigurationError, match="DB_PORT"):
        load_database_config(environ=valid_env)


def test_invalid_sslmode_rejected(valid_env):
    valid_env["DB_SSLMODE"] = "sometimes"
    with pytest.raises(ConfigurationError, match="DB_SSLMODE"):
        load_database_config(environ=valid_env)


@pytest.mark.parametrize("name", ["sales-warehouse", "1sales", "sales;drop", "a" * 64])
def test_unsafe_database_name_rejected(valid_env, name):
    valid_env["DB_NAME"] = name
    with pytest.raises(ConfigurationError, match="DB_NAME"):
        load_database_config(environ=valid_env)


def test_validate_identifier_accepts_plain_names():
    assert validate_identifier("sales_warehouse_test", "X") == "sales_warehouse_test"


def test_password_never_in_repr_or_safe_target(valid_env):
    config = load_database_config(environ=valid_env)
    assert "S3cret-Unit-Test-Pw" not in repr(config)
    assert "S3cret-Unit-Test-Pw" not in str(config)
    assert "S3cret-Unit-Test-Pw" not in config.safe_target
    assert config.safe_target == "etl_user@db.example.internal:5433/sales_warehouse"


def test_connection_kwargs_include_timeouts(valid_env):
    valid_env["DB_CONNECT_TIMEOUT"] = "7"
    valid_env["DB_STATEMENT_TIMEOUT_MS"] = "30000"
    kwargs = load_database_config(environ=valid_env).connection_kwargs()
    assert kwargs["connect_timeout"] == 7
    assert kwargs["options"] == "-c statement_timeout=30000"
    assert kwargs["dbname"] == "sales_warehouse"


def test_connection_kwargs_dbname_override(fake_config: DatabaseConfig):
    assert fake_config.connection_kwargs("postgres")["dbname"] == "postgres"


def test_test_prefix_reads_separate_variables():
    env = {
        "TEST_DB_HOST": "localhost",
        "TEST_DB_PORT": "5432",
        "TEST_DB_NAME": "sales_warehouse_test",
        "TEST_DB_USER": "tester",
    }
    config = load_database_config(prefix="TEST_DB_", environ=env)
    assert config.dbname == "sales_warehouse_test"


def test_env_file_is_loaded_and_real_env_wins(tmp_path: Path, monkeypatch):
    for var in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        monkeypatch.delenv(var, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "DB_HOST=from-file\nDB_PORT=5432\nDB_NAME=sales_warehouse\nDB_USER=file_user\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DB_USER", "env_user")
    config = load_database_config(env_file=env_file)
    assert config.host == "from-file"
    assert config.user == "env_user"  # process environment overrides the file


def test_missing_env_file_is_not_an_error_when_env_is_set(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DB_HOST", "h")
    monkeypatch.setenv("DB_PORT", "5432")
    monkeypatch.setenv("DB_NAME", "sales_warehouse")
    monkeypatch.setenv("DB_USER", "u")
    config = load_database_config(env_file=tmp_path / "does-not-exist.env")
    assert config.host == "h"


def test_log_level_default_and_validation():
    assert load_log_level(environ={}) == "INFO"
    assert load_log_level(environ={"LOG_LEVEL": "debug"}) == "DEBUG"
    with pytest.raises(ConfigurationError, match="LOG_LEVEL"):
        load_log_level(environ={"LOG_LEVEL": "LOUD"})


def test_env_example_matches_loader(tmp_path: Path):
    """The tracked .env.example must contain every required DB_* variable."""
    example = Path(__file__).resolve().parents[2] / ".env.example"
    text = example.read_text(encoding="utf-8")
    for name in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD", "DB_SSLMODE", "LOG_LEVEL"):
        assert f"\n{name}=" in text
    config = load_database_config(env_file=None, environ=_parse_env_lines(text))
    assert config.dbname == "sales_warehouse"
    assert config.password is None  # template ships with an empty password


def _parse_env_lines(text: str) -> dict[str, str]:
    pairs = {}
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            pairs[key] = value
    return pairs
