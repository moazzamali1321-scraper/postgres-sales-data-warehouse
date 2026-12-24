"""Shared pytest fixtures."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

from src.database.config import DatabaseConfig


@pytest.fixture(autouse=True)
def _restore_environment() -> Iterator[None]:
    """Undo any os.environ changes (e.g. from load_dotenv) after every test."""
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)


@pytest.fixture
def valid_env() -> dict[str, str]:
    """A complete, valid set of DB_* variables (fake values, no real server)."""
    return {
        "DB_HOST": "db.example.internal",
        "DB_PORT": "5433",
        "DB_NAME": "sales_warehouse",
        "DB_USER": "etl_user",
        "DB_PASSWORD": "S3cret-Unit-Test-Pw",
        "DB_SSLMODE": "prefer",
    }


@pytest.fixture
def fake_config() -> DatabaseConfig:
    """A config object pointing at a non-existent server."""
    return DatabaseConfig(
        host="db.example.internal",
        port=5433,
        dbname="sales_warehouse",
        user="etl_user",
        password="S3cret-Unit-Test-Pw",
    )
