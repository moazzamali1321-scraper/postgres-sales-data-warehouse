"""Unit tests for Phase 11 backups and restore verification (no database, fake client tools)."""

from __future__ import annotations

import itertools
from datetime import datetime
from pathlib import Path

import pytest

from src.database import backup as bk
from src.database import verify_restore as vr
from src.database.config import ConfigurationError, DatabaseConfig

PASSWORD = "S3cret-Backup-Pw"
CONFIG = DatabaseConfig(host="localhost", port=5433, dbname="sales_warehouse", user="sales_admin", password=PASSWORD)
TOC = "; Archive created\n1; 2615 2200 SCHEMA - warehouse x\n3; 0 16400 TABLE DATA warehouse fact_sales x\n"


@pytest.fixture(autouse=True)
def _tools_on_path(monkeypatch):
    monkeypatch.setattr(bk.shutil, "which", lambda name: f"/usr/bin/{name}")


class FakeTools:
    """Plays pg_dump / pg_restore --list; records every argv and env."""

    def __init__(self, *, dump_code: int = 0, list_code: int = 0, toc: str = TOC, payload: bytes = b"PGDMP-data",
                 raise_on_dump: BaseException | None = None) -> None:
        self.calls: list[list[str]] = []
        self.envs: list[dict] = []
        self.dump_code, self.list_code, self.toc, self.payload = dump_code, list_code, toc, payload
        self.raise_on_dump = raise_on_dump

    def __call__(self, argv, *, env=None, stdin_path=None, stdout_path=None, timeout=None):
        self.calls.append(list(argv))
        self.envs.append(dict(env or {}))
        if "pg_dump" in argv:
            stdout_path.write_bytes(self.payload)
            if self.raise_on_dump:
                raise self.raise_on_dump
            return bk.RunResult(self.dump_code, f"pg_dump: error: password {PASSWORD} wrong" if self.dump_code else "")
        if "--list" in argv:
            return bk.RunResult(self.list_code, "pg_restore: error: bad" if self.list_code else "", self.toc)
        return bk.RunResult(0)


def clock(*stamps: str):
    moments = iter(datetime.strptime(s, "%Y%m%d_%H%M%S") for s in stamps)
    return lambda: next(moments)


def backup(tmp_path, tools, *stamps, keep=7):
    return bk.create_backup(CONFIG, tmp_path, mode=bk.ToolMode(), keep=keep, runner=tools,
                            now=clock(*stamps), with_evidence=False)


# --- commands -----------------------------------------------------------------------------------


def test_docker_dump_command_passes_the_password_by_name_only():
    argv = bk.ToolMode("docker", "sales-warehouse-db").command("pg_dump", ["-Fc", "-d", "sales_warehouse"], CONFIG)
    assert argv == ["docker", "exec", "-e", "PGPASSWORD", "sales-warehouse-db", "pg_dump", "--no-password", "-U",
                    "sales_admin", "-Fc", "-d", "sales_warehouse"]
    assert PASSWORD not in " ".join(argv)


def test_docker_list_and_restore_read_stdin():
    mode = bk.ToolMode()
    assert mode.command("pg_restore", ["--list"], CONFIG, stdin=True, connect=False) == [
        "docker", "exec", "-i", "sales-warehouse-db", "pg_restore", "--list"]
    restore = mode.command("pg_restore", ["--no-owner", "-d", "x_test"], CONFIG, stdin=True)
    assert restore[:5] == ["docker", "exec", "-i", "-e", "PGPASSWORD"]


def test_local_commands_use_host_port_and_pg_bin(tmp_path):
    argv = bk.ToolMode("local", pg_bin=tmp_path).command("pg_dump", ["-Fc"], CONFIG)
    assert argv[:8] == [str(tmp_path / "pg_dump"), "--no-password", "-h", "localhost", "-p", "5433", "-U",
                        "sales_admin"]
    assert PASSWORD not in " ".join(argv)


def test_restore_never_uses_clean_or_create():
    source = Path(vr.__file__).read_text(encoding="utf-8").split("def verify_restore", 1)[1]
    assert '"--clean"' not in source and '"--create"' not in source and "--no-owner" in source


@pytest.mark.parametrize("name", ["bad;name", "a b", "-rm", ""])
def test_unsafe_container_names_are_rejected(name):
    with pytest.raises(ConfigurationError):
        bk.ToolMode("docker", name)


def test_unknown_mode_is_rejected():
    with pytest.raises(ConfigurationError):
        bk.ToolMode("ssh")


def test_child_env_carries_the_password_only_in_pgpassword(monkeypatch):
    monkeypatch.setenv("PGPASSWORD", "stale")
    env = bk.child_env(CONFIG)
    assert env["PGPASSWORD"] == PASSWORD
    no_password = bk.child_env(DatabaseConfig("h", 1, "d", "u"))
    assert "PGPASSWORD" not in no_password


def test_missing_tools_are_reported_clearly(monkeypatch):
    monkeypatch.setattr(bk.shutil, "which", lambda name: None)
    with pytest.raises(bk.BackupError, match="Docker Desktop"):
        bk.ToolMode().check_available()
    with pytest.raises(bk.BackupError, match="--pg-bin"):
        bk.ToolMode("local").check_available()


# --- checksum -----------------------------------------------------------------------------------


def test_checksum_round_trip_and_mismatch(tmp_path):
    dump = tmp_path / "sales_warehouse_20270101_020000.dump"
    dump.write_bytes(b"PGDMP-abc")
    bk.write_checksum(dump, bk.sha256_file(dump))
    assert bk.verify_checksum(dump) == bk.sha256_file(dump)
    dump.write_bytes(b"PGDMP-abd")
    with pytest.raises(bk.BackupError, match="MISMATCH"):
        bk.verify_checksum(dump)


def test_missing_or_malformed_checksum_is_an_error(tmp_path):
    dump = tmp_path / "sales_warehouse_20270101_020000.dump"
    dump.write_bytes(b"PGDMP")
    with pytest.raises(bk.BackupError, match="missing"):
        bk.verify_checksum(dump)
    bk.checksum_path(dump).write_text("nonsense\n", encoding="utf-8")
    with pytest.raises(bk.BackupError, match="format"):
        bk.verify_checksum(dump)
    bk.checksum_path(dump).write_text(f"{'a' * 64}  other.dump\n", encoding="utf-8")
    with pytest.raises(bk.BackupError, match="format"):
        bk.verify_checksum(dump)


# --- create_backup ------------------------------------------------------------------------------


def test_backup_is_validated_checksummed_and_named(tmp_path):
    tools = FakeTools()
    result = backup(tmp_path, tools, "20270101_020000")
    assert result.path.name == "sales_warehouse_20270101_020000.dump"
    assert bk.verify_checksum(result.path) == result.sha256
    assert not list(tmp_path.glob("*.partial"))
    assert any("--list" in call for call in tools.calls)
    assert all(PASSWORD not in " ".join(call) for call in tools.calls)


@pytest.mark.parametrize(("tools", "message"), [
    (FakeTools(dump_code=1), "pg_dump failed"),
    (FakeTools(payload=b"not an archive"), "not a pg_dump"),
    (FakeTools(payload=b""), "empty"),
    (FakeTools(list_code=1), "pg_restore --list failed"),
    (FakeTools(toc="; empty\n"), "fact_sales"),
])
def test_failed_backup_leaves_no_file_and_never_touches_older_backups(tmp_path, tools, message):
    older = backup(tmp_path, FakeTools(), "20261201_020000").path
    before = sorted(p.name for p in tmp_path.iterdir())
    with pytest.raises(bk.BackupError, match=message) as exc:
        backup(tmp_path, tools, "20270101_020000", keep=1)
    assert PASSWORD not in str(exc.value)
    assert sorted(p.name for p in tmp_path.iterdir()) == before
    assert bk.verify_checksum(older)


def test_interrupted_backup_removes_its_partial_file(tmp_path):
    with pytest.raises(KeyboardInterrupt):
        backup(tmp_path, FakeTools(raise_on_dump=KeyboardInterrupt()), "20270101_020000")
    assert list(tmp_path.iterdir()) == []


def test_existing_backup_name_is_never_overwritten(tmp_path):
    first = backup(tmp_path, FakeTools(), "20270101_020000")
    content = first.path.read_bytes()
    with pytest.raises(bk.BackupError, match="refusing to overwrite"):
        backup(tmp_path, FakeTools(payload=b"PGDMP-other"), "20270101_020000")
    assert first.path.read_bytes() == content


def test_retention_keeps_the_seven_newest_valid_backups(tmp_path):
    stamps = [f"202701{day:02d}_020000" for day in range(1, 11)]
    for stamp in stamps:
        result = backup(tmp_path, FakeTools(), stamp)
    names = sorted(p.name for p in tmp_path.glob("*.dump"))
    assert names == [f"sales_warehouse_{s}.dump" for s in stamps[-7:]]
    assert len(list(tmp_path.glob("*.sha256"))) == 7
    assert result.deleted == ["sales_warehouse_20270103_020000.dump"]


def test_retention_never_deletes_invalid_foreign_or_partial_files(tmp_path):
    foreign = tmp_path / "sales_warehouse_pre_phase5_20261227_104004.dump"
    foreign.write_bytes(b"PGDMP-old")
    test_db = tmp_path / "sales_warehouse_test_20260101_000000.dump"
    test_db.write_bytes(b"PGDMP-test")
    leftover = tmp_path / "sales_warehouse_20260101_000000.dump.partial"
    leftover.write_bytes(b"PGDMP")
    invalid = tmp_path / "sales_warehouse_20260102_000000.dump"
    invalid.write_bytes(b"PGDMP-no-sidecar")
    stamps = (f"202701{day:02d}_020000" for day in itertools.count(1))
    for _ in range(3):
        result = backup(tmp_path, FakeTools(), next(stamps), keep=1)
    assert foreign.exists() and test_db.exists() and leftover.exists() and invalid.exists()
    assert len([p for p in tmp_path.glob("sales_warehouse_2027*.dump")]) == 1
    assert any("sales_warehouse_20260102_000000.dump" in line for line in result.reported)
    assert any(leftover.name in line for line in result.reported)


def test_keep_must_be_positive(tmp_path):
    with pytest.raises(ConfigurationError):
        backup(tmp_path, FakeTools(), "20270101_020000", keep=0)


def test_cli_rejects_bad_options_before_running_anything(tmp_path, monkeypatch):
    monkeypatch.setattr(bk, "create_backup", lambda *a, **k: pytest.fail("must not run"))
    for key, value in {"DB_HOST": "h", "DB_PORT": "5433", "DB_NAME": "sales_warehouse", "DB_USER": "u"}.items():
        monkeypatch.setenv(key, value)
    common = ["--env-file", str(tmp_path / "absent.env"), "--log-file", str(tmp_path / "b.log")]
    assert bk.main([*common, "--keep", "0"]) == bk.EXIT_CONFIG
    assert bk.main([*common, "--container", "x;rm"]) == bk.EXIT_CONFIG


def test_cli_maps_backup_failure_to_exit_three(tmp_path, monkeypatch):
    for key, value in {"DB_HOST": "h", "DB_PORT": "5433", "DB_NAME": "sales_warehouse", "DB_USER": "u",
                       "DB_PASSWORD": PASSWORD}.items():
        monkeypatch.setenv(key, value)

    def failing(*args, **kwargs):
        raise bk.BackupError(f"pg_dump failed: {PASSWORD}")

    monkeypatch.setattr(bk, "create_backup", failing)
    log = tmp_path / "b.log"
    assert bk.main(["--env-file", str(tmp_path / "absent.env"), "--log-file", str(log)]) == bk.EXIT_FAILED
    assert PASSWORD not in log.read_text(encoding="utf-8")


# --- restore target guard -----------------------------------------------------------------------


@pytest.mark.parametrize("target", ["sales_warehouse", "sales_warehouse_test", "SALES_WAREHOUSE_TEST", "postgres",
                                    "template1", "restore", "bad-name_test", "x;drop_test"])
def test_unsafe_restore_targets_are_refused(target):
    with pytest.raises(vr.UnsafeTargetError):
        vr.guard_target(target, protected=("sales_warehouse", "sales_warehouse_test"))


def test_default_restore_target_is_accepted():
    assert vr.guard_target(vr.DEFAULT_TARGET, protected=("sales_warehouse", "sales_warehouse_test")) == (
        "sales_warehouse_restore_test")


def _no_database(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("no database access expected")

    monkeypatch.setattr(vr, "database_connection", refuse)
    monkeypatch.setattr(vr, "database_exists", refuse)


def test_unsafe_target_is_refused_before_the_backup_is_read(tmp_path, monkeypatch):
    _no_database(monkeypatch)
    report = vr.verify_restore(CONFIG, tmp_path / "missing.dump", "sales_warehouse", runner=FakeTools())
    assert report.exit_code == vr.EXIT_CONFIG and not report.created


def test_checksum_is_verified_before_any_database_access(tmp_path, monkeypatch):
    _no_database(monkeypatch)
    dump = backup(tmp_path, FakeTools(), "20270101_020000").path
    dump.write_bytes(dump.read_bytes() + b"x")
    tools = FakeTools()
    report = vr.verify_restore(CONFIG, dump, runner=tools)
    assert report.exit_code == vr.EXIT_BACKUP and tools.calls == []
    assert "MISMATCH" in report.summary() or any("MISMATCH" in c.detail for c in report.checks)


def test_backup_without_checksum_file_is_refused(tmp_path, monkeypatch):
    _no_database(monkeypatch)
    dump = tmp_path / "sales_warehouse_pre_phase5_20261227_104004.dump"
    dump.write_bytes(b"PGDMP")
    assert vr.verify_restore(CONFIG, dump, runner=FakeTools()).exit_code == vr.EXIT_BACKUP


def test_existing_target_is_never_overwritten(tmp_path, monkeypatch):
    dump = backup(tmp_path, FakeTools(), "20270101_020000").path
    monkeypatch.setattr(vr, "database_exists", lambda config, name: True)
    monkeypatch.setattr(vr, "database_connection", lambda *a, **k: pytest.fail("must not connect to create"))
    tools = FakeTools()
    report = vr.verify_restore(CONFIG, dump, runner=tools)
    assert report.exit_code == vr.EXIT_EXISTS and not report.created
    assert not any("--no-owner" in call for call in tools.calls)


def test_drop_requires_the_guard_and_an_exact_confirmation(monkeypatch):
    monkeypatch.setattr(vr, "database_exists", lambda *a: pytest.fail("must not connect"))
    assert vr.drop_restore_database(CONFIG, "sales_warehouse", "sales_warehouse") == vr.EXIT_CONFIG
    assert vr.drop_restore_database(CONFIG, "x_restore_test", None) == vr.EXIT_CONFIG
    assert vr.drop_restore_database(CONFIG, "x_restore_test", "x_restore_tes") == vr.EXIT_CONFIG
    assert vr.drop_restore_database(CONFIG, "sales_warehouse_test", "sales_warehouse_test",
                                    protected=("sales_warehouse", "sales_warehouse_test")) == vr.EXIT_CONFIG


def test_exit_codes_are_distinct():
    assert len({vr.EXIT_OK, vr.EXIT_CONFIG, vr.EXIT_CONNECT, vr.EXIT_BACKUP, vr.EXIT_EXISTS, vr.EXIT_RESTORE,
                vr.EXIT_CHECK, vr.EXIT_UNEXPECTED}) == 8
