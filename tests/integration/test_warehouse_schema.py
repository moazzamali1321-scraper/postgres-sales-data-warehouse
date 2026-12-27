"""Phase 3 integration tests: warehouse star schema on the dedicated *_test database.

Structure tests read the catalog. Behaviour tests use ``rollback_conn``: every
insert happens inside a transaction that is rolled back, so nothing persists.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import psycopg
import pytest
from psycopg import errors

from src.database import schema_spec as spec
from src.database.connection import database_connection
from src.database.init_db import initialise_database
from src.database.verify_schema import row_counts, verify_warehouse

pytestmark = pytest.mark.integration

FACT_DEFAULTS = {
    "source_row_id": 900001,
    "order_id": "TEST-0001",
    "order_date_key": 20161108,
    "ship_date_key": 20161111,
    "customer_key": -1,
    "product_key": -1,
    "location_key": -1,
    "ship_mode_key": -1,
    "quantity": 2,
    "sales_amount": Decimal("80"),
    "discount_rate": Decimal("0.2"),
    "profit_amount": Decimal("10"),
}


def insert_fact(conn: psycopg.Connection, **overrides) -> dict:
    """Insert one fact row inside a savepoint and return its stored values."""
    row = {**FACT_DEFAULTS, **overrides}
    columns = ", ".join(row)
    placeholders = ", ".join(f"%({c})s" for c in row)
    with conn.transaction():
        cur = conn.execute(
            f"INSERT INTO warehouse.fact_sales ({columns}) VALUES ({placeholders}) "
            "RETURNING sales_key, gross_sales_amount, discount_amount, cost_amount, batch_id, created_at, updated_at",
            row,
        )
        names = [d.name for d in cur.description]
        return dict(zip(names, cur.fetchone(), strict=True))


def expect_violation(conn, error_class, constraint, statement, params=None):
    """Run a statement in a savepoint and assert it fails with the given error/constraint."""
    with pytest.raises(error_class) as excinfo, conn.transaction():
        conn.execute(statement, params)
    if constraint is not None:
        assert excinfo.value.diag.constraint_name == constraint
    return excinfo.value


# ---- structure ----------------------------------------------------------------


def test_schema_matches_specification(initialised_test_db):
    with database_connection(initialised_test_db) as conn:
        assert verify_warehouse(conn) == []


def test_phase_3_state_only_seed_data(initialised_test_db):
    with database_connection(initialised_test_db) as conn:
        counts = row_counts(conn)
    assert counts == {
        "dim_date": 1826,
        "dim_customer": 1,
        "dim_product": 1,
        "dim_location": 1,
        "dim_ship_mode": 1,
        "fact_sales": 0,
    }


def _catalog_snapshot(conn) -> tuple:
    objects = conn.execute(
        "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'warehouse'"
    ).fetchone()[0]
    constraints = conn.execute(
        "SELECT count(*) FROM pg_constraint k JOIN pg_namespace n ON n.oid = k.connamespace "
        "WHERE n.nspname = 'warehouse' AND k.contype IN ('p','u','c','f')"
    ).fetchone()[0]
    indexes = conn.execute("SELECT count(*) FROM pg_indexes WHERE schemaname = 'warehouse'").fetchone()[0]
    return objects, constraints, indexes, tuple(sorted(row_counts(conn).items()))


def test_initialisation_rerun_changes_nothing(initialised_test_db):
    with database_connection(initialised_test_db) as conn:
        before = _catalog_snapshot(conn)
    initialise_database(initialised_test_db)
    initialise_database(initialised_test_db)
    with database_connection(initialised_test_db) as conn:
        after = _catalog_snapshot(conn)
    assert after == before
    # 37 p/u/c + 6 star FKs + fk_fact_sales_batch (Phase 5, P5-05); 12 constraint indexes + 7 secondary
    assert before[1] == 44 and before[2] == 19


def test_verify_detects_schema_drift(rollback_conn):
    rollback_conn.execute("ALTER TABLE warehouse.dim_customer ALTER COLUMN customer_name TYPE varchar(50)")
    problems = verify_warehouse(rollback_conn)
    assert any("dim_customer.customer_name: type 'character varying(50)'" in p for p in problems)


def test_identity_sequences_start_at_one(rollback_conn):
    for table, column in [*spec.UNKNOWN_MEMBER_TABLES.items(), ("fact_sales", "sales_key")]:
        start, step = rollback_conn.execute(
            "SELECT s.start_value, s.increment_by FROM pg_sequences s "
            "WHERE format('%%I.%%I', s.schemaname, s.sequencename) = pg_get_serial_sequence(%s, %s)",
            (f"warehouse.{table}", column),
        ).fetchone()
        assert (start, step) == (1, 1), table


# ---- dim_date -----------------------------------------------------------------


def test_dim_date_complete_and_contiguous(rollback_conn):
    rows, first, last, span, bad_keys = rollback_conn.execute(
        "SELECT count(*), min(full_date), max(full_date), max(full_date) - min(full_date) + 1, "
        "count(*) FILTER (WHERE date_key <> to_char(full_date, 'YYYYMMDD')::int) FROM warehouse.dim_date"
    ).fetchone()
    assert (rows, first, last, span, bad_keys) == (1826, date(2014, 1, 1), date(2018, 12, 31), 1826, 0)
    assert rollback_conn.execute("SELECT count(*) FROM warehouse.dim_date WHERE date_key = 20160229").fetchone()[0] == 1


def test_dim_date_weekend_count(rollback_conn):
    days = [date(2014, 1, 1) + timedelta(n) for n in range(1826)]
    expected = sum(d.isoweekday() >= 6 for d in days)
    actual = rollback_conn.execute("SELECT count(*) FROM warehouse.dim_date WHERE is_weekend").fetchone()[0]
    assert actual == expected


def test_dim_date_attributes_for_a_known_day(rollback_conn):
    row = rollback_conn.execute(
        "SELECT year, quarter, month, month_name, year_month, day_of_month, day_of_week, day_name, "
        "iso_year, iso_week, is_weekend FROM warehouse.dim_date WHERE date_key = 20161108"
    ).fetchone()
    assert row == (2016, 4, 11, "November", "2016-11", 8, 2, "Tuesday", 2016, 45, False)


@pytest.mark.parametrize(
    ("day", "iso_year", "iso_week"),
    [
        (date(2014, 12, 29), 2015, 1),
        (date(2015, 12, 31), 2015, 53),
        (date(2016, 1, 1), 2015, 53),
        (date(2016, 1, 3), 2015, 53),
        (date(2016, 1, 4), 2016, 1),
        (date(2017, 1, 1), 2016, 52),
        (date(2017, 1, 2), 2017, 1),
        (date(2018, 12, 31), 2019, 1),
    ],
)
def test_iso_year_and_week_at_year_boundaries(rollback_conn, day, iso_year, iso_week):
    assert day.isocalendar()[:2] == (iso_year, iso_week)  # expectation agrees with Python's ISO 8601
    row = rollback_conn.execute(
        "SELECT iso_year, iso_week, day_of_week FROM warehouse.dim_date WHERE full_date = %s", (day,)
    ).fetchone()
    assert row == (iso_year, iso_week, day.isoweekday())


def test_all_iso_values_match_python(rollback_conn):
    rows = rollback_conn.execute("SELECT full_date, iso_year, iso_week, day_of_week FROM warehouse.dim_date").fetchall()
    mismatches = [r for r in rows if r[0].isocalendar() != (r[1], r[2], r[3])]
    assert mismatches == []


def test_dim_date_has_no_unknown_member(rollback_conn):
    assert rollback_conn.execute("SELECT count(*) FROM warehouse.dim_date WHERE date_key < 0").fetchone()[0] == 0


# ---- unknown members and identity protection ------------------------------------


def test_unknown_member_values(rollback_conn):
    assert rollback_conn.execute(
        "SELECT customer_id, customer_name, segment FROM warehouse.dim_customer WHERE customer_key = -1"
    ).fetchall() == [("UNKNOWN", "Unknown", "Unknown")]
    assert rollback_conn.execute(
        "SELECT product_id, product_name, category, sub_category FROM warehouse.dim_product WHERE product_key = -1"
    ).fetchall() == [("UNKNOWN", "Unknown", "Unknown", "Unknown")]
    assert rollback_conn.execute(
        "SELECT country, region, state, city, postal_code FROM warehouse.dim_location WHERE location_key = -1"
    ).fetchall() == [("Unknown", "Unknown", "Unknown", "Unknown", "00000")]
    assert rollback_conn.execute(
        "SELECT ship_mode_name FROM warehouse.dim_ship_mode WHERE ship_mode_key = -1"
    ).fetchall() == [("Unknown",)]


def test_explicit_key_rejected_without_override(rollback_conn):
    expect_violation(
        rollback_conn,
        errors.GeneratedAlways,
        None,
        "INSERT INTO warehouse.dim_customer (customer_key, customer_id, customer_name, segment) "
        "VALUES (5, 'ZZ-1', 'Test', 'Consumer')",
    )
    expect_violation(
        rollback_conn,
        errors.GeneratedAlways,
        None,
        "INSERT INTO warehouse.fact_sales (sales_key, source_row_id, order_id, order_date_key, ship_date_key, "
        "customer_key, product_key, location_key, ship_mode_key, quantity, sales_amount, discount_rate, profit_amount) "
        "VALUES (7, 900002, 'T', 20161108, 20161111, -1, -1, -1, -1, 1, 10, 0, 1)",
    )


@pytest.mark.parametrize("bad_key", [-5, 0])
@pytest.mark.parametrize(
    ("table", "key", "columns", "values"),
    [
        ("dim_customer", "customer_key", "customer_id, customer_name, segment", "'ZZ-2', 'T', 'Consumer'"),
        (
            "dim_product",
            "product_key",
            "product_id, product_name, category, sub_category",
            "'P-T', 'T', 'Technology', 'Phones'",
        ),
        (
            "dim_location",
            "location_key",
            "country, region, state, city, postal_code",
            "'US', 'West', 'S', 'C', '12345'",
        ),
        ("dim_ship_mode", "ship_mode_key", "ship_mode_name", "'Same Day'"),
    ],
)
def test_override_cannot_insert_other_negative_or_zero_keys(rollback_conn, table, key, columns, values, bad_key):
    expect_violation(
        rollback_conn,
        errors.CheckViolation,
        f"ck_{table}_key",
        f"INSERT INTO warehouse.{table} ({key}, {columns}) OVERRIDING SYSTEM VALUE VALUES ({bad_key}, {values})",
    )


def test_fact_key_cannot_be_negative_even_with_override(rollback_conn):
    expect_violation(
        rollback_conn,
        errors.CheckViolation,
        "ck_fact_sales_key",
        "INSERT INTO warehouse.fact_sales (sales_key, source_row_id, order_id, order_date_key, ship_date_key, "
        "customer_key, product_key, location_key, ship_mode_key, quantity, sales_amount, discount_rate, profit_amount) "
        "OVERRIDING SYSTEM VALUE VALUES (-1, 900003, 'T', 20161108, 20161111, -1, -1, -1, -1, 1, 10, 0, 1)",
    )


def test_normal_insert_gets_positive_key_and_audit_defaults(rollback_conn):
    key, created, updated, now = rollback_conn.execute(
        "INSERT INTO warehouse.dim_customer (customer_id, customer_name, segment) "
        "VALUES ('ZZ-3', 'Test Customer', 'Corporate') RETURNING customer_key, created_at, updated_at, now()"
    ).fetchone()
    assert key > 0
    assert created == updated == now


# ---- product business key -------------------------------------------------------


def test_same_product_id_with_different_name_is_allowed(rollback_conn):
    rollback_conn.execute(
        "INSERT INTO warehouse.dim_product (product_id, product_name, category, sub_category) VALUES "
        "('FUR-BO-TEST', 'Bookcase A', 'Furniture', 'Bookcases'), "
        "('FUR-BO-TEST', 'Bookcase B', 'Furniture', 'Bookcases')"
    )
    expect_violation(
        rollback_conn,
        errors.UniqueViolation,
        "uq_dim_product_id_name",
        "INSERT INTO warehouse.dim_product (product_id, product_name, category, sub_category) "
        "VALUES ('FUR-BO-TEST', 'Bookcase A', 'Furniture', 'Bookcases')",
    )
    rollback_conn.execute(
        "INSERT INTO warehouse.dim_product (product_id, product_name, category, sub_category) "
        "VALUES ('FUR-BO-TEST-2', 'Bookcase A', 'Furniture', 'Bookcases')"
    )


# ---- generated measures ---------------------------------------------------------


@pytest.mark.parametrize(
    ("sales", "discount", "profit", "gross", "discount_amount", "cost"),
    [
        ("80", "0.2", "10", "100.0000", "20.0000", "70.0000"),
        ("261.96", "0", "41.9136", "261.9600", "0.0000", "220.0464"),  # source Row ID 1
        ("22.368", "0.2", "2.5164", "27.9600", "5.5920", "19.8516"),
        ("10", "0.3", "1", "14.2857", "4.2857", "9.0000"),  # rounding to 4 dp
        ("20", "0", "-5", "20.0000", "0.0000", "25.0000"),  # negative profit
    ],
)
def test_generated_measures(rollback_conn, sales, discount, profit, gross, discount_amount, cost):
    row = insert_fact(
        rollback_conn,
        sales_amount=Decimal(sales),
        discount_rate=Decimal(discount),
        profit_amount=Decimal(profit),
    )
    assert (row["gross_sales_amount"], row["discount_amount"], row["cost_amount"]) == (
        Decimal(gross),
        Decimal(discount_amount),
        Decimal(cost),
    )


def test_generated_column_cannot_be_written(rollback_conn):
    expect_violation(
        rollback_conn,
        errors.GeneratedAlways,
        None,
        "INSERT INTO warehouse.fact_sales (source_row_id, order_id, order_date_key, ship_date_key, customer_key, "
        "product_key, location_key, ship_mode_key, quantity, sales_amount, discount_rate, profit_amount, cost_amount) "
        "VALUES (900004, 'T', 20161108, 20161111, -1, -1, -1, -1, 1, 10, 0, 1, 9)",
    )


def test_upsert_recalculates_generated_measures(rollback_conn):
    insert_fact(rollback_conn)
    rollback_conn.execute(
        "INSERT INTO warehouse.fact_sales (source_row_id, order_id, order_date_key, ship_date_key, customer_key, "
        "product_key, location_key, ship_mode_key, quantity, sales_amount, discount_rate, profit_amount) "
        "VALUES (900001, 'TEST-0001', 20161108, 20161111, -1, -1, -1, -1, 2, 90, 0.1, 15) "
        "ON CONFLICT (source_row_id) DO UPDATE SET sales_amount = EXCLUDED.sales_amount, "
        "discount_rate = EXCLUDED.discount_rate, profit_amount = EXCLUDED.profit_amount, updated_at = now()"
    )
    row = rollback_conn.execute(
        "SELECT count(*) OVER (), gross_sales_amount, discount_amount, cost_amount "
        "FROM warehouse.fact_sales WHERE source_row_id = 900001"
    ).fetchone()
    assert row == (1, Decimal("100.0000"), Decimal("10.0000"), Decimal("75.0000"))


def test_discount_of_one_is_a_check_violation_not_division_by_zero(rollback_conn):
    with pytest.raises(errors.CheckViolation) as excinfo:
        insert_fact(rollback_conn, discount_rate=Decimal("1"))
    assert excinfo.value.diag.constraint_name == "ck_fact_sales_discount_rate"


# ---- fact constraints -------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "error_class", "constraint"),
    [
        ({"customer_key": 999999}, errors.ForeignKeyViolation, "fk_fact_sales_customer"),
        ({"product_key": 999999}, errors.ForeignKeyViolation, "fk_fact_sales_product"),
        ({"location_key": 999999}, errors.ForeignKeyViolation, "fk_fact_sales_location"),
        ({"ship_mode_key": 999}, errors.ForeignKeyViolation, "fk_fact_sales_ship_mode"),
        (
            {"order_date_key": 20190101, "ship_date_key": 20190102},
            errors.ForeignKeyViolation,
            "fk_fact_sales_order_date",
        ),
        ({"ship_date_key": 20190102}, errors.ForeignKeyViolation, "fk_fact_sales_ship_date"),
        ({"quantity": 0}, errors.CheckViolation, "ck_fact_sales_quantity"),
        ({"sales_amount": Decimal("0")}, errors.CheckViolation, "ck_fact_sales_sales_amount"),
        ({"discount_rate": Decimal("-0.1")}, errors.CheckViolation, "ck_fact_sales_discount_rate"),
        ({"ship_date_key": 20161107}, errors.CheckViolation, "ck_fact_sales_ship_after_order"),
        ({"source_row_id": 0}, errors.CheckViolation, "ck_fact_sales_source_row_id"),
        ({"order_id": None}, errors.NotNullViolation, None),
    ],
)
def test_fact_constraint_violations(rollback_conn, overrides, error_class, constraint):
    with pytest.raises(error_class) as excinfo:
        insert_fact(rollback_conn, **overrides)
    if constraint:
        assert excinfo.value.diag.constraint_name == constraint


def test_duplicate_source_row_id_rejected(rollback_conn):
    insert_fact(rollback_conn)
    with pytest.raises(errors.UniqueViolation) as excinfo:
        insert_fact(rollback_conn, order_id="TEST-0002")
    assert excinfo.value.diag.constraint_name == "uq_fact_sales_source_row_id"


def test_identical_content_with_different_row_ids_is_allowed(rollback_conn):
    """Approved rule for DQ-06 (Row IDs 3406/3407): both lines are loaded."""
    insert_fact(rollback_conn, source_row_id=3406)
    insert_fact(rollback_conn, source_row_id=3407)
    count = rollback_conn.execute(
        "SELECT count(*) FROM warehouse.fact_sales WHERE source_row_id IN (3406, 3407)"
    ).fetchone()[0]
    assert count == 2


def test_batch_id_is_optional(rollback_conn):
    assert insert_fact(rollback_conn)["batch_id"] is None
    # Phase 5 (P5-05): batch_id references audit.batch_log; this batch row is rolled back with the test.
    batch_id = rollback_conn.execute(
        "INSERT INTO audit.batch_log (source_name, source_file) VALUES ('schema_test', 'x.csv') RETURNING batch_id"
    ).fetchone()[0]
    assert insert_fact(rollback_conn, source_row_id=900010, batch_id=batch_id)["batch_id"] == batch_id


def test_batch_id_must_reference_a_batch(rollback_conn):
    missing = rollback_conn.execute("SELECT COALESCE(max(batch_id), 0) + 1000 FROM audit.batch_log").fetchone()[0]
    with pytest.raises(errors.ForeignKeyViolation) as excinfo:
        insert_fact(rollback_conn, source_row_id=900011, batch_id=missing)
    assert excinfo.value.diag.constraint_name == "fk_fact_sales_batch"


# ---- dimension domain checks --------------------------------------------------------


@pytest.mark.parametrize(
    ("statement", "constraint"),
    [
        ("INSERT INTO warehouse.dim_customer (customer_id, customer_name, segment) VALUES ('ZZ-9', 'T', 'X')",
         "ck_dim_customer_segment"),
        ("INSERT INTO warehouse.dim_product (product_id, product_name, category, sub_category) "
         "VALUES ('P-9', 'T', 'Food', 'Snacks')", "ck_dim_product_category"),
        ("INSERT INTO warehouse.dim_location (country, region, state, city, postal_code) "
         "VALUES ('US', 'North', 'S', 'C', '12345')", "ck_dim_location_region"),
        ("INSERT INTO warehouse.dim_location (country, region, state, city, postal_code) "
         "VALUES ('US', 'West', 'S', 'C', '2345')", "ck_dim_location_postal_code"),
        ("INSERT INTO warehouse.dim_ship_mode (ship_mode_name) VALUES ('Drone')", "ck_dim_ship_mode_name"),
        ("INSERT INTO warehouse.dim_customer (customer_id, customer_name, segment) VALUES ('UNKNOWN', 'T', 'Consumer')",
         "uq_dim_customer_customer_id"),
    ],
)
def test_dimension_constraint_violations(rollback_conn, statement, constraint):
    with pytest.raises((errors.CheckViolation, errors.UniqueViolation)) as excinfo, rollback_conn.transaction():
        rollback_conn.execute(statement)
    assert excinfo.value.diag.constraint_name == constraint


def test_dimension_not_null(rollback_conn):
    expect_violation(
        rollback_conn,
        errors.NotNullViolation,
        None,
        "INSERT INTO warehouse.dim_customer (customer_id, customer_name, segment) VALUES ('ZZ-8', NULL, 'Consumer')",
    )
