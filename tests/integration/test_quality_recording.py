"""Phase 8 integration tests, Steps 7-9 and 11: --record, baseline acceptance,
audit.v_quality_check_history, insert-only history, locking and the complete
detection / acceptance workflow across loads and sources (test database only).
"""
from __future__ import annotations

import dataclasses
import threading
import time

import psycopg
import pytest

from src.database.connection import get_connection
from src.etl import accept_quality_baseline, extract_stage, quality_runs, reconcile_warehouse
from src.etl.quality_runs import AcceptanceRefused, accept_run, record_run
from src.etl.reconcile_warehouse import run_reconciliation
from tests.csv_factory import valid_rows
from tests.integration.load_helpers import Worker, success_batch

QUALITY_ROWS = "SELECT (SELECT count(*) FROM audit.quality_run), (SELECT count(*) FROM audit.quality_baseline)"
ALL_ROWS = ("SELECT 'run', run_id, row_to_json(r)::text FROM audit.quality_run AS r UNION ALL "
            "SELECT 'baseline', baseline_id, row_to_json(b)::text FROM audit.quality_baseline AS b ORDER BY 1, 2")


@pytest.fixture
def cli(load_env, monkeypatch, tmp_path):
    """Run the two commands against the test database for the test source."""
    env = load_env
    monkeypatch.setattr(reconcile_warehouse, "SOURCE_NAME", env.source)
    monkeypatch.setattr(accept_quality_baseline, "SOURCE_NAME", env.source)
    log = tmp_path / "phase8.log"

    class Cli:
        def reconcile(self, *args: str) -> int:
            return reconcile_warehouse.main(["--test", "--log-file", str(log), *args])

        def accept(self, *args: str) -> int:
            return accept_quality_baseline.main(["--test", "--log-file", str(log), *args])

        def log(self) -> str:
            return log.read_text(encoding="utf-8")

    return Cli()


def runs(env) -> list[tuple]:
    return env.rows("SELECT run_id, passed, exit_code, h14_status, h14_outcome, compared_baseline_id "
                    "FROM audit.quality_run WHERE source_name = %s ORDER BY run_id", (env.source,))


def baselines(env) -> list[tuple]:
    return env.rows("SELECT baseline_id, run_id, kind FROM audit.quality_baseline WHERE source_name = %s "
                    "ORDER BY baseline_id", (env.source,))


def loaded(env, rows=None) -> None:
    success_batch(env, rows or valid_rows(2, start=100 + len(env.batch_ids) * 10))
    assert env.load().status == "LOADED"


def hand_edit(env) -> None:  # seen only by H14
    env.conn.execute("INSERT INTO warehouse.dim_ship_mode (ship_mode_name) VALUES ('Same Day')")


def latest_run(env) -> int:
    return runs(env)[-1][0]


# --- Step 7: --record ---------------------------------------------------------


def test_default_reconciliation_writes_nothing(load_env, cli):
    env = load_env
    loaded(env)
    before = env.rows(QUALITY_ROWS)
    assert cli.reconcile() == 0
    assert env.rows(QUALITY_ROWS) == before and runs(env) == []


def test_record_of_a_passed_run_adds_the_run_and_an_automatic_baseline(load_env, cli):
    env = load_env
    loaded(env)
    assert cli.reconcile("--record") == 0
    [(run_id, passed, exit_code, status, outcome, compared)] = runs(env)
    assert (passed, exit_code, status, outcome, compared) == (True, 0, "PASS", "no_trusted_baseline", None)
    assert baselines(env) == [(baselines(env)[0][0], run_id, "automatic")]
    assert f"Quality run {run_id} recorded; automatic baseline" in cli.log()
    [(started, finished, recorded, snapshot, read_only, results, expect)] = env.rows(
        "SELECT snapshot_started_at, checks_finished_at, recorded_at, db_snapshot, read_only_verified, results, "
        "expect_baseline FROM audit.quality_run WHERE run_id = %s", (run_id,))
    assert started <= finished <= recorded and read_only and expect is False
    assert snapshot.count(":") == 2
    assert list(results) == sorted(reconcile_warehouse.CORE_CHECKS)  # H09 only with --expect-baseline
    assert results["H14"]["details"]["outcome"] == "no_trusted_baseline"


def test_repeated_runs_add_a_baseline_only_for_a_new_state_and_never_change_history(load_env, cli):
    env = load_env
    loaded(env)
    assert cli.reconcile("--record") == 0
    assert cli.reconcile("--record") == 0  # same state: no new baseline
    assert [b[1] for b in baselines(env)] == [runs(env)[0][0]]
    assert "no new baseline (state unchanged since baseline" in cli.log()
    history = env.rows(ALL_ROWS)

    loaded(env)  # a load changes the fingerprint and the load count
    assert cli.reconcile("--record") == 0
    assert runs(env)[-1][4] == "loads_since_baseline" and len(baselines(env)) == 2

    assert env.load(batch_id=env.batch_ids[-1], reprocess=True).status == "LOADED"  # same data, one more load
    assert cli.reconcile("--record") == 0
    assert len(baselines(env)) == 3  # the load count is part of the state
    fingerprints = env.rows("SELECT DISTINCT fingerprint FROM audit.quality_baseline WHERE source_name = %s "
                            "AND baseline_id IN (%s, %s)", (env.source, *[b[0] for b in baselines(env)[1:]]))
    assert len(fingerprints) == 1  # ... although the warehouse itself did not change

    current = {(kind, key): text for kind, key, text in env.rows(ALL_ROWS)}
    assert all(current[(kind, key)] == text for kind, key, text in history)  # insert-only: nothing changed


def test_record_of_a_failed_run_keeps_exit_3_and_adds_no_baseline(load_env, cli):
    env = load_env
    loaded(env)
    assert cli.reconcile("--record") == 0
    hand_edit(env)
    assert cli.reconcile("--record") == 3
    assert runs(env)[-1][1:5] == (False, 3, "FAIL", "changed_since_trusted_baseline")
    assert len(baselines(env)) == 1
    assert "no new baseline (the run did not pass" in cli.log()


def test_recording_failure_exit_codes_and_not_recorded_message(load_env, cli, monkeypatch):
    env = load_env
    loaded(env)
    with get_connection(env.config, autocommit=True) as holder, holder.transaction():
        holder.execute("LOCK TABLE audit.quality_baseline IN SHARE ROW EXCLUSIVE MODE")
        started = time.monotonic()
        assert cli.reconcile("--record") == 6  # passed, but could not be recorded (lock_timeout 5 s)
        assert time.monotonic() - started >= 4.5
    assert "Quality run NOT recorded" in cli.log() and "LockNotAvailable" in cli.log()
    assert runs(env) == [] and baselines(env) == []  # nothing half-written

    def broken(config, report):
        raise psycopg.OperationalError("connection lost")

    monkeypatch.setattr(reconcile_warehouse, "record_run", broken)
    env.conn.execute("UPDATE warehouse.fact_sales SET quantity = quantity + 1 WHERE batch_id = %s",
                     (env.batch_ids[0],))  # H04 fails
    assert cli.reconcile("--record") == 3  # a failed reconciliation stays 3
    assert cli.log().count("Quality run NOT recorded") == 2 and runs(env) == []


# --- Step 8: acceptance -------------------------------------------------------


def test_complete_detection_and_acceptance_workflow_across_loads(load_env, cli):
    env = load_env
    loaded(env)
    assert cli.reconcile("--record") == 0  # automatic baseline
    hand_edit(env)
    assert cli.reconcile("--record") == 3  # detected
    detection = latest_run(env)
    for _ in range(2):  # loads do not clear an open detection
        loaded(env)
        assert cli.reconcile("--record") == 3
        assert runs(env)[-1][4] == "unresolved_detection"
    assert len(baselines(env)) == 1  # a failed run never becomes a baseline by itself

    to_accept = latest_run(env)
    assert cli.accept("--run-id", str(to_accept), "--reason", "Same Day ship mode added on purpose",
                      "--accepted-by", "Umar") == 0
    assert f"Quality run {to_accept} ACCEPTED" in cli.log()
    [(accepted_id, run_id, kind)] = baselines(env)[1:]
    assert (run_id, kind) == (to_accept, "accepted")
    [(by, db_user, reason, at)] = env.rows("SELECT accepted_by, accepted_db_user, reason, accepted_at "
                                           "FROM audit.quality_baseline WHERE baseline_id = %s", (accepted_id,))
    assert (by, reason, db_user) == ("Umar", "Same Day ship mode added on purpose",
                                     env.scalar("SELECT current_user")) and at is not None

    assert cli.reconcile("--record") == 0  # compared with the accepted state
    assert runs(env)[-1][4:] == ("unchanged", accepted_id) and len(baselines(env)) == 2
    loaded(env)
    assert cli.reconcile("--record") == 0
    assert runs(env)[-1][4] == "loads_since_baseline" and baselines(env)[-1][2] == "automatic"

    # the history view tells the story
    view = {row[0]: row[1:] for row in env.rows(
        "SELECT run_id, h14_detection, resolved_by_baseline_id, baseline_kind, acceptance_reason "
        "FROM audit.v_quality_check_history WHERE source_name = %s AND check_code = 'H14'", (env.source,))}
    assert view[detection] == ("resolved", accepted_id, None, None)
    assert view[to_accept] == ("resolved", accepted_id, "accepted", "Same Day ship mode added on purpose")
    assert all(row[0] is None for run_id, row in view.items() if run_id > to_accept)  # H14 passed


def test_open_detection_stays_open_until_accepted(load_env, cli):
    env = load_env
    loaded(env)
    assert cli.reconcile("--record") == 0
    hand_edit(env)
    assert cli.reconcile("--record") == 3
    open_run = latest_run(env)
    assert env.rows("SELECT DISTINCT h14_detection FROM audit.v_quality_check_history WHERE run_id = %s",
                    (open_run,)) == [("open",)]


def refused(cli, run_id, reason="Reviewed") -> str:
    before = cli.log().count("Acceptance REFUSED")
    assert cli.accept("--run-id", str(run_id), "--reason", reason) == 3
    assert cli.log().count("Acceptance REFUSED") == before + 1
    return cli.log().rsplit("Acceptance REFUSED, nothing written: ", 1)[1].splitlines()[0]


def test_invalid_acceptance_attempts_are_refused_and_write_nothing(load_env, cli, monkeypatch):
    env = load_env
    loaded(env)
    assert cli.reconcile("--record") == 0
    passed_run = latest_run(env)
    before = env.rows(QUALITY_ROWS)
    assert "does not exist" in refused(cli, 999_999_999)
    assert "H14 passed" in refused(cli, passed_run)

    hand_edit(env)
    assert cli.reconcile("--record") == 3
    older = latest_run(env)
    assert cli.reconcile("--record") == 3
    assert "is newer; only the latest recorded run" in refused(cli, older)

    env.conn.execute("UPDATE warehouse.fact_sales SET quantity = quantity + 1 WHERE batch_id = %s",
                     (env.batch_ids[0],))
    assert cli.reconcile("--record") == 3  # H04 fails as well as H14
    assert "also failed H04" in refused(cli, latest_run(env))
    env.conn.execute("UPDATE warehouse.fact_sales SET quantity = quantity - 1 WHERE batch_id = %s",
                     (env.batch_ids[0],))
    assert cli.reconcile("--record") == 3
    good = latest_run(env)

    assert cli.accept("--run-id", str(good), "--reason", "   ") == 1  # empty reason: argument error
    assert cli.accept("--run-id", "0", "--reason", "x") == 1
    assert cli.accept("--reason", "x") == 1  # --run-id is required
    other = dataclasses.replace(env, source=f"{env.source}y")
    monkeypatch.setattr(accept_quality_baseline, "SOURCE_NAME", other.source)
    assert "belongs to source" in refused(cli, good)
    monkeypatch.setattr(accept_quality_baseline, "SOURCE_NAME", env.source)
    assert len(baselines(env)) == 1 and env.rows(QUALITY_ROWS)[0][1] == before[0][1]  # still no acceptance

    assert cli.accept("--run-id", str(good), "--reason", "Reviewed") == 0
    assert "is already accepted" in refused(cli, good)  # no duplicate acceptance


def test_acceptance_of_a_run_not_verified_read_only_is_refused(load_env):
    env = load_env
    loaded(env)
    report = run_reconciliation(env.config, source_name=env.source)
    record_run(env.config, report)
    hand_edit(env)
    report = run_reconciliation(env.config, source_name=env.source)
    report = dataclasses.replace(report, wrote_nothing=False)  # as if a write had been detected
    outcome = record_run(env.config, report)
    with pytest.raises(AcceptanceRefused, match="not verified read-only"):
        accept_run(env.config, run_id=outcome.run_id, reason="x", source_name=env.source)


def test_sources_keep_their_own_runs_baselines_and_acceptances(load_env, cli, monkeypatch):
    env = load_env
    loaded(env)
    other = dataclasses.replace(env, source=f"{env.source}y")
    with monkeypatch.context() as patch:
        patch.setattr(extract_stage, "SOURCE_NAME", other.source)
        success_batch(other, valid_rows(1, start=700))
    other.load()
    for source in (env, other):
        report = run_reconciliation(env.config, source_name=source.source)
        assert record_run(env.config, report).baseline_id is not None  # one baseline per source
    hand_edit(env)  # the warehouse is shared: both sources detect it
    outcomes = {s.source: record_run(env.config, run_reconciliation(env.config, source_name=s.source))
                for s in (env, other)}
    accepted = accept_run(env.config, run_id=outcomes[env.source].run_id, reason="ok", source_name=env.source)
    assert accepted.source_name == env.source
    assert run_reconciliation(env.config, source_name=env.source).passed  # resolved for this source ...
    report = run_reconciliation(env.config, source_name=other.source)
    assert not report.passed and [r.code for r in report.results if r.failed] == ["H14"]  # ... not the other
    assert len(baselines(other)) == 1 and len(baselines(env)) == 2


# --- locking and concurrency -----------------------------------------------------


def paused(reached: threading.Event, release: threading.Event):
    def hook(conn):
        reached.set()
        assert release.wait(30)
    return hook


def failed_run(env) -> int:
    loaded(env)
    record_run(env.config, run_reconciliation(env.config, source_name=env.source))
    hand_edit(env)
    return record_run(env.config, run_reconciliation(env.config, source_name=env.source)).run_id


def test_acceptance_blocks_run_inserts_and_recording_waits_for_it(load_env):
    env = load_env
    run_id = failed_run(env)
    reached, release = threading.Event(), threading.Event()
    acceptor = Worker(lambda: accept_run(env.config, run_id=run_id, reason="ok", source_name=env.source,
                                         before_insert=paused(reached, release)), "acceptor").start()
    try:
        assert reached.wait(30)
        with get_connection(env.config, autocommit=True) as probe:  # SHARE on quality_run blocks inserts
            probe.execute("SET lock_timeout = '500ms'")
            with pytest.raises(psycopg.errors.LockNotAvailable), probe.transaction():
                probe.execute("LOCK TABLE audit.quality_run IN ROW EXCLUSIVE MODE")
        report = run_reconciliation(env.config, source_name=env.source)
        recorder = Worker(lambda: record_run(env.config, report), "recorder").start()
        time.sleep(1.0)
        assert recorder.thread.is_alive()  # waiting for the baseline lock
    finally:
        release.set()
    accepted = acceptor.join()
    recorded = recorder.join()
    assert recorded.run_id > run_id and accepted.baseline_id is not None
    assert recorded.baseline_id is None  # it compared with the acceptance it waited for


def test_concurrent_acceptances_of_one_run_accept_it_once(load_env):
    env = load_env
    run_id = failed_run(env)
    reached, release = threading.Event(), threading.Event()
    first = Worker(lambda: accept_run(env.config, run_id=run_id, reason="first", source_name=env.source,
                                      before_insert=paused(reached, release)), "first").start()
    try:
        assert reached.wait(30)
        second = Worker(lambda: accept_run(env.config, run_id=run_id, reason="second", source_name=env.source),
                        "second").start()
        time.sleep(0.5)
    finally:
        release.set()
    assert first.join().run_id == run_id
    with pytest.raises(AcceptanceRefused, match="already accepted"):
        second.join()
    assert [b[2] for b in baselines(env)] == ["automatic", "accepted"]


def test_acceptance_gives_up_when_the_lock_stays_busy(load_env, cli):
    env = load_env
    run_id = failed_run(env)
    with get_connection(env.config, autocommit=True) as holder, holder.transaction():
        holder.execute("LOCK TABLE audit.quality_baseline IN SHARE ROW EXCLUSIVE MODE")
        assert cli.accept("--run-id", str(run_id), "--reason", "ok") == 4
    assert "holds the quality lock: retry shortly" in cli.log()
    assert cli.accept("--run-id", str(run_id), "--reason", "ok") == 0  # free again
    assert quality_runs.LOCK_TIMEOUT == "5s"


# --- Step 9: the history view ----------------------------------------------------


def test_history_view_has_one_row_per_run_and_check(load_env, cli):
    env = load_env
    loaded(env)
    assert cli.reconcile("--record") == 0
    assert cli.reconcile("--record", "--expect-baseline") == 3  # H09 fails on test data
    first, second = [r[0] for r in runs(env)]
    rows = env.rows("SELECT run_id, check_code, check_status, severity, run_passed, exit_code, baseline_kind "
                    "FROM audit.v_quality_check_history WHERE source_name = %s ORDER BY run_id, check_code",
                    (env.source,))
    codes = {run_id: [r[1] for r in rows if r[0] == run_id] for run_id in (first, second)}
    assert codes[first] == sorted(reconcile_warehouse.CORE_CHECKS)
    assert codes[second] == sorted([*reconcile_warehouse.CORE_CHECKS, "H09"])
    by_key = {(r[0], r[1]): r[2:] for r in rows}
    assert by_key[(first, "H08")] == ("PASS", "INFO", True, 0, "automatic")
    assert by_key[(second, "H09")] == ("FAIL", "BLOCKING", False, 3, None)
    assert by_key[(second, "H14")][0] == "PASS"
    assert env.scalar("SELECT count(*) FROM audit.v_quality_check_history WHERE source_name = %s",
                      (env.source,)) == len(rows) == 2 * 13 + 1


def test_a_run_recorded_after_a_newer_baseline_adds_no_older_baseline(load_env):
    env = load_env
    loaded(env)
    older = run_reconciliation(env.config, source_name=env.source)  # snapshot t1
    loaded(env)
    newer = run_reconciliation(env.config, source_name=env.source)  # snapshot t2, another state
    assert record_run(env.config, newer).baseline_id is not None
    late = record_run(env.config, older)  # recorded last, but older
    assert late.baseline_id is None and "at least as recent as this run" in late.note
    assert [b[1] for b in baselines(env)] == [runs(env)[0][0]]  # only the newer run's baseline
