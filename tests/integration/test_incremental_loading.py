"""Phase 7 integration tests: incremental-loading scenarios (T1-T7), audit timestamps (P7-01)
and the incremental-load audit view (P7-02).

Runs only against the *_test database through ``load_env`` (own source name,
guarded per-test cleanup). T7 splits the real source file into batches inside
the test's own temporary directory; nothing is written to the repository and
the raw file is only read.
"""

from __future__ import annotations

import csv
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from src.database import schema_spec as spec
from src.database.verify_schema import verify_etl, verify_load
from src.etl import warehouse_loader
from src.etl.extract_stage import run_extract
from src.etl.reconcile_warehouse import run_reconciliation
from src.etl.source_spec import DEFAULT_SOURCE_FILE
from tests.csv_factory import make_row, valid_rows, write_csv
from tests.integration.load_helpers import checks, dated, facts, load_rows, success_batch, watermark

pytestmark = pytest.mark.integration

VIEW = "audit.v_incremental_load_audit"
VIEW_COLUMNS = spec.LOAD_VIEWS[VIEW]


def audit_rows(env) -> list[dict]:
    """This test's rows of the audit view, in batch and load order."""
    query = (f"SELECT {', '.join(VIEW_COLUMNS)} FROM {VIEW} WHERE source_name = %s "
             "ORDER BY batch_id, load_id NULLS FIRST")
    return [dict(zip(VIEW_COLUMNS, row, strict=True)) for row in env.rows(query, (env.source,))]


def load_times(env, load_id: int) -> tuple:
    return env.rows("SELECT status, started_at, finished_at FROM audit.load_log WHERE load_id = %s",
                    (load_id,))[0]


def check_times(env, load_id: int) -> list:
    return [r[0] for r in env.rows("SELECT checked_at FROM audit.load_check_results WHERE load_id = %s",
                                   (load_id,))]


def watermark_row(env) -> tuple:
    return env.rows("SELECT last_loaded_batch_id, last_load_id, last_order_date, updated_at "
                    "FROM audit.watermark WHERE source_name = %s", (env.source,))[0]


def reconcile(env, **kwargs):
    return run_reconciliation(env.config, source_name=env.source, **kwargs)


def failed_codes(report) -> set[str]:
    return {r.code for r in report.results if r.failed}


def assert_successful_load_times(env, load_id: int) -> None:
    """P7-01: started_at <= watermark.updated_at <= finished_at; checks not before started_at."""
    status, started, finished = load_times(env, load_id)
    assert status == "SUCCESS"
    *_, last_load_id, _, updated = watermark_row(env)
    assert last_load_id == load_id
    assert started <= updated <= finished
    times = check_times(env, load_id)
    assert len(times) == 10 and all(started <= t for t in times)


def dim_key(env, table: str, where: str, params) -> list[int]:
    key = {"dim_customer": "customer_key", "dim_product": "product_key"}[table]
    return [r[0] for r in env.rows(f"SELECT {key} FROM warehouse.{table} WHERE {where} ORDER BY 1", params)]


# ---------------------------------------------------------------------------
# T1: an identical file is SKIPPED and nothing new is loaded
# ---------------------------------------------------------------------------


def test_t1_identical_file_is_skipped_and_the_load_finds_nothing(load_env):
    env = load_env
    rows = valid_rows(3)
    first = env.extract(rows, force=False)
    assert first.status == "SUCCESS"
    assert env.load().loaded_batch_ids == [first.batch_id]
    facts_before, loads_before, watermark_before = facts(env), load_rows(env), watermark_row(env)

    again = env.extract(rows, force=False)  # same bytes, new file name
    assert (again.status, again.exit_code, again.skipped_because_of) == ("SKIPPED", 0, first.batch_id)
    assert env.scalar("SELECT count(*) FROM staging.stg_sales_raw WHERE batch_id = %s", (again.batch_id,)) == 0

    result = env.load()
    assert (result.status, result.exit_code, result.batches) == ("NOTHING", 0, [])
    assert facts(env) == facts_before and load_rows(env) == loads_before
    assert watermark_row(env) == watermark_before

    skipped = audit_rows(env)[-1]
    assert (skipped["batch_id"], skipped["extraction_status"], skipped["load_id"]) == (again.batch_id, "SKIPPED", None)
    assert skipped["watermark_advanced"] is None and skipped["is_current_watermark_load"] is None
    assert f"batch {first.batch_id}" in skipped["extraction_error_message"]


# ---------------------------------------------------------------------------
# T2: duplicate Row IDs inside a later batch (R12, latest occurrence wins)
# ---------------------------------------------------------------------------


def test_t2_duplicate_row_id_in_a_later_batch_keeps_the_latest_occurrence(load_env):
    env = load_env
    first = success_batch(env, valid_rows(3))
    env.load()
    later = [make_row(2, sales="300.5"), *valid_rows(25, start=4), make_row(2, sales="400.25")]
    extracted = env.extract(later)
    assert extracted.status == "SUCCESS"
    second = extracted.batch_id
    rejected = env.rows("SELECT source_record_no, rule_code FROM audit.rejected_rows WHERE batch_id = %s",
                        (second,))
    assert rejected == [(1, "R12")]  # the earlier occurrence (record 1) is superseded
    assert env.rows("SELECT rows_read, rows_valid, rows_rejected FROM audit.batch_log WHERE batch_id = %s",
                    (second,)) == [(27, 26, 1)]

    result = env.load()
    assert result.batches[0].facts == {"insert": 25, "update": 1, "unchanged": 0, "stale": 0}
    loaded = facts(env)
    assert str(loaded[2]["sales"]) == "400.2500" and loaded[2]["batch_id"] == second
    assert loaded[1]["batch_id"] == first and loaded[3]["batch_id"] == first
    assert env.scalar("SELECT count(*) FROM warehouse.fact_sales WHERE source_row_id = 2") == 1
    assert reconcile(env).passed

    row = audit_rows(env)[-1]
    assert (row["rows_read"], row["rows_valid"], row["rows_rejected"]) == (27, 26, 1)
    assert (row["facts_inserted"], row["facts_updated"]) == (25, 1)


# ---------------------------------------------------------------------------
# T3: a business-key change of an existing Row ID
# ---------------------------------------------------------------------------


def test_t3_business_key_change_moves_the_fact_to_a_new_member(load_env):
    env = load_env
    first = success_batch(env, [
        make_row(1, customer_id="ZZ-71001", customer_name="Key Change Old"),
        make_row(2, product_id="ZZ-PR-71001", product_name="ZZ Key Change Product"),
    ])
    env.load()
    old_customer = dim_key(env, "dim_customer", "customer_id = %s", ("ZZ-71001",))
    old_product = dim_key(env, "dim_product", "product_id = %s", ("ZZ-PR-71001",))
    before = facts(env)

    second = success_batch(env, [
        make_row(1, customer_id="ZZ-71002", customer_name="Key Change New"),
        make_row(2, product_id="ZZ-PR-71001", product_name="ZZ Key Change Product Renamed"),
    ])
    result = env.load()
    batch = result.batches[0]
    assert batch.facts == {"insert": 0, "update": 2, "unchanged": 0, "stale": 0}
    assert batch.dimension_counts["customer"]["inserted"] == 1 and batch.dimension_counts["product"]["inserted"] == 1

    new_customer = dim_key(env, "dim_customer", "customer_id = %s", ("ZZ-71002",))
    products = dim_key(env, "dim_product", "product_id = %s", ("ZZ-PR-71001",))
    assert len(new_customer) == 1 and len(products) == 2  # composite product key: a new member
    new_product = [k for k in products if k not in old_product]
    after = facts(env)
    assert after[1]["customer_key"] == new_customer[0] != old_customer[0]
    assert env.scalar("SELECT product_key FROM warehouse.fact_sales WHERE source_row_id = 2") == new_product[0]
    assert {after[1]["batch_id"], after[2]["batch_id"]} == {second}
    assert after[1]["created_at"] == before[1]["created_at"]
    # the old members stay (Type 1 never removes a member)
    assert dim_key(env, "dim_customer", "customer_id = %s", ("ZZ-71001",)) == old_customer
    assert set(old_product) <= set(products) and before[1]["batch_id"] == first
    report = reconcile(env)
    assert report.passed and report.exit_code == 0


# ---------------------------------------------------------------------------
# T4: an invalid later version of an already loaded Row ID
# ---------------------------------------------------------------------------


def test_t4_invalid_later_version_is_rejected_and_the_fact_is_kept(load_env):
    env = load_env
    first = success_batch(env, valid_rows(25))
    env.load()
    before = facts(env)

    extracted = env.extract([make_row(1, quantity="0"), *valid_rows(24, start=26)])
    assert extracted.status == "SUCCESS"
    second = extracted.batch_id
    assert env.rows("SELECT source_record_no, rule_code FROM audit.rejected_rows WHERE batch_id = %s",
                    (second,)) == [(1, "R06")]
    assert env.scalar("SELECT count(*) FROM staging.stg_sales_clean WHERE batch_id = %s AND source_row_id = 1",
                      (second,)) == 0

    result = env.load()
    assert result.batches[0].facts == {"insert": 24, "update": 0, "unchanged": 0, "stale": 0}
    after = facts(env)
    assert after[1] == before[1] and after[1]["batch_id"] == first  # values and lineage unchanged
    assert env.scalar("SELECT quantity FROM warehouse.fact_sales WHERE source_row_id = 1") == 2
    report = reconcile(env)
    assert report.passed  # the eligible version of Row ID 1 is still the one of the first batch


# ---------------------------------------------------------------------------
# T5: an attribute-only dimension change
# ---------------------------------------------------------------------------


def test_t5_attribute_only_change_updates_the_dimension_not_the_fact(load_env):
    env = load_env
    first = success_batch(env, [make_row(1, customer_id="ZZ-72001", customer_name="Attribute Old", segment="Consumer")])
    env.load()
    before = facts(env)
    member_before = env.rows("SELECT customer_key, customer_name, segment, updated_at FROM warehouse.dim_customer "
                             "WHERE customer_id = 'ZZ-72001'")

    success_batch(env, [make_row(1, customer_id="ZZ-72001", customer_name="Attribute New", segment="Corporate")])
    result = env.load()
    batch = result.batches[0]
    assert batch.facts == {"insert": 0, "update": 0, "unchanged": 1, "stale": 0}
    assert batch.dimension_counts["customer"]["updated"] == 1
    member_after = env.rows("SELECT customer_key, customer_name, segment, updated_at FROM warehouse.dim_customer "
                            "WHERE customer_id = 'ZZ-72001'")
    assert member_after[0][:3] == (member_before[0][0], "Attribute New", "Corporate")
    assert member_after[0][3] > member_before[0][3]
    assert facts(env) == before and before[1]["batch_id"] == first  # fact untouched, lineage kept

    l09 = checks(env, batch.load_id)["L09"]
    assert l09[0] == "WARN" and l09[1] == 1
    row = audit_rows(env)[-1]
    assert row["warning_check_codes"] == ["L09"] and row["failed_check_codes"] == []
    assert row["facts_unchanged"] == 1 and row["dimension_counts"]["customer"]["updated"] == 1
    assert reconcile(env).passed


# ---------------------------------------------------------------------------
# T6: audit timestamp ordering (P7-01)
# ---------------------------------------------------------------------------


def test_t6_audit_timestamps_are_in_event_order(load_env, monkeypatch):
    env = load_env
    first = success_batch(env, [dated(1, "1/3/2016", "1/6/2016"), dated(2, "2/3/2016", "2/6/2016")])
    result = env.load()
    load_id = result.batches[0].load_id
    assert_successful_load_times(env, load_id)
    started = load_times(env, load_id)[1]
    # facts and dimensions keep the transaction time (now()), which precedes started_at
    assert all(f["updated_at"] <= started for f in facts(env).values())

    reprocessed = env.load(batch_id=first, reprocess=True)
    assert_successful_load_times(env, reprocessed.batches[0].load_id)

    # a failed load: finished on the control connection, also after started_at
    second = success_batch(env, [dated(3, "3/3/2016", "3/6/2016")])

    def boom(*args, **kwargs):
        raise RuntimeError("injected failure")

    with monkeypatch.context() as patch:  # undoes only this patch, not load_env's source name
        patch.setattr(warehouse_loader, "classify_fact_rows", boom)
        assert env.load().status == "FAILED"
    [failed_id] = [r[0] for r in load_rows(env) if r[2] == "FAILED"]
    status, f_started, f_finished = load_times(env, failed_id)
    assert status == "FAILED" and f_started <= f_finished

    # a blocking check failure: check results recorded after the rollback, not before started_at
    third_rows = [dated(4, "1/5/2019", "1/8/2019")]
    retried = env.load()  # the failed batch loads now
    assert retried.loaded_batch_ids == [second]
    assert_successful_load_times(env, retried.batches[0].load_id)
    success_batch(env, third_rows)
    assert env.load().status == "FAILED"
    blocked_id = load_rows(env)[-1][0]
    b_status, b_started, b_finished = load_times(env, blocked_id)
    assert b_status == "FAILED" and b_started <= b_finished
    assert check_times(env, blocked_id) and all(b_started <= t for t in check_times(env, blocked_id))

    for row in audit_rows(env):
        if row["load_id"] is not None:
            assert row["load_finished_at"] is not None and row["load_started_at"] <= row["load_finished_at"]


# ---------------------------------------------------------------------------
# P7-02: the incremental-load audit view
# ---------------------------------------------------------------------------


def test_view_has_one_row_per_attempt_and_rebuilds_the_watermark(load_env, monkeypatch):
    env = load_env
    first = success_batch(env, [dated(1, "1/3/2016", "1/6/2016"), dated(2, "2/3/2016", "2/6/2016")])
    env.load()
    env.load(batch_id=first, reprocess=True)
    second = success_batch(env, [dated(3, "6/3/2016", "6/6/2016")])

    def boom(*args, **kwargs):
        raise RuntimeError("injected failure")

    with monkeypatch.context() as patch:  # undoes only this patch, not load_env's source name
        patch.setattr(warehouse_loader, "classify_fact_rows", boom)
        env.load()
    env.load()  # retry succeeds
    third = success_batch(env, [dated(4, "1/5/2019", "1/8/2019")])
    env.load()  # L02 blocks
    rejected = env.extract([make_row(i, quantity="0") for i in range(1, 4)])  # extraction fails (> 5 % rejected)
    assert rejected.status == "FAILED"
    pending = success_batch(env, valid_rows(1, start=50))  # extracted, never loaded (behind the failed third)

    rows = audit_rows(env)
    attempts = [(r["batch_id"], r["load_status"], r["reprocess"]) for r in rows]
    assert attempts == [
        (first, "SUCCESS", False), (first, "SUCCESS", True),
        (second, "FAILED", False), (second, "SUCCESS", False),
        (third, "FAILED", False),
        (rejected.batch_id, None, None), (pending, None, None),
    ]
    # no duplication from the check-result joins
    assert len(rows) == env.scalar("SELECT count(*) FROM audit.load_log WHERE source_name = %s", (env.source,)) + 2

    def wm(r):
        return (r["watermark_advanced"], r["previous_watermark_batch_id"], r["new_watermark_batch_id"],
                r["previous_last_order_date"], r["new_last_order_date"], r["is_current_watermark_load"])

    d1, d2 = date(2016, 2, 3), date(2016, 6, 3)
    assert wm(rows[0]) == (True, None, first, None, d1, False)
    assert wm(rows[1]) == (False, first, first, d1, d1, False)        # reprocess: batch and date stay
    assert wm(rows[2]) == (False, first, first, d1, d1, False)        # failed: nothing moved
    assert wm(rows[3]) == (True, first, second, d1, d2, True)         # current watermark
    assert wm(rows[4]) == (False, second, second, d2, d2, False)
    assert wm(rows[5]) == wm(rows[6]) == (None,) * 5 + (None,)
    batch_id, load_id, last_order_date = watermark(env)
    assert (rows[3]["new_watermark_batch_id"], rows[3]["load_id"], rows[3]["new_last_order_date"]) == (
        batch_id, load_id, last_order_date)

    assert rows[2]["error_message"] and "injected failure" in rows[2]["error_message"]
    assert rows[2]["failed_check_codes"] == []  # L01-L03 passed; the error came after them
    assert rows[6]["failed_check_codes"] is None  # no load attempt, no check results
    assert rows[4]["failed_check_codes"] == ["L02"] and rows[4]["facts_inserted"] is None
    assert rows[0]["failed_check_codes"] == [] and rows[0]["facts_inserted"] == 2
    assert rows[5]["extraction_status"] == "FAILED" and "B03" in rows[5]["extraction_failed_check_codes"]
    assert "B03" in rows[5]["extraction_error_message"]
    assert rows[0]["extraction_failed_check_codes"] == []
    assert all(r["load_finished_at"] >= r["load_started_at"] for r in rows if r["load_id"] is not None)
    assert rows[0]["file_sha256"] and rows[0]["source_file"].endswith(".csv")


def test_view_is_read_only_and_registered(load_env):
    env = load_env
    assert env.rows("SELECT is_updatable, is_insertable_into FROM information_schema.views "
                    "WHERE table_schema = 'audit' AND table_name = 'v_incremental_load_audit'") == [("NO", "NO")]
    with pytest.raises(psycopg.Error, match="cannot update view"):
        env.conn.execute(f"UPDATE {VIEW} SET load_status = 'SUCCESS' WHERE false")
    assert verify_load(env.conn) == [] and verify_etl(env.conn) == []


def test_verify_load_reports_a_changed_view(rollback_conn):
    rollback_conn.execute(f"ALTER VIEW {VIEW} RENAME COLUMN load_finished_at TO finished")
    problems = verify_load(rollback_conn)
    assert len(problems) == 1 and problems[0].startswith(f"view {VIEW}: found")
    assert verify_etl(rollback_conn) == []  # load views are not ETL views


WATERMARK_COLUMNS = ("watermark_advanced", "previous_watermark_batch_id", "new_watermark_batch_id",
                     "previous_last_order_date", "new_last_order_date")


def real_watermark(env) -> tuple:
    """(last_loaded_batch_id, last_load_id, last_order_date); all None before the row exists."""
    rows = env.rows("SELECT last_loaded_batch_id, last_load_id, last_order_date FROM audit.watermark "
                    "WHERE source_name = %s", (env.source,))
    return rows[0] if rows else (None, None, None)


def view_row_of_load(env, load_id: int) -> dict:
    rows = env.rows(f"SELECT {', '.join(VIEW_COLUMNS)} FROM {VIEW} WHERE load_id = %s", (load_id,))
    assert len(rows) == 1
    return dict(zip(VIEW_COLUMNS, rows[0], strict=True))


def test_view_watermark_matches_the_real_watermark_after_every_attempt(load_env, monkeypatch, tmp_path):
    """Audit regression: the view's previous/new watermark equals audit.watermark before/after each attempt.

    09_advance_watermark.sql stores GREATEST(old, batch max); the view rebuilds it as a running max.
    A later batch with an OLDER maximum order date must not lower either.
    """
    env = load_env
    seen: list[tuple[str, int, dict]] = []

    def attempt(label, run, *, advanced: bool):
        before = real_watermark(env)
        run()
        load_id = env.scalar("SELECT max(load_id) FROM audit.load_log WHERE source_name = %s", (env.source,))
        after = real_watermark(env)
        row = view_row_of_load(env, load_id)
        assert row["watermark_advanced"] is advanced, label
        assert (row["previous_watermark_batch_id"], row["previous_last_order_date"]) == (before[0], before[2]), label
        assert (row["new_watermark_batch_id"], row["new_last_order_date"]) == (after[0], after[2]), label
        assert row["is_current_watermark_load"] == (after[1] == load_id), label
        l08 = checks(env, load_id).get("L08")
        if l08 is not None:  # independent record: the value read under the row lock (S2)
            assert l08[2]["last_order_date"] == (before[2].isoformat() if before[2] else None), label
        # invariant: the current watermark load reports the stored last_order_date
        current = [r for r in audit_rows(env) if r["is_current_watermark_load"]]
        assert len(current) == 1 and current[0]["new_last_order_date"] == after[2], label
        seen.append((label, load_id, row))
        return row

    def boom(*args, **kwargs):
        raise RuntimeError("injected failure")

    def failing_load():
        with monkeypatch.context() as patch:  # undoes only this patch, not load_env's source name
            patch.setattr(warehouse_loader, "classify_fact_rows", boom)
            assert env.load().status == "FAILED"

    june, sept = date(2017, 6, 30), date(2017, 9, 1)
    first = success_batch(env, [dated(1, "6/30/2017", "7/3/2017")])
    attempt("normal advancing load", env.load, advanced=True)

    older = success_batch(env, [dated(2, "1/15/2016", "1/18/2016")])
    row = attempt("later batch, older maximum order date", env.load, advanced=True)
    assert (row["previous_watermark_batch_id"], row["new_watermark_batch_id"]) == (first, older)
    assert row["previous_last_order_date"] == row["new_last_order_date"] == june  # never moves backwards

    retried = success_batch(env, [dated(3, "3/1/2017", "3/4/2017")])
    row = attempt("injected failed load", failing_load, advanced=False)
    assert row["load_status"] == "FAILED" and row["new_watermark_batch_id"] == older
    row = attempt("successful retry", env.load, advanced=True)
    assert row["new_watermark_batch_id"] == retried and row["new_last_order_date"] == june
    row = attempt("reprocess", lambda: env.load(batch_id=retried, reprocess=True), advanced=False)
    assert row["reprocess"] and row["new_watermark_batch_id"] == retried and row["is_current_watermark_load"]

    path = write_csv(tmp_path / "zero_clean_rows.csv", [make_row(4, quantity="0")])
    extracted = run_extract(env.config, path, max_reject_pct=Decimal(100), on_batch_created=env.register)
    assert extracted.status == "SUCCESS"
    assert env.scalar("SELECT count(*) FROM staging.stg_sales_clean WHERE batch_id = %s", (extracted.batch_id,)) == 0
    row = attempt("successful zero-clean-row batch", env.load, advanced=True)
    assert row["new_watermark_batch_id"] == extracted.batch_id and row["new_last_order_date"] == june

    newer = success_batch(env, [dated(5, "9/1/2017", "9/4/2017")])
    row = attempt("newer maximum order date", env.load, advanced=True)
    assert row["new_watermark_batch_id"] == newer and row["new_last_order_date"] == sept

    success_batch(env, [dated(6, "1/5/2019", "1/8/2019")])
    row = attempt("blocking L02 failure", env.load, advanced=False)
    assert row["failed_check_codes"] == ["L02"] and row["new_watermark_batch_id"] == newer

    # historical values are stable after later loads; only the current-pointer column may change
    stable = [c for c in VIEW_COLUMNS if c != "is_current_watermark_load"]
    for label, load_id, then in seen:
        now = view_row_of_load(env, load_id)
        assert {c: now[c] for c in stable} == {c: then[c] for c in stable}, label
    current = [load_id for _, load_id, _ in seen if view_row_of_load(env, load_id)["is_current_watermark_load"]]
    assert current == [real_watermark(env)[1]] == [seen[-2][1]]  # the newer-date load; L02 moved nothing
    assert [then["is_current_watermark_load"] for _, _, then in seen].count(True) == 6  # current when written


# ---------------------------------------------------------------------------
# T7: the real source file split into batches, loaded incrementally
# ---------------------------------------------------------------------------


def _split_real_file(tmp_path) -> list[tuple[str, object, date]]:
    """Header + one 2014-2016 batch + twelve monthly 2017 batches; (name, path, max order date)."""
    raw = DEFAULT_SOURCE_FILE.read_bytes()
    header, *records = raw.split(b"\r\n")
    assert records[-1] == b""
    groups: dict[str, list[bytes]] = {}
    latest: dict[str, date] = {}
    for line in records[:-1]:
        month, day, year = map(int, next(csv.reader([line.decode("cp1252")]))[2].split("/"))
        name = "2014_2016" if year < 2017 else f"2017_{month:02d}"
        groups.setdefault(name, []).append(line)
        latest[name] = max(latest.get(name, date.min), date(year, month, day))
    parts = []
    for name in ["2014_2016", *(f"2017_{m:02d}" for m in range(1, 13))]:
        path = tmp_path / f"superstore_{name}.csv"
        path.write_bytes(b"\r\n".join([header, *groups[name]]) + b"\r\n")
        parts.append((name, path, latest[name]))
    assert sum(len(g) for g in groups.values()) == 9994
    return parts


@pytest.mark.needs_real_file  # Phase 11 (G8): skipped only when the real CSV is absent
def test_t7_real_file_in_fourteen_incremental_batches(load_env, tmp_path):
    env = load_env
    parts = _split_real_file(tmp_path)
    loaded = []
    for name, path, _ in parts:
        extracted = run_extract(env.config, path, max_reject_pct=Decimal(5), on_batch_created=env.register)
        assert extracted.status == "SUCCESS", (name, extracted.message)
        result = env.load()
        assert result.loaded_batch_ids == [extracted.batch_id], name
        batch = result.batches[0]
        assert batch.facts["update"] == batch.facts["stale"] == 0 and batch.facts["unchanged"] == 0
        assert batch.facts["insert"] == env.scalar("SELECT rows_valid FROM audit.batch_log WHERE batch_id = %s",
                                                    (extracted.batch_id,))
        assert checks(env, batch.load_id)["L08"][0] == "PASS", name  # months in order: nothing is late
        assert_successful_load_times(env, batch.load_id)
        loaded.append(extracted.batch_id)
    assert loaded == sorted(loaded)

    # 1. the complete dataset, loaded incrementally, matches the raw-file baseline exactly
    report = reconcile(env, expect_baseline=True)
    assert report.passed and report.exit_code == 0 and report.wrote_nothing
    totals = {r.code: r for r in report.results}["H08"].details
    assert (totals["facts"], totals["orders"]) == (9994, 5009)
    assert Decimal(str(totals["sales"])) == Decimal("2297200.8603")
    rows = audit_rows(env)
    assert [r["batch_id"] for r in rows] == loaded and sum(r["facts_inserted"] for r in rows) == 9994
    for i, (row, (_, _, latest)) in enumerate(zip(rows, parts, strict=True)):
        assert row["watermark_advanced"] is True and row["load_finished_at"] is not None
        assert row["previous_watermark_batch_id"] == (loaded[i - 1] if i else None)
        assert row["new_watermark_batch_id"] == loaded[i] and row["new_last_order_date"] == latest
    assert watermark(env) == (loaded[-1], rows[-1]["load_id"], date(2017, 12, 30))
    assert rows[-1]["is_current_watermark_load"] and not any(r["is_current_watermark_load"] for r in rows[:-1])

    # 2. a correction batch: Row ID 1 (ordered 2016) gets a new Sales value; Row ID 2 is resent unchanged
    with DEFAULT_SOURCE_FILE.open(encoding="cp1252", newline="") as source:
        original = {int(r[0]): r for r in csv.reader(source) if r[0] in ("1", "2")}
    assert original[1][17] == "261.96"
    corrected = [*original[1][:17], "300.00", *original[1][18:]]
    path = write_csv(tmp_path / "superstore_correction.csv", [corrected, original[2]])
    extracted = run_extract(env.config, path, max_reject_pct=Decimal(5), on_batch_created=env.register)
    assert extracted.status == "SUCCESS"
    result = env.load()
    batch = result.batches[0]
    assert batch.facts == {"insert": 0, "update": 1, "unchanged": 1, "stale": 0}
    l08 = checks(env, batch.load_id)["L08"]
    assert l08[0] == "WARN" and l08[1] == 1 and l08[2]["example_row_ids"] == [1]  # a late update, still applied
    assert_successful_load_times(env, batch.load_id)
    fact_1 = env.rows("SELECT sales_amount, batch_id FROM warehouse.fact_sales WHERE source_row_id = 1")[0]
    assert fact_1 == (Decimal("300.0000"), extracted.batch_id)
    assert env.scalar("SELECT batch_id FROM warehouse.fact_sales WHERE source_row_id = 2") == loaded[0]

    # 3. the full history still reconciles after the correction ...
    report = reconcile(env)
    assert report.passed and report.wrote_nothing
    totals = {r.code: r for r in report.results}["H08"].details
    assert Decimal(str(totals["sales"])) == Decimal("2297200.8603") + Decimal("38.04")
    # ... and the raw-file baseline no longer matches, exactly where the correction changed it
    report = reconcile(env, expect_baseline=True)
    assert failed_codes(report) == {"H09"} and report.exit_code == 3
    metrics = {r.code: r for r in report.results}["H09"].details["metrics"]
    assert {name for name, m in metrics.items() if not m["match"]} == {
        "sales", "gross_sales", "cost", "average_order_value"}
    assert Decimal(str(metrics["sales"]["actual"])) - Decimal(str(metrics["sales"]["expected"])) == Decimal("38.04")

    last = audit_rows(env)[-1]
    assert (last["batch_id"], last["facts_updated"], last["facts_unchanged"]) == (extracted.batch_id, 1, 1)
    assert last["warning_check_codes"] == ["L08"]
    assert (last["previous_watermark_batch_id"], last["new_watermark_batch_id"]) == (loaded[-1], extracted.batch_id)
    assert last["previous_last_order_date"] == last["new_last_order_date"] == date(2017, 12, 30)
