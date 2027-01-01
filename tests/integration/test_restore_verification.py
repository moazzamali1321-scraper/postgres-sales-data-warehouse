"""Phase 11 (G12): backup and restore verification against real PostgreSQL, *_test databases only.

The local-mode tests need ``pg_dump`` and ``pg_restore`` on PATH, not older than the
server, and skip otherwise. A scratch
source database is filled by the pipeline, backed up into ``tmp_path`` and restored into
a second scratch database; both are ``p11s_*_test`` databases created and dropped by
``scratch_db``. The Docker path is exercised with a stand-in ``docker`` command that runs
the same client tools locally (Linux/macOS only); set ``SALES_DWH_TEST_DOCKER_CONTAINER``
to run it through a real container instead (it must serve the TEST_DB_* server).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from src.database import backup as bk
from src.database import verify_restore as vr
from src.database.connection import get_connection
from src.database.init_db import initialise_database
from src.pipeline import run_pipeline as rp
from tests.csv_factory import valid_rows, write_csv
from tests.integration.scratch_db import scratch_database

pytestmark = pytest.mark.integration

_NO_LOCAL_TOOLS = shutil.which("pg_dump") is None or shutil.which("pg_restore") is None
needs_local_tools = pytest.mark.skipif(_NO_LOCAL_TOOLS, reason="pg_dump/pg_restore not on PATH (local tools needed)")
client_not_older = pytest.mark.usefixtures("_client_tools_not_older_than_the_server")

LOCAL = bk.ToolMode("local")


@pytest.fixture
def _client_tools_not_older_than_the_server(initialised_test_db):
    """pg_dump refuses a newer server; skip with a clear reason instead of failing."""
    out = subprocess.run(["pg_dump", "--version"], capture_output=True, text=True, check=False).stdout
    match = re.search(r"(\d+)(?:\.\d+)?", out)
    with get_connection(initialised_test_db, autocommit=True) as conn:
        server_major = int(conn.execute("SHOW server_version_num").fetchone()[0]) // 10000
    if match is None or int(match.group(1)) < server_major:
        pytest.skip(f"local pg_dump ({out.strip() or 'unknown'}) is older than the server ({server_major})")


@pytest.fixture
def filled_source(initialised_test_db, tmp_path):
    with scratch_database(initialised_test_db, "bksrc") as source:
        initialise_database(source)
        result = rp.run_pipeline(source, rp.PipelineOptions(source_file=write_csv(tmp_path / "s.csv", valid_rows(12)),
                                                            record=True))
        assert result.exit_code == 0, result.summary_line()
        yield source


def _restore_target(initialised_test_db):
    return scratch_database(initialised_test_db, "restore", create=False)


def protected(config) -> tuple[str, ...]:
    return (os.environ.get("DB_NAME", ""), config.dbname)


@needs_local_tools
@client_not_older
def test_backup_then_restore_verifies_every_check(filled_source, initialised_test_db, tmp_path):
    result = bk.create_backup(filled_source, tmp_path / "backups", mode=LOCAL)
    evidence = json.loads(bk.evidence_path(result.path).read_text(encoding="utf-8"))
    assert evidence["table_counts"]["warehouse.fact_sales"] == 12 and evidence["h14_fingerprint"]
    with _restore_target(initialised_test_db) as target:
        report = vr.verify_restore(filled_source, result.path, target.dbname, mode=LOCAL,
                                   protected=protected(initialised_test_db))
        assert report.exit_code == vr.EXIT_OK, report.summary()
        names = {c.name: c.passed for c in report.checks}
        for name in ("checksum", "archive readable", "pg_restore", "schema", "reconciliation", "row counts",
                     "H14 fingerprint", "KPI scorecard"):
            assert names[name], report.summary()
        with get_connection(target, autocommit=True) as conn:
            assert conn.execute("SELECT count(*) FROM warehouse.fact_sales").fetchone()[0] == 12
        # never overwritten: a second verification into the same target is refused and changes nothing
        again = vr.verify_restore(filled_source, result.path, target.dbname, mode=LOCAL)
        assert again.exit_code == vr.EXIT_EXISTS
        # explicit, guarded drop
        assert vr.drop_restore_database(filled_source, target.dbname, "wrong") == vr.EXIT_CONFIG
        assert vr.drop_restore_database(filled_source, target.dbname, target.dbname) == vr.EXIT_OK
        assert not vr.database_exists(filled_source, target.dbname)


@needs_local_tools
@client_not_older
def test_corrupted_backup_is_refused_before_a_database_is_created(filled_source, initialised_test_db, tmp_path):
    result = bk.create_backup(filled_source, tmp_path / "backups", mode=LOCAL, with_evidence=False)
    data = bytearray(result.path.read_bytes())
    data[len(data) // 2] ^= 0xFF
    result.path.write_bytes(bytes(data))
    with _restore_target(initialised_test_db) as target:
        report = vr.verify_restore(filled_source, result.path, target.dbname, mode=LOCAL)
        assert report.exit_code == vr.EXIT_BACKUP and not report.created
        assert not vr.database_exists(filled_source, target.dbname)


@needs_local_tools
@client_not_older
def test_changed_data_after_restore_is_reported_as_a_mismatch(filled_source, initialised_test_db, tmp_path):
    result = bk.create_backup(filled_source, tmp_path / "backups", mode=LOCAL)
    evidence_file = bk.evidence_path(result.path)
    evidence = json.loads(evidence_file.read_text(encoding="utf-8"))
    evidence["table_counts"]["warehouse.fact_sales"] += 1  # simulate evidence that does not match the archive
    evidence_file.write_text(json.dumps(evidence), encoding="utf-8")
    with _restore_target(initialised_test_db) as target:
        report = vr.verify_restore(filled_source, result.path, target.dbname, mode=LOCAL)
        assert report.exit_code == vr.EXIT_CHECK
        assert not {c.name: c.passed for c in report.checks}["row counts"]


@needs_local_tools
@client_not_older
def test_restore_target_guard_protects_the_configured_test_database(filled_source, initialised_test_db, tmp_path):
    result = bk.create_backup(filled_source, tmp_path / "backups", mode=LOCAL, with_evidence=False)
    report = vr.verify_restore(filled_source, result.path, initialised_test_db.dbname, mode=LOCAL,
                               protected=protected(initialised_test_db))
    assert report.exit_code == vr.EXIT_CONFIG and not report.created


@needs_local_tools
@client_not_older
def test_retention_and_cli_on_a_scratch_database(filled_source, tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_DB_NAME", filled_source.dbname)
    folder = tmp_path / "backups"
    args = ["--test", "--mode", "local", "--backup-dir", str(folder), "--keep", "2", "--no-evidence",
            "--log-file", str(tmp_path / "backup.log")]
    stamps = iter(["20270101_020000", "20270102_020000", "20270103_020000"])
    real_now = bk.datetime

    class FixedClock(real_now):
        @classmethod
        def now(cls, tz=None):
            return real_now.strptime(next(stamps), "%Y%m%d_%H%M%S")

    monkeypatch.setattr(bk, "datetime", FixedClock)
    for _ in range(3):
        assert bk.main(args) == bk.EXIT_OK
    assert sorted(p.name for p in folder.glob("*.dump")) == [
        f"{filled_source.dbname}_20270102_020000.dump", f"{filled_source.dbname}_20270103_020000.dump"]
    log = (tmp_path / "backup.log").read_text(encoding="utf-8")
    if filled_source.password:
        assert filled_source.password not in log


def _fake_docker(tmp_path: Path, config) -> Path:
    """A stand-in ``docker`` that runs ``docker exec ... <tool> args`` with the local tools."""
    folder = tmp_path / "fake-docker-bin"
    folder.mkdir()
    log = tmp_path / "docker-calls.log"
    script = folder / "docker"
    script.write_text(f"""#!{sys.executable}
import os, sys
args = sys.argv[1:]
with open({str(log)!r}, "a", encoding="utf-8") as handle:
    handle.write(" ".join(args) + "\\n")
assert args[0] == "exec", args
args = args[1:]
while args[0] in ("-i", "-e"):
    args = args[2:] if args[0] == "-e" else args[1:]
container, tool, rest = args[0], args[1], args[2:]
assert container == "fake-container", container
os.environ["PGHOST"], os.environ["PGPORT"] = {config.host!r}, {str(config.port)!r}
os.execvp(tool, [tool, *rest])
""", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return folder


@needs_local_tools
@client_not_older
@pytest.mark.skipif(os.name == "nt", reason="the stand-in docker command is a POSIX script")
def test_docker_mode_commands_work_end_to_end_with_a_stand_in_docker(filled_source, initialised_test_db, tmp_path,
                                                                      monkeypatch):
    monkeypatch.setenv("PATH", f"{_fake_docker(tmp_path, filled_source)}{os.pathsep}{os.environ['PATH']}")
    mode = bk.ToolMode("docker", "fake-container")
    result = bk.create_backup(filled_source, tmp_path / "backups", mode=mode)
    with _restore_target(initialised_test_db) as target:
        report = vr.verify_restore(filled_source, result.path, target.dbname, mode=mode)
        assert report.exit_code == vr.EXIT_OK, report.summary()
    calls = (tmp_path / "docker-calls.log").read_text(encoding="utf-8").splitlines()
    assert any(" pg_dump " in f" {c} " and "-e PGPASSWORD" in c for c in calls)
    assert any("exec -i fake-container pg_restore --list" in c for c in calls)
    assert any("pg_restore" in c and "--no-owner" in c and "-d " + target.dbname in c for c in calls)
    if filled_source.password:
        assert all(filled_source.password not in c for c in calls)


@pytest.mark.skipif(not os.environ.get("SALES_DWH_TEST_DOCKER_CONTAINER"),
                    reason="set SALES_DWH_TEST_DOCKER_CONTAINER to test through a real container")
def test_real_docker_container(filled_source, initialised_test_db, tmp_path):
    mode = bk.ToolMode("docker", os.environ["SALES_DWH_TEST_DOCKER_CONTAINER"])
    result = bk.create_backup(filled_source, tmp_path / "backups", mode=mode)
    with _restore_target(initialised_test_db) as target:
        report = vr.verify_restore(filled_source, result.path, target.dbname, mode=mode)
        assert report.exit_code == vr.EXIT_OK, report.summary()
