"""Phase 10 unit tests: report registry, SQL rules, parameter validation, CSV and CLI (no database)."""

from __future__ import annotations

import io
import re
from datetime import date, datetime
from decimal import Decimal

import pytest

from src.analytics import reports, run_report
from src.analytics.reports import (
    ANALYTICS_DIR,
    DEFAULT_TOP_N,
    MAX_TOP_N,
    REPORTS,
    Report,
    ReportError,
    ReportResult,
    build_params,
    format_value,
    get_report,
    load_sql,
    write_csv,
)

BUSINESS_REQUIREMENTS = {f"BR-{n:02d}" for n in range(1, 16)}
PLACEHOLDER = re.compile(r"%\((\w+)\)s")


def _code(sql: str) -> str:
    """SQL without comments and string literals (so rules look at code only)."""
    sql = re.sub(r"--[^\n]*", " ", sql)
    return re.sub(r"'(?:[^']|'')*'", "''", sql)


def _header(sql: str) -> dict[str, str]:
    fields = {}
    for line in sql.splitlines():
        match = re.match(r"^-- (Report|Title|Requirements|Grain|Parameters|Filter): (.+)$", line)
        if match:
            fields[match.group(1)] = match.group(2).strip()
        elif not line.startswith("--"):
            break
    return fields


# -- registry ------------------------------------------------------------------------------------

def test_registry_has_the_23_approved_reports_and_matches_the_files():
    assert len(REPORTS) == 23
    on_disk = {p.relative_to(ANALYTICS_DIR).with_suffix("").as_posix() for p in ANALYTICS_DIR.rglob("*.sql")}
    assert on_disk == set(REPORTS)
    assert {r.area for r in REPORTS.values()} == {
        "kpi", "sales", "profitability", "customers", "products", "regional", "shipping"}
    assert [n for n in REPORTS if n.startswith("customers/")] == [
        "customers/01_customer_summary", "customers/02_customer_ranking", "customers/03_segment_performance",
        "customers/04_purchase_frequency", "customers/05_rfm_segmentation", "customers/06_cohort_retention"]


def test_every_business_requirement_is_covered_by_a_report():
    covered = {req for r in REPORTS.values() for req in r.requirements}
    assert covered == BUSINESS_REQUIREMENTS


@pytest.mark.parametrize("name", sorted(REPORTS))
def test_report_header_matches_the_registry(name):
    report = REPORTS[name]
    header = _header(load_sql(report))
    assert header["Report"] == name
    assert header["Title"] == report.title
    assert header["Requirements"] == ", ".join(report.requirements)
    assert header["Grain"] == (", ".join(report.grain) if report.grain else "one row")
    assert header["Parameters"] == ", ".join(report.parameters)
    expected_filter = "overlapping" if report.filter_mode == reports.PERIOD_FILTER else "order lines whose order date"
    assert expected_filter in header["Filter"]


# -- SQL rules -----------------------------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(REPORTS))
def test_report_sql_is_a_single_read_only_select(name):
    code = _code(load_sql(REPORTS[name]))
    assert re.match(r"^\s*(WITH|SELECT)\b", code, re.IGNORECASE)
    forbidden = re.findall(r"\b(INSERT|UPDATE|DELETE|MERGE|CREATE|ALTER|DROP|TRUNCATE|GRANT|REVOKE|COPY|CALL|DO|"
                           r"VACUUM|ANALYZE|LOCK|SET|RESET|REFRESH|EXECUTE|PREPARE|LISTEN|NOTIFY)\b", code,
                           re.IGNORECASE)
    assert forbidden == []
    assert code.count(";") == 1 and code.rstrip().endswith(";")
    assert not re.search(r"\b(staging|audit|pg_catalog|information_schema)\.", code)  # star schema only
    assert set(re.findall(r"\bwarehouse\.(\w+)", code)) <= {
        "fact_sales", "dim_date", "dim_customer", "dim_product", "dim_location", "dim_ship_mode"}


@pytest.mark.parametrize("name", sorted(REPORTS))
def test_report_uses_exactly_its_bound_parameters_and_no_stray_percent(name):
    report = REPORTS[name]
    sql = load_sql(report)
    assert set(PLACEHOLDER.findall(sql)) == set(report.parameters)
    assert "%" not in PLACEHOLDER.sub("", sql), "a bare % (even in a comment) breaks psycopg parameter binding"


@pytest.mark.parametrize("name", sorted(REPORTS))
def test_report_formulas_follow_the_kpi_catalogue(name):
    code = _code(load_sql(REPORTS[name]))
    compact = re.sub(r"\s+", " ", code)
    # discount_rate is non-additive: never summed; its plain average only as avg_line_discount_pct
    assert not re.search(r"SUM\(\s*\w+\.discount_rate", compact)
    for match in re.finditer(r"AVG\(\s*\w+\.discount_rate\)", compact):
        assert "avg_line_discount_pct" in compact[match.end():match.end() + 40]
    # margins are ratios of sums, never averages of line ratios
    assert not re.search(r"AVG\([^)]*profit_amount\s*/", compact)
    # AOV is revenue per DISTINCT order
    for match in re.finditer(r"AS average_order_value", compact):
        window = compact[max(0, match.start() - 200):match.start()]
        assert "COUNT(DISTINCT f.order_id)" in window or "orders" in window
    # product identity: product_id is never a grouping key on its own
    for group_by in re.findall(r"GROUP BY ([^)]*?)(?:\)|HAVING|ORDER|$)", compact):
        if "product_id" in group_by:
            assert "product_key" in group_by
    # dim_location: city is never grouped without its state
    for group_by in re.findall(r"GROUP BY ([^;]*?)(?:\)|HAVING|ORDER|$)", compact):
        if re.search(r"\bcity\b", group_by):
            assert re.search(r"\bstate\b", group_by)


def test_specific_definitions_are_pinned():
    scorecard = re.sub(r"\s+", " ", _code(load_sql(REPORTS["kpi/01_kpi_scorecard"])))
    assert "COALESCE(SUM(f.sales_amount), 0) AS revenue" in scorecard
    assert "COALESCE(SUM(f.gross_sales_amount), 0) AS gross_sales" in scorecard
    assert "SUM(f.discount_amount) / NULLIF(SUM(f.gross_sales_amount), 0)" in scorecard
    assert "SUM(f.profit_amount) / NULLIF(SUM(f.sales_amount), 0)" in scorecard
    assert "SUM(f.sales_amount) / NULLIF(COUNT(DISTINCT f.order_id), 0)" in scorecard
    rfm = load_sql(REPORTS["customers/05_rfm_segmentation"])
    assert "PERCENT_RANK() OVER (ORDER BY c.recency_days DESC)" in rfm
    assert "PERCENT_RANK() OVER (ORDER BY c.frequency ASC)" in rfm
    assert "PERCENT_RANK() OVER (ORDER BY c.monetary ASC)" in rfm
    assert "MAX(o.order_date) + 1 AS reference_date" in rfm
    assert "NTILE" not in rfm.upper()  # NTILE would split equal values across scores
    cohort = re.sub(r"\s+", " ", load_sql(REPORTS["customers/06_cohort_retention"]))
    assert "COALESCE(a.active_customers, 0) / NULLIF(c.cohort_size, 0)" in cohort
    monthly = load_sql(REPORTS["sales/01_monthly_trend"])
    assert "LAG(s.revenue, 12) OVER w" in monthly and "LEFT JOIN monthly AS m" in monthly  # spine-based YoY
    for name in ("shipping/01_ship_mode_performance", "shipping/02_shipping_duration", "shipping/03_shipping_trend"):
        sql = load_sql(REPORTS[name])
        assert "GROUP BY f.order_id" in sql and "MAX(sd.full_date) - MIN(od.full_date)" in sql  # order grain
        assert not re.search(r"\b(on[- ]time|sla compliant|late deliver)", _code(sql), re.IGNORECASE)
    ranking_sql = " ".join(load_sql(REPORTS[n]) for n in REPORTS)
    assert "ROW_NUMBER" not in ranking_sql.upper()  # rankings use RANK / DENSE_RANK and keep ties


# -- names and parameters ------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["", "kpi", "kpi/99_missing", "../kpi/01_kpi_scorecard", "kpi/01_kpi_scorecard.sql",
                                  "KPI/01_kpi_scorecard", "kpi\\01_kpi_scorecard", "/etc/passwd", None, 7])
def test_unknown_or_path_like_report_names_are_rejected(name):
    with pytest.raises(ReportError):
        get_report(name)


def test_build_params_defaults_and_types():
    ranking = REPORTS["customers/02_customer_ranking"]
    plain = REPORTS["kpi/01_kpi_scorecard"]
    assert build_params(plain) == {"date_from": None, "date_to": None}
    assert build_params(ranking) == {"date_from": None, "date_to": None, "top_n": DEFAULT_TOP_N}
    bound = build_params(ranking, {"date_from": "2017-01-01", "date_to": date(2017, 12, 31), "top_n": "25"})
    assert bound == {"date_from": date(2017, 1, 1), "date_to": date(2017, 12, 31), "top_n": 25}
    assert build_params(plain, {"date_from": "2017-03-05", "date_to": "2017-03-05"})["date_to"] == date(2017, 3, 5)
    assert build_params(ranking, {"top_n": MAX_TOP_N})["top_n"] == MAX_TOP_N
    assert build_params(plain, {"top_n": None}) == {"date_from": None, "date_to": None}  # None = not given


@pytest.mark.parametrize("params", [
    {"date_from": "2017-02-30"}, {"date_from": "17-01-01"}, {"date_from": "20170101"}, {"date_to": "2017/01/01"},
    {"date_from": "2017-01-01'; DROP TABLE warehouse.fact_sales; --"}, {"date_to": 20170101},
    {"date_from": datetime(2017, 1, 1, 0, 0)}, {"date_from": "2017-12-31", "date_to": "2017-01-01"},
    {"top_n": 0}, {"top_n": -1}, {"top_n": MAX_TOP_N + 1}, {"top_n": True}, {"top_n": "ten"}, {"top_n": 2.5},
    {"top_n": "1; DROP TABLE x"}, {"region": "West"}, {"date": "2017-01-01"},
])
def test_invalid_parameters_are_rejected_before_any_sql(params):
    with pytest.raises(ReportError):
        build_params(REPORTS["customers/02_customer_ranking"], params)


def test_top_n_is_refused_by_reports_that_do_not_rank():
    for report in REPORTS.values():
        if not report.uses_top_n:
            with pytest.raises(ReportError, match="takes no top_n"):
                build_params(report, {"top_n": 5})


def test_run_report_validates_before_connecting(monkeypatch):
    def no_connection(*_args, **_kwargs):
        raise AssertionError("must not connect")

    monkeypatch.setattr(reports, "get_connection", no_connection)
    with pytest.raises(ReportError):
        reports.run_report(object(), "kpi/01_kpi_scorecard", {"date_from": "nope"})
    with pytest.raises(ReportError):
        reports.run_report(object(), "nope/01_nothing")


def test_load_sql_refuses_a_path_outside_the_analytics_folder():
    rogue = Report("kpi/01_x", "x", ("BR-01",), ())
    object.__setattr__(rogue, "name", "../../pyproject")
    with pytest.raises(ReportError, match="outside"):
        load_sql(rogue)


# -- CSV -----------------------------------------------------------------------------------------

def test_csv_values_are_formatted_exactly():
    assert format_value(None) == ""
    assert (format_value(True), format_value(False)) == ("true", "false")
    assert format_value(Decimal("2297200.8603")) == "2297200.8603"
    assert format_value(Decimal("0E-4")) == "0.0000"  # never scientific notation
    assert format_value(Decimal("-0.50")) == "-0.50"
    assert format_value(date(2017, 12, 31)) == "2017-12-31"
    assert format_value(5009) == "5009"


def test_csv_has_a_header_and_quotes_text_safely():
    out = io.StringIO()
    count = write_csv(("name", "revenue", "note"), [("Smith, John", Decimal("1.5000"), 'say "hi"'),
                                                    ("B", None, "")], out)
    assert count == 2
    assert out.getvalue().splitlines() == ["name,revenue,note", '"Smith, John",1.5000,"say ""hi"""', "B,,"]


# -- CLI -----------------------------------------------------------------------------------------

def _fake_result(name="kpi/01_kpi_scorecard", wrote_nothing=True):
    return ReportResult(REPORTS[name], {}, ("revenue", "orders"), ((Decimal("10.5000"), 2),), wrote_nothing)


@pytest.fixture
def cli(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(run_report, "load_database_config", lambda **kwargs: _FakeConfig())
    monkeypatch.setattr(run_report, "configure_logging", lambda *a, **k: None)
    monkeypatch.setattr(run_report, "load_log_level", lambda *a, **k: "INFO")

    def fake_run(config, name, params):
        calls.append((name, params))
        return _fake_result(name)

    monkeypatch.setattr(run_report, "run_report", fake_run)
    return calls


class _FakeConfig:
    safe_target = "user@host:5432/db"
    password = "secret"


def test_cli_lists_reports(capsys):
    assert run_report.main(["--list"]) == run_report.EXIT_OK
    out = capsys.readouterr().out
    assert "23 reports" in out and "customers/05_rfm_segmentation" in out


def test_cli_writes_csv_to_stdout_and_to_a_file(cli, capsys, tmp_path):
    assert run_report.main(["kpi/01_kpi_scorecard", "--from", "2017-01-01", "--to", "2017-12-31"]) == 0
    assert capsys.readouterr().out.splitlines() == ["revenue,orders", "10.5000,2"]
    assert cli[-1] == ("kpi/01_kpi_scorecard", {"date_from": "2017-01-01", "date_to": "2017-12-31", "top_n": None})
    target = tmp_path / "out" / "top.csv"
    assert run_report.main(["customers/02_customer_ranking", "--top-n", "5", "--csv", str(target)]) == 0
    assert target.read_text(encoding="utf-8").splitlines() == ["revenue,orders", "10.5000,2"]


@pytest.mark.parametrize("argv", [
    ["nope/01_missing"], ["../etc/passwd"], ["kpi/01_kpi_scorecard", "--top-n", "5"],
    ["sales/01_monthly_trend", "--from", "2017-13-01"], ["sales/01_monthly_trend", "--from", "2017-02-01",
                                                         "--to", "2017-01-01"],
    ["customers/02_customer_ranking", "--top-n", "0"], [],
])
def test_cli_rejects_invalid_reports_and_parameters_without_running(cli, argv):
    assert run_report.main(argv) == run_report.EXIT_INVALID
    assert cli == []


def test_cli_reports_an_unexpected_write_as_an_error(monkeypatch, cli):
    monkeypatch.setattr(run_report, "run_report", lambda *a: _fake_result(wrote_nothing=False))
    assert run_report.main(["kpi/01_kpi_scorecard"]) == run_report.EXIT_UNEXPECTED


def test_cli_maps_connection_and_database_errors(monkeypatch, cli):
    def refuse(*_a):
        raise run_report.DatabaseConnectionError("cannot connect")

    monkeypatch.setattr(run_report, "run_report", refuse)
    assert run_report.main(["kpi/01_kpi_scorecard"]) == run_report.EXIT_CONNECT

    def broken(*_a):
        raise RuntimeError("boom secret")

    monkeypatch.setattr(run_report, "run_report", broken)
    assert run_report.main(["kpi/01_kpi_scorecard"]) == run_report.EXIT_UNEXPECTED


def test_business_requirements_traceability_table_matches_the_registry():
    text = (reports.PROJECT_ROOT / "docs" / "business_requirements.md").read_text(encoding="utf-8")
    section = text[text.index("### 2.1 Report traceability (Phase 10)"):text.index("## 3. Measure Definitions")]
    documented = {}
    for line in section.splitlines():
        match = re.match(r"^\| (BR-\d{2}) [^|]+\| (.+) \|$", line)
        if match:
            documented[match.group(1)] = set(re.findall(r"`([a-z]+/\d{2}_[a-z0-9_]+)`", match.group(2)))
    expected = {br: {n for n, r in REPORTS.items() if br in r.requirements} for br in BUSINESS_REQUIREMENTS}
    assert documented == expected
