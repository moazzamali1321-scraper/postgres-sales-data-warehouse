"""Phase 5 concurrency tests (decision P5-16): loader vs loader, loader vs extraction,
lost locks, killed connections, lock timeouts and the isolation level.

Threads are synchronised with events and explicit timeouts; connections are
killed with pg_terminate_backend (allowed for the same role). Everything runs
against the *_test database with a per-test source and guarded cleanup.
"""

from __future__ import annotations

import threading
from dataclasses import replace

import pytest

from src.database.connection import get_connection
from src.etl import batch_log, extract_stage, load_log, load_warehouse
from src.etl.load_warehouse import LoadHooks, run_load
from tests.csv_factory import valid_rows
from tests.integration.load_helpers import (
    Worker,
    facts,
    load_rows,
    manual_batch,
    pause,
    success_batch,
    terminate,
    watermark,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def opened(monkeypatch) -> list[tuple[str, str, bool, object]]:
    """Record every connection the loader and the extraction open: (module, thread, autocommit, conn)."""
    records: list[tuple[str, str, bool, object]] = []
    for label, module in (("load", load_warehouse), ("extract", extract_stage)):
        real = module.get_connection

        def recording(config, *args, _real=real, _label=label, **kwargs):
            conn = _real(config, *args, **kwargs)
            records.append((_label, threading.current_thread().name, kwargs.get("autocommit", False), conn))
            return conn

        monkeypatch.setattr(module, "get_connection", recording)
    return records


def connection(records, label: str, thread: str, autocommit: bool):
    matches = [c for lab, th, auto, c in records if (lab, th, auto) == (label, thread, autocommit)]
    assert matches, f"no {label} connection (autocommit={autocommit}) opened by {thread}"
    return matches[-1]


def batch_status(env, batch_id: int) -> str:
    return env.scalar("SELECT status FROM audit.batch_log WHERE batch_id = %s", (batch_id,))


# ---------------------------------------------------------------------------
# Loader vs loader
# ---------------------------------------------------------------------------


def test_second_loader_and_extraction_are_locked_out_while_a_load_runs(load_env):
    env = load_env
    b1 = success_batch(env, valid_rows(2))
    reached, release = threading.Event(), threading.Event()
    first = Worker(lambda: env.load(hooks=LoadHooks(after_locks=pause(reached, release))), "loader-A").start()
    try:
        assert reached.wait(30)
        second = env.load()
        assert (second.status, second.exit_code) == ("LOCKED", 5)  # (a) loader lock is try-only
        extraction = env.extract(valid_rows(2, start=10))
        assert (extraction.status, extraction.exit_code, extraction.batch_id) == ("LOCKED", 5, None)
    finally:
        release.set()
    assert first.join().loaded_batch_ids == [b1]
    assert env.load().status == "NOTHING"  # (b) a later loader finds nothing to do
    assert [r[2] for r in load_rows(env)] == ["SUCCESS"]


def test_second_loader_is_locked_out_between_batches(load_env):
    env = load_env
    b1 = success_batch(env, valid_rows(2))
    b2 = success_batch(env, valid_rows(2, start=3))
    reached, release = threading.Event(), threading.Event()
    calls: list[int] = []

    def between(batch_id: int) -> None:
        calls.append(batch_id)
        if len(calls) == 1:
            pause(reached, release)()

    first = Worker(lambda: env.load(hooks=LoadHooks(after_batch_committed=between)), "loader-A").start()
    try:
        assert reached.wait(30)
        assert env.load().status == "LOCKED"  # (c)
    finally:
        release.set()
    assert first.join().loaded_batch_ids == [b1, b2]


# ---------------------------------------------------------------------------
# Loader vs extraction
# ---------------------------------------------------------------------------


def test_load_during_extraction_is_locked_and_writes_nothing(load_env):
    env = load_env
    b1 = success_batch(env, valid_rows(2))
    reached, release = threading.Event(), threading.Event()
    extraction = Worker(lambda: env.extract(valid_rows(2, start=5), on_batch_created=pause(reached, release)),
                        "extract-E").start()
    try:
        assert reached.wait(30)
        result = env.load()
        assert (result.status, result.exit_code) == ("LOCKED", 5)
        assert load_rows(env) == [] and facts(env, b1) == {}
    finally:
        release.set()
    e2 = extraction.join()
    assert e2.status == "SUCCESS"
    assert env.load().loaded_batch_ids == [b1, e2.batch_id]


def test_extraction_between_batches_stops_the_loader(load_env):
    env = load_env
    b1 = success_batch(env, valid_rows(2))
    b2 = success_batch(env, valid_rows(2, start=3))
    reached, release = threading.Event(), threading.Event()
    started: dict[str, Worker] = {}

    def start_extraction(batch_id: int) -> None:
        if "e" not in started:
            started["e"] = Worker(lambda: env.extract(valid_rows(2, start=7), on_batch_created=pause(reached, release)),
                                  "extract-E").start()
            assert reached.wait(30)

    try:
        result = env.load(hooks=LoadHooks(after_batch_committed=start_extraction))
        assert (result.status, result.exit_code, result.loaded_batch_ids) == ("LOCKED", 5, [b1])
    finally:
        release.set()
    e3 = started["e"].join()
    assert e3.status == "SUCCESS"
    assert env.load().loaded_batch_ids == [b2, e3.batch_id]


def test_running_batch2_blocks_success_batch3_with_patched_mark_abandoned(load_env, monkeypatch):
    """The reported scenario: batch 2 RUNNING, batch 3 SUCCESS. Batch 3 must never load first."""
    env = load_env
    b1 = success_batch(env, valid_rows(2))
    b2 = manual_batch(env, "RUNNING")  # an extraction that lost its lock
    real = batch_log.mark_abandoned
    monkeypatch.setattr(batch_log, "mark_abandoned", lambda conn, source: [])
    b3 = success_batch(env, valid_rows(2, start=5))
    monkeypatch.setattr(batch_log, "mark_abandoned", real)

    result = env.load()
    assert (result.status, result.exit_code, result.loaded_batch_ids) == ("REFUSED", 3, [b1])
    assert f"Batch {b2} is still RUNNING" in result.message
    assert facts(env, b3) == {} and watermark(env)[0] == b1
    explicit = env.load(batch_id=b3)
    assert explicit.exit_code == 3 and f"batch {b2} (RUNNING)" in explicit.message

    b4 = success_batch(env, valid_rows(2, start=9))  # a normal extraction marks batch 2 abandoned
    assert batch_status(env, b2) == "FAILED"
    assert env.load().loaded_batch_ids == [b3, b4]


def test_real_protocol_prevents_batch3_while_batch2_extracts(load_env):
    env = load_env
    b1 = success_batch(env, valid_rows(2))
    reached, release = threading.Event(), threading.Event()
    extraction = Worker(lambda: env.extract(valid_rows(2, start=5), on_batch_created=pause(reached, release)),
                        "extract-B2").start()
    try:
        assert reached.wait(30)
        assert env.extract(valid_rows(2, start=9)).status == "LOCKED"  # batch 3 cannot start
        assert env.load().status == "LOCKED"
    finally:
        release.set()
    b2 = extraction.join().batch_id
    assert env.load().loaded_batch_ids == [b1, b2]


def test_uncommitted_or_unfinished_batch_row_under_extraction_lock(load_env):
    env = load_env
    b1 = success_batch(env, valid_rows(2))
    key = batch_log.lock_key(env.source)
    with get_connection(env.config) as holder:
        holder.execute("SELECT pg_advisory_lock(hashtext(%s))", (key,))
        holder.execute("INSERT INTO audit.batch_log (source_name, source_file) VALUES (%s, 'x.csv')", (env.source,))
        uncommitted = env.load()
        assert (uncommitted.status, uncommitted.exit_code) == ("LOCKED", 5) and load_rows(env) == []
        holder.rollback()
        orphan = holder.execute("INSERT INTO audit.batch_log (source_name, source_file) VALUES (%s, 'x.csv') "
                                "RETURNING batch_id", (env.source,)).fetchone()[0]
        holder.commit()
        env.register(orphan)
        assert env.load().status == "LOCKED"  # committed RUNNING row, lock still held
        holder.execute("SELECT pg_advisory_unlock(hashtext(%s))", (key,))
        holder.commit()
    result = env.load()  # lock gone, row still RUNNING: orphan
    assert (result.status, result.loaded_batch_ids) == ("REFUSED", [b1])


def test_success_committed_after_admission_is_not_loaded_in_that_run(load_env, opened):
    env = load_env
    reached, release = threading.Event(), threading.Event()
    extraction = Worker(lambda: env.extract(valid_rows(2), on_batch_created=pause(reached, release)),
                        "extract-E").start()
    try:
        assert reached.wait(30)
        terminate(env, connection(opened, "extract", "extract-E", True))  # lost lock; batch stays RUNNING
        seen: dict = {}

        def commit_extraction_now(decision) -> None:
            seen["decision"] = decision
            release.set()
            seen["extract"] = extraction.join()

        result = env.load(hooks=LoadHooks(after_admission=commit_extraction_now))
    finally:
        release.set()
    assert seen["decision"].action == "refuse" and seen["extract"].status == "SUCCESS"
    assert (result.status, result.exit_code) == ("REFUSED", 3) and load_rows(env) == []
    assert env.load().loaded_batch_ids == [seen["extract"].batch_id]


def test_success_committed_before_admission_is_loaded(load_env, opened):
    env = load_env
    reached, release = threading.Event(), threading.Event()
    extraction = Worker(lambda: env.extract(valid_rows(2), on_batch_created=pause(reached, release)),
                        "extract-E").start()
    try:
        assert reached.wait(30)
        terminate(env, connection(opened, "extract", "extract-E", True))
    finally:
        release.set()
    batch = extraction.join().batch_id
    assert batch_status(env, batch) == "SUCCESS"
    assert env.load().loaded_batch_ids == [batch]


# ---------------------------------------------------------------------------
# Isolation level
# ---------------------------------------------------------------------------


def test_repeatable_read_server_default_is_overridden(load_env, monkeypatch):
    env = load_env
    success_batch(env, valid_rows(2))
    monkeypatch.setenv("PGOPTIONS", "-c default_transaction_isolation=repeatable\\ read")
    config = replace(env.config, statement_timeout_ms=0)  # so libpq uses PGOPTIONS
    with get_connection(config) as probe:
        assert probe.execute("SHOW default_transaction_isolation").fetchone()[0] == "repeatable read"
    seen: list[str] = []
    hooks = LoadHooks(after_locks=lambda conn: seen.append(conn.execute("SHOW transaction_isolation").fetchone()[0]))
    result = run_load(config, source_name=env.source, hooks=hooks)
    assert result.status == "LOADED"
    assert seen == ["read committed", "read committed"]  # one per attempt: the load, then "nothing more"


# ---------------------------------------------------------------------------
# Killed connections
# ---------------------------------------------------------------------------


def test_lost_loader_lock_cannot_double_load(load_env, opened):
    env = load_env
    b1 = success_batch(env, valid_rows(3))
    reached, release = threading.Event(), threading.Event()
    first = Worker(lambda: env.load(hooks=LoadHooks(on_load_created=pause(reached, release))), "loader-A").start()
    try:
        assert reached.wait(30)
        terminate(env, connection(opened, "load", "loader-A", True))  # A's control (and loader lock) gone
        second = env.load(lock_timeout="1s")
        assert (second.status, second.exit_code) == ("LOCKED", 5)  # waits for A's watermark lock, times out
        [abandoned] = load_rows(env)
        assert abandoned[2] == "FAILED" and abandoned[9] == load_log.ABANDONED_MESSAGE
    finally:
        release.set()
    result_a = first.join()
    assert (result_a.status, result_a.exit_code) == ("FAILED", 4)
    assert "no longer RUNNING" in result_a.message and "recording the failure also failed" in result_a.message
    assert facts(env, b1) == {} and watermark(env)[0] is None
    assert env.load().loaded_batch_ids == [b1]
    assert [r[2] for r in load_rows(env)] == ["FAILED", "SUCCESS"]
    assert len(facts(env, b1)) == 3


def test_killed_loader_control_does_not_stop_the_committed_load(load_env, opened):
    env = load_env
    b1 = success_batch(env, valid_rows(2))

    def kill_control(load_id: int) -> None:
        terminate(env, connection(opened, "load", threading.current_thread().name, True))

    result = env.load(hooks=LoadHooks(on_load_created=kill_control))
    assert (result.status, result.exit_code, result.loaded_batch_ids) == ("LOADED", 0, [b1])
    assert [r[2] for r in load_rows(env)] == ["SUCCESS"] and watermark(env)[0] == b1


def test_killed_work_connection_rolls_back_and_records_failed(load_env, opened):
    env = load_env
    b1 = success_batch(env, valid_rows(2))

    def kill_work(load_id: int) -> None:
        terminate(env, connection(opened, "load", threading.current_thread().name, False))

    result = env.load(hooks=LoadHooks(on_load_created=kill_work))
    assert (result.status, result.exit_code, result.failure_kind) == ("FAILED", 4, "UNEXPECTED")
    [row] = load_rows(env)
    assert row[2] == "FAILED" and row[9]
    assert facts(env, b1) == {} and watermark(env)[0] is None
    assert env.load().loaded_batch_ids == [b1]


# ---------------------------------------------------------------------------
# Lock timeouts on both loader connections
# ---------------------------------------------------------------------------


def test_watermark_lock_timeout_on_work_connection(load_env):
    env = load_env
    b1 = success_batch(env, valid_rows(2))
    load_log.ensure_watermark(env.conn, env.source)
    with get_connection(env.config) as holder:
        holder.execute("SELECT 1 FROM audit.watermark WHERE source_name = %s FOR UPDATE", (env.source,))
        result = env.load(lock_timeout="1s")
        assert (result.status, result.exit_code) == ("LOCKED", 5) and "LockNotAvailable" in result.message
        assert load_rows(env) == []
        holder.rollback()
    assert env.load().loaded_batch_ids == [b1]


def test_lock_timeout_on_control_connection(load_env):
    env = load_env
    b1 = success_batch(env, valid_rows(2))
    stuck = env.scalar("INSERT INTO audit.load_log (batch_id, source_name) VALUES (%s, %s) RETURNING load_id",
                       (b1, env.source))
    with get_connection(env.config) as holder:
        holder.execute("SELECT 1 FROM audit.load_log WHERE load_id = %s FOR UPDATE", (stuck,))
        result = env.load(lock_timeout="1s")
        assert (result.status, result.exit_code) == ("LOCKED", 5) and "LockNotAvailable" in result.message
        holder.rollback()
    assert env.load().loaded_batch_ids == [b1]
    statuses = {r[0]: (r[2], r[9]) for r in load_rows(env)}
    assert statuses[stuck] == ("FAILED", load_log.ABANDONED_MESSAGE)
