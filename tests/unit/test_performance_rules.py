"""Unit tests for the Phase 9 performance optimizations (no database).

They pin where and how planner statistics are refreshed, that JIT is disabled
only for the reconciliation transaction, and that the parse helpers are
declared so PostgreSQL can inline them.
"""
from __future__ import annotations

import re

from src.database import schema_spec as spec
from src.database.config import PROJECT_ROOT
from src.etl import reconcile_warehouse as rw
from src.etl import validation, warehouse_loader

SRC = PROJECT_ROOT / "src"


def _source(*parts: str) -> str:
    text = SRC.joinpath(*parts).read_text(encoding="utf-8")
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


def _columns(table: str) -> set[str]:
    schema, name = table.split(".")
    specs = spec.TABLE_COLUMNS[name] if schema == "warehouse" else spec.ETL_TABLE_COLUMNS[table]
    return {c.name for c in specs}


def test_extraction_refresh_is_one_non_blocking_analyze_of_the_staging_key_columns():
    assert list(validation.STAGING_STATISTICS_COLUMNS) == [
        "staging.stg_sales_raw", "staging.stg_sales_clean", "audit.rejected_rows"]
    for table, columns in validation.STAGING_STATISTICS_COLUMNS.items():
        assert columns and set(columns) <= _columns(table), table
        assert "batch_id" in columns and "source_record_no" in columns  # what the batch checks filter and join on
    statement = validation.REFRESH_STAGING_STATISTICS
    assert statement.startswith("ANALYZE (SKIP_LOCKED) ") and statement.count("ANALYZE") == 1
    assert "VACUUM" not in statement and ";" not in statement


def test_extraction_refreshes_after_the_transforms_and_before_every_check():
    code = _source("etl", "extract_stage.py")
    order = [code.index(call) for call in ("staging_loader.copy_raw_records(work", "validation.run_transforms(work",
                                           "validation.refresh_statistics(work)", "validation.rule_results(work",
                                           "validation.run_quality_checks(work", "batch_log.finish_batch(work")]
    assert order == sorted(order) and code.count("refresh_statistics(") == 1


def test_load_refresh_is_one_non_blocking_analyze_of_the_five_written_tables():
    assert list(warehouse_loader.WAREHOUSE_STATISTICS_COLUMNS) == [
        "warehouse.fact_sales", "warehouse.dim_customer", "warehouse.dim_product", "warehouse.dim_location",
        "warehouse.dim_ship_mode"]
    facts = warehouse_loader.WAREHOUSE_STATISTICS_COLUMNS["warehouse.fact_sales"]
    assert set(facts) <= _columns("warehouse.fact_sales")
    assert {"batch_id", "source_row_id", "customer_key", "product_key", "location_key", "ship_mode_key"} <= set(facts)
    statement = warehouse_loader.REFRESH_WAREHOUSE_STATISTICS
    assert statement.startswith("ANALYZE (SKIP_LOCKED) ") and statement.count("ANALYZE") == 1
    for table in ("warehouse.dim_customer", "warehouse.dim_product", "warehouse.dim_location",
                  "warehouse.dim_ship_mode"):
        assert re.search(rf"{re.escape(table)}(,|$)", statement), table  # every column of the small dimensions


def test_load_refreshes_after_the_fact_upsert_and_before_the_post_load_checks():
    code = _source("etl", "load_warehouse.py")
    apply = code[code.index("def _apply_batch("):code.index("def _record_load_failure(")]
    order = [apply.index(call) for call in ("warehouse_loader.upsert_dimensions(work", "warehouse_loader.upsert_facts(",
                                            "warehouse_loader.refresh_statistics(work)", "load_spec.POST_CHECKS",
                                            "warehouse_loader.advance_watermark(work", "load_log.finish_load(")]
    assert order == sorted(order) and code.count("refresh_statistics(") == 1


def test_jit_is_disabled_only_for_the_reconciliation_transaction():
    assert rw.DISABLE_JIT == "SET LOCAL jit = off"
    code = _source("etl", "reconcile_warehouse.py")
    run = code[code.index("def run_reconciliation("):code.index("def _clean(")]
    assert run.index("conn.read_only = True") < run.index("conn.execute(DISABLE_JIT)") < run.index("_run_checks(")
    project = "\n".join(_source(*p.relative_to(SRC).parts) for p in SRC.rglob("*.py"))
    assert "ALTER SYSTEM" not in project and not re.search(r"SET\s+(SESSION\s+)?jit", project, re.IGNORECASE)


def test_parse_helpers_are_declared_inlinable():
    ddl = (PROJECT_ROOT / "sql" / "ddl" / "staging" / "02_v_stg_sales_raw_fields.sql").read_text(encoding="utf-8")
    code = "\n".join(line.split("--", 1)[0] for line in ddl.splitlines())
    headers = re.findall(r"CREATE OR REPLACE FUNCTION (staging\.\w+)\(value text\)\s*RETURNS \w+\s*(LANGUAGE [^\n]+)",
                         code)
    assert sorted(name for name, _ in headers) == sorted(spec.ETL_FUNCTIONS)
    assert {attributes.strip() for _, attributes in headers} == {"LANGUAGE sql IMMUTABLE PARALLEL SAFE"}
    assert not re.search(r"\bSTRICT\b", re.sub(r"'[^']*'", "''", code))  # (COMMENT strings may say "Strict M/D/YYYY")
    assert spec.ETL_FUNCTION_ATTRIBUTES == {name: ("IMMUTABLE", False) for name in spec.ETL_FUNCTIONS}
