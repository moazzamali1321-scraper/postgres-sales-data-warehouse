"""Phase 8 integration tests: audit.quality_baseline (P8-06, D3).

Step 1 covers the table and its database-enforced rules:
  * a baseline can only copy the exact values of an existing run (composite FK);
  * 'automatic' only for a passed run, 'accepted' only for a run whose H14 failed;
  * acceptance fields are required exactly for 'accepted'.
Every test uses ``rollback_conn``: nothing is ever committed.
"""

from __future__ import annotations

import psycopg
import pytest
from psycopg.types.json import Jsonb

from tests.integration.test_quality_runs import TABLES, h14_entry, insert_run, run_row

pytestmark = pytest.mark.integration

COPIED = ("run_id", "source_name", "effective_snapshot_at", "fingerprint_version", "fingerprint",
          "fingerprint_tables", "success_load_count", "run_passed", "run_h14_status")
ACCEPTANCE = ("accepted_by", "accepted_db_user", "reason", "accepted_at")


def passed_run(conn) -> dict:
    row = run_row(conn)
    row["run_id"] = insert_run(conn, row)
    return row


def failed_h14_run(conn) -> dict:
    h14 = h14_entry(status="FAIL", outcome="changed_since_trusted_baseline")
    row = run_row(conn, passed=False, exit_code=3, results={"H14": h14}, h14_status="FAIL",
                  h14_outcome="changed_since_trusted_baseline")
    row["run_id"] = insert_run(conn, row)
    return row


def baseline_from(run: dict, kind: str, **overrides) -> dict:
    values = {
        "run_id": run["run_id"], "source_name": run["source_name"],
        "effective_snapshot_at": run["snapshot_started_at"], "fingerprint_version": run["fingerprint_version"],
        "fingerprint": run["observed_fingerprint"], "fingerprint_tables": run["fingerprint_tables"],
        "success_load_count": run["success_load_count"], "run_passed": run["passed"],
        "run_h14_status": run["h14_status"], "kind": kind,
        "accepted_by": None, "accepted_db_user": None, "reason": None, "accepted_at": None,
    }
    if kind == "accepted":
        values.update(accepted_by="Umar", accepted_db_user="dwh_cloud", reason="Manual correction of a typo",
                      accepted_at=run["checks_finished_at"])
    values.update(overrides)
    return values


def insert_baseline(conn, values: dict) -> int:
    columns = (*COPIED, "kind", *ACCEPTANCE)
    params = [Jsonb(values[c]) if c == "fingerprint_tables" else values[c] for c in columns]
    return conn.execute(
        f"INSERT INTO audit.quality_baseline ({', '.join(columns)}) "
        f"VALUES ({', '.join(['%s'] * len(columns))}) RETURNING baseline_id", params,
    ).fetchone()[0]


def violated(conn, values: dict) -> str:
    with pytest.raises(psycopg.errors.IntegrityError) as excinfo, conn.transaction():
        insert_baseline(conn, values)
    return excinfo.value.diag.constraint_name


def test_automatic_baseline_from_a_passed_run(rollback_conn):
    conn = rollback_conn
    baseline_id = insert_baseline(conn, baseline_from(passed_run(conn), "automatic"))
    created_at, now = conn.execute(
        "SELECT created_at, now() FROM audit.quality_baseline WHERE baseline_id = %s", (baseline_id,)).fetchone()
    assert baseline_id > 0 and created_at == now


def test_accepted_baseline_from_a_run_whose_h14_failed(rollback_conn):
    conn = rollback_conn
    assert insert_baseline(conn, baseline_from(failed_h14_run(conn), "accepted")) > 0


def test_no_automatic_baseline_from_a_failed_run(rollback_conn):
    conn = rollback_conn
    assert violated(conn, baseline_from(failed_h14_run(conn), "automatic")) == "ck_quality_baseline_kind_run"
    other_failure = run_row(conn, passed=False, exit_code=3)  # H14 passed, another check failed
    other_failure["run_id"] = insert_run(conn, other_failure)
    assert violated(conn, baseline_from(other_failure, "automatic")) == "ck_quality_baseline_kind_run"


def test_acceptance_only_for_a_run_whose_h14_failed(rollback_conn):
    conn = rollback_conn
    assert violated(conn, baseline_from(passed_run(conn), "accepted")) == "ck_quality_baseline_kind_run"
    other_failure = run_row(conn, passed=False, exit_code=3)
    other_failure["run_id"] = insert_run(conn, other_failure)
    assert violated(conn, baseline_from(other_failure, "accepted")) == "ck_quality_baseline_kind_run"


@pytest.mark.parametrize("missing", ["reason", "accepted_by", "accepted_db_user", "accepted_at"])
def test_acceptance_needs_every_audit_field(rollback_conn, missing):
    conn = rollback_conn
    values = baseline_from(failed_h14_run(conn), "accepted", **{missing: None})
    assert violated(conn, values) == "ck_quality_baseline_acceptance"


def test_blank_reason_is_not_an_acceptance(rollback_conn):
    conn = rollback_conn
    values = baseline_from(failed_h14_run(conn), "accepted", reason="   ")
    assert violated(conn, values) == "ck_quality_baseline_acceptance"


def test_automatic_baseline_carries_no_acceptance_fields(rollback_conn):
    conn = rollback_conn
    values = baseline_from(passed_run(conn), "automatic", reason="should not be here")
    assert violated(conn, values) == "ck_quality_baseline_acceptance"


def test_unknown_kind_is_rejected(rollback_conn):
    conn = rollback_conn
    assert violated(conn, baseline_from(passed_run(conn), "manual")) == "ck_quality_baseline_kind"


@pytest.mark.parametrize(("column", "value"), [
    ("fingerprint", "f" * 64),
    ("fingerprint_tables", {**TABLES, "facts": "0" * 64}),
    ("source_name", "zz_other_source"),
    ("success_load_count", 99),
    ("fingerprint_version", "sha256-v9"),
    ("run_passed", False),          # a copy cannot claim a different run outcome
    ("run_h14_status", "FAIL"),
    ("run_id", 999_999_999),        # no such run
])
def test_copied_values_must_equal_the_run(rollback_conn, column, value):
    conn = rollback_conn
    run = passed_run(conn)
    values = baseline_from(run, "automatic", **{column: value})
    if column in ("run_passed", "run_h14_status"):
        # keep the kind/outcome rule satisfied so that only the foreign key can fail
        values.update(kind="accepted", run_passed=False, run_h14_status="FAIL",
                      **{k: v for k, v in baseline_from(run, "accepted").items() if k in ACCEPTANCE})
    assert violated(conn, values) == "fk_quality_baseline_run"


def test_effective_time_must_be_the_run_snapshot_time(rollback_conn):
    conn = rollback_conn
    run = passed_run(conn)
    values = baseline_from(run, "automatic", effective_snapshot_at=run["checks_finished_at"])
    assert violated(conn, values) == "fk_quality_baseline_run"
