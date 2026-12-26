"""Fixtures for integration tests against a real PostgreSQL TEST database.

Safety rules:
* Tests are skipped unless TEST_DB_NAME is configured (environment or .env).
* TEST_DB_NAME must end with "_test", so the main warehouse database (or any
  other user database) can never be targeted by mistake.
* Tests only create the database, schemas and tables if missing. They never
  drop anything, and row-level tests run inside transactions that are rolled back.
* Phase 4 extraction tests must commit. Every batch they create is recorded the
  moment its RUNNING row is committed (``on_batch_created``), and removed at the
  end of the session by tests/integration/cleanup.py, behind three guards.
"""

from __future__ import annotations

import os
import warnings
from collections.abc import Callable, Iterator
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
from dotenv import load_dotenv

from src.database.config import DEFAULT_ENV_FILE, TEST_PREFIX, DatabaseConfig, load_database_config
from src.database.connection import get_connection
from src.database.init_db import initialise_database
from src.etl.extract_stage import ExtractResult, run_extract
from tests.integration.cleanup import cleanup_batches

pytestmark = pytest.mark.integration


@pytest.fixture(scope="session")
def test_db_config() -> DatabaseConfig:
    """Validated config for the dedicated test database, or skip."""
    if DEFAULT_ENV_FILE.is_file():
        load_dotenv(DEFAULT_ENV_FILE, override=False)
    if not os.environ.get(TEST_PREFIX + "NAME", "").strip():
        pytest.skip("Integration tests skipped: TEST_DB_NAME is not configured.")
    config = load_database_config(prefix=TEST_PREFIX, env_file=None)
    if not config.dbname.endswith("_test"):
        pytest.exit(
            f"Refusing to run integration tests: TEST_DB_NAME={config.dbname!r} must end with '_test'.",
            returncode=2,
        )
    return config


@pytest.fixture(scope="session")
def initialised_test_db(test_db_config: DatabaseConfig) -> DatabaseConfig:
    """Create the test database, schemas and warehouse tables (idempotent) once per session."""
    initialise_database(test_db_config)
    return test_db_config


@pytest.fixture
def rollback_conn(initialised_test_db: DatabaseConfig) -> Iterator[psycopg.Connection]:
    """Connection whose work is ALWAYS rolled back, so tests never persist data.

    An outer transaction is opened immediately; ``with conn.transaction():``
    blocks inside a test therefore become savepoints, not commits.
    """
    conn = get_connection(initialised_test_db)
    try:
        conn.execute("SELECT 1")  # open the outer transaction
        yield conn
    finally:
        conn.rollback()
        conn.close()


@pytest.fixture(scope="session")
def batch_registry(initialised_test_db: DatabaseConfig) -> Iterator[list[int]]:
    """Batch ids created by this test session; cleaned up (guarded) at session end."""
    main_db_name = os.environ.get("DB_NAME", "").strip() or None
    with get_connection(initialised_test_db, autocommit=True) as conn:
        session_start = conn.execute("SELECT now()").fetchone()[0]
    registry: list[int] = []
    yield registry
    with get_connection(initialised_test_db, autocommit=True) as conn:
        cleanup_batches(conn, registry, configured_name=initialised_test_db.dbname, main_db_name=main_db_name)
        leaked = [
            row[0]
            for row in conn.execute(
                "SELECT batch_id FROM audit.batch_log WHERE started_at >= %s AND NOT (batch_id = ANY(%s))",
                (session_start, registry),
            )
        ]
    if leaked:
        warnings.warn(f"Unrecorded batches from this test session (left untouched): {leaked}", stacklevel=2)


@pytest.fixture
def extract(initialised_test_db: DatabaseConfig, batch_registry: list[int]) -> Callable[..., ExtractResult]:
    """Run an extraction against the test database, recording every batch it creates.

    Defaults to ``force=True`` so identical synthetic files never trigger SKIPPED
    unless a test asks for it.
    """

    def _run(path: Path, *, force: bool = True, max_reject_pct: Decimal | int = 5, **kwargs) -> ExtractResult:
        return run_extract(
            initialised_test_db,
            path,
            force=force,
            max_reject_pct=Decimal(max_reject_pct),
            on_batch_created=batch_registry.append,
            **kwargs,
        )

    return _run
