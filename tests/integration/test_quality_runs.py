"""Phase 8 integration tests: audit.quality_run (P8-05) and verify_quality (D7).

Step 1 covers the table, its constraints and the schema verification. Every
test uses ``rollback_conn``: nothing is ever committed to the test database.
"""

from __future__ import annotations

from datetime import timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb

from src.database.verify_schema import verify_etl, verify_load, verify_quality, verify_warehouse

pytestmark = pytest.mark.integration

FINGERPRINT = "a" * 64
TABLES = {"facts": "b" * 64, "dim_date": "c" * 64}
COLUMNS = (
    "source_name", "snapshot_started_at", "checks_finished_at", "expect_baseline", "passed", "exit_code",
    "read_only_verified", "success_load_count", "max_success_load_id", "db_snapshot", "fingerprint_version",
    "observed_fingerprint", "fingerprint_tables", "results", "h14_status", "h14_outcome", "compared_baseline_id",
)


def h14_entry(*, status="PASS", outcome="no_trusted_baseline", fingerprint=FINGERPRINT, version="sha256-v1",
              tables=None, success_load_count=0, max_success_load_id=None, compared_baseline_id=None,
              drop_key: str | None = None) -> dict:
    details = {
        "outcome": outcome, "fingerprint": fingerprint, "fingerprint_version": version,
        "fingerprint_tables": TABLES if tables is None else tables, "success_load_count": success_load_count,
        "max_success_load_id": max_success_load_id, "compared_baseline_id": compared_baseline_id,
    }
    if drop_key:
        details.pop(drop_key)
    return {"name": "Unexpected warehouse changes", "severity": "BLOCKING", "status": status,
            "affected_count": 0 if status == "PASS" else 1, "details": details}


def run_row(conn, **overrides) -> dict:
    """A consistent quality_run row (passed, no baseline yet); overrides may break it on purpose."""
    now = conn.execute("SELECT now()").fetchone()[0]
    row = {
        "source_name": "zz_quality_test", "snapshot_started_at": now - timedelta(seconds=2),
        "checks_finished_at": now - timedelta(seconds=1), "expect_baseline": False, "passed": True,
        "exit_code": 0, "read_only_verified": True, "success_load_count": 0, "max_success_load_id": None,
        "db_snapshot": "1000:1000:", "fingerprint_version": "sha256-v1", "observed_fingerprint": FINGERPRINT,
        "fingerprint_tables": TABLES, "results": {"H14": h14_entry()}, "h14_status": "PASS",
        "h14_outcome": "no_trusted_baseline", "compared_baseline_id": None,
    }
    row.update(overrides)
    return row


def insert_run(conn, row: dict) -> int:
    values = [Jsonb(row[c]) if c in ("fingerprint_tables", "results") else row[c] for c in COLUMNS]
    return conn.execute(
        f"INSERT INTO audit.quality_run ({', '.join(COLUMNS)}) VALUES ({', '.join(['%s'] * len(COLUMNS))}) "
        "RETURNING run_id", values,
    ).fetchone()[0]


def violated(conn, row: dict) -> str:
    with pytest.raises(psycopg.errors.IntegrityError) as excinfo, conn.transaction():
        insert_run(conn, row)
    return excinfo.value.diag.constraint_name


# ---------------------------------------------------------------------------
# schema verification
# ---------------------------------------------------------------------------


def test_all_groups_verify_cleanly_with_the_quality_objects_present(rollback_conn):
    conn = rollback_conn
    assert verify_quality(conn) == []
    # the other groups ignore the quality objects (no "unexpected table/constraint")
    assert verify_warehouse(conn) == [] and verify_etl(conn) == [] and verify_load(conn) == []


@pytest.mark.parametrize(("statement", "fragment"), [
    ("ALTER TABLE audit.quality_run RENAME COLUMN h14_outcome TO outcome",
     "audit.quality_run: missing column h14_outcome"),
    ("ALTER TABLE audit.quality_run ADD COLUMN note text", "audit.quality_run: unexpected column note"),
    # a column the history view (Step 9) does not use: PostgreSQL refuses type changes of view columns
    ("ALTER TABLE audit.quality_baseline ALTER COLUMN created_at TYPE timestamp",
     "quality_baseline.created_at: type"),
    ("ALTER VIEW audit.v_quality_check_history RENAME COLUMN check_status TO status",
     "view audit.v_quality_check_history: found"),
    ("DROP VIEW audit.v_quality_check_history", "missing view audit.v_quality_check_history"),
    ("ALTER TABLE audit.quality_run RENAME CONSTRAINT ck_quality_run_times TO ck_other",
     "missing constraint audit.quality_run.ck_quality_run_times"),
    ("ALTER TABLE audit.quality_baseline RENAME CONSTRAINT fk_quality_baseline_run TO fk_other",
     "missing foreign key fk_quality_baseline_run"),
    ("ALTER INDEX audit.ix_quality_run_source_snapshot RENAME TO ix_other",
     "missing index ix_quality_run_source_snapshot"),
])
def test_verify_quality_detects_drift(rollback_conn, statement, fragment):
    rollback_conn.execute(statement)
    problems = verify_quality(rollback_conn)
    assert any(fragment in p for p in problems), problems
    assert verify_etl(rollback_conn) == [] and verify_load(rollback_conn) == []


# ---------------------------------------------------------------------------
# audit.quality_run constraints
# ---------------------------------------------------------------------------


def test_consistent_run_row_is_accepted_with_defaults(rollback_conn):
    conn = rollback_conn
    run_id = insert_run(conn, run_row(conn))
    recorded_at, now = conn.execute(
        "SELECT recorded_at, now() FROM audit.quality_run WHERE run_id = %s", (run_id,)).fetchone()
    assert run_id > 0 and recorded_at == now
    failed = run_row(conn, passed=False, exit_code=3, read_only_verified=False)  # a failed run is recordable
    assert insert_run(conn, failed) > run_id


def test_failed_h14_run_with_a_load_reference_is_accepted(rollback_conn):
    conn = rollback_conn
    h14 = h14_entry(status="FAIL", outcome="changed_since_trusted_baseline", success_load_count=3,
                    max_success_load_id=42, compared_baseline_id=7)
    row = run_row(conn, passed=False, exit_code=3, success_load_count=3, max_success_load_id=42,
                  results={"H14": h14}, h14_status="FAIL", h14_outcome="changed_since_trusted_baseline",
                  compared_baseline_id=7)
    assert insert_run(conn, row) > 0


@pytest.mark.parametrize(("overrides", "constraint"), [
    ({"exit_code": 4, "passed": False}, "ck_quality_run_exit_code"),
    ({"exit_code": 3}, "ck_quality_run_passed"),
    ({"read_only_verified": False}, "ck_quality_run_passed"),
    ({"source_name": "  "}, "ck_quality_run_source"),
    ({"db_snapshot": "not-a-snapshot"}, "ck_quality_run_snapshot"),
])
def test_run_constraint_violations(rollback_conn, overrides, constraint):
    assert violated(rollback_conn, run_row(rollback_conn, **overrides)) == constraint


def test_times_must_be_in_order(rollback_conn):
    conn = rollback_conn
    row = run_row(conn)
    row["checks_finished_at"] = row["snapshot_started_at"] - timedelta(seconds=1)
    assert violated(conn, row) == "ck_quality_run_times"


def test_load_reference_must_be_consistent(rollback_conn):
    conn = rollback_conn
    h14 = h14_entry(success_load_count=2)
    row = run_row(conn, success_load_count=2, results={"H14": h14})  # count without a max load id
    assert violated(conn, row) == "ck_quality_run_loads"


def test_fingerprint_must_be_sha256_hex(rollback_conn):
    conn = rollback_conn
    row = run_row(conn, observed_fingerprint="XYZ", results={"H14": h14_entry(fingerprint="XYZ")})
    assert violated(conn, row) == "ck_quality_run_fingerprint"


def test_results_must_contain_h14(rollback_conn):
    conn = rollback_conn
    # both checks reject it (no H14 entry, and the columns no longer equal the JSON); PostgreSQL names one
    assert violated(conn, run_row(conn, results={"H01": {"status": "PASS"}})) in {
        "ck_quality_run_results", "ck_quality_run_h14_values"}


def test_h14_status_must_match_its_outcome_and_the_run(rollback_conn):
    conn = rollback_conn
    wrong_status = run_row(conn, passed=False, exit_code=3, h14_status="FAIL",
                           results={"H14": h14_entry(status="FAIL")})  # outcome still no_trusted_baseline
    assert violated(conn, wrong_status) == "ck_quality_run_h14"
    failed_h14_but_passed = run_row(conn, h14_status="FAIL", h14_outcome="invariant_changed",
                                    results={"H14": h14_entry(status="FAIL", outcome="invariant_changed")})
    assert violated(conn, failed_h14_but_passed) == "ck_quality_run_h14"


@pytest.mark.parametrize(("overrides", "h14"), [
    ({"observed_fingerprint": "d" * 64}, {}),
    ({"compared_baseline_id": 5}, {}),
    ({}, {"tables": {"facts": "e" * 64}}),
    ({}, {"version": "sha256-v2"}),
    ({}, {"drop_key": "fingerprint"}),        # a missing key must not pass silently
    ({}, {"drop_key": "success_load_count"}),
])
def test_columns_must_equal_the_h14_json(rollback_conn, overrides, h14):
    conn = rollback_conn
    row = run_row(conn, results={"H14": h14_entry(**h14)}, **overrides)
    assert violated(conn, row) == "ck_quality_run_h14_values"
