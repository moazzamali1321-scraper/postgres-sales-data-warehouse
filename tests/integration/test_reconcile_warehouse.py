"""Phase 6 integration tests: full-history reconciliation (P6-03) and the unit-price view (P6-02).

Runs only against the *_test database through ``load_env`` (own source name,
guarded per-test cleanup). Faults are injected with test-only SQL on the test
database; every fact a test adds without a batch is removed by the test itself.
"""

from __future__ import annotations

import threading
from decimal import Decimal

import psycopg
import pytest

from src.database.connection import get_connection
from src.etl import batch_log, reconcile_warehouse
from src.etl.extract_stage import run_extract
from src.etl.load_warehouse import LoadHooks
from src.etl.reconcile_warehouse import run_reconciliation
from src.etl.source_spec import DEFAULT_SOURCE_FILE
from tests.csv_factory import make_row, valid_rows
from tests.integration.load_helpers import Worker, pause, success_batch

pytestmark = pytest.mark.integration

_FACT_COLUMNS = ("order_id, order_date_key, ship_date_key, customer_key, product_key, location_key, "
                 "ship_mode_key, quantity, sales_amount, discount_rate, profit_amount")

# Everything the command must never change (P6-03 items 6 and 7).
_STATE = """
SELECT 'fact_sales', count(*), md5(COALESCE(string_agg(t::text, '|' ORDER BY sales_key), ''))
          FROM warehouse.fact_sales t
UNION ALL SELECT 'dim_customer', count(*), md5(COALESCE(string_agg(t::text, '|' ORDER BY customer_key), ''))
          FROM warehouse.dim_customer t
UNION ALL SELECT 'dim_product', count(*), md5(COALESCE(string_agg(t::text, '|' ORDER BY product_key), ''))
          FROM warehouse.dim_product t
UNION ALL SELECT 'dim_location', count(*), md5(COALESCE(string_agg(t::text, '|' ORDER BY location_key), ''))
          FROM warehouse.dim_location t
UNION ALL SELECT 'dim_ship_mode', count(*), md5(COALESCE(string_agg(t::text, '|' ORDER BY ship_mode_key), ''))
          FROM warehouse.dim_ship_mode t
UNION ALL SELECT 'batch_log', count(*), md5(COALESCE(string_agg(t::text, '|' ORDER BY batch_id), ''))
          FROM audit.batch_log t
UNION ALL SELECT 'load_log', count(*), md5(COALESCE(string_agg(t::text, '|' ORDER BY load_id), ''))
          FROM audit.load_log t
UNION ALL SELECT 'load_check_results', count(*),
          md5(COALESCE(string_agg(t::text, '|' ORDER BY load_check_id), '')) FROM audit.load_check_results t
UNION ALL SELECT 'watermark', count(*), md5(COALESCE(string_agg(t::text, '|' ORDER BY source_name), ''))
          FROM audit.watermark t
UNION ALL SELECT 'stg_sales_clean', count(*), NULL FROM staging.stg_sales_clean
"""


def reconcile(env, **kwargs):
    return run_reconciliation(env.config, source_name=env.source, **kwargs)


def by_code(report) -> dict:
    return {r.code: r for r in report.results}


def failed(report) -> set[str]:
    return {r.code for r in report.results if r.failed}


def fact_batch(env, row_id: int):
    return env.scalar("SELECT batch_id FROM warehouse.fact_sales WHERE source_row_id = %s", (row_id,))


def copy_fact(env, from_row: int, new_row: int, batch_id) -> None:
    env.conn.execute(
        f"INSERT INTO warehouse.fact_sales (source_row_id, {_FACT_COLUMNS}, batch_id) "
        f"SELECT %s, {_FACT_COLUMNS}, %s FROM warehouse.fact_sales WHERE source_row_id = %s",
        (new_row, batch_id, from_row),
    )


# ---------------------------------------------------------------------------
# Full history: real file and baseline
# ---------------------------------------------------------------------------


@pytest.mark.needs_real_file  # Phase 11 (G8): skipped only when the real CSV is absent
def test_real_file_reconciles_with_baseline_totals(load_env):
    env = load_env
    extracted = run_extract(env.config, DEFAULT_SOURCE_FILE, force=True, max_reject_pct=Decimal(5),
                            on_batch_created=env.register)
    assert extracted.status == "SUCCESS" and env.load().status == "LOADED"
    report = reconcile(env, expect_baseline=True)
    assert report.passed and report.exit_code == 0 and report.wrote_nothing
    results = by_code(report)
    assert all(r.status == "PASS" for r in report.results) and len(report.results) == 14  # H01-H08, H10-H14, H09
    metrics = results["H09"].details["metrics"]
    assert all(m["match"] for m in metrics.values())
    totals = results["H08"].details
    assert (totals["facts"], totals["orders"], totals["quantity"]) == (9994, 5009, 37873)
    assert Decimal(str(totals["gross_sales"])) == Decimal("2863935.04")
    assert Decimal(str(totals["discount"])) == Decimal("566734.1797")
    assert Decimal(str(totals["cost"])) == Decimal("2010803.8386")
    assert Decimal(str(totals["average_order_value"])) == Decimal("458.61")
    identities = env.rows(
        "SELECT count(*) FILTER (WHERE gross_sales_amount - discount_amount <> sales_amount), "
        "count(*) FILTER (WHERE sales_amount - cost_amount <> profit_amount) FROM warehouse.fact_sales "
        "WHERE batch_id = %s", (extracted.batch_id,))
    assert identities == [(0, 0)]


def test_baseline_mismatch_is_reported_per_metric(load_env):
    env = load_env
    success_batch(env, valid_rows(3))
    env.load()
    assert reconcile(env).passed  # without the flag the small batch is consistent
    report = reconcile(env, expect_baseline=True)
    assert failed(report) == {"H09"} and report.exit_code == 3
    metrics = by_code(report)["H09"].details["metrics"]
    assert by_code(report)["H09"].affected_count == 9
    assert metrics["rows"] == {"expected": 9994, "actual": 3, "match": False}


def test_empty_scope_passes_and_nothing_is_missing(load_env):
    env = load_env
    success_batch(env, valid_rows(2))  # extracted but never loaded
    report = reconcile(env)
    assert report.passed and by_code(report)["H01"].details["eligible_row_ids"] == 0


# ---------------------------------------------------------------------------
# Multiple batches and UPSERT history
# ---------------------------------------------------------------------------


def test_multiple_batches_and_upsert_history_reconcile(load_env):
    env = load_env
    b1 = success_batch(env, valid_rows(3))                                       # rows 1-3
    b2 = success_batch(env, [make_row(2, sales="300.5"), make_row(3), make_row(4)])  # 2 changed, 3 same, 4 new
    b3 = success_batch(env, [make_row(1)])                                       # replay of row 1
    assert env.load().loaded_batch_ids == [b1, b2, b3]
    assert [fact_batch(env, r) for r in (1, 2, 3, 4)] == [b1, b2, b1, b2]       # lineage = last change
    report = reconcile(env)
    assert report.passed, [(r.code, r.details) for r in report.results if r.failed]
    assert by_code(report)["H01"].details == {"eligible_row_ids": 4, "loaded_batches": 3, "example_row_ids": []}

    b4 = success_batch(env, [make_row(2)])  # row 2 back to its first version
    env.load()
    assert fact_batch(env, 2) == b4 and reconcile(env).passed
    env.load(reprocess=True, batch_id=b4)
    assert reconcile(env).passed


def test_unloaded_and_failed_batches_are_not_expected(load_env):
    env = load_env
    success_batch(env, valid_rows(2))
    env.load()
    success_batch(env, valid_rows(2, start=10))  # SUCCESS extraction, not loaded yet
    assert env.extract([make_row(20, quantity="x")]).status == "FAILED"
    report = reconcile(env)
    assert report.passed and by_code(report)["H01"].details["eligible_row_ids"] == 2


# ---------------------------------------------------------------------------
# Detected faults
# ---------------------------------------------------------------------------


def test_missing_fact_is_detected(load_env):
    env = load_env
    success_batch(env, valid_rows(3))
    env.load()
    env.conn.execute("DELETE FROM warehouse.fact_sales WHERE source_row_id = 2")
    report = reconcile(env)
    assert failed(report) == {"H01"} and report.exit_code == 3
    assert by_code(report)["H01"].details["example_row_ids"] == [2]


def test_extra_fact_with_a_batch_is_detected(load_env):
    env = load_env
    b1 = success_batch(env, valid_rows(2))
    env.load()
    copy_fact(env, 1, 900601, b1)
    report = reconcile(env)
    assert failed(report) == {"H02", "H03"}
    assert by_code(report)["H02"].details["examples"] == [{"row_id": 900601, "batch_id": b1}]
    assert by_code(report)["H03"].details["row_not_in_batch"] == 1


def test_extra_fact_without_a_batch_is_detected(load_env):
    env = load_env
    success_batch(env, valid_rows(2))
    env.load()
    copy_fact(env, 1, 900602, None)
    try:
        report = reconcile(env)
        assert failed(report) == {"H02", "H03"}
        assert by_code(report)["H03"].details["no_batch"] == 1
    finally:
        env.conn.execute("DELETE FROM warehouse.fact_sales WHERE source_row_id = 900602 AND batch_id IS NULL")


def test_modified_measures_and_keys_are_detected(load_env):
    env = load_env
    success_batch(env, valid_rows(3))
    env.load()
    other_customer = env.scalar("INSERT INTO warehouse.dim_customer (customer_id, customer_name, segment) "
                                "VALUES ('ZZ-60006', 'Other', 'Consumer') RETURNING customer_key")
    env.conn.execute("UPDATE warehouse.fact_sales SET sales_amount = sales_amount + 1 WHERE source_row_id = 1")
    env.conn.execute("UPDATE warehouse.fact_sales SET customer_key = %s WHERE source_row_id = 3", (other_customer,))
    report = reconcile(env)
    # generated measures follow the change, so H07 still holds; the hand-inserted customer has no provenance (H13)
    assert failed(report) == {"H04", "H13"}
    details = by_code(report)["H04"].details
    assert details["columns"]["sales_amount"] == 1 and details["columns"]["customer"] == 1
    assert [e["row_id"] for e in details["examples"]] == [1, 3]


def test_incorrect_lineage_is_detected(load_env):
    env = load_env
    b1 = success_batch(env, valid_rows(2))
    env.load()
    pending = success_batch(env, valid_rows(2))  # SUCCESS but not loaded
    env.conn.execute("UPDATE warehouse.fact_sales SET batch_id = %s WHERE source_row_id = 1", (pending,))
    report = reconcile(env)
    assert failed(report) == {"H03"}
    assert by_code(report)["H03"].details["examples"] == [
        {"row_id": 1, "batch_id": pending, "reason": "batch_not_loaded"}]
    env.conn.execute("UPDATE warehouse.fact_sales SET batch_id = %s WHERE source_row_id = 1", (b1,))
    assert reconcile(env).passed


def test_stale_fact_after_a_later_change_is_detected(load_env):
    env = load_env
    b1 = success_batch(env, valid_rows(2))
    b2 = success_batch(env, [make_row(2, sales="300.5")])
    env.load()
    # Put row 2 back to its batch-1 version and lineage: consistent with b1, but b2 changed it later.
    env.conn.execute("UPDATE warehouse.fact_sales AS f SET sales_amount = c.sales, batch_id = c.batch_id "
                     "FROM staging.stg_sales_clean AS c WHERE c.batch_id = %s AND c.source_row_id = 2 "
                     "AND f.source_row_id = 2", (b1,))
    report = reconcile(env)
    assert failed(report) == {"H05"}
    assert by_code(report)["H05"].details["examples"] == [{"row_id": 2, "fact_batch_id": b1, "later_batch_id": b2}]


def test_unknown_member_reference_is_detected(load_env):
    env = load_env
    success_batch(env, valid_rows(2))
    env.load()
    env.conn.execute("UPDATE warehouse.fact_sales SET product_key = -1 WHERE source_row_id = 2")
    report = reconcile(env)
    assert failed(report) == {"H04", "H06"}
    assert by_code(report)["H06"].details["product"] == 1


def test_dimension_and_date_references_are_enforced_by_foreign_keys(load_env):
    """A dangling key cannot exist (H06 is defence in depth): the warehouse FKs reject it."""
    env = load_env
    success_batch(env, valid_rows(1))
    env.load()
    for column, value in (("customer_key", 2_000_000_000), ("ship_date_key", 20300101)):
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            env.conn.execute(f"UPDATE warehouse.fact_sales SET {column} = %s WHERE source_row_id = 1", (value,))
    assert reconcile(env).passed


# ---------------------------------------------------------------------------
# Read-only behaviour and no interference with Phase 5
# ---------------------------------------------------------------------------


def test_reconciliation_changes_nothing(load_env):
    env = load_env
    success_batch(env, valid_rows(3))
    env.load()
    env.conn.execute("UPDATE warehouse.fact_sales SET sales_amount = sales_amount + 1 WHERE source_row_id = 1")
    before = env.rows(_STATE)
    for expect_baseline in (False, True):
        report = reconcile(env, expect_baseline=expect_baseline)
        assert report.wrote_nothing and not report.passed
    assert env.rows(_STATE) == before


def test_transaction_is_read_only_repeatable_read_and_lock_free(load_env):
    env = load_env
    success_batch(env, valid_rows(2))
    env.load()
    seen: dict = {}

    def inspect(conn):
        seen["isolation"] = conn.execute("SHOW transaction_isolation").fetchone()[0]
        seen["read_only"] = conn.execute("SHOW transaction_read_only").fetchone()[0]
        seen["advisory"] = env.scalar("SELECT count(*) FROM pg_locks WHERE pid = %s AND locktype = 'advisory'",
                                      (conn.info.backend_pid,))
        seen["row_locks"] = env.scalar(
            "SELECT count(*) FROM pg_locks WHERE pid = %s AND mode NOT IN ('AccessShareLock', 'ExclusiveLock')",
            (conn.info.backend_pid,))
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            conn.execute("UPDATE audit.watermark SET updated_at = now()")

    with pytest.raises(psycopg.errors.InFailedSqlTransaction):
        reconcile(env, after_checks=inspect)  # the rejected write aborts the transaction; nothing is written
    assert seen == {"isolation": "repeatable read", "read_only": "on", "advisory": 0, "row_locks": 0}


def test_runs_while_a_load_holds_its_locks(load_env):
    env = load_env
    success_batch(env, valid_rows(2))
    reached, release = threading.Event(), threading.Event()
    loader = Worker(lambda: env.load(hooks=LoadHooks(after_locks=pause(reached, release))), "loader-A").start()
    try:
        assert reached.wait(30)  # loader lock, shared extraction lock and watermark row lock are held
        report = reconcile(env)  # must neither wait nor fail
        assert report.passed and by_code(report)["H01"].details["eligible_row_ids"] == 0
    finally:
        release.set()
    assert loader.join().status == "LOADED"
    assert reconcile(env).passed


def test_runs_while_an_extraction_holds_its_lock(load_env):
    env = load_env
    success_batch(env, valid_rows(2))
    env.load()
    with get_connection(env.config, autocommit=True) as holder:
        holder.execute("SELECT pg_advisory_lock(hashtext(%s))", (batch_log.lock_key(env.source),))
        assert reconcile(env).passed
        assert env.load().status == "LOCKED"  # the extraction lock is still effective for loaders


# ---------------------------------------------------------------------------
# CLI and unit-price view
# ---------------------------------------------------------------------------


def test_cli_exit_codes_on_the_test_database(load_env, monkeypatch, tmp_path):
    env = load_env
    success_batch(env, valid_rows(2))
    env.load()
    monkeypatch.setattr(reconcile_warehouse, "SOURCE_NAME", env.source)
    args = ["--test", "--log-file", str(tmp_path / "reconcile.log")]
    assert reconcile_warehouse.main(args) == 0
    assert reconcile_warehouse.main([*args, "--expect-baseline"]) == 3
    env.conn.execute("UPDATE warehouse.fact_sales SET quantity = quantity + 1 WHERE source_row_id = 1")
    assert reconcile_warehouse.main(args) == 3
    log = (tmp_path / "reconcile.log").read_text(encoding="utf-8")
    assert "H04 FAIL" in log and "Reconciliation FAILED" in log


def test_unit_price_view(load_env):
    env = load_env
    success_batch(env, [make_row(1, sales="80", quantity="2", discount="0.2", profit="10"),
                        make_row(2, sales="10", quantity="3", discount="0.3", profit="1")])
    env.load()
    rows = dict((r[0], r[1:]) for r in env.rows(
        "SELECT source_row_id, quantity, gross_sales_amount, sales_amount, unit_price_gross, unit_price_net "
        "FROM warehouse.v_fact_sales_measures WHERE source_row_id IN (1, 2)"))
    assert rows[1] == (2, Decimal("100.0000"), Decimal("80.0000"), Decimal("50"), Decimal("40"))
    quantity, gross, net, unit_gross, unit_net = rows[2]
    assert (quantity, gross, net) == (3, Decimal("14.2857"), Decimal("10.0000"))
    assert (unit_gross, unit_net) == (Decimal("4.7619"), Decimal("3.3333333333333333"))  # PostgreSQL numeric division
    assert env.scalar("SELECT count(*) FROM warehouse.v_fact_sales_measures") == env.scalar(
        "SELECT count(*) FROM warehouse.fact_sales")
