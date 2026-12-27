"""Shared helpers for the Phase 5 load integration tests (test-only)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from src.etl import load_log
from tests.csv_factory import make_row


def dated(row_id: int, order: str, ship: str, **overrides) -> list[str]:
    return make_row(row_id, order_date=order, ship_date=ship, **overrides)


def facts(env, batch_id: int | None = None) -> dict[int, dict]:
    query = (
        "SELECT f.source_row_id, f.batch_id, f.sales_amount, f.created_at, f.updated_at, f.customer_key, "
        "f.gross_sales_amount FROM warehouse.fact_sales AS f JOIN staging.stg_sales_clean AS c "
        "ON c.source_row_id = f.source_row_id AND c.batch_id = ANY(%s)"
    )
    ids = env.batch_ids if batch_id is None else [batch_id]
    rows = env.rows(query, (ids,))
    return {
        r[0]: {"batch_id": r[1], "sales": r[2], "created_at": r[3], "updated_at": r[4], "customer_key": r[5],
               "gross": r[6]}
        for r in rows
    }


def load_rows(env) -> list[tuple]:
    return env.rows(
        "SELECT load_id, batch_id, status, reprocess, rows_clean, facts_inserted, facts_updated, facts_unchanged, "
        "facts_stale, error_message FROM audit.load_log WHERE source_name = %s ORDER BY load_id",
        (env.source,),
    )


def checks(env, load_id: int) -> dict[str, tuple[str, int, dict]]:
    return {
        code: (status, count, details)
        for code, status, count, details in env.rows(
            "SELECT check_code, status, affected_count, details FROM audit.load_check_results WHERE load_id = %s",
            (load_id,),
        )
    }


def watermark(env) -> tuple | None:
    return load_log.watermark(env.conn, env.source)


def success_batch(env, rows) -> int:
    result = env.extract(rows)
    assert result.status == "SUCCESS", result.message
    return result.batch_id


def manual_batch(env, status: str = "RUNNING", source: str | None = None) -> int:
    """Test-only batch_log row (registered for the guarded cleanup)."""
    finished = "NULL" if status == "RUNNING" else "now()"
    batch_id = env.scalar(
        f"INSERT INTO audit.batch_log (source_name, source_file, status, finished_at) "
        f"VALUES (%s, 'manual.csv', %s, {finished}) RETURNING batch_id",
        (source or env.source, status),
    )
    env.register(batch_id)
    return batch_id


class Worker:
    """Run a callable in a named thread and hand back its result or error."""

    def __init__(self, fn: Callable, name: str) -> None:
        self.result = None
        self.error: BaseException | None = None
        self._fn = fn
        self.thread = threading.Thread(target=self._run, name=name, daemon=True)

    def _run(self) -> None:
        try:
            self.result = self._fn()
        except BaseException as exc:  # handed to the test thread in join()
            self.error = exc

    def start(self) -> Worker:
        self.thread.start()
        return self

    def join(self, timeout: float = 120):
        self.thread.join(timeout)
        assert not self.thread.is_alive(), f"{self.thread.name} did not finish within {timeout}s"
        if self.error is not None:
            raise self.error
        return self.result


def pause(reached: threading.Event, release: threading.Event, timeout: float = 60) -> Callable:
    """Hook that signals ``reached`` and waits for ``release``."""

    def hook(*_args) -> None:
        reached.set()
        if not release.wait(timeout):
            raise TimeoutError("test did not release the paused hook")

    return hook


def terminate(env, conn) -> None:
    """Kill a backend (same role) and wait until it is gone."""
    pid = conn.info.backend_pid
    assert env.scalar("SELECT pg_terminate_backend(%s)", (pid,))
    for _ in range(200):
        if not env.scalar("SELECT count(*) FROM pg_stat_activity WHERE pid = %s", (pid,)):
            return
        time.sleep(0.05)
    raise AssertionError(f"backend {pid} still alive")
