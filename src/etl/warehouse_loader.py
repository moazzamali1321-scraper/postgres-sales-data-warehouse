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


def advance_watermark(
    conn: psycopg.Connection, source_name: str, batch_id: int, load_id: int, reprocess: bool
) -> int:
    """Conditional watermark update; returns the number of rows updated (must be 1)."""
    params = {"source_name": source_name, "batch_id": batch_id, "load_id": load_id, "reprocess": reprocess}
    return conn.execute(_sql(load_spec.ADVANCE_WATERMARK_SCRIPT), params).rowcount
