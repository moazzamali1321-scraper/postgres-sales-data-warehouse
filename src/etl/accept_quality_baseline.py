"""Explicit, audited acceptance of a failed H14 result as the trusted baseline (Phase 8, Step 8).

A failed H14 result is never trusted automatically. After reviewing a detected
change, a person accepts it with this command; it inserts one ``accepted`` row
in ``audit.quality_baseline`` (insert-only) carrying the reason, the accepting
person (--accepted-by, default: the operating-system user) and the database
user. H14 then compares later runs with the accepted fingerprint, and the open
detection is resolved.

The run must be recorded (``reconcile_warehouse --record``), belong to the
source, be the latest recorded run of the source, have failed H14 while every
other blocking check passed, be verified read-only, and not be accepted already.
Locking and timeouts: see src/etl/quality_runs.py.

Usage (from the project root)::

    python -m src.etl.accept_quality_baseline --run-id 42 --reason "Manual fix of ticket 17 reviewed"
    python -m src.etl.accept_quality_baseline --run-id 42 --reason "..." --accepted-by "Umar" --test

Exit codes: 0 accepted; 1 configuration or argument error; 2 cannot connect;
3 refused (the run is not eligible; nothing written); 4 unexpected error
(e.g. tables missing: run init_db; or a lock wait timed out: retry).
"""
from __future__ import annotations

import argparse
import logging
import sys
import traceback
from pathlib import Path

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
from src.database.connection import DatabaseConnectionError
from src.etl.quality_runs import AcceptanceRefused, accept_run
from src.etl.source_spec import SOURCE_NAME
from src.logging_config import configure_logging

logger = logging.getLogger(__name__)

DEFAULT_LOG_FILE = PROJECT_ROOT / "logs" / "accept_quality_baseline.log"
EXIT_OK, EXIT_CONFIG, EXIT_CONNECT, EXIT_REFUSED, EXIT_UNEXPECTED = 0, 1, 2, 3, 4


def _clean(message: str, config: DatabaseConfig | None) -> str:
    text = " ".join(str(message).split())
    if config is not None and config.password:
        text = text.replace(config.password, "***")
    return text


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point. Returns a process exit code (see module docstring)."""
    parser = argparse.ArgumentParser(description="Accept a recorded failed H14 result as the trusted baseline.")
    parser.add_argument("--run-id", type=int, required=True, help="audit.quality_run.run_id to accept")
    parser.add_argument("--reason", required=True, help="Why the detected change is accepted (required)")
    parser.add_argument("--accepted-by", help="Who accepts it (default: the operating-system user)")
    parser.add_argument("--test", action="store_true", help="Use the test database (TEST_DB_* settings)")
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE, help="Path to the .env file")
    parser.add_argument("--log-file", type=Path, default=DEFAULT_LOG_FILE, help="Rotating log file")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse error (missing or bad argument)
        return EXIT_CONFIG if exc.code else EXIT_OK

    try:
        configure_logging(load_log_level(args.env_file), args.log_file)
    except ConfigurationError as exc:
        configure_logging("INFO", args.log_file)
        logger.error("Configuration error: %s", exc)
        return EXIT_CONFIG
    if not args.reason.strip():
        logger.error("Argument error: --reason must not be empty")
        return EXIT_CONFIG
    if args.run_id <= 0:
        logger.error("Argument error: --run-id must be a positive run id")
        return EXIT_CONFIG
    try:
        config = load_database_config(prefix=TEST_PREFIX if args.test else DEFAULT_PREFIX, env_file=args.env_file)
    except ConfigurationError as exc:
        logger.error("Configuration error: %s", exc)
        return EXIT_CONFIG

    logger.info("Accepting quality run %d of source %r in %s (writes one audit.quality_baseline row)",
                args.run_id, SOURCE_NAME, config.safe_target)
    try:
        outcome = accept_run(config, run_id=args.run_id, reason=args.reason, source_name=SOURCE_NAME,
                             accepted_by=args.accepted_by)
    except AcceptanceRefused as exc:
        logger.error("Acceptance REFUSED, nothing written: %s", exc)
        return EXIT_REFUSED
    except DatabaseConnectionError as exc:
        logger.error("%s", exc)
        return EXIT_CONNECT
    except Exception as exc:
        logger.error("Unexpected error, nothing written: %s", _clean(f"{type(exc).__name__}: {exc}", config))
        if isinstance(exc, psycopg.errors.UndefinedTable):
            logger.error("The Phase 8 quality tables are missing: run python -m src.database.init_db first")
        elif isinstance(exc, psycopg.errors.LockNotAvailable):
            logger.error("Another recording or acceptance holds the quality lock: retry shortly")
        text = "".join(traceback.format_exception(exc))
        if config.password:
            text = text.replace(config.password, "***")
        logger.debug("Traceback:\n%s", text)
        return EXIT_UNEXPECTED
    logger.info("Quality run %d ACCEPTED (H14 %s): trusted baseline %d added for source %r",
                outcome.run_id, outcome.h14_outcome, outcome.baseline_id, outcome.source_name)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
