"""TEST-ONLY cleanup of batches created by the current integration-test session.

This is the only code in the project that removes rows. It lives in the test
suite on purpose (Phase 4 decision P4-09) and is never imported by ``src/``.

Three guards must ALL pass before anything is removed:

1. the configured database name ends with ``_test`` (exact, lowercase);
2. it is not the main database (``DB_NAME``);
3. the LIVE connection's ``current_database()`` also ends with ``_test``.

Only rows of the explicitly recorded batch ids are removed, children first:
load rows (Phase 5: load_check_results -> watermark -> fact_sales -> load_log),
then rejected_rows -> dq_results -> stg_sales_clean -> stg_sales_raw -> batch_log.
An empty id list runs no SQL at all.

Phase 5 (decision P5-12) adds a per-test warehouse cleanup
(``cleanup_loads``): load rows of the recorded batches, watermark rows of
test sources (names starting with ``t5_``), and dimension rows created since
the test started that no fact references (never the Unknown member, key -1).
Phase 8 (Step 6) adds the quality rows of test sources (audit.quality_baseline,
then audit.quality_run): insert-only in the project, removed only here.
The same three guards apply.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

import psycopg

TEST_SUFFIX = "_test"

TEST_SOURCE_PREFIX = "t5_"

# Phase 5 load rows of the given batch ids, children first (each takes the id array once).
_LOAD_STATEMENTS: tuple[tuple[str, str], ...] = (
    (
        "audit.load_check_results",
        "DELETE FROM audit.load_check_results WHERE load_id IN "
        "(SELECT load_id FROM audit.load_log WHERE batch_id = ANY(%(ids)s))",
    ),
    (
        "audit.watermark",
        "DELETE FROM audit.watermark WHERE last_loaded_batch_id = ANY(%(ids)s) "
        "OR last_load_id IN (SELECT load_id FROM audit.load_log WHERE batch_id = ANY(%(ids)s))",
    ),
    ("warehouse.fact_sales", "DELETE FROM warehouse.fact_sales WHERE batch_id = ANY(%(ids)s)"),
    ("audit.load_log", "DELETE FROM audit.load_log WHERE batch_id = ANY(%(ids)s)"),
)

# Dimension rows created since a point in time and referenced by no fact (never key -1).
_DIMENSION_STATEMENTS: tuple[tuple[str, str], ...] = tuple(
    (
        f"warehouse.{table}",
        f"DELETE FROM warehouse.{table} AS d WHERE d.created_at >= %(since)s AND d.{key} <> -1 "
        f"AND NOT EXISTS (SELECT 1 FROM warehouse.fact_sales AS f WHERE f.{key} = d.{key})",
    )
    for table, key in (
        ("dim_customer", "customer_key"),
        ("dim_product", "product_key"),
        ("dim_location", "location_key"),
        ("dim_ship_mode", "ship_mode_key"),
    )
)

# Phase 8 quality rows of test sources, children first (each takes the source prefix once).
_QUALITY_STATEMENTS: tuple[tuple[str, str], ...] = (
    ("audit.quality_baseline", "DELETE FROM audit.quality_baseline WHERE starts_with(source_name, %s)"),
    ("audit.quality_run", "DELETE FROM audit.quality_run WHERE starts_with(source_name, %s)"),
)

_CLEANUP_STATEMENTS: tuple[tuple[str, str], ...] = (
    ("audit.rejected_rows", "DELETE FROM audit.rejected_rows WHERE batch_id = ANY(%s)"),
    ("audit.dq_results", "DELETE FROM audit.dq_results WHERE batch_id = ANY(%s)"),
    ("staging.stg_sales_clean", "DELETE FROM staging.stg_sales_clean WHERE batch_id = ANY(%s)"),
    ("staging.stg_sales_raw", "DELETE FROM staging.stg_sales_raw WHERE batch_id = ANY(%s)"),
    ("audit.batch_log", "DELETE FROM audit.batch_log WHERE batch_id = ANY(%s)"),
)


class UnsafeDatabaseError(RuntimeError):
    """Raised when a cleanup target is not provably a test database."""


def assert_safe_test_database(configured_name: str, main_db_name: str | None, live_name: str | None = None) -> None:
    """Raise unless all applicable guards pass (``live_name`` is checked when given)."""
    if not configured_name.endswith(TEST_SUFFIX):
        raise UnsafeDatabaseError(f"Refusing cleanup: database {configured_name!r} does not end with '{TEST_SUFFIX}'")
    if main_db_name and configured_name == main_db_name:
        raise UnsafeDatabaseError(f"Refusing cleanup: {configured_name!r} is the main database (DB_NAME)")
    if live_name is not None and not live_name.endswith(TEST_SUFFIX):
        raise UnsafeDatabaseError(
            f"Refusing cleanup: connected to {live_name!r}, which does not end with '{TEST_SUFFIX}'"
        )


def cleanup_batches(
    conn: psycopg.Connection,
    batch_ids: Sequence[int],
    *,
    configured_name: str,
    main_db_name: str | None,
) -> dict[str, int]:
    """Remove all rows of ``batch_ids`` in one transaction; returns rows removed per table."""
    assert_safe_test_database(configured_name, main_db_name)  # before touching the connection
    ids = sorted({int(batch_id) for batch_id in batch_ids})
    if not ids:
        return {}
    live_name = conn.execute("SELECT current_database()").fetchone()[0]
    assert_safe_test_database(configured_name, main_db_name, live_name)
    removed: dict[str, int] = {}
    with conn.transaction():
        for table, statement in _LOAD_STATEMENTS:
            removed[table] = conn.execute(statement, {"ids": ids}).rowcount
        for table, statement in _CLEANUP_STATEMENTS:
            removed[table] = conn.execute(statement, (ids,)).rowcount
    if not conn.autocommit:
        conn.commit()  # the block above is a savepoint inside the implicit transaction
    return removed


def cleanup_loads(
    conn: psycopg.Connection,
    batch_ids: Sequence[int],
    *,
    since: datetime,
    configured_name: str,
    main_db_name: str | None,
) -> dict[str, int]:
    """Per-test warehouse cleanup (P5-12) in one transaction; batches themselves stay.

    Removes the load rows of ``batch_ids``, watermark and quality rows of test
    sources (``t5_`` prefix) and unreferenced dimension rows created at or
    after ``since``. Returns rows removed per table.
    """
    assert_safe_test_database(configured_name, main_db_name)  # before touching the connection
    ids = sorted({int(batch_id) for batch_id in batch_ids})
    live_name = conn.execute("SELECT current_database()").fetchone()[0]
    assert_safe_test_database(configured_name, main_db_name, live_name)
    removed: dict[str, int] = {}
    with conn.transaction():
        for table, statement in _QUALITY_STATEMENTS:
            removed[f"{table} (test sources)"] = conn.execute(statement, (TEST_SOURCE_PREFIX,)).rowcount
        removed["audit.watermark (test sources)"] = conn.execute(
            "DELETE FROM audit.watermark WHERE starts_with(source_name, %s)", (TEST_SOURCE_PREFIX,)
        ).rowcount
        if ids:
            for table, statement in _LOAD_STATEMENTS:
                removed[table] = conn.execute(statement, {"ids": ids}).rowcount
        for table, statement in _DIMENSION_STATEMENTS:
            removed[table] = conn.execute(statement, {"since": since}).rowcount
    if not conn.autocommit:
        conn.commit()
    return removed
