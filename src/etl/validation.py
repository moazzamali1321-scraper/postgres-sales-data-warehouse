"""Run the validation SQL (rejections, clean load) and the data quality checks for a batch.

All logic is set-based SQL in ``sql/transform`` and ``sql/quality``; Python
only executes the scripts with the batch id and turns their single-row results
into :class:`DQResult` objects.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any

import psycopg

from src.database.config import PROJECT_ROOT
from src.etl.source_spec import CHECKS, ROW_RULES

TRANSFORM_DIR = PROJECT_ROOT / "sql" / "transform"
QUALITY_DIR = PROJECT_ROOT / "sql" / "quality"

TRANSFORM_SCRIPTS: tuple[str, ...] = (
    "01_reject_field_count.sql",
    "02_reject_invalid_values.sql",
    "03_reject_duplicate_row_ids.sql",
    "04_load_stg_sales_clean.sql",
)

# Quality checks run after the transforms, in this order: code -> file name.
QUALITY_SCRIPTS: dict[str, str] = {
    "B01": "b01_records_read_vs_staged.sql",
    "B02": "b02_outcome_partition.sql",
    "B03": "b03_reject_threshold.sql",
    "B04": "b04_value_reconciliation.sql",
    "W01": "w01_content_duplicates.sql",
    "W02": "w02_product_id_multiple_names.sql",
    "W03": "w03_customer_inconsistent.sql",
    "W04": "w04_product_multiple_categories.sql",
    "W05": "w05_city_multiple_regions.sql",
    "I01": "i01_postal_codes_padded.sql",
    "I02": "i02_order_year_mismatch.sql",
    "I03": "i03_values_trimmed.sql",
    "I04": "i04_valid_row_totals.sql",
}


@dataclass
class DQResult:
    """Outcome of one data quality check."""

    code: str
    affected_count: int
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return CHECKS[self.code][0]

    @property
    def severity(self) -> str:
        return CHECKS[self.code][1]

    @property
    def status(self) -> str:
        return check_status(self.severity, self.affected_count)


def check_status(severity: str, affected_count: int) -> str:
    """PASS when nothing is affected; otherwise FAIL (blocking/row), WARN (warning) or PASS (info)."""
    if affected_count == 0 or severity == "INFO":
        return "PASS"
    return "WARN" if severity == "WARNING" else "FAIL"


@cache
def _sql(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def run_transforms(conn: psycopg.Connection, batch_id: int) -> None:
    """Record rejections (R01-R13) and load valid rows into staging.stg_sales_clean.

    Each script may hold several statements, so a client-side-binding cursor is
    used (the only parameter is the integer batch id).
    """
    cur = psycopg.ClientCursor(conn)
    try:
        for name in TRANSFORM_SCRIPTS:
            cur.execute(_sql(TRANSFORM_DIR / name), {"batch_id": batch_id})
    finally:
        cur.close()


def rule_results(conn: psycopg.Connection, batch_id: int) -> list[DQResult]:
    """One result per row rule R01-R13: distinct records affected plus up to 20 examples."""
    rows = conn.execute(
        "SELECT rule_code, count(DISTINCT source_record_no), "
        "(array_agg(jsonb_build_object('record', source_record_no, 'column', column_name, 'value', raw_value) "
        "ORDER BY source_record_no, column_name))[1:20] "
        "FROM audit.rejected_rows WHERE batch_id = %s GROUP BY rule_code",
        (batch_id,),
    ).fetchall()
    found = {code: (count, examples) for code, count, examples in rows}
    return [
        DQResult(code, found.get(code, (0, None))[0], {"examples": found[code][1]} if code in found else {})
        for code in ROW_RULES
    ]


def run_quality_checks(
    conn: psycopg.Connection, batch_id: int, rows_read: int, max_reject_pct: Decimal
) -> list[DQResult]:
    """Run B01-B04, W01-W05 and I01-I04; each script returns (affected_count, details)."""
    params = {"batch_id": batch_id, "rows_read": rows_read, "max_reject_pct": Decimal(max_reject_pct)}
    results = []
    for code, name in QUALITY_SCRIPTS.items():
        affected, details = conn.execute(_sql(QUALITY_DIR / name), params).fetchone()
        results.append(DQResult(code, int(affected), details or {}))
    return results


def batch_counts(conn: psycopg.Connection, batch_id: int) -> dict[str, int]:
    """Staged, valid and rejected record counts for a batch."""
    staged, valid, rejected = conn.execute(
        "SELECT (SELECT count(*) FROM staging.stg_sales_raw WHERE batch_id = %(b)s), "
        "(SELECT count(*) FROM staging.stg_sales_clean WHERE batch_id = %(b)s), "
        "(SELECT count(DISTINCT source_record_no) FROM audit.rejected_rows WHERE batch_id = %(b)s)",
        {"b": batch_id},
    ).fetchone()
    return {"rows_staged": staged, "rows_valid": valid, "rows_rejected": rejected}
