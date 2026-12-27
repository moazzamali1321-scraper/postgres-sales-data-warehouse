"""Static description of the Phase 5 warehouse load and of every load check.

Single Python source of truth for the load lock key, the lookback settings,
the SQL script lists and the load check registry (code, name, severity,
script). The SQL in sql/load and sql/load_quality implements the steps and
checks; unit tests keep both sides consistent.
"""

from __future__ import annotations

from dataclasses import dataclass

from src.database.config import PROJECT_ROOT
from src.etl.source_spec import SOURCE_NAME

__all__ = ["SOURCE_NAME"]

LOAD_LOCK_PREFIX = "sales_warehouse:load_warehouse:"

# P5-04: late-arriving threshold (ETL_LOOKBACK_DAYS), integer days.
DEFAULT_LOOKBACK_DAYS = 7
MAX_LOOKBACK_DAYS = 3650

# P5-16: lock_timeout on both loader connections.
DEFAULT_LOCK_TIMEOUT = "30s"

LOAD_DIR = PROJECT_ROOT / "sql" / "load"
LOAD_QUALITY_DIR = PROJECT_ROOT / "sql" / "load_quality"

LOCK_EXTRACTION_SCRIPT = "00_lock_extraction_shared.sql"  # S1
LOCK_WATERMARK_SCRIPT = "01_lock_watermark.sql"  # S2
ADMISSION_SCRIPT = "02_admission_state.sql"  # S3
CLASSIFY_FACTS_SCRIPT = "07_classify_fact_rows.sql"
UPSERT_FACTS_SCRIPT = "08_upsert_fact_sales.sql"
ADVANCE_WATERMARK_SCRIPT = "09_advance_watermark.sql"
DESCRIBE_BATCH_SCRIPT = "10_describe_batch.sql"

# Dimension upserts, in the order they run: name -> script.
DIMENSION_SCRIPTS: dict[str, str] = {
    "ship_mode": "03_upsert_dim_ship_mode.sql",
    "customer": "04_upsert_dim_customer.sql",
    "product": "05_upsert_dim_product.sql",
    "location": "06_upsert_dim_location.sql",
}

LOAD_SCRIPTS: tuple[str, ...] = (
    LOCK_EXTRACTION_SCRIPT,
    LOCK_WATERMARK_SCRIPT,
    ADMISSION_SCRIPT,
    *DIMENSION_SCRIPTS.values(),
    CLASSIFY_FACTS_SCRIPT,
    UPSERT_FACTS_SCRIPT,
    ADVANCE_WATERMARK_SCRIPT,
    DESCRIBE_BATCH_SCRIPT,
)


@dataclass(frozen=True)
class LoadCheck:
    """Registry entry of one load check."""

    name: str
    severity: str  # BLOCKING, WARNING or INFO
    script: str


LOAD_CHECKS: dict[str, LoadCheck] = {
    "L01": LoadCheck("Batch is eligible and clean rows equal rows_valid", "BLOCKING", "l01_batch_eligible.sql"),
    "L02": LoadCheck("Order and ship dates exist in dim_date", "BLOCKING", "l02_dates_in_dim_date.sql"),
    "L03": LoadCheck("No business key collides with an Unknown member", "BLOCKING",
                     "l03_unknown_member_collision.sql"),
    "L04": LoadCheck("No fact of the batch references an Unknown member", "BLOCKING", "l04_no_unknown_keys.sql"),
    "L05": LoadCheck("Row accounting of facts and dimensions", "BLOCKING", "l05_row_accounting.sql"),
    "L06": LoadCheck("Facts reconcile with the batch row by row and in totals", "BLOCKING",
                     "l06_fact_reconciliation.sql"),
    "L07": LoadCheck("Fact lineage (batch_id, created_at, updated_at)", "BLOCKING", "l07_lineage.sql"),
    "L08": LoadCheck("Late-arriving rows inserted or updated", "WARNING", "l08_late_arriving.sql"),
    "L09": LoadCheck("Dimension attributes overwritten (Type 1)", "WARNING", "l09_dimension_overwrites.sql"),
    "L10": LoadCheck("Warehouse totals after the load", "INFO", "l10_warehouse_totals.sql"),
}

PRE_CHECKS: tuple[str, ...] = ("L01", "L02", "L03")  # before anything is written
POST_CHECKS: tuple[str, ...] = ("L04", "L05", "L06", "L07", "L08", "L09", "L10")  # after the fact upsert


def load_lock_key(source_name: str) -> str:
    """Text key hashed by PostgreSQL into the loader's advisory-lock id (P5-11)."""
    return LOAD_LOCK_PREFIX + source_name
