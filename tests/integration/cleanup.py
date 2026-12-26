"""TEST-ONLY cleanup of batches created by the current integration-test session.

This is the only code in the project that removes rows. It lives in the test
suite on purpose (Phase 4 decision P4-09) and is never imported by ``src/``.

Three guards must ALL pass before anything is removed:

1. the configured database name ends with ``_test`` (exact, lowercase);
2. it is not the main database (``DB_NAME``);
3. the LIVE connection's ``current_database()`` also ends with ``_test``.

Only rows of the explicitly recorded batch ids are removed, children first:
rejected_rows -> dq_results -> stg_sales_clean -> stg_sales_raw -> batch_log.
An empty id list runs no SQL at all.
"""

from __future__ import annotations

from collections.abc import Sequence

import psycopg

TEST_SUFFIX = "_test"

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
        for table, statement in _CLEANUP_STATEMENTS:
            removed[table] = conn.execute(statement, (ids,)).rowcount
    if not conn.autocommit:
        conn.commit()  # the block above is a savepoint inside the implicit transaction
    return removed
