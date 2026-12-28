"""Full-history reconciliation of the warehouse (Phase 6, decision P6-03). Read-only.

Checks the current state of ``warehouse.fact_sales`` against the clean staging
rows of every successfully loaded batch of the source, across all batches and
UPSERT history:

    H01 missing facts            every eligible Row ID has a current fact
    H02 extra facts              no fact for a Row ID that no loaded batch delivered
    H03 lineage                  each fact's batch_id is a loaded batch that delivered the Row ID
    H04 fact values              each fact equals the clean row of its recorded batch
    H05 latest version           no later loaded batch holds different values for the Row ID
    H06 dimension references     no Unknown (-1) or dangling dimension or date key
    H07 measure identities       the approved measure definitions hold on every fact
    H08 totals                   information only
    H09 baseline (--expect-baseline)  totals equal the documented raw-file baseline

"Eligible Row IDs" are the DISTINCT Row IDs of the loaded batches' clean rows,
so an earlier version of a Row ID is history, never a missing fact.

Read-only by construction: one ``REPEATABLE READ READ ONLY`` transaction (a
single consistent snapshot; PostgreSQL rejects any write), ended by ROLLBACK.
No advisory lock is taken and no lock_timeout is changed, so a running load or
extraction is never blocked or affected. At the end the command checks that the
transaction was never assigned a transaction id (``pg_current_xact_id_if_assigned()``
is NULL), which PostgreSQL does only for transactions that write.

Usage (from the project root)::

    python -m src.etl.reconcile_warehouse                    # main database
    python -m src.etl.reconcile_warehouse --expect-baseline  # also compare with business_requirements.md §4
    python -m src.etl.reconcile_warehouse --test             # TEST_DB_* settings

Exit codes: 0 all checks passed; 1 configuration error; 2 cannot connect;
3 a reconciliation check failed; 4 unexpected error.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import traceback
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg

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
from src.database.connection import DatabaseConnectionError, get_connection
from src.etl.source_spec import SOURCE_NAME
from src.etl.validation import check_status
from src.logging_config import configure_logging

logger = logging.getLogger(__name__)

RECONCILE_DIR = PROJECT_ROOT / "sql" / "reconcile"
DEFAULT_LOG_FILE = PROJECT_ROOT / "logs" / "reconcile_warehouse.log"
EXIT_OK, EXIT_CONFIG, EXIT_CONNECT, EXIT_MISMATCH, EXIT_UNEXPECTED = 0, 1, 2, 3, 4


@dataclass(frozen=True)
class ReconcileCheck:
    name: str
    severity: str  # BLOCKING or INFO
    script: str


RECONCILE_CHECKS: dict[str, ReconcileCheck] = {
    "H01": ReconcileCheck("Every eligible Row ID has a current fact", "BLOCKING", "h01_missing_facts.sql"),
    "H02": ReconcileCheck("No fact for a Row ID outside the loaded batches", "BLOCKING", "h02_extra_facts.sql"),
    "H03": ReconcileCheck("Fact lineage points at a loaded batch that delivered the Row ID", "BLOCKING",
                          "h03_lineage.sql"),
    "H04": ReconcileCheck("Fact values equal the clean row of their recorded batch", "BLOCKING",
                          "h04_fact_values.sql"),
    "H05": ReconcileCheck("Facts reflect the latest loaded version of their Row ID", "BLOCKING",
                          "h05_latest_version.sql"),
    "H06": ReconcileCheck("Dimension and date references are complete", "BLOCKING",
                          "h06_dimension_references.sql"),
    "H07": ReconcileCheck("Approved measure identities hold", "BLOCKING", "h07_measure_identities.sql"),
    "H08": ReconcileCheck("Warehouse totals", "INFO", "h08_totals.sql"),
    "H09": ReconcileCheck("Totals equal the documented raw-file baseline", "BLOCKING", "h09_baseline.sql"),
}
CORE_CHECKS: tuple[str, ...] = ("H01", "H02", "H03", "H04", "H05", "H06", "H07", "H08")
BASELINE_CHECK = "H09"

# Raw-file baseline: business_requirements.md §4 (exact values; the Phase 4 B04
# and Phase 5 real-file results). Compared exactly by H09.
BASELINE: dict[str, Decimal] = {
    "rows": Decimal("9994"),
    "orders": Decimal("5009"),
    "sales": Decimal("2297200.8603"),
    "profit": Decimal("286397.0217"),
    "quantity": Decimal("37873"),
    "gross_sales": Decimal("2863935.0400"),
    "discount": Decimal("566734.1797"),
    "cost": Decimal("2010803.8386"),
    "average_order_value": Decimal("458.61"),
}


@dataclass
class ReconcileResult:
    """One check's outcome."""

    code: str
    affected_count: int
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return RECONCILE_CHECKS[self.code].name

    @property
    def severity(self) -> str:
        return RECONCILE_CHECKS[self.code].severity

    @property
    def status(self) -> str:
        return check_status(self.severity, self.affected_count)

    @property
    def failed(self) -> bool:
        return self.status == "FAIL"


@dataclass
class ReconcileReport:
    """All results of one run, plus the read-only evidence."""

    results: list[ReconcileResult]
    source_name: str
    wrote_nothing: bool  # no transaction id was ever assigned

    @property
    def passed(self) -> bool:
        return not any(r.failed for r in self.results) and self.wrote_nothing

    @property
    def exit_code(self) -> int:
        return EXIT_OK if self.passed else EXIT_MISMATCH


def _sql(code: str) -> str:
    return (RECONCILE_DIR / RECONCILE_CHECKS[code].script).read_text(encoding="utf-8")


def _run_checks(conn: psycopg.Connection, codes: Iterable[str], params: Mapping[str, Any]) -> list[ReconcileResult]:
    results: list[ReconcileResult] = []
    for code in codes:
        text = _sql(code)
        used = {key: value for key, value in params.items() if f"%({key})s" in text}
        affected, details = conn.execute(text, used or None).fetchone()
        results.append(ReconcileResult(code, int(affected), details or {}))
    return results


def run_reconciliation(
    config: DatabaseConfig,
    *,
    source_name: str = SOURCE_NAME,
    expect_baseline: bool = False,
    after_checks: Callable[[psycopg.Connection], None] | None = None,
) -> ReconcileReport:
    """Run the checks in one read-only snapshot and roll it back.

    ``after_checks`` (tests only) is called inside the transaction after the
    checks, before the read-only evidence is taken.

    Raises:
        DatabaseConnectionError: the connection cannot be opened.
        psycopg.Error: unexpected database error (e.g. tables missing).
    """
    conn = get_connection(config)
    try:
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        conn.read_only = True
        codes = CORE_CHECKS + ((BASELINE_CHECK,) if expect_baseline else ())
        params: dict[str, Any] = {"source_name": source_name, **BASELINE}
        results = _run_checks(conn, codes, params)
        if after_checks is not None:
            after_checks(conn)
        wrote_nothing = conn.execute("SELECT pg_current_xact_id_if_assigned() IS NULL").fetchone()[0]
        return ReconcileReport(results, source_name, bool(wrote_nothing))
    finally:
        try:
            conn.rollback()
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _clean(message: str, config: DatabaseConfig | None) -> str:
    text = " ".join(str(message).split())
    if config is not None and config.password:
        text = text.replace(config.password, "***")
    return text


def _log_report(report: ReconcileReport) -> None:
    for r in report.results:
        level = logging.ERROR if r.failed else logging.INFO
        details = json.dumps(r.details, default=str, separators=(",", ":"))
        if len(details) > 600:
            details = details[:600] + "..."
        logger.log(level, "%s %-4s %-8s affected=%-6s %s | %s", r.code, r.status, r.severity, r.affected_count,
                   r.name, details)
    if not report.wrote_nothing:
        logger.error("Read-only evidence failed: a transaction id was assigned")
    if report.passed:
        logger.info("Reconciliation PASSED for source %r (%d checks; read-only, no transaction id assigned)",
                    report.source_name, len(report.results))
    else:
        failed = [r.code for r in report.results if r.failed]
        logger.error("Reconciliation FAILED for source %r: %s", report.source_name, ", ".join(failed) or "read-only")


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point. Returns a process exit code (see module docstring)."""
    parser = argparse.ArgumentParser(description="Read-only full-history reconciliation of the warehouse.")
    parser.add_argument("--test", action="store_true", help="Use the test database (TEST_DB_* settings)")
    parser.add_argument("--expect-baseline", action="store_true",
                        help="Also require the totals of business_requirements.md section 4 (full raw file loaded)")
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE, help="Path to the .env file")
    parser.add_argument("--log-file", type=Path, default=DEFAULT_LOG_FILE, help="Rotating log file")
    args = parser.parse_args(argv)

    try:
        configure_logging(load_log_level(args.env_file), args.log_file)
    except ConfigurationError as exc:
        configure_logging("INFO", args.log_file)
        logger.error("Configuration error: %s", exc)
        return EXIT_CONFIG
    try:
        config = load_database_config(prefix=TEST_PREFIX if args.test else DEFAULT_PREFIX, env_file=args.env_file)
    except ConfigurationError as exc:
        logger.error("Configuration error: %s", exc)
        return EXIT_CONFIG

    logger.info("Reconciling source %r in %s (read-only%s)", SOURCE_NAME, config.safe_target,
                ", with baseline" if args.expect_baseline else "")
    try:
        report = run_reconciliation(config, source_name=SOURCE_NAME, expect_baseline=args.expect_baseline)
    except DatabaseConnectionError as exc:
        logger.error("%s", exc)
        return EXIT_CONNECT
    except Exception as exc:  # e.g. the load tables are missing: run init_db first
        logger.error("Unexpected error: %s", _clean(f"{type(exc).__name__}: {exc}", config))
        text = "".join(traceback.format_exception(exc))
        if config.password:
            text = text.replace(config.password, "***")
        logger.debug("Traceback:\n%s", text)
        return EXIT_UNEXPECTED
    _log_report(report)
    return report.exit_code


if __name__ == "__main__":
    sys.exit(main())
