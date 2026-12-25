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
