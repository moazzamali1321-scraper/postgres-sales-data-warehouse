"""Unit tests for the Phase 11 pipeline runner (no database: every stage is a fake)."""

from __future__ import annotations

import ast
import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest

from src.analytics.reports import ReportError
from src.database.config import DatabaseConfig
from src.database.connection import DatabaseConnectionError
from src.pipeline import run_pipeline as rp

PASSWORD = "S3cret-Pipeline-Pw"
CONFIG = DatabaseConfig(host="db.example.internal", port=5433, dbname="sales_warehouse_test", user="etl",
                        password=PASSWORD)


class Fakes:
    """Records the order of the stage calls and returns configurable results."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.connect_error: Exception | None = None
        self.schema_problems: list[str] = []
        self.extract = SimpleNamespace(status="SUCCESS", batch_id=11, rows_valid=9994, rows_rejected=0,
                                       skipped_because_of=None, failure_kind=None, message="")
        self.load = SimpleNamespace(status="LOADED", batches=[SimpleNamespace(load_id=21, status="SUCCESS")],
                                    loaded_batch_ids=[11], failure_kind=None, message="")
        self.reconcile_passed = True
        self.h14 = "no_trusted_baseline"
        self.record_error: Exception | None = None
        self.report_error: Exception | None = None
        self.report_wrote_nothing = True
        self.kwargs: dict[str, dict] = {}

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def run_checks(config):
            self.calls.append("connection")
            if self.connect_error:
                raise self.connect_error
            return SimpleNamespace(server_version="PostgreSQL 17.12 on x86_64", current_database=config.dbname)

        @contextmanager
        def database_connection(config):
            self.calls.append("schema")
            yield object()

        def verify(_conn):
            return []

        def verify_quality(_conn):
            return list(self.schema_problems)

        def run_extract(config, source_file, **kwargs):
            self.calls.append("extract")
            self.kwargs["extract"] = {"source_file": source_file, **kwargs}
            return self.extract

        def run_load(config, **kwargs):
            self.calls.append("load")
            self.kwargs["load"] = kwargs
            return self.load

        def run_reconciliation(config, **kwargs):
            self.calls.append("reconcile")
            self.kwargs["reconcile"] = kwargs
            h14 = SimpleNamespace(code="H14", failed=not self.reconcile_passed, details={"outcome": self.h14})
            return SimpleNamespace(results=[SimpleNamespace(code="H01", failed=False, details={}), h14],
                                   passed=self.reconcile_passed, wrote_nothing=True)

        def record_run(config, report):
            self.calls.append("record")
            if self.record_error:
                raise self.record_error
            return SimpleNamespace(run_id=31, baseline_id=None, note="no new baseline (state unchanged)")

        def run_report(config, name):
            self.calls.append(f"report:{name}")
            if self.report_error:
                raise self.report_error
            return SimpleNamespace(wrote_nothing=self.report_wrote_nothing, name=name)

        def write_result_csv(result, path):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("metric\n1\n", encoding="utf-8")
            return 1

        monkeypatch.setattr(rp, "run_checks", run_checks)
        monkeypatch.setattr(rp, "database_connection", database_connection)
        for name in ("verify_warehouse", "verify_etl", "verify_load"):
            monkeypatch.setattr(rp, name, verify)
        monkeypatch.setattr(rp, "verify_quality", verify_quality)
        monkeypatch.setattr(rp, "run_extract", run_extract)
        monkeypatch.setattr(rp, "run_load", run_load)
        monkeypatch.setattr(rp, "run_reconciliation", run_reconciliation)
        monkeypatch.setattr(rp.reconcile_warehouse, "log_report", lambda report: None)
        monkeypatch.setattr(rp, "record_run", record_run)
        monkeypatch.setattr(rp, "run_report", run_report)
        monkeypatch.setattr(rp, "write_result_csv", write_result_csv)


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch) -> Fakes:
    f = Fakes()
    f.install(monkeypatch)
    return f


def _run(tmp_path: Path, **options) -> rp.PipelineResult:
    return rp.run_pipeline(CONFIG, rp.PipelineOptions(reports_root=tmp_path / "reports", **options),
                           run_id="20261231T000000Z-abcdef")


def _statuses(result: rp.PipelineResult) -> dict[str, str]:
    return {s.stage: s.status for s in result.stages}


# --- order and success ------------------------------------------------------------------------


def test_stages_run_in_the_approved_order(fakes, tmp_path):
    result = _run(tmp_path, record=True, reports=("kpi/01_kpi_scorecard",))
    assert fakes.calls == ["connection", "schema", "extract", "load", "reconcile", "record",
                           "report:kpi/01_kpi_scorecard"]
    assert result.exit_code == rp.EXIT_OK
    assert _statuses(result) == {"connection": "OK", "schema": "OK", "extract": "OK", "load": "OK",
                                 "reconcile": "PASSED", "record": "RECORDED", "reports": "EXPORTED"}
    assert (result.batch_id, result.load_ids, result.quality_run_id) == (11, [21], 31)
    assert result.h14 == "no_trusted_baseline"


def test_load_and_reconciliation_use_the_run_time_source_name(fakes, tmp_path, monkeypatch):
    monkeypatch.setattr(rp.extract_stage, "SOURCE_NAME", "t11_isolated")
    _run(tmp_path, expect_baseline=True)
    assert fakes.kwargs["load"]["source_name"] == "t11_isolated"
    assert fakes.kwargs["reconcile"] == {"source_name": "t11_isolated", "expect_baseline": True}


def test_file_and_thresholds_are_passed_to_extraction(fakes, tmp_path):
    source = tmp_path / "custom.csv"
    from decimal import Decimal

    _run(tmp_path, source_file=source, max_reject_pct=Decimal("2.5"), lookback_days=3)
    assert fakes.kwargs["extract"]["source_file"] == source
    assert fakes.kwargs["extract"]["max_reject_pct"] == Decimal("2.5")
    assert fakes.kwargs["load"]["lookback_days"] == 3


# --- no new data is not a failure ---------------------------------------------------------------


def test_skipped_extraction_and_nothing_to_load_still_reconcile_and_exit_zero(fakes, tmp_path):
    fakes.extract.status, fakes.extract.skipped_because_of = "SKIPPED", 5
    fakes.load.status, fakes.load.batches, fakes.load.loaded_batch_ids = "NOTHING", [], []
    result = _run(tmp_path)
    assert fakes.calls == ["connection", "schema", "extract", "load", "reconcile"]
    assert result.exit_code == rp.EXIT_OK
    statuses = _statuses(result)
    assert (statuses["extract"], statuses["load"], statuses["reconcile"]) == ("SKIPPED", "NOTHING", "PASSED")
    assert result.no_new_data
    assert "extract=SKIPPED" in result.summary_line() and "load=NOTHING" in result.summary_line()


def test_already_loaded_is_reported_as_nothing(fakes, tmp_path):
    fakes.load.status = "ALREADY_LOADED"
    assert _statuses(_run(tmp_path))["load"] == "NOTHING"


# --- blocking failures stop immediately ---------------------------------------------------------


def test_connection_failure_stops_before_anything_else(fakes, tmp_path):
    fakes.connect_error = DatabaseConnectionError(f"could not connect (password {PASSWORD})")
    result = _run(tmp_path)
    assert fakes.calls == ["connection"]
    assert result.exit_code == rp.EXIT_CONNECT
    message = result.stage("connection").message
    assert "docker start sales-warehouse-db" in message and PASSWORD not in message
    assert _statuses(result)["schema"] == "NOT_RUN"


def test_schema_mismatch_stops_and_never_initialises(fakes, tmp_path):
    fakes.schema_problems = ["missing table audit.quality_run"]
    result = _run(tmp_path)
    assert fakes.calls == ["connection", "schema"]
    assert result.exit_code == rp.EXIT_SCHEMA
    assert "init_db --test" in result.stage("schema").message


@pytest.mark.parametrize("kind", ["BLOCKING", "UNEXPECTED"])
def test_failed_extraction_stops_before_load(fakes, tmp_path, kind):
    fakes.extract.status, fakes.extract.failure_kind, fakes.extract.message = "FAILED", kind, "F05 rejected"
    result = _run(tmp_path)
    assert fakes.calls == ["connection", "schema", "extract"]
    assert result.exit_code == rp.EXIT_EXTRACT
    assert _statuses(result)["load"] == "NOT_RUN"


def test_locked_extraction_is_retryable(fakes, tmp_path):
    fakes.extract.status, fakes.extract.message = "LOCKED", "another extraction is running"
    result = _run(tmp_path)
    assert result.exit_code == rp.EXIT_RETRY
    assert _statuses(result)["extract"] == "LOCKED"


@pytest.mark.parametrize(("status", "kind", "code", "stage_status"), [
    ("FAILED", "BLOCKING", rp.EXIT_LOAD, "FAILED"),
    ("REFUSED", None, rp.EXIT_LOAD, "REFUSED"),
    ("FAILED", "RETRYABLE", rp.EXIT_RETRY, "RETRY"),
    ("LOCKED", None, rp.EXIT_RETRY, "LOCKED"),
])
def test_load_failures_map_to_their_exit_codes(fakes, tmp_path, status, kind, code, stage_status):
    fakes.load.status, fakes.load.failure_kind, fakes.load.batches = status, kind, []
    result = _run(tmp_path)
    assert fakes.calls == ["connection", "schema", "extract", "load"]
    assert result.exit_code == code
    assert _statuses(result)["load"] == stage_status


def test_failed_reconciliation_exits_six_and_skips_reports(fakes, tmp_path):
    fakes.reconcile_passed, fakes.h14 = False, "unexpected_change"
    result = _run(tmp_path, reports=("kpi/01_kpi_scorecard",))
    assert result.exit_code == rp.EXIT_RECONCILE
    assert "report:kpi/01_kpi_scorecard" not in fakes.calls
    assert result.stage("reconcile").message.endswith("H14=unexpected_change")


def test_failed_reconciliation_is_still_recorded_when_record_is_given(fakes, tmp_path):
    fakes.reconcile_passed = False
    result = _run(tmp_path, record=True)
    assert fakes.calls[-1] == "record"
    assert result.exit_code == rp.EXIT_RECONCILE
    assert result.quality_run_id == 31


# --- recording is opt-in ------------------------------------------------------------------------


def test_nothing_is_recorded_without_record(fakes, tmp_path):
    result = _run(tmp_path)
    assert "record" not in fakes.calls
    assert _statuses(result)["record"] == "NOT_REQUESTED"
    assert result.quality_run_id is None


def test_record_failure_after_a_passed_run_exits_eight(fakes, tmp_path):
    fakes.record_error = psycopg.errors.LockNotAvailable("lock timeout")
    result = _run(tmp_path, record=True)
    assert result.exit_code == rp.EXIT_RECORD
    assert "NOT recorded" in result.stage("record").message


def test_pipeline_never_accepts_a_baseline_or_initialises_the_database():
    tree = ast.parse(Path(rp.__file__).read_text(encoding="utf-8"))
    modules = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    names |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) for alias in node.names}
    assert not {"src.database.init_db", "src.etl.accept_quality_baseline"} & modules
    assert not {"initialise_database", "accept_run"} & names


# --- reports ------------------------------------------------------------------------------------


def test_reports_are_written_under_the_run_folder(fakes, tmp_path):
    result = _run(tmp_path, reports=("kpi/01_kpi_scorecard", "sales/01_monthly_trend"))
    folder = tmp_path / "reports" / "20261231T000000Z-abcdef"
    assert result.report_files == [(folder / "kpi__01_kpi_scorecard.csv").as_posix(),
                                   (folder / "sales__01_monthly_trend.csv").as_posix()]
    assert all(Path(p).is_file() for p in result.report_files)


def test_report_that_assigned_a_transaction_id_fails(fakes, tmp_path):
    fakes.report_wrote_nothing = False
    result = _run(tmp_path, reports=("kpi/01_kpi_scorecard",))
    assert result.exit_code == rp.EXIT_REPORT


def test_report_database_error_exits_nine(fakes, tmp_path):
    fakes.report_error = psycopg.errors.QueryCanceled("statement timeout")
    assert _run(tmp_path, reports=("kpi/01_kpi_scorecard",)).exit_code == rp.EXIT_REPORT


def test_unexpected_python_error_is_an_internal_error(fakes, tmp_path):
    fakes.report_error = ZeroDivisionError("boom")
    result = _run(tmp_path, reports=("kpi/01_kpi_scorecard",))
    assert result.exit_code == rp.EXIT_INTERNAL
    assert result.stage("reports").status == "FAILED"


def test_validate_reports_accepts_registry_names_only():
    assert rp.validate_reports(["kpi/01_kpi_scorecard", "kpi/01_kpi_scorecard"]) == ("kpi/01_kpi_scorecard",)
    for bad in ("../../etc/passwd", "kpi/01_kpi_scorecard.sql", "C:/temp/x", "nope"):
        with pytest.raises(ReportError):
            rp.validate_reports([bad])


# --- exit codes, summary, run history -----------------------------------------------------------


def test_exit_code_table_is_complete_and_distinct():
    assert sorted(rp.EXIT_CODES) == list(range(11))
    assert len(set(rp.EXIT_CODES.values())) == 11


def test_summary_and_json_contain_ids_and_no_password(fakes, tmp_path):
    result = _run(tmp_path, record=True)
    line = result.summary_line()
    for part in ("20261231T000000Z-abcdef", "batch=11", "loads=[21]", "quality_run=31", "exit 0", "H14="):
        assert part in line
    record = result.as_json()
    assert record["exit_code"] == 0 and record["quality_run_id"] == 31 and record["no_new_data"] is False
    runs = tmp_path / "runs.jsonl"
    rp.append_run_record(result, runs)
    rp.append_run_record(result, runs)
    lines = runs.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and json.loads(lines[0])["run_id"] == "20261231T000000Z-abcdef"
    assert PASSWORD not in runs.read_text(encoding="utf-8")


def test_run_ids_are_unique_and_folder_safe():
    ids = {rp.new_run_id() for _ in range(50)}
    assert len(ids) == 50
    assert all(i.replace("-", "").replace("T", "").replace("Z", "").isalnum() for i in ids)


# --- command line -------------------------------------------------------------------------------


def _env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, test_name: str = "sales_warehouse_test") -> Path:
    for key, value in {"DB_HOST": "localhost", "DB_PORT": "5433", "DB_NAME": "sales_warehouse", "DB_USER": "u",
                       "DB_PASSWORD": PASSWORD, "TEST_DB_HOST": "localhost", "TEST_DB_PORT": "5433",
                       "TEST_DB_NAME": test_name, "TEST_DB_USER": "u", "TEST_DB_PASSWORD": PASSWORD}.items():
        monkeypatch.setenv(key, value)
    return tmp_path / "absent.env"


def _forbid_connections(monkeypatch: pytest.MonkeyPatch) -> list:
    attempts: list = []

    def refuse(*args, **kwargs):
        attempts.append(kwargs.get("dbname"))
        raise AssertionError("no connection may be opened")

    monkeypatch.setattr(psycopg, "connect", refuse)
    monkeypatch.setattr(rp, "run_pipeline", lambda *a, **k: pytest.fail("the pipeline must not run"))
    return attempts


def test_help_lists_the_options_and_exit_codes(capsys):
    with pytest.raises(SystemExit) as exc:
        rp.main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    for option in ("--dry-run", "--test", "--file", "--expect-baseline", "--record", "--report"):
        assert option in out
    flat = " ".join(out.split())
    assert "0 = success" in flat and "10 = internal pipeline error" in flat


def test_dry_run_connects_to_nothing_and_writes_no_files(tmp_path, monkeypatch, capsys):
    env_file = _env(tmp_path, monkeypatch)
    attempts = _forbid_connections(monkeypatch)
    log, runs = tmp_path / "logs" / "pipeline.log", tmp_path / "logs" / "runs.jsonl"
    code = rp.main(["--dry-run", "--test", "--env-file", str(env_file), "--log-file", str(log),
                    "--runs-file", str(runs), "--record", "--expect-baseline", "--report", "kpi/01_kpi_scorecard"])
    assert code == rp.EXIT_OK and attempts == []
    assert not (tmp_path / "logs").exists()
    out = capsys.readouterr().out
    assert "nothing is connected, executed or written" in out
    assert "sales_warehouse_test" in out and "kpi/01_kpi_scorecard" in out and PASSWORD not in out


def test_unknown_report_is_a_configuration_error_before_connecting(tmp_path, monkeypatch):
    env_file = _env(tmp_path, monkeypatch)
    attempts = _forbid_connections(monkeypatch)
    code = rp.main(["--test", "--env-file", str(env_file), "--log-file", str(tmp_path / "p.log"),
                    "--report", "../../secret"])
    assert code == rp.EXIT_CONFIG and attempts == []


def test_main_returns_the_pipeline_exit_code_and_writes_history(tmp_path, monkeypatch):
    env_file = _env(tmp_path, monkeypatch)
    seen = {}

    def fake_run(config, options):
        seen["config"], seen["options"] = config, options
        result = rp.PipelineResult("rid", config.safe_target, options,
                                   stages=[rp.StageOutcome(s, "NOT_RUN") for s in rp.STAGES])
        result.exit_code = rp.EXIT_RETRY
        return result

    monkeypatch.setattr(rp, "run_pipeline", fake_run)
    runs = tmp_path / "runs.jsonl"
    code = rp.main(["--test", "--env-file", str(env_file), "--log-file", str(tmp_path / "p.log"),
                    "--runs-file", str(runs), "--file", str(tmp_path / "in.csv")])
    assert code == rp.EXIT_RETRY
    assert seen["config"].dbname == "sales_warehouse_test" and seen["options"].record is False
    assert seen["options"].source_file == tmp_path / "in.csv"
    assert json.loads(runs.read_text(encoding="utf-8"))["exit_code"] == rp.EXIT_RETRY
    assert PASSWORD not in (tmp_path / "p.log").read_text(encoding="utf-8")


def test_no_runs_file_writes_no_history(tmp_path, monkeypatch):
    env_file = _env(tmp_path, monkeypatch)
    monkeypatch.setattr(rp, "run_pipeline", lambda config, options: rp.PipelineResult(
        "rid", "t", options, stages=[rp.StageOutcome(s, "NOT_RUN") for s in rp.STAGES]))
    runs = tmp_path / "runs.jsonl"
    assert rp.main(["--test", "--env-file", str(env_file), "--log-file", str(tmp_path / "p.log"),
                    "--runs-file", str(runs), "--no-runs-file"]) == 0
    assert not runs.exists()
