"""Phase 11 (G9): read-only health check of the TEST database before running the test suite.

Usage::

    python -m src.database.check_test_database          # always the TEST_DB_* database

It never changes anything (one read-only transaction, rolled back) and never cleans up.
It reports:

* whether the schema matches (the ``verify_schema`` checks);
* leftover test data: batches, loads, watermarks and quality rows of test sources
  (names starting with ``t5_``, which the test fixtures remove after every test);
* unexpected state: RUNNING batches or loads (an interrupted run), sources other than
  test sources that hold staging rows, and the staging volume (large leftovers make the
  Phase 9 planner-estimate test less stable);
* whether the real-file tests can run: the raw CSV is present and its SHA-256 matches.

Verdict and exit code: 0 ``CLEAN``; 4 ``REVIEW`` (leftovers or unexpected state found; the
suite may still run, see docs/operations.md "Test database reset"); 3 schema mismatch
(run ``python -m src.database.init_db --test``); 1 configuration error (including an unsafe
TEST_DB_NAME); 2 database unavailable; 5 database error.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path

import psycopg

from src.database.config import (
    DEFAULT_ENV_FILE,
    PROJECT_ROOT,
    TEST_PREFIX,
    ConfigurationError,
    DatabaseConfig,
    load_database_config,
    load_log_level,
)
from src.database.connection import DatabaseConnectionError, database_connection
from src.database.verify_schema import verify_etl, verify_load, verify_quality, verify_warehouse
from src.etl.source_spec import DEFAULT_SOURCE_FILE
from src.logging_config import configure_logging

logger = logging.getLogger(__name__)

DEFAULT_LOG_FILE = PROJECT_ROOT / "logs" / "check_test_database.log"
TEST_SOURCE_PREFIX = "t5_"  # the prefix the integration fixtures give their own sources
STAGING_WARN_ROWS = 100_000

EXIT_CLEAN, EXIT_CONFIG, EXIT_CONNECT, EXIT_SCHEMA, EXIT_REVIEW, EXIT_DB_ERROR = 0, 1, 2, 3, 4, 5

_COUNTS = {
    "test-source batches": "SELECT count(*) FROM audit.batch_log WHERE starts_with(source_name, %(p)s)",
    "test-source loads": ("SELECT count(*) FROM audit.load_log l JOIN audit.batch_log b USING (batch_id) "
                          "WHERE starts_with(b.source_name, %(p)s)"),
    "test-source watermarks": "SELECT count(*) FROM audit.watermark WHERE starts_with(source_name, %(p)s)",
    "test-source quality runs": "SELECT count(*) FROM audit.quality_run WHERE starts_with(source_name, %(p)s)",
    "test-source baselines": "SELECT count(*) FROM audit.quality_baseline WHERE starts_with(source_name, %(p)s)",
    "RUNNING batches": "SELECT count(*) FROM audit.batch_log WHERE status = 'RUNNING'",
    "RUNNING loads": "SELECT count(*) FROM audit.load_log WHERE status = 'RUNNING'",
}
_STAGING_BY_SOURCE = """
SELECT b.source_name, count(DISTINCT b.batch_id), count(*)
  FROM staging.stg_sales_raw r JOIN audit.batch_log b USING (batch_id)
 GROUP BY b.source_name ORDER BY 3 DESC, 1
"""


@dataclass
class HealthReport:
    target: str
    schema_problems: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    staging_by_source: list[tuple[str, int, int]] = field(default_factory=list)
    real_file: str = ""
    real_file_ok: bool = False
    findings: list[str] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        if self.schema_problems:
            return EXIT_SCHEMA
        return EXIT_REVIEW if self.findings else EXIT_CLEAN

    @property
    def verdict(self) -> str:
        return {EXIT_CLEAN: "CLEAN", EXIT_REVIEW: "REVIEW", EXIT_SCHEMA: "SCHEMA MISMATCH"}[self.exit_code]


def real_file_status(path: Path = DEFAULT_SOURCE_FILE) -> tuple[bool, str]:
    sidecar = path.with_name(path.name + ".sha256")
    if not path.is_file():
        return False, f"absent at {path.as_posix()}: real-file tests will be SKIPPED (synthetic tests still run)"
    if not sidecar.is_file():
        return False, f"present, but {sidecar.name} is missing: real-file tests will FAIL their checksum check"
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    expected = sidecar.read_text(encoding="utf-8").split()[0].lower()
    if digest != expected:
        return False, "present but CHANGED (SHA-256 mismatch): real-file tests will FAIL, not skip"
    return True, "present, SHA-256 matches: real-file tests will run"


def check(config: DatabaseConfig, *, real_file: Path = DEFAULT_SOURCE_FILE) -> HealthReport:
    """Collect the report in one read-only transaction (rolled back)."""
    report = HealthReport(config.safe_target)
    with database_connection(config) as conn:
        conn.rollback()
        conn.read_only = True
        report.schema_problems = verify_warehouse(conn) + verify_etl(conn) + verify_load(conn) + verify_quality(conn)
        if not report.schema_problems:
            for label, query in _COUNTS.items():
                report.counts[label] = conn.execute(query, {"p": TEST_SOURCE_PREFIX}).fetchone()[0]
            report.staging_by_source = [tuple(row) for row in conn.execute(_STAGING_BY_SOURCE)]
            report.counts["staging rows (raw)"] = conn.execute(
                "SELECT count(*) FROM staging.stg_sales_raw").fetchone()[0]
            report.counts["staging rows (clean)"] = conn.execute(
                "SELECT count(*) FROM staging.stg_sales_clean").fetchone()[0]
            report.counts["warehouse facts"] = conn.execute("SELECT count(*) FROM warehouse.fact_sales").fetchone()[0]
        conn.rollback()
    report.real_file_ok, report.real_file = real_file_status(real_file)

    for label in ("test-source batches", "test-source loads", "test-source watermarks", "test-source quality runs",
                  "test-source baselines"):
        if report.counts.get(label):
            report.findings.append(f"{report.counts[label]} leftover {label} (fixtures normally remove them; "
                                   "an interrupted test run leaves them)")
    for label in ("RUNNING batches", "RUNNING loads"):
        if report.counts.get(label):
            report.findings.append(f"{report.counts[label]} {label}: an interrupted run, or one still in progress")
    others = [(s, b, r) for s, b, r in report.staging_by_source if not s.startswith(TEST_SOURCE_PREFIX)]
    for source, batches, rows in others:
        report.findings.append(f"source {source!r} holds {rows} staging rows in {batches} batch(es) "
                               "(from a manual or pipeline run against the test database)")
    if report.counts.get("staging rows (raw)", 0) > STAGING_WARN_ROWS:
        report.findings.append(f"{report.counts['staging rows (raw)']} staging rows (> {STAGING_WARN_ROWS}): the "
                               "Phase 9 planner-estimate test is more likely to be unstable")
    return report


def log_report(report: HealthReport) -> None:
    logger.info("Test database health check of %s (read-only, nothing changed)", report.target)
    for problem in report.schema_problems:
        logger.error("Schema MISMATCH: %s", problem)
    for label, value in report.counts.items():
        logger.info("  %-26s %d", label, value)
    for source, batches, rows in report.staging_by_source:
        logger.info("  staging source %-20r %d batch(es), %d row(s)", source, batches, rows)
    logger.info("  real file: %s", report.real_file)
    for finding in report.findings:
        logger.warning("REVIEW: %s", finding)
    real = "can run" if report.real_file_ok else "will not run as-is"
    safe = {EXIT_CLEAN: "the full suite can run safely", EXIT_REVIEW: "the suite can run; review the findings "
            "(reset procedure: docs/operations.md)", EXIT_SCHEMA: "run python -m src.database.init_db --test first"}
    (logger.info if report.exit_code == EXIT_CLEAN else logger.warning)(
        "Verdict: %s - %s; real-file tests %s", report.verdict, safe[report.exit_code], real)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only health check of the TEST database (TEST_DB_* settings).")
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE, help="Path to the .env file")
    parser.add_argument("--log-file", type=Path, default=DEFAULT_LOG_FILE, help="Rotating log file")
    args = parser.parse_args(argv)
    try:
        configure_logging(load_log_level(args.env_file), args.log_file)
        config = load_database_config(prefix=TEST_PREFIX, env_file=args.env_file)  # *_test, never DB_NAME
    except ConfigurationError as exc:
        configure_logging("INFO", args.log_file)
        logger.error("Configuration error: %s", exc)
        return EXIT_CONFIG
    try:
        report = check(config)
    except DatabaseConnectionError as exc:
        logger.error("%s", exc)
        return EXIT_CONNECT
    except psycopg.Error as exc:
        logger.error("Database error during the health check: %s", " ".join(str(exc).split()))
        return EXIT_DB_ERROR
    log_report(report)
    return report.exit_code


if __name__ == "__main__":
    sys.exit(main())
