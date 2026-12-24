"""Unit tests for connection handling, using fakes instead of a real server."""

from __future__ import annotations

import logging

import psycopg
import pytest

from src.database import connection as connection_module
from src.database.connection import (
    DatabaseConnectionError,
    database_connection,
    get_connection,
)


class FakeConnection:
    """Minimal stand-in for psycopg.Connection."""

    def __init__(self) -> None:
        self.closed = False
        self.committed = False
        self.rolled_back = False

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def captured_connect(monkeypatch):
    """Replace psycopg.connect and record the arguments it receives."""
    calls: list[dict] = []
    fake = FakeConnection()

    def _connect(**kwargs):
        calls.append(kwargs)
        return fake

    monkeypatch.setattr(connection_module.psycopg, "connect", _connect)
    return calls, fake


def test_get_connection_passes_settings_and_timeout(fake_config, captured_connect):
    calls, fake = captured_connect
    conn = get_connection(fake_config)
    assert conn is fake
    kwargs = calls[0]
    assert kwargs["host"] == "db.example.internal"
    assert kwargs["port"] == 5433
    assert kwargs["dbname"] == "sales_warehouse"
    assert kwargs["connect_timeout"] == 10
    assert kwargs["autocommit"] is False


def test_get_connection_dbname_override_and_autocommit(fake_config, captured_connect):
    calls, _ = captured_connect
    get_connection(fake_config, dbname="postgres", autocommit=True)
    assert calls[0]["dbname"] == "postgres"
    assert calls[0]["autocommit"] is True


def test_operational_error_becomes_clear_error_without_password(fake_config, monkeypatch, caplog):
    def _fail(**kwargs):
        raise psycopg.OperationalError(
            'connection failed: password authentication failed for user "etl_user" '
            f"(tried {kwargs['password']})"
        )

    monkeypatch.setattr(connection_module.psycopg, "connect", _fail)
    with caplog.at_level(logging.DEBUG), pytest.raises(DatabaseConnectionError) as excinfo:
        get_connection(fake_config)
    message = str(excinfo.value)
    assert "etl_user@db.example.internal:5433/sales_warehouse" in message
    assert "DB_PASSWORD" in message  # actionable hint
    assert "S3cret-Unit-Test-Pw" not in message
    assert "S3cret-Unit-Test-Pw" not in caplog.text
    assert excinfo.value.__cause__ is None  # original exception (and its text) suppressed


@pytest.mark.parametrize(
    ("driver_message", "expected_hint"),
    [
        ("connection refused Is the server running on that host", "PostgreSQL is running"),
        ('database "sales_warehouse" does not exist', "init_db"),
        ("timeout expired", "DB_CONNECT_TIMEOUT"),
        ("SSL is not enabled on the server", "DB_SSLMODE"),
    ],
)
def test_error_hints(fake_config, monkeypatch, driver_message, expected_hint):
    def _fail(**kwargs):
        raise psycopg.OperationalError(driver_message)

    monkeypatch.setattr(connection_module.psycopg, "connect", _fail)
    with pytest.raises(DatabaseConnectionError, match=expected_hint):
        get_connection(fake_config)


def test_repeated_libpq_attempt_lines_are_collapsed(fake_config, monkeypatch):
    attempt = 'connection to server at "h", port 5433 failed: FATAL:  password authentication failed'
    raw = f"connection failed: {attempt}\n{attempt}"

    def _fail(**kwargs):
        raise psycopg.OperationalError(raw)

    monkeypatch.setattr(connection_module.psycopg, "connect", _fail)
    with pytest.raises(DatabaseConnectionError) as excinfo:
        get_connection(fake_config)
    assert str(excinfo.value).count("password authentication failed") == 1


def test_context_manager_commits_and_closes(fake_config, captured_connect):
    _, fake = captured_connect
    with database_connection(fake_config) as conn:
        assert conn is fake
    assert fake.committed and fake.closed and not fake.rolled_back


def test_context_manager_rolls_back_and_closes_on_error(fake_config, captured_connect):
    _, fake = captured_connect
    with pytest.raises(RuntimeError), database_connection(fake_config):
        raise RuntimeError("simulated failure inside the block")
    assert fake.rolled_back and fake.closed and not fake.committed


def test_context_manager_autocommit_skips_commit(fake_config, captured_connect):
    _, fake = captured_connect
    with database_connection(fake_config, autocommit=True):
        pass
    assert fake.closed and not fake.committed
