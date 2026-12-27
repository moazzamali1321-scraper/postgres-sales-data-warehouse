"""Load checks L01-L10 (Phase 5).

The SQL in sql/load_quality implements each check and returns one row
``(affected_count, details)``. This module runs the scripts with the right
parameters and turns the rows into results. Status rule: BLOCKING -> FAIL when
anything is affected, WARNING -> WARN, INFO -> always PASS.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import psycopg

from src.etl import load_spec
from src.etl.validation import check_status


@dataclass
class LoadCheckResult:
    """Outcome of one load check."""

    code: str
    affected_count: int
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return load_spec.LOAD_CHECKS[self.code].name

    @property
    def severity(self) -> str:
        return load_spec.LOAD_CHECKS[self.code].severity

    @property
    def status(self) -> str:
        return check_status(self.severity, self.affected_count)

    @property
    def blocking_failure(self) -> bool:
        return self.severity == "BLOCKING" and self.status == "FAIL"


def _sql(code: str) -> str:
    return (load_spec.LOAD_QUALITY_DIR / load_spec.LOAD_CHECKS[code].script).read_text(encoding="utf-8")


def run_load_checks(
    conn: psycopg.Connection, codes: Iterable[str], params: Mapping[str, Any]
) -> list[LoadCheckResult]:
    """Run the given checks (server-side parameters, one statement each)."""
    results: list[LoadCheckResult] = []
    for code in codes:
        text = _sql(code)
        used = {key: value for key, value in params.items() if f"%({key})s" in text}
        affected, details = conn.execute(text, used or None).fetchone()
        results.append(LoadCheckResult(code, int(affected), details or {}))
    return results


def blocking_failures(results: Iterable[LoadCheckResult]) -> list[LoadCheckResult]:
    return [r for r in results if r.blocking_failure]
