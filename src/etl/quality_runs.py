"""Recording of reconciliation runs and trusted baselines (Phase 8, P8-05 and Step 8).

Two writers, both insert-only and both serialised by one table lock:

* ``record_run`` (``reconcile_warehouse --record``): after the read-only
  reconciliation snapshot has been rolled back, on a separate connection and in
  one transaction, inserts one ``audit.quality_run`` row for the completed run
  (exit 0 or 3, decision D2). For a run that passed (exit 0) it also inserts an
  ``automatic`` baseline when the run's state (fingerprint version, fingerprint
  and SUCCESS load count) differs from the source's latest baseline and no
  newer baseline exists.
* ``accept_run`` (``accept_quality_baseline``): the only way to trust a failed
  H14 result. Inserts an ``accepted`` baseline for the latest recorded run of
  the source when its H14 failed, every other blocking check passed, the
  snapshot was verified read-only, the run is not already accepted and a reason
  is given.

Locking: both take ``LOCK audit.quality_baseline IN SHARE ROW EXCLUSIVE MODE``
first (the mode conflicts with itself, so writers run one at a time and the
"latest baseline" or "latest run" they read cannot change before they insert);
acceptance then also takes ``SHARE`` on ``audit.quality_run`` so no run can be
recorded while it decides. Same lock order in both, so they cannot deadlock.
Each transaction sets ``lock_timeout`` (5 s) and ``statement_timeout`` (30 s).
Values are copied from the run row by ``INSERT ... SELECT``; the composite
foreign key and the CHECK constraints of sql/ddl/quality guard them again.
No row is ever updated or deleted.
"""
from __future__ import annotations

import getpass
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from src.database.config import DatabaseConfig
from src.database.connection import get_connection

LOCK_TIMEOUT = "5s"
STATEMENT_TIMEOUT = "30s"

_SET_TIMEOUTS = (
    f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'",
    f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'",
)
_LOCK_BASELINES = "LOCK TABLE audit.quality_baseline IN SHARE ROW EXCLUSIVE MODE"
_LOCK_RUNS = "LOCK TABLE audit.quality_run IN SHARE MODE"

_RUN_COLUMNS = (
    "source_name", "snapshot_started_at", "checks_finished_at", "expect_baseline", "passed", "exit_code",
    "read_only_verified", "success_load_count", "max_success_load_id", "db_snapshot", "fingerprint_version",
    "observed_fingerprint", "fingerprint_tables", "results", "h14_status", "h14_outcome", "compared_baseline_id",
)
INSERT_RUN = (
    f"INSERT INTO audit.quality_run ({', '.join(_RUN_COLUMNS)}) "
    f"VALUES ({', '.join(['%s'] * len(_RUN_COLUMNS))}) RETURNING run_id"
)
LATEST_BASELINE = """
SELECT baseline_id, fingerprint_version, fingerprint, success_load_count, effective_snapshot_at
FROM audit.quality_baseline
WHERE source_name = %s
ORDER BY effective_snapshot_at DESC, baseline_id DESC
LIMIT 1
"""
_BASELINE_FROM_RUN = """
INSERT INTO audit.quality_baseline (
    run_id, source_name, effective_snapshot_at, fingerprint_version, fingerprint, fingerprint_tables,
    success_load_count, run_passed, run_h14_status, kind, accepted_by, accepted_db_user, reason, accepted_at)
SELECT r.run_id, r.source_name, r.snapshot_started_at, r.fingerprint_version, r.observed_fingerprint,
       r.fingerprint_tables, r.success_load_count, r.passed, r.h14_status, %s, %s, {db_user}, %s, {accepted_at}
FROM audit.quality_run AS r
WHERE r.run_id = %s
RETURNING baseline_id
"""
INSERT_AUTOMATIC_BASELINE = _BASELINE_FROM_RUN.format(db_user="NULL", accepted_at="NULL")
INSERT_ACCEPTED_BASELINE = _BASELINE_FROM_RUN.format(db_user="current_user", accepted_at="now()")
RUN_FOR_ACCEPTANCE = """
SELECT run_id, source_name, passed, read_only_verified, h14_status, h14_outcome, results
FROM audit.quality_run
WHERE run_id = %s
"""
LATEST_RUN = """
SELECT run_id FROM audit.quality_run
WHERE source_name = %s
ORDER BY snapshot_started_at DESC, run_id DESC
LIMIT 1
"""
BASELINE_OF_RUN = "SELECT baseline_id, kind FROM audit.quality_baseline WHERE run_id = %s ORDER BY baseline_id LIMIT 1"


@dataclass(frozen=True)
class RecordOutcome:
    run_id: int
    baseline_id: int | None  # automatic baseline added by this run
    note: str  # why a baseline was or was not added


@dataclass(frozen=True)
class AcceptOutcome:
    run_id: int
    baseline_id: int
    source_name: str
    h14_outcome: str


class AcceptanceRefused(Exception):
    """The run is not eligible for acceptance (exit 3 of accept_quality_baseline)."""


def results_json(report: Any) -> dict[str, Any]:
    """The ``results`` column: one entry per check code (contract of sql/ddl/quality/01)."""
    return {r.code: {"name": r.name, "severity": r.severity, "status": r.status,
                     "affected_count": r.affected_count, "details": r.details} for r in report.results}


def run_row(report: Any) -> dict[str, Any]:
    """Column values of the ``audit.quality_run`` row for a completed reconciliation."""
    results = results_json(report)
    if "H14" not in results:
        raise ValueError("the report has no H14 result; only a full reconciliation can be recorded")
    h14 = results["H14"]["details"]
    return {
        "source_name": report.source_name,
        "snapshot_started_at": report.snapshot_started_at,
        "checks_finished_at": report.checks_finished_at,
        "expect_baseline": report.expect_baseline,
        "passed": report.passed,
        "exit_code": report.exit_code,
        "read_only_verified": report.wrote_nothing,
        "success_load_count": h14["success_load_count"],
        "max_success_load_id": h14["max_success_load_id"],
        "db_snapshot": report.db_snapshot,
        "fingerprint_version": h14["fingerprint_version"],
        "observed_fingerprint": h14["fingerprint"],
        "fingerprint_tables": h14["fingerprint_tables"],
        "results": results,
        "h14_status": results["H14"]["status"],
        "h14_outcome": h14["outcome"],
        "compared_baseline_id": h14["compared_baseline_id"],
    }


def _begin(conn: psycopg.Connection, *locks: str) -> None:
    for statement in (*_SET_TIMEOUTS, *locks):
        conn.execute(statement)


def record_run(config: DatabaseConfig, report: Any) -> RecordOutcome:
    """Insert the run (and, for a passed run with a new state, an automatic baseline). One transaction."""
    row = run_row(report)
    values = [Jsonb(row[c]) if c in ("fingerprint_tables", "results") else row[c] for c in _RUN_COLUMNS]
    with get_connection(config, autocommit=True) as conn, conn.transaction():
        _begin(conn, _LOCK_BASELINES)
        run_id = conn.execute(INSERT_RUN, values).fetchone()[0]
        if row["exit_code"] != 0:
            return RecordOutcome(run_id, None, "the run did not pass, so it cannot become a baseline")
        latest = conn.execute(LATEST_BASELINE, (row["source_name"],)).fetchone()
        if latest is not None:
            _, version, fingerprint, loads, effective = latest
            if effective >= row["snapshot_started_at"]:
                return RecordOutcome(run_id, None, f"baseline {latest[0]} is at least as recent as this run")
            if (version, fingerprint, loads) == (row["fingerprint_version"], row["observed_fingerprint"],
                                                 row["success_load_count"]):
                return RecordOutcome(run_id, None, f"state unchanged since baseline {latest[0]}")
        baseline_id = conn.execute(INSERT_AUTOMATIC_BASELINE, ("automatic", None, None, run_id)).fetchone()[0]
        return RecordOutcome(run_id, baseline_id, "automatic baseline added")


def accept_run(
    config: DatabaseConfig,
    *,
    run_id: int,
    reason: str,
    source_name: str,
    accepted_by: str | None = None,
    before_insert: Callable[[psycopg.Connection], None] | None = None,
) -> AcceptOutcome:
    """Explicitly accept the failed H14 result of ``run_id`` as the source's trusted baseline.

    ``before_insert`` (tests only) runs inside the locked transaction just before the insert.

    Raises:
        AcceptanceRefused: the run is not eligible (nothing is written).
    """
    reason = (reason or "").strip()
    accepted_by = (accepted_by or "").strip() or getpass.getuser()
    if not reason:
        raise AcceptanceRefused("a non-empty --reason is required")
    if len(accepted_by) > 100:
        raise AcceptanceRefused("--accepted-by is longer than 100 characters")
    with get_connection(config, autocommit=True) as conn, conn.transaction():
        _begin(conn, _LOCK_BASELINES, _LOCK_RUNS)
        found = conn.execute(RUN_FOR_ACCEPTANCE, (run_id,)).fetchone()
        if found is None:
            raise AcceptanceRefused(f"quality run {run_id} does not exist")
        _, run_source, _, read_only, h14_status, h14_outcome, results = found
        if run_source != source_name:
            raise AcceptanceRefused(f"quality run {run_id} belongs to source {run_source!r}, not {source_name!r}")
        if h14_status != "FAIL":
            raise AcceptanceRefused(f"H14 passed in quality run {run_id} ({h14_outcome}); there is nothing to accept")
        others = sorted(code for code, entry in results.items()
                        if code != "H14" and entry["severity"] == "BLOCKING" and entry["status"] != "PASS")
        if others:
            raise AcceptanceRefused(f"quality run {run_id} also failed {', '.join(others)}; "
                                    "only a run whose sole failure is H14 can be accepted")
        if not read_only:
            raise AcceptanceRefused(f"quality run {run_id} was not verified read-only")
        latest = conn.execute(LATEST_RUN, (source_name,)).fetchone()[0]
        if latest != run_id:
            raise AcceptanceRefused(f"quality run {latest} is newer; only the latest recorded run can be accepted")
        existing = conn.execute(BASELINE_OF_RUN, (run_id,)).fetchone()
        if existing is not None:
            raise AcceptanceRefused(f"quality run {run_id} is already {existing[1]} (baseline {existing[0]})")
        if before_insert is not None:
            before_insert(conn)
        baseline_id = conn.execute(INSERT_ACCEPTED_BASELINE, ("accepted", accepted_by, reason, run_id)).fetchone()[0]
        return AcceptOutcome(run_id, baseline_id, source_name, h14_outcome)
