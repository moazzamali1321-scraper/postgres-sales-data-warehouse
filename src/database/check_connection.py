"""Verify PostgreSQL connectivity and the presence of the warehouse schemas.

Usage (from the project root)::

    python -m src.database.check_connection

Exit codes:
    0 - connected and all required schemas exist
    1 - configuration error (missing or invalid settings)
    2 - could not connect
    3 - connected, but one or more required schemas are missing
    4 - unexpected database error while running checks
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import psycopg

from src.database.config import (
    DEFAULT_ENV_FILE,
    PROJECT_ROOT,
    ConfigurationError,
    DatabaseConfig,
    load_database_config,
    load_log_level,
)
from src.database.connection import DatabaseConnectionError, database_connection
from src.logging_config import configure_logging

logger = logging.getLogger(__name__)

DEFAULT_LOG_FILE = PROJECT_ROOT / "logs" / "check_connection.log"  # Phase 11 (G4)

REQUIRED_SCHEMAS: tuple[str, ...] = ("staging", "warehouse", "audit")
MINIMUM_SERVER_VERSION_NUM = 140000  # project target: PostgreSQL 14+
SUPPORTED_SERVER_VERSION_NUM = 150000  # 14 left community support on 2026-11-12

EXIT_OK, EXIT_CONFIG, EXIT_CONNECT, EXIT_SCHEMAS, EXIT_DB_ERROR = 0, 1, 2, 3, 4


@dataclass
class ConnectionCheckResult:
    """Outcome of a connectivity check."""

    server_version: str
    server_version_num: int
    current_database: str
    schemas_found: list[str] = field(default_factory=list)
    schemas_missing: list[str] = field(default_factory=list)

    @property
    def success(self) -> bool:
        return not self.schemas_missing


def fetch_server_version(conn: psycopg.Connection) -> str:
    """Return the full ``SELECT version()`` string."""
    return conn.execute("SELECT version()").fetchone()[0]


def fetch_server_version_num(conn: psycopg.Connection) -> int:
    """Return the numeric server version, e.g. 160016 for 16.16."""
    return int(conn.execute("SHOW server_version_num").fetchone()[0])


def fetch_current_database(conn: psycopg.Connection) -> str:
    """Return ``SELECT current_database()``."""
    return conn.execute("SELECT current_database()").fetchone()[0]


def find_schemas(conn: psycopg.Connection, schema_names: Sequence[str]) -> list[str]:
    """Return which of ``schema_names`` exist (pg_namespace, privilege-independent)."""
    rows = conn.execute(
        "SELECT nspname FROM pg_catalog.pg_namespace WHERE nspname = ANY(%s) ORDER BY nspname",
        (list(schema_names),),
    ).fetchall()
    return [row[0] for row in rows]


def run_checks(
    config: DatabaseConfig, required_schemas: Sequence[str] = REQUIRED_SCHEMAS
) -> ConnectionCheckResult:
    """Connect, read version/database and check schemas. The connection is always closed."""
    with database_connection(config) as conn:
        found = find_schemas(conn, required_schemas)
        return ConnectionCheckResult(
            server_version=fetch_server_version(conn),
            server_version_num=fetch_server_version_num(conn),
            current_database=fetch_current_database(conn),
            schemas_found=found,
            schemas_missing=[name for name in required_schemas if name not in found],
        )


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point. Returns a process exit code (see module docstring)."""
    parser = argparse.ArgumentParser(description="Check PostgreSQL connectivity and warehouse schemas.")
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE, help="Path to the .env file")
    parser.add_argument("--log-file", type=Path, default=DEFAULT_LOG_FILE,
                        help="Rotating log file (default %(default)s); console output is unchanged")
    args = parser.parse_args(argv)

    try:
        configure_logging(load_log_level(args.env_file), args.log_file)
        config = load_database_config(env_file=args.env_file)
    except ConfigurationError as exc:
        configure_logging("INFO", args.log_file)  # LOG_LEVEL itself may be the invalid setting
        logger.error("Configuration error: %s", exc)
        return EXIT_CONFIG

    logger.info("Checking connection to %s", config.safe_target)
    try:
        result = run_checks(config)
    except DatabaseConnectionError as exc:
        logger.error("%s", exc)
        return EXIT_CONNECT
    except psycopg.Error as exc:
        logger.error("Database error during checks: %s", " ".join(str(exc).split()))
        return EXIT_DB_ERROR

    logger.info("Server version  : %s", result.server_version)
    logger.info("Current database: %s", result.current_database)
    if result.server_version_num < MINIMUM_SERVER_VERSION_NUM:
        logger.warning("Server is older than the project minimum (PostgreSQL 14).")
    elif result.server_version_num < SUPPORTED_SERVER_VERSION_NUM:
        logger.warning("PostgreSQL 14 is out of community support since 2026-11-12; 17 or 18 is recommended.")
    for name in REQUIRED_SCHEMAS:
        logger.info("Schema %-10s: %s", name, "present" if name in result.schemas_found else "MISSING")

    if not result.success:
        logger.error(
            "Missing schema(s): %s. Run: python -m src.database.init_db",
            ", ".join(result.schemas_missing),
        )
        return EXIT_SCHEMAS
    logger.info("Connection check PASSED")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
