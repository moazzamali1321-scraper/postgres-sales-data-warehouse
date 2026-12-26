"""Static description of the Sample Superstore source and of every data quality check.

Single Python source of truth for the expected header, the staging column
names, allowed values, column sizes and the check registry (code, name,
severity). The SQL in sql/transform and sql/quality implements the checks;
unit tests keep both sides consistent.
"""

from __future__ import annotations

from src.database.config import PROJECT_ROOT
from src.database.schema_spec import STAGING_FIELD_COLUMNS

SOURCE_NAME = "superstore"
DEFAULT_SOURCE_FILE = PROJECT_ROOT / "data" / "raw" / "superstore_raw.csv"
SOURCE_ENCODING = "cp1252"  # Windows-1252 (docs/source_data.md DQ-03)
EXPECTED_FIELD_COUNT = 21

EXPECTED_HEADER: tuple[str, ...] = (
    "Row ID", "Order ID", "Order Date", "Ship Date", "Ship Mode", "Customer ID", "Customer Name",
    "Segment", "Country", "City", "State", "Postal Code", "Region", "Product ID", "Category",
    "Sub-Category", "Product Name", "Sales", "Quantity", "Discount", "Profit",
)

# Header position -> staging column name (positions 0..20 in raw_record).
HEADER_TO_COLUMN: dict[str, str] = dict(zip(EXPECTED_HEADER, STAGING_FIELD_COLUMNS, strict=True))

ALLOWED_VALUES: dict[str, tuple[str, ...]] = {
    "segment": ("Consumer", "Corporate", "Home Office"),
    "region": ("Central", "East", "South", "West"),
    "category": ("Furniture", "Office Supplies", "Technology"),
    "ship_mode": ("Same Day", "First Class", "Second Class", "Standard Class"),
}

# R13: maximum lengths of free-text columns (match staging.stg_sales_clean and the warehouse).
MAX_LENGTHS: dict[str, int] = {
    "order_id": 20,
    "customer_id": 20,
    "customer_name": 100,
    "country": 50,
    "city": 100,
    "state": 50,
    "product_id": 20,
    "sub_category": 30,
    "product_name": 255,
}

DEFAULT_MAX_REJECT_PCT = 5

# Check registry: code -> (name, severity). Severity drives the status rules in
# src/etl/validation.py: BLOCKING/ROW -> FAIL, WARNING -> WARN, INFO -> PASS.
CHECKS: dict[str, tuple[str, str]] = {
    "F01": ("Source file exists and is readable", "BLOCKING"),
    "F02": ("SHA-256 matches the pinned checksum file (when present)", "BLOCKING"),
    "F03": ("File decodes as Windows-1252", "BLOCKING"),
    "F04": ("Header matches the 21 expected columns in order", "BLOCKING"),
    "F05": ("At least one data record", "BLOCKING"),
    "F06": ("No NUL characters", "BLOCKING"),
    "F07": ("CSV structure parses (strict quoting)", "BLOCKING"),
    "R01": ("Record has exactly 21 fields", "ROW"),
    "R02": ("Required value present", "ROW"),
    "R03": ("Row ID is a positive whole number", "ROW"),
    "R04": ("Date is a valid M/D/YYYY calendar date", "ROW"),
    "R05": ("Ship date on or after order date", "ROW"),
    "R06": ("Quantity is a positive whole number", "ROW"),
    "R07": ("Sales is a positive decimal with at most 4 decimals", "ROW"),
    "R08": ("Discount is a decimal 0 <= x < 1 with at most 4 decimals", "ROW"),
    "R09": ("Profit is a decimal with at most 4 decimals", "ROW"),
    "R10": ("Postal code has 4-5 digits", "ROW"),
    "R11": ("Value is in the allowed list", "ROW"),
    "R12": ("Duplicate Row ID superseded by a later record", "ROW"),
    "R13": ("Value fits the target column size", "ROW"),
    "B01": ("Records read equal records staged", "BLOCKING"),
    "B02": ("Every staged record is valid or rejected, never both", "BLOCKING"),
    "B03": ("Rejected records within the threshold", "BLOCKING"),
    "B04": ("Valid-row totals equal raw totals (exact)", "BLOCKING"),
    "W01": ("Identical lines with different Row IDs", "WARNING"),
    "W02": ("Product ID used with more than one name", "WARNING"),
    "W03": ("Customer with more than one name or segment", "WARNING"),
    "W04": ("Product (ID, name) with more than one category", "WARNING"),
    "W05": ("City in more than one region", "WARNING"),
    "I01": ("Postal codes zero-padded to 5 digits", "INFO"),
    "I02": ("Order ID year differs from order date year", "INFO"),
    "I03": ("Values trimmed", "INFO"),
    "I04": ("Totals of valid rows", "INFO"),
}

FILE_CHECKS = tuple(code for code in CHECKS if code.startswith("F"))
ROW_RULES = tuple(code for code in CHECKS if code.startswith("R"))
