"""Phase 11 (G12): validated, checksummed database backups with retention.

Usage (Windows: ``scripts\\backup_database.ps1`` wraps this command)::

    python -m src.database.backup                       # DB_NAME via the Docker container (default)
    python -m src.database.backup --keep 7 --container sales-warehouse-db
    python -m src.database.backup --mode local --pg-bin "C:\\Program Files\\PostgreSQL\\17\\bin"
    python -m src.database.backup --test                # the TEST_DB_* database instead

What one backup does, in order:

1. Read-only evidence (best effort): row count of every warehouse/audit/staging table,
   the H14 warehouse fingerprint and the KPI scorecard, read immediately before the dump.
2. ``pg_dump -Fc`` into ``backups/<db>_YYYYMMDD_HHMMSS.dump.partial``. In Docker mode it
   runs inside the container (``docker exec -e PGPASSWORD <container> pg_dump ...``), so the
   PostgreSQL 17 client tools of the server image are used and nothing is installed locally.
3. Validation: the file starts with the ``PGDMP`` signature and ``pg_restore --list``
   reads its table of contents (must contain the warehouse fact table).
4. The ``.partial`` file is renamed to ``.dump``; its SHA-256 goes into
   ``<file>.sha256`` (``sha256sum`` format) and the evidence into ``<file>.json``.
   The checksum is then verified against the file on disk.
5. Retention: only now, the oldest *valid* backups of the same database beyond ``--keep``
   (default 7) are deleted together with their sidecars. A backup is valid when its name
   matches the pattern, its ``.sha256`` sidecar exists and the checksum matches. Files that
   do not match the pattern (for example ``sales_warehouse_pre_phase5_*.dump``), invalid
   backups and ``.partial`` leftovers are never deleted; they are reported.

A failed or interrupted dump never replaces or deletes anything: its ``.partial`` file is
removed when the failure is seen (an interrupted run may leave one behind; it is ignored by
retention and reported). The password is passed only through the ``PGPASSWORD`` environment
variable of the child process, never on a command line, and is masked in every message.

Exit codes: 0 backup created and validated; 1 configuration or option error;
3 dump or validation failed (nothing replaced); 4 unexpected error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql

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
from src.database.connection import database_connection
from src.logging_config import configure_logging

logger = logging.getLogger(__name__)

DEFAULT_BACKUP_DIR = PROJECT_ROOT / "backups"
DEFAULT_LOG_FILE = PROJECT_ROOT / "logs" / "backup.log"
DEFAULT_CONTAINER = "sales-warehouse-db"
DEFAULT_KEEP = 7
DUMP_SIGNATURE = b"PGDMP"
REQUIRED_TOC_ENTRY = "TABLE DATA warehouse fact_sales"
EVIDENCE_SCHEMAS = ("warehouse", "audit", "staging")
EVIDENCE_REPORT = "kpi/01_kpi_scorecard"
COMMAND_TIMEOUT_SECONDS = 3600

EXIT_OK, EXIT_CONFIG, EXIT_FAILED, EXIT_UNEXPECTED = 0, 1, 3, 4

_NAME = re.compile(r"^(?P<db>[a-z_][a-z0-9_$]*)_(?P<stamp>\d{8}_\d{6})\.dump$")


class BackupError(RuntimeError):
    """A dump, validation or checksum step failed. The message never contains a password."""


# --- running the PostgreSQL client tools ------------------------------------------------------


@dataclass(frozen=True)
class ToolMode:
    """How the PostgreSQL client tools are reached: inside the Docker container, or locally."""

    kind: str = "docker"  # "docker" or "local"
    container: str = DEFAULT_CONTAINER
    pg_bin: Path | None = None  # local mode: folder of pg_dump/pg_restore (default: PATH)

    def __post_init__(self) -> None:
        if self.kind not in ("docker", "local"):
            raise ConfigurationError(f"Unknown tool mode {self.kind!r}; use docker or local")
        if self.kind == "docker" and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", self.container):
            raise ConfigurationError(f"Invalid Docker container name {self.container!r}")

    def tool(self, name: str) -> str:
        return str(self.pg_bin / name) if self.pg_bin is not None else name

    def command(self, tool: str, args: Sequence[str], config: DatabaseConfig, *, stdin: bool = False,
                connect: bool = True) -> list[str]:
        """The argv for ``tool``; connection options are added when ``connect`` (never a password)."""
        conn_args: list[str] = []
        if connect:
            conn_args = ["--no-password", "-U", config.user]
            if self.kind == "local":  # inside the container the server is the local default socket
                conn_args = ["--no-password", "-h", config.host, "-p", str(config.port), "-U", config.user]
        if self.kind == "docker":
            docker = ["docker", "exec"] + (["-i"] if stdin else []) + (["-e", "PGPASSWORD"] if connect else [])
            return [*docker, self.container, tool, *conn_args, *args]
        return [self.tool(tool), *conn_args, *args]

    def check_available(self) -> None:
        probe = "docker" if self.kind == "docker" else self.tool("pg_dump")
        if shutil.which(probe) is None and not Path(probe).is_file():
            hint = ("is Docker Desktop installed, running and on PATH?" if self.kind == "docker"
                    else "pass --pg-bin with the folder that contains pg_dump and pg_restore")
            raise BackupError(f"{probe} not found: {hint}")


Runner = Callable[..., "RunResult"]


@dataclass
class RunResult:
    returncode: int
    stderr: str = ""
    stdout: str = ""


def run_command(argv: Sequence[str], *, env: dict[str, str] | None = None, stdin_path: Path | None = None,
                stdout_path: Path | None = None, timeout: int = COMMAND_TIMEOUT_SECONDS) -> RunResult:
    """Run one client-tool command (no shell). Binary stdout goes to ``stdout_path`` when given."""
    stdin = stdin_path.open("rb") if stdin_path is not None else subprocess.DEVNULL
    stdout = stdout_path.open("wb") if stdout_path is not None else subprocess.PIPE
    try:
        done = subprocess.run(list(argv), stdin=stdin, stdout=stdout, stderr=subprocess.PIPE, env=env,
                              timeout=timeout, check=False)
    finally:
        if stdin_path is not None:
            stdin.close()
        if stdout_path is not None:
            stdout.close()
    out = done.stdout.decode("utf-8", "replace") if isinstance(done.stdout, bytes) else ""
    return RunResult(done.returncode, done.stderr.decode("utf-8", "replace"), out)


def child_env(config: DatabaseConfig) -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PGPASSWORD", None)
    if config.password:
        env["PGPASSWORD"] = config.password
    return env


def mask(text: str, config: DatabaseConfig) -> str:
    message = " ".join(str(text).split())
    return message.replace(config.password, "***") if config.password else message


# --- files, names and checksums ---------------------------------------------------------------


def backup_name(dbname: str, moment: datetime) -> str:
    return f"{dbname}_{moment:%Y%m%d_%H%M%S}.dump"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def checksum_path(dump: Path) -> Path:
    return dump.with_name(dump.name + ".sha256")


def evidence_path(dump: Path) -> Path:
    return dump.with_name(dump.name + ".json")


def write_checksum(dump: Path, digest: str) -> Path:
    sidecar = checksum_path(dump)
    temporary = sidecar.with_name(sidecar.name + ".partial")
    temporary.write_text(f"{digest}  {dump.name}\n", encoding="utf-8")
    os.replace(temporary, sidecar)
    return sidecar


def verify_checksum(dump: Path) -> str:
    """Raise BackupError unless the ``.sha256`` sidecar exists and matches the file; returns the digest."""
    sidecar = checksum_path(dump)
    if not dump.is_file():
        raise BackupError(f"backup file not found: {dump.as_posix()}")
    if not sidecar.is_file():
        raise BackupError(f"checksum file missing: {sidecar.as_posix()} (the backup cannot be trusted)")
    parts = sidecar.read_text(encoding="utf-8").split()
    if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[0].lower()) or parts[1].lstrip("*") != dump.name:
        raise BackupError(f"checksum file {sidecar.name} is not in '<sha256>  {dump.name}' format")
    actual = sha256_file(dump)
    if actual != parts[0].lower():
        raise BackupError(f"checksum MISMATCH for {dump.name}: expected {parts[0].lower()}, file has {actual}")
    return actual


@dataclass
class BackupFile:
    path: Path
    dbname: str
    stamp: str
    valid: bool
    problem: str = ""


def scan_backups(folder: Path, dbname: str) -> tuple[list[BackupFile], list[str]]:
    """Backups of ``dbname`` in ``folder`` (newest first) and the names of files that are not backups."""
    found: list[BackupFile] = []
    other: list[str] = []
    if not folder.is_dir():
        return found, other
    for entry in sorted(folder.iterdir()):
        if not entry.is_file() or entry.name.endswith((".sha256", ".json")):
            continue
        match = _NAME.match(entry.name)
        if match is None:
            if entry.name.endswith(".partial") or entry.name.startswith(dbname + "_"):
                other.append(entry.name)
            continue
        if match["db"] != dbname:  # another database's backup (e.g. *_pre_phase5_*): not ours to manage
            continue
        try:
            verify_checksum(entry)
            found.append(BackupFile(entry, match["db"], match["stamp"], True))
        except BackupError as exc:
            found.append(BackupFile(entry, match["db"], match["stamp"], False, str(exc)))
    found.sort(key=lambda b: b.stamp, reverse=True)
    return found, other


def apply_retention(folder: Path, dbname: str, keep: int, *, protect: Path) -> tuple[list[str], list[str]]:
    """Delete valid backups of ``dbname`` beyond the newest ``keep``, never ``protect``; return (deleted, reported)."""
    if keep < 1:
        raise ConfigurationError("--keep must be at least 1")
    backups, other = scan_backups(folder, dbname)
    valid = [b for b in backups if b.valid]
    if protect not in [b.path for b in valid[:keep]]:
        raise BackupError(f"retention refused: the new backup {protect.name} is not among the newest valid ones")
    deleted: list[str] = []
    for old in valid[keep:]:
        for path in (old.path, checksum_path(old.path), evidence_path(old.path)):
            if path.exists():
                path.unlink()
        deleted.append(old.path.name)
    reported = [f"{b.path.name}: {b.problem}" for b in backups if not b.valid]
    reported += [f"{name}: incomplete or unrecognised file" for name in other]
    return deleted, reported


# --- evidence and validation ------------------------------------------------------------------


def table_counts(conn: psycopg.Connection) -> dict[str, int]:
    """Exact row count of every base table in the warehouse, audit and staging schemas."""
    tables = conn.execute(
        "SELECT table_schema, table_name FROM information_schema.tables "
        "WHERE table_type = 'BASE TABLE' AND table_schema = ANY(%s) ORDER BY 1, 2", (list(EVIDENCE_SCHEMAS),)
    ).fetchall()
    counts: dict[str, int] = {}
    for schema, table in tables:
        statement = sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(schema, table))
        counts[f"{schema}.{table}"] = conn.execute(statement).fetchone()[0]
    return counts


def collect_evidence(config: DatabaseConfig) -> dict[str, Any]:
    """Read-only: table counts, the H14 fingerprint and the KPI scorecard of ``config``'s database."""
    from src.analytics.reports import run_report  # local imports: keep the CLI light
    from src.etl import extract_stage
    from src.etl.reconcile_warehouse import run_reconciliation

    with database_connection(config) as conn:
        conn.rollback()  # no transaction may be open when the session is switched to read-only
        conn.read_only = True
        with conn.transaction():
            counts = table_counts(conn)
    report = run_reconciliation(config, source_name=extract_stage.SOURCE_NAME)
    h14 = next((r for r in report.results if r.code == "H14"), None)
    scorecard = run_report(config, EVIDENCE_REPORT)
    return {
        "database": config.dbname,
        "table_counts": counts,
        "h14_fingerprint": None if h14 is None else h14.details.get("fingerprint"),
        "h14_outcome": None if h14 is None else h14.details.get("outcome"),
        "reconciliation_passed": report.passed,
        "kpi_scorecard": {"columns": list(scorecard.columns),
                          "rows": [[str(v) for v in row] for row in scorecard.rows]},
    }


def validate_dump(dump: Path, config: DatabaseConfig, mode: ToolMode, runner: Runner) -> int:
    """Signature + ``pg_restore --list``; returns the number of TOC entries."""
    if dump.stat().st_size == 0:
        raise BackupError(f"{dump.name} is empty")
    with dump.open("rb") as handle:
        if handle.read(len(DUMP_SIGNATURE)) != DUMP_SIGNATURE:
            raise BackupError(f"{dump.name} is not a pg_dump custom-format archive")
    if mode.kind == "docker":
        argv = mode.command("pg_restore", ["--list"], config, stdin=True, connect=False)
        listed = runner(argv, env=child_env(config), stdin_path=dump)
    else:
        argv = mode.command("pg_restore", ["--list", str(dump)], config, connect=False)
        listed = runner(argv, env=child_env(config))
    if listed.returncode != 0:
        raise BackupError(f"pg_restore --list failed for {dump.name}: {mask(listed.stderr, config)[:500]}")
    entries = [line for line in listed.stdout.splitlines() if line and not line.startswith(";")]
    if not any(REQUIRED_TOC_ENTRY in line for line in entries):
        raise BackupError(f"{dump.name} does not contain '{REQUIRED_TOC_ENTRY}' (not a warehouse backup)")
    return len(entries)


# --- the backup -------------------------------------------------------------------------------


@dataclass
class BackupResult:
    path: Path
    sha256: str
    size: int
    toc_entries: int
    evidence: bool
    deleted: list[str] = field(default_factory=list)
    reported: list[str] = field(default_factory=list)


def create_backup(
    config: DatabaseConfig,
    folder: Path = DEFAULT_BACKUP_DIR,
    *,
    mode: ToolMode | None = None,
    keep: int = DEFAULT_KEEP,
    runner: Runner = run_command,
    now: Callable[[], datetime] | None = None,
    with_evidence: bool = True,
) -> BackupResult:
    """Dump, validate, checksum and only then apply retention (see the module docstring)."""
    mode = mode or ToolMode()
    if keep < 1:
        raise ConfigurationError("--keep must be at least 1")
    mode.check_available()
    folder.mkdir(parents=True, exist_ok=True)
    final = folder / backup_name(config.dbname, (now or datetime.now)())
    partial = final.with_name(final.name + ".partial")
    if final.exists() or partial.exists():
        raise BackupError(f"{final.name} already exists; refusing to overwrite a backup")

    evidence: dict[str, Any] | None = None
    if with_evidence:
        try:
            evidence = collect_evidence(config)
        except Exception as exc:  # evidence is optional; the dump itself does not depend on it
            logger.warning("Evidence for the restore comparison not collected (%s): %s", type(exc).__name__,
                           mask(exc, config))

    logger.info("Dumping %s to %s (%s mode)", config.safe_target, partial.as_posix(), mode.kind)
    argv = mode.command("pg_dump", ["-Fc", "-d", config.dbname], config)
    try:
        dumped = runner(argv, env=child_env(config), stdout_path=partial)
        if dumped.returncode != 0:
            hint = ""
            if mode.kind == "docker" and "is not running" in dumped.stderr:
                hint = f" (start it: docker start {mode.container})"
            raise BackupError(f"pg_dump failed with exit code {dumped.returncode}{hint}: "
                              f"{mask(dumped.stderr, config)[:500]}")
        entries = validate_dump(partial, config, mode, runner)
    except BaseException:
        partial.unlink(missing_ok=True)  # never a valid backup; nothing else is touched
        raise

    os.replace(partial, final)
    digest = sha256_file(final)
    write_checksum(final, digest)
    if evidence is not None:
        evidence_path(final).write_text(json.dumps({**evidence, "backup": final.name, "sha256": digest},
                                                   indent=2, default=str) + "\n", encoding="utf-8")
    verify_checksum(final)
    size = final.stat().st_size
    logger.info("Backup %s validated: %d bytes, %d TOC entries, sha256 %s", final.name, size, entries, digest)
    deleted, reported = apply_retention(folder, config.dbname, keep, protect=final)
    for name in deleted:
        logger.info("Retention: deleted %s (older than the newest %d valid backups)", name, keep)
    for line in reported:
        logger.warning("Not deleted, please review: %s", line)
    return BackupResult(final, digest, size, entries, evidence is not None, deleted, reported)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create a validated, checksummed pg_dump backup with retention.")
    parser.add_argument("--test", action="store_true", help="Back up the test database (TEST_DB_* settings)")
    parser.add_argument("--mode", choices=("docker", "local"), default="docker",
                        help="Run pg_dump inside the Docker container (default) or from local client tools")
    parser.add_argument("--container", default=DEFAULT_CONTAINER, help="Docker container (default %(default)s)")
    parser.add_argument("--pg-bin", type=Path, help="Local mode: folder of pg_dump/pg_restore (default: PATH)")
    parser.add_argument("--backup-dir", type=Path, default=DEFAULT_BACKUP_DIR, help="Folder (default %(default)s)")
    parser.add_argument("--keep", type=int, default=DEFAULT_KEEP, help="Valid backups to keep (default %(default)s)")
    parser.add_argument("--no-evidence", action="store_true",
                        help="Skip the read-only evidence (counts, fingerprint, scorecard) for the restore check")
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
        mode = ToolMode(args.mode, args.container, args.pg_bin)
        if args.keep < 1:
            raise ConfigurationError("--keep must be at least 1")
    except ConfigurationError as exc:
        logger.error("Configuration error: %s", exc)
        return EXIT_CONFIG
    try:
        result = create_backup(config, args.backup_dir, mode=mode, keep=args.keep, with_evidence=not args.no_evidence)
    except BackupError as exc:
        logger.error("Backup FAILED (no existing backup was changed): %s", mask(exc, config))
        return EXIT_FAILED
    except Exception as exc:
        logger.error("Backup FAILED unexpectedly (no existing backup was changed): %s: %s", type(exc).__name__,
                     mask(exc, config))
        return EXIT_UNEXPECTED
    logger.info("Backup OK: %s (sha256 %s; evidence %s; %d deleted by retention)", result.path.as_posix(),
                result.sha256, "recorded" if result.evidence else "not recorded", len(result.deleted))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
