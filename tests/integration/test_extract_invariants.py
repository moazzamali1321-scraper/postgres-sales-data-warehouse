"""Phase 4 regression invariants that Phase 5 relies on (I1, I2).

I1: the extraction lock key is unchanged, and an extraction that finds the key
    held in shared mode (as a loader holds it) exits with code 5 and creates no
    batch row.
I2: extraction never writes the warehouse or the load tables, also when loads
    already exist.
"""

from __future__ import annotations

import pytest

from src.database.connection import get_connection
from src.etl import batch_log
from tests.csv_factory import valid_rows
from tests.integration.load_helpers import success_batch

pytestmark = pytest.mark.integration

_COUNTS = """
SELECT (SELECT count(*) FROM warehouse.fact_sales), (SELECT count(*) FROM warehouse.dim_customer),
       (SELECT count(*) FROM warehouse.dim_product), (SELECT count(*) FROM warehouse.dim_location),
       (SELECT count(*) FROM warehouse.dim_ship_mode), (SELECT count(*) FROM audit.load_log),
       (SELECT count(*) FROM audit.load_check_results), (SELECT count(*) FROM audit.watermark),
       (SELECT max(updated_at) FROM warehouse.fact_sales), (SELECT max(updated_at) FROM audit.watermark)
"""


def test_i1_shared_holder_blocks_extraction_without_a_batch_row(load_env):
    env = load_env
    assert batch_log.lock_key(env.source) == f"sales_warehouse:extract_stage:{env.source}"
    with get_connection(env.config) as holder:
        holder.execute("SELECT pg_advisory_xact_lock_shared(hashtext(%s))", (batch_log.lock_key(env.source),))
        result = env.extract(valid_rows(2))
        assert (result.status, result.exit_code, result.batch_id) == ("LOCKED", 5, None)
        assert env.scalar("SELECT count(*) FROM audit.batch_log WHERE source_name = %s", (env.source,)) == 0
        holder.rollback()  # releases the transaction-level lock
    assert env.extract(valid_rows(2)).status == "SUCCESS"


def test_i2_extraction_never_writes_warehouse_or_load_tables(load_env):
    env = load_env
    before = env.rows(_COUNTS)
    success_batch(env, valid_rows(3))
    assert env.rows(_COUNTS) == before

    assert env.load().status == "LOADED"
    after_load = env.rows(_COUNTS)
    success_batch(env, valid_rows(3, start=10))
    failed = env.extract(valid_rows(2, start=20) + [["broken"]])
    assert failed.status in ("SUCCESS", "FAILED")
    assert env.rows(_COUNTS) == after_load
