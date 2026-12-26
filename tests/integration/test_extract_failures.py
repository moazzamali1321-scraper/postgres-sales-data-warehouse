"""Phase 4 audit fixes: failure paths and status transitions (M1, M2, M3).

Runs only against the *_test database through the ``extract`` fixture; every
batch is registered and removed by the guarded test-only cleanup. Failures are
induced with monkeypatching or with test-only SQL written to a temporary
folder; nothing under sql/ is changed.
"""

from __future__ import annotations

import shutil

import psycopg
import pytest

from src.database.connection import get_connection
from src.etl import batch_log, extract_stage, validation
from src.etl.source_spec import SOURCE_NAME
from tests.csv_factory import make_row, valid_rows, write_csv

pytestmark = pytest.mark.integration


@pytest.fixture
def db(initialised_test_db):
    with get_connection(initialised_test_db, autocommit=True) as conn:
        yield conn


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


def rows_left(db, batch_id: int) -> dict[str, int]:
    """Rows of a batch in each staging/audit table (dq_results counted separately)."""
    return {
        table: db.execute(f"SELECT count(*) FROM {table} WHERE batch_id = %s", (batch_id,)).fetchone()[0]
        for table in ("staging.stg_sales_raw", "staging.stg_sales_clean", "audit.rejected_rows")
    }


NOTHING_STAGED = {"staging.stg_sales_raw": 0, "staging.stg_sales_clean": 0, "audit.rejected_rows": 0}


@pytest.fixture
def extra_transform(monkeypatch, tmp_path):
    """Run the real transform scripts plus one test-only script after them."""

    def _install(sql_text: str) -> None:
        folder = tmp_path / "transform"
        folder.mkdir()
        for name in validation.TRANSFORM_SCRIPTS:
            shutil.copy(validation.TRANSFORM_DIR / name, folder / name)
        (folder / "99_test_only.sql").write_text(sql_text, encoding="utf-8")
        monkeypatch.setattr(validation, "TRANSFORM_DIR", folder)
        monkeypatch.setattr(validation, "TRANSFORM_SCRIPTS", (*validation.TRANSFORM_SCRIPTS, "99_test_only.sql"))

    return _install


# ---- M3: blocking reconciliation failures ------------------------------------------------


def test_b02_failure_rolls_back_and_records_failed(tmp_path, extract, extra_transform, db):
    # A clean (valid) record that is ALSO listed as rejected: B02 must fail.
    extra_transform(
        "INSERT INTO audit.rejected_rows (batch_id, source_record_no, rule_code, column_name, raw_value, message) "
        "VALUES (%(batch_id)s, 1, 'R13', 'test_b02', NULL, 'test-only: clean record also rejected');"
    )
    result = extract(write_csv(tmp_path / "b02.csv", valid_rows(30)))
    assert (result.status, result.failure_kind, result.exit_code) == ("FAILED", "BLOCKING", 3)
    assert result.message.startswith("Blocking check(s) failed: B02;")
    row = batch_row(db, result.batch_id)
    assert row["status"] == "FAILED" and row["error_message"].startswith("Blocking check(s) failed: B02;")
    assert row["rows_read"] == 30
    assert rows_left(db, result.batch_id) == NOTHING_STAGED  # 30 clean rows existed before the rollback
    checks = dq(db, result.batch_id)
    assert len(checks) == 33
    assert checks["B02"][:2] == ("FAIL", 1)
    assert checks["B02"][2] == {"rows_staged": 30, "rows_valid": 30, "rows_rejected": 1, "valid_and_rejected": 1}
    assert {code: checks[code][0] for code in ("B01", "B03", "B04")} == {"B01": "PASS", "B03": "PASS", "B04": "PASS"}


def test_b04_failure_rolls_back_and_records_failed(tmp_path, extract, extra_transform, db):
    # One clean value no longer equals its raw value: B04 must fail on sales only.
    extra_transform(
        "UPDATE staging.stg_sales_clean SET sales = sales + 0.0001 "
        "WHERE batch_id = %(batch_id)s AND source_record_no = 1;"
    )
    result = extract(write_csv(tmp_path / "b04.csv", valid_rows(10)))
    assert (result.status, result.failure_kind, result.exit_code) == ("FAILED", "BLOCKING", 3)
    assert result.message.startswith("Blocking check(s) failed: B04;")
    row = batch_row(db, result.batch_id)
    assert row["status"] == "FAILED" and "B04" in row["error_message"]
    assert rows_left(db, result.batch_id) == NOTHING_STAGED
    checks = dq(db, result.batch_id)
    assert len(checks) == 33
    status, affected, details = checks["B04"]
    assert (status, affected) == ("FAIL", 1)
    assert details["sales_match"] is False
    assert (details["clean_sales"], details["raw_sales"]) == ("2619.6001", "2619.60")  # 10 x 261.96, +0.0001
    assert details["profit_match"] and details["quantity_match"] and details["orders_match"]
    assert checks["B02"][:2] == ("PASS", 0)


# ---- M3: warnings are recorded but do not block ----------------------------------------------


def _assert_success_with_warnings(db, result, expected: dict[str, tuple[str, int]]):
    assert (result.status, result.exit_code) == ("SUCCESS", 0)
    assert batch_row(db, result.batch_id)["status"] == "SUCCESS"
    checks = dq(db, result.batch_id)
    assert {code: checks[code][:2] for code in expected} == expected
    return checks


def test_w03_customer_with_several_names_or_segments(tmp_path, extract, db):
    rows = [
        make_row(1),
        make_row(2, customer_name="Claire Gute-Smith"),      # CG-12520: second name
        make_row(3, customer_id="AB-10000"),
        make_row(4, customer_id="AB-10000", segment="Corporate"),  # AB-10000: second segment
    ]
    result = extract(write_csv(tmp_path / "w03.csv", rows))
    checks = _assert_success_with_warnings(
        db, result, {"W03": ("WARN", 2), "W01": ("PASS", 0), "W04": ("PASS", 0), "W05": ("PASS", 0)}
    )
    assert checks["W03"][2] == {"customer_ids": ["AB-10000", "CG-12520"]}
    assert result.rows_valid == 4


def test_w04_product_in_several_categories(tmp_path, extract, db):
    rows = [make_row(1), make_row(2, category="Technology", sub_category="Phones")]
    result = extract(write_csv(tmp_path / "w04.csv", rows))
    checks = _assert_success_with_warnings(
        db, result, {"W04": ("WARN", 1), "W02": ("PASS", 0), "W03": ("PASS", 0), "W05": ("PASS", 0)}
    )
    assert checks["W04"][2] == {"products": [["FUR-BO-10001798", "Bush Somerset Collection Bookcase"]]}
    assert result.rows_valid == 2


def test_w05_city_in_several_regions(tmp_path, extract, db):
    rows = [make_row(1), make_row(2, region="West")]
    result = extract(write_csv(tmp_path / "w05.csv", rows))
    checks = _assert_success_with_warnings(
        db, result, {"W05": ("WARN", 1), "W03": ("PASS", 0), "W04": ("PASS", 0)}
    )
    assert checks["W05"][2] == {"cities": [["United States", "Kentucky", "Henderson"]]}
    assert result.rows_valid == 2


# ---- M1: unexpected errors outside the work transaction -----------------------------------


@pytest.mark.parametrize(
    ("target", "error"),
    [
        ("scan_header", RuntimeError("header re-read failed")),
        ("run_file_checks", PermissionError(13, "Permission denied (file locked)")),
    ],
)
def test_unexpected_error_after_batch_created_marks_failed(tmp_path, extract, db, monkeypatch, target, error):
    def boom(*args, **kwargs):
        raise error

    monkeypatch.setattr(extract_stage, target, boom)
    result = extract(write_csv(tmp_path / f"{target}.csv", valid_rows(3)))
    assert (result.status, result.failure_kind, result.exit_code) == ("FAILED", "UNEXPECTED", 4)
    assert type(error).__name__ in result.message
    row = batch_row(db, result.batch_id)
    assert row["status"] == "FAILED"
    assert row["error_message"].startswith(f"Unexpected error: {type(error).__name__}:")
    assert rows_left(db, result.batch_id) == NOTHING_STAGED


def test_failed_failure_recording_keeps_both_errors(tmp_path, extract, db, monkeypatch):
    real_finish = batch_log.finish_batch

    def transforms_fail(conn, batch_id):
        raise RuntimeError("boom in transforms")

    def finish_fails_for_failed(conn, batch_id, status, **kwargs):
        if status == "FAILED":
            raise psycopg.OperationalError("simulated lost control connection")
        return real_finish(conn, batch_id, status, **kwargs)

    monkeypatch.setattr(validation, "run_transforms", transforms_fail)
    monkeypatch.setattr(batch_log, "finish_batch", finish_fails_for_failed)
    result = extract(write_csv(tmp_path / "rec.csv", valid_rows(3)))
    assert (result.status, result.failure_kind, result.exit_code) == ("FAILED", "UNEXPECTED", 4)
    assert "RuntimeError: boom in transforms" in result.message  # original error kept
    assert "recording the failure also failed: OperationalError: simulated lost control connection" in result.message
    assert batch_row(db, result.batch_id)["status"] == "RUNNING"  # honestly not recorded ...
    assert rows_left(db, result.batch_id) == NOTHING_STAGED

    monkeypatch.undo()  # ... and the next run recovers it as abandoned
    later = extract(write_csv(tmp_path / "rec_next.csv", valid_rows(2, start=50)))
    assert later.status == "SUCCESS"
    row = batch_row(db, result.batch_id)
    assert row["status"] == "FAILED" and row["error_message"].startswith("Abandoned")


def test_post_commit_logging_error_keeps_success(tmp_path, extract, db, monkeypatch):
    def broken_logging(results):
        raise OSError("log disk full")

    monkeypatch.setattr(extract_stage, "_log_results", broken_logging)
    result = extract(write_csv(tmp_path / "post.csv", valid_rows(4)))
    assert (result.status, result.exit_code) == ("SUCCESS", 0)
    assert batch_row(db, result.batch_id)["status"] == "SUCCESS"
    assert len(dq(db, result.batch_id)) == 33


# ---- M2: safe status transitions ---------------------------------------------------------


def test_finish_batch_only_finalises_running_batches(db, batch_registry):
    batch_id = batch_log.start_batch(db, SOURCE_NAME, "tests/m2.csv", None, None)
    batch_registry.append(batch_id)
    assert batch_log.finish_batch(db, batch_id, "FAILED", error_message="first writer") is True
    assert batch_log.finish_batch(db, batch_id, "SUCCESS", rows_read=1) is False
    assert batch_log.finish_batch(db, batch_id, "SKIPPED", error_message="late") is False
    row = batch_row(db, batch_id)
    assert (row["status"], row["error_message"], row["rows_read"]) == ("FAILED", "first writer", None)


def test_batch_declared_abandoned_mid_run_cannot_commit_success(tmp_path, extract, initialised_test_db, db,
                                                                monkeypatch):
    """Lock-loss race: another run marks this batch abandoned before it commits."""
    real_checks = validation.run_quality_checks
    marked: list[int] = []

    def checks_then_other_run_declares_abandoned(conn, batch_id, rows_read, max_reject_pct):
        results = real_checks(conn, batch_id, rows_read, max_reject_pct)
        with get_connection(initialised_test_db, autocommit=True) as other:
            other.execute("SET lock_timeout = '5s'")  # must not wait for the work transaction
            marked.extend(batch_log.mark_abandoned(other, SOURCE_NAME))
        return results

    monkeypatch.setattr(validation, "run_quality_checks", checks_then_other_run_declares_abandoned)
    result = extract(write_csv(tmp_path / "race.csv", valid_rows(5)))
    assert result.batch_id in marked
    assert (result.status, result.failure_kind, result.exit_code) == ("FAILED", "UNEXPECTED", 4)
    assert "no longer RUNNING" in result.message and "SUCCESS was not committed" in result.message
    row = batch_row(db, result.batch_id)
    assert row["status"] == "FAILED" and row["error_message"].startswith("Abandoned")  # not overwritten
    assert rows_left(db, result.batch_id) == NOTHING_STAGED
    assert dq(db, result.batch_id) == {}  # nothing of the work transaction was committed
