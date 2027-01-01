"""Create the warehouse database, its schemas and the star schema (idempotent).

Python equivalent of running, in order:

1. ``sql/setup/01_create_database.sql``  (create the database if missing)
2. ``sql/setup/02_create_schemas.sql``   (staging, warehouse, audit)
3. ``sql/ddl/warehouse/NN_*.sql``        (Phase 3: dimension and fact tables,
   Unknown members, date dimension), in file-name order
4. ``ETL_DDL_SCRIPTS``                    (Phase 4: audit and staging tables), in
   the explicit order below, because ``audit.rejected_rows`` references
   ``staging.stg_sales_raw``, which references ``audit.batch_log``
5. ``LOAD_DDL_SCRIPTS``                   (Phase 5: load log, load check results,
   watermark, and the deferred ``fact_sales.batch_id`` foreign key), after the
   ETL scripts because they reference ``audit.batch_log``

for machines without ``psql`` (psycopg's binary package does not include it).
Every script is safe to re-run; nothing is ever dropped.

Usage (from the project root)::

    python -m src.database.init_db                  # uses DB_* settings
    python -m src.database.init_db --skip-create-database
    python -m src.database.init_db --schemas-only   # Phase 2 behaviour: no tables
    python -m src.database.init_db --test           # test database (TEST_DB_* settings)
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from psycopg import sql

from src.database.config import (
    DEFAULT_ENV_FILE,
    DEFAULT_PREFIX,
    PROJECT_ROOT,
    TEST_PREFIX,
    ConfigurationError,
    DatabaseConfig,
    load_database_config,
    load_log_level,
)
from src.database.connection import DatabaseConnectionError, database_connection
from src.logging_config import configure_logging

logger = logging.getLogger(__name__)

DEFAULT_LOG_FILE = PROJECT_ROOT / "logs" / "init_db.log"  # Phase 11 (G4)

SCHEMA_SCRIPT = PROJECT_ROOT / "sql" / "setup" / "02_create_schemas.sql"
WAREHOUSE_DDL_DIR = PROJECT_ROOT / "sql" / "ddl" / "warehouse"

# Phase 4: explicit order (decision V4). A unit test checks this list covers
# every file in sql/ddl/audit and sql/ddl/staging.
ETL_DDL_SCRIPTS: tuple[Path, ...] = tuple(
    PROJECT_ROOT / "sql" / "ddl" / relative
    for relative in (
        "audit/01_batch_log.sql",
        "staging/01_stg_sales_raw.sql",
        "staging/02_v_stg_sales_raw_fields.sql",
        "staging/03_stg_sales_clean.sql",
        "audit/02_rejected_rows.sql",
        "audit/03_dq_results.sql",
    )
)

# Phase 5: warehouse-load objects. They reference audit.batch_log, so they run
# after the ETL DDL (decision P5-05), in this explicit order. Phase 7 adds the
# read-only incremental-load audit view (P7-02) after the tables it reads.
LOAD_DDL_SCRIPTS: tuple[Path, ...] = tuple(
    PROJECT_ROOT / "sql" / "ddl" / relative
    for relative in (
        "load/01_load_log.sql",
        "load/02_load_check_results.sql",
        "load/03_watermark.sql",
        "load/04_fact_sales_batch_fk.sql",
        "load/05_v_incremental_load_audit.sql",
    )
)

# Phase 8: data-quality objects (recorded reconciliation runs and trusted
# baselines, decision D7). Applied right after the load objects, under the same
# switch (include_load), in this explicit order.
QUALITY_DDL_SCRIPTS: tuple[Path, ...] = tuple(
    PROJECT_ROOT / "sql" / "ddl" / relative
    for relative in (
        "quality/01_quality_run.sql",
        "quality/02_quality_baseline.sql",
        "quality/03_v_quality_check_history.sql",
    )
)


def warehouse_ddl_scripts() -> list[Path]:
    """Warehouse DDL scripts (``NN_*.sql``) in the order they must run."""
    return sorted(WAREHOUSE_DDL_DIR.glob("[0-9][0-9]_*.sql"))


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


def initialise_database(
    config: DatabaseConfig,
    *,
    create_database: bool = True,
    include_warehouse: bool = True,
    include_etl: bool = True,
    include_load: bool = True,
) -> None:
    """Create the database (optional), the schemas and (optionally) the star schema.

    Args:
        config: Target database settings.
        create_database: Create ``config.dbname`` first if it does not exist.
        include_warehouse: Also apply the Phase 3 warehouse DDL scripts.
        include_etl: Also apply the Phase 4 audit and staging DDL scripts.
        include_load: Also apply the Phase 5 warehouse-load DDL scripts (needs
            the warehouse and ETL objects, so only applied when both are),
            followed by the Phase 8 data-quality DDL scripts.

    Raises:
        FileNotFoundError: If ``include_warehouse`` is set but no DDL scripts exist.
    """
    if create_database:
        create_database_if_missing(config)
    apply_sql_script(config, SCHEMA_SCRIPT)
    if include_warehouse:
        scripts = warehouse_ddl_scripts()
        if not scripts:
            raise FileNotFoundError(f"No warehouse DDL scripts found in {WAREHOUSE_DDL_DIR}")
        for script in scripts:
            apply_sql_script(config, script)
    if include_etl:
        for script in ETL_DDL_SCRIPTS:
            apply_sql_script(config, script)
    if include_load and include_warehouse and include_etl:
        for script in LOAD_DDL_SCRIPTS:
            apply_sql_script(config, script)
        for script in QUALITY_DDL_SCRIPTS:
            apply_sql_script(config, script)


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point. Returns a process exit code."""
    parser = argparse.ArgumentParser(
        description="Create the sales_warehouse database, schemas and star schema (safe to re-run)."
    )
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE, help="Path to the .env file")
    parser.add_argument(
        "--skip-create-database",
        action="store_true",
        help="Do not create the database (it must already exist)",
    )
    parser.add_argument(
        "--schemas-only",
        action="store_true",
        help="Create schemas only, without warehouse, audit, staging or load tables (Phase 2 behaviour)",
    )
    parser.add_argument("--test", action="store_true", help="Target the test database (TEST_DB_* settings)")
    parser.add_argument("--log-file", type=Path, default=DEFAULT_LOG_FILE,
                        help="Rotating log file (default %(default)s); console output is unchanged")
    args = parser.parse_args(argv)

    try:
        configure_logging(load_log_level(args.env_file), args.log_file)
        config = load_database_config(prefix=TEST_PREFIX if args.test else DEFAULT_PREFIX, env_file=args.env_file)
        logger.info("Initialising %s", config.safe_target)
        initialise_database(
            config,
            create_database=not args.skip_create_database,
            include_warehouse=not args.schemas_only,
            include_etl=not args.schemas_only,
            include_load=not args.schemas_only,
        )
    except ConfigurationError as exc:
        configure_logging("INFO", args.log_file)  # LOG_LEVEL itself may be the invalid setting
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
