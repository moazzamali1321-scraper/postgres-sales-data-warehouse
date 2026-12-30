"""Phase 10 report registry, parameter validation, read-only execution and CSV export.

Every analytical report is one SELECT-only file in ``sql/analytics/<area>/``.
The registry below is the only way to reach them: a report name is looked up
here, never turned into a path from user input, and the parameters are always
passed to PostgreSQL as bound values (``%(name)s``), never formatted into SQL.

Parameters (all optional):

* ``date_from`` / ``date_to``: inclusive order-date range (``datetime.date`` or
  ``YYYY-MM-DD``; ``None`` = unbounded). Order-date reports filter order lines;
  period reports (``sales/*``) select whole periods overlapping the range.
* ``top_n``: rows per ranking side, 1..``MAX_TOP_N`` (default ``DEFAULT_TOP_N``);
  accepted only by reports that rank. Ties are kept, so more rows can come back.

Read-only by construction: one ``REPEATABLE READ READ ONLY`` transaction that is
always rolled back; the result records whether a transaction id was assigned
(``wrote_nothing``), which a read-only transaction never needs.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, TextIO

import psycopg

from src.database.config import PROJECT_ROOT, DatabaseConfig
from src.database.connection import get_connection

ANALYTICS_DIR = PROJECT_ROOT / "sql" / "analytics"

DATE_PARAMETERS = ("date_from", "date_to")
TOP_N_PARAMETER = "top_n"
ALL_PARAMETERS = (*DATE_PARAMETERS, TOP_N_PARAMETER)
DEFAULT_TOP_N = 10
MAX_TOP_N = 1000

ORDER_DATE_FILTER = "order_date"  # order lines with an order date in the range
PERIOD_FILTER = "period"  # whole periods overlapping the range

_NAME_PATTERN = re.compile(r"^[a-z]+/[0-9]{2}_[a-z0-9_]+$")
_ISO_DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


class ReportError(ValueError):
    """Unknown report name or invalid report parameter."""


@dataclass(frozen=True)
class Report:
    """One registered analytical report (one SQL file)."""

    name: str
    title: str
    requirements: tuple[str, ...]
    grain: tuple[str, ...]  # columns that identify a row; () = a single row
    uses_top_n: bool = False
    filter_mode: str = ORDER_DATE_FILTER

    @property
    def path(self) -> Path:
        return ANALYTICS_DIR / f"{self.name}.sql"

    @property
    def parameters(self) -> tuple[str, ...]:
        return ALL_PARAMETERS if self.uses_top_n else DATE_PARAMETERS

    @property
    def area(self) -> str:
        return self.name.split("/", 1)[0]


def _r(name: str, title: str, requirements: str, grain: str = "", *, top_n: bool = False,
       period: bool = False) -> Report:
    return Report(
        name=name,
        title=title,
        requirements=tuple(r.strip() for r in requirements.split(",")),
        grain=tuple(g.strip() for g in grain.split(",") if g.strip()),
        uses_top_n=top_n,
        filter_mode=PERIOD_FILTER if period else ORDER_DATE_FILTER,
    )


_REPORT_LIST: tuple[Report, ...] = (
    _r("kpi/01_kpi_scorecard", "KPI scorecard", "BR-01, BR-02, BR-03, BR-10, BR-11, BR-12"),
    _r("sales/01_monthly_trend", "Monthly sales trend", "BR-04, BR-10, BR-12", "year_month", period=True),
    _r("sales/02_yearly_trend", "Yearly sales trend", "BR-05, BR-10, BR-12", "year", period=True),
    _r("sales/03_period_ranking", "Top and bottom performing periods", "BR-04, BR-05",
       "period_type, ranking_side, period_label", top_n=True, period=True),
    _r("profitability/01_profit_summary", "Profit summary", "BR-11, BR-12", "period"),
    _r("profitability/02_discount_impact", "Discount impact by discount band", "BR-11, BR-12", "band_order"),
    _r("profitability/03_loss_making_products", "Loss-making products", "BR-06, BR-12", "product_key"),
    _r("profitability/04_profit_contributors", "Highest and lowest profit contributors",
       "BR-06, BR-07, BR-09, BR-12", "dimension, ranking_side, member_key", top_n=True),
    _r("customers/01_customer_summary", "Customer summary", "BR-07, BR-13"),
    _r("customers/02_customer_ranking", "Top customers by lifetime revenue", "BR-07, BR-10", "customer_key",
       top_n=True),
    _r("customers/03_segment_performance", "Customer segment performance", "BR-10, BR-13", "segment"),
    _r("customers/04_purchase_frequency", "Customer purchase frequency", "BR-07", "orders_per_customer"),
    _r("customers/05_rfm_segmentation", "RFM segmentation", "BR-07, BR-13", "customer_key"),
    _r("customers/06_cohort_retention", "Yearly customer cohort retention", "BR-07, BR-13",
       "cohort_year, activity_year"),
    _r("products/01_product_ranking", "Product ranking by revenue and units", "BR-03, BR-06",
       "ranking_list, product_key", top_n=True),
    _r("products/02_category_performance", "Category and sub-category performance", "BR-03, BR-08, BR-11, BR-12",
       "level, category, sub_category"),
    _r("products/03_discount_vs_profit", "Discount versus profitability by sub-category", "BR-08, BR-11, BR-12",
       "category, sub_category, band_order"),
    _r("regional/01_region_performance", "Region performance", "BR-09, BR-10, BR-12", "region"),
    _r("regional/02_state_city_performance", "State and city performance", "BR-09, BR-12", "level, state, city",
       top_n=True),
    _r("regional/03_region_category", "Category performance by region", "BR-08, BR-09, BR-12", "region"),
    _r("shipping/01_ship_mode_performance", "Ship-mode performance", "BR-14, BR-15", "ship_mode_name"),
    _r("shipping/02_shipping_duration", "Shipping duration by ship mode and region", "BR-14",
       "level, ship_mode_name, region"),
    _r("shipping/03_shipping_trend", "Shipping duration trend by quarter", "BR-14, BR-15",
       "year_quarter, ship_mode_name"),
)

REPORTS: dict[str, Report] = {report.name: report for report in _REPORT_LIST}


def get_report(name: str) -> Report:
    """The registered report called ``name`` (e.g. ``sales/01_monthly_trend``)."""
    if not isinstance(name, str) or not _NAME_PATTERN.match(name) or name not in REPORTS:
        raise ReportError(f"Unknown report {name!r}. Use --list to see the {len(REPORTS)} reports.")
    return REPORTS[name]


def _parse_date(name: str, value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):  # a datetime is a date subclass: refuse it explicitly
        raise ReportError(f"{name} must be a date, not a datetime: {value!r}")
    if isinstance(value, date):
        return value
    if isinstance(value, str) and _ISO_DATE.match(value.strip()):
        try:
            return date.fromisoformat(value.strip())
        except ValueError as exc:
            raise ReportError(f"{name} is not a valid date: {value!r} ({exc})") from None
    raise ReportError(f"{name} must be a date in YYYY-MM-DD format: {value!r}")


def _parse_top_n(value: Any) -> int:
    if isinstance(value, bool):
        raise ReportError(f"top_n must be a whole number from 1 to {MAX_TOP_N}: {value!r}")
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if not isinstance(value, int) or not 1 <= value <= MAX_TOP_N:
        raise ReportError(f"top_n must be a whole number from 1 to {MAX_TOP_N}: {value!r}")
    return value


def build_params(report: Report, params: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate ``params`` for ``report`` and return the complete bound-parameter dict.

    Unknown names, ``top_n`` for a report that does not rank, invalid dates,
    ``date_from`` after ``date_to`` and an out-of-range ``top_n`` raise ReportError.
    ``None`` values mean "not given".
    """
    given = {k: v for k, v in (params or {}).items() if v is not None}
    unknown = sorted(set(given) - set(ALL_PARAMETERS))
    if unknown:
        raise ReportError(f"Unknown parameter(s) {unknown}; allowed: {list(report.parameters)}")
    if TOP_N_PARAMETER in given and not report.uses_top_n:
        raise ReportError(f"Report {report.name} does not rank, so it takes no top_n")
    bound: dict[str, Any] = {name: _parse_date(name, given.get(name)) for name in DATE_PARAMETERS}
    if bound["date_from"] is not None and bound["date_to"] is not None and bound["date_from"] > bound["date_to"]:
        raise ReportError(f"date_from {bound['date_from']} is after date_to {bound['date_to']}")
    if report.uses_top_n:
        bound[TOP_N_PARAMETER] = _parse_top_n(given.get(TOP_N_PARAMETER, DEFAULT_TOP_N))
    return bound


def load_sql(report: Report) -> str:
    """The SQL text of a registered report (the path comes from the registry only)."""
    path = report.path.resolve()
    if ANALYTICS_DIR.resolve() not in path.parents:  # defensive: registry names are validated already
        raise ReportError(f"Report path outside {ANALYTICS_DIR}: {path}")
    return path.read_text(encoding="utf-8")


@dataclass(frozen=True)
class ReportResult:
    report: Report
    params: dict[str, Any]
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    wrote_nothing: bool

    def as_dicts(self) -> list[dict[str, Any]]:
        return [dict(zip(self.columns, row, strict=True)) for row in self.rows]


def run_report(config: DatabaseConfig, name: str, params: Mapping[str, Any] | None = None) -> ReportResult:
    """Run one report in a REPEATABLE READ READ ONLY transaction and roll it back.

    Raises:
        ReportError: unknown report or invalid parameters (before connecting).
        DatabaseConnectionError: the connection cannot be opened.
        psycopg.Error: a database error (e.g. the warehouse tables are missing).
    """
    report = get_report(name)
    bound = build_params(report, params)
    sql = load_sql(report)
    conn = get_connection(config)
    try:
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        conn.read_only = True
        with conn.cursor() as cur:
            cur.execute(sql, bound)
            columns = tuple(column.name for column in cur.description or ())
            rows = tuple(tuple(row) for row in cur.fetchall())
        wrote_nothing = conn.execute("SELECT pg_current_xact_id_if_assigned() IS NULL").fetchone()[0]
        return ReportResult(report, bound, columns, rows, bool(wrote_nothing))
    finally:
        try:
            conn.rollback()
        finally:
            conn.close()


def format_value(value: Any) -> str:
    """CSV text of one value: '' for NULL, plain decimals, ISO dates, true/false."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


def write_csv(columns: Sequence[str], rows: Sequence[Sequence[Any]], out: TextIO) -> int:
    """Write a header and the rows as CSV (standard library ``csv``); returns the row count."""
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow([format_value(value) for value in row])
    return len(rows)


def write_result_csv(result: ReportResult, path: Path) -> int:
    """Write ``result`` to ``path`` (UTF-8, parent folders created)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        return write_csv(result.columns, result.rows, handle)
