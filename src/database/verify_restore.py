"""Phase 11 (G12): prove that a backup restores, into a separate *_test database only.

Usage (Windows: ``scripts\\verify_restore.ps1`` wraps this command)::

    python -m src.database.verify_restore verify --backup backups\\sales_warehouse_20270101_020000.dump
    python -m src.database.verify_restore verify --backup <file> --target sales_warehouse_restore_test
    python -m src.database.verify_restore drop --target sales_warehouse_restore_test \\
        --confirm sales_warehouse_restore_test

``verify`` does, in order, and stops at the first failure:

1. Target guard: the target must be a valid identifier ending with ``_test`` and must not
   be DB_NAME, TEST_DB_NAME, ``postgres`` or a template (default
   ``sales_warehouse_restore_test``).
2. Checksum: the ``.sha256`` sidecar must exist and match, before anything else happens.
3. Archive: ``pg_restore --list`` must read the backup.
4. The target database must NOT exist (an existing database is never overwritten; drop it
   first with the separate ``drop`` command). It is then created empty.
5. ``pg_restore --no-owner --no-privileges --exit-on-error`` into the target. ``--clean``
   and ``--create`` are never used, so nothing outside the new database can be touched.
6. Read-only checks on the restored database: schema verification, the H01-H14
   reconciliation and the KPI scorecard report.
7. Comparison with the evidence recorded at backup time (``<file>.json``): the row count of
   every warehouse/audit/staging table, the H14 fingerprint and the KPI scorecard.

The restored database is left in place for inspection, also after a failure; removing it
is the explicit ``drop`` command, which repeats the name guard and requires ``--confirm``
with the same name. The connection settings are DB_* (the server of the backup); with
``--test`` they are TEST_DB_*. Neither database named there is ever written to.

Exit codes (verify): 0 verified; 1 configuration error or unsafe target; 2 database
unavailable; 3 backup missing, checksum mismatch or unreadable archive; 4 target already
exists (refused); 5 restore failed; 6 a check or the comparison failed; 7 unexpected error.
Exit codes (drop): 0 dropped; 1 unsafe name or --confirm mismatch; 2 database unavailable;
4 target does not exist; 7 unexpected error.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from psycopg import sql

from src.database.backup import (
    DEFAULT_CONTAINER,
    EVIDENCE_REPORT,
    BackupError,
    Runner,
    ToolMode,
    child_env,
    evidence_path,
    mask,
    run_command,
    table_counts,
    validate_dump,
    verify_checksum,
)
from src.database.config import (
    DEFAULT_ENV_FILE,
    DEFAULT_PREFIX,
    PROJECT_ROOT,
    RESERVED_DATABASE_NAMES,
    TEST_PREFIX,
    ConfigurationError,
    DatabaseConfig,
    load_database_config,
    load_log_level,
    validate_test_database_name,
)
from src.database.connection import DatabaseConnectionError, database_connection
from src.logging_config import configure_logging

logger = logging.getLogger(__name__)

DEFAULT_TARGET = "sales_warehouse_restore_test"
DEFAULT_LOG_FILE = PROJECT_ROOT / "logs" / "verify_restore.log"

EXIT_OK, EXIT_CONFIG, EXIT_CONNECT, EXIT_BACKUP, EXIT_EXISTS = 0, 1, 2, 3, 4
EXIT_RESTORE, EXIT_CHECK, EXIT_UNEXPECTED = 5, 6, 7


class UnsafeTargetError(ConfigurationError):
    """The restore target fails the name guard; nothing was done."""


class TargetExistsError(RuntimeError):
    """The restore target already exists; it is never overwritten."""


def guard_target(target: str, *, protected: tuple[str | None, ...]) -> str:
    """Raise UnsafeTargetError unless ``target`` is a fresh-restore-safe *_test name."""
    try:
        validate_test_database_name(target, "restore target")
    except ConfigurationError as exc:
        raise UnsafeTargetError(str(exc)) from None
    lowered = target.lower()
    if lowered in RESERVED_DATABASE_NAMES:
        raise UnsafeTargetError(f"restore target {target!r} is a reserved database")
    for name in protected:
        if name and lowered == name.strip().lower():
            raise UnsafeTargetError(f"restore target {target!r} is a configured database (DB_NAME or TEST_DB_NAME); "
                                    "restores go only into a separate *_test database")
    return target


def protected_names(env_file: Path | None) -> tuple[str | None, str | None]:
    """DB_NAME and TEST_DB_NAME as configured (environment wins), for the target guard."""
    names: list[str | None] = []
    for prefix in (DEFAULT_PREFIX, TEST_PREFIX):
        try:
            names.append(load_database_config(prefix=prefix, env_file=env_file).dbname)
        except ConfigurationError:
            names.append(os.environ.get(prefix + "NAME", "").strip() or None)
    return names[0], names[1]


def database_exists(config: DatabaseConfig, name: str) -> bool:
    with database_connection(config, dbname=config.maintenance_db, autocommit=True) as conn:
        return conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone() is not None


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""


@dataclass
class RestoreReport:
    backup: Path
    target: str
    checks: list[Check] = field(default_factory=list)
    exit_code: int = EXIT_OK
    created: bool = False

    def add(self, name: str, passed: bool, detail: str = "") -> bool:
        self.checks.append(Check(name, passed, detail))
        (logger.info if passed else logger.error)("%-22s %s %s", name, "PASS" if passed else "FAIL", detail)
        return passed

    def summary(self) -> str:
        passed = sum(c.passed for c in self.checks)
        verdict = "VERIFIED" if self.exit_code == EXIT_OK else f"FAILED (exit {self.exit_code})"
        left = (f"; restored database {self.target!r} left in place (drop it with: python -m "
                f"src.database.verify_restore drop --target {self.target} --confirm {self.target})"
                if self.created else "")
        return f"Restore verification {verdict}: {passed}/{len(self.checks)} checks passed for {self.backup.name}{left}"


def _compare(report: RestoreReport, evidence: dict[str, Any] | None, restored: dict[str, Any]) -> bool:
    if evidence is None:
        report.add("evidence comparison", True, "no evidence file recorded at backup time: comparison skipped")
        return True
    ok = True
    expected, actual = evidence.get("table_counts") or {}, restored["table_counts"]
    differing = sorted(t for t in set(expected) | set(actual) if expected.get(t) != actual.get(t))
    ok &= report.add("row counts", not differing,
                     f"{len(actual)} tables equal" if not differing else
                     "; ".join(f"{t}: backup {expected.get(t)} vs restored {actual.get(t)}" for t in differing[:10]))
    fp_expected, fp_actual = evidence.get("h14_fingerprint"), restored["h14_fingerprint"]
    ok &= report.add("H14 fingerprint", fp_expected == fp_actual,
                     f"{fp_actual}" if fp_expected == fp_actual else f"backup {fp_expected} vs restored {fp_actual}")
    ok &= report.add("KPI scorecard", evidence.get("kpi_scorecard") == restored["kpi_scorecard"],
                     "equal to the scorecard at backup time" if evidence.get("kpi_scorecard") ==
                     restored["kpi_scorecard"] else "differs from the scorecard at backup time")
    return bool(ok)


def verify_restore(
    config: DatabaseConfig,
    backup: Path,
    target: str = DEFAULT_TARGET,
    *,
    protected: tuple[str | None, ...] = (),
    mode: ToolMode | None = None,
    runner: Runner = run_command,
) -> RestoreReport:
    """Run every step of ``verify`` (module docstring) and return the report; never raises for a failed step."""
    from src.analytics.reports import run_report
    from src.database.verify_schema import verify_etl, verify_load, verify_quality, verify_warehouse
    from src.etl import extract_stage
    from src.etl.reconcile_warehouse import h14_outcome, run_reconciliation

    mode = mode or ToolMode()
    report = RestoreReport(backup, target)
    try:
        guard_target(target, protected=(config.dbname, *protected))
        report.add("target guard", True, f"{target} (new *_test database)")
        digest = verify_checksum(backup)
        report.add("checksum", True, digest)
        mode.check_available()
        entries = validate_dump(backup, config, mode, runner)
        report.add("archive readable", True, f"{entries} TOC entries")
        if database_exists(config, target):
            raise TargetExistsError(f"database {target!r} already exists; it is never overwritten. Drop it first "
                                    f"with: python -m src.database.verify_restore drop --target {target} "
                                    f"--confirm {target}")
        with database_connection(config, dbname=config.maintenance_db, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE DATABASE {} WITH ENCODING 'UTF8' TEMPLATE template0").format(
                sql.Identifier(target)))
        report.created = True
        report.add("target created", True, target)

        restore_args = ["--no-owner", "--no-privileges", "--exit-on-error", "-d", target]
        if mode.kind == "docker":
            restored = runner(mode.command("pg_restore", restore_args, config, stdin=True), env=child_env(config),
                              stdin_path=backup)
        else:
            restored = runner(mode.command("pg_restore", [*restore_args, str(backup)], config),
                              env=child_env(config))
        if restored.returncode != 0:
            report.add("pg_restore", False, mask(restored.stderr, config)[:500])
            report.exit_code = EXIT_RESTORE
            return report
        report.add("pg_restore", True, "--no-owner --no-privileges --exit-on-error")

        target_config = replace(config, dbname=target)
        with database_connection(target_config) as conn:
            problems = verify_warehouse(conn) + verify_etl(conn) + verify_load(conn) + verify_quality(conn)
            conn.rollback()
            conn.read_only = True
            with conn.transaction():
                counts = table_counts(conn)
        ok = report.add("schema", not problems, "warehouse, ETL, load and quality objects" if not problems
                        else "; ".join(problems[:5]))
        reconciliation = run_reconciliation(target_config, source_name=extract_stage.SOURCE_NAME)
        failed = [r.code for r in reconciliation.results if r.failed]
        ok &= report.add("reconciliation", reconciliation.passed,
                         f"{len(reconciliation.results)} checks; H14={h14_outcome(reconciliation)}"
                         + (f"; failed {', '.join(failed)}" if failed else ""))
        scorecard = run_report(target_config, EVIDENCE_REPORT)
        ok &= report.add("KPI scorecard report", scorecard.wrote_nothing and len(scorecard.rows) == 1,
                         f"{len(scorecard.rows)} row(s), read-only={scorecard.wrote_nothing}")
        h14 = next((r for r in reconciliation.results if r.code == "H14"), None)
        restored_evidence = {
            "table_counts": counts,
            "h14_fingerprint": None if h14 is None else h14.details.get("fingerprint"),
            "kpi_scorecard": {"columns": list(scorecard.columns),
                              "rows": [[str(v) for v in row] for row in scorecard.rows]},
        }
        evidence_file = evidence_path(backup)
        evidence = json.loads(evidence_file.read_text(encoding="utf-8")) if evidence_file.is_file() else None
        ok &= _compare(report, evidence, restored_evidence)
        report.exit_code = EXIT_OK if ok else EXIT_CHECK
    except UnsafeTargetError as exc:
        report.add("target guard", False, str(exc))
        report.exit_code = EXIT_CONFIG
    except BackupError as exc:
        report.add("backup", False, mask(exc, config))
        report.exit_code = EXIT_BACKUP
    except TargetExistsError as exc:
        report.add("target is new", False, str(exc))
        report.exit_code = EXIT_EXISTS
    except DatabaseConnectionError as exc:
        report.add("database", False, mask(exc, config))
        report.exit_code = EXIT_CONNECT
    except Exception as exc:
        report.add("unexpected error", False, mask(f"{type(exc).__name__}: {exc}", config))
        report.exit_code = EXIT_UNEXPECTED
    return report


def drop_restore_database(config: DatabaseConfig, target: str, confirm: str | None, *,
                          protected: tuple[str | None, ...] = ()) -> int:
    """The explicit, separate removal of a restore database (same guard, plus ``--confirm``)."""
    try:
        guard_target(target, protected=(config.dbname, *protected))
    except UnsafeTargetError as exc:
        logger.error("Refusing to drop: %s", exc)
        return EXIT_CONFIG
    if confirm != target:
        logger.error("Refusing to drop %r: --confirm must repeat the exact database name", target)
        return EXIT_CONFIG
    try:
        if not database_exists(config, target):
            logger.error("Database %r does not exist; nothing dropped", target)
            return EXIT_EXISTS
        with database_connection(config, dbname=config.maintenance_db, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(target)))
    except DatabaseConnectionError as exc:
        logger.error("%s", mask(exc, config))
        return EXIT_CONNECT
    except Exception as exc:
        logger.error("Drop failed: %s", mask(f"{type(exc).__name__}: {exc}", config))
        return EXIT_UNEXPECTED
    logger.info("Restore database %r dropped", target)
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify a backup by restoring it into a separate *_test database.")
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE, help="Path to the .env file")
    parser.add_argument("--log-file", type=Path, default=DEFAULT_LOG_FILE, help="Rotating log file")
    parser.add_argument("--test", action="store_true", help="Use the TEST_DB_* server settings")
    sub = parser.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify", help="Restore a backup into a new *_test database and check it")
    verify.add_argument("--backup", type=Path, required=True, help="The .dump file (with its .sha256 sidecar)")
    verify.add_argument("--target", default=DEFAULT_TARGET, help="New database to restore into (default %(default)s)")
    verify.add_argument("--mode", choices=("docker", "local"), default="docker", help="Client tools location")
    verify.add_argument("--container", default=DEFAULT_CONTAINER, help="Docker container (default %(default)s)")
    verify.add_argument("--pg-bin", type=Path, help="Local mode: folder of pg_restore (default: PATH)")
    drop = sub.add_parser("drop", help="Explicitly drop a restore database (guarded)")
    drop.add_argument("--target", required=True, help="The restore database to drop")
    drop.add_argument("--confirm", help="Repeat the exact name to confirm")
    args = parser.parse_args(argv)
    try:
        configure_logging(load_log_level(args.env_file), args.log_file)
    except ConfigurationError as exc:
        configure_logging("INFO", args.log_file)
        logger.error("Configuration error: %s", exc)
        return EXIT_CONFIG
    try:
        config = load_database_config(prefix=TEST_PREFIX if args.test else DEFAULT_PREFIX, env_file=args.env_file)
        protected = protected_names(args.env_file)
        mode = ToolMode(args.mode, args.container, args.pg_bin) if args.command == "verify" else None
    except ConfigurationError as exc:
        logger.error("Configuration error: %s", exc)
        return EXIT_CONFIG
    if args.command == "drop":
        return drop_restore_database(config, args.target, args.confirm, protected=protected)
    report = verify_restore(config, args.backup, args.target, protected=protected, mode=mode)
    (logger.info if report.exit_code == EXIT_OK else logger.error)("%s", report.summary())
    return report.exit_code


if __name__ == "__main__":
    sys.exit(main())
