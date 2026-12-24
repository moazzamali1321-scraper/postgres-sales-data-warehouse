"""Fixtures for integration tests against a real PostgreSQL TEST database.

Safety rules:
* Tests are skipped unless TEST_DB_NAME is configured (environment or .env).
* TEST_DB_NAME must end with "_test", so the main warehouse database (or any
  other user database) can never be targeted by mistake.
* Tests only create the database/schemas if missing. They never drop anything.
"""

from __future__ import annotations

import os

import pytest
from dotenv import load_dotenv

from src.database.config import DEFAULT_ENV_FILE, TEST_PREFIX, DatabaseConfig, load_database_config
from src.database.init_db import initialise_database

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
    """Create the test database and schemas (idempotent) once per session."""
    initialise_database(test_db_config)
    return test_db_config
