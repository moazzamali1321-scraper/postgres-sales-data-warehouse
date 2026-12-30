"""Load successful extraction batches from staging into the warehouse star schema.

Flow (docs/etl_strategy.md, Phase 5):

Control connection (autocommit, session lock_timeout):
1. Take the loader advisory lock of the source (try-only; else exit 5).
2. Create the watermark row if missing; mark abandoned RUNNING loads FAILED.

Per batch, on a new work connection (READ COMMITTED, one transaction):
3. S1 shared transaction-level try-lock on the source's extraction key
   (false: an extraction is running -> exit 5, nothing written).
4. S2 lock the watermark row; S3 read the admission state in one statement
   and decide (strict ascending order, never skip, see load_log.resolve_request).
5. Insert the RUNNING load row through the control connection.
6. L01-L03 -> four dimension upserts -> fact classification -> fact upsert ->
   L04-L10 -> advance the watermark -> load SUCCESS -> check results -> COMMIT.
7. Any blocking failure or error: ROLLBACK, then record FAILED and the check
   results through the control connection. Only a RUNNING load is finalised.

Without --batch-id the loader repeats this until nothing is left to load.
The control connection never waits on locks held by its own work transaction.

Usage (from the project root)::

    python -m src.etl.load_warehouse                          # load all pending batches in order
    python -m src.etl.load_warehouse --batch-id 7             # load batch 7 (only if it is next)
    python -m src.etl.load_warehouse --reprocess --batch-id 7 # re-apply the latest loaded batch
    python -m src.etl.load_warehouse --list                   # read-only status, no locks
    python -m src.etl.load_warehouse --test                   # TEST_DB_* settings

Exit codes: 0 loaded, nothing to load or already loaded; 1 configuration
error; 2 cannot connect; 3 request refused or blocking check failed;
4 unexpected error; 5 retry later (another load or an extraction is running,
or a lock timeout, deadlock or serialization failure).
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg.types.json import Jsonb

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
from src.database.connection import DatabaseConnectionError, database_connection, get_connection
from src.etl import load_checks, load_log, load_spec, warehouse_loader
from src.etl.load_checks import LoadCheckResult
from src.etl.load_spec import DEFAULT_LOCK_TIMEOUT, DEFAULT_LOOKBACK_DAYS, MAX_LOOKBACK_DAYS, SOURCE_NAME
from src.logging_config import configure_logging

logger = logging.getLogger(__name__)

DEFAULT_LOG_FILE = PROJECT_ROOT / "logs" / "load_warehouse.log"
EXIT_OK, EXIT_CONFIG, EXIT_CONNECT, EXIT_BLOCKING, EXIT_UNEXPECTED, EXIT_RETRY = 0, 1, 2, 3, 4, 5

# Lock timeout (55P03), deadlock (40P01), serialization failure (40001): retry later.
RETRYABLE_ERRORS: tuple[type[Exception], ...] = (
    psycopg.errors.LockNotAvailable,
    psycopg.errors.DeadlockDetected,
    psycopg.errors.SerializationFailure,
)


@dataclass
class LoadHooks:
    """Optional callbacks for tests (synchronisation and fault injection)."""

    on_load_created: Callable[[int], None] | None = None
    after_locks: Callable[[psycopg.Connection], None] | None = None
    after_admission: Callable[[load_log.Decision], None] | None = None
    after_batch_committed: Callable[[int], None] | None = None


@dataclass
class BatchLoadResult:
    """Outcome of loading one batch."""

    batch_id: int
    load_id: int | None = None
    status: str = "FAILED"  # SUCCESS or FAILED
    reprocess: bool = False
    rows_clean: int | None = None
    facts: dict[str, int] = field(default_factory=dict)
    dimension_counts: dict[str, dict] = field(default_factory=dict)
    check_results: list[LoadCheckResult] = field(default_factory=list)
    failure_kind: str | None = None  # BLOCKING, UNEXPECTED or RETRYABLE
    message: str = ""


@dataclass
class LoadResult:
    """Outcome of one loader run (one or more batches)."""

    status: str  # LOADED, NOTHING, ALREADY_LOADED, REFUSED, FAILED or LOCKED
    batches: list[BatchLoadResult] = field(default_factory=list)
    message: str = ""
    failure_kind: str | None = None

    @property
    def loaded_batch_ids(self) -> list[int]:
        return [b.batch_id for b in self.batches if b.status == "SUCCESS"]

    @property
    def exit_code(self) -> int:
        if self.status in ("LOADED", "NOTHING", "ALREADY_LOADED"):
            return EXIT_OK
        if self.status == "LOCKED":
            return EXIT_RETRY
        if self.status == "REFUSED":
            return EXIT_BLOCKING
        if self.failure_kind == "BLOCKING":
            return EXIT_BLOCKING
        return EXIT_RETRY if self.failure_kind == "RETRYABLE" else EXIT_UNEXPECTED


class _ExtractionActive(Exception):
    """S1 returned false: an extraction run holds the source's extraction lock."""


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def load_lookback_days(env_file: Path | None = DEFAULT_ENV_FILE, environ: Mapping[str, str] | None = None) -> int:
    """``ETL_LOOKBACK_DAYS`` (integer 0-3650, default 7)."""
    if environ is None:
        if env_file is not None and env_file.is_file():
            load_dotenv(env_file, override=False)
        environ = os.environ
    raw = (environ.get("ETL_LOOKBACK_DAYS") or "").strip()
    if not raw:
        return DEFAULT_LOOKBACK_DAYS
    if not re.fullmatch(r"[0-9]+", raw):
        raise ConfigurationError(f"ETL_LOOKBACK_DAYS must be a whole number of days, got {raw!r}.")
    value = int(raw)
    if value > MAX_LOOKBACK_DAYS:
        raise ConfigurationError(f"ETL_LOOKBACK_DAYS must be between 0 and {MAX_LOOKBACK_DAYS}, got {raw!r}.")
    return value


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def run_load(
    config: DatabaseConfig,
    *,
    source_name: str = SOURCE_NAME,
    batch_id: int | None = None,
    reprocess: bool = False,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    lock_timeout: str = DEFAULT_LOCK_TIMEOUT,
    hooks: LoadHooks | None = None,
) -> LoadResult:
    """Run the loader (see module docstring).

    Raises:
        DatabaseConnectionError: the control connection cannot be opened.
        Exception: an unexpected error before any load row exists (for
            example the load tables are missing); ``main`` turns it into exit
            code 4.
    """
    hooks = hooks or LoadHooks()
    control = get_connection(config, autocommit=True)
    try:
        control.execute("SELECT set_config('lock_timeout', %s, false)", (lock_timeout,))
        if not load_log.try_lock(control, source_name):
            return LoadResult("LOCKED", message=f"Another warehouse load for source {source_name!r} is in progress")
        try:
            try:
                load_log.ensure_watermark(control, source_name)
                abandoned = load_log.mark_abandoned_loads(control, source_name)
            except RETRYABLE_ERRORS as exc:
                return LoadResult("LOCKED", message=_retry_message("Preparing the load", exc, config))
            if abandoned:
                logger.warning("Marked abandoned RUNNING load(s) as FAILED: %s", abandoned)
            return _run_locked(config, control, source_name, batch_id, reprocess, lookback_days, lock_timeout, hooks)
        finally:
            _safe_unlock(control, source_name)
    finally:
        control.close()


def _run_locked(config, control, source_name, batch_id, reprocess, lookback_days, lock_timeout, hooks) -> LoadResult:
    batches: list[BatchLoadResult] = []
    while True:
        step = _attempt(config, control, source_name, batch_id, reprocess, lookback_days, lock_timeout, hooks)
        if isinstance(step, BatchLoadResult):
            batches.append(step)
            if step.status != "SUCCESS":
                return LoadResult("FAILED", batches, step.message, step.failure_kind)
            if hooks.after_batch_committed is not None:
                hooks.after_batch_committed(step.batch_id)
            if batch_id is not None:  # an explicit request loads exactly one batch
                return LoadResult("LOADED", batches, f"Loaded batch {step.batch_id}")
            continue
        step.batches = batches
        if step.status == "NOTHING" and batches:
            step.status = "LOADED"
            step.message = f"Loaded batch(es) {[b.batch_id for b in batches]}; nothing more to load"
        return step


def _attempt(config, control, source_name, batch_id, reprocess, lookback_days, lock_timeout, hooks):
    """Admit and load at most one batch on a new work connection.

    Returns a BatchLoadResult when a load row was created, otherwise a
    terminal LoadResult (nothing to load, already loaded, refused, locked or
    an unexpected error before the load started).
    """
    try:
        work = get_connection(config)
    except DatabaseConnectionError as exc:
        return LoadResult("FAILED", message=f"Work connection failed: {exc}", failure_kind="UNEXPECTED")
    try:
        work.isolation_level = psycopg.IsolationLevel.READ_COMMITTED
        try:
            decision, last_order_date = _admit(work, source_name, batch_id, reprocess, lock_timeout, hooks)
        except _ExtractionActive:
            _safe_rollback(work)
            return LoadResult(
                "LOCKED", message=f"An extraction run for source {source_name!r} is in progress; retry when it ends"
            )
        except RETRYABLE_ERRORS as exc:
            _safe_rollback(work)
            return LoadResult("LOCKED", message=_retry_message("Admission", exc, config))
        except Exception as exc:  # unexpected error before any load row exists
            _safe_rollback(work)
            message = _clean_message(f"Unexpected error before the load started: {type(exc).__name__}: {exc}", config)
            logger.error("%s", message)
            _log_traceback(exc, config)
            return LoadResult("FAILED", message=message, failure_kind="UNEXPECTED")
        if decision.action != "load":
            _safe_rollback(work)
            return _decision_result(decision)
        logger.info("%s", decision.message)
        return _load_batch(config, control, work, source_name, decision, last_order_date, lookback_days, hooks)
    finally:
        work.close()


def _admit(work, source_name, batch_id, reprocess, lock_timeout, hooks) -> tuple[load_log.Decision, date | None]:
    if not warehouse_loader.lock_extraction_shared(work, source_name):  # S1 (first statement)
        raise _ExtractionActive
    work.execute("SELECT set_config('lock_timeout', %s, true)", (lock_timeout,))  # SET LOCAL
    watermark_batch_id, last_order_date = warehouse_loader.lock_watermark(work, source_name)  # S2
    if hooks.after_locks is not None:
        hooks.after_locks(work)
    rows = load_log.admission_state(work, source_name)  # S3
    described = None
    if batch_id is not None and not reprocess and all(r.batch_id != batch_id for r in rows):
        described = load_log.describe_batch(work, batch_id)
    decision = load_log.resolve_request(
        rows,
        source_name=source_name,
        watermark_batch_id=watermark_batch_id,
        requested_batch_id=batch_id,
        reprocess=reprocess,
        described=described,
    )
    if hooks.after_admission is not None:
        hooks.after_admission(decision)
    return decision, last_order_date


def _decision_result(decision: load_log.Decision) -> LoadResult:
    if decision.action == "nothing":
        return LoadResult("NOTHING", message=decision.message)
    if decision.action == "already_loaded":
        return LoadResult("ALREADY_LOADED", message=decision.message)
    return LoadResult("REFUSED", message=decision.message, failure_kind="BLOCKING")


def _load_batch(config, control, work, source_name, decision, last_order_date, lookback_days, hooks):
    result = BatchLoadResult(decision.batch_id, reprocess=decision.reprocess)
    try:
        result.load_id = load_log.start_load(control, source_name, decision.batch_id, decision.reprocess)
    except Exception as exc:  # control connection problem: nothing written, release the work locks
        _safe_rollback(work)
        retryable = isinstance(exc, RETRYABLE_ERRORS)
        result.failure_kind = "RETRYABLE" if retryable else "UNEXPECTED"
        result.message = _clean_message(f"Could not create the load row: {type(exc).__name__}: {exc}", config)
        logger.error("Batch %s FAILED: %s", decision.batch_id, result.message)
        return result
    logger.info("Load %s started for batch %s%s", result.load_id, decision.batch_id,
                " (reprocess)" if decision.reprocess else "")
    try:
        if hooks.on_load_created is not None:
            hooks.on_load_created(result.load_id)
        committed = _apply_batch(work, source_name, result, last_order_date, lookback_days)
    except Exception as exc:  # anything -> ROLLBACK, FAILED (if still RUNNING)
        _safe_rollback(work)
        retryable = isinstance(exc, RETRYABLE_ERRORS)
        prefix = "Retryable database error" if retryable else "Unexpected error"
        message = _clean_message(f"{prefix}: {type(exc).__name__}: {exc}", config)
        logger.error("Load %s of batch %s FAILED: %s", result.load_id, result.batch_id, message)
        _log_traceback(exc, config)
        note = _record_load_failure(control, result, message)
        result.failure_kind = "RETRYABLE" if retryable else "UNEXPECTED"
        result.message = _clean_message(_with_note(message, note), config)
        _log_results(result.check_results)
        return result
    _log_results(result.check_results)
    if not committed:  # blocking check failed: nothing was committed
        _safe_rollback(work)
        failed = load_checks.blocking_failures(result.check_results)
        message = "Blocking load check(s) failed: " + ", ".join(
            f"{r.code} {r.name} (affected {r.affected_count})" for r in failed
        )
        logger.error("Load %s of batch %s FAILED: %s", result.load_id, result.batch_id, message)
        note = _record_load_failure(control, result, message)
        result.failure_kind = "BLOCKING"
        result.message = _clean_message(_with_note(message, note), config)
        return result
    result.status = "SUCCESS"
    result.message = (
        f"Load {result.load_id} SUCCESS for batch {result.batch_id}: facts inserted {result.facts['insert']}, "
        f"updated {result.facts['update']}, unchanged {result.facts['unchanged']}"
    )
    logger.info("%s", result.message)
    return result


def _apply_batch(work, source_name, result: BatchLoadResult, last_order_date, lookback_days) -> bool:
    """Write and check one batch in the work transaction. True = committed, False = blocking failure."""
    batch_id, load_id = result.batch_id, result.load_id
    params = {
        "batch_id": batch_id,
        "source_name": source_name,
        "last_order_date": last_order_date,
        "lookback_days": lookback_days,
    }
    pre = load_checks.run_load_checks(work, load_spec.PRE_CHECKS, params)
    result.check_results = pre
    result.rows_clean = pre[0].details.get("rows_clean")
    if load_checks.blocking_failures(pre):
        return False

    dims = warehouse_loader.upsert_dimensions(work, batch_id)
    result.dimension_counts = {name: counts.as_dict() for name, counts in dims.items()}
    result.facts = warehouse_loader.classify_fact_rows(work, batch_id, last_order_date, lookback_days)
    rowcount = warehouse_loader.upsert_facts(work, batch_id)
    warehouse_loader.refresh_statistics(work)  # Phase 9: L04-L10 and later readers plan with these rows

    params.update(
        fact_rowcount=rowcount,
        dimension_mismatches=sum(1 for counts in dims.values() if counts.mismatch),
        dimension_counts=Jsonb(result.dimension_counts),
    )
    result.check_results = pre + load_checks.run_load_checks(work, load_spec.POST_CHECKS, params)
    if load_checks.blocking_failures(result.check_results):
        return False

    if warehouse_loader.advance_watermark(work, source_name, batch_id, load_id, result.reprocess) != 1:
        raise load_log.LoadStateError(f"The watermark of source {source_name!r} could not be moved to batch {batch_id}")
    if not load_log.finish_load(
        work, load_id, "SUCCESS", rows_clean=result.rows_clean, facts=result.facts,
        dimension_counts=result.dimension_counts,
    ):
        status = load_log.load_status(work, load_id)
        raise load_log.LoadStateError(f"load {load_id} is no longer RUNNING (status {status})")
    load_log.insert_check_results(work, load_id, result.check_results)
    work.commit()
    return True


def _record_load_failure(control, result: BatchLoadResult, message: str) -> str | None:
    """Record FAILED and the check results through the control connection. Never raises.

    Only a load that is still RUNNING is changed. Returns None when recorded,
    otherwise a short note saying why not, so both errors are reported.
    """
    try:
        with control.transaction():
            if not load_log.finish_load(control, result.load_id, "FAILED", rows_clean=result.rows_clean,
                                        error_message=message):
                status = load_log.load_status(control, result.load_id)
                raise load_log.LoadStateError(f"load {result.load_id} is no longer RUNNING (status {status})")
            if result.check_results:
                load_log.insert_check_results(control, result.load_id, result.check_results)
        return None
    except load_log.LoadStateError as exc:
        note = f"FAILED not recorded: {exc}"
    except Exception as exc:  # e.g. the control connection was lost
        note = f"recording the failure also failed: {type(exc).__name__}: {' '.join(str(exc).split())}"
    logger.error("Load %s: %s", result.load_id, note)
    return note


# ---------------------------------------------------------------------------
# Helpers (copied from extract_stage so Phase 4 code stays untouched)
# ---------------------------------------------------------------------------


def _clean_message(message: str, config: DatabaseConfig) -> str:
    text = " ".join(str(message).split())
    if config.password:
        text = text.replace(config.password, "***")
    return text[: load_log.MAX_ERROR_LENGTH]


def _with_note(message: str, note: str | None) -> str:
    return f"{message} [{note}]" if note else message


def _retry_message(stage: str, exc: Exception, config: DatabaseConfig) -> str:
    return _clean_message(f"{stage} could not get a lock or was rolled back (retry later): "
                          f"{type(exc).__name__}: {exc}", config)


def _safe_unlock(control, source_name: str) -> None:
    """Release the loader lock without masking an error already in flight."""
    try:
        load_log.unlock(control, source_name)
    except Exception as exc:  # the lock is released anyway when the session ends
        logger.warning("Could not release the loader lock (released when the session ends): %s: %s",
                       type(exc).__name__, " ".join(str(exc).split()))


def _log_traceback(exc: BaseException, config: DatabaseConfig) -> None:
    """Full traceback at DEBUG level (LOG_LEVEL=DEBUG), with the password removed."""
    text = "".join(traceback.format_exception(exc))
    if config.password:
        text = text.replace(config.password, "***")
    logger.debug("Traceback:\n%s", text)


def _safe_rollback(conn) -> None:
    try:
        conn.rollback()
    except Exception:  # connection may already be broken
        logger.debug("Rollback after failure raised; connection is being closed", exc_info=True)


def _log_results(results: list[LoadCheckResult]) -> None:
    for r in results:
        level = logging.ERROR if r.blocking_failure else (logging.WARNING if r.status == "WARN" else logging.INFO)
        logger.log(level, "%s %-4s %-8s affected=%-6s %s", r.code, r.status, r.severity, r.affected_count, r.name)


# ---------------------------------------------------------------------------
# --list and CLI
# ---------------------------------------------------------------------------


def list_status(config: DatabaseConfig, source_name: str = SOURCE_NAME) -> int:
    """Log batches and their latest load attempt. Read-only, takes no locks."""
    try:
        with database_connection(config, autocommit=True) as conn:
            mark = load_log.watermark(conn, source_name)
            rows = load_log.list_batches(conn, source_name)
    except DatabaseConnectionError as exc:
        logger.error("%s", exc)
        return EXIT_CONNECT
    except Exception as exc:
        logger.error("Unexpected error: %s", _clean_message(f"{type(exc).__name__}: {exc}", config))
        _log_traceback(exc, config)
        return EXIT_UNEXPECTED
    if mark is None or mark[0] is None:
        logger.info("Watermark for %r: nothing loaded yet", source_name)
    else:
        logger.info("Watermark for %r: batch %s (load %s), last order date %s", source_name, *mark)
    if not rows:
        logger.info("No extraction batches for source %r", source_name)
    for batch, status, valid, started, load_id, load_status, reprocess, finished, is_mark in rows:
        load_text = "not loaded" if load_id is None else (
            f"load {load_id} {load_status}{' (reprocess)' if reprocess else ''}"
            f"{' at ' + str(finished) if finished else ''}"
        )
        logger.info("Batch %-6s %-8s rows_valid=%-6s started %s | %s%s", batch, status, valid, started,
                    load_text, "  <- watermark" if is_mark else "")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point. Returns a process exit code (see module docstring)."""
    parser = argparse.ArgumentParser(description="Load successful extraction batches into the warehouse.")
    parser.add_argument("--batch-id", help="Load exactly this batch (it must be the next one)")
    parser.add_argument("--reprocess", action="store_true", help="Re-apply the latest loaded batch (needs --batch-id)")
    parser.add_argument("--list", action="store_true", help="Show batches, loads and the watermark; read-only")
    parser.add_argument("--test", action="store_true", help="Use the test database (TEST_DB_* settings)")
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE, help="Path to the .env file")
    parser.add_argument("--log-file", type=Path, default=DEFAULT_LOG_FILE, help="Rotating log file")
    args = parser.parse_args(argv)

    try:
        configure_logging(load_log_level(args.env_file), args.log_file)
    except ConfigurationError as exc:
        configure_logging("INFO", args.log_file)
        logger.error("Configuration error: %s", exc)
        return EXIT_CONFIG

    batch_id = None
    if args.batch_id is not None:
        if not re.fullmatch(r"[0-9]+", args.batch_id.strip()) or int(args.batch_id) <= 0:
            logger.error("Configuration error: --batch-id must be a positive whole number, got %r", args.batch_id)
            return EXIT_CONFIG
        batch_id = int(args.batch_id)
    if args.reprocess and batch_id is None:
        logger.error("Configuration error: --reprocess requires --batch-id")
        return EXIT_CONFIG
    if args.list and (batch_id is not None or args.reprocess):
        logger.error("Configuration error: --list cannot be combined with --batch-id or --reprocess")
        return EXIT_CONFIG

    try:
        config = load_database_config(prefix=TEST_PREFIX if args.test else DEFAULT_PREFIX, env_file=args.env_file)
        lookback_days = load_lookback_days(args.env_file)
    except ConfigurationError as exc:
        logger.error("Configuration error: %s", exc)
        return EXIT_CONFIG

    if args.list:
        return list_status(config)

    logger.info("Loading source %r into %s (lookback %d days)", SOURCE_NAME, config.safe_target, lookback_days)
    try:
        result = run_load(config, batch_id=batch_id, reprocess=args.reprocess, lookback_days=lookback_days)
    except DatabaseConnectionError as exc:
        logger.error("%s", exc)
        return EXIT_CONNECT
    except RETRYABLE_ERRORS as exc:
        logger.error("%s", _retry_message("Loader start", exc, config))
        return EXIT_RETRY
    except Exception as exc:  # unexpected runtime/database error (e.g. load tables missing)
        logger.error("Unexpected error: %s", _clean_message(f"{type(exc).__name__}: {exc}", config))
        _log_traceback(exc, config)
        return EXIT_UNEXPECTED
    _log_outcome(result)
    return result.exit_code


def _log_outcome(result: LoadResult) -> None:
    if result.status in ("LOADED", "NOTHING", "ALREADY_LOADED"):
        logger.info("%s", result.message)
    elif result.status == "LOCKED":
        logger.error("%s (exit code %s)", result.message, EXIT_RETRY)
    elif result.status == "REFUSED":
        logger.error("Refused: %s", result.message)
    if result.batches and result.status not in ("LOADED",):
        logger.info("Batches loaded in this run before stopping: %s", result.loaded_batch_ids or "none")


if __name__ == "__main__":
    sys.exit(main())
