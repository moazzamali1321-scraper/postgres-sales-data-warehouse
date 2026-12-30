"""Unit tests for the Phase 8 data-quality objects (no database).

Step 1 (D7): the sql/ddl/quality group, its registration in init_db and its
specification in schema_spec. Later Phase 8 steps add their rules here.
"""

from __future__ import annotations

import re

import psycopg
import pytest

from src.database import init_db
from src.database import schema_spec as spec
from src.database.config import PROJECT_ROOT

QUALITY_DIR = PROJECT_ROOT / "sql" / "ddl" / "quality"
QUALITY_TABLE_FILES = ["01_quality_run.sql", "02_quality_baseline.sql"]
QUALITY_FILES = [*QUALITY_TABLE_FILES, "03_v_quality_check_history.sql"]  # Step 9 adds the history view


def code_of(name: str) -> str:
    text = (QUALITY_DIR / name).read_text(encoding="utf-8")
    return "\n".join(line.split("--", 1)[0] for line in text.splitlines())


def test_quality_scripts_are_registered_in_order_after_the_load_scripts():
    assert [s.name for s in init_db.QUALITY_DDL_SCRIPTS] == QUALITY_FILES
    assert all(s.is_file() and s.parent == QUALITY_DIR for s in init_db.QUALITY_DDL_SCRIPTS)
    assert sorted(p.name for p in QUALITY_DIR.glob("*.sql")) == QUALITY_FILES  # nothing unregistered


@pytest.mark.parametrize("name", QUALITY_FILES)
def test_quality_ddl_is_rerunnable_plain_sql(name):
    code = code_of(name).upper()
    assert "BEGIN;" in code and "COMMIT;" in code
    assert not re.search(r"^\s*\\", code, re.MULTILINE), "psql meta-commands are not allowed"
    for kind, rest in re.findall(r"CREATE\s+(?:UNIQUE\s+)?(TABLE|INDEX)\s+(\S+\s+\S+\s+\S+)", code):
        assert rest.startswith("IF NOT EXISTS"), f"CREATE {kind} without IF NOT EXISTS"
    statements = re.sub(r"'[^']*'", "''", code)  # ignore words inside COMMENT strings
    for word in ("INSERT", "UPDATE", "ALTER", "GRANT", "TRIGGER", "FUNCTION"):
        assert not re.search(rf"\b{word}\b", statements), word  # DDL only; no triggers (plan, D8)


def test_quality_tables_live_in_the_audit_schema_and_match_the_spec():
    created = []
    for name in QUALITY_FILES:
        created += re.findall(r"CREATE TABLE IF NOT EXISTS (\w+\.\w+)", code_of(name))  # none in the view file
    assert created == list(spec.QUALITY_TABLE_COLUMNS) == ["audit.quality_run", "audit.quality_baseline"]


@pytest.mark.parametrize("name", QUALITY_TABLE_FILES)
def test_every_spec_column_constraint_and_index_is_in_the_ddl(name):
    code = code_of(name)
    table = re.search(r"CREATE TABLE IF NOT EXISTS (\w+\.\w+)", code).group(1)
    for column in spec.QUALITY_TABLE_COLUMNS[table]:
        assert re.search(rf"^\s+{column.name}\s", code, re.MULTILINE), column.name
    for constraint in spec.QUALITY_TABLE_CONSTRAINTS[table]:
        assert f"CONSTRAINT {constraint} " in code, constraint
    for index, (index_table, _, _) in spec.QUALITY_INDEXES.items():
        if index_table == table:
            assert f"CREATE INDEX IF NOT EXISTS {index}" in code, index


def test_quality_objects_are_separate_from_the_other_groups():
    quality = set(spec.QUALITY_TABLE_COLUMNS)
    assert not quality & (set(spec.ETL_TABLE_COLUMNS) | set(spec.LOAD_TABLE_COLUMNS))
    assert not set(spec.QUALITY_VIEWS) & (set(spec.ETL_VIEWS) | set(spec.LOAD_VIEWS) | set(spec.WAREHOUSE_VIEWS))
    assert all(table in quality for table, *_ in spec.QUALITY_FOREIGN_KEYS.values())
    assert all(table in quality for table, *_ in spec.QUALITY_INDEXES.values())


def test_baseline_foreign_key_copies_the_run_values_exactly():
    """The composite FK is how 'copied values equal those of the run' is enforced."""
    table, columns, ref_table, ref_columns = spec.QUALITY_FOREIGN_KEYS["fk_quality_baseline_run"]
    assert (table, ref_table) == ("audit.quality_baseline", "audit.quality_run")
    assert len(columns) == len(ref_columns) == 9
    pairs = dict(zip(columns, ref_columns, strict=True))
    assert pairs == {
        "run_id": "run_id", "source_name": "source_name", "effective_snapshot_at": "snapshot_started_at",
        "fingerprint_version": "fingerprint_version", "fingerprint": "observed_fingerprint",
        "fingerprint_tables": "fingerprint_tables", "success_load_count": "success_load_count",
        "run_passed": "passed", "run_h14_status": "h14_status",
    }
    run_code = " ".join(code_of("01_quality_run.sql").split())
    assert f"CONSTRAINT uq_quality_run_baseline_source UNIQUE ( {', '.join(ref_columns)} )" in run_code
    baseline_code = " ".join(code_of("02_quality_baseline.sql").split())
    assert (f"CONSTRAINT fk_quality_baseline_run FOREIGN KEY ( {', '.join(columns)} ) "
            f"REFERENCES audit.quality_run ( {', '.join(ref_columns)} )") in baseline_code


def test_no_automatic_trust_of_a_failed_fingerprint():
    code = " ".join(code_of("02_quality_baseline.sql").split())
    assert "WHEN 'automatic' THEN run_passed AND run_h14_status = 'PASS'" in code
    assert "ELSE NOT run_passed AND run_h14_status = 'FAIL'" in code


def test_run_columns_must_equal_the_h14_result_json():
    code = " ".join(code_of("01_quality_run.sql").split())
    for column, path in [
        ("h14_status", "results #>> '{H14,status}'"),
        ("h14_outcome", "results #>> '{H14,details,outcome}'"),
        ("observed_fingerprint", "results #>> '{H14,details,fingerprint}'"),
        ("fingerprint_version", "results #>> '{H14,details,fingerprint_version}'"),
        ("fingerprint_tables", "results #> '{H14,details,fingerprint_tables}'"),
    ]:
        assert f"{column} IS NOT DISTINCT FROM {path}" in code, column  # a missing key must fail
    assert "exit_code IN (0, 3)" in code  # completed runs only (D2)


# ---------------------------------------------------------------------------
# Step 2 (P8-01): H10 staging evidence integrity
# ---------------------------------------------------------------------------

H10_SCRIPT = PROJECT_ROOT / "sql" / "reconcile" / "h10_staging_evidence.sql"
TRANSFORM_04 = PROJECT_ROOT / "sql" / "transform" / "04_load_stg_sales_clean.sql"


def _code(path) -> str:
    return "\n".join(line.split("--", 1)[0] for line in path.read_text(encoding="utf-8").splitlines())


def _names(select_list: str) -> list[str]:
    return [item.strip() for item in select_list.replace("\n", " ").split(",")]


def test_h10_is_registered_as_a_blocking_core_check():
    from src.etl import reconcile_warehouse as rw

    check = rw.RECONCILE_CHECKS["H10"]
    assert (check.severity, check.script) == ("BLOCKING", H10_SCRIPT.name)
    assert rw.CORE_CHECKS.index("H10") == rw.CORE_CHECKS.index("H08") + 1  # after H01-H08, before H09
    assert set(re.findall(r"%\((\w+)\)s", _code(H10_SCRIPT))) == {"source_name"}


def test_h10_rebuild_uses_the_exact_projection_and_filter_of_transform_04():
    transform = _code(TRANSFORM_04)
    insert_columns = _names(re.search(r"INSERT INTO staging\.stg_sales_clean \((.*?)\)\s*SELECT", transform, re.S)[1])
    transform_select = _names(re.search(r"SELECT (.*?)\s*FROM staging\.v_stg_sales_raw_fields", transform, re.S)[1])
    h10 = _code(H10_SCRIPT)
    rebuilt = h10[h10.index("rebuilt AS ("):h10.index("), stored AS (")]
    stored = h10[h10.index("stored AS ("):h10.index("), paired AS (")]
    assert _names(re.search(r"SELECT (.*?)\s*FROM staging\.v_stg_sales_raw_fields AS v", rebuilt, re.S)[1]) \
        == transform_select
    assert [c.removeprefix("s.") for c in
            _names(re.search(r"SELECT (.*?)\s*FROM staging\.stg_sales_clean AS s", stored, re.S)[1])] \
        == insert_columns
    # the same rejected-record filter as transform/04
    exclusion = "NOT EXISTS ( SELECT 1 FROM audit.rejected_rows AS j WHERE j.batch_id = v.batch_id " \
                "AND j.source_record_no = v.source_record_no )"
    assert exclusion in " ".join(transform.split()) and exclusion in " ".join(rebuilt.split())
    assert "validated_at" not in stored  # extraction metadata is not evidence


def test_h10_compares_in_both_directions_and_checks_every_count():
    code = _code(H10_SCRIPT)
    h10 = " ".join(code.split())
    # Phase 9: one FULL JOIN on the unique key of both sides, exact row-wise comparison of every projected column
    assert "FROM rebuilt AS r FULL JOIN stored AS s ON s.batch_id = r.batch_id " \
           "AND s.source_record_no = r.source_record_no" in h10
    rebuilt = code[code.index("rebuilt AS ("):code.index("), stored AS (")]
    stored = code[code.index("stored AS ("):code.index("), paired AS (")]
    rebuilt_cols = _names(re.search(r"SELECT (.*?)\s*FROM staging\.v_stg_sales_raw_fields AS v", rebuilt, re.S)[1])
    stored_cols = _names(re.search(r"SELECT (.*?)\s*FROM staging\.stg_sales_clean AS s", stored, re.S)[1])
    left, right = re.search(r"COALESCE\(\s*\((.*?)\)\s*IS NOT DISTINCT FROM\s*\((.*?)\)\s*AND", code, re.S).groups()
    assert _names(left) == [c.replace("v.", "r.") for c in rebuilt_cols]  # every column, same order
    assert _names(right) == stored_cols and len(stored_cols) == 23
    assert "r.batch_id IS NOT NULL AND s.batch_id IS NOT NULL, false) AS same" in h10
    assert "WHERE in_rebuilt AND NOT same" in h10 and "WHERE in_stored AND NOT same" in h10  # both directions
    assert "EXCEPT" not in h10 and "sha256" not in h10 and "md5" not in h10  # exact, no digest
    for failure in ("status", "rows_read", "raw_rows", "record_numbers", "clean_rows", "rejected_records",
                    "outcome_partition", "valid_and_rejected"):
        assert f"THEN '{failure}' END" in h10, failure
    assert "count(DISTINCT x.source_record_no)" in h10  # rejected records, not rejection rows
    for key in ("loaded_batches", "clean_rows_checked", "batches_with_count_failures", "count_failures",
                "records_differing", "rows_rebuilt_not_stored", "rows_stored_not_rebuilt", "examples"):
        assert f"'{key}'" in h10, key


# ---------------------------------------------------------------------------
# Step 3 (P8-02): H11 watermark consistency
# ---------------------------------------------------------------------------

H11_SCRIPT = PROJECT_ROOT / "sql" / "reconcile" / "h11_watermark.sql"


def test_h11_is_registered_as_a_blocking_core_check_after_h10():
    from src.etl import reconcile_warehouse as rw

    check = rw.RECONCILE_CHECKS["H11"]
    assert (check.severity, check.script) == ("BLOCKING", H11_SCRIPT.name)
    assert rw.CORE_CHECKS.index("H11") == rw.CORE_CHECKS.index("H10") + 1  # before H09
    assert set(re.findall(r"%\((\w+)\)s", _code(H11_SCRIPT))) == {"source_name"}


def test_h11_is_independent_of_the_phase_7_audit_view():
    text = H11_SCRIPT.read_text(encoding="utf-8")
    code = _code(H11_SCRIPT)
    assert "v_incremental_load_audit" not in code and "is_current_watermark_load" not in code
    assert "audit.v_" not in code  # no audit view at all
    tables = set(re.findall(r"\b(?:FROM|JOIN)\s+((?:audit|staging|warehouse)\.[a-z_]+)", code))
    assert tables == {"audit.batch_log", "audit.load_log", "audit.watermark", "warehouse.fact_sales",
                      "staging.stg_sales_clean"}  # batch_log and fact_sales only in the shared scope block
    assert "v_incremental_load_audit" in text  # the header states the independence


def test_h11_names_every_invariant_and_its_details():
    code = " ".join(_code(H11_SCRIPT).split())
    for invariant in ("W1", "W2", "W3", "W4", "W5", "W6", "W7", "W8"):
        assert f"THEN '{invariant}' END" in code, invariant
    assert "cardinality(v.failed_invariants)::bigint AS affected_count" in code
    assert "l.status = 'SUCCESS'" in code and "WHERE NOT h.reprocess" in code  # failed loads never count
    for key in ("failed_invariants", "successful_loads", "normal_loads", "reprocess_loads", "watermark_row",
                "expected", "stored", "batch_of_last_load", "order_breaks", "wrong_reprocess"):
        assert f"'{key}'" in code, key
    assert code.count("LIMIT 10") == 2  # bounded offending-load lists


# ---------------------------------------------------------------------------
# Step 4 (P8-03): H12 dimension attributes
# ---------------------------------------------------------------------------

H12_SCRIPT = PROJECT_ROOT / "sql" / "reconcile" / "h12_dimension_attributes.sql"
LOAD_DIR = PROJECT_ROOT / "sql" / "load"
UPSERTS = {  # dimension -> (loader script, natural key, Type 1 attributes)
    "customer": ("04_upsert_dim_customer.sql", ["customer_id"], ["customer_name", "segment"]),
    "product": ("05_upsert_dim_product.sql", ["product_id", "product_name"], ["category", "sub_category"]),
    "location": ("06_upsert_dim_location.sql", ["country", "state", "city", "postal_code"], ["region"]),
}


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_h12_is_registered_as_a_blocking_core_check_after_h11():
    from src.etl import reconcile_warehouse as rw

    check = rw.RECONCILE_CHECKS["H12"]
    assert (check.severity, check.script) == ("BLOCKING", H12_SCRIPT.name)
    assert rw.CORE_CHECKS.index("H12") == rw.CORE_CHECKS.index("H11") + 1  # before H09
    assert set(re.findall(r"%\((\w+)\)s", _code(H12_SCRIPT))) == {"source_name"}  # no margin parameter


@pytest.mark.parametrize("dimension", list(UPSERTS))
def test_h12_in_batch_winner_is_exactly_the_loaders(dimension):
    script, key, attributes = UPSERTS[dimension]
    loader = _flat(_code(LOAD_DIR / script))
    order = ", ".join([*key, "order_date DESC", "source_record_no DESC"])
    assert f"SELECT DISTINCT ON ({', '.join(key)}) " in loader and f"ORDER BY {order} )" in loader
    for column in attributes:  # the Type 1 columns the loader overwrites
        assert f"{column} = EXCLUDED.{column}" in loader
    h12 = _flat(_code(H12_SCRIPT))
    prefixed = ", ".join(f"s.{c}" for c in key)
    assert f"SELECT DISTINCT ON (s.batch_id, {prefixed}) " in h12  # the same winner, per batch
    assert f"ORDER BY s.batch_id, {prefixed}, s.order_date DESC, s.source_record_no DESC" in h12
    assert f"jsonb_build_array({', '.join(f'd.{c}' for c in attributes)})" in h12  # stored Type 1 values


def test_h12_concurrency_window_uses_a_fixed_two_second_margin_and_states_its_limits():
    code = _flat(_code(H12_SCRIPT))
    assert code.count("interval '2 seconds' AS margin") == 1 and code.count("interval") == 1
    assert "CASE WHEN l.finished_at < l.started_at THEN NULL" in code  # unknown end before the P7-01 fix
    assert "GREATEST(l.finished_at, (SELECT max(r.checked_at) FROM audit.load_check_results" in code
    assert "d.source_name <> d.last_source_name" in code  # one source's loads never overlap (loader lock)
    assert "l.status = 'SUCCESS'" in code and "ORDER BY w.load_id DESC" in code
    assert "-1" in code  # the Unknown member is skipped
    header = _flat(" ".join(line.removeprefix("--") for line in
                            H12_SCRIPT.read_text(encoding="utf-8").split("WITH loaded AS (")[0].splitlines()))
    for wording in ("reduces concurrency-related false failures",
                    "the margin is NOT a mathematically guaranteed bound",
                    "accuracy depends on the margin covering the interval between the recorded load end and "
                    "the transaction commit",
                    "exact for single-source loads and for sequential multi-source loads"):
        assert wording in header, wording
    assert ".env" not in header


# ---------------------------------------------------------------------------
# Step 5 (P8-04): H13 dimension provenance
# ---------------------------------------------------------------------------

H13_SCRIPT = PROJECT_ROOT / "sql" / "reconcile" / "h13_dimension_provenance.sql"


def test_h13_is_registered_as_a_blocking_core_check_after_h12():
    from src.etl import reconcile_warehouse as rw

    check = rw.RECONCILE_CHECKS["H13"]
    assert (check.severity, check.script) == ("BLOCKING", H13_SCRIPT.name)
    assert rw.CORE_CHECKS.index("H13") == rw.CORE_CHECKS.index("H12") + 1
    assert set(re.findall(r"%\((\w+)\)s", _code(H13_SCRIPT))) == {"source_name"}


@pytest.mark.parametrize("dimension", list(UPSERTS))
def test_h13_uses_the_loaders_natural_keys(dimension):
    script, key, _ = UPSERTS[dimension]
    assert f"ON CONFLICT ({', '.join(key)}) DO UPDATE" in _flat(_code(LOAD_DIR / script))
    h13 = _flat(_code(H13_SCRIPT)).replace("IN (SELECT", "IN ( SELECT")
    keys = ", ".join(f"d.{c}" for c in key)
    lhs = keys if len(key) == 1 else f"({keys})"
    key_set = {"customer": "supported_customers", "product": "supported_products",
               "location": "supported_locations"}[dimension]
    # Phase 9: the distinct key set of the delivered clean rows, built once, matched with IN
    assert f"{key_set} AS MATERIALIZED ( SELECT DISTINCT {', '.join(key)} FROM delivered )" in h13
    assert f"COALESCE({lhs} IN ( SELECT {', '.join(f'k.{c}' for c in key)} FROM {key_set} AS k), false)" in h13
    assert "delivered AS MATERIALIZED ( SELECT DISTINCT s.customer_id, s.product_id, s.product_name, s.country, " \
           "s.state, s.city, s.postal_code FROM staging.stg_sales_clean AS s WHERE s.batch_id IN " \
           "( SELECT batch_id FROM delivered_batches) )" in h13


def test_h13_rules_support_unused_unknown_and_scope():
    code = _flat(_code(H13_SCRIPT))
    # support: a SUCCESS load of any source (the dimensions are shared)
    assert "delivered_batches AS ( SELECT DISTINCT l.batch_id FROM audit.load_log AS l WHERE l.status = 'SUCCESS' )" \
        in code
    assert code.count("_key <> -1") == 3  # the Unknown member is skipped
    assert "dim_ship_mode" not in code  # only customer, product and location
    # blocking = unsupported only; unused is information in the details
    assert "SELECT (SELECT count(*) FROM members WHERE NOT supported)::bigint AS affected_count" in code
    for key in ("members_checked", "unsupported_members", "unused_members", "dimensions", "unsupported_examples",
                "unused_examples"):
        assert f"'{key}'" in code, key
    assert code.count("LIMIT 10") == 2


# ---------------------------------------------------------------------------
# Step 6 (P8-06): H14 unexpected warehouse changes
# ---------------------------------------------------------------------------

H14_SCRIPT = PROJECT_ROOT / "sql" / "reconcile" / "h14_unexpected_changes.sql"
H14_DETAIL_CONTRACT = ("outcome", "fingerprint", "fingerprint_version", "fingerprint_tables", "success_load_count",
                       "max_success_load_id", "compared_baseline_id")  # fixed by quality/01 in Step 1


def test_h14_is_registered_as_the_last_blocking_core_check():
    from src.etl import reconcile_warehouse as rw

    check = rw.RECONCILE_CHECKS["H14"]
    assert (check.severity, check.script, check.name) == ("BLOCKING", H14_SCRIPT.name, "Unexpected warehouse changes")
    assert rw.CORE_CHECKS[-2:] == ("H13", "H14") and rw.BASELINE_CHECK == "H09"
    assert set(re.findall(r"%\((\w+)\)s", _code(H14_SCRIPT))) == {"source_name"}


def test_h14_fingerprint_format_is_sha256_v1():
    code = _flat(_code(H14_SCRIPT))
    assert "'sha256-v1'::text AS version" in code and code.count("sha256(convert_to(") == 2  # built-in sha256()
    assert "digest(" not in code.replace("AS digest", "")  # no pgcrypto
    assert "string_agg(l.line, E'\\n' ORDER BY l.line COLLATE \"C\")" in code
    assert "COALESCE( (SELECT string_agg" in code.replace("COALESCE(\n", "COALESCE( ")  # '' for an empty table
    assert "jsonb_build_object('version', o.version, 'tables', o.tables)::text, 'UTF8'" in code
    tables = re.findall(r"\('([a-z_]+)'\)", code[code.index("FROM (VALUES"):code.index("AS t (table_name)")])
    assert tables == ["fact_sales", "dim_customer", "dim_product", "dim_location", "dim_ship_mode", "dim_date",
                      "unknown_members"]
    assert "FROM (VALUES ('dim_date'), ('unknown_members')) AS i (key)" in code  # load-invariant digests


def test_h14_fact_line_excludes_keys_batch_id_timestamps_and_generated_measures():
    code = _flat(_code(H14_SCRIPT))
    fact = code[code.index("SELECT 'fact_sales' AS table_name"):code.index("FROM warehouse.fact_sales AS f CROSS JOIN")]
    values = [v.strip() for v in re.search(r"jsonb_build_array\((.*?)\)::text AS line", fact)[1].split(",")]
    assert values == [
        "f.source_row_id", "f.order_id", "k.dates -> f.order_date_key::text", "k.dates -> f.ship_date_key::text",
        "k.customers -> f.customer_key::text -> 0", "k.products -> f.product_key::text -> 0",
        "k.products -> f.product_key::text -> 1", "k.locations -> f.location_key::text -> 0",
        "k.locations -> f.location_key::text -> 1", "k.locations -> f.location_key::text -> 2",
        "k.locations -> f.location_key::text -> 3", "k.ship_modes -> f.ship_mode_key::text -> 0",
        "f.quantity", "f.sales_amount", "f.discount_rate", "f.profit_amount"]
    # the lookup maps turn each surrogate key into its business key (keys never reach the line)
    maps = code[code.index("key_maps AS ("):code.index("), lines AS (")]
    for target in ("jsonb_object_agg(d.date_key, d.full_date)",
                   "jsonb_object_agg(d.customer_key, jsonb_build_array(d.customer_id))",
                   "jsonb_object_agg(d.product_key, jsonb_build_array(d.product_id, d.product_name))",
                   "jsonb_object_agg(d.location_key, jsonb_build_array(d.country, d.state, d.city, d.postal_code))",
                   "jsonb_object_agg(d.ship_mode_key, jsonb_build_array(d.ship_mode_name))"):
        assert target in maps, target
    assert all(" -> f." in v for v in values if "_key" in v)  # every key is only a lookup
    lines = code[code.index("lines AS ("):code.index("), digests AS (")]
    serialized = " ".join(re.findall(r"jsonb_build_array\((.*?)\)::text", lines))
    for excluded in ("batch_id", "created_at", "updated_at", "gross_sales_amount", "discount_amount", "cost_amount",
                     "sales_key"):
        assert excluded not in serialized + maps, excluded
    dimension_keys = re.findall(r"\bd\.\w+_key\b", serialized)
    assert sorted(dimension_keys) == ["d.customer_key", "d.date_key", "d.location_key", "d.product_key",
                                      "d.ship_mode_key"]  # dim_date's date column and the Unknown (-1) lines


def test_h14_outcomes_and_status_match_the_quality_run_contract():
    ddl = _flat(code_of("01_quality_run.sql"))
    allowed = re.findall(r"'([a-z_]+)'", ddl[ddl.index("h14_outcome IN ("):ddl.index(") AND h14_status = CASE")])
    failing = re.findall(r"'([a-z_]+)'", ddl[ddl.index("WHEN h14_outcome IN ("):ddl.index("THEN 'FAIL'")])
    code = _flat(_code(H14_SCRIPT))
    verdict = code[code.index("END AS outcome") - 900:code.index("END AS outcome")]
    produced = re.findall(r"(?:THEN|ELSE) '([a-z_]+)'", verdict)
    assert sorted(produced) == sorted(allowed) and len(produced) == len(allowed) == 7
    scoring = code[code.index("SELECT (CASE v.outcome"):code.index("AS affected_count")]
    assert sorted(re.findall(r"WHEN '([a-z_]+)'", scoring)) == sorted(failing)  # only FAIL outcomes count
    for key in H14_DETAIL_CONTRACT:
        assert f"'{key}', v." in code, key
    # trusted baseline = latest of the source; open detection = a later recorded H14 failure
    assert "ORDER BY b.effective_snapshot_at DESC, b.baseline_id DESC LIMIT 1" in code
    assert "r.h14_status = 'FAIL' AND r.snapshot_started_at > b.effective_snapshot_at" in code
    assert "c.success_load_count > c.baseline_load_count" in code  # global SUCCESS count


# ---------------------------------------------------------------------------
# Steps 7-9: recording, acceptance, history view (static rules)
# ---------------------------------------------------------------------------

QUALITY_TABLES = ("audit.quality_run", "audit.quality_baseline")


def test_quality_history_is_insert_only_in_the_project():
    """No project code updates or removes quality rows; only the test cleanup removes test-source rows."""
    offenders = []
    for path in [*sorted((PROJECT_ROOT / "src").rglob("*.py")), *sorted((PROJECT_ROOT / "sql").rglob("*.sql"))]:
        text = re.sub(r"--[^\n]*", "", path.read_text(encoding="utf-8")).upper()
        for table in QUALITY_TABLES:
            name = table.upper()
            if re.search(rf"\b(UPDATE|DELETE\s+FROM|TRUNCATE(\s+TABLE)?)\s+{re.escape(name)}\b", text):
                offenders.append(f"{path.relative_to(PROJECT_ROOT)}: {table}")
    assert offenders == []
    cleanup = (PROJECT_ROOT / "tests" / "integration" / "cleanup.py").read_text(encoding="utf-8")
    assert "DELETE FROM audit.quality_baseline WHERE starts_with(source_name, %s)" in cleanup  # test sources only


def test_both_writers_lock_in_the_same_order_with_timeouts():
    from src.etl import quality_runs as q

    source = (PROJECT_ROOT / "src" / "etl" / "quality_runs.py").read_text(encoding="utf-8")
    record = source[source.index("def record_run("):source.index("def accept_run(")]
    accept = source[source.index("def accept_run("):]
    assert "_begin(conn, _LOCK_BASELINES)" in record
    assert "_begin(conn, _LOCK_BASELINES, _LOCK_RUNS)" in accept  # baselines first in both: no deadlock
    assert q._LOCK_BASELINES == "LOCK TABLE audit.quality_baseline IN SHARE ROW EXCLUSIVE MODE"
    assert q._LOCK_RUNS == "LOCK TABLE audit.quality_run IN SHARE MODE"
    assert q._SET_TIMEOUTS == ("SET LOCAL lock_timeout = '5s'", "SET LOCAL statement_timeout = '30s'")
    assert "conn.transaction()" in record and "conn.transaction()" in accept  # one transaction each
    for statement in (q.INSERT_AUTOMATIC_BASELINE, q.INSERT_ACCEPTED_BASELINE):
        assert "FROM audit.quality_run AS r WHERE r.run_id = %s" in " ".join(statement.split())  # copied from run
    assert "NULL, NULL" not in q.INSERT_ACCEPTED_BASELINE and "current_user" in q.INSERT_ACCEPTED_BASELINE


def test_run_row_follows_the_quality_run_contract():
    from src.etl.quality_runs import run_row
    from src.etl.reconcile_warehouse import ReconcileReport, ReconcileResult

    h14 = {"outcome": "no_trusted_baseline", "fingerprint": "a" * 64, "fingerprint_version": "sha256-v1",
           "fingerprint_tables": {"fact_sales": "b" * 64}, "success_load_count": 2, "max_success_load_id": 9,
           "compared_baseline_id": None}
    report = ReconcileReport([ReconcileResult("H01", 0), ReconcileResult("H14", 0, h14)], "s", True,
                             snapshot_started_at="t0", checks_finished_at="t1", db_snapshot="1:2:")
    row = run_row(report)
    assert (row["passed"], row["exit_code"], row["h14_status"], row["h14_outcome"]) == \
        (True, 0, "PASS", "no_trusted_baseline")
    assert (row["observed_fingerprint"], row["success_load_count"], row["max_success_load_id"]) == ("a" * 64, 2, 9)
    assert row["results"]["H01"] == {"name": ReconcileResult("H01", 0).name, "severity": "BLOCKING",
                                     "status": "PASS", "affected_count": 0, "details": {}}
    assert row["results"]["H14"]["details"] == h14  # the exact H14 contract
    with pytest.raises(ValueError, match="no H14 result"):
        run_row(ReconcileReport([ReconcileResult("H01", 0)], "s", True))


def test_accepting_requires_a_reason_and_a_short_name(monkeypatch):
    from src.etl import quality_runs as q

    monkeypatch.setattr(q, "get_connection", lambda *a, **k: pytest.fail("no connection before validation"))
    with pytest.raises(q.AcceptanceRefused, match="non-empty --reason"):
        q.accept_run(object(), run_id=1, reason="  ", source_name="s")
    with pytest.raises(q.AcceptanceRefused, match="longer than 100"):
        q.accept_run(object(), run_id=1, reason="ok", source_name="s", accepted_by="x" * 101)


@pytest.fixture
def accept_cli(tmp_path, monkeypatch):
    from src.etl import accept_quality_baseline as cmd

    for suffix in ("HOST", "PORT", "NAME", "USER", "PASSWORD", "SSLMODE"):
        monkeypatch.delenv(f"TEST_DB_{suffix}", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("TEST_DB_HOST=localhost\nTEST_DB_PORT=5432\nTEST_DB_NAME=sales_warehouse_test\n"
                        "TEST_DB_USER=u\n", encoding="utf-8")
    calls: list[dict] = []

    def run(*args, outcome=None, error=None):
        def fake_accept(config, **kwargs):
            calls.append({"db": config.dbname, **kwargs})
            if error is not None:
                raise error
            return outcome

        monkeypatch.setattr(cmd, "accept_run", fake_accept)
        return cmd.main(["--env-file", str(env_file), "--log-file", str(tmp_path / "a.log"), "--test", *args])

    run.calls = calls
    run.log = lambda: (tmp_path / "a.log").read_text(encoding="utf-8")
    return run


def test_accept_cli_exit_codes(accept_cli):
    from src.database.connection import DatabaseConnectionError
    from src.etl.quality_runs import AcceptanceRefused, AcceptOutcome

    ok = AcceptOutcome(5, 9, "superstore", "changed_since_trusted_baseline")
    assert accept_cli("--run-id", "5", "--reason", "Reviewed", "--accepted-by", "Umar", outcome=ok) == 0
    assert accept_cli.calls[-1] == {"db": "sales_warehouse_test", "run_id": 5, "reason": "Reviewed",
                                    "source_name": "superstore", "accepted_by": "Umar"}
    assert "Quality run 5 ACCEPTED (H14 changed_since_trusted_baseline): trusted baseline 9" in accept_cli.log()
    assert accept_cli("--run-id", "5", "--reason", "x", error=AcceptanceRefused("not latest")) == 3
    assert "Acceptance REFUSED, nothing written: not latest" in accept_cli.log()
    assert accept_cli("--run-id", "5", "--reason", "x", error=DatabaseConnectionError("down")) == 2
    assert accept_cli("--run-id", "5", "--reason", "x", error=psycopg.errors.UndefinedTable("no table")) == 4
    assert "run python -m src.database.init_db first" in accept_cli.log()
    assert accept_cli("--run-id", "5", "--reason", "x", error=psycopg.errors.LockNotAvailable("busy")) == 4
    assert "retry shortly" in accept_cli.log()
    calls = len(accept_cli.calls)
    for args in (["--reason", "x"], ["--run-id", "5"], ["--run-id", "x", "--reason", "x"],
                 ["--run-id", "0", "--reason", "x"], ["--run-id", "5", "--reason", " "]):
        assert accept_cli(*args) == 1, args  # argument errors: nothing attempted
    assert len(accept_cli.calls) == calls


def test_history_view_reads_only_the_quality_tables():
    code = " ".join(code_of("03_v_quality_check_history.sql").split())
    assert "CREATE OR REPLACE VIEW audit.v_quality_check_history AS" in code
    assert "CROSS JOIN LATERAL jsonb_each(r.results) AS c (key, value)" in code  # one row per run and check
    assert set(re.findall(r"\bFROM\s+(\w+\.\w+)", code)) == set(QUALITY_TABLES)
    assert "b.effective_snapshot_at >= r.snapshot_started_at" in code  # the H14 open-detection rule
    assert list(spec.QUALITY_VIEWS) == ["audit.v_quality_check_history"]


def test_the_catalogue_lists_every_registered_check_with_its_severity():
    """Step 10: docs/etl_strategy.md §9.4 matches the registry and the H14 outcomes in the SQL."""
    from src.etl import reconcile_warehouse as rw

    doc = (PROJECT_ROOT / "docs" / "etl_strategy.md").read_text(encoding="utf-8")
    catalogue = doc[doc.index("### 9.4 Quality check catalogue"):doc.index("### 9.5 ")]
    rows = {m[0]: m[1] for m in re.findall(r"^\| (H\d\d) \| ([^|]+) \|", catalogue, re.MULTILINE)}
    assert list(rows) == sorted(rw.RECONCILE_CHECKS)
    for code, check in rw.RECONCILE_CHECKS.items():
        assert rows[code].strip().lower().startswith({"BLOCKING": "blocking", "INFO": "info"}[check.severity]), code
    outcomes = re.findall(r"^\| `([a-z_]+)` \| (PASS|FAIL) \|", catalogue, re.MULTILINE)
    ddl = _flat(code_of("01_quality_run.sql"))
    failing = re.findall(r"'([a-z_]+)'", ddl[ddl.index("WHEN h14_outcome IN ("):ddl.index("THEN 'FAIL'")])
    allowed = re.findall(r"'([a-z_]+)'", ddl[ddl.index("h14_outcome IN ("):ddl.index(") AND h14_status = CASE")])
    assert sorted(o for o, _ in outcomes) == sorted(allowed)
    assert sorted(o for o, s in outcomes if s == "FAIL") == sorted(failing)
