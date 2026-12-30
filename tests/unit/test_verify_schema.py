"""Unit tests for the schema specification and verify_schema logic (no database)."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

import pytest

from src.database import schema_spec as spec
from src.database import verify_schema as vs
from src.database.connection import DatabaseConnectionError

# ---- specification self-consistency -----------------------------------------


def _columns(table: str) -> dict[str, spec.ColumnSpec]:
    return {c.name: c for c in spec.TABLE_COLUMNS[table]}


def test_spec_has_the_six_star_schema_tables():
    assert spec.EXPECTED_TABLES == (
        "dim_date",
        "dim_customer",
        "dim_product",
        "dim_location",
        "dim_ship_mode",
        "fact_sales",
    )


@pytest.mark.parametrize("table", spec.EXPECTED_TABLES)
def test_every_table_has_identical_audit_columns(table):
    """R2: created_at + updated_at, NOT NULL, default now(), on all six tables."""
    cols = _columns(table)
    for name in ("created_at", "updated_at"):
        assert cols[name] == spec.ColumnSpec(name, "timestamp with time zone", default="now()")
    assert "loaded_at" not in cols


def test_identity_keys():
    for table, key in spec.UNKNOWN_MEMBER_TABLES.items():
        assert _columns(table)[key].identity
    assert _columns("fact_sales")["sales_key"].identity
    assert not any(c.identity for c in spec.TABLE_COLUMNS["dim_date"])


def test_dim_date_has_iso_year_and_week():
    cols = _columns("dim_date")
    assert cols["iso_year"].data_type == cols["iso_week"].data_type == "smallint"


def test_generated_and_nullable_fact_columns():
    cols = _columns("fact_sales")
    generated = sorted(name for name, c in cols.items() if c.generated)
    assert generated == ["cost_amount", "discount_amount", "gross_sales_amount"]
    nullable = sorted(name for name, c in cols.items() if not c.not_null)
    assert nullable == ["batch_id", "cost_amount", "discount_amount", "gross_sales_amount"]


def test_product_business_key_is_composite():
    assert spec.TABLE_CONSTRAINTS["dim_product"]["uq_dim_product_id_name"] == "u"


def test_foreign_keys_and_indexes_reference_real_columns():
    fact = _columns("fact_sales")
    for column, ref_table, ref_column in spec.FACT_FOREIGN_KEYS.values():
        assert column in fact and ref_column in _columns(ref_table)
    for table, column in spec.SECONDARY_INDEXES.values():
        assert column in _columns(table)
    fk_columns = {c for c, _, _ in spec.FACT_FOREIGN_KEYS.values()}
    indexed = {c for _, c in spec.SECONDARY_INDEXES.values()}
    assert fk_columns <= indexed and "order_id" in indexed


def test_business_requirement_columns_exist():
    """Traceability (docs/data_model.md section 7): every BR-01..BR-15 column exists."""
    needed = {
        "fact_sales": [
            "sales_amount", "order_id", "quantity", "product_key", "customer_key", "location_key",
            "ship_mode_key", "order_date_key", "ship_date_key", "discount_rate", "discount_amount",
            "gross_sales_amount", "profit_amount", "cost_amount",
        ],
        "dim_date": ["year", "year_month"],
        "dim_product": ["product_name", "category", "sub_category"],
        "dim_customer": ["customer_name", "segment"],
        "dim_location": ["region", "state", "city"],
        "dim_ship_mode": ["ship_mode_name"],
    }
    for table, columns in needed.items():
        assert set(columns) <= set(_columns(table)), table


# ---- comparison logic --------------------------------------------------------


def _live(table: str) -> dict[str, tuple]:
    return {
        c.name: (c.data_type, c.not_null, "a" if c.identity else "", "s" if c.generated else "", c.default)
        for c in spec.TABLE_COLUMNS[table]
    }


def _all_live() -> dict[str, dict[str, tuple]]:
    return {table: _live(table) for table in spec.EXPECTED_TABLES}


def test_compare_columns_identical_is_clean():
    assert vs.compare_columns(spec.TABLE_COLUMNS, _all_live()) == []


@pytest.mark.parametrize(
    ("mutate", "expected_fragment"),
    [
        (lambda live: live.pop("dim_ship_mode"), "missing table warehouse.dim_ship_mode"),
        (lambda live: live["dim_date"].pop("iso_year"), "dim_date: missing column iso_year"),
        (lambda live: live["dim_customer"].update(extra=("text", False, "", "", None)), "unexpected column extra"),
        (
            lambda live: live["dim_product"].update(product_name=("character varying(100)", True, "", "", None)),
            "type 'character varying(100)'",
        ),
        (
            lambda live: live["fact_sales"].update(batch_id=("bigint", True, "", "", None)),
            "fact_sales.batch_id: NOT NULL is True",
        ),
        (
            lambda live: live["dim_customer"].update(customer_key=("integer", True, "d", "", None)),
            "identity is 'd'",
        ),
        (
            lambda live: live["fact_sales"].update(cost_amount=("numeric(14,4)", False, "", "", None)),
            "generated is ''",
        ),
        (
            lambda live: live["dim_location"].update(
                created_at=("timestamp with time zone", True, "", "", "CURRENT_TIMESTAMP")
            ),
            "default 'CURRENT_TIMESTAMP'",
        ),
        (lambda live: live.update(stray_table={}), "unexpected table warehouse.stray_table"),
    ],
)
def test_compare_columns_reports_differences(mutate, expected_fragment):
    live = _all_live()
    mutate(live)
    problems = vs.compare_columns(spec.TABLE_COLUMNS, live)
    assert any(expected_fragment in p for p in problems), problems


def test_compare_named():
    assert vs.compare_named("index", {"a": 1}, {"a": 1}) == []
    assert vs.compare_named("index", {"a": 1, "b": 2}, {"a": 9}) == ["missing index b", "index a: found 9, expected 1"]


# ---- command-line behaviour --------------------------------------------------


def _env_file(tmp_path: Path, monkeypatch) -> Path:
    for var in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD", "LOG_LEVEL"):
        monkeypatch.delenv(var, raising=False)
    path = tmp_path / ".env"
    path.write_text("DB_HOST=localhost\nDB_PORT=5432\nDB_NAME=sales_warehouse\nDB_USER=u\nDB_PASSWORD=Pw-Secret-9\n")
    return path


def test_main_config_error(tmp_path, monkeypatch):
    for var in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER"):
        monkeypatch.delenv(var, raising=False)
    empty = tmp_path / ".env"
    empty.write_text("")
    assert vs.main(["--env-file", str(empty)]) == vs.EXIT_CONFIG


def test_main_connection_error(tmp_path, monkeypatch, caplog):
    def _fail(config):
        raise DatabaseConnectionError("Could not connect to PostgreSQL at u@localhost:5432/sales_warehouse")

    monkeypatch.setattr(vs, "database_connection", _fail)
    assert vs.main(["--env-file", str(_env_file(tmp_path, monkeypatch))]) == vs.EXIT_CONNECT
    assert "Pw-Secret-9" not in caplog.text


@contextmanager
def _dummy_connection(config):
    yield object()


def test_main_mismatch_and_success(tmp_path, monkeypatch, caplog):
    env = str(_env_file(tmp_path, monkeypatch))
    monkeypatch.setattr(vs, "database_connection", _dummy_connection)
    monkeypatch.setattr(vs, "verify_etl", lambda conn: [])
    monkeypatch.setattr(vs, "verify_load", lambda conn: [])
    monkeypatch.setattr(vs, "verify_quality", lambda conn: [])
    monkeypatch.setattr(vs, "verify_warehouse", lambda conn: ["missing table warehouse.fact_sales"])
    assert vs.main(["--env-file", env]) == vs.EXIT_MISMATCH
    assert "MISMATCH: missing table warehouse.fact_sales" in caplog.text

    monkeypatch.setattr(vs, "verify_warehouse", lambda conn: [])
    monkeypatch.setattr(vs, "row_counts", lambda conn: dict.fromkeys(spec.EXPECTED_TABLES, 0))
    assert vs.main(["--env-file", env]) == vs.EXIT_OK
    assert "Schema verification PASSED" in caplog.text

    monkeypatch.setattr(vs, "verify_etl", lambda conn: ["missing table audit.batch_log"])
    assert vs.main(["--env-file", env]) == vs.EXIT_MISMATCH
    assert "MISMATCH: missing table audit.batch_log" in caplog.text

    monkeypatch.setattr(vs, "verify_etl", lambda conn: [])
    monkeypatch.setattr(vs, "verify_load", lambda conn: ["missing table audit.watermark"])
    assert vs.main(["--env-file", env]) == vs.EXIT_MISMATCH
    assert "MISMATCH: missing table audit.watermark" in caplog.text

    monkeypatch.setattr(vs, "verify_load", lambda conn: [])
    assert vs.main(["--env-file", env]) == vs.EXIT_OK
    assert "Load objects PASSED" in caplog.text

    monkeypatch.setattr(vs, "verify_quality", lambda conn: ["missing table audit.quality_run"])
    assert vs.main(["--env-file", env]) == vs.EXIT_MISMATCH
    assert "MISMATCH: missing table audit.quality_run" in caplog.text

    monkeypatch.setattr(vs, "verify_quality", lambda conn: [])
    assert vs.main(["--env-file", env]) == vs.EXIT_OK
    assert "Quality objects PASSED: 2 quality tables, 18 constraints, 1 foreign keys, 2 indexes, 1 view(s)" \
        in caplog.text
