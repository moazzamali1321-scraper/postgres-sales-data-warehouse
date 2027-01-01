"""Phase 9 integration tests: the performance optimizations keep every result and guarantee.

Step 1: planner statistics refreshed inside the extraction transaction.
Step 2: planner statistics refreshed inside the load transaction (SKIP_LOCKED).
Step 3: inlinable (non-STRICT) parse functions with unchanged results.
Step 4A: JIT disabled for the reconciliation transaction only.
(The H10, H12 and H13 rewrites are covered by their existing behaviour tests.)
"""
from __future__ import annotations

import csv
import dataclasses
import io
import json
import threading
import time
from decimal import Decimal

import pytest

from src.database import init_db
from src.database.connection import get_connection
from src.database.verify_schema import verify_etl
from src.etl import extract_stage, reconcile_warehouse, validation, warehouse_loader
from src.etl.extract_stage import run_extract
from src.etl.reconcile_warehouse import run_reconciliation
from src.etl.source_spec import DEFAULT_SOURCE_FILE, SOURCE_ENCODING
from tests.csv_factory import make_row, valid_rows, write_csv
from tests.integration.load_helpers import Worker, load_rows, success_batch

# The Phase 4-8 definitions (declared STRICT), kept here as the reference for the equivalence test.
STRICT_REFERENCE = """
CREATE FUNCTION pg_temp.ref_parse_int(value text) RETURNS integer LANGUAGE sql IMMUTABLE STRICT AS $$
    SELECT CASE WHEN value ~ '^[0-9]{1,9}$' THEN value::integer END
$$;
CREATE FUNCTION pg_temp.ref_parse_decimal4(value text) RETURNS numeric LANGUAGE sql IMMUTABLE STRICT AS $$
    SELECT CASE WHEN value ~ '^-?[0-9]{1,8}([.][0-9]{1,4})?$' THEN value::numeric END
$$;
CREATE FUNCTION pg_temp.ref_parse_mdy_date(value text) RETURNS date LANGUAGE sql IMMUTABLE STRICT AS $$
    SELECT CASE WHEN value ~ '^[0-9]{1,2}/[0-9]{1,2}/[0-9]{4}$' THEN
        CASE WHEN split_part(value, '/', 1)::integer BETWEEN 1 AND 12
              AND split_part(value, '/', 3)::integer >= 1 THEN
            CASE WHEN split_part(value, '/', 2)::integer BETWEEN 1 AND EXTRACT(DAY FROM (
                        make_date(split_part(value, '/', 3)::integer, split_part(value, '/', 1)::integer, 1)
                        + INTERVAL '1 month' - INTERVAL '1 day'))::integer
                 THEN make_date(split_part(value, '/', 3)::integer,
                                split_part(value, '/', 1)::integer,
                                split_part(value, '/', 2)::integer)
            END
        END
    END
$$;
"""
EDGE_CASES = [
    None, "", " ", "0", "00012", "1", "-1", "+1", "1.5", "123456789", "1234567890", " 12", "12 ", "1e3", "abc",
    "-0", "0.0", "1.2345", "1.23456", "12345678.1234", "123456789.1", "-12345678.9999", ".5", "5.", "--1",
    "1/1/2016", "01/01/2016", "2/29/2016", "2/29/2015", "2/30/2016", "4/31/2016", "12/31/2017", "13/1/2016",
    "0/1/2016", "1/0/2016", "1/32/2016", "1/1/0000", "1/1/0001", "1/1/16", "2016-01-01", "1/1/2016 ", "١/١/٢٠١٦",
]


def estimated_rows(conn, sql: str, params=()) -> int:
    plan = conn.execute(f"EXPLAIN (FORMAT JSON) {sql}", params).fetchone()[0]
    return plan[0]["Plan"]["Plan Rows"]


def strict_flags(conn) -> dict[str, bool]:
    return dict(conn.execute("SELECT p.proname, p.proisstrict FROM pg_proc p JOIN pg_namespace n "
                             "ON n.oid = p.pronamespace WHERE n.nspname = 'staging' "
                             "AND p.proname LIKE 'try_parse_%'").fetchall())


# ---------------------------------------------------------------------------
# Step 1: extraction statistics
# ---------------------------------------------------------------------------


def test_extraction_refreshes_statistics_inside_its_transaction_before_the_checks(load_env, monkeypatch):
    env = load_env
    success_batch(env, valid_rows(40))
    env.conn.execute("ANALYZE staging.stg_sales_clean")  # what autovacuum would leave: only the first batch
    calls: list[str] = []
    seen: dict = {}
    real_refresh, real_rules, real_checks = (validation.refresh_statistics, validation.rule_results,
                                             validation.run_quality_checks)

    def refresh(conn):
        calls.append("refresh")
        real_refresh(conn)

    def rules(conn, batch_id):
        calls.append("rules")
        return real_rules(conn, batch_id)

    def checks(conn, batch_id, rows_read, max_reject_pct):
        calls.append("checks")
        seen["estimate"] = estimated_rows(conn, "SELECT 1 FROM staging.stg_sales_clean WHERE batch_id = %s",
                                          (batch_id,))
        seen["in_transaction"] = conn.info.transaction_status.name
        return real_checks(conn, batch_id, rows_read, max_reject_pct)

    with monkeypatch.context() as patch:
        patch.setattr(validation, "refresh_statistics", refresh)
        patch.setattr(validation, "rule_results", rules)
        patch.setattr(validation, "run_quality_checks", checks)
        second = success_batch(env, valid_rows(120, start=200))
    assert calls == ["refresh", "rules", "checks"]  # after the transforms, before every rule result and check
    assert seen["in_transaction"] == "INTRANS"
    assert 60 <= seen["estimate"] <= 240, seen  # the new batch is visible to the planner (~120 rows, not ~1)
    assert env.scalar("SELECT count(*) FROM staging.stg_sales_clean WHERE batch_id = %s", (second,)) == 120


def test_a_failed_extraction_still_rolls_back_everything(load_env):
    env = load_env
    rows = [*valid_rows(5), *(make_row(10 + i, quantity="0") for i in range(5))]  # 50 % rejected: B03 blocks
    result = env.extract(rows)
    assert (result.status, result.failure_kind) == ("FAILED", "BLOCKING")
    for table in ("staging.stg_sales_raw", "staging.stg_sales_clean", "audit.rejected_rows"):
        assert env.scalar(f"SELECT count(*) FROM {table} WHERE batch_id = %s", (result.batch_id,)) == 0, table


def test_extraction_does_not_wait_for_a_held_statistics_lock(load_env):
    env = load_env
    with get_connection(env.config, autocommit=True) as holder, holder.transaction():
        for table in validation.STAGING_STATISTICS_COLUMNS:
            holder.execute(f"LOCK TABLE {table} IN SHARE UPDATE EXCLUSIVE MODE")  # as a concurrent ANALYZE holds
        worker = Worker(lambda: env.extract(valid_rows(3)), "extract").start()
        result = worker.join(20)  # SKIP_LOCKED: no wait (a plain ANALYZE would wait for the holder's commit)
    assert result.status == "SUCCESS" and result.rows_valid == 3


def test_concurrent_extractions_of_two_sources_are_not_serialised(load_env, monkeypatch, tmp_path):
    env = load_env
    other = f"{env.source}y"
    reached, release = threading.Event(), threading.Event()
    real_checks = validation.run_quality_checks

    def checks(conn, batch_id, rows_read, max_reject_pct):
        if threading.current_thread().name == "extract-A":  # A holds its statistics locks until it commits
            reached.set()
            assert release.wait(60)
        return real_checks(conn, batch_id, rows_read, max_reject_pct)

    monkeypatch.setattr(validation, "run_quality_checks", checks)
    first = Worker(lambda: env.extract(valid_rows(4)), "extract-A").start()
    try:
        assert reached.wait(60)
        with monkeypatch.context() as patch:
            patch.setattr(extract_stage, "SOURCE_NAME", other)
            started = time.monotonic()
            second = run_extract(env.config, write_csv(tmp_path / "b.csv", valid_rows(4, start=500)),
                                 max_reject_pct=Decimal(5), on_batch_created=env.register)
            elapsed = time.monotonic() - started
    finally:
        release.set()
    assert second.status == "SUCCESS" and elapsed < 15  # finished while A was still open
    assert first.join().status == "SUCCESS"


# ---------------------------------------------------------------------------
# Step 2: load statistics
# ---------------------------------------------------------------------------


def test_load_refreshes_statistics_before_the_post_load_checks_and_commits_them(load_env, monkeypatch):
    env = load_env
    success_batch(env, valid_rows(30))
    assert env.load().status == "LOADED"
    env.conn.execute("ANALYZE warehouse.fact_sales")  # statistics as autovacuum would leave them
    batch = success_batch(env, valid_rows(90, start=300))
    seen: dict = {}
    real_refresh = warehouse_loader.refresh_statistics

    def refresh(conn):
        real_refresh(conn)
        seen["estimate"] = estimated_rows(conn, "SELECT 1 FROM warehouse.fact_sales WHERE batch_id = %s", (batch,))

    monkeypatch.setattr(warehouse_loader, "refresh_statistics", refresh)
    result = env.load()
    assert result.status == "LOADED"
    assert 45 <= seen["estimate"] <= 180, seen  # inside the work transaction, before L04-L10 run
    # committed with the load: a reconciliation right after it plans with the new rows (no autovacuum needed)
    assert 45 <= estimated_rows(env.conn, "SELECT 1 FROM warehouse.fact_sales WHERE batch_id = %s", (batch,)) <= 180
    report = run_reconciliation(env.config, source_name=env.source)
    assert report.passed and report.wrote_nothing


def test_a_failed_load_rolls_back_with_the_statistics_refresh(load_env, monkeypatch):
    env = load_env
    batch = success_batch(env, valid_rows(3))
    real = warehouse_loader.upsert_facts
    refreshed = []

    def corrupt(conn, batch_id):
        rowcount = real(conn, batch_id)
        conn.execute("UPDATE warehouse.fact_sales SET quantity = quantity + 1 WHERE source_row_id = 2")
        return rowcount

    monkeypatch.setattr(warehouse_loader, "upsert_facts", corrupt)
    real_refresh = warehouse_loader.refresh_statistics
    monkeypatch.setattr(warehouse_loader, "refresh_statistics", lambda conn: (refreshed.append(1), real_refresh(conn)))
    result = env.load()
    assert result.status == "FAILED" and refreshed == [1]  # L06 still catches the defect after the refresh
    assert env.scalar("SELECT count(*) FROM warehouse.fact_sales WHERE batch_id = %s", (batch,)) == 0
    assert [r[2] for r in load_rows(env)] == ["FAILED"]


def test_load_does_not_wait_for_a_held_statistics_lock(load_env):
    env = load_env
    success_batch(env, valid_rows(3))
    with get_connection(env.config, autocommit=True) as holder, holder.transaction():
        for table in warehouse_loader.WAREHOUSE_STATISTICS_COLUMNS:
            holder.execute(f"LOCK TABLE {table} IN SHARE UPDATE EXCLUSIVE MODE")
        started = time.monotonic()
        result = Worker(lambda: env.load(), "load").start().join(25)
        elapsed = time.monotonic() - started
    assert result.status == "LOADED" and elapsed < 15  # a plain ANALYZE would wait for lock_timeout (30 s) and fail


# Other dimension members than valid_rows(): concurrent loads that write the SAME dimension members wait for
# each other's row locks at the dimension UPSERT (Phase 5 behaviour, unchanged); this test isolates Phase 9.
DISJOINT = {"customer_id": "ZZ-90909", "customer_name": "Zoe Zed", "product_id": "OFF-PA-90000009",
            "product_name": "Phase 9 paper", "category": "Office Supplies", "sub_category": "Paper",
            "postal_code": "10024", "city": "New York City", "state": "New York", "region": "East",
            "ship_mode": "First Class"}


def test_concurrent_loads_of_two_sources_are_not_serialised(load_env, monkeypatch):
    env = load_env
    other = dataclasses.replace(env, source=f"{env.source}y")
    success_batch(env, valid_rows(5))
    with monkeypatch.context() as patch:
        patch.setattr(extract_stage, "SOURCE_NAME", other.source)
        success_batch(other, [make_row(600 + i, **DISJOINT) for i in range(5)])
    reached, release = threading.Event(), threading.Event()
    real_refresh = warehouse_loader.refresh_statistics

    def refresh(conn):
        real_refresh(conn)
        if threading.current_thread().name == "load-A":  # A keeps its statistics locks until its commit
            reached.set()
            assert release.wait(60)

    monkeypatch.setattr(warehouse_loader, "refresh_statistics", refresh)
    first = Worker(lambda: env.load(), "load-A").start()
    try:
        assert reached.wait(60)
        started = time.monotonic()
        second = other.load()  # skips its refresh instead of waiting for A
        elapsed = time.monotonic() - started
    finally:
        release.set()
    assert second.status == "LOADED" and elapsed < 15
    assert first.join().status == "LOADED"
    for source in (env.source, other.source):
        assert run_reconciliation(env.config, source_name=source).passed


# ---------------------------------------------------------------------------
# Step 3: parse functions
# ---------------------------------------------------------------------------


def all_source_values() -> list[str]:
    text = DEFAULT_SOURCE_FILE.read_bytes().decode(SOURCE_ENCODING)
    values = {value for row in csv.reader(io.StringIO(text)) for value in row}
    return sorted(values)


@pytest.mark.needs_real_file  # Phase 11 (G8): skipped only when the real CSV is absent
def test_parse_functions_are_inlinable_and_return_exactly_what_the_strict_versions_did(rollback_conn):
    conn = rollback_conn
    assert strict_flags(conn) == {"try_parse_int": False, "try_parse_decimal4": False, "try_parse_mdy_date": False}
    conn.execute(STRICT_REFERENCE)
    values = all_source_values()
    assert len(values) > 10_000  # every distinct value of the complete source file
    rows = conn.execute("""
        SELECT v,
               staging.try_parse_int(v) IS NOT DISTINCT FROM pg_temp.ref_parse_int(v),
               staging.try_parse_decimal4(v) IS NOT DISTINCT FROM pg_temp.ref_parse_decimal4(v),
               staging.try_parse_mdy_date(v) IS NOT DISTINCT FROM pg_temp.ref_parse_mdy_date(v),
               scale(staging.try_parse_decimal4(v)) IS NOT DISTINCT FROM scale(pg_temp.ref_parse_decimal4(v))
        FROM unnest(%s::text[]) AS t(v)""", ([*values, *EDGE_CASES],)).fetchall()
    assert len(rows) == len(values) + len(EDGE_CASES)
    assert [r for r in rows if not all(r[1:])] == []  # identical, including NULL and decimal scale
    assert conn.execute("SELECT staging.try_parse_int(NULL), staging.try_parse_decimal4(NULL), "
                        "staging.try_parse_mdy_date(NULL)").fetchone() == (None, None, None)
    plan = json.dumps(conn.execute("EXPLAIN (VERBOSE, FORMAT JSON) SELECT staging.try_parse_int(v), "
                                   "staging.try_parse_decimal4(v), staging.try_parse_mdy_date(v) "
                                   "FROM unnest(ARRAY['1']) AS t(v)").fetchone()[0])
    assert "try_parse" not in plan and "CASE WHEN" in plan  # inlined: the planner sees the expressions


def test_verify_schema_reports_a_strict_parse_function(rollback_conn):
    conn = rollback_conn
    assert verify_etl(conn) == []
    conn.execute("ALTER FUNCTION staging.try_parse_int(text) STRICT")
    assert verify_etl(conn) == ["function staging.try_parse_int: found IMMUTABLE STRICT, expected IMMUTABLE "
                                "(run init_db to update it)"]


def test_init_db_upgrades_an_existing_database_to_the_inlinable_definitions(initialised_test_db):
    config = initialised_test_db
    with get_connection(config, autocommit=True) as conn:
        try:
            for name in ("try_parse_int", "try_parse_decimal4", "try_parse_mdy_date"):
                conn.execute(f"ALTER FUNCTION staging.{name}(text) STRICT")  # a database from before Phase 9
            assert set(strict_flags(conn).values()) == {True}
            init_db.initialise_database(config, create_database=False)
            assert set(strict_flags(conn).values()) == {False}
            assert verify_etl(conn) == []
        finally:
            init_db.initialise_database(config, create_database=False)  # never leave the test database behind


@pytest.mark.needs_real_file  # Phase 11 (G8): skipped only when the real CSV is absent
def test_transformation_output_is_unchanged_for_the_complete_source_file(load_env):
    """The clean rows and rejections of the full file equal those of the STRICT definitions."""
    env = load_env
    result = run_extract(env.config, DEFAULT_SOURCE_FILE, force=True, max_reject_pct=Decimal(5),
                         on_batch_created=env.register)
    assert result.status == "SUCCESS"
    batch = result.batch_id
    with get_connection(env.config) as conn:
        conn.execute(STRICT_REFERENCE)
        differences = conn.execute("""
            SELECT count(*) FROM staging.v_stg_sales_raw_fields AS v
            WHERE v.batch_id = %s
              AND (v.row_id_int IS DISTINCT FROM pg_temp.ref_parse_int(v.row_id)
                   OR v.order_date_parsed IS DISTINCT FROM pg_temp.ref_parse_mdy_date(v.order_date)
                   OR v.ship_date_parsed IS DISTINCT FROM pg_temp.ref_parse_mdy_date(v.ship_date)
                   OR v.quantity_int IS DISTINCT FROM pg_temp.ref_parse_int(v.quantity)
                   OR v.sales_num IS DISTINCT FROM pg_temp.ref_parse_decimal4(v.sales)
                   OR v.discount_num IS DISTINCT FROM pg_temp.ref_parse_decimal4(v.discount)
                   OR v.profit_num IS DISTINCT FROM pg_temp.ref_parse_decimal4(v.profit))""", (batch,)).fetchone()[0]
        conn.rollback()
    assert differences == 0
    assert env.scalar("SELECT count(*) FROM staging.stg_sales_clean WHERE batch_id = %s", (batch,)) == 9994
    assert env.scalar("SELECT count(*) FROM audit.rejected_rows WHERE batch_id = %s", (batch,)) == 0


# ---------------------------------------------------------------------------
# Step 4A: JIT off for the reconciliation transaction only
# ---------------------------------------------------------------------------


def test_reconciliation_disables_jit_only_inside_its_read_only_transaction(load_env):
    env = load_env
    success_batch(env, valid_rows(2))
    env.load()
    seen = {}

    def inside(conn):
        seen["jit"] = conn.execute("SHOW jit").fetchone()[0]
        seen["read_only"] = conn.execute("SHOW transaction_read_only").fetchone()[0]

    setting = "SELECT setting, source FROM pg_settings WHERE name = 'jit'"
    before = env.rows(setting)
    report = run_reconciliation(env.config, source_name=env.source, after_checks=inside)
    assert seen == {"jit": "off", "read_only": "on"} and report.passed and report.wrote_nothing
    with get_connection(env.config, autocommit=True) as fresh:  # a new session sees the server setting unchanged
        assert fresh.execute(setting).fetchall() == before
    assert reconcile_warehouse.DISABLE_JIT == "SET LOCAL jit = off"  # transaction-scoped, never SET or ALTER SYSTEM
