"""Integration tests: real PostgreSQL, dedicated *_test database only."""

from __future__ import annotations

from dataclasses import replace

import pytest

from src.database.check_connection import (
    REQUIRED_SCHEMAS,
    fetch_current_database,
    fetch_server_version,
    fetch_server_version_num,
    find_schemas,
    run_checks,
)
from src.database.connection import DatabaseConnectionError, database_connection
from src.database.init_db import create_database_if_missing, initialise_database

pytestmark = pytest.mark.integration


def test_connects_and_reads_version(initialised_test_db):
    with database_connection(initialised_test_db) as conn:
        version = fetch_server_version(conn)
        version_num = fetch_server_version_num(conn)
    assert version.startswith("PostgreSQL ")
    assert version_num >= 140000, "Project target is PostgreSQL 14 or later"


def test_current_database_is_the_test_database(initialised_test_db):
    with database_connection(initialised_test_db) as conn:
        assert fetch_current_database(conn) == initialised_test_db.dbname


def test_all_three_schemas_exist(initialised_test_db):
    with database_connection(initialised_test_db) as conn:
        assert find_schemas(conn, REQUIRED_SCHEMAS) == sorted(REQUIRED_SCHEMAS)


def test_schemas_have_descriptions(initialised_test_db):
    with database_connection(initialised_test_db) as conn:
        rows = conn.execute(
            "SELECT nspname, obj_description(oid, 'pg_namespace') FROM pg_namespace "
            "WHERE nspname = ANY(%s)",
            (list(REQUIRED_SCHEMAS),),
        ).fetchall()
    assert len(rows) == 3 and all(description for _, description in rows)


def test_initialisation_is_rerunnable(initialised_test_db):
    assert create_database_if_missing(initialised_test_db) is False  # already exists
    initialise_database(initialised_test_db)  # second full run must not fail
    initialise_database(initialised_test_db)  # third, for good measure
    with database_connection(initialised_test_db) as conn:
        assert find_schemas(conn, REQUIRED_SCHEMAS) == sorted(REQUIRED_SCHEMAS)


def test_tables_per_schema_after_phase_5(initialised_test_db):
    """Phase 3 created the six star-schema tables in warehouse; Phase 4 (P4-10) adds
    two staging tables (raw, clean) and three audit tables (batch_log,
    rejected_rows, dq_results); Phase 5 adds three audit tables (load_log,
    load_check_results, watermark); Phase 8 adds two (quality_run,
    quality_baseline)."""
    with database_connection(initialised_test_db) as conn:
        rows = dict(
            conn.execute(
                "SELECT n.nspname, count(t.tablename) FROM pg_namespace n "
                "LEFT JOIN pg_tables t ON t.schemaname = n.nspname "
                "WHERE n.nspname = ANY(%s) GROUP BY n.nspname",
                (list(REQUIRED_SCHEMAS),),
            ).fetchall()
        )
    assert rows == {"staging": 2, "warehouse": 6, "audit": 8}


def test_run_checks_reports_success(initialised_test_db):
    result = run_checks(initialised_test_db)
    assert result.success
    assert result.current_database == initialised_test_db.dbname
    assert result.schemas_missing == []


def test_connection_closed_after_context(initialised_test_db):
    with database_connection(initialised_test_db) as conn:
        pass
    assert conn.closed


def test_failed_transaction_is_rolled_back(initialised_test_db):
    with pytest.raises(RuntimeError), database_connection(initialised_test_db) as conn:
        conn.execute("CREATE TEMP TABLE phase2_rollback_probe (id int)")
        raise RuntimeError("force rollback")
    assert conn.closed


def test_wrong_password_gives_clear_error_without_secret(initialised_test_db):
    bad = replace(initialised_test_db, password="Definitely-Wrong-Pw-987")
    try:
        with database_connection(bad):
            pass
    except DatabaseConnectionError as exc:
        message = str(exc)
    else:
        pytest.skip("Server does not enforce password authentication (e.g. 'trust'); nothing to test.")
    assert "Definitely-Wrong-Pw-987" not in message
    assert bad.safe_target in message


def test_unreachable_port_fails_fast(initialised_test_db):
    closed_port = replace(initialised_test_db, port=1, connect_timeout=3)
    with pytest.raises(DatabaseConnectionError, match="PostgreSQL is running|did not answer"):
        with database_connection(closed_port):
            pass
