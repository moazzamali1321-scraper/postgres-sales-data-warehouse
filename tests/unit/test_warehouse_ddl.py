"""Unit tests for the Phase 3 warehouse DDL scripts and init_db ordering (no database)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from src.database import init_db
from src.database import schema_spec as spec
from src.database.config import PROJECT_ROOT, DatabaseConfig

DDL_DIR = PROJECT_ROOT / "sql" / "ddl" / "warehouse"
EXPECTED_FILES = [
    "01_dim_date.sql",
    "02_dim_customer.sql",
    "03_dim_product.sql",
    "04_dim_location.sql",
    "05_dim_ship_mode.sql",
    "06_fact_sales.sql",
    "07_seed_unknown_members.sql",
    "08_populate_dim_date.sql",
    "09_v_fact_sales_measures.sql",
]
ETL_FILES = [
    "01_batch_log.sql",
    "01_stg_sales_raw.sql",
    "02_v_stg_sales_raw_fields.sql",
    "03_stg_sales_clean.sql",
    "02_rejected_rows.sql",
    "03_dq_results.sql",
]

LOAD_FILES = [
    "01_load_log.sql",
    "02_load_check_results.sql",
    "03_watermark.sql",
    "04_fact_sales_batch_fk.sql",
    "05_v_incremental_load_audit.sql",
]
QUALITY_FILES = [
    "01_quality_run.sql",
    "02_quality_baseline.sql",
    "03_v_quality_check_history.sql",
]
ALL_SQL = sorted((PROJECT_ROOT / "sql").rglob("*.sql"))


def _sql(name: str) -> str:
    return (DDL_DIR / name).read_text(encoding="utf-8")


def _without_comments(text: str) -> str:
    return "\n".join(line.split("--", 1)[0] for line in text.splitlines())


def test_expected_ddl_files_exist_in_order():
    assert [p.name for p in init_db.warehouse_ddl_scripts()] == EXPECTED_FILES


@pytest.mark.parametrize("path", ALL_SQL, ids=lambda p: p.name)
def test_no_destructive_statements(path: Path):
    """Project rule: never DROP, TRUNCATE or DELETE in implementation scripts."""
    assert not re.search(r"\b(DROP|TRUNCATE|DELETE)\b", path.read_text(encoding="utf-8"), re.IGNORECASE)


@pytest.mark.parametrize("name", EXPECTED_FILES)
def test_ddl_is_rerunnable_plain_sql(name: str):
    code = _without_comments(_sql(name)).upper()
    assert not re.search(r"^\s*\\", _sql(name), re.MULTILINE), "psql meta-commands are not allowed"
    assert "BEGIN;" in code and "COMMIT;" in code
    for statement in re.findall(r"CREATE\s+(?:UNIQUE\s+)?(TABLE|INDEX|SCHEMA)\s+(\S+\s+\S+\s+\S+)", code):
        assert statement[1].startswith("IF NOT EXISTS"), f"CREATE {statement[0]} without IF NOT EXISTS"
    if "INSERT INTO" in code:
        assert code.count("INSERT INTO") == code.count("ON CONFLICT"), "every INSERT needs ON CONFLICT"


def test_tables_are_created_only_in_warehouse_schema():
    tables = []
    for name in EXPECTED_FILES:
        tables += re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)\.(\w+)", _sql(name))
    assert sorted(t for _, t in tables) == sorted(spec.EXPECTED_TABLES)
    assert {schema for schema, _ in tables} == {"warehouse"}


def test_overriding_system_value_only_in_seed_script():
    users = [p.name for p in ALL_SQL if "OVERRIDING SYSTEM VALUE" in _without_comments(p.read_text(encoding="utf-8"))]
    assert users == ["07_seed_unknown_members.sql"]
    python_users = [
        p.name
        for p in (PROJECT_ROOT / "src").rglob("*.py")
        if "OVERRIDING SYSTEM VALUE" in p.read_text(encoding="utf-8")
    ]
    assert python_users == []
    seeds = _without_comments(_sql("07_seed_unknown_members.sql"))
    assert seeds.count("OVERRIDING SYSTEM VALUE") == 4
    assert re.findall(r"VALUES \((-?\d+)", seeds) == ["-1", "-1", "-1", "-1"]


def test_generated_columns_are_stored_with_approved_formulas():
    fact = " ".join(_without_comments(_sql("06_fact_sales.sql")).split())
    assert fact.count("GENERATED ALWAYS AS (") == 3
    assert fact.count(") STORED") == 3
    assert "VIRTUAL" not in fact.upper()
    assert (
        "gross_sales_amount numeric(14,4) GENERATED ALWAYS AS ( "
        "ROUND(sales_amount / NULLIF(1 - discount_rate, 0), 4) ) STORED"
    ) in fact
    assert (
        "discount_amount numeric(14,4) GENERATED ALWAYS AS ( "
        "ROUND(sales_amount / NULLIF(1 - discount_rate, 0) - sales_amount, 4) ) STORED"
    ) in fact
    assert "cost_amount numeric(14,4) GENERATED ALWAYS AS ( sales_amount - profit_amount ) STORED" in fact


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("02_dim_customer.sql", "customer_key"),
        ("03_dim_product.sql", "product_key"),
        ("04_dim_location.sql", "location_key"),
        ("05_dim_ship_mode.sql", "ship_mode_key"),
    ],
)
def test_dimension_keys_allow_only_unknown_or_positive(name, key):
    """R4 (corrected): the four non-date dimensions allow -1 or > 0."""
    code = _sql(name)
    assert f"CHECK ({key} = -1 OR {key} > 0)" in code
    assert re.search(rf"{key}\s+\w+\s+GENERATED ALWAYS AS IDENTITY", code)


def test_fact_key_must_be_positive_and_date_key_is_not_identity():
    """R4 (corrected): fact_sales has no Unknown member; dim_date uses YYYYMMDD keys."""
    assert "CHECK (sales_key > 0)" in _sql("06_fact_sales.sql")
    assert "sales_key = -1" not in _sql("06_fact_sales.sql")
    assert "IDENTITY" not in _sql("01_dim_date.sql")


def test_every_spec_object_is_named_in_the_ddl():
    ddl = "\n".join(_sql(name) for name in EXPECTED_FILES)
    for table, columns in spec.TABLE_COLUMNS.items():
        assert f"warehouse.{table}" in ddl
        for column in columns:
            assert re.search(rf"\b{column.name}\b", ddl), f"{table}.{column.name} missing from DDL"
    for constraints in spec.TABLE_CONSTRAINTS.values():
        for name in constraints:
            assert f"CONSTRAINT {name} " in ddl
    for name in spec.FACT_FOREIGN_KEYS:
        assert f"CONSTRAINT {name} FOREIGN KEY" in ddl
    for name in spec.SECONDARY_INDEXES:
        assert f"CREATE INDEX IF NOT EXISTS {name} " in ddl
    for view, columns in spec.WAREHOUSE_VIEWS.items():
        assert f"CREATE OR REPLACE VIEW {view} AS" in ddl
        for column in columns:
            assert re.search(rf"\b{column}\b", ddl), f"{view}.{column} missing from DDL"


def test_unit_price_view_uses_safe_division_and_stores_nothing():
    code = _without_comments(_sql("09_v_fact_sales_measures.sql"))
    assert "f.gross_sales_amount / NULLIF(f.quantity, 0) AS unit_price_gross" in code
    assert "f.sales_amount / NULLIF(f.quantity, 0)       AS unit_price_net" in code
    assert not re.search(r"\b(INSERT|UPDATE|ALTER|CREATE TABLE)\b", code)


def test_dim_date_population_range_and_iso_fields():
    code = _sql("08_populate_dim_date.sql")
    assert "DATE '2014-01-01'" in code and "DATE '2018-12-31'" in code
    for field in ("ISOYEAR", "WEEK", "ISODOW"):
        assert f"EXTRACT({field} FROM d)" in code


# ---- init_db orchestration -------------------------------------------------


@pytest.fixture
def recorded_calls(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(init_db, "create_database_if_missing", lambda config: calls.append("create_db"))
    monkeypatch.setattr(init_db, "apply_sql_script", lambda config, script: calls.append(script.name))
    return calls


def test_initialise_applies_schemas_then_ddl_in_order(fake_config: DatabaseConfig, recorded_calls):
    init_db.initialise_database(fake_config)
    assert recorded_calls == [
        "create_db", "02_create_schemas.sql", *EXPECTED_FILES, *ETL_FILES, *LOAD_FILES, *QUALITY_FILES
    ]


def test_initialise_without_load(fake_config: DatabaseConfig, recorded_calls):
    init_db.initialise_database(fake_config, include_load=False)
    assert recorded_calls == ["create_db", "02_create_schemas.sql", *EXPECTED_FILES, *ETL_FILES]


def test_load_ddl_scripts_exist_in_order():
    assert [s.name for s in init_db.LOAD_DDL_SCRIPTS] == LOAD_FILES
    assert all(s.is_file() and s.parent.name == "load" for s in init_db.LOAD_DDL_SCRIPTS)


def test_initialise_without_etl(fake_config: DatabaseConfig, recorded_calls):
    init_db.initialise_database(fake_config, include_etl=False)
    assert recorded_calls == ["create_db", "02_create_schemas.sql", *EXPECTED_FILES]


def test_initialise_schemas_only(fake_config: DatabaseConfig, recorded_calls):
    init_db.initialise_database(fake_config, create_database=False, include_warehouse=False, include_etl=False)
    assert recorded_calls == ["02_create_schemas.sql"]


def test_initialise_fails_clearly_without_ddl(fake_config, recorded_calls, monkeypatch, tmp_path):
    monkeypatch.setattr(init_db, "WAREHOUSE_DDL_DIR", tmp_path)
    with pytest.raises(FileNotFoundError, match="No warehouse DDL scripts"):
        init_db.initialise_database(fake_config)


def test_main_test_flag_uses_test_settings(monkeypatch, tmp_path):
    # Real environment variables override .env by design, so clear any TEST_DB_* first.
    for suffix in ("HOST", "PORT", "NAME", "USER", "PASSWORD", "SSLMODE"):
        monkeypatch.delenv(f"TEST_DB_{suffix}", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "TEST_DB_HOST=localhost\nTEST_DB_PORT=5432\nTEST_DB_NAME=sales_warehouse_test\nTEST_DB_USER=u\n",
        encoding="utf-8",
    )
    seen = {}
    monkeypatch.setattr(
        init_db, "initialise_database", lambda config, **kwargs: seen.update(db=config.dbname, **kwargs)
    )
    assert init_db.main(["--env-file", str(env_file), "--test", "--schemas-only"]) == 0
    assert seen == {
        "db": "sales_warehouse_test", "create_database": True, "include_warehouse": False, "include_etl": False,
        "include_load": False,
    }
