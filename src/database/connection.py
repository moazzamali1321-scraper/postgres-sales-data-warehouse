"""Reusable PostgreSQL connections built on psycopg 3.

Typical use::

    from src.database import database_connection

    with database_connection() as conn:
        conn.execute("SELECT 1")

The context manager commits on success, rolls back on error and always closes
the connection. Error messages never contain the password.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg

from src.database.config import DatabaseConfig, load_database_config

logger = logging.getLogger(__name__)


class DatabaseConnectionError(RuntimeError):
    """Raised when a connection to PostgreSQL cannot be opened."""


def _hint_for(message: str) -> str:
    """Return a practical next step for common libpq failure messages."""
    text = message.lower()
    if "password authentication failed" in text or "no password supplied" in text:
        return "Check DB_USER and DB_PASSWORD in your .env file."
    if "does not exist" in text and "database" in text:
        return "Create the database first: python -m src.database.init_db"
    if "connection refused" in text or "could not connect" in text or "is the server running" in text:
        return "Check that PostgreSQL is running and that DB_HOST/DB_PORT are correct."
    if "timeout expired" in text or "timed out" in text:
        return "The server did not answer in time. Check DB_HOST, firewalls, or raise DB_CONNECT_TIMEOUT."
    if "ssl" in text:
        return "Check DB_SSLMODE (use 'disable' or 'prefer' for a local server without SSL)."
    return "Check your connection settings in .env."


def _sanitise(message: str, config: DatabaseConfig) -> str:
    """Tidy a driver message and remove the password, just in case it appears.

    libpq reports one line per connection attempt (e.g. SSL then non-SSL with
    ``sslmode=prefer``), which often repeats the same error, so duplicate
    lines are dropped.
    """
    prefix = "connection failed: "
    lines = []
    for line in message.splitlines():
        line = " ".join(line.split())
        if line.startswith(prefix):
            line = line[len(prefix):]
        if line:
            lines.append(line)
    cleaned = " | ".join(dict.fromkeys(lines))  # keep order, drop repeats
    if config.password:
        cleaned = cleaned.replace(config.password, "***")
    return cleaned


def get_connection(
    config: DatabaseConfig | None = None,
    *,
    dbname: str | None = None,
    autocommit: bool = False,
) -> psycopg.Connection:
    """Open and return a new PostgreSQL connection.

    The caller owns the connection and must close it. Prefer
    :func:`database_connection` unless you need manual control.

    Args:
        config: Settings to use. Loaded from the environment when omitted.
        dbname: Connect to this database instead of ``config.dbname``.
        autocommit: Open the connection in autocommit mode (needed, for
            example, for ``CREATE DATABASE``).

    Raises:
        ConfigurationError: If settings are missing or invalid.
        DatabaseConnectionError: If the server cannot be reached or rejects
            the login.
    """
    config = config or load_database_config()
    target = config.safe_target if dbname is None else f"{config.user}@{config.host}:{config.port}/{dbname}"
    logger.debug("Connecting to PostgreSQL at %s (timeout %ss)", target, config.connect_timeout)
    try:
        conn = psycopg.connect(**config.connection_kwargs(dbname), autocommit=autocommit)
    except psycopg.OperationalError as exc:
        reason = _sanitise(str(exc), config)
        raise DatabaseConnectionError(
            f"Could not connect to PostgreSQL at {target}: {reason} -> {_hint_for(reason)}"
        ) from None
    logger.debug("Connected to %s", target)
    return conn


@contextmanager
def database_connection(
    config: DatabaseConfig | None = None,
    *,
    dbname: str | None = None,
    autocommit: bool = False,
) -> Iterator[psycopg.Connection]:
    """Context manager yielding a connection that is always closed.

    Commits when the block succeeds and rolls back when it raises (unless
    ``autocommit`` is on, in which case each statement is already final).
    """
    conn = get_connection(config, dbname=dbname, autocommit=autocommit)
    try:
        yield conn
        if not autocommit:
            conn.commit()
    except Exception:
        if not autocommit and not conn.closed:
            conn.rollback()
        raise
    finally:
        conn.close()
