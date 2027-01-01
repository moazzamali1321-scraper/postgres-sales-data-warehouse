"""Static checks on Phase 4 SQL and on consistency between the Python spec and the SQL."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from src.database import schema_spec
from src.database.init_db import ETL_DDL_SCRIPTS, PROJECT_ROOT
from src.etl import validation
from src.etl.source_spec import (
    ALLOWED_VALUES,
    CHECKS,
    EXPECTED_HEADER,
    FILE_CHECKS,
    HEADER_TO_COLUMN,
    MAX_LENGTHS,
    ROW_RULES,
)
from src.etl.validation import QUALITY_SCRIPTS, TRANSFORM_SCRIPTS, DQResult, check_status

SQL_DIR = PROJECT_ROOT / "sql"
SRC_DIR = PROJECT_ROOT / "src"
ETL_DDL_NAMES = [p.relative_to(SQL_DIR / "ddl").as_posix() for p in ETL_DDL_SCRIPTS]


def strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"--[^\n]*", "", text)


def read(path: Path) -> str:
    return strip_comments(path.read_text(encoding="utf-8"))


# ---- destructive statements ----


@pytest.mark.parametrize("path", sorted(SQL_DIR.rglob("*.sql")), ids=lambda p: p.relative_to(SQL_DIR).as_posix())
def test_no_destructive_sql_in_project_scripts(path):
    assert not re.search(r"\b(DELETE\s+FROM|DROP\s+\w+|TRUNCATE)\b", read(path), re.I), path


# Phase 11 (G12, approved): the only exception is the explicit, separate removal of a restore
# database (``verify_restore drop``), which repeats the *_test name guard and needs --confirm.
DROP_ALLOWED = {"src/database/verify_restore.py": 'sql.SQL("DROP DATABASE {}")'}


def test_no_destructive_sql_in_production_python():
    pattern = re.compile(r"\b(DELETE\s+FROM|DROP\s+(TABLE|SCHEMA|DATABASE|VIEW|FUNCTION|INDEX)|TRUNCATE\b)", re.I)
    offenders = []
    for path in SRC_DIR.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        allowed = DROP_ALLOWED.get(path.relative_to(PROJECT_ROOT).as_posix())
        if allowed is not None:
            assert text.count(allowed) == 1, path  # exactly the one guarded statement
            text = text.replace(allowed, "")
        if pattern.search(text):
            offenders.append(str(path))
    assert offenders == []


def test_cleanup_module_is_not_imported_by_production_code():
    offenders = [str(p) for p in SRC_DIR.rglob("*.py") if "cleanup" in p.read_text(encoding="utf-8")]
    assert offenders == []


# ---- idempotent DDL ----


@pytest.mark.parametrize("name", ETL_DDL_NAMES)
def test_etl_ddl_is_idempotent(name):
    text = read(SQL_DIR / "ddl" / name)
    for match in re.finditer(r"\bCREATE\s+(\w+(?:\s+\w+)?)", text, re.I):
        head = text[match.start(): match.start() + 60].upper()
        assert "IF NOT EXISTS" in head or "OR REPLACE" in head, head


def test_etl_ddl_list_covers_every_audit_and_staging_file():
    on_disk = {p.relative_to(SQL_DIR / "ddl").as_posix() for p in (SQL_DIR / "ddl").glob("*/*.sql")
               if p.parent.name in ("audit", "staging")}
    assert set(ETL_DDL_NAMES) == on_disk
    assert len(ETL_DDL_NAMES) == len(set(ETL_DDL_NAMES)) == 6


def test_etl_ddl_order_creates_parents_first():
    order = ETL_DDL_NAMES
    assert order.index("audit/01_batch_log.sql") < order.index("staging/01_stg_sales_raw.sql")
    assert order.index("staging/01_stg_sales_raw.sql") < order.index("staging/02_v_stg_sales_raw_fields.sql")
    assert order.index("staging/01_stg_sales_raw.sql") < order.index("audit/02_rejected_rows.sql")


def test_field_count_is_stored_integer():
    text = read(SQL_DIR / "ddl" / "staging" / "01_stg_sales_raw.sql")
    assert re.search(r"field_count\s+integer\s+GENERATED\s+ALWAYS\s+AS", text, re.I)
    assert re.search(r"\)\s*STORED", text, re.I)


# ---- transforms and quality checks ----


def test_transform_and_quality_files_exist():
    for name in TRANSFORM_SCRIPTS:
        assert (validation.TRANSFORM_DIR / name).is_file(), name
    for name in QUALITY_SCRIPTS.values():
        assert (validation.QUALITY_DIR / name).is_file(), name
    assert {p.name for p in validation.QUALITY_DIR.glob("*.sql")} == set(QUALITY_SCRIPTS.values())


@pytest.mark.parametrize("name", TRANSFORM_SCRIPTS)
def test_transforms_are_insert_only_and_batch_scoped(name):
    text = read(validation.TRANSFORM_DIR / name)
    assert not re.search(r"\bUPDATE\b", text, re.I)
    assert "%(batch_id)s" in text
    assert re.search(r"\bINSERT\s+INTO\b", text, re.I)


@pytest.mark.parametrize("code", sorted(QUALITY_SCRIPTS))
def test_quality_checks_are_read_only(code):
    text = read(validation.QUALITY_DIR / QUALITY_SCRIPTS[code])
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|MERGE)\b", text, re.I)
    assert "%(batch_id)s" in text
    assert "affected_count" in text and "details" in text
    placeholders = set(re.findall(r"%\((\w+)\)s", text))
    assert placeholders <= {"batch_id", "rows_read", "max_reject_pct"}
    assert not re.search(r"(?<!%)%(?![(%])", text), "literal % must be written as %%"


def test_b04_uses_exact_numeric_types_only():
    text = read(validation.QUALITY_DIR / QUALITY_SCRIPTS["B04"]).lower()
    assert "::numeric" in text and "::bigint" in text
    assert not re.search(r"\b(float4?|float8|real|double precision)\b", text)
    assert text.count("except") >= 2  # distinct Order IDs compared in both directions


def test_b03_uses_integer_arithmetic_on_the_threshold():
    text = read(validation.QUALITY_DIR / QUALITY_SCRIPTS["B03"])
    assert "* 100" in text.replace("*100", "* 100")
    assert "%(max_reject_pct)s" in text


# ---- Python spec <-> SQL consistency ----


def test_header_maps_to_staging_columns_in_order():
    assert list(HEADER_TO_COLUMN) == list(EXPECTED_HEADER)
    assert list(HEADER_TO_COLUMN.values()) == list(schema_spec.STAGING_FIELD_COLUMNS)
    assert len(EXPECTED_HEADER) == 21


def test_view_positions_match_spec():
    text = read(SQL_DIR / "ddl" / "staging" / "02_v_stg_sales_raw_fields.sql")
    found = dict(
        (column, int(position))
        for position, column in re.findall(r"raw_record\s*->>\s*(\d+)\s*,[^)]*\)\s*AS\s+(\w+)", text)
    )
    expected = {column: i for i, column in enumerate(schema_spec.STAGING_FIELD_COLUMNS)}
    assert found == expected


def test_r02_positions_match_spec():
    text = read(validation.TRANSFORM_DIR / "02_reject_invalid_values.sql")
    pairs = dict((name, int(pos)) for pos, name in re.findall(r"\((\d+),\s*'(\w+)'\)", text))
    assert pairs == {column: i + 1 for i, column in enumerate(schema_spec.STAGING_FIELD_COLUMNS)}


def test_r11_allowed_values_match_spec():
    text = read(validation.TRANSFORM_DIR / "02_reject_invalid_values.sql")
    for column, allowed in ALLOWED_VALUES.items():
        match = re.search(rf"\('{column}',[^(]*?ARRAY\[([^\]]+)\]", text)
        assert match, column
        assert tuple(re.findall(r"'([^']+)'", match.group(1))) == allowed


def test_r13_lengths_match_spec_and_clean_table():
    text = read(validation.TRANSFORM_DIR / "02_reject_invalid_values.sql")
    found = {name: int(n) for name, n in re.findall(r"\('(\w+)',\s*v\.\w+,\s*v\.raw_record ->> \d+,\s*(\d+)\)", text)}
    assert found == MAX_LENGTHS
    clean_columns = {c.name: c.data_type for c in schema_spec.ETL_TABLE_COLUMNS["staging.stg_sales_clean"]}
    for column, length in MAX_LENGTHS.items():
        assert clean_columns[column] == f"character varying({length})", column


def test_check_registry_is_complete():
    assert FILE_CHECKS == tuple(f"F{n:02d}" for n in range(1, 8))
    assert ROW_RULES == tuple(f"R{n:02d}" for n in range(1, 14))
    assert [c for c in CHECKS if c[0] in "BWI"] == list(QUALITY_SCRIPTS)
    assert len(CHECKS) == 33
    severities = {code: sev for code, (_, sev) in CHECKS.items()}
    assert {severities[c] for c in FILE_CHECKS} == {"BLOCKING"}
    assert {severities[c] for c in ROW_RULES} == {"ROW"}
    assert {severities[c] for c in ("B01", "B02", "B03", "B04")} == {"BLOCKING"}
    assert {severities[c] for c in ("W01", "W02", "W03", "W04", "W05")} == {"WARNING"}
    assert {severities[c] for c in ("I01", "I02", "I03", "I04")} == {"INFO"}


@pytest.mark.parametrize(
    ("severity", "count", "status"),
    [
        ("BLOCKING", 0, "PASS"), ("BLOCKING", 1, "FAIL"),
        ("ROW", 0, "PASS"), ("ROW", 3, "FAIL"),
        ("WARNING", 0, "PASS"), ("WARNING", 2, "WARN"),
        ("INFO", 0, "PASS"), ("INFO", 9994, "PASS"),
    ],
)
def test_check_status(severity, count, status):
    assert check_status(severity, count) == status


def test_dq_result_properties():
    result = DQResult("W02", 32, {})
    assert (result.severity, result.status) == ("WARNING", "WARN")
    assert result.name == CHECKS["W02"][0]
