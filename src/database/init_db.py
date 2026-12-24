"""Create the warehouse database and its schemas (idempotent).

Python equivalent of ``sql/setup/01_create_database.sql`` and
``sql/setup/02_create_schemas.sql``, for machines without ``psql`` (psycopg's
binary package does not include it).

Usage (from the project root)::

    python -m src.database.init_db                  # uses DB_* settings
    python -m src.database.init_db --skip-create-database

Phase 2 scope: database + schemas only. No tables are created.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from psycopg import sql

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

SCHEMA_SCRIPT = PROJECT_ROOT / "sql" / "setup" / "02_create_schemas.sql"


def database_exists(config: DatabaseConfig) -> bool:
    """Return True if ``config.dbname`` exists (checked via the maintenance DB)."""
    with database_connection(config, dbname=config.maintenance_db, autocommit=True) as conn:
        row = conn.execute(
            "SELECT 1 FROM pg_catalog.pg_database WHERE datname = %s", (config.dbname,)
        ).fetchone()
    return row is not None


def create_database_if_missing(config: DatabaseConfig) -> bool:
    """Create ``config.dbname`` if it does not exist.

    Returns:
        True if the database was created, False if it already existed.
    """
    if database_exists(config):
        logger.info("Database %r already exists - nothing to create", config.dbname)
        return False
    statement = sql.SQL("CREATE DATABASE {} WITH ENCODING 'UTF8' TEMPLATE template0").format(
        sql.Identifier(config.dbname)
    )
    # CREATE DATABASE cannot run inside a transaction block, hence autocommit.
    with database_connection(config, dbname=config.maintenance_db, autocommit=True) as conn:
        conn.execute(statement)
    logger.info("Database %r created", config.dbname)
    return True


def apply_sql_script(config: DatabaseConfig, script: Path) -> None:
    """Execute a plain-SQL script (no psql meta-commands) in ``config.dbname``.

    The script manages its own transaction (BEGIN/COMMIT), so the connection
    runs in autocommit mode.
    """
    statements = script.read_text(encoding="utf-8")
    with database_connection(config, autocommit=True) as conn:
        conn.execute(statements)
    logger.info("Applied %s to %r", script.relative_to(PROJECT_ROOT).as_posix(), config.dbname)


def initialise_database(config: DatabaseConfig, *, create_database: bool = True) -> None:
    """Create the database (optional) and apply the schema script."""
    if create_database:
        create_database_if_missing(config)
    apply_sql_script(config, SCHEMA_SCRIPT)


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point. Returns a process exit code."""
    parser = argparse.ArgumentParser(description="Create the sales_warehouse database and schemas.")
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE, help="Path to the .env file")
    parser.add_argument(
        "--skip-create-database",
        action="store_true",
        help="Only create schemas (the database must already exist)",
    )
    args = parser.parse_args(argv)

    try:
        configure_logging(load_log_level(args.env_file))
        config = load_database_config(env_file=args.env_file)
        logger.info("Initialising %s", config.safe_target)
        initialise_database(config, create_database=not args.skip_create_database)
    except ConfigurationError as exc:
        configure_logging("INFO")  # LOG_LEVEL itself may be the invalid setting
        logger.error("Configuration error: %s", exc)
        return 1
    except DatabaseConnectionError as exc:
        logger.error("%s", exc)
        return 2
    except Exception as exc:  # unexpected database error: report clearly, no stack spam
        logger.error("Initialisation failed: %s: %s", type(exc).__name__, exc)
        return 3
    logger.info("Initialisation complete")
    return 0


if __name__ == "__main__":
    sys.exit(main())
