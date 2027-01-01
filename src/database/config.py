"""Centralised, validated database configuration.

Settings come from environment variables. A ``.env`` file in the project root
is loaded with python-dotenv when present; variables already set in the
environment take precedence over the file. Credentials are never hard-coded.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"

DEFAULT_PREFIX = "DB_"
TEST_PREFIX = "TEST_DB_"

REQUIRED_SUFFIXES = ("HOST", "PORT", "NAME", "USER")
VALID_SSL_MODES = frozenset(
    {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}
)
VALID_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})

# Plain PostgreSQL identifiers only: letters, digits, underscore; max 63 chars.
_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")

# Phase 11 (G13): a test database name ends with "_test", has something before
# the suffix, and is never the main database (DB_NAME).
TEST_DATABASE_SUFFIX = "_test"
RESERVED_DATABASE_NAMES = frozenset({"postgres", "template0", "template1"})


class ConfigurationError(ValueError):
    """Raised when required settings are missing or invalid."""


@dataclass(frozen=True)
class DatabaseConfig:
    """Connection settings for one PostgreSQL database.

    The password is excluded from ``repr`` so it can never leak into logs.
    """

    host: str
    port: int
    dbname: str
    user: str
    password: str | None = field(default=None, repr=False)
    sslmode: str = "prefer"
    connect_timeout: int = 10
    statement_timeout_ms: int = 0
    application_name: str = "sales_warehouse"
    maintenance_db: str = "postgres"

    @property
    def safe_target(self) -> str:
        """Human-readable target without any secret, e.g. ``user@host:5432/db``."""
        return f"{self.user}@{self.host}:{self.port}/{self.dbname}"

    def connection_kwargs(self, dbname: str | None = None) -> dict[str, Any]:
        """Keyword arguments for :func:`psycopg.connect`.

        Args:
            dbname: Optional database to connect to instead of ``self.dbname``
                (used to reach the maintenance database).
        """
        kwargs: dict[str, Any] = {
            "host": self.host,
            "port": self.port,
            "dbname": dbname or self.dbname,
            "user": self.user,
            "sslmode": self.sslmode,
            "connect_timeout": self.connect_timeout,
            "application_name": self.application_name,
        }
        if self.password:
            kwargs["password"] = self.password
        if self.statement_timeout_ms > 0:
            kwargs["options"] = f"-c statement_timeout={self.statement_timeout_ms}"
        return kwargs


def validate_identifier(value: str, setting_name: str) -> str:
    """Ensure a database name is a plain, safe PostgreSQL identifier."""
    if not _IDENTIFIER_PATTERN.fullmatch(value):
        raise ConfigurationError(
            f"{setting_name}={value!r} is not a valid database name. Use letters, "
            "digits and underscores only (max 63 characters, not starting with a digit)."
        )
    return value


def validate_test_database_name(name: str, setting_name: str, production_name: str | None = None) -> str:
    """Ensure ``name`` is safe to use as a dedicated test database (Phase 11, G13).

    The name must be a plain identifier, end with ``_test`` (with at least one
    character before it), not be a reserved database and never equal the main
    database ``production_name`` (compared case-insensitively). Raises
    :class:`ConfigurationError`; nothing is connected or changed.
    """
    validate_identifier(name, setting_name)
    if not name.endswith(TEST_DATABASE_SUFFIX) or len(name) <= len(TEST_DATABASE_SUFFIX):
        raise ConfigurationError(
            f"{setting_name}={name!r} is not a dedicated test database: the name must end with "
            f"'{TEST_DATABASE_SUFFIX}' (for example sales_warehouse_test)."
        )
    if name.lower() in RESERVED_DATABASE_NAMES:
        raise ConfigurationError(f"{setting_name}={name!r} is a reserved PostgreSQL database.")
    if production_name is not None and name.lower() == production_name.strip().lower():
        raise ConfigurationError(
            f"{setting_name}={name!r} is the same database as DB_NAME. The test database must be a "
            "separate database; refusing to continue so the main database can never be used by mistake."
        )
    return name


def _environment(env_file: Path | None, environ: Mapping[str, str] | None) -> Mapping[str, str]:
    """Return the variable source, loading ``env_file`` into os.environ if needed."""
    if environ is not None:
        return environ
    if env_file is not None and env_file.is_file():
        load_dotenv(env_file, override=False)
    return os.environ


def _get(env: Mapping[str, str], name: str) -> str | None:
    """Read a variable, treating blank values as missing."""
    value = env.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _parse_int(raw: str | None, name: str, default: int, minimum: int, maximum: int) -> int:
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigurationError(f"{name} must be a whole number, got {raw!r}.") from None
    if not minimum <= value <= maximum:
        raise ConfigurationError(f"{name} must be between {minimum} and {maximum}, got {value}.")
    return value


def load_database_config(
    prefix: str = DEFAULT_PREFIX,
    env_file: Path | None = DEFAULT_ENV_FILE,
    environ: Mapping[str, str] | None = None,
) -> DatabaseConfig:
    """Build a validated :class:`DatabaseConfig` from environment variables.

    Args:
        prefix: Variable prefix: ``"DB_"`` for the main database,
            ``"TEST_DB_"`` for the integration-test database.
        env_file: ``.env`` file to load first (ignored if missing). ``None``
            disables file loading.
        environ: Explicit variable mapping. When given, neither the process
            environment nor ``env_file`` is read (useful for tests).

    For the test prefix the database name is also checked with
    :func:`validate_test_database_name` against ``DB_NAME`` (Phase 11, G13), so
    every ``--test`` command refuses an unsafe test database before connecting.

    Raises:
        ConfigurationError: If any required variable is missing or any value
            is invalid. All missing variables are reported together.
    """
    env = _environment(env_file, environ)

    missing = [prefix + suffix for suffix in REQUIRED_SUFFIXES if _get(env, prefix + suffix) is None]
    if missing:
        raise ConfigurationError(
            "Missing required database setting(s): "
            + ", ".join(missing)
            + ". Copy .env.example to .env and fill them in, or set them as environment variables."
        )

    sslmode = (_get(env, prefix + "SSLMODE") or "prefer").lower()
    if sslmode not in VALID_SSL_MODES:
        raise ConfigurationError(
            f"{prefix}SSLMODE={sslmode!r} is invalid. Use one of: {', '.join(sorted(VALID_SSL_MODES))}."
        )

    dbname = validate_identifier(_get(env, prefix + "NAME"), prefix + "NAME")  # type: ignore[arg-type]
    if prefix == TEST_PREFIX:
        validate_test_database_name(dbname, prefix + "NAME", _get(env, DEFAULT_PREFIX + "NAME"))

    return DatabaseConfig(
        host=_get(env, prefix + "HOST"),  # type: ignore[arg-type]
        port=_parse_int(_get(env, prefix + "PORT"), prefix + "PORT", 5432, 1, 65535),
        dbname=dbname,
        user=_get(env, prefix + "USER"),  # type: ignore[arg-type]
        password=env.get(prefix + "PASSWORD") or None,
        sslmode=sslmode,
        connect_timeout=_parse_int(
            _get(env, prefix + "CONNECT_TIMEOUT"), prefix + "CONNECT_TIMEOUT", 10, 1, 300
        ),
        statement_timeout_ms=_parse_int(
            _get(env, prefix + "STATEMENT_TIMEOUT_MS"),
            prefix + "STATEMENT_TIMEOUT_MS",
            0,
            0,
            86_400_000,
        ),
        application_name=_get(env, prefix + "APPLICATION_NAME") or "sales_warehouse",
        maintenance_db=validate_identifier(
            _get(env, prefix + "MAINTENANCE_DB") or "postgres", prefix + "MAINTENANCE_DB"
        ),
    )


def load_log_level(
    env_file: Path | None = DEFAULT_ENV_FILE,
    environ: Mapping[str, str] | None = None,
) -> str:
    """Return the validated ``LOG_LEVEL`` (default ``INFO``)."""
    env = _environment(env_file, environ)
    level = (_get(env, "LOG_LEVEL") or "INFO").upper()
    if level not in VALID_LOG_LEVELS:
        raise ConfigurationError(
            f"LOG_LEVEL={level!r} is invalid. Use one of: {', '.join(sorted(VALID_LOG_LEVELS))}."
        )
    return level
