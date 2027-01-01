"""Phase 11 (G9): the read-only health check of the test database changes nothing."""

from __future__ import annotations

import pytest

from src.database import check_test_database
from src.database.connection import get_connection

pytestmark = pytest.mark.integration

STATE = ("SELECT (SELECT count(*) FROM audit.batch_log), (SELECT count(*) FROM staging.stg_sales_raw), "
         "(SELECT count(*) FROM warehouse.fact_sales), (SELECT count(*) FROM audit.load_log), "
         "(SELECT count(*) FROM audit.quality_run), (SELECT max(batch_id) FROM audit.batch_log)")


def test_health_check_reports_and_changes_nothing(initialised_test_db):
    with get_connection(initialised_test_db, autocommit=True) as conn:
        before = conn.execute(STATE).fetchone()
    report = check_test_database.check(initialised_test_db)
    assert report.exit_code in (check_test_database.EXIT_CLEAN, check_test_database.EXIT_REVIEW)
    assert report.schema_problems == []
    assert {"RUNNING batches", "test-source batches", "staging rows (raw)"} <= set(report.counts)
    with get_connection(initialised_test_db, autocommit=True) as conn:
        assert conn.execute(STATE).fetchone() == before


def test_health_check_finds_a_running_batch_without_touching_it(load_env):
    from tests.integration.load_helpers import manual_batch

    batch_id = manual_batch(load_env, status="RUNNING")
    report = check_test_database.check(load_env.config)
    assert report.exit_code == check_test_database.EXIT_REVIEW
    assert any("RUNNING batches" in finding for finding in report.findings)
    assert load_env.scalar("SELECT status FROM audit.batch_log WHERE batch_id = %s", (batch_id,)) == "RUNNING"
