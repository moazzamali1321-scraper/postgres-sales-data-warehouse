"""Unit-test fixtures (Phase 11).

Since Phase 11 (G4) ``init_db``, ``verify_schema`` and ``check_connection`` write a log
file by default, like the ETL commands always did. Unit tests that call ``main()``
without ``--log-file`` must not write into the project's ``logs/`` folder, so every
default log file is redirected to a temporary folder for the whole unit-test run.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from src.analytics import run_report
from src.database import check_connection, init_db, verify_schema
from src.etl import accept_quality_baseline, extract_stage, load_warehouse, reconcile_warehouse
from src.pipeline import run_pipeline

_MODULES = (init_db, verify_schema, check_connection, extract_stage, load_warehouse, reconcile_warehouse,
            accept_quality_baseline, run_report, run_pipeline)


@pytest.fixture(scope="session")
def _unit_log_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("unit-logs")


@pytest.fixture(autouse=True)
def _default_log_files_in_tmp(monkeypatch: pytest.MonkeyPatch, _unit_log_dir: Path) -> Iterator[None]:
    for module in _MODULES:
        monkeypatch.setattr(module, "DEFAULT_LOG_FILE", _unit_log_dir / f"{module.__name__.rsplit('.', 1)[-1]}.log")
    monkeypatch.setattr(run_pipeline, "DEFAULT_RUNS_FILE", _unit_log_dir / "pipeline_runs.jsonl")
    monkeypatch.setattr(run_pipeline, "DEFAULT_REPORTS_ROOT", _unit_log_dir / "reports")
    yield
