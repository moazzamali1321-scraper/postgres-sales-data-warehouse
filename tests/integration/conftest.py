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
* Phase 5 load tests use ``load_env``: a unique source name per test (``t5_``
  prefix), and a guarded per-test cleanup of the loads, facts, test-source
  watermarks and dimension rows the test created (decision P5-12).
* Phase 11 (G13): the TEST_DB_* configuration itself refuses a name that does
  not end with "_test" or equals DB_NAME, before any connection.
* Phase 11 (G8): tests marked ``needs_real_file`` are skipped, with a clear
  reason, when the uncommitted real Superstore CSV is absent; a present but
  changed file still runs and fails (see tests/integration/real_file.py).
"""

from __future__ import annotations

import itertools
import os
import uuid
import warnings
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
from dotenv import load_dotenv

from src.database.config import (
    DEFAULT_ENV_FILE,
    TEST_PREFIX,
    ConfigurationError,
    DatabaseConfig,
    load_database_config,
)
from src.database.connection import get_connection
from src.database.init_db import initialise_database
from src.etl import extract_stage
from src.etl.extract_stage import ExtractResult, run_extract
from src.etl.load_warehouse import LoadResult, run_load
from tests.csv_factory import write_csv
from tests.integration.cleanup import TEST_SOURCE_PREFIX, cleanup_batches, cleanup_loads
from tests.integration.real_file import MARKER as REAL_FILE_MARKER
from tests.integration.real_file import real_file_skip_reason

pytestmark = pytest.mark.integration


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", f"{REAL_FILE_MARKER}: needs the uncommitted real Superstore CSV; skipped when it is absent"
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip only the real-file tests, and only when the file is absent (Phase 11, G8)."""
    reason = real_file_skip_reason()
    if reason is None:
        return
    skip = pytest.mark.skip(reason=reason)
    for item in items:
        if item.get_closest_marker(REAL_FILE_MARKER) is not None:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def test_db_config() -> DatabaseConfig:
    """Validated config for the dedicated test database, or skip."""
    if DEFAULT_ENV_FILE.is_file():
        load_dotenv(DEFAULT_ENV_FILE, override=False)
    if not os.environ.get(TEST_PREFIX + "NAME", "").strip():
        pytest.skip("Integration tests skipped: TEST_DB_NAME is not configured.")
    try:
        config = load_database_config(prefix=TEST_PREFIX, env_file=None)  # Phase 11: refuses unsafe names
    except ConfigurationError as exc:
        pytest.exit(f"Refusing to run integration tests: {exc}", returncode=2)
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


# ---------------------------------------------------------------------------
# Phase 5: warehouse-load tests
# ---------------------------------------------------------------------------


@dataclass
class LoadEnv:
    """One test's view of the load: its own source name and its own batches."""

    config: DatabaseConfig
    source: str
    conn: psycopg.Connection  # autocommit, for assertions and test-only setup
    tmp_path: Path
    batch_registry: list[int]
    batch_ids: list[int] = field(default_factory=list)
    _files: itertools.count = field(default_factory=itertools.count)

    def register(self, batch_id: int) -> None:
        self.batch_registry.append(batch_id)
        self.batch_ids.append(batch_id)

    def extract(self, rows: Sequence, *, force: bool = True, **kwargs) -> ExtractResult:
        """Write ``rows`` to a new CSV and extract it for this test's source."""
        path = write_csv(self.tmp_path / f"batch_{next(self._files)}.csv", rows)
        hook = kwargs.pop("on_batch_created", None)

        def _created(batch_id: int) -> None:
            self.register(batch_id)
            if hook is not None:
                hook(batch_id)

        return run_extract(self.config, path, force=force, max_reject_pct=Decimal(5),
                           on_batch_created=_created, **kwargs)

    def load(self, **kwargs) -> LoadResult:
        kwargs.setdefault("lock_timeout", "30s")
        return run_load(self.config, source_name=self.source, **kwargs)

    def rows(self, query: str, params=None) -> list[tuple]:
        return self.conn.execute(query, params).fetchall()

    def scalar(self, query: str, params=None):
        return self.conn.execute(query, params).fetchone()[0]


@pytest.fixture
def load_env(initialised_test_db, batch_registry, tmp_path, monkeypatch) -> Iterator[LoadEnv]:
    """Unique source per test; per-test guarded cleanup of everything the load wrote."""
    source = f"{TEST_SOURCE_PREFIX}{uuid.uuid4().hex[:12]}"
    monkeypatch.setattr(extract_stage, "SOURCE_NAME", source)
    main_db_name = os.environ.get("DB_NAME", "").strip() or None
    conn = get_connection(initialised_test_db, autocommit=True)
    since = conn.execute("SELECT clock_timestamp()").fetchone()[0]
    env = LoadEnv(initialised_test_db, source, conn, tmp_path, batch_registry)
    try:
        yield env
    finally:
        try:
            if conn.closed:
                conn = get_connection(initialised_test_db, autocommit=True)
            cleanup_loads(conn, env.batch_ids, since=since, configured_name=initialised_test_db.dbname,
                          main_db_name=main_db_name)
        finally:
            conn.close()
