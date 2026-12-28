"""Unit tests for Phase 7: audit timestamps (P7-01) and the incremental-load audit view (P7-02).

No database is used: SQL is checked as text, and the audit writers are called
with a fake connection that records the statements they send.
"""

from __future__ import annotations

import re

import pytest

from src.database import init_db
from src.database import schema_spec as spec
from src.etl import load_log, load_spec
from src.etl.load_checks import LoadCheckResult

VIEW_SCRIPT = init_db.PROJECT_ROOT / "sql" / "ddl" / "load" / "05_v_incremental_load_audit.sql"
VIEW_NAME = "audit.v_incremental_load_audit"


def strip_comments(text: str) -> str:
    return "\n".join(line.split("--", 1)[0] for line in text.splitlines())


def read_load(name: str) -> str:
    return strip_comments((load_spec.LOAD_DIR / name).read_text(encoding="utf-8"))


class RecordingConn:
    """Fake connection: records every statement; ``cursor()`` records executemany."""

    def __init__(self) -> None:
        self.statements: list[str] = []

    def execute(self, query, params=None):
        self.statements.append(query)
        return type("Cur", (), {"rowcount": 1})()

    def cursor(self):
        conn = self

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def executemany(self, query, rows):
                conn.statements.append(query)

        return Cursor()


# ---------------------------------------------------------------------------
# P7-01: audit timestamps use clock_timestamp(); business timestamps keep now()
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["SUCCESS", "FAILED"])
def test_finish_load_records_the_actual_time(status):
    conn = RecordingConn()
    assert load_log.finish_load(conn, 7, status, facts={"insert": 1}) is True
    [query] = conn.statements
    assert "finished_at = clock_timestamp()" in query and "updated_at = clock_timestamp()" in query
    assert "now()" not in query
    assert "WHERE load_id = %s AND status = 'RUNNING'" in query  # still conditional on RUNNING


def test_check_results_record_the_actual_time():
    conn = RecordingConn()
    result = LoadCheckResult("L01", 0)
    load_log.insert_check_results(conn, 7, [result])
    [query] = conn.statements
    assert re.search(r"\(load_id, check_code, .*details, checked_at\)", query)
    assert query.rstrip().endswith("clock_timestamp())")
    assert "now()" not in query


def test_no_check_results_sends_nothing():
    conn = RecordingConn()
    load_log.insert_check_results(conn, 7, [])
    assert conn.statements == []


def test_watermark_advance_records_the_actual_time_and_stays_conditional():
    text = read_load(load_spec.ADVANCE_WATERMARK_SCRIPT)
    assert re.search(r"updated_at\s*=\s*clock_timestamp\(\)", text)
    assert "now()" not in text
    assert "COALESCE(last_loaded_batch_id, 0) < %(batch_id)s::bigint" in text
    assert "last_loaded_batch_id = %(batch_id)s::bigint" in text
    assert "GREATEST(last_order_date" in text


@pytest.mark.parametrize(
    "name",
    [
        "04_upsert_dim_customer.sql",
        "05_upsert_dim_product.sql",
        "06_upsert_dim_location.sql",
        "08_upsert_fact_sales.sql",
    ],
)
def test_fact_and_dimension_timestamps_keep_transaction_time(name):
    """L07 lineage compares fact/dimension updated_at with the load transaction time."""
    text = read_load(name)
    assert re.search(r"updated_at\s*=\s*now\(\)", text)
    assert "clock_timestamp" not in text


def test_abandoned_loads_are_unchanged():
    class Conn(RecordingConn):
        def execute(self, query, params=None):
            self.statements.append(query)
            return type("Cur", (), {"fetchall": lambda _self: []})()

    conn = Conn()
    assert load_log.mark_abandoned_loads(conn, "superstore") == []
    assert "finished_at = now()" in conn.statements[0]  # control connection (autocommit): now() is exact


# ---------------------------------------------------------------------------
# P7-02: the view script and its registration
# ---------------------------------------------------------------------------


def test_view_script_is_registered_last_in_the_load_ddl():
    assert init_db.LOAD_DDL_SCRIPTS[-1] == VIEW_SCRIPT and VIEW_SCRIPT.is_file()


def test_view_script_only_creates_the_view():
    code = strip_comments(VIEW_SCRIPT.read_text(encoding="utf-8")).upper()
    assert "BEGIN;" in code and "COMMIT;" in code
    assert re.findall(r"CREATE\s+(?:OR\s+REPLACE\s+)?(\w+)", code) == ["VIEW"]
    assert "CREATE OR REPLACE VIEW AUDIT.V_INCREMENTAL_LOAD_AUDIT AS" in code
    for word in ("INSERT", "UPDATE", "ALTER", "DROP", "TRUNCATE", "DELETE", "GRANT", "MATERIALIZED"):
        assert not re.search(rf"\b{word}\b", code), word


def test_view_reads_only_existing_audit_and_staging_tables():
    code = strip_comments(VIEW_SCRIPT.read_text(encoding="utf-8"))
    tables = set(re.findall(r"\b(?:FROM|JOIN)\s+((?:audit|staging|warehouse)\.\w+)", code))
    assert tables == {
        "audit.batch_log", "audit.load_log", "audit.load_check_results", "audit.dq_results",
        "audit.watermark", "staging.stg_sales_clean",
    }


def test_view_grain_and_aggregation_rules():
    code = strip_comments(VIEW_SCRIPT.read_text(encoding="utf-8"))
    # grain: every batch, every load attempt
    assert "FROM audit.batch_log AS b" in code
    assert "LEFT JOIN audit.load_log   AS l  ON l.batch_id = b.batch_id" in code
    # check results are aggregated before the join, so they cannot multiply rows
    assert "FROM audit.load_check_results\n    GROUP BY load_id" in code
    assert "FROM audit.dq_results\n    GROUP BY batch_id" in code
    # the watermark history is rebuilt per source in load order
    assert code.count("PARTITION BY h.source_name ORDER BY h.load_id") == 2
    assert "ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING" in code
    # an inverted (pre-P7-01) completion time is not presented
    assert "CASE WHEN l.finished_at >= l.started_at THEN l.finished_at END AS load_finished_at" in code
    # the extraction finish time is not presented as accurate (outside P7 scope)
    assert "b.finished_at" not in code


def test_view_spec_lists_every_required_column_once():
    columns = spec.LOAD_VIEWS[VIEW_NAME]
    assert len(columns) == len(set(columns))
    required = {
        "source_name", "batch_id", "load_id", "source_file", "file_sha256", "load_status",
        "load_started_at", "load_finished_at", "rows_read", "rows_staged", "rows_valid", "rows_rejected",
        "facts_inserted", "facts_updated", "facts_unchanged", "facts_stale", "dimension_counts",
        "failed_check_codes", "warning_check_codes", "error_message", "watermark_advanced",
        "previous_watermark_batch_id", "new_watermark_batch_id", "previous_last_order_date",
        "new_last_order_date", "is_current_watermark_load",
    }
    assert required <= set(columns)


def test_view_spec_columns_match_the_script_aliases():
    """Every spec column is produced by the final SELECT, in spec order."""
    code = strip_comments(VIEW_SCRIPT.read_text(encoding="utf-8"))
    final = code[code.rindex("SELECT b.source_name"):code.index("FROM audit.batch_log AS b")]
    names = []
    for item in re.split(r",\s*\n", final.removeprefix("SELECT").strip()):
        alias = re.search(r"\bAS\s+(\w+)\s*$", item.strip())
        names.append(alias.group(1) if alias else item.strip().split(".")[-1])
    assert tuple(names) == spec.LOAD_VIEWS[VIEW_NAME]


def test_load_views_are_separate_from_etl_and_warehouse_views():
    assert set(spec.LOAD_VIEWS) == {VIEW_NAME}
    assert not set(spec.LOAD_VIEWS) & (set(spec.ETL_VIEWS) | set(spec.WAREHOUSE_VIEWS))
    assert all(name.startswith("audit.") for name in spec.LOAD_VIEWS)
