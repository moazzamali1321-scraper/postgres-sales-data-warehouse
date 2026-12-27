"""Unit tests for Phase 5: load SQL rules, admission decisions, configuration and CLI exit codes.

No database is used: SQL files are checked as text, ``resolve_request`` is a
pure function, and the CLI is tested with ``run_load`` replaced.
"""

from __future__ import annotations

import re
from datetime import datetime

import psycopg
import pytest

from src.database.config import ConfigurationError
from src.database.connection import DatabaseConnectionError
from src.etl import batch_log, load_log, load_spec, load_warehouse
from src.etl.load_checks import LoadCheckResult
from src.etl.load_log import AdmissionRow, BatchInfo, Decision, resolve_request
from src.etl.load_warehouse import BatchLoadResult, LoadResult, load_lookback_days, main


def read_load(name: str) -> str:
    return (load_spec.LOAD_DIR / name).read_text(encoding="utf-8")


def read_check(code: str) -> str:
    return (load_spec.LOAD_QUALITY_DIR / load_spec.LOAD_CHECKS[code].script).read_text(encoding="utf-8")


def strip_comments(text: str) -> str:
    return "\n".join(line.split("--", 1)[0] for line in text.splitlines())


# ---------------------------------------------------------------------------
# SQL files and registry
# ---------------------------------------------------------------------------


def test_load_scripts_match_folder():
    assert {p.name for p in load_spec.LOAD_DIR.glob("*.sql")} == set(load_spec.LOAD_SCRIPTS)
    assert len(load_spec.LOAD_SCRIPTS) == len(set(load_spec.LOAD_SCRIPTS)) == 11


def test_check_registry_matches_folder_and_codes():
    assert list(load_spec.LOAD_CHECKS) == [f"L{i:02d}" for i in range(1, 11)]
    assert {p.name for p in load_spec.LOAD_QUALITY_DIR.glob("*.sql")} == {
        c.script for c in load_spec.LOAD_CHECKS.values()
    }
    assert load_spec.PRE_CHECKS + load_spec.POST_CHECKS == tuple(load_spec.LOAD_CHECKS)
    severities = {code: check.severity for code, check in load_spec.LOAD_CHECKS.items()}
    assert [c for c, s in severities.items() if s == "BLOCKING"] == ["L01", "L02", "L03", "L04", "L05", "L06", "L07"]
    assert severities["L08"] == severities["L09"] == "WARNING"
    assert severities["L10"] == "INFO"


@pytest.mark.parametrize("code", list(load_spec.LOAD_CHECKS))
def test_checks_are_read_only_single_statements(code):
    text = re.sub(r"'[^']*'", "''", strip_comments(read_check(code)))  # ignore string literals ('insert')
    assert not re.search(r"\b(INSERT|UPDATE|MERGE|CREATE|ALTER|GRANT)\b", text, re.IGNORECASE)
    assert "affected_count" in text and "details" in text
    assert text.count(";") == 1


@pytest.mark.parametrize("path", sorted(load_spec.LOAD_DIR.glob("*.sql")) + sorted(
    load_spec.LOAD_QUALITY_DIR.glob("*.sql")), ids=lambda p: p.name)
def test_no_bare_percent_signs(path):
    """psycopg treats % as a placeholder marker when parameters are passed."""
    assert not re.search(r"%(?!\()", path.read_text(encoding="utf-8"))


def test_s1_is_shared_transaction_try_lock_on_extraction_key():
    text = strip_comments(read_load(load_spec.LOCK_EXTRACTION_SCRIPT))
    assert "pg_try_advisory_xact_lock_shared(hashtext(%(lock_key)s))" in text
    assert text.count(";") == 1


def test_s2_locks_the_watermark_row():
    text = strip_comments(read_load(load_spec.LOCK_WATERMARK_SCRIPT))
    assert re.search(r"FOR\s+UPDATE\s*;", text) and "audit.watermark" in text


def test_s3_is_one_statement_with_running_and_unloaded_success():
    text = strip_comments(read_load(load_spec.ADMISSION_SCRIPT))
    assert text.count(";") == 1
    assert "b.status = 'RUNNING'" in text and "b.status = 'SUCCESS'" in text
    assert "NOT EXISTS" in text and "at_or_below_watermark" in text and "ORDER BY b.batch_id" in text


def test_lock_keys_are_distinct_and_extraction_key_is_phase4s():
    assert load_spec.load_lock_key("superstore") == "sales_warehouse:load_warehouse:superstore"
    assert batch_log.lock_key("superstore") == "sales_warehouse:extract_stage:superstore"


@pytest.mark.parametrize("name", ["customer", "product", "location"])
def test_type1_dimensions_choose_latest_row_and_never_touch_unknown(name):
    text = strip_comments(read_load(load_spec.DIMENSION_SCRIPTS[name]))
    assert "DISTINCT ON" in text
    assert re.search(r"order_date DESC, source_record_no DESC", text)
    assert re.search(r"WHERE d\.\w+_key <> -1", text)
    assert "ON CONFLICT" in text and "IS DISTINCT FROM" in text and text.count(";") == 1


def test_ship_mode_upsert_inserts_only():
    text = strip_comments(read_load(load_spec.DIMENSION_SCRIPTS["ship_mode"]))
    assert "DO NOTHING" in text and "DO UPDATE" not in text


def test_fact_upsert_never_writes_generated_columns_and_guards_later_batches():
    text = strip_comments(read_load(load_spec.UPSERT_FACTS_SCRIPT))
    for generated in ("gross_sales_amount", "discount_amount", "cost_amount"):
        assert generated not in text
    assert "f.batch_id IS NULL OR f.batch_id <= EXCLUDED.batch_id" in text
    assert "t.action IN ('insert', 'update')" in text


def test_classification_compares_eleven_columns_and_uses_strict_late_rule():
    text = strip_comments(read_load(load_spec.CLASSIFY_FACTS_SCRIPT))
    compared = re.search(r"WHEN \((f\.order_id.*?)\)\s+IS NOT DISTINCT FROM", text, re.DOTALL).group(1)
    assert len([c for c in compared.split(",") if c.strip()]) == 11
    assert "s.order_date < %(last_order_date)s::date - %(lookback_days)s::integer" in text
    assert "ON COMMIT" not in text  # the temp table lives until the per-batch work connection closes


def test_watermark_update_is_conditional():
    text = strip_comments(read_load(load_spec.ADVANCE_WATERMARK_SCRIPT))
    assert "COALESCE(last_loaded_batch_id, 0) < %(batch_id)s::bigint" in text
    assert "last_loaded_batch_id = %(batch_id)s::bigint" in text
    assert "GREATEST(last_order_date" in text


# ---------------------------------------------------------------------------
# Check status rule
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "affected", "status"),
    [("L01", 0, "PASS"), ("L01", 1, "FAIL"), ("L08", 0, "PASS"), ("L08", 3, "WARN"), ("L10", 9994, "PASS")],
)
def test_load_check_status(code, affected, status):
    result = LoadCheckResult(code, affected)
    assert result.status == status
    assert result.blocking_failure == (status == "FAIL")


# ---------------------------------------------------------------------------
# Admission decisions (pure)
# ---------------------------------------------------------------------------

T = datetime(2026, 1, 1)


def row(batch_id: int, status: str = "SUCCESS", below: bool = False) -> AdmissionRow:
    return AdmissionRow(batch_id, status, T, below)


def decide(rows, **kwargs) -> Decision:
    kwargs.setdefault("watermark_batch_id", None)
    return resolve_request(rows, source_name="s", **kwargs)


def test_default_nothing_to_load():
    assert decide([]).action == "nothing"


def test_default_loads_lowest():
    decision = decide([row(2), row(3)], watermark_batch_id=1)
    assert (decision.action, decision.batch_id, decision.reprocess) == ("load", 2, False)


def test_default_refuses_when_lowest_is_running():
    decision = decide([row(2, "RUNNING"), row(3)], watermark_batch_id=1)
    assert (decision.action, decision.batch_id) == ("refuse", 2)
    assert "extract_stage" in decision.message


def test_anomaly_refuses_every_request():
    rows = [row(1, below=True), row(3)]
    assert decide(rows, watermark_batch_id=2).action == "refuse"
    assert decide(rows, watermark_batch_id=2, requested_batch_id=3).action == "refuse"
    assert decide(rows, watermark_batch_id=2, requested_batch_id=2, reprocess=True).action == "refuse"
    assert "Anomaly" in decide(rows, watermark_batch_id=2).message


def test_requested_batch_must_be_next():
    rows = [row(1), row(2), row(3)]
    assert decide(rows, requested_batch_id=1).action == "load"
    refused = decide(rows, requested_batch_id=2)
    assert refused.action == "refuse" and "batch 1" in refused.message


def test_requested_batch_refused_when_lower_batch_running():
    assert decide([row(1, "RUNNING"), row(2)], requested_batch_id=2).action == "refuse"


def test_requested_running_batch_refused():
    assert decide([row(4, "RUNNING")], requested_batch_id=4).action == "refuse"


@pytest.mark.parametrize(
    ("described", "action", "text"),
    [
        (None, "refuse", "does not exist"),
        (BatchInfo(5, "other", "SUCCESS", 3, False), "refuse", "belongs to source"),
        (BatchInfo(5, "s", "SUCCESS", 3, True), "already_loaded", "already loaded"),
        (BatchInfo(5, "s", "FAILED", None, False), "refuse", "status FAILED"),
        (BatchInfo(5, "s", "SKIPPED", None, False), "refuse", "status SKIPPED"),
    ],
)
def test_requested_batch_not_in_admission_rows(described, action, text):
    decision = decide([], requested_batch_id=5, described=described)
    assert decision.action == action and text in decision.message


def test_reprocess_rules():
    assert decide([], requested_batch_id=None, reprocess=True).action == "refuse"
    assert decide([], requested_batch_id=3, reprocess=True).action == "refuse"  # nothing loaded
    assert decide([], watermark_batch_id=4, requested_batch_id=3, reprocess=True).action == "refuse"
    later = [row(5), row(6, "RUNNING")]  # later batches never block a reprocess
    decision = decide(later, watermark_batch_id=4, requested_batch_id=4, reprocess=True)
    assert (decision.action, decision.batch_id, decision.reprocess) == ("load", 4, True)


# ---------------------------------------------------------------------------
# ETL_LOOKBACK_DAYS
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("raw", "expected"), [("", 7), ("   ", 7), ("0", 0), ("7", 7), (" 30 ", 30), ("3650", 3650)])
def test_lookback_valid(raw, expected):
    assert load_lookback_days(None, {"ETL_LOOKBACK_DAYS": raw}) == expected


def test_lookback_default_when_missing():
    assert load_lookback_days(None, {}) == load_spec.DEFAULT_LOOKBACK_DAYS == 7


@pytest.mark.parametrize("raw", ["-1", "3651", "7.5", "abc", "NaN", "+7", "1_0", "\u0667", "1e2", "7 days"])
def test_lookback_invalid(raw):
    with pytest.raises(ConfigurationError, match="ETL_LOOKBACK_DAYS"):
        load_lookback_days(None, {"ETL_LOOKBACK_DAYS": raw})


# ---------------------------------------------------------------------------
# LoadResult exit codes and CLI
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "kind", "code"),
    [
        ("LOADED", None, 0), ("NOTHING", None, 0), ("ALREADY_LOADED", None, 0), ("REFUSED", "BLOCKING", 3),
        ("FAILED", "BLOCKING", 3), ("FAILED", "UNEXPECTED", 4), ("FAILED", "RETRYABLE", 5), ("LOCKED", None, 5),
    ],
)
def test_load_result_exit_codes(status, kind, code):
    assert LoadResult(status, failure_kind=kind).exit_code == code


@pytest.fixture
def cli(tmp_path, monkeypatch):
    for suffix in ("HOST", "PORT", "NAME", "USER", "PASSWORD", "SSLMODE"):
        monkeypatch.delenv(f"TEST_DB_{suffix}", raising=False)
    monkeypatch.delenv("ETL_LOOKBACK_DAYS", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("TEST_DB_HOST=localhost\nTEST_DB_PORT=5432\nTEST_DB_NAME=sales_warehouse_test\n"
                        "TEST_DB_USER=u\n", encoding="utf-8")
    calls: list[dict] = []

    def run(*args, result=None, error=None):
        def fake_run_load(config, **kwargs):
            calls.append({"db": config.dbname, **kwargs})
            if error is not None:
                raise error
            return result or LoadResult("NOTHING")

        monkeypatch.setattr(load_warehouse, "run_load", fake_run_load)
        return main(["--env-file", str(env_file), "--log-file", str(tmp_path / "load.log"), "--test", *args])

    run.calls = calls
    return run


def test_cli_default_calls_run_load(cli):
    assert cli() == 0
    assert cli.calls == [{"db": "sales_warehouse_test", "batch_id": None, "reprocess": False, "lookback_days": 7}]


def test_cli_batch_and_reprocess(cli):
    assert cli("--reprocess", "--batch-id", "12") == 0
    assert cli.calls[-1]["batch_id"] == 12 and cli.calls[-1]["reprocess"] is True


@pytest.mark.parametrize(
    "args",
    [["--reprocess"], ["--batch-id", "abc"], ["--batch-id", "0"], ["--batch-id", "-3"], ["--batch-id", "1.5"],
     ["--list", "--batch-id", "1"], ["--list", "--reprocess", "--batch-id", "1"]],
)
def test_cli_argument_errors_exit_1(cli, args):
    assert cli(*args) == 1
    assert cli.calls == []


def test_cli_invalid_lookback_exit_1(cli, monkeypatch):
    monkeypatch.setenv("ETL_LOOKBACK_DAYS", "4000")
    assert cli() == 1 and cli.calls == []


def test_cli_missing_test_settings_exit_1(cli, monkeypatch, tmp_path):
    empty = tmp_path / "empty.env"
    empty.write_text("", encoding="utf-8")
    assert main(["--env-file", str(empty), "--log-file", str(tmp_path / "l.log"), "--test"]) == 1


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (DatabaseConnectionError("no server"), 2),
        (RuntimeError("boom"), 4),
        (psycopg.errors.LockNotAvailable("timeout"), 5),
        (psycopg.errors.DeadlockDetected("deadlock"), 5),
    ],
)
def test_cli_errors_map_to_exit_codes(cli, error, code):
    assert cli(error=error) == code


@pytest.mark.parametrize(
    ("result", "code"),
    [
        (LoadResult("LOADED", [BatchLoadResult(1, 1, "SUCCESS")], "ok"), 0),
        (LoadResult("ALREADY_LOADED", message="done"), 0),
        (LoadResult("REFUSED", message="no", failure_kind="BLOCKING"), 3),
        (LoadResult("FAILED", [BatchLoadResult(1, 1)], "x", "BLOCKING"), 3),
        (LoadResult("FAILED", [BatchLoadResult(1, 1)], "x", "UNEXPECTED"), 4),
        (LoadResult("LOCKED", message="busy"), 5),
    ],
)
def test_cli_returns_result_exit_code(cli, result, code):
    assert cli(result=result) == code


def test_cli_list_is_read_only_and_skips_run_load(cli, monkeypatch):
    seen = []
    monkeypatch.setattr(load_warehouse, "list_status", lambda config: seen.append(config.dbname) or 0)
    assert cli("--list") == 0
    assert seen == ["sales_warehouse_test"] and cli.calls == []


def test_finish_load_truncates_long_error_messages():
    class Conn:
        def execute(self, query, params):
            self.params = params
            return type("Cur", (), {"rowcount": 1})()

    conn = Conn()
    assert load_log.finish_load(conn, 1, "FAILED", error_message="x" * 5000) is True
    assert len(conn.params[7]) == load_log.MAX_ERROR_LENGTH
