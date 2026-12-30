"""Warehouse writes of one load work transaction (Phase 5).

Every function runs one script from sql/load on the caller's work connection
and returns what it reports. The functions are module-level so tests can
replace them (fault injection). Nothing here commits or rolls back.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date

import psycopg

from src.etl import batch_log, load_spec

FACT_ACTIONS: tuple[str, ...] = ("insert", "update", "unchanged", "stale")

# Phase 9 (Step 2): the five tables a load writes. Their statistics are
# refreshed in the load's work transaction after the fact UPSERT and before the
# post-load checks (L04-L10), so L06 and the other checks plan with the new
# rows, and the statistics commit with the load: a reconciliation right after
# the load no longer depends on when autovacuum runs. SKIP_LOCKED: the work
# transaction runs with a lock_timeout, and a plain ANALYZE would wait (and
# then fail the load) while a concurrent load of another source holds the same
# lock until its commit; with SKIP_LOCKED this load skips the refresh instead,
# and concurrent loads are never serialised by it.
# fact_sales: its key and lineage columns (the measures are never filtered or
# joined on); the four dimensions: every column (they are small). About 40 ms.
WAREHOUSE_STATISTICS_COLUMNS: dict[str, tuple[str, ...]] = {
    "warehouse.fact_sales": ("batch_id", "source_row_id", "order_id", "order_date_key", "ship_date_key",
                             "customer_key", "product_key", "location_key", "ship_mode_key"),
    "warehouse.dim_customer": (),
    "warehouse.dim_product": (),
    "warehouse.dim_location": (),
    "warehouse.dim_ship_mode": (),
}
REFRESH_WAREHOUSE_STATISTICS = "ANALYZE (SKIP_LOCKED) " + ", ".join(
    f"{table} ({', '.join(columns)})" if columns else table for table, columns in WAREHOUSE_STATISTICS_COLUMNS.items())


@dataclass(frozen=True)
class DimensionCounts:
    """Result of one dimension upsert (classification before the write, and rows written)."""

    rows_in_batch: int
    inserted: int
    updated: int
    unchanged: int
    written: int
    examples: list

    @property
    def mismatch(self) -> bool:
        return self.written != self.inserted + self.updated

    def as_dict(self) -> dict:
        return asdict(self)


def _sql(name: str) -> str:
    return (load_spec.LOAD_DIR / name).read_text(encoding="utf-8")


def lock_extraction_shared(conn: psycopg.Connection, source_name: str) -> bool:
    """S1: shared, transaction-level, try-only lock on the extraction key of the source."""
    row = conn.execute(_sql(load_spec.LOCK_EXTRACTION_SCRIPT), {"lock_key": batch_log.lock_key(source_name)})
    return bool(row.fetchone()[0])


def lock_watermark(conn: psycopg.Connection, source_name: str) -> tuple[int | None, date | None]:
    """S2: lock the watermark row; returns (last_loaded_batch_id, last_order_date) before this load."""
    row = conn.execute(_sql(load_spec.LOCK_WATERMARK_SCRIPT), {"source_name": source_name}).fetchone()
    if row is None:
        raise RuntimeError(f"Watermark row for source {source_name!r} is missing")
    return row[0], row[1]


def upsert_dimension(conn: psycopg.Connection, name: str, batch_id: int) -> DimensionCounts:
    """Run one dimension upsert script (single statement with data-modifying CTEs)."""
    row = conn.execute(_sql(load_spec.DIMENSION_SCRIPTS[name]), {"batch_id": batch_id}).fetchone()
    return DimensionCounts(*row)


def upsert_dimensions(conn: psycopg.Connection, batch_id: int) -> dict[str, DimensionCounts]:
    """All four dimension upserts, in registry order."""
    return {name: upsert_dimension(conn, name, batch_id) for name in load_spec.DIMENSION_SCRIPTS}


def classify_fact_rows(
    conn: psycopg.Connection, batch_id: int, last_order_date: date | None, lookback_days: int
) -> dict[str, int]:
    """Build tmp_fact_load and return the number of rows per action."""
    params = {"batch_id": batch_id, "last_order_date": last_order_date, "lookback_days": lookback_days}
    # Two statements (CREATE TEMP TABLE + INSERT) with parameters: client-side binding.
    psycopg.ClientCursor(conn).execute(_sql(load_spec.CLASSIFY_FACTS_SCRIPT), params)
    counts = dict.fromkeys(FACT_ACTIONS, 0)
    for action, n in conn.execute("SELECT action, count(*) FROM tmp_fact_load GROUP BY action"):
        counts[action] = n
    return counts


def upsert_facts(conn: psycopg.Connection, batch_id: int) -> int:
    """Insert or update facts from tmp_fact_load; returns the number of rows written."""
    return conn.execute(_sql(load_spec.UPSERT_FACTS_SCRIPT), {"batch_id": batch_id}).rowcount


def refresh_statistics(conn: psycopg.Connection) -> None:
    """ANALYZE the load-mutated warehouse tables inside the work transaction (Phase 9, Step 2)."""
    conn.execute(REFRESH_WAREHOUSE_STATISTICS)


def advance_watermark(
    conn: psycopg.Connection, source_name: str, batch_id: int, load_id: int, reprocess: bool
) -> int:
    """Conditional watermark update; returns the number of rows updated (must be 1)."""
    params = {"source_name": source_name, "batch_id": batch_id, "load_id": load_id, "reprocess": reprocess}
    return conn.execute(_sql(load_spec.ADVANCE_WATERMARK_SCRIPT), params).rowcount
