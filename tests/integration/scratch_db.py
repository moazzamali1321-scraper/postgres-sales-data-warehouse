"""Phase 11: short-lived scratch databases for integration tests (pipeline, restore).

A scratch database is created next to the configured test database, on the same
server, and is dropped again afterwards. Its name is generated here and must

* start with ``p11s_`` (so only databases made by this helper can ever be dropped),
* end with ``_test``,
* differ from DB_NAME and from the configured test database.

Every guard is checked again immediately before ``DROP DATABASE``.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace

from psycopg import sql

from src.database.config import DatabaseConfig, validate_test_database_name
from src.database.connection import database_connection

SCRATCH_PREFIX = "p11s_"


class UnsafeScratchDatabaseError(RuntimeError):
    """Raised when a scratch database name fails a guard; nothing is dropped."""


def scratch_name(label: str) -> str:
    return f"{SCRATCH_PREFIX}{label}_{uuid.uuid4().hex[:8]}_test"


def assert_droppable(name: str, base: DatabaseConfig) -> None:
    main_name = os.environ.get("DB_NAME", "").strip()
    if not name.startswith(SCRATCH_PREFIX):
        raise UnsafeScratchDatabaseError(f"refusing to drop {name!r}: not a scratch database")
    validate_test_database_name(name, "scratch database", main_name or None)
    if name == base.dbname or (main_name and name.lower() == main_name.lower()):
        raise UnsafeScratchDatabaseError(f"refusing to drop {name!r}: it is a configured database")


def drop_scratch(base: DatabaseConfig, name: str) -> None:
    assert_droppable(name, base)
    with database_connection(base, dbname=base.maintenance_db, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


@contextmanager
def scratch_database(base: DatabaseConfig, label: str, *, create: bool = True) -> Iterator[DatabaseConfig]:
    """Yield a config for a new empty scratch database (or only its name, ``create=False``); drop it after."""
    name = scratch_name(label)
    assert_droppable(name, base)
    config = replace(base, dbname=name)
    if create:
        with database_connection(base, dbname=base.maintenance_db, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE DATABASE {} WITH ENCODING 'UTF8' TEMPLATE template0").format(
                sql.Identifier(name)))
    try:
        yield config
    finally:
        drop_scratch(base, name)
