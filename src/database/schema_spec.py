"""Expected structure of the ``warehouse`` star schema (single source of truth).

Used by :mod:`src.database.verify_schema` and the integration tests to compare
the live database with the approved Phase 3 design (docs/data_model.md).

Column types are written exactly as PostgreSQL's ``format_type()`` reports them.
"""

from __future__ import annotations

from dataclasses import dataclass

WAREHOUSE_SCHEMA = "warehouse"


@dataclass(frozen=True)
class ColumnSpec:
    """Expected definition of one column."""

    name: str
    data_type: str
    not_null: bool = True
    identity: bool = False  # GENERATED ALWAYS AS IDENTITY
    generated: bool = False  # GENERATED ALWAYS AS (...) STORED
    default: str | None = None  # e.g. "now()"


def _audit() -> list[ColumnSpec]:
    return [
        ColumnSpec("created_at", "timestamp with time zone", default="now()"),
        ColumnSpec("updated_at", "timestamp with time zone", default="now()"),
    ]


TABLE_COLUMNS: dict[str, list[ColumnSpec]] = {
    "dim_date": [
        ColumnSpec("date_key", "integer"),
        ColumnSpec("full_date", "date"),
        ColumnSpec("year", "smallint"),
        ColumnSpec("quarter", "smallint"),
        ColumnSpec("month", "smallint"),
        ColumnSpec("month_name", "character varying(10)"),
        ColumnSpec("year_month", "character(7)"),
        ColumnSpec("day_of_month", "smallint"),
        ColumnSpec("day_of_week", "smallint"),
        ColumnSpec("day_name", "character varying(10)"),
        ColumnSpec("iso_year", "smallint"),
        ColumnSpec("iso_week", "smallint"),
        ColumnSpec("is_weekend", "boolean"),
        *_audit(),
    ],
    "dim_customer": [
        ColumnSpec("customer_key", "integer", identity=True),
        ColumnSpec("customer_id", "character varying(20)"),
        ColumnSpec("customer_name", "character varying(100)"),
        ColumnSpec("segment", "character varying(20)"),
        *_audit(),
    ],
    "dim_product": [
        ColumnSpec("product_key", "integer", identity=True),
        ColumnSpec("product_id", "character varying(20)"),
        ColumnSpec("product_name", "character varying(255)"),
        ColumnSpec("category", "character varying(30)"),
        ColumnSpec("sub_category", "character varying(30)"),
        *_audit(),
    ],
    "dim_location": [
        ColumnSpec("location_key", "integer", identity=True),
        ColumnSpec("country", "character varying(50)"),
        ColumnSpec("region", "character varying(20)"),
        ColumnSpec("state", "character varying(50)"),
        ColumnSpec("city", "character varying(100)"),
        ColumnSpec("postal_code", "character(5)"),
        *_audit(),
    ],
    "dim_ship_mode": [
        ColumnSpec("ship_mode_key", "smallint", identity=True),
        ColumnSpec("ship_mode_name", "character varying(20)"),
        *_audit(),
    ],
    "fact_sales": [
        ColumnSpec("sales_key", "bigint", identity=True),
        ColumnSpec("source_row_id", "integer"),
        ColumnSpec("order_id", "character varying(20)"),
        ColumnSpec("order_date_key", "integer"),
        ColumnSpec("ship_date_key", "integer"),
        ColumnSpec("customer_key", "integer"),
        ColumnSpec("product_key", "integer"),
        ColumnSpec("location_key", "integer"),
        ColumnSpec("ship_mode_key", "smallint"),
        ColumnSpec("quantity", "integer"),
        ColumnSpec("sales_amount", "numeric(12,4)"),
        ColumnSpec("discount_rate", "numeric(5,4)"),
        ColumnSpec("profit_amount", "numeric(12,4)"),
        ColumnSpec("gross_sales_amount", "numeric(14,4)", not_null=False, generated=True),
        ColumnSpec("discount_amount", "numeric(14,4)", not_null=False, generated=True),
        ColumnSpec("cost_amount", "numeric(14,4)", not_null=False, generated=True),
        ColumnSpec("batch_id", "bigint", not_null=False),
        *_audit(),
    ],
}

EXPECTED_TABLES: tuple[str, ...] = tuple(TABLE_COLUMNS)

# Primary key (p), unique (u) and check (c) constraints by table and name.
# Foreign keys are listed separately with their target.
TABLE_CONSTRAINTS: dict[str, dict[str, str]] = {
    "dim_date": {
        "pk_dim_date": "p",
        "uq_dim_date_full_date": "u",
        "ck_dim_date_key_matches_date": "c",
        "ck_dim_date_year": "c",
        "ck_dim_date_quarter": "c",
        "ck_dim_date_month": "c",
        "ck_dim_date_year_month": "c",
        "ck_dim_date_day_of_month": "c",
        "ck_dim_date_day_of_week": "c",
        "ck_dim_date_iso_week": "c",
        "ck_dim_date_iso_year": "c",
        "ck_dim_date_is_weekend": "c",
    },
    "dim_customer": {
        "pk_dim_customer": "p",
        "uq_dim_customer_customer_id": "u",
        "ck_dim_customer_key": "c",
        "ck_dim_customer_segment": "c",
    },
    "dim_product": {
        "pk_dim_product": "p",
        "uq_dim_product_id_name": "u",
        "ck_dim_product_key": "c",
        "ck_dim_product_category": "c",
    },
    "dim_location": {
        "pk_dim_location": "p",
        "uq_dim_location_business_key": "u",
        "ck_dim_location_key": "c",
        "ck_dim_location_postal_code": "c",
        "ck_dim_location_region": "c",
    },
    "dim_ship_mode": {
        "pk_dim_ship_mode": "p",
        "uq_dim_ship_mode_name": "u",
        "ck_dim_ship_mode_key": "c",
        "ck_dim_ship_mode_name": "c",
    },
    "fact_sales": {
        "pk_fact_sales": "p",
        "uq_fact_sales_source_row_id": "u",
        "ck_fact_sales_key": "c",
        "ck_fact_sales_source_row_id": "c",
        "ck_fact_sales_quantity": "c",
        "ck_fact_sales_sales_amount": "c",
        "ck_fact_sales_discount_rate": "c",
        "ck_fact_sales_ship_after_order": "c",
    },
}

# Foreign keys on fact_sales: name -> (fact column, referenced table, referenced column)
FACT_FOREIGN_KEYS: dict[str, tuple[str, str, str]] = {
    "fk_fact_sales_order_date": ("order_date_key", "dim_date", "date_key"),
    "fk_fact_sales_ship_date": ("ship_date_key", "dim_date", "date_key"),
    "fk_fact_sales_customer": ("customer_key", "dim_customer", "customer_key"),
    "fk_fact_sales_product": ("product_key", "dim_product", "product_key"),
    "fk_fact_sales_location": ("location_key", "dim_location", "location_key"),
    "fk_fact_sales_ship_mode": ("ship_mode_key", "dim_ship_mode", "ship_mode_key"),
}

# Secondary (non-constraint) indexes: name -> (table, column)
SECONDARY_INDEXES: dict[str, tuple[str, str]] = {
    "ix_fact_sales_order_date_key": ("fact_sales", "order_date_key"),
    "ix_fact_sales_ship_date_key": ("fact_sales", "ship_date_key"),
    "ix_fact_sales_customer_key": ("fact_sales", "customer_key"),
    "ix_fact_sales_product_key": ("fact_sales", "product_key"),
    "ix_fact_sales_location_key": ("fact_sales", "location_key"),
    "ix_fact_sales_ship_mode_key": ("fact_sales", "ship_mode_key"),
    "ix_fact_sales_order_id": ("fact_sales", "order_id"),
}

# Phase 6 (P6-02): reporting views in the warehouse schema: "schema.view" -> columns in order
WAREHOUSE_VIEWS: dict[str, tuple[str, ...]] = {
    "warehouse.v_fact_sales_measures": (
        "sales_key", "source_row_id", "order_id", "order_date_key", "ship_date_key",
        "customer_key", "product_key", "location_key", "ship_mode_key",
        "quantity", "discount_rate", "gross_sales_amount", "discount_amount",
        "sales_amount", "cost_amount", "profit_amount", "unit_price_gross", "unit_price_net",
    ),
}

# Unknown members: table -> surrogate key column (each must have exactly one -1 row)
UNKNOWN_MEMBER_TABLES: dict[str, str] = {
    "dim_customer": "customer_key",
    "dim_product": "product_key",
    "dim_location": "location_key",
    "dim_ship_mode": "ship_mode_key",
}

DIM_DATE_FIRST = "2014-01-01"
DIM_DATE_LAST = "2018-12-31"
DIM_DATE_ROWS = 1826


# =============================================================================
# Phase 4: audit and staging objects. Keys are "schema.table".
# =============================================================================

_TS = "timestamp with time zone"

ETL_TABLE_COLUMNS: dict[str, list[ColumnSpec]] = {
    "audit.batch_log": [
        ColumnSpec("batch_id", "bigint", identity=True),
        ColumnSpec("source_name", "character varying(50)"),
        ColumnSpec("source_file", "text"),
        ColumnSpec("file_sha256", "character(64)", not_null=False),
        ColumnSpec("file_size_bytes", "bigint", not_null=False),
        ColumnSpec("source_header", "jsonb", not_null=False),
        ColumnSpec("status", "character varying(10)", default="'RUNNING'::character varying"),
        ColumnSpec("rows_read", "integer", not_null=False),
        ColumnSpec("rows_staged", "integer", not_null=False),
        ColumnSpec("rows_valid", "integer", not_null=False),
        ColumnSpec("rows_rejected", "integer", not_null=False),
        ColumnSpec("rows_inserted", "integer", not_null=False),
        ColumnSpec("rows_updated", "integer", not_null=False),
        ColumnSpec("rows_unchanged", "integer", not_null=False),
        ColumnSpec("error_message", "text", not_null=False),
        ColumnSpec("started_at", _TS, default="now()"),
        ColumnSpec("finished_at", _TS, not_null=False),
        ColumnSpec("updated_at", _TS, default="now()"),
    ],
    "staging.stg_sales_raw": [
        ColumnSpec("batch_id", "bigint"),
        ColumnSpec("source_record_no", "integer"),
        ColumnSpec("source_line_no", "integer"),
        ColumnSpec("raw_record", "jsonb"),
        ColumnSpec("field_count", "integer", not_null=False, generated=True),
        ColumnSpec("ingested_at", _TS, default="now()"),
    ],
    "staging.stg_sales_clean": [
        ColumnSpec("batch_id", "bigint"),
        ColumnSpec("source_record_no", "integer"),
        ColumnSpec("source_row_id", "integer"),
        ColumnSpec("order_id", "character varying(20)"),
        ColumnSpec("order_date", "date"),
        ColumnSpec("ship_date", "date"),
        ColumnSpec("ship_mode", "character varying(20)"),
        ColumnSpec("customer_id", "character varying(20)"),
        ColumnSpec("customer_name", "character varying(100)"),
        ColumnSpec("segment", "character varying(20)"),
        ColumnSpec("country", "character varying(50)"),
        ColumnSpec("city", "character varying(100)"),
        ColumnSpec("state", "character varying(50)"),
        ColumnSpec("postal_code", "character(5)"),
        ColumnSpec("region", "character varying(20)"),
        ColumnSpec("product_id", "character varying(20)"),
        ColumnSpec("category", "character varying(30)"),
        ColumnSpec("sub_category", "character varying(30)"),
        ColumnSpec("product_name", "character varying(255)"),
        ColumnSpec("sales", "numeric(12,4)"),
        ColumnSpec("quantity", "integer"),
        ColumnSpec("discount", "numeric(5,4)"),
        ColumnSpec("profit", "numeric(12,4)"),
        ColumnSpec("validated_at", _TS, default="now()"),
    ],
    "audit.rejected_rows": [
        ColumnSpec("rejected_row_id", "bigint", identity=True),
        ColumnSpec("batch_id", "bigint"),
        ColumnSpec("source_record_no", "integer"),
        ColumnSpec("rule_code", "character varying(10)"),
        ColumnSpec("column_name", "character varying(50)", not_null=False),
        ColumnSpec("raw_value", "text", not_null=False),
        ColumnSpec("message", "text"),
        ColumnSpec("rejected_at", _TS, default="now()"),
    ],
    "audit.dq_results": [
        ColumnSpec("dq_result_id", "bigint", identity=True),
        ColumnSpec("batch_id", "bigint"),
        ColumnSpec("check_code", "character varying(10)"),
        ColumnSpec("check_name", "character varying(200)"),
        ColumnSpec("severity", "character varying(10)"),
        ColumnSpec("status", "character varying(4)"),
        ColumnSpec("affected_count", "bigint", default="0"),
        ColumnSpec("details", "jsonb", not_null=False),
        ColumnSpec("checked_at", _TS, default="now()"),
    ],
}

ETL_TABLE_CONSTRAINTS: dict[str, dict[str, str]] = {
    "audit.batch_log": {
        "pk_batch_log": "p",
        "ck_batch_log_key": "c",
        "ck_batch_log_status": "c",
        "ck_batch_log_sha256": "c",
        "ck_batch_log_finished": "c",
        "ck_batch_log_counts": "c",
    },
    "staging.stg_sales_raw": {
        "pk_stg_sales_raw": "p",
        "ck_stg_sales_raw_is_array": "c",
        "ck_stg_sales_raw_record_no": "c",
        "ck_stg_sales_raw_line_no": "c",
    },
    "staging.stg_sales_clean": {
        "pk_stg_sales_clean": "p",
        "uq_stg_sales_clean_record": "u",
        "ck_stg_sales_clean_row_id": "c",
        "ck_stg_sales_clean_quantity": "c",
        "ck_stg_sales_clean_sales": "c",
        "ck_stg_sales_clean_discount": "c",
        "ck_stg_sales_clean_ship_after_order": "c",
        "ck_stg_sales_clean_postal_code": "c",
        "ck_stg_sales_clean_segment": "c",
        "ck_stg_sales_clean_region": "c",
        "ck_stg_sales_clean_category": "c",
        "ck_stg_sales_clean_ship_mode": "c",
    },
    "audit.rejected_rows": {
        "pk_rejected_rows": "p",
        "ck_rejected_rows_key": "c",
        "ck_rejected_rows_rule_code": "c",
        "uq_rejected_rows_rule": "u",
    },
    "audit.dq_results": {
        "pk_dq_results": "p",
        "ck_dq_results_key": "c",
        "uq_dq_results_check": "u",
        "ck_dq_results_check_code": "c",
        "ck_dq_results_severity": "c",
        "ck_dq_results_status": "c",
        "ck_dq_results_affected": "c",
    },
}

# name -> (table, columns, referenced table, referenced columns)
ETL_FOREIGN_KEYS: dict[str, tuple[str, tuple[str, ...], str, tuple[str, ...]]] = {
    "fk_stg_sales_raw_batch": ("staging.stg_sales_raw", ("batch_id",), "audit.batch_log", ("batch_id",)),
    "fk_stg_sales_clean_raw": (
        "staging.stg_sales_clean",
        ("batch_id", "source_record_no"),
        "staging.stg_sales_raw",
        ("batch_id", "source_record_no"),
    ),
    "fk_rejected_rows_raw": (
        "audit.rejected_rows",
        ("batch_id", "source_record_no"),
        "staging.stg_sales_raw",
        ("batch_id", "source_record_no"),
    ),
    "fk_dq_results_batch": ("audit.dq_results", ("batch_id",), "audit.batch_log", ("batch_id",)),
}

# Secondary indexes: name -> table
ETL_SECONDARY_INDEXES: dict[str, str] = {
    "ix_batch_log_sha256_status": "audit.batch_log",
}

STAGING_FIELD_COLUMNS: tuple[str, ...] = (
    "row_id", "order_id", "order_date", "ship_date", "ship_mode", "customer_id", "customer_name",
    "segment", "country", "city", "state", "postal_code", "region", "product_id", "category",
    "sub_category", "product_name", "sales", "quantity", "discount", "profit",
)

ETL_VIEWS: dict[str, tuple[str, ...]] = {
    "staging.v_stg_sales_raw_fields": (
        "batch_id", "source_record_no", "source_line_no", "raw_record",
        *STAGING_FIELD_COLUMNS,
        "row_id_int", "order_date_parsed", "ship_date_parsed", "quantity_int",
        "sales_num", "discount_num", "profit_num", "postal_code_5",
    ),
}

ETL_FUNCTIONS: tuple[str, ...] = (
    "staging.try_parse_decimal4",
    "staging.try_parse_int",
    "staging.try_parse_mdy_date",
)

# Phase 9 (Step 3): attributes of the parse helpers -> (volatility, strict).
# IMMUTABLE and not STRICT, so PostgreSQL can inline them (see sql/ddl/staging/02).
ETL_FUNCTION_ATTRIBUTES: dict[str, tuple[str, bool]] = {name: ("IMMUTABLE", False) for name in ETL_FUNCTIONS}

ETL_SCHEMAS: tuple[str, ...] = ("audit", "staging")


# ---------------------------------------------------------------------------
# Phase 5: warehouse-load objects (sql/ddl/load), checked by verify_load
# ---------------------------------------------------------------------------

LOAD_TABLE_COLUMNS: dict[str, list[ColumnSpec]] = {
    "audit.load_log": [
        ColumnSpec("load_id", "bigint", identity=True),
        ColumnSpec("batch_id", "bigint"),
        ColumnSpec("source_name", "character varying(50)"),
        ColumnSpec("status", "character varying(10)", default="'RUNNING'::character varying"),
        ColumnSpec("reprocess", "boolean", default="false"),
        ColumnSpec("rows_clean", "integer", not_null=False),
        ColumnSpec("facts_inserted", "integer", not_null=False),
        ColumnSpec("facts_updated", "integer", not_null=False),
        ColumnSpec("facts_unchanged", "integer", not_null=False),
        ColumnSpec("facts_stale", "integer", not_null=False),
        ColumnSpec("dimension_counts", "jsonb", not_null=False),
        ColumnSpec("error_message", "text", not_null=False),
        ColumnSpec("started_at", _TS, default="now()"),
        ColumnSpec("finished_at", _TS, not_null=False),
        ColumnSpec("updated_at", _TS, default="now()"),
    ],
    "audit.load_check_results": [
        ColumnSpec("load_check_id", "bigint", identity=True),
        ColumnSpec("load_id", "bigint"),
        ColumnSpec("check_code", "character varying(10)"),
        ColumnSpec("check_name", "character varying(200)"),
        ColumnSpec("severity", "character varying(10)"),
        ColumnSpec("status", "character varying(4)"),
        ColumnSpec("affected_count", "bigint", default="0"),
        ColumnSpec("details", "jsonb", not_null=False),
        ColumnSpec("checked_at", _TS, default="now()"),
    ],
    "audit.watermark": [
        ColumnSpec("source_name", "character varying(50)"),
        ColumnSpec("last_loaded_batch_id", "bigint", not_null=False),
        ColumnSpec("last_load_id", "bigint", not_null=False),
        ColumnSpec("last_order_date", "date", not_null=False),
        ColumnSpec("updated_at", _TS, default="now()"),
    ],
}

LOAD_TABLE_CONSTRAINTS: dict[str, dict[str, str]] = {
    "audit.load_log": {
        "pk_load_log": "p",
        "ck_load_log_key": "c",
        "ck_load_log_status": "c",
        "ck_load_log_finished": "c",
        "ck_load_log_counts": "c",
        "ck_load_log_dimension_counts": "c",
    },
    "audit.load_check_results": {
        "pk_load_check_results": "p",
        "ck_load_check_results_key": "c",
        "uq_load_check_results_check": "u",
        "ck_load_check_results_check_code": "c",
        "ck_load_check_results_severity": "c",
        "ck_load_check_results_status": "c",
        "ck_load_check_results_affected": "c",
    },
    "audit.watermark": {
        "pk_watermark": "p",
        "ck_watermark_ids": "c",
    },
}

# name -> (table, columns, referenced table, referenced columns); includes the
# deferred fact_sales.batch_id foreign key (decision D2 / P5-05).
LOAD_FOREIGN_KEYS: dict[str, tuple[str, tuple[str, ...], str, tuple[str, ...]]] = {
    "fk_load_log_batch": ("audit.load_log", ("batch_id",), "audit.batch_log", ("batch_id",)),
    "fk_load_check_results_load": ("audit.load_check_results", ("load_id",), "audit.load_log", ("load_id",)),
    "fk_watermark_batch": ("audit.watermark", ("last_loaded_batch_id",), "audit.batch_log", ("batch_id",)),
    "fk_watermark_load": ("audit.watermark", ("last_load_id",), "audit.load_log", ("load_id",)),
    "fk_fact_sales_batch": ("warehouse.fact_sales", ("batch_id",), "audit.batch_log", ("batch_id",)),
}

# Indexes that back no constraint: name -> (table, unique, partial)
LOAD_INDEXES: dict[str, tuple[str, bool, bool]] = {
    "uq_load_log_batch_success": ("audit.load_log", True, True),
    "ix_load_log_source_status": ("audit.load_log", False, False),
}

# Phase 7 (P7-02): read-only load views in the audit schema: "schema.view" -> columns in order.
# Checked by verify_load; verify_etl skips them.
LOAD_VIEWS: dict[str, tuple[str, ...]] = {
    "audit.v_incremental_load_audit": (
        "source_name", "batch_id", "extraction_status", "source_file", "file_sha256", "extraction_started_at",
        "rows_read", "rows_staged", "rows_valid", "rows_rejected",
        "extraction_failed_check_codes", "extraction_warning_check_codes", "extraction_error_message",
        "load_id", "load_status", "reprocess", "load_started_at", "load_finished_at", "rows_clean",
        "facts_inserted", "facts_updated", "facts_unchanged", "facts_stale", "dimension_counts",
        "failed_check_codes", "warning_check_codes", "error_message",
        "watermark_advanced", "previous_watermark_batch_id", "new_watermark_batch_id",
        "previous_last_order_date", "new_last_order_date", "is_current_watermark_load",
    ),
}

# ---------------------------------------------------------------------------
# Phase 8: data-quality objects in the audit schema (sql/ddl/quality, D7).
# Checked by verify_quality; verify_etl and verify_load skip them.
# ---------------------------------------------------------------------------

QUALITY_TABLE_COLUMNS: dict[str, list[ColumnSpec]] = {
    "audit.quality_run": [
        ColumnSpec("run_id", "bigint", identity=True),
        ColumnSpec("source_name", "character varying(50)"),
        ColumnSpec("snapshot_started_at", _TS),
        ColumnSpec("checks_finished_at", _TS),
        ColumnSpec("recorded_at", _TS, default="now()"),
        ColumnSpec("expect_baseline", "boolean"),
        ColumnSpec("passed", "boolean"),
        ColumnSpec("exit_code", "smallint"),
        ColumnSpec("read_only_verified", "boolean"),
        ColumnSpec("success_load_count", "bigint"),
        ColumnSpec("max_success_load_id", "bigint", not_null=False),
        ColumnSpec("db_snapshot", "text"),
        ColumnSpec("fingerprint_version", "character varying(20)"),
        ColumnSpec("observed_fingerprint", "character varying(64)"),
        ColumnSpec("fingerprint_tables", "jsonb"),
        ColumnSpec("results", "jsonb"),
        ColumnSpec("h14_status", "character varying(4)"),
        ColumnSpec("h14_outcome", "character varying(40)"),
        ColumnSpec("compared_baseline_id", "bigint", not_null=False),
    ],
    "audit.quality_baseline": [
        ColumnSpec("baseline_id", "bigint", identity=True),
        ColumnSpec("source_name", "character varying(50)"),
        ColumnSpec("run_id", "bigint"),
        ColumnSpec("kind", "character varying(10)"),
        ColumnSpec("effective_snapshot_at", _TS),
        ColumnSpec("fingerprint_version", "character varying(20)"),
        ColumnSpec("fingerprint", "character varying(64)"),
        ColumnSpec("fingerprint_tables", "jsonb"),
        ColumnSpec("success_load_count", "bigint"),
        ColumnSpec("run_passed", "boolean"),
        ColumnSpec("run_h14_status", "character varying(4)"),
        ColumnSpec("accepted_by", "character varying(100)", not_null=False),
        ColumnSpec("accepted_db_user", "character varying(100)", not_null=False),
        ColumnSpec("reason", "text", not_null=False),
        ColumnSpec("accepted_at", _TS, not_null=False),
        ColumnSpec("created_at", _TS, default="now()"),
    ],
}

QUALITY_TABLE_CONSTRAINTS: dict[str, dict[str, str]] = {
    "audit.quality_run": {
        "pk_quality_run": "p",
        "ck_quality_run_key": "c",
        "ck_quality_run_source": "c",
        "ck_quality_run_exit_code": "c",
        "ck_quality_run_passed": "c",
        "ck_quality_run_times": "c",
        "ck_quality_run_loads": "c",
        "ck_quality_run_snapshot": "c",
        "ck_quality_run_fingerprint": "c",
        "ck_quality_run_results": "c",
        "ck_quality_run_h14": "c",
        "ck_quality_run_h14_values": "c",
        "uq_quality_run_baseline_source": "u",
    },
    "audit.quality_baseline": {
        "pk_quality_baseline": "p",
        "ck_quality_baseline_key": "c",
        "ck_quality_baseline_kind": "c",
        "ck_quality_baseline_kind_run": "c",
        "ck_quality_baseline_acceptance": "c",
    },
}

# name -> (table, columns, referenced table, referenced columns)
QUALITY_FOREIGN_KEYS: dict[str, tuple[str, tuple[str, ...], str, tuple[str, ...]]] = {
    "fk_quality_baseline_run": (
        "audit.quality_baseline",
        ("run_id", "source_name", "effective_snapshot_at", "fingerprint_version", "fingerprint",
         "fingerprint_tables", "success_load_count", "run_passed", "run_h14_status"),
        "audit.quality_run",
        ("run_id", "source_name", "snapshot_started_at", "fingerprint_version", "observed_fingerprint",
         "fingerprint_tables", "success_load_count", "passed", "h14_status"),
    ),
}

# Indexes that back no constraint: name -> (table, unique, partial)
QUALITY_INDEXES: dict[str, tuple[str, bool, bool]] = {
    "ix_quality_run_source_snapshot": ("audit.quality_run", False, False),
    "ix_quality_baseline_source_effective": ("audit.quality_baseline", False, False),
}

# Read-only quality views: "schema.view" -> columns in order (P8-07). Checked by verify_quality.
QUALITY_VIEWS: dict[str, tuple[str, ...]] = {
    "audit.v_quality_check_history": (
        "run_id", "source_name", "snapshot_started_at", "recorded_at", "expect_baseline", "run_passed", "exit_code",
        "read_only_verified", "success_load_count", "check_code", "check_name", "severity", "check_status",
        "affected_count", "details", "h14_status", "h14_outcome", "compared_baseline_id", "baseline_id",
        "baseline_kind", "accepted_by", "accepted_db_user", "acceptance_reason", "accepted_at", "h14_detection",
        "resolved_by_baseline_id",
    ),
}
