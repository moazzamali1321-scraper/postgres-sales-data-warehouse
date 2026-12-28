"""Load lifecycle in ``audit.load_log``, check results, watermark row, loader lock
and the admission decision.

Statements here only INSERT and UPDATE audit rows; nothing is ever removed.
``resolve_request`` is a pure function: it decides from the admission rows
(one snapshot, sql/load/02_admission_state.sql) what a load request may do.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

import psycopg
from psycopg.types.json import Jsonb

from src.etl import load_spec

if TYPE_CHECKING:
    from src.etl.load_checks import LoadCheckResult

MAX_ERROR_LENGTH = 2000
ABANDONED_MESSAGE = "Abandoned: the loader ended while the load was RUNNING"


class LoadStateError(RuntimeError):
    """The load row or the watermark is not in the state the loader expects."""


# ---------------------------------------------------------------------------
# Loader advisory lock (P5-11): session level, exclusive, try-only
# ---------------------------------------------------------------------------


def try_lock(conn: psycopg.Connection, source_name: str) -> bool:
    """Take the loader lock of a source; False if another loader holds it."""
    key = load_spec.load_lock_key(source_name)
    return bool(conn.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (key,)).fetchone()[0])


def unlock(conn: psycopg.Connection, source_name: str) -> None:
    """Release the loader lock (it is also released when the session ends)."""
    conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", (load_spec.load_lock_key(source_name),))


# ---------------------------------------------------------------------------
# Control-connection writes (autocommit)
# ---------------------------------------------------------------------------


def ensure_watermark(conn: psycopg.Connection, source_name: str) -> None:
    """Create the watermark row of a source if missing (nothing loaded yet)."""
    conn.execute(
        "INSERT INTO audit.watermark (source_name) VALUES (%s) ON CONFLICT (source_name) DO NOTHING",
        (source_name,),
    )


def mark_abandoned_loads(conn: psycopg.Connection, source_name: str) -> list[int]:
    """Mark RUNNING loads of this source as FAILED. Only call while holding the loader lock."""
    rows = conn.execute(
        "UPDATE audit.load_log SET status = 'FAILED', finished_at = now(), updated_at = now(), "
        "error_message = %s WHERE source_name = %s AND status = 'RUNNING' RETURNING load_id",
        (ABANDONED_MESSAGE, source_name),
    ).fetchall()
    return sorted(row[0] for row in rows)


def start_load(conn: psycopg.Connection, source_name: str, batch_id: int, reprocess: bool) -> int:
    """Insert a RUNNING load and return its id (control connection, autocommit)."""
    return conn.execute(
        "INSERT INTO audit.load_log (batch_id, source_name, reprocess) VALUES (%s, %s, %s) RETURNING load_id",
        (batch_id, source_name, reprocess),
    ).fetchone()[0]


def finish_load(
    conn: psycopg.Connection,
    load_id: int,
    status: str,
    *,
    rows_clean: int | None = None,
    facts: dict[str, int] | None = None,
    dimension_counts: dict[str, Any] | None = None,
    error_message: str | None = None,
) -> bool:
    """Finalise a load that is still RUNNING. Returns False if it is not RUNNING any more.

    ``finished_at`` and ``updated_at`` use ``clock_timestamp()`` (P7-01): for a
    SUCCESS this runs inside the work transaction, where ``now()`` would be the
    transaction start, earlier than the load's own ``started_at``.
    """
    facts = facts or {}
    cur = conn.execute(
        "UPDATE audit.load_log SET status = %s, rows_clean = %s, facts_inserted = %s, facts_updated = %s, "
        "facts_unchanged = %s, facts_stale = %s, dimension_counts = %s, error_message = %s, "
        "finished_at = clock_timestamp(), updated_at = clock_timestamp() "
        "WHERE load_id = %s AND status = 'RUNNING'",
        (
            status,
            rows_clean,
            facts.get("insert"),
            facts.get("update"),
            facts.get("unchanged"),
            facts.get("stale"),
            Jsonb(dimension_counts) if dimension_counts is not None else None,
            error_message[:MAX_ERROR_LENGTH] if error_message else None,
            load_id,
        ),
    )
    return cur.rowcount == 1


def load_status(conn: psycopg.Connection, load_id: int) -> str | None:
    row = conn.execute("SELECT status FROM audit.load_log WHERE load_id = %s", (load_id,)).fetchone()
    return row[0] if row else None


def insert_check_results(conn: psycopg.Connection, load_id: int, results: Iterable[LoadCheckResult]) -> None:
    """Insert one row per check result; ``checked_at`` is the actual time (P7-01)."""
    rows = [
        (load_id, r.code, r.name, r.severity, r.status, r.affected_count, Jsonb(_jsonable(r.details)))
        for r in results
    ]
    if not rows:
        return
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO audit.load_check_results "
            "(load_id, check_code, check_name, severity, status, affected_count, details, checked_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, clock_timestamp())",
            rows,
        )


def _jsonable(details: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(details, default=str))


# ---------------------------------------------------------------------------
# Admission (P5-07, P5-16)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AdmissionRow:
    """One RUNNING or loadable batch from the admission snapshot (S3)."""

    batch_id: int
    status: str
    started_at: datetime | None
    at_or_below_watermark: bool


@dataclass(frozen=True)
class BatchInfo:
    """Facts about one requested batch (sql/load/10_describe_batch.sql)."""

    batch_id: int
    source_name: str
    status: str
    rows_valid: int | None
    loaded: bool


@dataclass(frozen=True)
class Decision:
    """What a load request may do.

    action: ``load``, ``nothing`` (nothing to load), ``already_loaded`` or ``refuse``.
    """

    action: str
    batch_id: int | None = None
    reprocess: bool = False
    message: str = ""


def admission_state(conn: psycopg.Connection, source_name: str) -> list[AdmissionRow]:
    """Run S3: one statement, one snapshot."""
    rows = conn.execute(_load_sql(load_spec.ADMISSION_SCRIPT), {"source_name": source_name}).fetchall()
    return [AdmissionRow(*row) for row in rows]


def describe_batch(conn: psycopg.Connection, batch_id: int) -> BatchInfo | None:
    """Used only to explain why ``--batch-id N`` is refused or already loaded."""
    row = conn.execute(_load_sql(load_spec.DESCRIBE_BATCH_SCRIPT), {"batch_id": batch_id}).fetchone()
    return BatchInfo(*row) if row else None


def resolve_request(
    rows: Sequence[AdmissionRow],
    *,
    source_name: str,
    watermark_batch_id: int | None,
    requested_batch_id: int | None = None,
    reprocess: bool = False,
    described: BatchInfo | None = None,
) -> Decision:
    """Decide a load request from the admission rows alone (pure function).

    Rules (docs/etl_strategy.md, P5-07): batches load in strict ascending
    order; only the lowest RUNNING-or-loadable batch above the watermark may
    load, and only when it is SUCCESS; nothing is ever skipped. ``described``
    is needed only when ``requested_batch_id`` is not among ``rows``.
    """
    anomalies = [r for r in rows if r.at_or_below_watermark]
    above = [r for r in rows if not r.at_or_below_watermark]

    if reprocess:
        if requested_batch_id is None:
            return Decision("refuse", message="--reprocess requires --batch-id")
        if watermark_batch_id is None:
            return Decision("refuse", requested_batch_id,
                            message=f"Nothing has been loaded for source {source_name!r}; nothing to reprocess")
        if requested_batch_id != watermark_batch_id:
            return Decision("refuse", requested_batch_id, message=(
                f"Only the latest loaded batch ({watermark_batch_id}) can be reprocessed, not {requested_batch_id}"
            ))
        if anomalies:
            return Decision("refuse", requested_batch_id, message=_anomaly_message(anomalies, watermark_batch_id))
        return Decision("load", requested_batch_id, reprocess=True,
                        message=f"Reprocessing the latest loaded batch {requested_batch_id}")

    if anomalies:
        return Decision("refuse", requested_batch_id, message=_anomaly_message(anomalies, watermark_batch_id))

    if requested_batch_id is None:
        if not above:
            return Decision("nothing", message=f"Nothing to load for source {source_name!r}")
        first = above[0]
        if first.status != "SUCCESS":
            return Decision("refuse", first.batch_id, message=_running_message(first))
        return Decision("load", first.batch_id, message=f"Loading batch {first.batch_id}")

    requested = next((r for r in rows if r.batch_id == requested_batch_id), None)
    if requested is None:
        if described is None:
            return Decision("refuse", requested_batch_id, message=f"Batch {requested_batch_id} does not exist")
        if described.source_name != source_name:
            return Decision("refuse", requested_batch_id, message=(
                f"Batch {requested_batch_id} belongs to source {described.source_name!r}, not {source_name!r}"
            ))
        if described.loaded:
            return Decision("already_loaded", requested_batch_id,
                            message=f"Batch {requested_batch_id} is already loaded; nothing to do")
        if described.status != "SUCCESS":
            return Decision("refuse", requested_batch_id, message=(
                f"Batch {requested_batch_id} has status {described.status}; only SUCCESS batches can be loaded"
            ))
        return Decision("refuse", requested_batch_id,
                        message=f"Batch {requested_batch_id} is not in the admission state; retry")
    if requested.status != "SUCCESS":
        return Decision("refuse", requested_batch_id, message=_running_message(requested))
    first = above[0]
    if first.batch_id != requested_batch_id:
        return Decision("refuse", requested_batch_id, message=(
            f"Batch {requested_batch_id} is not next: batch {first.batch_id} ({first.status}) must be loaded first; "
            "batches load in ascending order and are never skipped"
        ))
    return Decision("load", requested_batch_id, message=f"Loading batch {requested_batch_id}")


def _anomaly_message(anomalies: Sequence[AdmissionRow], watermark_batch_id: int | None) -> str:
    listed = ", ".join(f"{r.batch_id} ({r.status})" for r in anomalies)
    return (
        f"Anomaly: batch(es) {listed} are at or below the watermark ({watermark_batch_id}) but not loaded; "
        "investigate before loading"
    )


def _running_message(row: AdmissionRow) -> str:
    return (
        f"Batch {row.batch_id} is still RUNNING (started {row.started_at}) and no extraction holds the lock, "
        "so it is orphaned; run python -m src.etl.extract_stage (it marks abandoned batches FAILED), then retry"
    )


# ---------------------------------------------------------------------------
# --list (read-only, no locks)
# ---------------------------------------------------------------------------

_LIST_SQL = """
SELECT b.batch_id, b.status, b.rows_valid, b.started_at,
       l.load_id, l.status, l.reprocess, l.finished_at,
       (b.batch_id = w.last_loaded_batch_id) AS is_watermark
FROM audit.batch_log AS b
LEFT JOIN LATERAL (
    SELECT load_id, status, reprocess, finished_at FROM audit.load_log
    WHERE batch_id = b.batch_id ORDER BY load_id DESC LIMIT 1
) AS l ON true
LEFT JOIN audit.watermark AS w ON w.source_name = b.source_name
WHERE b.source_name = %s
ORDER BY b.batch_id
"""


def list_batches(conn: psycopg.Connection, source_name: str) -> list[tuple]:
    """Batches of a source with their latest load attempt (read-only)."""
    return conn.execute(_LIST_SQL, (source_name,)).fetchall()


def watermark(conn: psycopg.Connection, source_name: str) -> tuple | None:
    """(last_loaded_batch_id, last_load_id, last_order_date) or None (read-only)."""
    return conn.execute(
        "SELECT last_loaded_batch_id, last_load_id, last_order_date FROM audit.watermark WHERE source_name = %s",
        (source_name,),
    ).fetchone()


def _load_sql(name: str) -> str:
    return (load_spec.LOAD_DIR / name).read_text(encoding="utf-8")
