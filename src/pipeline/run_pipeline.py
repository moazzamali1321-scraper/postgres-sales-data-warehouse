"""Phase 11: run the complete pipeline with one command, reusing the existing steps.

Usage::

    python -m src.pipeline.run_pipeline --help
    python -m src.pipeline.run_pipeline --dry-run                  # plan only: no connection, nothing executed
    python -m src.pipeline.run_pipeline                            # main database, default source file
    python -m src.pipeline.run_pipeline --test                     # TEST_DB_* database (must end with _test)
    python -m src.pipeline.run_pipeline --file data/raw/superstore_raw.csv
    python -m src.pipeline.run_pipeline --expect-baseline          # also check H09 against the documented baseline
    python -m src.pipeline.run_pipeline --record                   # opt-in: record the quality run (Phase 8)
    python -m src.pipeline.run_pipeline --report kpi/01_kpi_scorecard --report sales/01_monthly_trend

Stages, in order; each starts only after the previous one succeeded:

1. ``connection``  connect and read the server version (``check_connection.run_checks``).
2. ``schema``      read-only schema verification (the ``verify_schema`` checks). The pipeline
                   NEVER creates or upgrades the database: run ``python -m src.database.init_db``.
3. ``extract``     ``run_extract`` (SHA-256 skip, locks, all F/R/B/W/I checks unchanged).
                   SKIPPED (identical file already loaded) means "no new data", not failure.
4. ``load``        ``run_load`` (ordered batches, watermark, L01-L10 unchanged).
                   NOTHING / ALREADY_LOADED means "no new data", not failure.
5. ``reconcile``   ``run_reconciliation`` (H01-H14, read-only; H09 with ``--expect-baseline``).
6. ``record``      only with ``--record``: ``record_run`` writes the quality run (and, as in
                   Phase 8, may add an *automatic* baseline). A failed reconciliation is
                   recorded too, as ``reconcile_warehouse --record`` does. The pipeline never
                   ACCEPTS a baseline: that stays ``python -m src.etl.accept_quality_baseline``.
7. ``reports``     only with ``--report NAME``: registered reports (``src/analytics``), each in a
                   read-only transaction, exported to ``reports/<run_id>/<area>__<report>.csv``.
8. summary         one log line and one JSON line in ``logs/pipeline_runs.jsonl``.

Exit codes of this command (the existing commands keep their own codes):

==  ============================================================================
0   success, including "no new data" (extract SKIPPED / load NOTHING)
1   configuration or option error (invalid .env, unsafe test database, unknown report)
2   database unavailable (server or Docker container not running, wrong credentials)
3   schema verification failed: run ``python -m src.database.init_db`` first
4   extraction failed (blocking check or unexpected extraction error)
5   load failed or refused
6   reconciliation failed (a check failed or the read-only evidence failed)
7   locked or retryable: another extraction/load is running; try again later
8   reconciliation passed, but ``--record`` could not record the quality run
9   a report could not be exported
10  internal error in the pipeline itself
==  ============================================================================
"""

from __future__ import annotations

import argparse
import json
import logging
import secrets
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg

from src.analytics.reports import ReportError, get_report, run_report, write_result_csv
from src.database.check_connection import run_checks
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
from src.database.connection import DatabaseConnectionError, database_connection
from src.database.verify_schema import verify_etl, verify_load, verify_quality, verify_warehouse
from src.etl import extract_stage, reconcile_warehouse
from src.etl.extract_stage import load_max_reject_pct, run_extract
from src.etl.load_warehouse import load_lookback_days, run_load
from src.etl.quality_runs import record_run
from src.etl.reconcile_warehouse import h14_outcome, run_reconciliation
from src.etl.source_spec import DEFAULT_SOURCE_FILE
from src.logging_config import configure_logging

logger = logging.getLogger(__name__)

DEFAULT_LOG_FILE = PROJECT_ROOT / "logs" / "pipeline.log"
DEFAULT_RUNS_FILE = PROJECT_ROOT / "logs" / "pipeline_runs.jsonl"
DEFAULT_REPORTS_ROOT = PROJECT_ROOT / "reports"

EXIT_OK = 0
EXIT_CONFIG = 1
EXIT_CONNECT = 2
EXIT_SCHEMA = 3
EXIT_EXTRACT = 4
EXIT_LOAD = 5
EXIT_RECONCILE = 6
EXIT_RETRY = 7
EXIT_RECORD = 8
EXIT_REPORT = 9
EXIT_INTERNAL = 10

EXIT_CODES: dict[int, str] = {
    EXIT_OK: "success (including no new data)",
    EXIT_CONFIG: "configuration or option error",
    EXIT_CONNECT: "database unavailable",
    EXIT_SCHEMA: "schema verification failed (run init_db)",
    EXIT_EXTRACT: "extraction failed",
    EXIT_LOAD: "load failed or refused",
    EXIT_RECONCILE: "reconciliation failed",
    EXIT_RETRY: "locked or retryable: try again later",
    EXIT_RECORD: "quality run could not be recorded",
    EXIT_REPORT: "report export failed",
    EXIT_INTERNAL: "internal pipeline error",
}

STAGES = ("connection", "schema", "extract", "load", "reconcile", "record", "reports")

# Stage statuses: OK / PASSED / RECORDED / EXPORTED = done; SKIPPED / NOTHING = done, no new data;
# FAILED / LOCKED / RETRY = stopped here; NOT_RUN = not reached; NOT_REQUESTED = option not given.
NO_NEW_DATA = frozenset({"SKIPPED", "NOTHING"})

DOCKER_HINT = ("Is PostgreSQL running? With the Docker setup: docker start sales-warehouse-db "
               "(docs/operations.md, 'Docker and PostgreSQL startup').")


@dataclass(frozen=True)
class PipelineOptions:
    """What one run does. Report names must be registered (checked by :func:`validate_reports`)."""

    source_file: Path = DEFAULT_SOURCE_FILE
    expect_baseline: bool = False
    record: bool = False
    reports: tuple[str, ...] = ()
    reports_root: Path = DEFAULT_REPORTS_ROOT
    max_reject_pct: Decimal = Decimal(5)
    lookback_days: int = 7


@dataclass
class StageOutcome:
    stage: str
    status: str
    message: str = ""
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class PipelineResult:
    run_id: str
    target: str
    options: PipelineOptions
    stages: list[StageOutcome] = field(default_factory=list)
    exit_code: int = EXIT_OK
    batch_id: int | None = None
    load_ids: list[int] = field(default_factory=list)
    quality_run_id: int | None = None
    baseline_id: int | None = None
    h14: str | None = None
    report_files: list[str] = field(default_factory=list)
    started_at: str = ""
    finished_at: str = ""

    def stage(self, name: str) -> StageOutcome:
        return next(s for s in self.stages if s.stage == name)

    @property
    def no_new_data(self) -> bool:
        return any(s.status in NO_NEW_DATA for s in self.stages if s.stage == "extract") and self.exit_code == 0

    def summary_line(self) -> str:
        parts = []
        for s in self.stages:
            parts.append(f"{s.stage}={s.status}" + (f"({s.message})" if s.message and s.status != "NOT_RUN" else ""))
        ids = (f"batch={self.batch_id if self.batch_id is not None else '-'} "
               f"loads={self.load_ids or '-'} quality_run={self.quality_run_id if self.quality_run_id else '-'}")
        if self.baseline_id is not None:
            ids += f" automatic_baseline={self.baseline_id}"
        if self.h14:
            ids += f" H14={self.h14}"
        return (f"Pipeline run {self.run_id} finished: exit {self.exit_code} ({EXIT_CODES[self.exit_code]}) | "
                + " ".join(parts) + f" | {ids} | target={self.target}")

    def as_json(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id, "started_at": self.started_at, "finished_at": self.finished_at,
            "target": self.target, "exit_code": self.exit_code, "exit_meaning": EXIT_CODES[self.exit_code],
            "no_new_data": self.no_new_data, "batch_id": self.batch_id, "load_ids": self.load_ids,
            "quality_run_id": self.quality_run_id, "automatic_baseline_id": self.baseline_id, "h14": self.h14,
            "report_files": self.report_files,
            "options": {"source_file": self.options.source_file.as_posix(),
                        "expect_baseline": self.options.expect_baseline, "record": self.options.record,
                        "reports": list(self.options.reports)},
            "stages": [{"stage": s.stage, "status": s.status, "message": s.message} for s in self.stages],
        }


def new_run_id(now: datetime | None = None) -> str:
    """``YYYYMMDDTHHMMSSZ-xxxxxx``: sortable, unique, safe as a folder name."""
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    return f"{moment:%Y%m%dT%H%M%SZ}-{secrets.token_hex(3)}"


def validate_reports(names: Sequence[str]) -> tuple[str, ...]:
    """Registered report names only, in order, without duplicates (ReportError otherwise)."""
    seen: list[str] = []
    for name in names:
        report = get_report(name)  # only registry names; never a path
        if report.name not in seen:
            seen.append(report.name)
    return tuple(seen)


def report_file_name(name: str) -> str:
    return name.replace("/", "__") + ".csv"


def _clean(text: str, config: DatabaseConfig) -> str:
    message = " ".join(str(text).split())
    return message.replace(config.password, "***") if config.password else message


class _Stop(Exception):  # noqa: N818 - internal control flow
    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


def run_pipeline(
    config: DatabaseConfig,
    options: PipelineOptions,
    *,
    run_id: str | None = None,
    on_batch_created: Callable[[int], None] | None = None,
) -> PipelineResult:
    """Run every stage in order and stop at the first one that does not succeed."""
    result = PipelineResult(run_id or new_run_id(), config.safe_target, options,
                            stages=[StageOutcome(name, "NOT_RUN") for name in STAGES],
                            started_at=datetime.now(UTC).isoformat(timespec="seconds"))
    source = extract_stage.SOURCE_NAME  # read at run time: tests isolate it per test

    def done(name: str, status: str, message: str = "", **details: Any) -> StageOutcome:
        outcome = result.stage(name)
        outcome.status, outcome.message, outcome.details = status, message, details
        return outcome

    def stop(name: str, status: str, code: int, message: str) -> None:
        done(name, status, message)
        (logger.warning if code == EXIT_RETRY else logger.error)("Stage %s %s: %s", name, status, message)
        raise _Stop(code)

    logger.info("Pipeline run %s started on %s (source %r, file %s)", result.run_id, config.safe_target, source,
                options.source_file.as_posix())
    current = "connection"
    try:
        # 1. connection -------------------------------------------------------------------------
        try:
            check = run_checks(config)
        except DatabaseConnectionError as exc:
            stop("connection", "FAILED", EXIT_CONNECT, f"{_clean(exc, config)} {DOCKER_HINT}")
        version = check.server_version.split(" on ")[0].split(",")[0]
        done("connection", "OK", version)
        logger.info("Stage connection OK: %s, database %s", version, check.current_database)

        # 2. schema (read-only; never initialised or upgraded here) -----------------------------
        current = "schema"
        with database_connection(config) as conn:
            problems = verify_warehouse(conn) + verify_etl(conn) + verify_load(conn) + verify_quality(conn)
        if problems:
            for problem in problems:
                logger.error("Schema MISMATCH: %s", problem)
            stop("schema", "FAILED", EXIT_SCHEMA,
                 f"{len(problems)} difference(s); run python -m src.database.init_db"
                 f"{' --test' if config.dbname.endswith('_test') else ''} (the pipeline never changes the schema)")
        done("schema", "OK")
        logger.info("Stage schema OK: warehouse, ETL, load and quality objects verified (read-only)")

        # 3. extract ----------------------------------------------------------------------------
        current = "extract"
        extracted = run_extract(config, options.source_file, max_reject_pct=options.max_reject_pct,
                                on_batch_created=on_batch_created)
        result.batch_id = extracted.batch_id
        if extracted.status == "SUCCESS":
            done("extract", "OK", f"batch {extracted.batch_id}: {extracted.rows_valid} valid, "
                                  f"{extracted.rows_rejected} rejected")
        elif extracted.status == "SKIPPED":
            done("extract", "SKIPPED", f"batch {extracted.batch_id}: no new data (identical file already loaded "
                                       f"in batch {extracted.skipped_because_of})")
        elif extracted.status == "LOCKED":
            stop("extract", "LOCKED", EXIT_RETRY, extracted.message or "another extraction is running")
        else:
            kind = extracted.failure_kind or "FAILED"
            reason = _clean(extracted.message, config)
            stop("extract", "FAILED", EXIT_EXTRACT, f"batch {extracted.batch_id}: {kind}: {reason}")
        logger.info("Stage extract %s: %s", result.stage("extract").status, result.stage("extract").message)

        # 4. load -------------------------------------------------------------------------------
        current = "load"
        loaded = run_load(config, source_name=source, lookback_days=options.lookback_days)
        result.load_ids = [b.load_id for b in loaded.batches if b.load_id is not None and b.status == "SUCCESS"]
        if loaded.status == "LOADED":
            done("load", "OK", f"batch(es) {loaded.loaded_batch_ids} loaded")
        elif loaded.status in ("NOTHING", "ALREADY_LOADED"):
            done("load", "NOTHING", "no new data to load")
        elif loaded.status == "LOCKED" or (loaded.status == "FAILED" and loaded.failure_kind == "RETRYABLE"):
            stop("load", "RETRY" if loaded.status == "FAILED" else "LOCKED", EXIT_RETRY,
                 _clean(loaded.message or "load could not get its locks", config))
        else:
            stop("load", loaded.status, EXIT_LOAD,
                 f"{loaded.failure_kind or loaded.status}: {_clean(loaded.message, config)}")
        logger.info("Stage load %s: %s", result.stage("load").status, result.stage("load").message)

        # 5. reconcile (read-only) --------------------------------------------------------------
        current = "reconcile"
        report = run_reconciliation(config, source_name=source, expect_baseline=options.expect_baseline)
        reconcile_warehouse.log_report(report)
        result.h14 = h14_outcome(report)
        failed = [r.code for r in report.results if r.failed]
        if report.passed:
            done("reconcile", "PASSED", f"{len(report.results)} checks; H14={result.h14}")
        else:
            done("reconcile", "FAILED", f"failed: {', '.join(failed) or 'read-only evidence'}; H14={result.h14}")

        # 6. record (opt-in only) ---------------------------------------------------------------
        current = "record"
        if options.record:
            try:
                recorded = record_run(config, report)
            except Exception as exc:  # the run itself is unaffected; report it exactly like the CLI does
                code = EXIT_RECORD if report.passed else EXIT_RECONCILE
                reason = _clean(f"{type(exc).__name__}: {exc}", config)
                stop("record", "FAILED", code, f"quality run NOT recorded: {reason}")
            result.quality_run_id, result.baseline_id = recorded.run_id, recorded.baseline_id
            note = (f"quality run {recorded.run_id}; automatic baseline {recorded.baseline_id} added"
                    if recorded.baseline_id is not None else f"quality run {recorded.run_id}; {recorded.note}")
            done("record", "RECORDED", note)
            logger.info("Stage record RECORDED: %s (baselines are never accepted by the pipeline)", note)
        else:
            done("record", "NOT_REQUESTED")
        if not report.passed:
            logger.error("Stage reconcile FAILED: %s", result.stage("reconcile").message)
            raise _Stop(EXIT_RECONCILE)

        # 7. reports (opt-in, read-only) --------------------------------------------------------
        current = "reports"
        if options.reports:
            folder = options.reports_root / result.run_id
            for name in options.reports:
                exported = run_report(config, name)
                if not exported.wrote_nothing:
                    stop("reports", "FAILED", EXIT_REPORT, f"report {name} unexpectedly assigned a transaction id")
                path = folder / report_file_name(name)
                rows = write_result_csv(exported, path)
                result.report_files.append(path.as_posix())
                logger.info("Report %s: %d row(s) written to %s", name, rows, path.as_posix())
            done("reports", "EXPORTED", f"{len(options.reports)} report(s) in {folder.as_posix()}")
        else:
            done("reports", "NOT_REQUESTED")
        result.exit_code = EXIT_OK
    except _Stop as stopped:
        result.exit_code = stopped.code
    except DatabaseConnectionError as exc:  # the server went away after the preflight
        done(current, "FAILED", f"{_clean(exc, config)} {DOCKER_HINT}")
        logger.error("Stage %s FAILED: database unavailable: %s", current, _clean(exc, config))
        result.exit_code = EXIT_CONNECT
    except Exception as exc:  # anything else: never reported as success
        message = _clean(f"{type(exc).__name__}: {exc}", config)
        if isinstance(exc, psycopg.errors.UndefinedTable):
            message += "; a required table is missing: run python -m src.database.init_db"
        done(current, "FAILED", message)
        logger.error("Stage %s FAILED with an unexpected error: %s", current, message)
        code = {"connection": EXIT_CONNECT, "schema": EXIT_SCHEMA, "extract": EXIT_EXTRACT, "load": EXIT_LOAD,
                "reconcile": EXIT_RECONCILE, "reports": EXIT_REPORT}.get(current, EXIT_INTERNAL)
        result.exit_code = code if isinstance(exc, psycopg.Error) else EXIT_INTERNAL
    result.finished_at = datetime.now(UTC).isoformat(timespec="seconds")
    (logger.info if result.exit_code == EXIT_OK else logger.error)("%s", result.summary_line())
    return result


def append_run_record(result: PipelineResult, runs_file: Path) -> None:
    """One JSON line per run (no credentials: only the safe target is stored)."""
    runs_file.parent.mkdir(parents=True, exist_ok=True)
    with runs_file.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(result.as_json(), default=str, separators=(",", ":")) + "\n")


def plan_lines(config: DatabaseConfig, options: PipelineOptions, *, test: bool) -> list[str]:
    """The dry-run plan. Builds text only: nothing is connected, executed or written."""
    exists = "present" if options.source_file.is_file() else "NOT FOUND (extraction would fail with F01)"
    lines = [
        "Pipeline dry run: nothing is connected, executed or written.",
        f"Target database : {config.safe_target} ({'TEST database' if test else 'main database'})",
        f"Source          : {extract_stage.SOURCE_NAME!r}; file {options.source_file.as_posix()} ({exists})",
        f"Settings        : max reject {options.max_reject_pct} %, lookback {options.lookback_days} days",
        "Planned stages  :",
        "  1. connection  check connectivity (reports clearly if PostgreSQL/Docker is not running)",
        "  2. schema      read-only verification (never initialises or upgrades the database)",
        "  3. extract     run_extract (SKIPPED = no new data, not a failure)",
        "  4. load        run_load (NOTHING = no new data, not a failure)",
        f"  5. reconcile   H01-H14 read-only{' + H09 baseline (--expect-baseline)' if options.expect_baseline else ''}",
        "  6. record      " + ("record_run (opt-in --record; baselines are never accepted)" if options.record
                               else "not requested"),
        "  7. reports     " + (", ".join(options.reports) + f" -> {options.reports_root.as_posix()}/<run_id>/"
                              if options.reports else "not requested"),
        "Exit codes      : " + "; ".join(f"{code} {meaning}" for code, meaning in EXIT_CODES.items()),
    ]
    return lines


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the complete pipeline: connection, schema check, extract, load, reconcile, "
                    "optional --record and optional report export. Stops at the first failing stage.",
        epilog="Exit codes: " + "; ".join(f"{code} = {meaning}" for code, meaning in EXIT_CODES.items()),
    )
    parser.add_argument("--file", type=Path, default=DEFAULT_SOURCE_FILE, help="Source CSV (default %(default)s)")
    parser.add_argument("--expect-baseline", action="store_true",
                        help="Also run H09: totals must equal the documented raw-file baseline")
    parser.add_argument("--record", action="store_true",
                        help="Opt-in: record the quality run (Phase 8). Never accepts a baseline.")
    parser.add_argument("--report", action="append", default=[], metavar="NAME",
                        help="Export a registered report after a passed reconciliation (repeatable), "
                             "e.g. kpi/01_kpi_scorecard; see python -m src.analytics.run_report --list")
    parser.add_argument("--test", action="store_true", help="Use the test database (TEST_DB_* settings)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Show the plan; connect to nothing, run nothing, write no files")
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE, help="Path to the .env file")
    parser.add_argument("--log-file", type=Path, default=DEFAULT_LOG_FILE, help="Rotating log file")
    parser.add_argument("--runs-file", type=Path, default=DEFAULT_RUNS_FILE,
                        help="JSON-lines run history (default %(default)s)")
    parser.add_argument("--no-runs-file", action="store_true", help="Do not append to the run history")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point. Returns the pipeline exit code (see module docstring)."""
    args = _parser().parse_args(argv)
    log_file = None if args.dry_run else args.log_file  # a dry run writes no files at all
    try:
        configure_logging(load_log_level(args.env_file), log_file)
    except ConfigurationError as exc:
        configure_logging("INFO", log_file)
        logger.error("Configuration error: %s", exc)
        return EXIT_CONFIG
    try:
        reports = validate_reports(args.report)
        config = load_database_config(prefix=TEST_PREFIX if args.test else DEFAULT_PREFIX, env_file=args.env_file)
        options = PipelineOptions(
            source_file=args.file, expect_baseline=args.expect_baseline, record=args.record, reports=reports,
            reports_root=DEFAULT_REPORTS_ROOT,  # fixed location: reports/<run_id>/ (no arbitrary output paths)
            max_reject_pct=load_max_reject_pct(args.env_file), lookback_days=load_lookback_days(args.env_file),
        )
    except ReportError as exc:
        logger.error("Configuration error: %s (python -m src.analytics.run_report --list)", exc)
        return EXIT_CONFIG
    except ConfigurationError as exc:
        logger.error("Configuration error: %s", exc)
        return EXIT_CONFIG

    if args.dry_run:
        print("\n".join(plan_lines(config, options, test=args.test)))
        logger.info("Dry run only: nothing was connected or executed")
        return EXIT_OK

    try:
        result = run_pipeline(config, options)
    except Exception as exc:  # pragma: no cover - run_pipeline handles its own errors
        logger.error("Internal error: %s", _clean(f"{type(exc).__name__}: {exc}", config))
        return EXIT_INTERNAL
    if not args.no_runs_file:
        try:
            append_run_record(result, args.runs_file)
        except OSError as exc:  # the run itself is done; say so without hiding its exit code
            logger.warning("Run history not written to %s: %s", args.runs_file, exc)
    return result.exit_code


if __name__ == "__main__":
    sys.exit(main())
