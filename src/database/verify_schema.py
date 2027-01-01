"""Verify the warehouse star schema and the ETL (audit/staging) objects.

Warehouse (Phase 3): tables, columns (type, nullability, identity, generated,
defaults), constraints, foreign keys, indexes, unknown members, date dimension.
ETL (Phase 4): audit and staging tables, constraints, multi-column foreign
keys, indexes, the raw-fields view and the parse functions.
Load (Phase 5): load log, load check results and watermark tables, their
constraints and indexes, and the validated fact_sales.batch_id foreign key.
Phase 7: the incremental-load audit view (checked with the load objects).
Quality (Phase 8): recorded reconciliation runs and trusted baselines, their
constraints (including the composite baseline foreign key) and indexes.
Read-only: it never changes the database.

Usage (from the project root)::

    python -m src.database.verify_schema          # main database (DB_* settings)
    python -m src.database.verify_schema --test   # test database (TEST_DB_* settings)

Exit codes:
    0 - schema matches the specification
    1 - configuration error
    2 - could not connect
    3 - schema differs from the specification (each difference is logged)
    4 - unexpected database error while checking
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import psycopg
from psycopg import sql

from src.database import schema_spec as spec
from src.database.config import (
    DEFAULT_ENV_FILE,
    DEFAULT_PREFIX,
    PROJECT_ROOT,
    TEST_PREFIX,
    ConfigurationError,
    load_database_config,
    load_log_level,
)
from src.database.connection import DatabaseConnectionError, database_connection
from src.logging_config import configure_logging

logger = logging.getLogger(__name__)

DEFAULT_LOG_FILE = PROJECT_ROOT / "logs" / "verify_schema.log"  # Phase 11 (G4)

EXIT_OK, EXIT_CONFIG, EXIT_CONNECT, EXIT_MISMATCH, EXIT_DB_ERROR = 0, 1, 2, 3, 4

_COLUMNS_SQL = """
SELECT c.relname,
       a.attname,
       format_type(a.atttypid, a.atttypmod),
       a.attnotnull,
       a.attidentity,
       a.attgenerated,
       pg_get_expr(d.adbin, d.adrelid)
FROM pg_attribute a
JOIN pg_class c      ON c.oid = a.attrelid
JOIN pg_namespace n  ON n.oid = c.relnamespace
LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
WHERE n.nspname = %s AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped
ORDER BY c.relname, a.attnum
"""

_CONSTRAINTS_SQL = """
SELECT c.relname, k.conname, k.contype
FROM pg_constraint k
JOIN pg_class c     ON c.oid = k.conrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = %s AND k.contype IN ('p', 'u', 'c', 'f')
"""

_FOREIGN_KEYS_SQL = """
SELECT k.conname, src_col.attname, ref.relname, ref_col.attname
FROM pg_constraint k
JOIN pg_namespace n      ON n.oid = k.connamespace
JOIN pg_class ref        ON ref.oid = k.confrelid
JOIN pg_attribute src_col ON src_col.attrelid = k.conrelid AND src_col.attnum = k.conkey[1]
JOIN pg_attribute ref_col ON ref_col.attrelid = k.confrelid AND ref_col.attnum = k.confkey[1]
WHERE n.nspname = %s AND k.contype = 'f'
"""

_INDEXES_SQL = """
SELECT i.relname, t.relname, a.attname
FROM pg_index x
JOIN pg_class i     ON i.oid = x.indexrelid
JOIN pg_class t     ON t.oid = x.indrelid
JOIN pg_namespace n ON n.oid = t.relnamespace
JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = x.indkey[0]
WHERE n.nspname = %s
"""

ActualColumn = tuple[str, bool, str, str, str | None]  # type, not_null, identity, generated, default


def compare_columns(
    expected: Mapping[str, Sequence[spec.ColumnSpec]],
    actual: Mapping[str, Mapping[str, ActualColumn]],
    label: str = "warehouse.",
) -> list[str]:
    """Return human-readable differences between expected and actual columns.

    ``label`` prefixes table names in messages ("warehouse." for the star schema;
    "" when keys are already "schema.table").
    """
    problems: list[str] = []
    for table, columns in expected.items():
        live = actual.get(table)
        if live is None:
            problems.append(f"missing table {label}{table}")
            continue
        expected_names = [c.name for c in columns]
        for extra in sorted(set(live) - set(expected_names)):
            problems.append(f"{table}: unexpected column {extra}")
        for col in columns:
            if col.name not in live:
                problems.append(f"{table}: missing column {col.name}")
                continue
            data_type, not_null, identity, generated, default = live[col.name]
            where = f"{table}.{col.name}"
            if data_type != col.data_type:
                problems.append(f"{where}: type {data_type!r}, expected {col.data_type!r}")
            if not_null != col.not_null:
                problems.append(f"{where}: NOT NULL is {not_null}, expected {col.not_null}")
            if (identity == "a") != col.identity:
                problems.append(f"{where}: identity is {identity!r}, expected {'a' if col.identity else 'none'}")
            if (generated == "s") != col.generated:
                problems.append(
                    f"{where}: generated is {generated!r}, expected {'s (STORED)' if col.generated else 'none'}"
                )
            if col.default is not None and default != col.default:
                problems.append(f"{where}: default {default!r}, expected {col.default!r}")
    for table in sorted(set(actual) - set(expected)):
        problems.append(f"unexpected table {label}{table}")
    return problems


def compare_named(kind: str, expected: Mapping[str, object], actual: Mapping[str, object]) -> list[str]:
    """Compare name -> attribute mappings (constraints, foreign keys, indexes)."""
    problems = [f"missing {kind} {name}" for name in sorted(set(expected) - set(actual))]
    for name in sorted(set(expected) & set(actual)):
        if expected[name] != actual[name]:
            problems.append(f"{kind} {name}: found {actual[name]!r}, expected {expected[name]!r}")
    return problems


def verify_warehouse(conn: psycopg.Connection) -> list[str]:
    """Return a list of differences from the specification (empty = all good)."""
    schema = spec.WAREHOUSE_SCHEMA
    problems: list[str] = []

    actual_columns: dict[str, dict[str, ActualColumn]] = {}
    for table, column, *details in conn.execute(_COLUMNS_SQL, (schema,)).fetchall():
        actual_columns.setdefault(table, {})[column] = tuple(details)  # type: ignore[assignment]
    problems += compare_columns(spec.TABLE_COLUMNS, actual_columns)

    actual_constraints: dict[str, str] = {}
    for table, name, contype in conn.execute(_CONSTRAINTS_SQL, (schema,)).fetchall():
        if contype != "f":
            actual_constraints[f"{table}.{name}"] = contype
    expected_constraints = {
        f"{table}.{name}": contype
        for table, constraints in spec.TABLE_CONSTRAINTS.items()
        for name, contype in constraints.items()
    }
    problems += compare_named("constraint", expected_constraints, actual_constraints)
    for extra in sorted(set(actual_constraints) - set(expected_constraints)):
        problems.append(f"unexpected constraint {extra}")

    actual_fks = {name: (col, ref, ref_col) for name, col, ref, ref_col in conn.execute(_FOREIGN_KEYS_SQL, (schema,))}
    problems += compare_named("foreign key", spec.FACT_FOREIGN_KEYS, actual_fks)

    actual_indexes = {name: (table, column) for name, table, column in conn.execute(_INDEXES_SQL, (schema,))}
    problems += compare_named("index", spec.SECONDARY_INDEXES, actual_indexes)

    # Phase 6 (P6-02): reporting views
    actual_views = {name: tuple(cols) for name, cols in conn.execute(_ETL_VIEWS_SQL, ([schema],))}
    problems += compare_named("view", spec.WAREHOUSE_VIEWS, actual_views)
    for extra in sorted(set(actual_views) - set(spec.WAREHOUSE_VIEWS)):
        problems.append(f"unexpected view {extra}")

    if not problems:  # data checks only make sense once the structure is right
        problems += _verify_seed_data(conn)
    return problems


def _verify_seed_data(conn: psycopg.Connection) -> list[str]:
    problems: list[str] = []
    for table, key in spec.UNKNOWN_MEMBER_TABLES.items():
        query = sql.SQL("SELECT count(*) FROM {} WHERE {} = -1").format(
            sql.Identifier(spec.WAREHOUSE_SCHEMA, table), sql.Identifier(key)
        )
        count = conn.execute(query).fetchone()[0]
        if count != 1:
            problems.append(f"{table}: expected exactly 1 Unknown member (key -1), found {count}")

    rows, first, last, span = conn.execute(
        "SELECT count(*), min(full_date)::text, max(full_date)::text, "
        "max(full_date) - min(full_date) + 1 FROM warehouse.dim_date"
    ).fetchone()
    if (rows, first, last) != (spec.DIM_DATE_ROWS, spec.DIM_DATE_FIRST, spec.DIM_DATE_LAST):
        problems.append(
            f"dim_date: {rows} rows {first}..{last}, expected {spec.DIM_DATE_ROWS} rows "
            f"{spec.DIM_DATE_FIRST}..{spec.DIM_DATE_LAST}"
        )
    elif span != rows:
        problems.append(f"dim_date: dates are not contiguous ({rows} rows over {span} days)")
    return problems


_ETL_COLUMNS_SQL = """
SELECT n.nspname || '.' || c.relname,
       a.attname,
       format_type(a.atttypid, a.atttypmod),
       a.attnotnull,
       a.attidentity,
       a.attgenerated,
       pg_get_expr(d.adbin, d.adrelid)
FROM pg_attribute a
JOIN pg_class c      ON c.oid = a.attrelid
JOIN pg_namespace n  ON n.oid = c.relnamespace
LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
WHERE n.nspname = ANY(%s) AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped
ORDER BY 1, a.attnum
"""

_ETL_CONSTRAINTS_SQL = """
SELECT n.nspname || '.' || c.relname, k.conname, k.contype
FROM pg_constraint k
JOIN pg_class c     ON c.oid = k.conrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = ANY(%s) AND k.contype IN ('p', 'u', 'c')
"""

_ETL_FOREIGN_KEYS_SQL = """
SELECT k.conname,
       sn.nspname || '.' || s.relname,
       ARRAY(SELECT a.attname FROM unnest(k.conkey) WITH ORDINALITY AS u(attnum, ord)
             JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = u.attnum ORDER BY u.ord),
       rn.nspname || '.' || r.relname,
       ARRAY(SELECT a.attname FROM unnest(k.confkey) WITH ORDINALITY AS u(attnum, ord)
             JOIN pg_attribute a ON a.attrelid = k.confrelid AND a.attnum = u.attnum ORDER BY u.ord)
FROM pg_constraint k
JOIN pg_class s      ON s.oid = k.conrelid
JOIN pg_namespace sn ON sn.oid = s.relnamespace
JOIN pg_class r      ON r.oid = k.confrelid
JOIN pg_namespace rn ON rn.oid = r.relnamespace
WHERE sn.nspname = ANY(%s) AND k.contype = 'f'
"""

_ETL_INDEXES_SQL = """
SELECT i.relname, n.nspname || '.' || t.relname
FROM pg_index x
JOIN pg_class i     ON i.oid = x.indexrelid
JOIN pg_class t     ON t.oid = x.indrelid
JOIN pg_namespace n ON n.oid = t.relnamespace
WHERE n.nspname = ANY(%s) AND NOT x.indisprimary AND NOT x.indisunique
"""

_ETL_VIEWS_SQL = """
SELECT n.nspname || '.' || c.relname, array_agg(a.attname::text ORDER BY a.attnum)
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
WHERE n.nspname = ANY(%s) AND c.relkind = 'v'
GROUP BY 1
"""

_ETL_FUNCTIONS_SQL = """
SELECT DISTINCT n.nspname || '.' || p.proname
FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = ANY(%s)
"""

_ETL_FUNCTION_ATTRIBUTES_SQL = """
SELECT n.nspname || '.' || p.proname,
       CASE p.provolatile WHEN 'i' THEN 'IMMUTABLE' WHEN 's' THEN 'STABLE' ELSE 'VOLATILE' END,
       p.proisstrict
FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = ANY(%s)
"""


def verify_etl(conn: psycopg.Connection) -> list[str]:
    """Return differences between the live audit/staging objects and the Phase 4 spec.

    The Phase 5 load tables, the Phase 7 load views and the Phase 8 quality
    objects also live in the audit schema; they are checked by ``verify_load``
    and ``verify_quality`` and skipped here.
    """
    schemas = list(spec.ETL_SCHEMAS)
    skipped_tables = set(spec.LOAD_TABLE_COLUMNS) | set(spec.QUALITY_TABLE_COLUMNS)
    problems: list[str] = []

    actual_columns: dict[str, dict[str, ActualColumn]] = {}
    for table, column, *details in conn.execute(_ETL_COLUMNS_SQL, (schemas,)).fetchall():
        if table not in skipped_tables:
            actual_columns.setdefault(table, {})[column] = tuple(details)  # type: ignore[assignment]
    problems += compare_columns(spec.ETL_TABLE_COLUMNS, actual_columns, label="")

    actual_constraints = {
        f"{table}.{name}": contype
        for table, name, contype in conn.execute(_ETL_CONSTRAINTS_SQL, (schemas,))
        if table not in skipped_tables
    }
    expected_constraints = {
        f"{table}.{name}": contype
        for table, constraints in spec.ETL_TABLE_CONSTRAINTS.items()
        for name, contype in constraints.items()
    }
    problems += compare_named("constraint", expected_constraints, actual_constraints)
    for extra in sorted(set(actual_constraints) - set(expected_constraints)):
        problems.append(f"unexpected constraint {extra}")

    actual_fks = {
        name: (table, tuple(cols), ref, tuple(ref_cols))
        for name, table, cols, ref, ref_cols in conn.execute(_ETL_FOREIGN_KEYS_SQL, (schemas,))
        if table not in skipped_tables
    }
    problems += compare_named("foreign key", spec.ETL_FOREIGN_KEYS, actual_fks)
    for extra in sorted(set(actual_fks) - set(spec.ETL_FOREIGN_KEYS)):
        problems.append(f"unexpected foreign key {extra}")

    actual_indexes = dict(conn.execute(_ETL_INDEXES_SQL, (schemas,)).fetchall())
    problems += compare_named("index", spec.ETL_SECONDARY_INDEXES, actual_indexes)

    actual_views = {
        name: tuple(cols)
        for name, cols in conn.execute(_ETL_VIEWS_SQL, (schemas,))
        if name not in spec.LOAD_VIEWS and name not in spec.QUALITY_VIEWS
    }
    problems += compare_named("view", spec.ETL_VIEWS, actual_views)
    for extra in sorted(set(actual_views) - set(spec.ETL_VIEWS)):
        problems.append(f"unexpected view {extra}")

    actual_functions = {row[0] for row in conn.execute(_ETL_FUNCTIONS_SQL, (schemas,))}
    problems += [f"missing function {name}" for name in spec.ETL_FUNCTIONS if name not in actual_functions]
    attributes = {name: (volatility, strict) for name, volatility, strict
                  in conn.execute(_ETL_FUNCTION_ATTRIBUTES_SQL, (schemas,))}
    for name, (volatility, strict) in spec.ETL_FUNCTION_ATTRIBUTES.items():
        if name in attributes and attributes[name] != (volatility, strict):
            found_volatility, found_strict = attributes[name]
            problems.append(f"function {name}: found {found_volatility}{' STRICT' if found_strict else ''}, expected "
                            f"{volatility}{' STRICT' if strict else ''} (run init_db to update it)")
    return problems


_LOAD_INDEXES_SQL = """
SELECT i.relname, n.nspname || '.' || t.relname, x.indisunique, x.indpred IS NOT NULL
FROM pg_index x
JOIN pg_class i     ON i.oid = x.indexrelid
JOIN pg_class t     ON t.oid = x.indrelid
JOIN pg_namespace n ON n.oid = t.relnamespace
WHERE n.nspname = 'audit' AND NOT x.indisprimary
  AND NOT EXISTS (SELECT 1 FROM pg_constraint k WHERE k.conindid = x.indexrelid)
"""

_FACT_BATCH_FK_VALID_SQL = """
SELECT convalidated FROM pg_constraint
WHERE conname = 'fk_fact_sales_batch' AND conrelid = 'warehouse.fact_sales'::regclass
"""


def verify_load(conn: psycopg.Connection) -> list[str]:
    """Return differences between the live Phase 5 load objects and the spec."""
    load_tables = set(spec.LOAD_TABLE_COLUMNS)
    problems: list[str] = []

    actual_columns: dict[str, dict[str, ActualColumn]] = {}
    for table, column, *details in conn.execute(_ETL_COLUMNS_SQL, (["audit"],)).fetchall():
        if table in load_tables:
            actual_columns.setdefault(table, {})[column] = tuple(details)  # type: ignore[assignment]
    problems += compare_columns(spec.LOAD_TABLE_COLUMNS, actual_columns, label="")

    actual_constraints = {
        f"{table}.{name}": contype
        for table, name, contype in conn.execute(_ETL_CONSTRAINTS_SQL, (["audit"],))
        if table in load_tables
    }
    expected_constraints = {
        f"{table}.{name}": contype
        for table, constraints in spec.LOAD_TABLE_CONSTRAINTS.items()
        for name, contype in constraints.items()
    }
    problems += compare_named("constraint", expected_constraints, actual_constraints)
    for extra in sorted(set(actual_constraints) - set(expected_constraints)):
        problems.append(f"unexpected constraint {extra}")

    actual_fks = {
        name: (table, tuple(cols), ref, tuple(ref_cols))
        for name, table, cols, ref, ref_cols in conn.execute(_ETL_FOREIGN_KEYS_SQL, (["audit", "warehouse"],))
        if table in load_tables or name in spec.LOAD_FOREIGN_KEYS
    }
    problems += compare_named("foreign key", spec.LOAD_FOREIGN_KEYS, actual_fks)
    for extra in sorted(set(actual_fks) - set(spec.LOAD_FOREIGN_KEYS)):
        problems.append(f"unexpected foreign key {extra}")
    validated = conn.execute(_FACT_BATCH_FK_VALID_SQL).fetchone()
    if validated is not None and not validated[0]:
        problems.append("foreign key fk_fact_sales_batch is not validated")

    actual_indexes = {
        name: (table, unique, partial)
        for name, table, unique, partial in conn.execute(_LOAD_INDEXES_SQL)
        if table in load_tables
    }
    problems += compare_named("index", spec.LOAD_INDEXES, actual_indexes)

    # Phase 7 (P7-02): read-only load views
    actual_views = {
        name: tuple(cols)
        for name, cols in conn.execute(_ETL_VIEWS_SQL, (["audit"],))
        if name in spec.LOAD_VIEWS
    }
    problems += compare_named("view", spec.LOAD_VIEWS, actual_views)
    return problems


def verify_quality(conn: psycopg.Connection) -> list[str]:
    """Return differences between the live Phase 8 quality objects and the spec (D7)."""
    quality_tables = set(spec.QUALITY_TABLE_COLUMNS)
    problems: list[str] = []

    actual_columns: dict[str, dict[str, ActualColumn]] = {}
    for table, column, *details in conn.execute(_ETL_COLUMNS_SQL, (["audit"],)).fetchall():
        if table in quality_tables:
            actual_columns.setdefault(table, {})[column] = tuple(details)  # type: ignore[assignment]
    problems += compare_columns(spec.QUALITY_TABLE_COLUMNS, actual_columns, label="")

    actual_constraints = {
        f"{table}.{name}": contype
        for table, name, contype in conn.execute(_ETL_CONSTRAINTS_SQL, (["audit"],))
        if table in quality_tables
    }
    expected_constraints = {
        f"{table}.{name}": contype
        for table, constraints in spec.QUALITY_TABLE_CONSTRAINTS.items()
        for name, contype in constraints.items()
    }
    problems += compare_named("constraint", expected_constraints, actual_constraints)
    for extra in sorted(set(actual_constraints) - set(expected_constraints)):
        problems.append(f"unexpected constraint {extra}")

    actual_fks = {
        name: (table, tuple(cols), ref, tuple(ref_cols))
        for name, table, cols, ref, ref_cols in conn.execute(_ETL_FOREIGN_KEYS_SQL, (["audit"],))
        if table in quality_tables
    }
    problems += compare_named("foreign key", spec.QUALITY_FOREIGN_KEYS, actual_fks)
    for extra in sorted(set(actual_fks) - set(spec.QUALITY_FOREIGN_KEYS)):
        problems.append(f"unexpected foreign key {extra}")

    actual_indexes = {
        name: (table, unique, partial)
        for name, table, unique, partial in conn.execute(_LOAD_INDEXES_SQL)
        if table in quality_tables
    }
    problems += compare_named("index", spec.QUALITY_INDEXES, actual_indexes)
    for extra in sorted(set(actual_indexes) - set(spec.QUALITY_INDEXES)):
        problems.append(f"unexpected index {extra}")

    actual_views = {
        name: tuple(cols)
        for name, cols in conn.execute(_ETL_VIEWS_SQL, (["audit"],))
        if name in spec.QUALITY_VIEWS
    }
    problems += compare_named("view", spec.QUALITY_VIEWS, actual_views)
    return problems


def row_counts(conn: psycopg.Connection) -> dict[str, int]:
    """Row count per warehouse table (informational)."""
    return {
        table: conn.execute(
            sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(spec.WAREHOUSE_SCHEMA, table))
        ).fetchone()[0]
        for table in spec.EXPECTED_TABLES
    }


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point. Returns a process exit code (see module docstring)."""
    parser = argparse.ArgumentParser(description="Verify the warehouse star schema.")
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE, help="Path to the .env file")
    parser.add_argument("--test", action="store_true", help="Check the test database (TEST_DB_* settings)")
    parser.add_argument("--log-file", type=Path, default=DEFAULT_LOG_FILE,
                        help="Rotating log file (default %(default)s); console output is unchanged")
    args = parser.parse_args(argv)

    try:
        configure_logging(load_log_level(args.env_file), args.log_file)
        config = load_database_config(prefix=TEST_PREFIX if args.test else DEFAULT_PREFIX, env_file=args.env_file)
    except ConfigurationError as exc:
        configure_logging("INFO", args.log_file)
        logger.error("Configuration error: %s", exc)
        return EXIT_CONFIG

    logger.info("Verifying warehouse schema in %s", config.safe_target)
    try:
        with database_connection(config) as conn:
            problems = verify_warehouse(conn) + verify_etl(conn) + verify_load(conn) + verify_quality(conn)
            counts = row_counts(conn) if not problems else {}
    except DatabaseConnectionError as exc:
        logger.error("%s", exc)
        return EXIT_CONNECT
    except psycopg.Error as exc:
        logger.error("Database error during verification: %s", " ".join(str(exc).split()))
        return EXIT_DB_ERROR

    if problems:
        for problem in problems:
            logger.error("MISMATCH: %s", problem)
        logger.error("Schema verification FAILED (%d difference(s))", len(problems))
        return EXIT_MISMATCH

    for table, count in counts.items():
        logger.info("%-14s rows: %d", table, count)
    logger.info(
        "Schema verification PASSED: warehouse %d tables, %d primary/unique/check constraints, "
        "%d foreign keys, %d secondary indexes, %d view(s)",
        len(spec.EXPECTED_TABLES),
        sum(len(c) for c in spec.TABLE_CONSTRAINTS.values()),
        len(spec.FACT_FOREIGN_KEYS),
        len(spec.SECONDARY_INDEXES),
        len(spec.WAREHOUSE_VIEWS),
    )
    logger.info(
        "ETL objects PASSED: %d audit/staging tables, %d constraints, %d foreign keys, %d view(s), %d functions",
        len(spec.ETL_TABLE_COLUMNS),
        sum(len(c) for c in spec.ETL_TABLE_CONSTRAINTS.values()),
        len(spec.ETL_FOREIGN_KEYS),
        len(spec.ETL_VIEWS),
        len(spec.ETL_FUNCTIONS),
    )
    logger.info(
        "Load objects PASSED: %d load tables, %d constraints, %d foreign keys, %d indexes, %d view(s)",
        len(spec.LOAD_TABLE_COLUMNS),
        sum(len(c) for c in spec.LOAD_TABLE_CONSTRAINTS.values()),
        len(spec.LOAD_FOREIGN_KEYS),
        len(spec.LOAD_INDEXES),
        len(spec.LOAD_VIEWS),
    )
    logger.info(
        "Quality objects PASSED: %d quality tables, %d constraints, %d foreign keys, %d indexes, %d view(s)",
        len(spec.QUALITY_TABLE_COLUMNS),
        sum(len(c) for c in spec.QUALITY_TABLE_CONSTRAINTS.values()),
        len(spec.QUALITY_FOREIGN_KEYS),
        len(spec.QUALITY_INDEXES),
        len(spec.QUALITY_VIEWS),
    )
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
