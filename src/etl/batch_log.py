"""Batch lifecycle in ``audit.batch_log``, check results and the per-source advisory lock.

Statements here only INSERT and UPDATE audit rows; nothing is ever removed.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING

import psycopg
from psycopg.types.json import Jsonb

if TYPE_CHECKING:
    from src.etl.validation import DQResult

_LOCK_PREFIX = "sales_warehouse:extract_stage:"
MAX_ERROR_LENGTH = 2000


class BatchStateError(RuntimeError):
    """The batch is no longer RUNNING (for example another run declared it abandoned)."""


def lock_key(source_name: str) -> str:
    """Text key hashed by PostgreSQL into the advisory-lock id."""
    return _LOCK_PREFIX + source_name


def try_lock(conn: psycopg.Connection, source_name: str) -> bool:
    """Take the session-level advisory lock for a source; False if another run holds it."""
    return bool(conn.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (lock_key(source_name),)).fetchone()[0])


def unlock(conn: psycopg.Connection, source_name: str) -> None:
    """Release the advisory lock (it is also released when the session ends)."""
    conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", (lock_key(source_name),))


def mark_abandoned(conn: psycopg.Connection, source_name: str) -> list[int]:
    """Mark RUNNING batches of this source as FAILED. Only call while holding the lock."""
    rows = conn.execute(
        "UPDATE audit.batch_log SET status = 'FAILED', finished_at = now(), updated_at = now(), "
        "error_message = 'Abandoned: the process ended while the batch was RUNNING' "
        "WHERE source_name = %s AND status = 'RUNNING' RETURNING batch_id",
        (source_name,),
    ).fetchall()
    return [row[0] for row in rows]


def start_batch(
    conn: psycopg.Connection,
    source_name: str,
    source_file: str,
    file_sha256: str | None,
    file_size_bytes: int | None,
) -> int:
    """Insert a RUNNING batch and return its id (caller's connection should be autocommit)."""
    return conn.execute(
        "INSERT INTO audit.batch_log (source_name, source_file, file_sha256, file_size_bytes) "
        "VALUES (%s, %s, %s, %s) RETURNING batch_id",
        (source_name, source_file, file_sha256, file_size_bytes),
    ).fetchone()[0]


def find_successful_batch(
    conn: psycopg.Connection, source_name: str, file_sha256: str, exclude_batch_id: int
) -> int | None:
    """Most recent SUCCESS batch of this source with the same file checksum."""
    row = conn.execute(
        "SELECT max(batch_id) FROM audit.batch_log "
        "WHERE source_name = %s AND file_sha256 = %s AND status = 'SUCCESS' AND batch_id <> %s",
        (source_name, file_sha256, exclude_batch_id),
    ).fetchone()
    return row[0]


def finish_batch(
    conn: psycopg.Connection,
    batch_id: int,
    status: str,
    *,
    header: Sequence[str] | None = None,
    rows_read: int | None = None,
    rows_staged: int | None = None,
    rows_valid: int | None = None,
    rows_rejected: int | None = None,
    error_message: str | None = None,
) -> bool:
    """Set the final status, counts and (optional) message of a batch.

    Only a RUNNING batch can be finalised: a batch that another run has already
    declared abandoned (FAILED), or that is already finished, is left unchanged.
    The UPDATE takes the row lock, so of two competing writers exactly one sees
    the batch as RUNNING.

    Returns:
        True if exactly one RUNNING batch was finalised, False otherwise.
    """
    cur = conn.execute(
        "UPDATE audit.batch_log SET status = %s, source_header = COALESCE(%s, source_header), "
        "rows_read = %s, rows_staged = %s, rows_valid = %s, rows_rejected = %s, "
        "error_message = %s, finished_at = now(), updated_at = now() "
        "WHERE batch_id = %s AND status = 'RUNNING'",
        (
            status,
            Jsonb(list(header)) if header is not None else None,
            rows_read,
            rows_staged,
            rows_valid,
            rows_rejected,
            error_message[:MAX_ERROR_LENGTH] if error_message else None,
            batch_id,
        ),
    )
    return cur.rowcount == 1


def batch_status(conn: psycopg.Connection, batch_id: int) -> str | None:
    """Current status of a batch (None if it does not exist)."""
    row = conn.execute("SELECT status FROM audit.batch_log WHERE batch_id = %s", (batch_id,)).fetchone()
    return row[0] if row else None


def insert_dq_results(conn: psycopg.Connection, batch_id: int, results: Iterable[DQResult]) -> None:
    """Store check results for a batch (one row per check code)."""
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO audit.dq_results "
            "(batch_id, check_code, check_name, severity, status, affected_count, details) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [
                (
                    batch_id,
                    r.code,
                    r.name,
                    r.severity,
                    r.status,
                    r.affected_count,
                    Jsonb(json.loads(json.dumps(r.details, default=str))) if r.details else None,
                )
                for r in results
            ],
        )
