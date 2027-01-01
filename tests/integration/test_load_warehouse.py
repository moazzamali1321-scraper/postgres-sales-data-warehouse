"""Phase 5 integration tests: loading, checks, ordering, late-arriving rows and reprocess.

Runs only against the *_test database. Every test uses ``load_env``: its own
source name and a guarded per-test cleanup of what the load wrote. Failures
are induced by monkeypatching or by test-only SQL on the test database.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from src.database.connection import get_connection
from src.etl import batch_log, warehouse_loader
from src.etl.extract_stage import run_extract
from src.etl.load_warehouse import run_load
from src.etl.source_spec import DEFAULT_SOURCE_FILE
from src.etl.warehouse_loader import DimensionCounts
from tests.csv_factory import make_row, valid_rows
from tests.integration.load_helpers import (
    checks,
    dated,
    facts,
    load_rows,
    manual_batch,
    success_batch,
    watermark,
)

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def test_first_load_writes_facts_dimensions_audit_and_watermark(load_env):
    env = load_env
    rows = [
        dated(1, "1/3/2016", "1/6/2016"),
        dated(2, "2/3/2016", "2/6/2016", customer_id="ZZ-10001", customer_name="New Customer"),
        dated(3, "3/3/2016", "3/6/2016", city="Louisville", postal_code="40214", ship_mode="First Class"),
    ]
    batch = success_batch(env, rows)
    result = env.load()
    assert (result.status, result.exit_code, result.loaded_batch_ids) == ("LOADED", 0, [batch])

    loaded = facts(env)
    assert sorted(loaded) == [1, 2, 3]
    assert {f["batch_id"] for f in loaded.values()} == {batch}
    assert all(f["gross"] is not None and f["created_at"] == f["updated_at"] for f in loaded.values())

    [(load_id, b, status, reprocess, clean, ins, upd, unch, stale, error)] = load_rows(env)
    assert (b, status, reprocess, clean, ins, upd, unch, stale, error) == (batch, "SUCCESS", False, 3, 3, 0, 0, 0, None)
    results = checks(env, load_id)
    assert sorted(results) == [f"L{i:02d}" for i in range(1, 11)]
    assert all(status == "PASS" for status, _, _ in results.values())
    assert results["L10"][1] >= 3

    dims = env.scalar("SELECT dimension_counts FROM audit.load_log WHERE load_id = %s", (load_id,))
    assert dims["customer"]["inserted"] == 2 and dims["location"]["inserted"] == 2
    assert dims["ship_mode"]["inserted"] == 2 and dims["product"]["inserted"] == 1
    assert watermark(env) == (batch, load_id, date(2016, 3, 3))
    reserved = env.rows("SELECT rows_inserted, rows_updated, rows_unchanged FROM audit.batch_log "
                        "WHERE batch_id = %s", (batch,))
    assert reserved == [(None, None, None)]  # P5-02: batch_log count columns stay reserved


def test_rerun_and_explicit_already_loaded_are_no_ops(load_env):
    env = load_env
    batch = success_batch(env, valid_rows(2))
    assert env.load().status == "LOADED"
    again = env.load()
    assert (again.status, again.exit_code) == ("NOTHING", 0)
    explicit = env.load(batch_id=batch)
    assert (explicit.status, explicit.exit_code) == ("ALREADY_LOADED", 0)
    assert len(load_rows(env)) == 1


def test_replay_of_identical_rows_leaves_facts_untouched(load_env):
    env = load_env
    first = success_batch(env, valid_rows(3))
    env.load()
    before = facts(env, first)
    second = success_batch(env, valid_rows(3))
    result = env.load()
    assert result.loaded_batch_ids == [second]
    assert result.batches[0].facts == {"insert": 0, "update": 0, "unchanged": 3, "stale": 0}
    after = facts(env, first)
    assert after == before  # batch_id and updated_at keep the first batch (lineage)


def test_changed_row_is_updated_and_takes_the_new_batch(load_env):
    env = load_env
    first = success_batch(env, valid_rows(3))
    env.load()
    before = facts(env, first)
    rows = valid_rows(3)
    rows[1] = make_row(2, sales="300.5")
    second = success_batch(env, rows)
    result = env.load()
    assert result.batches[0].facts == {"insert": 0, "update": 1, "unchanged": 2, "stale": 0}
    after = facts(env, second)
    assert str(after[2]["sales"]) == "300.5000" and after[2]["batch_id"] == second
    assert after[2]["updated_at"] > before[2]["updated_at"] and after[2]["created_at"] == before[2]["created_at"]
    assert after[1] == before[1] and after[3] == before[3]


def test_type1_dimension_winner_and_overwrite_warning(load_env):
    env = load_env
    rows = [
        dated(1, "1/1/2016", "1/2/2016", customer_name="Older Name"),
        dated(2, "3/1/2016", "3/2/2016", customer_name="Latest Name"),  # later order date wins
        dated(3, "5/1/2016", "5/2/2016", customer_id="ZZ-20002", customer_name="First In File"),
        dated(4, "5/1/2016", "5/2/2016", customer_id="ZZ-20002", customer_name="Last In File"),  # same date: last
    ]
    success_batch(env, rows)
    assert env.load().status == "LOADED"
    names = dict(env.rows("SELECT customer_id, customer_name FROM warehouse.dim_customer "
                          "WHERE customer_id IN ('CG-12520', 'ZZ-20002')"))
    assert names == {"CG-12520": "Latest Name", "ZZ-20002": "Last In File"}

    success_batch(env, [dated(5, "6/1/2016", "6/2/2016", customer_name="Latest Name", segment="Corporate")])
    result = env.load()
    batch = result.batches[0]
    assert batch.dimension_counts["customer"]["updated"] == 1
    assert batch.dimension_counts["customer"]["examples"] == ["CG-12520"]
    l09 = checks(env, batch.load_id)["L09"]
    assert l09[:2] == ("WARN", 1) and l09[2]["customer"] == 1
    assert env.scalar("SELECT segment FROM warehouse.dim_customer WHERE customer_id = 'CG-12520'") == "Corporate"
    assert env.scalar("SELECT segment FROM warehouse.dim_customer WHERE customer_key = -1") == "Unknown"


@pytest.mark.needs_real_file  # Phase 11 (G8): skipped only when the real CSV is absent
def test_real_source_file_loads_with_expected_totals(load_env):
    env = load_env
    extracted = run_extract(env.config, DEFAULT_SOURCE_FILE, force=True, max_reject_pct=Decimal(5),
                            on_batch_created=env.register)
    assert extracted.status == "SUCCESS"
    loaded = env.load()
    assert loaded.status == "LOADED"
    batch = loaded.batches[0]
    assert batch.facts == {"insert": 9994, "update": 0, "unchanged": 0, "stale": 0}
    assert {name: counts["inserted"] for name, counts in batch.dimension_counts.items()} == {
        "ship_mode": 4, "customer": 793, "product": 1894, "location": 632,
    }
    totals = env.rows(
        "SELECT count(*), sum(sales_amount), sum(profit_amount), sum(quantity), count(DISTINCT order_id) "
        "FROM warehouse.fact_sales WHERE batch_id = %s", (extracted.batch_id,))[0]
    assert tuple(str(v) for v in totals) == ("9994", "2297200.8603", "286397.0217", "37873", "5009")
    assert str(watermark(env)[2]) == "2017-12-30"


# ---------------------------------------------------------------------------
# Blocking checks and failures (nothing is written)
# ---------------------------------------------------------------------------


def assert_nothing_written(env, batch: int) -> None:
    assert facts(env, batch) == {}
    assert watermark(env)[0] is None
    assert env.scalar("SELECT count(*) FROM warehouse.dim_customer WHERE starts_with(customer_id, 'ZZ-')") == 0


def assert_failed_load(env, result, code: int, failed: set[str]) -> dict:
    assert (result.status, result.exit_code) == ("FAILED", code)
    [row] = load_rows(env)
    assert row[2] == "FAILED" and row[9]
    results = checks(env, row[0])
    assert {c for c, (status, _, _) in results.items() if status == "FAIL"} == failed
    return results


def test_l02_dates_outside_dim_date_block(load_env):
    env = load_env
    batch = success_batch(env, [make_row(1), dated(2, "1/5/2019", "1/8/2019", customer_id="ZZ-30003")])
    results = assert_failed_load(env, env.load(), 3, {"L02"})
    assert sorted(results) == ["L01", "L02", "L03"]  # pre-checks only
    assert results["L02"][1] == 1 and results["L02"][2]["examples"][0]["row_id"] == 2
    assert_nothing_written(env, batch)


def test_l03_unknown_member_business_key_blocks(load_env):
    env = load_env
    batch = success_batch(env, [make_row(1), make_row(2, customer_id="UNKNOWN")])
    results = assert_failed_load(env, env.load(), 3, {"L03"})
    assert results["L03"][2]["collisions"] == [{"dimension": "dim_customer", "business_key": "UNKNOWN"}]
    assert_nothing_written(env, batch)


def test_l04_unknown_keys_block_and_roll_back(load_env, monkeypatch):
    env = load_env
    batch = success_batch(env, [make_row(1, customer_id="ZZ-40004"), make_row(2)])
    real = warehouse_loader.upsert_dimension

    def skip_customers(conn, name, batch_id):
        return DimensionCounts(1, 0, 0, 0, 0, []) if name == "customer" else real(conn, name, batch_id)

    monkeypatch.setattr(warehouse_loader, "upsert_dimension", skip_customers)
    results = assert_failed_load(env, env.load(), 3, {"L04", "L06"})
    assert results["L04"][2]["customer"] == 2 and len(results) == 10
    assert_nothing_written(env, batch)
    monkeypatch.setattr(warehouse_loader, "upsert_dimension", real)
    assert env.load().status == "LOADED"  # the batch stays loadable after a failed load


def test_l06_value_mismatch_alone_blocks_and_rolls_back(load_env, monkeypatch):
    """Phase 8 (P8-09): a defect only L06 can see. After the real fact UPSERT,
    one fact's quantity differs from its clean row inside the work transaction;
    every other blocking check holds, L06 fails, and nothing is committed."""
    env = load_env
    batch = success_batch(env, valid_rows(3))
    real = warehouse_loader.upsert_facts

    def corrupt_one_fact(conn, batch_id):
        rowcount = real(conn, batch_id)
        conn.execute("UPDATE warehouse.fact_sales SET quantity = quantity + 1 WHERE source_row_id = 2")
        return rowcount  # L05 row accounting still holds

    monkeypatch.setattr(warehouse_loader, "upsert_facts", corrupt_one_fact)
    results = assert_failed_load(env, env.load(), 3, {"L06"})
    status, affected, details = results["L06"]
    assert affected == 3  # one row only in the batch, one only in the warehouse, the quantity total
    assert (details["rows_only_in_batch"], details["rows_only_in_warehouse"], details["example_row_ids"]) == \
        (1, 1, [2])
    assert details["warehouse_totals"]["quantity"] == details["batch_totals"]["quantity"] + 1
    assert len(results) == 10  # every pre- and post-load check ran
    assert_nothing_written(env, batch)  # the work transaction was rolled back
    monkeypatch.setattr(warehouse_loader, "upsert_facts", real)
    assert env.load().status == "LOADED"  # the batch stays loadable


def test_l05_dimension_write_mismatch_blocks(load_env, monkeypatch):
    env = load_env
    batch = success_batch(env, valid_rows(2))
    real = warehouse_loader.upsert_dimension

    def miscount(conn, name, batch_id):
        counts = real(conn, name, batch_id)
        if name == "ship_mode":
            return DimensionCounts(counts.rows_in_batch, counts.inserted, counts.updated, counts.unchanged,
                                   counts.written + 1, counts.examples)
        return counts

    monkeypatch.setattr(warehouse_loader, "upsert_dimension", miscount)
    results = assert_failed_load(env, env.load(), 3, {"L05"})
    assert results["L05"][2]["dimension_mismatches"] == 1
    assert_nothing_written(env, batch)


def test_l07_lineage_violation_blocks(load_env, monkeypatch):
    env = load_env
    batch = success_batch(env, valid_rows(2))
    real = warehouse_loader.upsert_facts

    def break_lineage(conn, batch_id):
        written = real(conn, batch_id)
        conn.execute("UPDATE warehouse.fact_sales SET batch_id = NULL WHERE source_row_id = 1")
        return written

    monkeypatch.setattr(warehouse_loader, "upsert_facts", break_lineage)
    results = assert_failed_load(env, env.load(), 3, {"L07"})
    assert results["L07"][2]["a_inserted_wrong_lineage"] == 1
    assert_nothing_written(env, batch)


def test_unexpected_error_marks_failed_exit_4(load_env, monkeypatch):
    env = load_env
    batch = success_batch(env, valid_rows(2))

    def boom(*args, **kwargs):
        raise RuntimeError("injected failure")

    monkeypatch.setattr(warehouse_loader, "classify_fact_rows", boom)
    result = env.load()
    assert (result.status, result.exit_code, result.failure_kind) == ("FAILED", 4, "UNEXPECTED")
    [row] = load_rows(env)
    assert row[2] == "FAILED" and "injected failure" in row[9]
    assert sorted(checks(env, row[0])) == ["L01", "L02", "L03"]
    assert_nothing_written(env, batch)


def test_deadlock_and_serialization_errors_are_retryable(load_env, monkeypatch):
    env = load_env
    success_batch(env, valid_rows(2))
    real = warehouse_loader.upsert_facts
    for error in (psycopg.errors.DeadlockDetected, psycopg.errors.SerializationFailure):
        def fail(conn, batch_id, error=error):
            raise error("injected")

        monkeypatch.setattr(warehouse_loader, "upsert_facts", fail)
        result = env.load()
        assert (result.status, result.exit_code, result.failure_kind) == ("FAILED", 5, "RETRYABLE")
    assert [r[2] for r in load_rows(env)] == ["FAILED", "FAILED"]
    monkeypatch.setattr(warehouse_loader, "upsert_facts", real)
    assert env.load().status == "LOADED"


def test_statement_timeout_is_unexpected_exit_4(load_env, monkeypatch):
    env = load_env
    success_batch(env, valid_rows(1))
    monkeypatch.setattr(warehouse_loader, "upsert_facts", lambda conn, b: conn.execute("SELECT pg_sleep(3)"))
    result = run_load(replace(env.config, statement_timeout_ms=300), source_name=env.source)
    assert (result.status, result.exit_code) == ("FAILED", 4)
    assert "QueryCanceled" in result.message


# ---------------------------------------------------------------------------
# Ordering (P5-07)
# ---------------------------------------------------------------------------


def test_batches_load_in_strict_ascending_order(load_env):
    env = load_env
    b1 = success_batch(env, valid_rows(2))
    b2 = success_batch(env, valid_rows(2, start=3))
    b3 = success_batch(env, valid_rows(2, start=5))
    refused = env.load(batch_id=b2)
    assert (refused.status, refused.exit_code) == ("REFUSED", 3)
    assert f"batch {b1}" in refused.message and load_rows(env) == []
    assert env.load(batch_id=b1).loaded_batch_ids == [b1]
    assert env.load().loaded_batch_ids == [b2, b3]
    assert watermark(env)[0] == b3


def test_failed_extraction_batches_are_not_loadable_and_do_not_block(load_env):
    env = load_env
    b1 = success_batch(env, valid_rows(2))
    bad = env.extract([make_row(10, quantity="x"), make_row(11, quantity="y")])
    assert bad.status == "FAILED"
    b3 = success_batch(env, valid_rows(2, start=20))
    refused = env.load(batch_id=bad.batch_id)
    assert refused.exit_code == 3 and "status FAILED" in refused.message
    assert env.load().loaded_batch_ids == [b1, b3]


def test_orphaned_running_batch_stops_the_loader(load_env):
    env = load_env
    b1 = success_batch(env, valid_rows(2))
    orphan = manual_batch(env, "RUNNING")
    result = env.load()
    assert (result.status, result.exit_code, result.loaded_batch_ids) == ("REFUSED", 3, [b1])
    assert f"Batch {orphan} is still RUNNING" in result.message and "extract_stage" in result.message


def test_unknown_and_other_source_batches_are_refused(load_env):
    env = load_env
    other = manual_batch(env, "FAILED", source=f"{env.source}_other")
    assert "belongs to source" in env.load(batch_id=other).message
    missing = env.load(batch_id=2**62)
    assert (missing.exit_code, "does not exist" in missing.message) == (3, True)


def test_anomaly_below_watermark_is_refused(load_env):
    env = load_env
    pending = manual_batch(env, "FAILED")
    b2 = success_batch(env, valid_rows(2))
    assert env.load().loaded_batch_ids == [b2]
    env.conn.execute("UPDATE audit.batch_log SET status = 'RUNNING', finished_at = NULL WHERE batch_id = %s",
                     (pending,))
    result = env.load()
    assert (result.status, result.exit_code) == ("REFUSED", 3) and "Anomaly" in result.message
    assert env.load(reprocess=True, batch_id=b2).exit_code == 3


# ---------------------------------------------------------------------------
# Late-arriving rows (P5-04)
# ---------------------------------------------------------------------------


def late_result(env, batch_rows, lookback: int = 7):
    success_batch(env, batch_rows)
    result = env.load(lookback_days=lookback)
    assert result.status == "LOADED", result.message
    batch = result.batches[-1]
    return checks(env, batch.load_id)["L08"]


def test_late_threshold_is_strict_with_lookback_7(load_env):
    env = load_env
    success_batch(env, [dated(1, "12/30/2017", "1/2/2018")])
    env.load()
    status, count, details = late_result(env, [dated(2, "12/22/2017", "12/24/2017"),
                                               dated(3, "12/23/2017", "12/24/2017")])
    assert (status, count) == ("WARN", 1)
    assert details["late_before"] == "2017-12-23" and details["example_row_ids"] == [2]
    assert str(watermark(env)[2]) == "2017-12-30"  # GREATEST keeps the latest order date


def test_late_threshold_with_lookback_0(load_env):
    env = load_env
    success_batch(env, [dated(1, "12/30/2017", "1/2/2018")])
    env.load(lookback_days=0)
    status, count, details = late_result(env, [dated(2, "12/29/2017", "12/30/2017"),
                                               dated(3, "12/30/2017", "12/31/2017")], lookback=0)
    assert (status, count, details["example_row_ids"]) == ("WARN", 1, [2])


def test_late_threshold_across_leap_day(load_env):
    env = load_env
    success_batch(env, [dated(1, "3/7/2016", "3/9/2016")])
    env.load()
    status, count, details = late_result(env, [dated(2, "2/28/2016", "3/1/2016"),
                                               dated(3, "2/29/2016", "3/1/2016")])
    assert details["late_before"] == "2016-02-29" and (count, details["example_row_ids"]) == (1, [2])


def test_no_watermark_means_nothing_is_late(load_env):
    env = load_env
    status, count, details = late_result(env, [dated(1, "1/3/2014", "1/5/2014"), dated(2, "12/30/2017", "1/1/2018")])
    assert (status, count, details["last_order_date"]) == ("PASS", 0, None)


def test_old_only_batch_keeps_last_order_date(load_env):
    env = load_env
    success_batch(env, [dated(1, "12/30/2017", "1/2/2018")])
    env.load()
    status, count, _ = late_result(env, [dated(2, "1/3/2015", "1/5/2015")])
    assert (status, count) == ("WARN", 1)
    assert str(watermark(env)[2]) == "2017-12-30"


def test_unchanged_late_rows_are_reported_but_not_counted(load_env):
    env = load_env
    rows = [dated(1, "1/3/2015", "1/5/2015"), dated(2, "12/30/2017", "1/2/2018")]
    success_batch(env, rows)
    env.load()
    status, count, details = late_result(env, rows)
    assert (status, count, details["unchanged"]) == ("PASS", 0, 1)


def test_updated_old_row_counts_as_late(load_env):
    env = load_env
    rows = [dated(1, "1/3/2015", "1/5/2015"), dated(2, "12/30/2017", "1/2/2018")]
    success_batch(env, rows)
    env.load()
    status, count, details = late_result(env, [dated(1, "1/3/2015", "1/5/2015", sales="999.5"), rows[1]])
    assert (status, count, details["updated"]) == ("WARN", 1, 1)


# ---------------------------------------------------------------------------
# Reprocess (RP1-RP8)
# ---------------------------------------------------------------------------


def test_rp1_reprocess_latest_batch_changes_nothing(load_env):
    env = load_env
    batch = success_batch(env, valid_rows(3))
    first = env.load().batches[0]
    before, mark = facts(env, batch), watermark(env)
    result = env.load(reprocess=True, batch_id=batch)
    again = result.batches[0]
    assert (result.status, again.reprocess, again.facts["unchanged"]) == ("LOADED", True, 3)
    assert facts(env, batch) == before
    assert watermark(env) == (batch, again.load_id, mark[2]) and again.load_id != first.load_id
    assert [r[3] for r in load_rows(env)] == [False, True]
    assert env.load(reprocess=True, batch_id=batch).status == "LOADED"  # repeatable: index allows it


def test_rp2_reprocess_repairs_drifted_fact_with_lineage(load_env):
    env = load_env
    batch = success_batch(env, valid_rows(3))
    env.load()
    before = facts(env, batch)
    env.conn.execute("UPDATE warehouse.fact_sales SET sales_amount = 1 WHERE source_row_id = 2")
    result = env.load(reprocess=True, batch_id=batch)
    assert result.batches[0].facts == {"insert": 0, "update": 1, "unchanged": 2, "stale": 0}
    after = facts(env, batch)
    assert after[2]["sales"] == before[2]["sales"] and after[2]["batch_id"] == batch
    assert after[2]["updated_at"] > before[2]["updated_at"] and after[1] == before[1]
    assert checks(env, result.batches[0].load_id)["L07"][:2] == ("PASS", 0)


def test_rp3_only_the_latest_loaded_batch_can_be_reprocessed(load_env):
    env = load_env
    b1 = success_batch(env, valid_rows(2))
    b2 = success_batch(env, valid_rows(2, start=3))
    env.load()
    result = env.load(reprocess=True, batch_id=b1)
    assert (result.exit_code, f"({b2})" in result.message) == (3, True)


def test_rp4_reprocess_with_nothing_loaded_is_refused(load_env):
    env = load_env
    batch = success_batch(env, valid_rows(2))
    result = env.load(reprocess=True, batch_id=batch)
    assert (result.status, result.exit_code) == ("REFUSED", 3) and load_rows(env) == []


def test_rp5_rp6_later_pending_or_running_batches_do_not_block(load_env):
    env = load_env
    b1 = success_batch(env, valid_rows(2))
    env.load()
    b2 = success_batch(env, valid_rows(2, start=3))
    orphan = manual_batch(env, "RUNNING")
    result = env.load(reprocess=True, batch_id=b1)
    assert result.status == "LOADED" and watermark(env)[0] == b1
    env.conn.execute("UPDATE audit.batch_log SET status = 'FAILED', finished_at = now() WHERE batch_id = %s",
                     (orphan,))
    assert env.load().loaded_batch_ids == [b2]


def test_rp7_stale_facts_block_a_reprocess(load_env):
    env = load_env
    b1 = success_batch(env, valid_rows(2))
    env.load()
    b2 = success_batch(env, valid_rows(2))
    env.conn.execute("UPDATE warehouse.fact_sales SET batch_id = %s WHERE source_row_id = 1", (b2,))
    result = env.load(reprocess=True, batch_id=b1)
    assert (result.status, result.exit_code) == ("FAILED", 3)
    assert checks(env, result.batches[0].load_id)["L05"][2]["stale"] == 1
    assert facts(env, b1)[1]["batch_id"] == b2  # never overwritten by the older batch


def test_rp8_reprocess_waits_for_no_extraction(load_env):
    env = load_env
    batch = success_batch(env, valid_rows(2))
    env.load()
    with get_connection(env.config, autocommit=True) as holder:
        holder.execute("SELECT pg_advisory_lock(hashtext(%s))", (batch_log.lock_key(env.source),))
        result = env.load(reprocess=True, batch_id=batch)
    assert (result.status, result.exit_code) == ("LOCKED", 5)
    assert [r[3] for r in load_rows(env)] == [False]
