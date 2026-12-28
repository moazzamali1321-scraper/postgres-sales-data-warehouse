"""Unit tests for Phase 6 (P6-03): reconcile SQL rules, baseline constants, read-only setup and CLI exit codes.

No database is used: SQL files are checked as text, the connection is faked,
and the CLI is tested with ``run_reconciliation`` replaced.
"""

from __future__ import annotations

import re
from decimal import Decimal

import psycopg
import pytest

from src.database.config import PROJECT_ROOT
from src.database.connection import DatabaseConnectionError
from src.etl import reconcile_warehouse as rw
from src.etl.reconcile_warehouse import ReconcileReport, ReconcileResult, main

SCRIPTS = {code: (rw.RECONCILE_DIR / check.script).read_text(encoding="utf-8")
           for code, check in rw.RECONCILE_CHECKS.items()}


def strip(text: str) -> str:
    """Code without comments or string literals."""
    code = "\n".join(line.split("--", 1)[0] for line in text.splitlines())
    return re.sub(r"'[^']*'", "''", code)


def scope(text: str) -> str:
    code = "\n".join(line.split("--", 1)[0] for line in text.splitlines())
    return code[code.index("WITH loaded AS ("): code.index("WHERE c.batch_id IN (SELECT batch_id FROM loaded)\n)")]


# ---------------------------------------------------------------------------
# Registry and SQL rules
# ---------------------------------------------------------------------------


def test_registry_matches_folder():
    assert list(rw.RECONCILE_CHECKS) == [f"H{i:02d}" for i in range(1, 10)]
    assert {p.name for p in rw.RECONCILE_DIR.glob("*.sql")} == {c.script for c in rw.RECONCILE_CHECKS.values()}
    assert rw.CORE_CHECKS + (rw.BASELINE_CHECK,) == tuple(rw.RECONCILE_CHECKS)
    assert {c.severity for code, c in rw.RECONCILE_CHECKS.items() if code != "H08"} == {"BLOCKING"}
    assert rw.RECONCILE_CHECKS["H08"].severity == "INFO"


@pytest.mark.parametrize("code", list(rw.RECONCILE_CHECKS))
def test_scripts_are_read_only_single_statements(code):
    text = strip(SCRIPTS[code])
    assert not re.search(r"\b(INSERT|UPDATE|MERGE|CREATE|ALTER|GRANT|COPY|LOCK|SET)\b", text, re.IGNORECASE)
    assert not re.search(r"pg_(try_)?advisory|set_config|lock_timeout|FOR\s+(UPDATE|SHARE)", text, re.IGNORECASE)
    assert text.count(";") == 1 and "affected_count" in text and "details" in text
    assert not re.search(r"%(?!\()", SCRIPTS[code])


@pytest.mark.parametrize("code", list(rw.RECONCILE_CHECKS))
def test_every_script_uses_the_same_scope(code):
    assert scope(SCRIPTS[code]) == scope(SCRIPTS["H01"])


def test_scope_uses_distinct_row_ids_of_successfully_loaded_batches():
    text = scope(SCRIPTS["H01"])
    assert "l.status = 'SUCCESS'" in text
    assert "SELECT DISTINCT c.source_row_id" in text
    assert "f.batch_id IS NULL" in text


def test_h04_compares_against_the_recorded_batch_and_h05_against_later_batches():
    assert "c.batch_id = f.batch_id AND c.source_row_id = f.source_row_id" in SCRIPTS["H04"]
    assert "n.batch_id > f.batch_id" in SCRIPTS["H05"]
    for column in ("quantity", "sales", "discount", "profit", "customer", "product", "location", "ship_mode"):
        assert f"AS {column}" in SCRIPTS["H04"]


def test_h07_uses_the_approved_definitions():
    text = SCRIPTS["H07"]
    assert "ROUND(f.sales_amount / NULLIF(1 - f.discount_rate, 0), 4)" in text
    assert "(f.gross_sales_amount - f.discount_amount) IS DISTINCT FROM f.sales_amount" in text
    assert "(f.sales_amount - f.cost_amount) IS DISTINCT FROM f.profit_amount" in text


def test_h09_parameters_are_the_baseline_keys():
    assert set(re.findall(r"%\((\w+)\)s", strip(SCRIPTS["H09"]))) == {"source_name", *rw.BASELINE}


def test_baseline_matches_business_requirements():
    doc = (PROJECT_ROOT / "docs" / "business_requirements.md").read_text(encoding="utf-8")
    section = doc[doc.index("## 4. Reconciliation Baseline"): doc.index("## 5.")]
    numbers = {Decimal(n.replace(",", "")) for n in re.findall(r"\b\d[\d,]*(?:\.\d+)?\b", section)}
    for key, value in rw.BASELINE.items():
        assert value in numbers, f"{key} = {value} is not in business_requirements.md §4"


def test_module_takes_no_locks_and_never_commits():
    source = (PROJECT_ROOT / "src" / "etl" / "reconcile_warehouse.py").read_text(encoding="utf-8")
    code = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith("#"))
    assert ".commit(" not in code and "pg_try_advisory" not in code and "pg_advisory_lock" not in code
    assert "set_config(" not in code


# ---------------------------------------------------------------------------
# Read-only connection handling (fake connection)
# ---------------------------------------------------------------------------


class FakeConn:
    def __init__(self, affected: int = 0, xid_unassigned: bool = True):
        self.calls: list[tuple] = []
        self.isolation_level = None
        self.read_only = None
        self.rolled_back = self.closed = self.committed = False
        self.affected, self.xid_unassigned = affected, xid_unassigned

    def execute(self, query, params=None):
        self.calls.append((query, params, self.isolation_level, self.read_only))
        row = (self.xid_unassigned,) if "pg_current_xact_id_if_assigned" in query else (self.affected, {"x": 1})
        return type("Cur", (), {"fetchone": lambda _self: row})()

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True

    def commit(self):  # pragma: no cover - must never be called
        self.committed = True


@pytest.fixture
def fake(monkeypatch):
    conns: list[FakeConn] = []

    def factory(**kwargs):
        def get_connection(config, **_):
            conn = FakeConn(**kwargs)
            conns.append(conn)
            return conn

        monkeypatch.setattr(rw, "get_connection", get_connection)
        return conns

    return factory


def test_run_uses_one_read_only_repeatable_read_transaction_and_rolls_back(fake):
    conns = fake()
    report = rw.run_reconciliation(object(), source_name="s")
    [conn] = conns
    assert all(c[2] == psycopg.IsolationLevel.REPEATABLE_READ and c[3] is True for c in conn.calls)
    assert conn.rolled_back and conn.closed and not conn.committed
    assert [r.code for r in report.results] == list(rw.CORE_CHECKS)
    assert report.wrote_nothing and report.exit_code == 0
    assert conn.calls[0][1] == {"source_name": "s"}  # only the parameters a script uses


def test_baseline_check_runs_only_when_requested(fake):
    fake()
    report = rw.run_reconciliation(object(), source_name="s", expect_baseline=True)
    assert [r.code for r in report.results][-1] == "H09"


def test_assigned_transaction_id_fails_the_run(fake):
    fake(xid_unassigned=False)
    report = rw.run_reconciliation(object(), source_name="s")
    assert not report.wrote_nothing and report.exit_code == 3


def test_connection_is_rolled_back_and_closed_on_error(fake, monkeypatch):
    conns = fake()
    monkeypatch.setattr(rw, "_run_checks", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        rw.run_reconciliation(object(), source_name="s")
    assert conns[0].rolled_back and conns[0].closed


@pytest.mark.parametrize(("code", "affected", "status"),
                         [("H01", 0, "PASS"), ("H01", 2, "FAIL"), ("H08", 9994, "PASS"), ("H09", 1, "FAIL")])
def test_result_status(code, affected, status):
    assert ReconcileResult(code, affected).status == status


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


@pytest.fixture
def cli(tmp_path, monkeypatch):
    for suffix in ("HOST", "PORT", "NAME", "USER", "PASSWORD", "SSLMODE"):
        monkeypatch.delenv(f"TEST_DB_{suffix}", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("TEST_DB_HOST=localhost\nTEST_DB_PORT=5432\nTEST_DB_NAME=sales_warehouse_test\n"
                        "TEST_DB_USER=u\n", encoding="utf-8")
    calls: list[dict] = []

    def run(*args, report=None, error=None):
        def fake_run(config, **kwargs):
            calls.append({"db": config.dbname, **kwargs})
            if error is not None:
                raise error
            return report or ReconcileReport([ReconcileResult("H01", 0)], "superstore", True)

        monkeypatch.setattr(rw, "run_reconciliation", fake_run)
        return main(["--env-file", str(env_file), "--log-file", str(tmp_path / "r.log"), "--test", *args])

    run.calls = calls
    return run


def test_cli_passes_source_and_baseline_flag(cli):
    assert cli() == 0
    assert cli("--expect-baseline") == 0
    assert cli.calls == [
        {"db": "sales_warehouse_test", "source_name": "superstore", "expect_baseline": False},
        {"db": "sales_warehouse_test", "source_name": "superstore", "expect_baseline": True},
    ]


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"report": ReconcileReport([ReconcileResult("H04", 3)], "superstore", True)}, 3),
        ({"report": ReconcileReport([ReconcileResult("H01", 0)], "superstore", False)}, 3),
        ({"error": DatabaseConnectionError("no server")}, 2),
        ({"error": psycopg.errors.UndefinedTable("no load_log")}, 4),
        ({"error": RuntimeError("boom")}, 4),
    ],
)
def test_cli_exit_codes(cli, kwargs, code):
    assert cli(**kwargs) == code


def test_cli_missing_settings_exit_1(tmp_path, monkeypatch):
    for suffix in ("HOST", "PORT", "NAME", "USER", "PASSWORD", "SSLMODE"):
        monkeypatch.delenv(f"TEST_DB_{suffix}", raising=False)
    empty = tmp_path / "empty.env"
    empty.write_text("", encoding="utf-8")
    assert main(["--env-file", str(empty), "--log-file", str(tmp_path / "r.log"), "--test"]) == 1


def test_cli_rejects_unknown_arguments():
    with pytest.raises(SystemExit):
        main(["--batch-id", "1"])
