"""Phase 8 integration tests: the reconciliation data-quality checks H10-H13.

Step 2 (P8-01): H10 staging evidence integrity. Step 3 (P8-02): H11 watermark
consistency (invariants W1-W8, every supported reprocess path, and injected
watermark and load-history corruption). Step 4 (P8-03): H12 dimension
attributes (loader winner rules, sequential and forced-concurrent sources,
pre-P7 load windows, hand edits). Step 5 (P8-04): H13 dimension provenance.
Step 6 (P8-06): H14 unexpected warehouse changes against a trusted baseline;
quality runs and baselines are written here by a test helper the way the
later --record and acceptance steps will (the cleanup removes them). Runs only against the *_test
database through ``load_env`` (own source name, guarded per-test cleanup).
Every injection is committed so that the reconciliation's own read-only
connection sees it; the cleanup then removes the whole test batch.

Each injection asserts the exact set of failing checks: H10 alone, plus the
fact checks (H01-H05) only where the facts no longer match the evidence.
Impossible injections are not faked: removing a raw row or leaving a gap in
the raw record numbers is prevented by the clean/rejected foreign keys, so the
'record_numbers' rule is defence in depth.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import threading
import time
from decimal import Decimal

import psycopg
import pytest
from psycopg.types.json import Jsonb

from src.etl import extract_stage, warehouse_loader
from src.etl.extract_stage import run_extract
from src.etl.load_warehouse import LoadHooks
from src.etl.reconcile_warehouse import run_reconciliation
from tests.csv_factory import make_row, valid_rows, write_csv
from tests.integration.load_helpers import Worker, dated, load_rows, manual_batch, pause, success_batch, watermark

pytestmark = pytest.mark.integration


def reconcile(env, **kwargs):
    return run_reconciliation(env.config, source_name=env.source, **kwargs)


def by_code(report) -> dict:
    return {r.code: r for r in report.results}


def failed(report) -> set[str]:
    return {r.code for r in report.results if r.failed}


def h10(report):
    return by_code(report)["H10"]


def loaded_batch_with_a_rejection(env) -> int:
    """25 valid rows (Row IDs 1-25) and one rejected record (Row ID 26, quantity 0, R06); loaded."""
    extracted = env.extract([*valid_rows(25), make_row(26, quantity="0")])
    assert (extracted.status, extracted.rows_rejected) == ("SUCCESS", 1)
    assert env.load().loaded_batch_ids == [extracted.batch_id]
    return extracted.batch_id


def record_no(env, batch_id: int, row_id: int) -> int:
    return env.scalar("SELECT source_record_no FROM staging.stg_sales_clean WHERE batch_id = %s "
                      "AND source_row_id = %s", (batch_id, row_id))


def rejected_record_no(env, batch_id: int) -> int:
    return env.scalar("SELECT DISTINCT source_record_no FROM audit.rejected_rows WHERE batch_id = %s", (batch_id,))


# ---------------------------------------------------------------------------
# passing cases
# ---------------------------------------------------------------------------


def test_h10_passes_for_intact_evidence_of_several_batches(load_env):
    env = load_env
    first = loaded_batch_with_a_rejection(env)
    # a later batch with a duplicate Row ID (R12 rejects the earlier occurrence), then reprocessed
    second = env.extract([make_row(30, sales="10"), *valid_rows(25, start=31), make_row(30, sales="20")])
    assert second.status == "SUCCESS" and second.rows_rejected == 1
    env.load()
    env.load(batch_id=second.batch_id, reprocess=True)
    # batches that were never loaded are out of scope: a SUCCESS batch waiting to load, a FAILED extraction
    success_batch(env, valid_rows(3, start=100))
    assert env.extract([make_row(i, quantity="0") for i in range(200, 203)]).status == "FAILED"

    report = reconcile(env)
    assert report.passed and failed(report) == set()
    details = h10(report).details
    assert (details["loaded_batches"], details["clean_rows_checked"]) == (2, 25 + 26)
    assert details["records_differing"] == details["batches_with_count_failures"] == 0
    assert [r.code for r in report.results][8] == "H10"  # runs after H01-H08
    assert first < second.batch_id


def test_h10_passes_for_a_successful_batch_with_zero_clean_rows(load_env, tmp_path):
    env = load_env
    path = write_csv(tmp_path / "all_rejected.csv", [make_row(1, quantity="0"), make_row(2, quantity="0")])
    extracted = run_extract(env.config, path, max_reject_pct=Decimal(100), on_batch_created=env.register)
    assert (extracted.status, extracted.rows_valid, extracted.rows_rejected) == ("SUCCESS", 0, 2)
    assert env.load().loaded_batch_ids == [extracted.batch_id]

    report = reconcile(env)
    assert report.passed
    details = h10(report).details
    assert (details["loaded_batches"], details["clean_rows_checked"], details["records_differing"]) == (1, 0, 0)


def test_h10_ignores_tampering_with_batches_that_were_never_loaded(load_env):
    env = load_env
    loaded_batch_with_a_rejection(env)
    waiting = success_batch(env, valid_rows(3, start=100))
    env.conn.execute("UPDATE audit.batch_log SET rows_valid = 99 WHERE batch_id = %s", (waiting,))
    env.conn.execute("DELETE FROM staging.stg_sales_clean WHERE batch_id = %s AND source_row_id = 100", (waiting,))
    assert reconcile(env).passed


# ---------------------------------------------------------------------------
# failure injection: Part A (counts)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("statement", "failure"), [
    ("UPDATE audit.batch_log SET rows_valid = rows_valid + 1 WHERE batch_id = %s", "clean_rows"),
    ("UPDATE audit.batch_log SET rows_rejected = 0 WHERE batch_id = %s", "rejected_records"),
    ("UPDATE audit.batch_log SET rows_read = rows_read + 5 WHERE batch_id = %s", "rows_read"),
    ("UPDATE audit.batch_log SET rows_staged = rows_staged + 1, rows_read = rows_read + 1 WHERE batch_id = %s",
     "raw_rows"),
    ("UPDATE audit.batch_log SET status = 'FAILED', error_message = 'edited' WHERE batch_id = %s", "status"),
])
def test_h10_detects_changed_batch_counts_and_status(load_env, statement, failure):
    env = load_env
    batch = loaded_batch_with_a_rejection(env)
    env.conn.execute(statement, (batch,))
    report = reconcile(env)
    assert failed(report) == {"H10"} and report.exit_code == 3
    details = h10(report).details
    assert details["batches_with_count_failures"] == 1 and details["records_differing"] == 0
    [entry] = details["count_failures"]
    assert entry["batch_id"] == batch and failure in entry["failures"]


# ---------------------------------------------------------------------------
# failure injection: Part B (row-level rebuild)
# ---------------------------------------------------------------------------


def test_h10_detects_a_removed_clean_row(load_env):
    env = load_env
    batch = loaded_batch_with_a_rejection(env)
    env.conn.execute("DELETE FROM staging.stg_sales_clean WHERE batch_id = %s AND source_row_id = 2", (batch,))
    report = reconcile(env)
    # the fact for Row ID 2 has lost its evidence, so H02 (extra fact) and H03 (lineage) also fail
    assert failed(report) == {"H10", "H02", "H03"}
    details = h10(report).details
    assert details["rows_rebuilt_not_stored"] == 1 and details["rows_stored_not_rebuilt"] == 0
    # the recorded counts still add up (no outcome_partition failure); the stored rows do not match them
    assert details["count_failures"][0]["failures"] == ["clean_rows"]
    assert details["examples"] == [{"batch_id": batch, "source_record_no": record_no_after_removal(env, batch),
                                    "source_row_id": 2, "side": "rebuilt_not_stored"}]


def record_no_after_removal(env, batch: int) -> int:
    # Row ID n is record n in valid_rows(25): the factory writes the rows in order
    return env.scalar("SELECT source_record_no FROM staging.stg_sales_raw WHERE batch_id = %s "
                      "AND raw_record ->> 0 = '2'", (batch,))


@pytest.mark.parametrize(("column", "value", "expected"), [
    ("sales", 999.99, {"H10", "H04"}),            # a fact measure no longer matches its evidence
    ("customer_name", "Edited Name", {"H10"}),    # an attribute the fact does not store
    ("order_date", "2016-01-02", {"H10", "H04"}),
    ("postal_code", "99999", {"H10", "H04", "H12"}),  # Step 4: the batch now "delivers" a location never loaded
])
def test_h10_detects_a_changed_clean_value(load_env, column, value, expected):
    env = load_env
    batch = loaded_batch_with_a_rejection(env)
    env.conn.execute(f"UPDATE staging.stg_sales_clean SET {column} = %s WHERE batch_id = %s AND source_row_id = 3",
                     (value, batch))
    report = reconcile(env)
    assert failed(report) == expected
    details = h10(report).details
    assert (details["records_differing"], details["batches_with_count_failures"]) == (1, 0)
    assert details["rows_rebuilt_not_stored"] == details["rows_stored_not_rebuilt"] == 1
    assert {e["source_row_id"] for e in details["examples"]} == {3}


def test_h10_detects_a_changed_raw_value(load_env):
    env = load_env
    batch = loaded_batch_with_a_rejection(env)
    env.conn.execute(
        "UPDATE staging.stg_sales_raw SET raw_record = jsonb_set(raw_record, '{17}', '\"777.77\"') "
        "WHERE batch_id = %s AND source_record_no = %s", (batch, record_no(env, batch, 4)))
    report = reconcile(env)
    assert failed(report) == {"H10"}  # the facts still equal the (unchanged) clean rows
    assert h10(report).details["records_differing"] == 1


def test_h10_detects_a_removed_rejection_entry(load_env):
    env = load_env
    batch = loaded_batch_with_a_rejection(env)
    rejected = rejected_record_no(env, batch)
    env.conn.execute("DELETE FROM audit.rejected_rows WHERE batch_id = %s", (batch,))
    report = reconcile(env)
    assert failed(report) == {"H10"}
    details = h10(report).details
    assert details["count_failures"][0]["failures"] == ["rejected_records"]
    # the record now rebuilds as valid but is not in clean staging
    assert details["examples"] == [{"batch_id": batch, "source_record_no": rejected, "source_row_id": 26,
                                    "side": "rebuilt_not_stored"}]


def test_h10_detects_a_clean_row_added_for_a_rejected_record(load_env):
    env = load_env
    batch = loaded_batch_with_a_rejection(env)
    rejected = rejected_record_no(env, batch)
    env.conn.execute(
        "INSERT INTO staging.stg_sales_clean (batch_id, source_record_no, source_row_id, order_id, order_date, "
        "ship_date, ship_mode, customer_id, customer_name, segment, country, city, state, postal_code, region, "
        "product_id, category, sub_category, product_name, sales, quantity, discount, profit) "
        "SELECT batch_id, %s, 900001, order_id, order_date, ship_date, ship_mode, customer_id, customer_name, "
        "segment, country, city, state, postal_code, region, product_id, category, sub_category, product_name, "
        "sales, quantity, discount, profit FROM staging.stg_sales_clean WHERE batch_id = %s AND source_row_id = 1",
        (rejected, batch))
    report = reconcile(env)
    # the added Row ID 900001 is now eligible but has no fact, so H01 also fails
    assert failed(report) == {"H10", "H01"}
    details = h10(report).details
    assert details["count_failures"][0]["failures"] == ["clean_rows", "valid_and_rejected"]
    assert {e["side"] for e in details["examples"]} == {"stored_not_rebuilt"}


def test_h10_reports_only_the_batch_whose_evidence_changed(load_env):
    env = load_env
    first = loaded_batch_with_a_rejection(env)
    second = success_batch(env, valid_rows(5, start=40))
    env.load()
    env.conn.execute("UPDATE staging.stg_sales_clean SET customer_name = 'Edited' WHERE batch_id = %s "
                     "AND source_row_id = 41", (second,))
    report = reconcile(env)
    assert failed(report) == {"H10"}
    assert {e["batch_id"] for e in h10(report).details["examples"]} == {second} and first != second



# ---------------------------------------------------------------------------
# Step 3 (P8-02): H11 watermark consistency
# ---------------------------------------------------------------------------


def h11(report):
    return by_code(report)["H11"]


def invariants(report) -> list[str]:
    return h11(report).details["failed_invariants"]


def boom(*args, **kwargs):
    raise RuntimeError("injected failure")


def failing_load(env, monkeypatch, **kwargs):
    """One load attempt that fails inside the work transaction (rolled back, recorded FAILED)."""
    with monkeypatch.context() as patch:  # undoes only this patch, not load_env's source name
        patch.setattr(warehouse_loader, "classify_fact_rows", boom)
        result = env.load(**kwargs)
    assert result.status == "FAILED", result.message


def load_ids(env, *, status: str = "SUCCESS", reprocess: bool | None = None) -> list[int]:
    return [r[0] for r in load_rows(env) if r[2] == status and (reprocess is None or r[3] == reprocess)]


def manual_load(env, batch_id: int, *, reprocess: bool) -> int:
    """Test-only SUCCESS load row that the loader would never write (forged history)."""
    return env.scalar("INSERT INTO audit.load_log (batch_id, source_name, status, reprocess, finished_at) "
                      "VALUES (%s, %s, 'SUCCESS', %s, now()) RETURNING load_id", (batch_id, env.source, reprocess))


def set_watermark(env, assignments: str, params=()) -> None:
    env.conn.execute(f"UPDATE audit.watermark SET {assignments} WHERE source_name = %s", (*params, env.source))


def two_loaded_batches(env) -> tuple[int, int]:
    """Two batches loaded by one run (one normal load row each); last order date 2016-06-03."""
    first = success_batch(env, [dated(1, "1/3/2016", "1/6/2016"), dated(2, "2/3/2016", "2/6/2016")])
    second = success_batch(env, [dated(3, "6/3/2016", "6/6/2016")])
    assert env.load().loaded_batch_ids == [first, second]
    return first, second


def assert_h11_passes(env, *, successful: int, normal: int) -> dict:
    report = reconcile(env)
    assert report.passed and failed(report) == set(), [(r.code, r.details) for r in report.results if r.failed]
    details = h11(report).details
    assert (details["successful_loads"], details["normal_loads"]) == (successful, normal)
    assert details["reprocess_loads"] == successful - normal
    assert details["failed_invariants"] == [] and h11(report).affected_count == 0
    if details["watermark_row"]:  # what H11 read is what the loader wrote
        stored = watermark(env)
        assert details["stored"]["last_loaded_batch_id"] == stored[0]
        assert details["stored"]["last_load_id"] == stored[1]
    return details


# --- passing cases: every supported load and reprocess path ---------------


def test_h11_passes_with_no_load_and_with_the_all_null_row(load_env):
    env = load_env
    success_batch(env, valid_rows(2))  # extracted, never loaded
    details = assert_h11_passes(env, successful=0, normal=0)
    assert details["watermark_row"] is False and details["stored"] is None
    assert [r.code for r in reconcile(env).results][9] == "H11"  # runs after H10

    env.conn.execute("INSERT INTO audit.watermark (source_name) VALUES (%s)", (env.source,))  # as ensure_watermark
    details = assert_h11_passes(env, successful=0, normal=0)
    assert details["watermark_row"] is True
    assert details["expected"] == {"last_loaded_batch_id": None, "last_load_id": None, "last_order_date": None}


def test_h11_passes_for_normal_loads_with_a_failed_attempt_and_its_retry(load_env, monkeypatch):
    env = load_env
    _, second = two_loaded_batches(env)
    third = success_batch(env, [dated(4, "9/3/2016", "9/6/2016")])
    failing_load(env, monkeypatch)  # FAILED attempt of the third batch: watermark untouched
    assert watermark(env)[0] == second
    assert_h11_passes(env, successful=2, normal=2)
    assert env.load().loaded_batch_ids == [third]  # the retry succeeds
    details = assert_h11_passes(env, successful=3, normal=3)
    assert details["expected"] == {"last_loaded_batch_id": third, "last_load_id": load_ids(env)[-1],
                                   "last_order_date": "2016-09-03"}


def test_h11_passes_for_reprocess_repeated_reprocess_and_a_refused_older_reprocess(load_env):
    env = load_env
    first, second = two_loaded_batches(env)
    env.load(batch_id=second, reprocess=True)
    env.load(batch_id=second, reprocess=True)  # repeated reprocess of the same batch
    refused = env.load(batch_id=first, reprocess=True)  # older batch: refused before any load row
    assert (refused.status, refused.exit_code) == ("REFUSED", 3)
    assert len(load_rows(env)) == 4
    details = assert_h11_passes(env, successful=4, normal=2)
    reprocess_a, reprocess_b = load_ids(env, reprocess=True)
    assert details["expected"]["last_load_id"] == reprocess_b and reprocess_a < reprocess_b
    assert details["expected"]["last_loaded_batch_id"] == second  # a reprocess keeps the batch


def test_h11_passes_for_reprocess_after_a_failed_next_load_and_for_a_failed_reprocess(load_env, monkeypatch):
    env = load_env
    _, second = two_loaded_batches(env)
    success_batch(env, [dated(4, "9/3/2016", "9/6/2016")])
    failing_load(env, monkeypatch)  # the next batch fails
    assert env.load(batch_id=second, reprocess=True).status == "LOADED"  # reprocess N after failed N+1
    assert_h11_passes(env, successful=3, normal=2)
    failing_load(env, monkeypatch, batch_id=second, reprocess=True)  # a failed reprocess changes nothing
    details = assert_h11_passes(env, successful=3, normal=2)
    assert details["expected"]["last_load_id"] == load_ids(env, reprocess=True)[-1]
    assert len(load_ids(env, status="FAILED")) == 2


def test_h11_passes_for_late_order_dates_and_a_zero_clean_batch(load_env, tmp_path):
    env = load_env
    _, second = two_loaded_batches(env)
    older = success_batch(env, [dated(5, "1/10/2015", "1/12/2015")])  # later batch, older order dates
    assert env.load().loaded_batch_ids == [older]
    path = write_csv(tmp_path / "all_rejected.csv", [make_row(6, quantity="0")])
    empty = run_extract(env.config, path, max_reject_pct=Decimal(100), on_batch_created=env.register)
    assert (empty.status, empty.rows_valid) == ("SUCCESS", 0)
    assert env.load().loaded_batch_ids == [empty.batch_id]
    details = assert_h11_passes(env, successful=4, normal=4)
    assert details["expected"]["last_order_date"] == "2016-06-03"  # never moves backwards
    assert details["expected"]["last_loaded_batch_id"] == empty.batch_id
    assert second < older < empty.batch_id


def test_h11_passes_when_the_only_loaded_batch_has_zero_clean_rows(load_env, tmp_path):
    env = load_env
    path = write_csv(tmp_path / "all_rejected.csv", [make_row(1, quantity="0")])
    empty = run_extract(env.config, path, max_reject_pct=Decimal(100), on_batch_created=env.register)
    assert env.load().loaded_batch_ids == [empty.batch_id]
    details = assert_h11_passes(env, successful=1, normal=1)
    assert details["expected"]["last_order_date"] is None and details["stored"]["last_order_date"] is None


def test_h11_checks_only_its_own_source(load_env, monkeypatch):
    env = load_env
    two_loaded_batches(env)
    other = dataclasses.replace(env, source=f"{env.source}x")  # same test prefix and cleanup registry
    with monkeypatch.context() as patch:
        patch.setattr(extract_stage, "SOURCE_NAME", other.source)
        other_batch = success_batch(other, valid_rows(2, start=500))
    assert other.load().loaded_batch_ids == [other_batch]
    set_watermark(other, "last_order_date = DATE '2000-01-01'")
    assert_h11_passes(env, successful=2, normal=2)
    report = reconcile(other)
    assert failed(report) == {"H11"} and invariants(report) == ["W5"]


# --- failure injection: each corruption names its invariants exactly ------


def test_h11_detects_a_missing_watermark_row(load_env):
    env = load_env
    two_loaded_batches(env)
    env.conn.execute("DELETE FROM audit.watermark WHERE source_name = %s", (env.source,))
    report = reconcile(env)
    assert failed(report) == {"H11"} and invariants(report) == ["W1"]
    assert h11(report).affected_count == 1 and h11(report).details["stored"] is None


def test_h11_detects_a_watermark_without_any_successful_load(load_env, monkeypatch):
    env = load_env
    pending = success_batch(env, valid_rows(2))
    failing_load(env, monkeypatch)  # creates the all-NULL row, then fails
    [failed_load] = load_ids(env, status="FAILED")
    set_watermark(env, "last_order_date = DATE '2016-01-01'")
    report = reconcile(env)
    assert failed(report) == {"H11"} and invariants(report) == ["W2"]
    set_watermark(env, "last_order_date = NULL, last_loaded_batch_id = %s, last_load_id = %s", (pending, failed_load))
    report = reconcile(env)
    assert failed(report) == {"H11"} and invariants(report) == ["W2"]  # W8 holds: the two pointers agree


def test_h11_detects_an_edited_last_order_date(load_env):
    env = load_env
    two_loaded_batches(env)
    set_watermark(env, "last_order_date = last_order_date + 1")
    report = reconcile(env)
    assert failed(report) == {"H11"} and invariants(report) == ["W5"]
    details = h11(report).details
    assert (details["expected"]["last_order_date"], details["stored"]["last_order_date"]) == \
        ("2016-06-03", "2016-06-04")


def test_h11_detects_a_watermark_batch_moved_backwards(load_env):
    env = load_env
    first, second = two_loaded_batches(env)
    set_watermark(env, "last_loaded_batch_id = %s", (first,))
    report = reconcile(env)
    assert failed(report) == {"H11"} and invariants(report) == ["W3", "W8"]
    stored = h11(report).details["stored"]
    assert (stored["last_loaded_batch_id"], stored["batch_of_last_load"]) == (first, second)


def test_h11_detects_a_pointer_to_an_earlier_load_of_the_same_batch(load_env):
    env = load_env
    _, second = two_loaded_batches(env)
    env.load(batch_id=second, reprocess=True)
    normal_of_second = load_ids(env, reprocess=False)[-1]
    set_watermark(env, "last_load_id = %s", (normal_of_second,))  # reprocess load -> normal load, same batch
    report = reconcile(env)
    assert failed(report) == {"H11"} and invariants(report) == ["W4"]


def test_h11_detects_normal_loads_out_of_batch_order(load_env):
    env = load_env
    first = success_batch(env, [dated(1, "1/3/2016", "1/6/2016")])
    between = manual_batch(env, "FAILED")  # a batch id between two loaded batches, no staging rows
    second = success_batch(env, [dated(3, "6/3/2016", "6/6/2016")])
    assert env.load().loaded_batch_ids == [first, second]
    forged = manual_load(env, between, reprocess=False)
    report = reconcile(env)
    assert invariants(report) == ["W3", "W4", "W6"]
    assert h11(report).details["order_breaks"] == [
        {"load_id": forged, "batch_id": between, "previous_batch_id": second}]
    # the forged load also brings a FAILED extraction into scope, which H10 reports
    assert failed(report) == {"H10", "H11"}
    assert "status" in h10(report).details["count_failures"][0]["failures"]


def test_h11_detects_a_reprocess_of_an_older_batch(load_env):
    env = load_env
    first, second = two_loaded_batches(env)
    forged = manual_load(env, first, reprocess=True)  # load_log.decide refuses this
    report = reconcile(env)
    assert failed(report) == {"H11"} and invariants(report) == ["W4", "W7"]
    assert h11(report).details["wrong_reprocess"] == [
        {"load_id": forged, "batch_id": first, "expected_batch_id": second}]

    # a later genuine reprocess moves the pointer on; the forged history alone still fails
    assert env.load(batch_id=second, reprocess=True).status == "LOADED"
    report = reconcile(env)
    assert failed(report) == {"H11"} and invariants(report) == ["W7"]


def test_h11_detects_a_reprocess_before_any_normal_load_of_its_batch(load_env):
    env = load_env
    first = success_batch(env, [dated(1, "1/3/2016", "1/6/2016")])
    forged = manual_load(env, first, reprocess=True)  # a reprocess of a batch never loaded normally
    second = success_batch(env, [dated(2, "2/3/2016", "2/6/2016")])
    assert env.load().loaded_batch_ids == [second]  # the loader treats the forged batch as loaded
    report = reconcile(env)
    assert invariants(report) == ["W7"]
    # the forged load also puts the unloaded batch in scope, so H01 reports its Row ID missing from the facts
    assert failed(report) == {"H01", "H11"} and by_code(report)["H01"].details["example_row_ids"] == [1]
    assert h11(report).details["wrong_reprocess"] == [
        {"load_id": forged, "batch_id": first, "expected_batch_id": None}]


def test_h11_detects_a_pointer_to_a_load_of_another_batch(load_env):
    env = load_env
    _, second = two_loaded_batches(env)
    normal_of_first = load_ids(env, reprocess=False)[0]
    set_watermark(env, "last_load_id = %s", (normal_of_first,))
    report = reconcile(env)
    assert failed(report) == {"H11"} and invariants(report) == ["W4", "W8"]
    assert h11(report).details["stored"]["batch_of_last_load"] != second


def test_h11_w8_with_w3_and_w4_holding_comes_with_w7(load_env):
    env = load_env
    first, second = two_loaded_batches(env)
    forged = manual_load(env, first, reprocess=True)
    set_watermark(env, "last_load_id = %s", (forged,))  # the latest SUCCESS load, but of another batch
    report = reconcile(env)
    assert failed(report) == {"H11"} and invariants(report) == ["W7", "W8"]
    stored = h11(report).details["stored"]
    assert (stored["last_loaded_batch_id"], stored["batch_of_last_load"]) == (second, first)


# ---------------------------------------------------------------------------
# Step 4 (P8-03): H12 dimension attributes
# ---------------------------------------------------------------------------

CUSTOMER = '["CG-12520"]'  # the member every csv_factory row uses unless overridden
MARGIN_SECONDS = 2


def h12(report):
    return by_code(report)["H12"]


def customer(env) -> tuple[str, str]:
    return tuple(env.rows("SELECT customer_name, segment FROM warehouse.dim_customer "
                          "WHERE customer_id = 'CG-12520'")[0])


def other_source(env, monkeypatch, rows) -> tuple:
    """A second test source (same t5_ prefix and cleanup registry) with one extracted batch."""
    other = dataclasses.replace(env, source=f"{env.source}y")
    with monkeypatch.context() as patch:
        patch.setattr(extract_stage, "SOURCE_NAME", other.source)
        batch = success_batch(other, rows)
    return other, batch


def named(row_id: int, name: str, order: str = "11/8/2016", ship: str = "11/11/2016", **overrides) -> list[str]:
    return dated(row_id, order, ship, customer_name=name, **overrides)


def assert_h12_passes(env, *, members: int) -> dict:
    report = reconcile(env)
    assert report.passed and failed(report) == set(), [(r.code, r.details) for r in report.results if r.failed]
    details = h12(report).details
    assert details["members_checked"] == members and details["members_differing"] == 0
    assert details["margin_seconds"] == MARGIN_SECONDS and details["examples"] == []
    return details


def h12_failure(env) -> dict:
    report = reconcile(env)
    assert failed(report) == {"H12"}, [(r.code, r.details) for r in report.results if r.failed]
    return h12(report).details


# --- the loader's Type 1 rules, single source -------------------------------


def test_h12_follows_the_loaders_in_batch_winner_and_load_order(load_env):
    env = load_env
    first = success_batch(env, [
        named(1, "Claire Early", "11/8/2016", "11/11/2016"),
        named(2, "Claire Latest", "12/1/2016", "12/3/2016", segment="Corporate"),  # latest order date wins
        # same latest date for the product and the location: the last record wins the tie
        named(3, "Alex Avila", "12/1/2016", "12/3/2016", customer_id="AA-10315", sub_category="Storage",
              region="West"),
        named(4, "Alex Avila", "12/1/2016", "12/3/2016", customer_id="AA-10315", sub_category="Chairs",
              region="East"),
    ])
    assert env.load().loaded_batch_ids == [first]
    assert customer(env) == ("Claire Latest", "Corporate")
    assert env.scalar("SELECT sub_category FROM warehouse.dim_product WHERE product_id = 'FUR-BO-10001798'") \
        == "Chairs"
    assert env.scalar("SELECT region FROM warehouse.dim_location WHERE postal_code = '42420'") == "East"
    details = assert_h12_passes(env, members=4)
    assert details["dimensions"] == {"customer": {"members_checked": 2, "members_differing": 0},
                                     "product": {"members_checked": 1, "members_differing": 0},
                                     "location": {"members_checked": 1, "members_differing": 0}}

    # a later load overwrites with its own winner even when its order dates are older (Type 1)
    second = success_batch(env, [named(10, "Claire Old", "1/5/2015", "1/8/2015", segment="Home Office")])
    assert env.load().loaded_batch_ids == [second]
    assert customer(env) == ("Claire Old", "Home Office")
    assert_h12_passes(env, members=4)
    assert env.load(batch_id=second, reprocess=True).status == "LOADED"
    assert_h12_passes(env, members=4)
    assert details["resolved_by_concurrency_window"] == 0


@pytest.mark.parametrize(("table", "assignment", "dimension", "stored"), [
    ("dim_customer", "customer_name = 'Edited'", "customer", ["Edited", "Consumer"]),
    ("dim_customer", "segment = 'Corporate'", "customer", ["Claire Gute", "Corporate"]),
    ("dim_product", "category = 'Technology'", "product", ["Technology", "Bookcases"]),
    ("dim_product", "sub_category = 'Chairs'", "product", ["Furniture", "Chairs"]),
    ("dim_location", "region = 'West'", "location", ["West"]),
])
def test_h12_detects_a_hand_edited_attribute(load_env, table, assignment, dimension, stored):
    env = load_env
    batch = success_batch(env, valid_rows(2))
    env.load()
    natural = {"dim_customer": "customer_id = 'CG-12520'", "dim_product": "product_id = 'FUR-BO-10001798'",
               "dim_location": "postal_code = '42420'"}[table]
    env.conn.execute(f"UPDATE warehouse.{table} SET {assignment} WHERE {natural}")
    details = h12_failure(env)
    assert (details["members_differing"], details["dimensions"][dimension]["members_differing"]) == (1, 1)
    [example] = details["examples"]
    assert (example["dimension"], example["stored"]) == (dimension, stored)
    assert example["candidate_load_ids"] == [example["last_load_id"]] == load_ids(env)
    assert example["expected"] != stored and batch in env.batch_ids


def test_h12_detects_a_delivered_member_missing_from_the_dimension(load_env):
    env = load_env
    success_batch(env, [named(1, "Claire Gute")])
    success_batch(env, [dated(1, "12/1/2016", "12/3/2016", customer_id="AA-10315", customer_name="Alex Avila")])
    assert len(env.load().loaded_batch_ids) == 2  # Row 1 now belongs to AA-10315; CG-12520 is unreferenced
    env.conn.execute("DELETE FROM warehouse.dim_customer WHERE customer_id = 'CG-12520'")
    details = h12_failure(env)
    assert (details["missing_members"], details["members_differing"]) == (1, 1)
    assert details["examples"][0]["member"] == ["CG-12520"] and details["examples"][0]["stored"] is None


def test_h12_same_source_loads_stay_exact_even_with_a_pre_p7_window(load_env):
    env = load_env
    success_batch(env, [named(1, "Claire First")])
    env.load()
    success_batch(env, [named(2, "Claire Second")])
    env.load()
    first_load = load_ids(env)[0]
    env.conn.execute("UPDATE audit.load_log SET finished_at = started_at - interval '1 second' "
                     "WHERE load_id = %s", (first_load,))  # the shape of a load recorded before P7-01
    assert_h12_passes(env, members=3)
    env.conn.execute("UPDATE warehouse.dim_customer SET customer_name = 'Claire First' "
                     "WHERE customer_id = 'CG-12520'")  # back to the earlier load's value
    details = h12_failure(env)
    assert details["examples"][0]["candidate_load_ids"] == [load_ids(env)[1]]  # one source: never a candidate


# --- several sources -------------------------------------------------------


def test_h12_sequential_sources_are_exact(load_env, monkeypatch):
    env = load_env
    success_batch(env, [named(1, "Claire From X")])
    env.load()
    time.sleep(MARGIN_SECONDS + 0.5)  # sequential: the next load starts after the margin
    other, _ = other_source(env, monkeypatch, [named(500, "Claire From Y")])
    other.load()
    assert customer(env) == ("Claire From Y", "Consumer")
    # the dimensions are shared, so the other source's later load is the expected value for this source too
    assert_h12_passes(env, members=3)
    assert_h12_passes(other, members=3)

    env.conn.execute("UPDATE warehouse.dim_customer SET customer_name = 'Claire From X' "
                     "WHERE customer_id = 'CG-12520'")
    for checked in (env, other):
        details = h12_failure(checked)
        [example] = details["examples"]
        assert example["member"] == ["CG-12520"] and example["expected"] == ["Claire From Y", "Consumer"]
        assert len(example["candidate_load_ids"]) == 1  # windows apart: the earlier load is no candidate


def test_h12_pre_p7_window_of_another_source_is_open(load_env, monkeypatch):
    env = load_env
    success_batch(env, [named(1, "Claire From X")])
    env.load()
    time.sleep(MARGIN_SECONDS + 0.5)
    other, _ = other_source(env, monkeypatch, [named(500, "Claire From Y")])
    other.load()
    env.conn.execute("UPDATE warehouse.dim_customer SET customer_name = 'Claire From X' "
                     "WHERE customer_id = 'CG-12520'")
    assert h12_failure(env)["members_differing"] == 1
    [x_load] = load_ids(env)
    env.conn.execute("UPDATE audit.load_log SET finished_at = started_at - interval '1 second' "
                     "WHERE load_id = %s", (x_load,))  # end unknown: it may have committed last
    details = assert_h12_passes(env, members=3)
    assert details["resolved_by_concurrency_window"] == 1


def test_h12_forced_concurrent_sources_pass_and_hand_edits_still_fail(load_env, monkeypatch):
    env = load_env
    success_batch(env, [named(1, "Claire From X")])
    other, _ = other_source(env, monkeypatch, [named(500, "Claire From Y")])
    reached, release = threading.Event(), threading.Event()
    loader_x = Worker(lambda: env.load(hooks=LoadHooks(on_load_created=pause(reached, release))),
                      "loader-X").start()
    try:
        assert reached.wait(60)  # X has its load row (lower load_id) but has written nothing yet
        assert other.load().status == "LOADED"  # Y (higher load_id) commits first
    finally:
        release.set()
    assert loader_x.join().status == "LOADED"  # X commits last and overwrites the member
    [x_load], [y_load] = load_ids(env), load_ids(other)
    assert x_load < y_load and customer(env) == ("Claire From X", "Consumer")

    # by load_id the expected value is Y's; X's overlapping window makes X's value a candidate
    for checked in (env, other):
        details = assert_h12_passes(checked, members=3)
        assert details["resolved_by_concurrency_window"] == 1

    env.conn.execute("UPDATE warehouse.dim_customer SET customer_name = 'Neither' WHERE customer_id = 'CG-12520'")
    details = h12_failure(env)
    [example] = details["examples"]
    assert example["candidate_load_ids"] == [x_load, y_load] and example["last_load_id"] == y_load
    assert example["expected"] == ["Claire From Y", "Consumer"]


# ---------------------------------------------------------------------------
# Step 5 (P8-04): H13 dimension provenance
# ---------------------------------------------------------------------------


def h13(report):
    return by_code(report)["H13"]


def assert_h13_passes(env, *, members: int, unused: int = 0) -> dict:
    report = reconcile(env)
    assert report.passed and failed(report) == set(), [(r.code, r.details) for r in report.results if r.failed]
    details = h13(report).details
    assert (details["members_checked"], details["unsupported_members"]) == (members, 0)
    assert details["unused_members"] == unused and len(details["unused_examples"]) == unused
    return details


def test_h13_passes_for_several_sources_and_loads_including_a_reprocess(load_env, monkeypatch):
    env = load_env
    first, second = two_loaded_batches(env)
    env.load(batch_id=second, reprocess=True)
    other, _ = other_source(env, monkeypatch, [dated(500, "3/3/2016", "3/6/2016", customer_id="AA-10315",
                                                     customer_name="Alex Avila", postal_code="10024",
                                                     city="New York City", state="New York", region="East")])
    other.load()
    # one shared product; customers CG-12520 (X) and AA-10315 (Y); locations Henderson (X) and New York (Y)
    for checked in (env, other):  # support counts from every source
        details = assert_h13_passes(checked, members=5)
        assert details["dimensions"] == {"customer": {"members_checked": 2, "unsupported": 0, "unused": 0},
                                         "product": {"members_checked": 1, "unsupported": 0, "unused": 0},
                                         "location": {"members_checked": 2, "unsupported": 0, "unused": 0}}
    assert first < second


@pytest.mark.parametrize(("statement", "dimension", "member"), [
    ("INSERT INTO warehouse.dim_customer (customer_id, customer_name, segment) VALUES ('ZZ-90001', 'Nobody', "
     "'Consumer')", "customer", ["ZZ-90001"]),
    ("INSERT INTO warehouse.dim_product (product_id, product_name, category, sub_category) VALUES "
     "('FUR-BO-10001798', 'Another name', 'Furniture', 'Bookcases')", "product",
     ["FUR-BO-10001798", "Another name"]),  # same product ID, other name: another member
    ("INSERT INTO warehouse.dim_location (country, region, state, city, postal_code) VALUES "
     "('United States', 'South', 'Kentucky', 'Henderson', '42421')", "location",
     ["United States", "Kentucky", "Henderson", "42421"]),
])
def test_h13_detects_an_unsupported_member(load_env, statement, dimension, member):
    env = load_env
    success_batch(env, valid_rows(2))
    env.load()
    env.conn.execute(statement)
    report = reconcile(env)
    assert failed(report) == {"H13"} and report.exit_code == 3  # H12 only checks delivered members
    details = h13(report).details
    assert (h13(report).affected_count, details["unsupported_members"], details["unused_members"]) == (1, 1, 0)
    assert details["dimensions"][dimension]["unsupported"] == 1
    assert details["unsupported_examples"] == [{"dimension": dimension, "member": member, "used": False}]


def test_h13_staging_alone_is_no_provenance(load_env, monkeypatch):
    env = load_env
    success_batch(env, valid_rows(2))
    env.load()
    success_batch(env, [dated(9, "3/3/2016", "3/6/2016", customer_id="AA-10315", customer_name="Alex Avila")])
    failing_load(env, monkeypatch)  # extracted and attempted, but no SUCCESS load
    env.conn.execute("INSERT INTO warehouse.dim_customer (customer_id, customer_name, segment) "
                     "VALUES ('AA-10315', 'Alex Avila', 'Consumer')")
    details = h13(reconcile(env)).details
    assert details["unsupported_examples"] == [{"dimension": "customer", "member": ["AA-10315"], "used": False}]
    assert env.load().status == "LOADED"  # once a load succeeds, the member is supported
    assert_h13_passes(env, members=4)


def test_h13_reports_unused_members_as_information_only(load_env):
    env = load_env
    success_batch(env, [named(1, "Claire Gute")])
    success_batch(env, [dated(1, "12/1/2016", "12/3/2016", customer_id="AA-10315", customer_name="Alex Avila")])
    assert len(env.load().loaded_batch_ids) == 2  # Row 1 moved to AA-10315
    details = assert_h13_passes(env, members=4, unused=1)
    assert details["unused_examples"] == [{"dimension": "customer", "member": ["CG-12520"]}]
    assert h13(reconcile(env)).affected_count == 0 and h13(reconcile(env)).status == "PASS"


def test_h13_skips_the_unknown_member(load_env):
    env = load_env
    success_batch(env, valid_rows(2))
    env.load()
    details = assert_h13_passes(env, members=3)  # the -1 rows are neither counted nor unused
    assert all(e["member"] != ["UNKNOWN"] for e in details["unused_examples"])
    assert env.scalar("SELECT count(*) FROM warehouse.dim_customer WHERE customer_key = -1") == 1


def test_h13_does_not_repeat_the_attribute_or_reference_checks(load_env):
    env = load_env
    success_batch(env, valid_rows(2))
    env.load()
    env.conn.execute("UPDATE warehouse.dim_customer SET customer_name = 'Edited' WHERE customer_id = 'CG-12520'")
    report = reconcile(env)
    assert failed(report) == {"H12"}  # a delivered member with a wrong attribute is H12's, not H13's
    assert h13(report).details["unsupported_members"] == 0


# ---------------------------------------------------------------------------
# Step 6 (P8-06): H14 unexpected warehouse changes
# ---------------------------------------------------------------------------

RUN_COLUMNS = (
    "source_name", "snapshot_started_at", "checks_finished_at", "expect_baseline", "passed", "exit_code",
    "read_only_verified", "success_load_count", "max_success_load_id", "db_snapshot", "fingerprint_version",
    "observed_fingerprint", "fingerprint_tables", "results", "h14_status", "h14_outcome", "compared_baseline_id",
)
BASELINE_COLUMNS = (
    "run_id", "source_name", "effective_snapshot_at", "fingerprint_version", "fingerprint", "fingerprint_tables",
    "success_load_count", "run_passed", "run_h14_status", "kind", "accepted_by", "accepted_db_user", "reason",
    "accepted_at",
)


def h14(report):
    return by_code(report)["H14"]


def outcome(report) -> str:
    return h14(report).details["outcome"]


H14_KEYS = ("outcome", "fingerprint", "fingerprint_version", "fingerprint_tables", "success_load_count",
            "max_success_load_id", "compared_baseline_id")  # the contract fixed by quality/01 in Step 1


def recorded(env, *, version: str | None = None):
    """Run a reconciliation and record it as a quality run (test stand-in for the later --record step)."""
    started = env.scalar("SELECT clock_timestamp()")
    report = reconcile(env)
    finished = env.scalar("SELECT clock_timestamp()")
    results = {r.code: {"name": r.name, "severity": r.severity, "status": r.status,
                        "affected_count": r.affected_count, "details": r.details} for r in report.results}
    d = results["H14"]["details"]
    if version is not None:  # a baseline written by another fingerprint version
        d["fingerprint_version"] = version
    row = {
        "source_name": env.source, "snapshot_started_at": started, "checks_finished_at": finished,
        "expect_baseline": False, "passed": report.passed, "exit_code": report.exit_code,
        "read_only_verified": report.wrote_nothing, "success_load_count": d["success_load_count"],
        "max_success_load_id": d["max_success_load_id"],
        "db_snapshot": env.scalar("SELECT pg_current_snapshot()::text"),
        "fingerprint_version": d["fingerprint_version"], "observed_fingerprint": d["fingerprint"],
        "fingerprint_tables": d["fingerprint_tables"], "results": results, "h14_status": results["H14"]["status"],
        "h14_outcome": d["outcome"], "compared_baseline_id": d["compared_baseline_id"],
    }
    values = [Jsonb(row[c]) if c in ("fingerprint_tables", "results") else row[c] for c in RUN_COLUMNS]
    row["run_id"] = env.scalar(f"INSERT INTO audit.quality_run ({', '.join(RUN_COLUMNS)}) VALUES "
                               f"({', '.join(['%s'] * len(RUN_COLUMNS))}) RETURNING run_id", values)
    return report, row


def baseline(env, run: dict, kind: str = "automatic") -> int:
    accepted = kind == "accepted"
    values = {
        "run_id": run["run_id"], "source_name": run["source_name"], "effective_snapshot_at": run["snapshot_started_at"],
        "fingerprint_version": run["fingerprint_version"], "fingerprint": run["observed_fingerprint"],
        "fingerprint_tables": run["fingerprint_tables"], "success_load_count": run["success_load_count"],
        "run_passed": run["passed"], "run_h14_status": run["h14_status"], "kind": kind,
        "accepted_by": "Umar" if accepted else None, "accepted_db_user": "dwh_cloud" if accepted else None,
        "reason": "Reviewed and corrected by hand" if accepted else None,
        "accepted_at": run["checks_finished_at"] if accepted else None,
    }
    params = [Jsonb(values[c]) if c == "fingerprint_tables" else values[c] for c in BASELINE_COLUMNS]
    return env.scalar(f"INSERT INTO audit.quality_baseline ({', '.join(BASELINE_COLUMNS)}) VALUES "
                      f"({', '.join(['%s'] * len(BASELINE_COLUMNS))}) RETURNING baseline_id", params)


def trusted(env) -> int:
    """A loaded source with an automatic baseline from a passing run."""
    success_batch(env, valid_rows(3))
    env.load()
    report, run = recorded(env)
    assert report.passed and run["h14_outcome"] == "no_trusted_baseline"
    return baseline(env, run)


def add_ship_mode(env, name: str = "Same Day") -> None:  # seen only by H14: no test row ships Same Day
    env.conn.execute("INSERT INTO warehouse.dim_ship_mode (ship_mode_name) VALUES (%s)", (name,))


def drop_ship_mode(env, name: str = "Same Day") -> None:
    env.conn.execute("DELETE FROM warehouse.dim_ship_mode WHERE ship_mode_name = %s", (name,))


def digest(lines: list[str]) -> str:
    return hashlib.sha256("\n".join(sorted(lines, key=lambda s: s.encode())).encode()).hexdigest()


def test_h14_without_a_baseline_passes_with_a_deterministic_canonical_fingerprint(load_env):
    env = load_env
    # two products whose names differ only in case: byte order ("C") and e.g. en_US order disagree on them
    success_batch(env, [*valid_rows(2), make_row(3, product_name="bush Somerset Collection Bookcase")])
    env.load()
    first, second = reconcile(env), reconcile(env)
    assert first.passed and outcome(first) == "no_trusted_baseline" and h14(first).affected_count == 0
    d = h14(first).details
    assert d == h14(second).details  # deterministic
    assert set(H14_KEYS) <= set(d) and d["compared_baseline_id"] is None and d["baseline"] is None
    assert d["fingerprint_version"] == "sha256-v1" and len(d["fingerprint"]) == 64
    assert d["success_load_count"] == env.scalar("SELECT count(*) FROM audit.load_log WHERE status = 'SUCCESS'")
    assert [r.code for r in first.results][-2:] == ["H13", "H14"]

    # the format, rebuilt outside the database: canonical jsonb lines, byte order, newline, sha256
    customers = env.rows("SELECT customer_id, customer_name, segment FROM warehouse.dim_customer "
                         "WHERE customer_key <> -1")
    assert d["fingerprint_tables"]["dim_customer"] == digest([json.dumps(list(r), ensure_ascii=False)
                                                               for r in customers])
    products = env.rows("SELECT product_id, product_name, category, sub_category FROM warehouse.dim_product "
                        "WHERE product_key <> -1")
    assert len(products) == 2
    assert d["fingerprint_tables"]["dim_product"] == digest([json.dumps(list(r), ensure_ascii=False)
                                                              for r in products])
    modes = env.rows("SELECT ship_mode_name FROM warehouse.dim_ship_mode WHERE ship_mode_key <> -1")
    assert d["fingerprint_tables"]["dim_ship_mode"] == digest([json.dumps(list(r)) for r in modes])
    canonical = env.scalar("SELECT jsonb_build_object('version', 'sha256-v1', 'tables', %s::jsonb)::text",
                           (Jsonb(d["fingerprint_tables"]),))
    assert d["fingerprint"] == hashlib.sha256(canonical.encode()).hexdigest()
    assert set(d["fingerprint_tables"]) == {"fact_sales", "dim_customer", "dim_product", "dim_location",
                                            "dim_ship_mode", "dim_date", "unknown_members"}


def test_h14_trusted_baseline_unchanged_then_a_hand_edit_is_detected(load_env):
    env = load_env
    trusted_id = trusted(env)
    report = reconcile(env)
    assert report.passed and outcome(report) == "unchanged"
    assert h14(report).details["compared_baseline_id"] == trusted_id
    assert h14(report).details["baseline"]["kind"] == "automatic"

    add_ship_mode(env)
    report = reconcile(env)
    assert failed(report) == {"H14"} and report.exit_code == 3
    d = h14(report).details
    assert (outcome(report), d["changed_tables"], h14(report).affected_count) == \
        ("changed_since_trusted_baseline", ["dim_ship_mode"], 1)
    drop_ship_mode(env)


def test_h14_open_detection_persists_across_loads_until_explicitly_accepted(load_env):
    env = load_env
    trusted(env)
    add_ship_mode(env)
    report, detection = recorded(env)  # the detection is recorded (exit 3)
    assert (detection["exit_code"], detection["h14_status"]) == (3, "FAIL")

    for n in (1, 2):  # later loads do not clear it
        success_batch(env, valid_rows(1, start=100 + n))
        env.load()
        report = reconcile(env)
        assert failed(report) == {"H14"} and outcome(report) == "unresolved_detection"
        assert h14(report).details["open_detections"] == 1 and h14(report).details["loads_since_baseline"] == n

    # a failed run can never become an automatic baseline (constraint from Step 1)
    report, failing = recorded(env)
    assert failing["h14_outcome"] == "unresolved_detection"
    with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
        baseline(env, failing)
    assert excinfo.value.diag.constraint_name == "ck_quality_baseline_kind_run"

    # explicit, audited acceptance of the latest failed run resolves it
    accepted_id = baseline(env, failing, kind="accepted")
    report = reconcile(env)
    assert report.passed and outcome(report) == "unchanged"
    d = h14(report).details
    assert (d["compared_baseline_id"], d["baseline"]["kind"], d["open_detections"]) == (accepted_id, "accepted", 0)
    assert env.rows("SELECT accepted_by, reason FROM audit.quality_baseline WHERE baseline_id = %s",
                    (accepted_id,)) == [("Umar", "Reviewed and corrected by hand")]
    drop_ship_mode(env)  # a change after the acceptance is detected again
    assert outcome(reconcile(env)) == "changed_since_trusted_baseline"


def test_h14_loads_after_a_baseline_pass_without_an_open_detection(load_env):
    env = load_env
    trusted(env)
    success_batch(env, valid_rows(2, start=50))
    env.load()
    report = reconcile(env)
    assert report.passed and outcome(report) == "loads_since_baseline"
    assert h14(report).details["loads_since_baseline"] == 1


def test_h14_reconciliation_writes_no_quality_rows(load_env):
    env = load_env
    trusted(env)
    counts = "SELECT (SELECT count(*) FROM audit.quality_run), (SELECT count(*) FROM audit.quality_baseline)"
    before = env.rows(counts)
    add_ship_mode(env)
    report = reconcile(env)
    assert outcome(report) == "changed_since_trusted_baseline" and report.wrote_nothing
    assert env.rows(counts) == before  # a failed result is never stored, let alone trusted, by itself
    drop_ship_mode(env)


@pytest.mark.parametrize("change", [
    "UPDATE warehouse.dim_date SET day_name = 'Someday' WHERE full_date = DATE '2016-11-08'",
    "UPDATE warehouse.dim_customer SET customer_name = 'Nobody' WHERE customer_key = -1",
])
def test_h14_load_invariant_digests_fail_even_after_loads(load_env, change):
    env = load_env
    trusted(env)
    success_batch(env, valid_rows(1, start=60))
    env.load()  # loads since the baseline
    restore = {"dim_date": "UPDATE warehouse.dim_date SET day_name = 'Tuesday' WHERE full_date = DATE '2016-11-08'",
               "dim_customer": "UPDATE warehouse.dim_customer SET customer_name = 'Unknown' WHERE customer_key = -1"}
    table = "dim_date" if "dim_date" in change else "dim_customer"
    assert env.scalar("SELECT count(*) FROM warehouse.dim_date WHERE full_date = DATE '2016-11-08' "
                      "AND day_name = 'Tuesday'") == 1
    try:
        env.conn.execute(change)
        report = reconcile(env)
        assert failed(report) == {"H14"} and outcome(report) == "invariant_changed"
        # the load changed the facts too; only the invariant digest makes it fail
        assert h14(report).details["changed_tables"] == (["dim_date", "fact_sales"] if table == "dim_date"
                                                         else ["fact_sales", "unknown_members"])
    finally:
        env.conn.execute(restore[table])  # shared seed rows: always put back
    assert outcome(reconcile(env)) == "loads_since_baseline"


def test_h14_ignores_batch_id_timestamps_and_physical_order(load_env):
    env = load_env
    first = success_batch(env, valid_rows(3))
    second = success_batch(env, valid_rows(2, start=10))
    env.load()
    _, run = recorded(env)
    baseline(env, run)
    env.conn.execute("UPDATE warehouse.fact_sales SET batch_id = %s WHERE batch_id = %s AND source_row_id = 1",
                     (second, first))
    env.conn.execute("UPDATE warehouse.fact_sales SET updated_at = now() + interval '1 day', "
                     "created_at = created_at - interval '1 day'")
    env.conn.execute("UPDATE warehouse.dim_customer SET updated_at = now() WHERE customer_key <> -1")
    report = reconcile(env)
    assert failed(report) == {"H03"}  # the lineage change is H03's; the fingerprint excludes batch_id (D5)
    assert outcome(report) == "unchanged" and h14(report).details["fingerprint"] == run["observed_fingerprint"]


def test_h14_uses_the_latest_baseline_of_its_own_source(load_env, monkeypatch):
    env = load_env
    trusted(env)
    _, run = recorded(env)
    latest = baseline(env, run)
    assert h14(reconcile(env)).details["compared_baseline_id"] == latest
    other, _ = other_source(env, monkeypatch, valid_rows(1, start=700))
    other.load()
    report = reconcile(other)  # the other source has no baseline of its own
    assert report.passed and outcome(report) == "no_trusted_baseline"


def test_h14_baseline_of_another_fingerprint_version_passes(load_env):
    env = load_env
    success_batch(env, valid_rows(2))
    env.load()
    _, run = recorded(env, version="sha256-v0")
    baseline(env, run)
    add_ship_mode(env)
    report = reconcile(env)
    assert report.passed and outcome(report) == "version_changed" and h14(report).details["changed_tables"] == []
    drop_ship_mode(env)


# --- the approved limitations, stated as tests --------------------------------


def test_h14_limitation_a_change_followed_by_a_load_before_a_recorded_detection(load_env):
    env = load_env
    trusted(env)
    add_ship_mode(env)  # never seen by a recorded run
    success_batch(env, valid_rows(1, start=80))
    env.load()
    assert outcome(reconcile(env)) == "loads_since_baseline"  # not detected
    drop_ship_mode(env)


def test_h14_limitation_a_change_reverted_between_runs(load_env):
    env = load_env
    trusted(env)
    add_ship_mode(env)
    drop_ship_mode(env)  # reverted before any run
    assert outcome(reconcile(env)) == "unchanged"


def test_h14_limitation_forged_audit_rows(load_env):
    env = load_env
    trusted(env)
    add_ship_mode(env)
    manual_load(env, env.batch_ids[0], reprocess=True)  # a fake SUCCESS load hides the change from H14 ...
    report = reconcile(env)
    assert outcome(report) == "loads_since_baseline"
    assert failed(report) == {"H11"}  # ... the forged history is H11's to find (W4, W7)
    assert invariants(report) == ["W4"]  # a reprocess of the latest batch, so W7 holds
    drop_ship_mode(env)
