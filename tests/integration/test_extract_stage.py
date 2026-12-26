"""Phase 4 integration tests: extraction and staging on the dedicated *_test database.

Every batch created here is recorded by the ``extract`` fixture the moment its
RUNNING row is committed, and removed at session end by the guarded test-only
cleanup. The real Sample Superstore CSV is used for the full-file tests;
synthetic files (tests/csv_factory.py) cover every rule and failure path.
"""

from __future__ import annotations

import csv
from datetime import date
from decimal import Decimal

import pytest

from src.database.connection import get_connection
from src.database.verify_schema import row_counts, verify_etl, verify_warehouse
from src.etl import batch_log, staging_loader, validation
from src.etl.extract_stage import run_extract
from src.etl.source_file import file_sha256
from src.etl.source_spec import DEFAULT_SOURCE_FILE, SOURCE_NAME
from tests.csv_factory import HEADER, make_row, valid_rows, write_csv
from tests.integration.cleanup import UnsafeDatabaseError, cleanup_batches

pytestmark = pytest.mark.integration

REAL_FILE = DEFAULT_SOURCE_FILE
needs_real_file = pytest.mark.skipif(not REAL_FILE.is_file(), reason="data/raw/superstore_raw.csv not present")
WAREHOUSE_SEED_COUNTS = {
    "dim_date": 1826, "dim_customer": 1, "dim_product": 1, "dim_location": 1, "dim_ship_mode": 1, "fact_sales": 0,
}


@pytest.fixture
def db(initialised_test_db):
    with get_connection(initialised_test_db, autocommit=True) as conn:
        yield conn


def rejections(db, batch_id: int) -> dict[int, set[str]]:
    """record_no -> set of rule codes."""
    out: dict[int, set[str]] = {}
    for record_no, rule in db.execute(
        "SELECT source_record_no, rule_code FROM audit.rejected_rows WHERE batch_id = %s", (batch_id,)
    ):
        out.setdefault(record_no, set()).add(rule)
    return out


def clean_record_nos(db, batch_id: int) -> dict[int, int]:
    """source_row_id -> source_record_no of clean rows."""
    return dict(
        db.execute(
            "SELECT source_row_id, source_record_no FROM staging.stg_sales_clean WHERE batch_id = %s", (batch_id,)
        ).fetchall()
    )


def dq(db, batch_id: int) -> dict[str, tuple[str, int, dict]]:
    return {
        code: (status, count, details)
        for code, status, count, details in db.execute(
            "SELECT check_code, status, affected_count, details FROM audit.dq_results WHERE batch_id = %s",
            (batch_id,),
        )
    }


def batch_row(db, batch_id: int) -> dict:
    cur = db.execute("SELECT * FROM audit.batch_log WHERE batch_id = %s", (batch_id,))
    return dict(zip([d.name for d in cur.description], cur.fetchone(), strict=True))


def staged_count(db, batch_id: int) -> int:
    return db.execute("SELECT count(*) FROM staging.stg_sales_raw WHERE batch_id = %s", (batch_id,)).fetchone()[0]


# ---- real Sample Superstore file ------------------------------------------------


@pytest.fixture(scope="module")
def real_batch(initialised_test_db, batch_registry):
    if not REAL_FILE.is_file():
        pytest.skip("data/raw/superstore_raw.csv not present")
    sha_before = file_sha256(REAL_FILE)
    with get_connection(initialised_test_db, autocommit=True) as conn:
        warehouse_before = row_counts(conn)
    result = run_extract(initialised_test_db, REAL_FILE, force=True, on_batch_created=batch_registry.append)
    return result, sha_before, warehouse_before


@needs_real_file
def test_real_file_counts(real_batch, db):
    result, _, _ = real_batch
    assert (result.status, result.rows_read, result.rows_staged, result.rows_valid, result.rows_rejected) == (
        "SUCCESS", 9994, 9994, 9994, 0,
    )
    row = batch_row(db, result.batch_id)
    assert row["status"] == "SUCCESS" and row["rows_read"] == row["rows_staged"] == row["rows_valid"] == 9994
    assert row["rows_rejected"] == 0 and row["source_header"] == HEADER
    assert row["file_sha256"] == "58fb59c63089e564d835e4aabe19d371757de1137a5bf1888243ae386c4b7a97"
    assert row["rows_inserted"] is None  # fact-load columns untouched in Phase 4


@needs_real_file
def test_real_file_raw_records_identical_to_csv(real_batch, db):
    result, _, _ = real_batch
    with REAL_FILE.open(encoding="cp1252", newline="") as handle:
        expected = list(csv.reader(handle))[1:]
    stored = [
        r[0]
        for r in db.execute(
            "SELECT raw_record FROM staging.stg_sales_raw WHERE batch_id = %s ORDER BY source_record_no",
            (result.batch_id,),
        )
    ]
    assert stored == expected


@needs_real_file
def test_real_file_reconciliation_exact(real_batch, db):
    result, _, _ = real_batch
    checks = dq(db, result.batch_id)
    for code in ("B01", "B02", "B03", "B04"):
        assert checks[code][:2] == ("PASS", 0), code
    b04 = checks["B04"][2]
    assert (b04["clean_sales"], b04["raw_sales"]) == ("2297200.8603", "2297200.8603")
    assert (b04["clean_profit"], b04["raw_profit"]) == ("286397.0217", "286397.0217")
    assert (b04["clean_quantity"], b04["raw_quantity"]) == ("37873", "37873")
    assert (b04["clean_distinct_orders"], b04["raw_distinct_orders"]) == (5009, 5009)
    assert (b04["orders_only_in_clean"], b04["orders_only_in_raw"]) == (0, 0)
    totals = db.execute(
        "SELECT sum(sales), sum(profit), sum(quantity), count(DISTINCT order_id) "
        "FROM staging.stg_sales_clean WHERE batch_id = %s",
        (result.batch_id,),
    ).fetchone()
    assert totals == (Decimal("2297200.8603"), Decimal("286397.0217"), 37873, 5009)


@needs_real_file
def test_real_file_warnings_and_info(real_batch, db):
    result, _, _ = real_batch
    checks = dq(db, result.batch_id)
    assert {code: checks[code][:2] for code in ("W01", "W02", "W03", "W04", "W05")} == {
        "W01": ("WARN", 1), "W02": ("WARN", 32), "W03": ("PASS", 0), "W04": ("PASS", 0), "W05": ("PASS", 0),
    }
    assert checks["W01"][2]["row_id_groups"] == [[3406, 3407]]
    assert {code: checks[code][1] for code in ("I01", "I02", "I03", "I04")} == {
        "I01": 438, "I02": 7, "I03": 16, "I04": 9994,
    }
    assert all(checks[f"R{n:02d}"][:2] == ("PASS", 0) for n in range(1, 14))
    assert all(checks[f"F{n:02d}"][:2] == ("PASS", 0) for n in range(1, 8))
    assert len(checks) == 33


@needs_real_file
def test_real_file_typed_values(real_batch, db):
    result, _, _ = real_batch
    row = db.execute(
        "SELECT order_date, ship_date, postal_code, sales, quantity, discount, profit, product_name "
        "FROM staging.stg_sales_clean WHERE batch_id = %s AND source_row_id = 1",
        (result.batch_id,),
    ).fetchone()
    assert row[:7] == (
        date(2016, 11, 8), date(2016, 11, 11), "42420", Decimal("261.9600"), 2, Decimal("0.0000"), Decimal("41.9136"),
    )
    padded = db.execute(
        "SELECT count(*), count(*) FILTER (WHERE c.postal_code = '0' || (r.raw_record ->> 11)) "
        "FROM staging.stg_sales_clean c JOIN staging.stg_sales_raw r USING (batch_id, source_record_no) "
        "WHERE c.batch_id = %s AND char_length(r.raw_record ->> 11) = 4",
        (result.batch_id,),
    ).fetchone()
    assert padded == (438, 438)  # the 11 source rows that already read '05408' are not padded
    trailing = db.execute(
        "SELECT count(*) FROM staging.stg_sales_clean WHERE batch_id = %s AND product_name <> btrim(product_name)",
        (result.batch_id,),
    ).fetchone()[0]
    assert trailing == 0


@needs_real_file
def test_real_file_leaves_source_and_warehouse_unchanged(real_batch, db):
    _, sha_before, warehouse_before = real_batch
    assert file_sha256(REAL_FILE) == sha_before
    assert row_counts(db) == warehouse_before == WAREHOUSE_SEED_COUNTS


@needs_real_file
def test_rerun_identical_file_is_skipped(real_batch, extract, db):
    result, _, _ = real_batch
    raw_before = db.execute("SELECT count(*) FROM staging.stg_sales_raw").fetchone()[0]
    skipped = extract(REAL_FILE, force=False)
    assert skipped.status == "SKIPPED" and skipped.exit_code == 0
    assert skipped.skipped_because_of is not None and skipped.skipped_because_of >= result.batch_id
    assert batch_row(db, skipped.batch_id)["status"] == "SKIPPED"
    assert db.execute("SELECT count(*) FROM staging.stg_sales_raw").fetchone()[0] == raw_before


@needs_real_file
def test_force_creates_new_batch_and_keeps_old(real_batch, extract, db):
    result, _, _ = real_batch
    forced = extract(REAL_FILE, force=True)
    assert forced.status == "SUCCESS" and forced.batch_id != result.batch_id
    assert staged_count(db, result.batch_id) == 9994  # earlier batch untouched
    assert staged_count(db, forced.batch_id) == 9994


# ---- field counts (R01) -------------------------------------------------------------


def test_malformed_records_are_preserved_and_rejected(tmp_path, extract, db):
    big = [str(i) for i in range(40_000)]
    rows = [*valid_rows(96), make_row(97)[:20], make_row(98) + ["extra"], "", big]
    result = extract(write_csv(tmp_path / "malformed.csv", rows))
    assert result.status == "SUCCESS" and (result.rows_staged, result.rows_valid, result.rows_rejected) == (100, 96, 4)
    counts = dict(
        db.execute(
            "SELECT source_record_no, field_count FROM staging.stg_sales_raw "
            "WHERE batch_id = %s AND source_record_no > 96",
            (result.batch_id,),
        ).fetchall()
    )
    assert counts == {97: 20, 98: 22, 99: 0, 100: 40_000}
    assert rejections(db, result.batch_id) == {97: {"R01"}, 98: {"R01"}, 99: {"R01"}, 100: {"R01"}}
    assert dq(db, result.batch_id)["B02"][:2] == ("PASS", 0)
    assert db.execute(
        "SELECT raw_record FROM staging.stg_sales_raw WHERE batch_id = %s AND source_record_no = 99",
        (result.batch_id,),
    ).fetchone()[0] == []


# ---- row rules R02-R11, R13 ---------------------------------------------------------

ROW_RULE_CASES = [
    ({"customer_name": ""}, {"R02"}),
    ({"city": "   "}, {"R02"}),
    ({"row_id": "abc"}, {"R03"}),
    ({"row_id": "0"}, {"R03"}),
    ({"order_date": "2/30/2016"}, {"R04"}),
    ({"order_date": "13/01/2016"}, {"R04"}),
    ({"order_date": "2016-11-08", "ship_date": "2016-11-11"}, {"R04"}),
    ({"ship_date": "11/7/2016"}, {"R05"}),
    ({"quantity": "0"}, {"R06"}),
    ({"quantity": "2.5"}, {"R06"}),
    ({"sales": "abc"}, {"R07"}),
    ({"sales": "1.23456"}, {"R07"}),
    ({"sales": "0"}, {"R07"}),
    ({"sales": "-5"}, {"R07"}),
    ({"discount": "1"}, {"R08"}),
    ({"discount": "-0.1"}, {"R08"}),
    ({"profit": "1.23456"}, {"R09"}),
    ({"profit": "x"}, {"R09"}),
    ({"postal_code": "ABCDE"}, {"R10"}),
    ({"postal_code": "123"}, {"R10"}),
    ({"region": "North"}, {"R11"}),
    ({"segment": "X"}, {"R11"}),
    ({"category": "Food"}, {"R11"}),
    ({"ship_mode": "Drone"}, {"R11"}),
    ({"customer_name": "x" * 101}, {"R13"}),
    ({"product_name": "p" * 256}, {"R13"}),
    ({"quantity": "0", "region": "North"}, {"R06", "R11"}),
]


def test_row_rules(tmp_path, extract, db):
    rows = [make_row(1000 + i, **overrides) for i, (overrides, _) in enumerate(ROW_RULE_CASES)]
    rows += [
        make_row(2001, postal_code="2345"),           # 4 digits: valid, padded
        make_row(2002, customer_name="NULL"),         # literal text is not "missing"
        make_row(2003, region=" West ", sales=" 10.5 "),  # trimmed, then valid
    ]
    result = extract(write_csv(tmp_path / "rules.csv", rows), max_reject_pct=100)
    assert result.status == "SUCCESS"
    found = rejections(db, result.batch_id)
    for record_no, (_, expected) in enumerate(ROW_RULE_CASES, start=1):
        assert found.get(record_no) == expected, (record_no, ROW_RULE_CASES[record_no - 1])
    clean = {
        r[0]: r[1:]
        for r in db.execute(
            "SELECT source_row_id, postal_code, customer_name, region, sales FROM staging.stg_sales_clean "
            "WHERE batch_id = %s",
            (result.batch_id,),
        )
    }
    assert set(clean) == {2001, 2002, 2003}
    assert clean[2001][0] == "02345" and clean[2002][1] == "NULL"
    assert clean[2003][2:] == ("West", Decimal("10.5000"))
    raw = db.execute(
        "SELECT raw_value FROM audit.rejected_rows WHERE batch_id = %s AND source_record_no = 2",
        (result.batch_id,),
    ).fetchone()[0]
    assert raw == "   "  # raw_value keeps the untrimmed original


# ---- duplicate Row IDs (R12) -----------------------------------------------------------


def test_duplicate_row_id_scenarios(tmp_path, extract, db):
    bad_date = {"order_date": "2/30/2016"}
    rows = [
        make_row(101),                      # 1  D1 earlier valid
        make_row(102),                      # 2  D2 earlier valid
        make_row(103, quantity="0"),        # 3  D3 earlier invalid
        make_row(104),                      # 4  D4 first valid
        make_row(105, **bad_date),          # 5  D5 earlier invalid
        make_row("106"),                    # 6  D6 '106'
        make_row(107),                      # 7  D7 earlier valid
        make_row(101),                      # 8  D1 last valid      -> clean
        make_row(102, **bad_date),          # 9  D2 last invalid    -> nothing clean
        make_row(103),                      # 10 D3 last valid      -> clean
        make_row(104),                      # 11 D4 middle valid
        make_row(105, **bad_date),          # 12 D5 last invalid
        make_row(" 106"),                   # 13 D6 ' 106'
        make_row(104, sales="abc"),         # 14 D4 last invalid    -> nothing clean
        make_row("0106"),                   # 15 D6 '0106' last     -> clean
        make_row(107)[:20],                 # 16 D7 malformed last, first field '107'
        make_row(999),                      # 17 control, unique
    ]
    result = extract(write_csv(tmp_path / "dups.csv", rows), max_reject_pct=100)
    assert result.status == "SUCCESS"
    found = rejections(db, result.batch_id)
    clean = clean_record_nos(db, result.batch_id)
    assert found[1] == {"R12"} and clean[101] == 8                                   # D1
    assert found[2] == {"R12"} and found[9] == {"R04"} and 102 not in clean          # D2
    assert found[3] == {"R06", "R12"} and clean[103] == 10                           # D3
    assert found[4] == {"R12"} and found[11] == {"R12"} and found[14] == {"R07"}     # D4
    assert 104 not in clean
    assert found[5] == {"R04", "R12"} and found[12] == {"R04"} and 105 not in clean  # D5
    assert found[6] == {"R12"} and found[13] == {"R12"} and clean[106] == 15         # D6
    assert found[7] == {"R12"} and found[16] == {"R01"} and 107 not in clean         # D7
    assert clean[999] == 17 and 17 not in found
    assert set(clean) == {101, 103, 106, 999}
    assert dq(db, result.batch_id)["B02"][:2] == ("PASS", 0)


def test_same_row_id_in_two_batches_is_not_a_duplicate(tmp_path, extract, db):
    first = extract(write_csv(tmp_path / "b1.csv", [make_row(101)]))
    second = extract(write_csv(tmp_path / "b2.csv", [make_row(101, quantity="3")]))
    for result in (first, second):
        assert result.status == "SUCCESS" and result.rows_valid == 1
        assert rejections(db, result.batch_id) == {}


# ---- reconciliation B01-B04 ---------------------------------------------------------


def test_b01_detects_a_record_missing_from_staging(tmp_path, extract, db, monkeypatch):
    original = staging_loader.read_data_records

    def skip_second(path):
        for record in original(path):
            if record[0] != 2:
                yield record

    monkeypatch.setattr(staging_loader, "read_data_records", skip_second)
    result = extract(write_csv(tmp_path / "b01.csv", valid_rows(5)))
    assert result.status == "FAILED" and result.failure_kind == "BLOCKING" and result.exit_code == 3
    checks = dq(db, result.batch_id)
    assert checks["B01"][:2] == ("FAIL", 1)
    assert checks["B01"][2]["rows_read"] == 5 and checks["B01"][2]["rows_staged"] == 4
    assert staged_count(db, result.batch_id) == 0  # rolled back
    assert batch_row(db, result.batch_id)["status"] == "FAILED"


def test_b03_threshold_boundary(tmp_path, extract, db):
    at_limit = [*valid_rows(95), *[make_row(500 + i, quantity="0") for i in range(5)]]
    ok = extract(write_csv(tmp_path / "five.csv", at_limit), max_reject_pct=5)
    assert ok.status == "SUCCESS" and ok.rows_rejected == 5

    over = [*valid_rows(94), *[make_row(500 + i, quantity="0") for i in range(6)]]
    failed = extract(write_csv(tmp_path / "six.csv", over), max_reject_pct=5)
    assert failed.status == "FAILED" and failed.failure_kind == "BLOCKING"
    assert dq(db, failed.batch_id)["B03"][:2] == ("FAIL", 1)
    assert staged_count(db, failed.batch_id) == 0
    assert db.execute(
        "SELECT count(*) FROM audit.rejected_rows WHERE batch_id = %s", (failed.batch_id,)
    ).fetchone()[0] == 0


def test_b04_with_no_valid_rows_compares_zero_to_zero(tmp_path, extract, db):
    result = extract(write_csv(tmp_path / "none.csv", [make_row(1, quantity="0")]), max_reject_pct=100)
    assert result.status == "SUCCESS" and result.rows_valid == 0
    status, count, details = dq(db, result.batch_id)["B04"]
    assert (status, count) == ("PASS", 0)
    assert (details["clean_sales"], details["raw_sales"], details["clean_quantity"]) == ("0", "0", "0")


# ---- blocking file checks -----------------------------------------------------------


def _assert_blocking(db, result, code):
    assert result.status == "FAILED" and result.failure_kind == "BLOCKING" and result.exit_code == 3
    assert dq(db, result.batch_id)[code][:2] == ("FAIL", 1)
    assert staged_count(db, result.batch_id) == 0
    row = batch_row(db, result.batch_id)
    assert row["status"] == "FAILED" and row["error_message"].startswith(code)


def test_missing_file_f01(tmp_path, extract, db):
    result = extract(tmp_path / "does_not_exist.csv")
    _assert_blocking(db, result, "F01")
    assert batch_row(db, result.batch_id)["file_sha256"] is None


def test_checksum_mismatch_f02(tmp_path, extract, db):
    path = write_csv(tmp_path / "pinned.csv", valid_rows(3))
    (tmp_path / "pinned.csv.sha256").write_text("0" * 64 + "  pinned.csv\n")
    _assert_blocking(db, extract(path), "F02")


def test_matching_checksum_file_passes_f02(tmp_path, extract, db):
    path = write_csv(tmp_path / "pinned_ok.csv", valid_rows(3))
    (tmp_path / "pinned_ok.csv.sha256").write_text(f"{file_sha256(path)}  pinned_ok.csv\n")
    result = extract(path)
    assert result.status == "SUCCESS" and dq(db, result.batch_id)["F02"][2]["enforced"] is True


def test_bad_encoding_f03(tmp_path, extract, db):
    path = write_csv(tmp_path / "enc.csv", valid_rows(2))
    path.write_bytes(path.read_bytes().replace(b"Claire", b"Cl\x81ire", 1))
    result = extract(path)
    _assert_blocking(db, result, "F03")
    assert "Line 2" in result.message


def test_bad_header_f04(tmp_path, extract, db):
    header = [*HEADER[:-1], "Margin"]
    result = extract(write_csv(tmp_path / "hdr.csv", valid_rows(2), header=header))
    _assert_blocking(db, result, "F04")
    assert batch_row(db, result.batch_id)["source_header"] == header


def test_header_only_f05(tmp_path, extract, db):
    _assert_blocking(db, extract(write_csv(tmp_path / "empty.csv", [])), "F05")


def test_nul_character_f06(tmp_path, extract, db):
    path = write_csv(tmp_path / "nul.csv", valid_rows(2))
    path.write_bytes(path.read_bytes().replace(b"Henderson", b"Hen\x00derson", 1))
    _assert_blocking(db, extract(path), "F06")


def test_broken_quoting_f07(tmp_path, extract, db):
    rows = [*valid_rows(2), '3,"CA-2016-1,11/8/2016']
    _assert_blocking(db, extract(write_csv(tmp_path / "quote.csv", rows)), "F07")


# ---- transactions, locking, abandoned batches -----------------------------------------


def test_crash_after_copy_rolls_back_everything(tmp_path, extract, db, monkeypatch):
    def crash(conn, batch_id):
        raise RuntimeError("simulated crash after COPY")

    monkeypatch.setattr(validation, "run_transforms", crash)
    result = extract(write_csv(tmp_path / "crash.csv", valid_rows(10)))
    assert result.status == "FAILED" and result.failure_kind == "UNEXPECTED" and result.exit_code == 4
    assert staged_count(db, result.batch_id) == 0
    row = batch_row(db, result.batch_id)
    assert row["status"] == "FAILED" and "simulated crash after COPY" in row["error_message"]


def test_concurrent_run_is_refused(tmp_path, extract, initialised_test_db, db):
    batches_before = db.execute("SELECT count(*) FROM audit.batch_log").fetchone()[0]
    with get_connection(initialised_test_db, autocommit=True) as holder:
        assert batch_log.try_lock(holder, SOURCE_NAME)
        result = extract(write_csv(tmp_path / "lock.csv", valid_rows(2)))
        batch_log.unlock(holder, SOURCE_NAME)
    assert result.status == "LOCKED" and result.exit_code == 5 and result.batch_id is None
    assert db.execute("SELECT count(*) FROM audit.batch_log").fetchone()[0] == batches_before


def test_abandoned_running_batch_is_marked_failed(tmp_path, extract, batch_registry, db):
    stale = batch_log.start_batch(db, SOURCE_NAME, "tests/stale.csv", None, None)
    batch_registry.append(stale)
    result = extract(write_csv(tmp_path / "after_stale.csv", valid_rows(2)))
    assert result.status == "SUCCESS"
    row = batch_row(db, stale)
    assert row["status"] == "FAILED" and row["error_message"].startswith("Abandoned")


def test_small_identical_file_skipped_without_force(tmp_path, extract, db):
    path = write_csv(tmp_path / "skip.csv", valid_rows(3, start=7000))
    first = extract(path, force=True)
    second = extract(path, force=False)
    assert first.status == "SUCCESS"
    assert second.status == "SKIPPED" and second.skipped_because_of == first.batch_id


# ---- isolation and schema -----------------------------------------------------------


def test_warehouse_unchanged_and_schema_valid(db):
    assert row_counts(db) == WAREHOUSE_SEED_COUNTS
    assert verify_warehouse(db) == []
    assert verify_etl(db) == []


def test_field_count_is_integer_generated(db):
    row = db.execute(
        "SELECT format_type(atttypid, atttypmod), attgenerated FROM pg_attribute "
        "WHERE attrelid = 'staging.stg_sales_raw'::regclass AND attname = 'field_count'"
    ).fetchone()
    assert row == ("integer", "s")


# ---- test-only cleanup ----------------------------------------------------------------


def test_every_created_batch_is_registered(tmp_path, extract, batch_registry, db, monkeypatch):
    failed = extract(write_csv(tmp_path / "reg_hdr.csv", valid_rows(1), header=HEADER[:-1]))
    monkeypatch.setattr(validation, "run_transforms", lambda conn, batch_id: (_ for _ in ()).throw(RuntimeError("x")))
    crashed = extract(write_csv(tmp_path / "reg_crash.csv", valid_rows(1, start=8000)))
    monkeypatch.undo()
    path = write_csv(tmp_path / "reg_skip.csv", valid_rows(1, start=8100))
    extract(path, force=True)
    skipped = extract(path, force=False)
    assert failed.status == "FAILED" and crashed.status == "FAILED" and skipped.status == "SKIPPED"
    for result in (failed, crashed, skipped):
        assert result.batch_id in batch_registry


def test_cleanup_removes_only_recorded_batches(tmp_path, initialised_test_db, batch_registry, db):
    local: list[int] = []
    removable = run_extract(
        initialised_test_db, write_csv(tmp_path / "c1.csv", [make_row(1), make_row(1, sales="x")]),
        force=True, max_reject_pct=Decimal(100), on_batch_created=local.append,
    )
    kept = run_extract(
        initialised_test_db, write_csv(tmp_path / "c2.csv", valid_rows(2, start=9000)),
        force=True, on_batch_created=batch_registry.append,
    )
    removed = cleanup_batches(db, local, configured_name=initialised_test_db.dbname, main_db_name="sales_warehouse")
    assert removed["audit.batch_log"] == 1 and removed["staging.stg_sales_raw"] == 2
    assert removed["audit.rejected_rows"] >= 1 and removed["audit.dq_results"] == 33
    for table in ("audit.batch_log", "staging.stg_sales_raw", "staging.stg_sales_clean", "audit.rejected_rows",
                  "audit.dq_results"):
        assert db.execute(f"SELECT count(*) FROM {table} WHERE batch_id = %s", (removable.batch_id,)).fetchone()[0] == 0
    assert staged_count(db, kept.batch_id) == 2


def test_cleanup_checks_live_database_name():
    class WrongDatabase:
        def __init__(self):
            self.statements = []

        def execute(self, statement, *args):
            self.statements.append(statement)

            class Result:
                def fetchone(self_inner):
                    return ("sales_warehouse",)

            return Result()

    conn = WrongDatabase()
    with pytest.raises(UnsafeDatabaseError, match="connected to"):
        cleanup_batches(conn, [1], configured_name="sales_warehouse_test", main_db_name="sales_warehouse")
    assert conn.statements == ["SELECT current_database()"]  # nothing removed


@needs_real_file
def test_jsonb_raw_record_is_a_string_array(real_batch, db):
    types = db.execute(
        "SELECT DISTINCT jsonb_typeof(e) FROM staging.stg_sales_raw r, jsonb_array_elements(r.raw_record) e "
        "WHERE r.batch_id = %s",
        (real_batch[0].batch_id,),
    ).fetchall()
    assert types == [("string",)]
