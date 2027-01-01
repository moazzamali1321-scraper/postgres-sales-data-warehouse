"""Phase 11 (G7): the complete pipeline end to end, on *_test databases only.

Every test uses ``load_env`` (its own source name, guarded per-test cleanup); the
pipeline's ``on_batch_created`` hook registers each batch so the session cleanup
removes it. Schema-failure and upgrade checks use short-lived ``p11s_*_test``
scratch databases (``scratch_db``). Nothing here can reach DB_NAME.
"""

from __future__ import annotations

import functools
import json
from dataclasses import replace
from decimal import Decimal

import pytest

from src.database.connection import get_connection
from src.database.init_db import initialise_database
from src.etl import batch_log, load_spec
from src.pipeline import run_pipeline as rp
from tests.csv_factory import valid_rows, write_csv
from tests.integration.load_helpers import facts
from tests.integration.real_file import REAL_FILE
from tests.integration.scratch_db import scratch_database

pytestmark = pytest.mark.integration

_STATE = """
SELECT (SELECT count(*) FROM warehouse.fact_sales), (SELECT count(*) FROM warehouse.dim_customer),
       (SELECT count(*) FROM warehouse.dim_product), (SELECT count(*) FROM audit.load_log),
       (SELECT count(*) FROM audit.watermark), (SELECT count(*) FROM audit.quality_run),
       (SELECT count(*) FROM audit.quality_baseline)
"""


def run(env, path, **options):
    options.setdefault("reports_root", env.tmp_path / "reports")
    return rp.run_pipeline(env.config, rp.PipelineOptions(source_file=path, **options),
                           on_batch_created=env.register)


def statuses(result) -> dict[str, str]:
    return {s.stage: s.status for s in result.stages}


def source_facts(env) -> int:
    return len(facts(env))


def test_synthetic_file_runs_every_stage_and_records_only_when_asked(load_env):
    env = load_env
    path = write_csv(env.tmp_path / "day1.csv", valid_rows(25))
    result = run(env, path, record=True, reports=("kpi/01_kpi_scorecard",))
    assert result.exit_code == rp.EXIT_OK, result.summary_line()
    assert statuses(result) == {"connection": "OK", "schema": "OK", "extract": "OK", "load": "OK",
                                "reconcile": "PASSED", "record": "RECORDED", "reports": "EXPORTED"}
    assert source_facts(env) == 25
    assert result.batch_id in env.batch_ids and len(result.load_ids) == 1
    assert env.scalar("SELECT count(*) FROM audit.quality_run WHERE source_name = %s", (env.source,)) == 1
    assert env.scalar("SELECT run_id FROM audit.quality_run WHERE source_name = %s",
                      (env.source,)) == result.quality_run_id
    assert env.scalar("SELECT count(*) FROM audit.quality_baseline WHERE source_name = %s AND kind = 'accepted'",
                      (env.source,)) == 0  # the pipeline never accepts a baseline
    report = env.tmp_path / "reports" / result.run_id / "kpi__01_kpi_scorecard.csv"
    assert report.is_file() and report.read_text(encoding="utf-8").count("\n") == 2


def test_without_record_nothing_is_recorded(load_env):
    env = load_env
    result = run(env, write_csv(env.tmp_path / "f.csv", valid_rows(3)))
    assert result.exit_code == rp.EXIT_OK and statuses(result)["record"] == "NOT_REQUESTED"
    assert env.scalar("SELECT count(*) FROM audit.quality_run WHERE source_name = %s", (env.source,)) == 0


def test_repeat_run_with_the_same_file_is_no_new_data_and_still_reconciles(load_env):
    env = load_env
    path = write_csv(env.tmp_path / "same.csv", valid_rows(5))
    assert run(env, path).exit_code == rp.EXIT_OK
    before = env.rows(_STATE)
    again = run(env, path)
    assert again.exit_code == rp.EXIT_OK
    assert (statuses(again)["extract"], statuses(again)["load"], statuses(again)["reconcile"]) == (
        "SKIPPED", "NOTHING", "PASSED")
    assert again.no_new_data and again.load_ids == []
    assert env.rows(_STATE) == before and source_facts(env) == 5


def test_second_day_file_is_loaded_incrementally(load_env):
    env = load_env
    assert run(env, write_csv(env.tmp_path / "d1.csv", valid_rows(4))).exit_code == 0
    second = run(env, write_csv(env.tmp_path / "d2.csv", valid_rows(4, start=5)))
    assert second.exit_code == 0 and statuses(second)["load"] == "OK"
    assert source_facts(env) == 8


def test_blocking_extraction_stops_and_leaves_the_warehouse_unchanged(load_env):
    env = load_env
    before = env.rows(_STATE)
    result = run(env, env.tmp_path / "does_not_exist.csv")
    assert result.exit_code == rp.EXIT_EXTRACT
    assert statuses(result)["extract"] == "FAILED"
    assert all(statuses(result)[s] == "NOT_RUN" for s in ("load", "reconcile", "record", "reports"))
    assert env.rows(_STATE) == before


def test_rejected_rows_over_the_threshold_block_the_load(load_env):
    env = load_env
    rows = valid_rows(4) + [["not", "a", "valid", "row"]] * 6
    before = env.rows(_STATE)
    result = run(env, write_csv(env.tmp_path / "bad.csv", rows), max_reject_pct=Decimal(5))
    assert result.exit_code == rp.EXIT_EXTRACT and statuses(result)["load"] == "NOT_RUN"
    assert env.rows(_STATE) == before


def test_extraction_lock_held_elsewhere_means_retry_later(load_env):
    env = load_env
    with get_connection(env.config, autocommit=True) as holder:
        holder.execute("SELECT pg_advisory_lock(hashtext(%s))", (batch_log.lock_key(env.source),))
        result = run(env, write_csv(env.tmp_path / "l.csv", valid_rows(2)))
    assert result.exit_code == rp.EXIT_RETRY
    assert statuses(result)["extract"] == "LOCKED" and statuses(result)["load"] == "NOT_RUN"


def test_loader_lock_held_elsewhere_means_retry_later_and_nothing_is_loaded(load_env):
    env = load_env
    with get_connection(env.config, autocommit=True) as holder:
        holder.execute("SELECT pg_advisory_lock(hashtext(%s))", (load_spec.load_lock_key(env.source),))
        result = run(env, write_csv(env.tmp_path / "l.csv", valid_rows(2)))
    assert result.exit_code == rp.EXIT_RETRY, result.summary_line()
    assert (statuses(result)["extract"], statuses(result)["load"], statuses(result)["reconcile"]) == (
        "OK", "LOCKED", "NOT_RUN")
    assert source_facts(env) == 0
    # the extracted batch stays pending; once the lock is gone the next run loads both batches in order
    later = run(env, write_csv(env.tmp_path / "l2.csv", valid_rows(2, start=3)))
    assert later.exit_code == rp.EXIT_OK and len(later.load_ids) == 2
    assert source_facts(env) == 4


def test_unreachable_server_exits_two_without_touching_anything(load_env):
    env = load_env
    before = env.rows(_STATE)
    result = rp.run_pipeline(replace(env.config, port=1, connect_timeout=2),
                             rp.PipelineOptions(source_file=env.tmp_path / "x.csv"))
    assert result.exit_code == rp.EXIT_CONNECT
    assert "docker start" in result.stage("connection").message
    assert env.rows(_STATE) == before


def test_database_without_the_schema_exits_three_and_is_not_initialised(initialised_test_db, tmp_path):
    with scratch_database(initialised_test_db, "noschema") as scratch:
        result = rp.run_pipeline(scratch, rp.PipelineOptions(source_file=tmp_path / "x.csv"))
        assert result.exit_code == rp.EXIT_SCHEMA
        assert "init_db" in result.stage("schema").message
        with get_connection(scratch, autocommit=True) as conn:  # still empty: the pipeline created nothing
            assert conn.execute("SELECT count(*) FROM pg_namespace WHERE nspname IN "
                                "('warehouse','staging','audit')").fetchone()[0] == 0


def test_upgrade_init_db_on_an_existing_database_then_the_pipeline(initialised_test_db, tmp_path, monkeypatch):
    """init_db is idempotent on a database that already has data; the pipeline then runs normally."""
    with scratch_database(initialised_test_db, "upgrade") as scratch:
        initialise_database(scratch)
        first = rp.run_pipeline(scratch, rp.PipelineOptions(source_file=write_csv(tmp_path / "a.csv",
                                                                                   valid_rows(6))))
        assert first.exit_code == rp.EXIT_OK, first.summary_line()
        initialise_database(scratch)  # "upgrade": re-apply every DDL group on the existing database
        second = rp.run_pipeline(scratch, rp.PipelineOptions(source_file=write_csv(tmp_path / "b.csv",
                                                                                    valid_rows(6, start=7))))
        assert second.exit_code == rp.EXIT_OK, second.summary_line()
        with get_connection(scratch, autocommit=True) as conn:
            assert conn.execute("SELECT count(*) FROM warehouse.fact_sales").fetchone()[0] == 12


def test_command_line_runs_on_the_test_database_and_writes_logs(load_env, monkeypatch, tmp_path):
    env = load_env
    monkeypatch.setattr(rp, "run_pipeline", functools.partial(rp.run_pipeline, on_batch_created=env.register))
    monkeypatch.setattr(rp, "DEFAULT_REPORTS_ROOT", tmp_path / "reports")
    log, runs = tmp_path / "logs" / "pipeline.log", tmp_path / "logs" / "runs.jsonl"
    path = write_csv(tmp_path / "cli.csv", valid_rows(3))
    code = rp.main(["--test", "--file", str(path), "--log-file", str(log), "--runs-file", str(runs),
                    "--report", "kpi/01_kpi_scorecard"])
    assert code == 0
    record = json.loads(runs.read_text(encoding="utf-8").splitlines()[-1])
    assert record["exit_code"] == 0 and record["target"].endswith("_test")
    assert (tmp_path / "reports" / record["run_id"] / "kpi__01_kpi_scorecard.csv").is_file()
    text = log.read_text(encoding="utf-8")
    assert "Pipeline run" in text and "H14=" in text
    if env.config.password:
        assert env.config.password not in text and env.config.password not in runs.read_text(encoding="utf-8")


@pytest.mark.needs_real_file  # Phase 11 (G8): skipped only when the real CSV is absent
def test_real_file_end_to_end_matches_the_documented_baseline(load_env):
    env = load_env
    result = run(env, REAL_FILE, expect_baseline=True, reports=("kpi/01_kpi_scorecard",))
    assert result.exit_code == rp.EXIT_OK, result.summary_line()
    assert source_facts(env) == 9994
    assert "14 checks" in result.stage("reconcile").message
