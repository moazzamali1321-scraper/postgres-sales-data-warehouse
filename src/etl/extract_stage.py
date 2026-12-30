"""Extract the Superstore CSV into staging, validate it and record the batch.

Flow (docs/etl_strategy.md, Phase 4):

1. Take the per-source advisory lock; mark abandoned RUNNING batches FAILED.
2. Insert a RUNNING batch (committed on its own) and call ``on_batch_created``.
3. Skip if an identical file (same SHA-256) already loaded successfully,
   unless ``force``.
4. File checks F01-F07 (blocking).
5. One transaction: COPY raw records -> rejections R01-R13 -> clean load ->
   checks B01-B04, W01-W05, I01-I04 -> SUCCESS -> COMMIT.
6. Any blocking failure or error: ROLLBACK, then record FAILED and the check
   results with a separate write. Only a RUNNING batch is ever finalised, so a
   batch another run declared abandoned can never be turned into SUCCESS.

Nothing is written to the warehouse schema. The source file is only read.

Usage (from the project root)::

    python -m src.etl.extract_stage                 # default: data/raw/superstore_raw.csv
    python -m src.etl.extract_stage --file path/to/file.csv
    python -m src.etl.extract_stage --force         # load an identical file again
    python -m src.etl.extract_stage --dry-run       # file checks only, no database
    python -m src.etl.extract_stage --test          # TEST_DB_* settings

Exit codes: 0 success or skipped, 1 configuration error, 2 cannot connect,
3 blocking check failed, 4 unexpected error (runtime or database; the batch is
marked FAILED whenever it exists and can still be updated), 5 another run is in
progress.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from dotenv import load_dotenv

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
from src.etl import batch_log, staging_loader, validation
from src.etl.source_file import (
    SourceFileError,
    check_readable,
    file_sha256,
    read_expected_checksum,
    scan_source,
)
from src.etl.source_spec import DEFAULT_MAX_REJECT_PCT, DEFAULT_SOURCE_FILE, SOURCE_NAME
from src.etl.validation import DQResult
from src.logging_config import configure_logging

logger = logging.getLogger(__name__)

DEFAULT_LOG_FILE = PROJECT_ROOT / "logs" / "extract_stage.log"
EXIT_OK, EXIT_CONFIG, EXIT_CONNECT, EXIT_BLOCKING, EXIT_UNEXPECTED, EXIT_LOCKED = 0, 1, 2, 3, 4, 5


@dataclass
class ExtractResult:
    """Outcome of one extraction run."""

    status: str  # SUCCESS, SKIPPED, FAILED or LOCKED
    batch_id: int | None = None
    rows_read: int | None = None
    rows_staged: int | None = None
    rows_valid: int | None = None
    rows_rejected: int | None = None
    failure_kind: str | None = None  # BLOCKING or UNEXPECTED
    message: str = ""
    skipped_because_of: int | None = None
    dq_results: list[DQResult] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        if self.status in ("SUCCESS", "SKIPPED"):
            return EXIT_OK
        if self.status == "LOCKED":
            return EXIT_LOCKED
        return EXIT_BLOCKING if self.failure_kind == "BLOCKING" else EXIT_UNEXPECTED


def display_path(path: Path) -> str:
    """Path relative to the project root when inside it, otherwise absolute."""
    resolved = path.resolve()
    try:
        return resolved.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return str(resolved)


def load_max_reject_pct(env_file: Path | None = DEFAULT_ENV_FILE, environ: Mapping[str, str] | None = None) -> Decimal:
    """``ETL_MAX_REJECT_PCT`` (0-100, default 5) as an exact Decimal."""
    if environ is None:
        if env_file is not None and env_file.is_file():
            load_dotenv(env_file, override=False)
        environ = os.environ
    raw = (environ.get("ETL_MAX_REJECT_PCT") or "").strip()
    if not raw:
        return Decimal(DEFAULT_MAX_REJECT_PCT)
    try:
        value = Decimal(raw)
    except InvalidOperation:
        raise ConfigurationError(f"ETL_MAX_REJECT_PCT must be a number, got {raw!r}.") from None
    if not value.is_finite() or not (Decimal(0) <= value <= Decimal(100)):
        raise ConfigurationError(f"ETL_MAX_REJECT_PCT must be between 0 and 100, got {raw!r}.")
    return value


def _passed(code: str, **details) -> DQResult:
    return DQResult(code, 0, details)


def _clean_message(message: str, config: DatabaseConfig) -> str:
    text = " ".join(str(message).split())
    if config.password:
        text = text.replace(config.password, "***")
    return text[: batch_log.MAX_ERROR_LENGTH]


def run_file_checks(path: Path) -> tuple[list[DQResult], int, str]:
    """F01-F07 without a database. Returns (results, rows_read, sha256); raises SourceFileError."""
    size = check_readable(path)
    sha = file_sha256(path)
    results = [_passed("F01", size_bytes=size)]
    expected = read_expected_checksum(path)
    if expected is not None and expected != sha:
        raise SourceFileError("F02", "SHA-256 does not match the checksum file", {"expected": expected, "actual": sha})
    results.append(_passed("F02", sha256=sha, enforced=expected is not None))
    scan = scan_source(path)
    results += [_passed(code) for code in ("F03", "F04", "F05", "F06", "F07")]
    field_counts = {str(k): v for k, v in scan.field_counts.items()}
    results[-3].details = {"rows_read": scan.rows_read, "field_counts": field_counts}  # on F05
    return results, scan.rows_read, sha


def run_extract(
    config: DatabaseConfig,
    source_file: Path = DEFAULT_SOURCE_FILE,
    *,
    force: bool = False,
    max_reject_pct: Decimal = Decimal(DEFAULT_MAX_REJECT_PCT),
    on_batch_created: Callable[[int], None] | None = None,
) -> ExtractResult:
    """Run one extraction batch end to end (see module docstring).

    Raises:
        DatabaseConnectionError: the control connection cannot be opened.
        Exception: an unexpected error before a batch exists (for example the
            audit tables are missing); ``main`` turns it into exit code 4.
    """
    path = Path(source_file)
    control = get_connection(config, autocommit=True)
    try:
        if not batch_log.try_lock(control, SOURCE_NAME):
            return ExtractResult("LOCKED", message="Another extraction run for this source is in progress")
        try:
            abandoned = batch_log.mark_abandoned(control, SOURCE_NAME)
            if abandoned:
                logger.warning("Marked abandoned RUNNING batch(es) as FAILED: %s", abandoned)
            return _run_locked(config, control, path, force, max_reject_pct, on_batch_created)
        finally:
            _safe_unlock(control)
    finally:
        control.close()


def _record_failure(control, batch_id, results, message, *, header=None, rows_read=None) -> str | None:
    """Record FAILED and the check results in a separate transaction. Never raises.

    Only a batch that is still RUNNING is changed (M2). Returns None when the
    failure was recorded, otherwise a short note saying why it was not, so the
    caller can report it next to the original error instead of losing either.
    """
    try:
        with control.transaction():
            if not batch_log.finish_batch(
                control, batch_id, "FAILED", header=header, rows_read=rows_read, error_message=message
            ):
                status = batch_log.batch_status(control, batch_id)
                raise batch_log.BatchStateError(f"batch {batch_id} is no longer RUNNING (status {status})")
            if results:
                batch_log.insert_dq_results(control, batch_id, results)
        return None
    except batch_log.BatchStateError as exc:
        note = f"FAILED not recorded: {exc}"
    except Exception as exc:  # e.g. the control connection was lost
        note = f"recording the failure also failed: {type(exc).__name__}: {' '.join(str(exc).split())}"
    logger.error("Batch %s: %s", batch_id, note)
    return note


def _with_note(message: str, note: str | None) -> str:
    return f"{message} [{note}]" if note else message


def _run_locked(config, control, path, force, max_reject_pct, on_batch_created) -> ExtractResult:
    sha = size = None
    if path.is_file():
        try:
            size = path.stat().st_size
            sha = file_sha256(path)
        except OSError:
            sha = size = None
    batch_id = batch_log.start_batch(control, SOURCE_NAME, display_path(path), sha, size)
    try:
        if on_batch_created is not None:
            on_batch_created(batch_id)
        logger.info("Batch %s started for %s", batch_id, display_path(path))
        return _process_batch(config, control, path, batch_id, sha, force, max_reject_pct)
    except Exception as exc:  # M1: anything not handled below -> FAILED (if still RUNNING), exit code 4
        message = _clean_message(f"Unexpected error: {type(exc).__name__}: {exc}", config)
        logger.error("Batch %s FAILED: %s", batch_id, message)
        _log_traceback(exc, config)
        note = _record_failure(control, batch_id, [], message)
        return ExtractResult(
            "FAILED", batch_id, failure_kind="UNEXPECTED", message=_clean_message(_with_note(message, note), config)
        )


def _process_batch(config, control, path, batch_id, sha, force, max_reject_pct) -> ExtractResult:
    # ---- skip identical, already-loaded files --------------------------------
    if sha is not None and not force:
        previous = batch_log.find_successful_batch(control, SOURCE_NAME, sha, batch_id)
        if previous is not None:
            message = f"Identical file (same SHA-256) already loaded successfully in batch {previous}; use --force"
            if not batch_log.finish_batch(control, batch_id, "SKIPPED", error_message=message):
                raise batch_log.BatchStateError(f"batch {batch_id} is no longer RUNNING; it was not marked SKIPPED")
            logger.info("Batch %s SKIPPED: %s", batch_id, message)
            return ExtractResult("SKIPPED", batch_id, message=message, skipped_because_of=previous)

    # ---- F01-F07 ------------------------------------------------------------
    results: list[DQResult] = []
    try:
        file_results, rows_read, checked_sha = run_file_checks(path)
        results += file_results
        if checked_sha != sha:
            raise SourceFileError("F02", "File changed between checksum and scan")
    except SourceFileError as exc:
        passed = {r.code for r in results}
        results = [r for r in _file_results_so_far(path, exc) if r.code not in passed] + results
        results.append(DQResult(exc.code, 1, {"message": exc.message, **exc.details}))
        message = f"{exc.code}: {exc.message}"
        note = _record_failure(control, batch_id, _dedupe(results), message, header=exc.header)
        logger.error("Batch %s FAILED (blocking): %s", batch_id, message)
        return ExtractResult(
            "FAILED", batch_id, failure_kind="BLOCKING", message=_with_note(message, note), dq_results=results
        )

    header = list(scan_header(path))

    # ---- one transaction: stage, validate, check, commit ----------------------
    try:
        work = get_connection(config)
    except DatabaseConnectionError as exc:
        message = _clean_message(f"Unexpected error: {exc}", config)
        note = _record_failure(control, batch_id, results, message, header=header, rows_read=rows_read)
        return ExtractResult(
            "FAILED", batch_id, rows_read=rows_read, failure_kind="UNEXPECTED", message=_with_note(message, note)
        )
    try:
        try:
            staging_loader.copy_raw_records(work, batch_id, path)
            if file_sha256(path) != sha:
                raise SourceFileError("F02", "File changed during extraction")
            validation.run_transforms(work, batch_id)
            validation.refresh_statistics(work)  # Phase 9: plans of the checks below see this batch
            results += validation.rule_results(work, batch_id)
            results += validation.run_quality_checks(work, batch_id, rows_read, max_reject_pct)
            counts = validation.batch_counts(work, batch_id)
            blocking = [r for r in results if r.severity == "BLOCKING" and r.status == "FAIL"]
            if blocking:
                work.rollback()
                codes = ", ".join(r.code for r in blocking)
                message = f"Blocking check(s) failed: {codes}; all staged rows of this batch were rolled back"
                note = _record_failure(control, batch_id, results, message, header=header, rows_read=rows_read)
                _log_results(results)
                logger.error("Batch %s FAILED (blocking): %s", batch_id, message)
                return ExtractResult(
                    "FAILED", batch_id, rows_read=rows_read, failure_kind="BLOCKING",
                    message=_with_note(message, note), dq_results=results, **counts,
                )
            # M2: SUCCESS only if the batch is still RUNNING; otherwise nothing is committed.
            if not batch_log.finish_batch(work, batch_id, "SUCCESS", header=header, rows_read=rows_read, **counts):
                raise batch_log.BatchStateError(
                    f"batch {batch_id} is no longer RUNNING (another run declared it abandoned); "
                    "SUCCESS was not committed"
                )
            batch_log.insert_dq_results(work, batch_id, results)
            work.commit()
        except SourceFileError as exc:
            _safe_rollback(work)
            results.append(DQResult(exc.code, 1, {"message": exc.message}))
            message = f"{exc.code}: {exc.message}"
            note = _record_failure(control, batch_id, _dedupe(results), message, header=header, rows_read=rows_read)
            return ExtractResult(
                "FAILED", batch_id, rows_read=rows_read, failure_kind="BLOCKING", message=_with_note(message, note)
            )
        except Exception as exc:  # unexpected: roll back everything, record the failure, report
            _safe_rollback(work)
            message = _clean_message(f"Unexpected error: {type(exc).__name__}: {exc}", config)
            logger.error("Batch %s FAILED: %s", batch_id, message)
            _log_traceback(exc, config)
            note = _record_failure(control, batch_id, results, message, header=header, rows_read=rows_read)
            return ExtractResult(
                "FAILED", batch_id, rows_read=rows_read, failure_kind="UNEXPECTED",
                message=_clean_message(_with_note(message, note), config), dq_results=results,
            )
    finally:
        work.close()

    # Committed: from here on nothing may turn this batch into a failure.
    try:
        _log_results(results)
        logger.info(
            "Batch %s SUCCESS: read %s, staged %s, valid %s, rejected %s",
            batch_id, rows_read, counts["rows_staged"], counts["rows_valid"], counts["rows_rejected"],
        )
    except Exception:  # logging problems must not misreport a committed batch
        logger.warning("Batch %s committed SUCCESS, but writing the summary log failed", batch_id, exc_info=True)
    return ExtractResult("SUCCESS", batch_id, rows_read=rows_read, dq_results=results, **counts)


def scan_header(path: Path) -> list[str]:
    """Header of an already-validated file."""
    from src.etl.source_file import iter_csv

    return next(iter_csv(path))[1]


def _file_results_so_far(path: Path, exc: SourceFileError) -> list[DQResult]:
    """PASS results for file checks completed before the failing one."""
    order = ("F01", "F02", "F03", "F04", "F05", "F06", "F07")
    done = order[: order.index(exc.code)]
    # F03-F07 are evaluated in one pass, so only F01/F02 can be known to have passed.
    return [_passed(code) for code in done if code in ("F01", "F02")]


def _dedupe(results: list[DQResult]) -> list[DQResult]:
    """Keep the last result per check code (a failure replaces an earlier pass)."""
    by_code: dict[str, DQResult] = {}
    for result in results:
        by_code[result.code] = result
    return list(by_code.values())


def _safe_unlock(control) -> None:
    """Release the advisory lock without masking an error already in flight."""
    try:
        batch_log.unlock(control, SOURCE_NAME)
    except Exception as exc:  # the lock is released anyway when the session ends
        logger.warning("Could not release the advisory lock (released when the session ends): %s: %s",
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


def _log_results(results: list[DQResult]) -> None:
    for r in results:
        level = logging.ERROR if r.status == "FAIL" and r.severity == "BLOCKING" else (
            logging.WARNING if r.status in ("FAIL", "WARN") else logging.INFO
        )
        logger.log(level, "%s %-4s %-8s affected=%-6s %s", r.code, r.status, r.severity, r.affected_count, r.name)


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point. Returns a process exit code (see module docstring)."""
    parser = argparse.ArgumentParser(description="Extract the Superstore CSV into staging and validate it.")
    parser.add_argument("--file", type=Path, default=DEFAULT_SOURCE_FILE, help="Source CSV (default: raw file)")
    parser.add_argument("--force", action="store_true", help="Load even if an identical file already succeeded")
    parser.add_argument("--dry-run", action="store_true", help="Run file checks F01-F07 only; no database access")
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

    if args.dry_run:
        try:
            results, rows_read, sha = run_file_checks(args.file)
        except SourceFileError as exc:
            logger.error("Dry run FAILED: %s: %s", exc.code, exc.message)
            return EXIT_BLOCKING
        _log_results(results)
        logger.info("Dry run PASSED: %s records, SHA-256 %s (no database changes)", rows_read, sha)
        return EXIT_OK

    try:
        config = load_database_config(prefix=TEST_PREFIX if args.test else DEFAULT_PREFIX, env_file=args.env_file)
        max_reject_pct = load_max_reject_pct(args.env_file)
    except ConfigurationError as exc:
        logger.error("Configuration error: %s", exc)
        return EXIT_CONFIG

    logger.info("Extracting %s into %s", display_path(args.file), config.safe_target)
    try:
        result = run_extract(config, args.file, force=args.force, max_reject_pct=max_reject_pct)
    except DatabaseConnectionError as exc:
        logger.error("%s", exc)
        return EXIT_CONNECT
    except Exception as exc:  # M1: unexpected runtime/database error (e.g. audit tables missing)
        logger.error("Unexpected error: %s", _clean_message(f"{type(exc).__name__}: {exc}", config))
        _log_traceback(exc, config)
        return EXIT_UNEXPECTED
    if result.status == "LOCKED":
        logger.error("%s", result.message)
    elif result.status == "FAILED":
        logger.error("Batch %s FAILED: %s", result.batch_id, result.message)
    return result.exit_code


if __name__ == "__main__":
    sys.exit(main())
