"""Phase 10 command line: run one analytical report, read-only, and export it as CSV.

Usage::

    python -m src.analytics.run_report --list
    python -m src.analytics.run_report kpi/01_kpi_scorecard
    python -m src.analytics.run_report sales/01_monthly_trend --from 2017-01-01 --to 2017-12-31
    python -m src.analytics.run_report customers/02_customer_ranking --top-n 20 --csv reports/top_customers.csv
    python -m src.analytics.run_report regional/01_region_performance --test   # TEST_DB_* settings

Without ``--csv`` the CSV is written to standard output (log messages go to
standard error and to logs/run_report.log). The report runs in one
``REPEATABLE READ READ ONLY`` transaction that is rolled back; nothing is written
to the database.

Exit codes: 0 report written; 1 configuration error; 2 cannot connect (also
argparse usage errors); 4 unexpected error; 5 unknown report or invalid
parameter.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import psycopg

from src.analytics.reports import (
    DEFAULT_TOP_N,
    MAX_TOP_N,
    REPORTS,
    ReportError,
    build_params,
    get_report,
    run_report,
    write_csv,
    write_result_csv,
)
from src.database.config import (
    DEFAULT_ENV_FILE,
    DEFAULT_PREFIX,
    PROJECT_ROOT,
    TEST_PREFIX,
    ConfigurationError,
    load_database_config,
    load_log_level,
)
from src.database.connection import DatabaseConnectionError
from src.logging_config import configure_logging

logger = logging.getLogger(__name__)

DEFAULT_LOG_FILE = PROJECT_ROOT / "logs" / "run_report.log"

EXIT_OK, EXIT_CONFIG, EXIT_CONNECT, EXIT_UNEXPECTED, EXIT_INVALID = 0, 1, 2, 4, 5


def _list_reports() -> str:
    lines = [f"{len(REPORTS)} reports (name | requirements | parameters | title):"]
    for report in REPORTS.values():
        lines.append(f"  {report.name:40} {', '.join(report.requirements):34} "
                     f"{', '.join(report.parameters):24} {report.title}")
    return "\n".join(lines)


def _clean(message: str, password: str | None) -> str:
    text = " ".join(str(message).split())
    return text.replace(password, "***") if password else text


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point. Returns a process exit code (see module docstring)."""
    parser = argparse.ArgumentParser(description="Run one read-only analytical report and write it as CSV.")
    parser.add_argument("report", nargs="?", help="Report name, e.g. sales/01_monthly_trend (see --list)")
    parser.add_argument("--list", action="store_true", help="List the available reports and exit")
    parser.add_argument("--from", dest="date_from", help="First order date, inclusive (YYYY-MM-DD)")
    parser.add_argument("--to", dest="date_to", help="Last order date, inclusive (YYYY-MM-DD)")
    parser.add_argument("--top-n", dest="top_n",
                        help=f"Rows per ranking side, 1-{MAX_TOP_N} (ranking reports only; default {DEFAULT_TOP_N})")
    parser.add_argument("--csv", type=Path, help="Write the CSV to this file instead of standard output")
    parser.add_argument("--test", action="store_true", help="Use the test database (TEST_DB_* settings)")
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE, help="Path to the .env file")
    parser.add_argument("--log-file", type=Path, default=DEFAULT_LOG_FILE, help="Rotating log file")
    args = parser.parse_args(argv)

    if args.list:
        print(_list_reports())
        return EXIT_OK
    try:
        configure_logging(load_log_level(args.env_file), args.log_file)
    except ConfigurationError as exc:
        configure_logging("INFO", args.log_file)
        logger.error("Configuration error: %s", exc)
        return EXIT_CONFIG
    if not args.report:
        logger.error("No report given. Use --list to see the reports.")
        return EXIT_INVALID
    params = {"date_from": args.date_from, "date_to": args.date_to, "top_n": args.top_n}
    try:  # validate before connecting
        report = get_report(args.report)
        build_params(report, params)
    except ReportError as exc:
        logger.error("%s", exc)
        return EXIT_INVALID
    try:
        config = load_database_config(prefix=TEST_PREFIX if args.test else DEFAULT_PREFIX, env_file=args.env_file)
    except ConfigurationError as exc:
        logger.error("Configuration error: %s", exc)
        return EXIT_CONFIG

    logger.info("Running report %s (%s) on %s, read-only", report.name, report.title, config.safe_target)
    try:
        result = run_report(config, report.name, params)
    except DatabaseConnectionError as exc:
        logger.error("%s", exc)
        return EXIT_CONNECT
    except Exception as exc:
        logger.error("Unexpected error: %s", _clean(f"{type(exc).__name__}: {exc}", config.password))
        if isinstance(exc, psycopg.errors.UndefinedTable):
            logger.error("A warehouse table is missing: run python -m src.database.init_db first")
        return EXIT_UNEXPECTED
    if args.csv is not None:
        count = write_result_csv(result, args.csv)
        logger.info("Report %s: %d row(s) written to %s", report.name, count, args.csv)
    else:
        count = write_csv(result.columns, result.rows, sys.stdout)
        logger.info("Report %s: %d row(s) written to standard output", report.name, count)
    if not result.wrote_nothing:  # cannot happen in a READ ONLY transaction; reported, never ignored
        logger.error("Report %s unexpectedly assigned a transaction id", report.name)
        return EXIT_UNEXPECTED
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
