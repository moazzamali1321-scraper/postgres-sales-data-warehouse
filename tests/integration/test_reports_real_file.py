"""Phase 10: every analytical report on the REAL Superstore file, against independent references.

The real file is extracted and loaded ONCE for this module into the *_test
database (own ``t5_`` source). At the end of the module the guarded cleanups
remove its warehouse rows (``cleanup_loads``) and its staging and audit rows
(``cleanup_batches``), so later modules find the test database as before.
The module refuses to run if the test warehouse already holds facts, because
the reports read the whole warehouse.

Three kinds of reference:
* the exact reconciliation baseline of business_requirements.md section 4;
* published Superstore figures (yearly sales, top customer, ...), exact to 4 dp;
* ``analytics_oracle``: pandas + Decimal over the raw CSV, no warehouse involved.
"""

from __future__ import annotations

import os
import uuid
from collections import defaultdict
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from src.analytics import reports as analytics
from src.analytics.reports import REPORTS, run_report
from src.database.connection import get_connection
from src.etl import extract_stage
from src.etl.extract_stage import run_extract
from src.etl.load_warehouse import run_load
from src.etl.source_spec import DEFAULT_SOURCE_FILE
from tests.integration.analytics_oracle import (
    ZERO,
    Oracle,
    band_of,
    growth_pct,
    ranks,
    ratio,
    ratio_pct,
    read_lines,
    rnd,
)
from tests.integration.cleanup import TEST_SOURCE_PREFIX, cleanup_batches, cleanup_loads

pytestmark = [pytest.mark.integration, pytest.mark.needs_real_file]  # Phase 11 (G8): whole module

BASELINE = {
    "order_lines": 9994, "orders": 5009, "units": 37873,
    "revenue": Decimal("2297200.8603"), "profit": Decimal("286397.0217"), "average_order_value": Decimal("458.61"),
    "gross_sales": Decimal("2863935.0400"), "discount_amount": Decimal("566734.1797"),
    "cost": Decimal("2010803.8386"),
}


@pytest.fixture(scope="module")
def warehouse(initialised_test_db, batch_registry):
    """The real file extracted and loaded once; guarded cleanup of everything it wrote."""
    config = initialised_test_db
    main_db_name = os.environ.get("DB_NAME", "").strip() or None
    conn = get_connection(config, autocommit=True)
    try:
        if conn.execute("SELECT count(*) FROM warehouse.fact_sales").fetchone()[0]:
            pytest.fail("The test warehouse already holds facts; the analytics tests need it empty.")
        since = conn.execute("SELECT clock_timestamp()").fetchone()[0]
        source = f"{TEST_SOURCE_PREFIX}p10_{uuid.uuid4().hex[:8]}"
        batch_ids: list[int] = []

        def created(batch_id: int) -> None:
            batch_registry.append(batch_id)
            batch_ids.append(batch_id)

        try:
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(extract_stage, "SOURCE_NAME", source)
                extracted = run_extract(config, DEFAULT_SOURCE_FILE, force=True, max_reject_pct=Decimal(5),
                                        on_batch_created=created)
                assert extracted.status == "SUCCESS", extracted.message
                loaded = run_load(config, source_name=source, lock_timeout="30s")
                assert loaded.status == "LOADED"
            yield config
        finally:
            cleanup_loads(conn, batch_ids, since=since, configured_name=config.dbname, main_db_name=main_db_name)
            # Remove this module's staging and audit rows now rather than at the end of the session (the ids stay
            # registered, so the session cleanup simply finds nothing left): later modules then see the staging
            # tables as they were before this module. Its ~10,000 extra rows otherwise change what ANALYZE
            # samples, and the Phase 9 estimate tests depend on that sample. Then vacuum the touched tables
            # (test database only, no data change), so autovacuum does not start on them during the next module.
            cleanup_batches(conn, batch_ids, configured_name=config.dbname, main_db_name=main_db_name)
            assert conn.execute("SELECT current_database()").fetchone()[0].endswith("_test")
            conn.execute("VACUUM (ANALYZE) staging.stg_sales_raw, staging.stg_sales_clean, audit.rejected_rows, "
                         "audit.dq_results, warehouse.fact_sales")
    finally:
        conn.close()


@pytest.fixture(scope="module")
def lines():
    return read_lines(DEFAULT_SOURCE_FILE)


@pytest.fixture(scope="module")
def oracle(lines):
    return Oracle(lines)


def run(config, name, **params):
    result = run_report(config, name, params)
    assert result.wrote_nothing
    return result.as_dicts()


def by(rows, *keys):
    out = {}
    for row in rows:
        key = row[keys[0]] if len(keys) == 1 else tuple(row[k] for k in keys)
        assert key not in out, f"duplicate key {key}"
        out[key] = row
    return out


def total(rows, column):
    return sum((r[column] for r in rows), ZERO if isinstance(rows[0][column], Decimal) else 0)


# ---------------------------------------------------------------------------------------------
# Headline, grain and read-only behaviour
# ---------------------------------------------------------------------------------------------

def test_scorecard_reproduces_the_reconciliation_baseline_exactly(warehouse, oracle):
    (row,) = run(warehouse, "kpi/01_kpi_scorecard")
    for column, expected in BASELINE.items():
        assert row[column] == expected, column
    for column, expected in oracle.scorecard.items():
        assert row[column] == expected, column
    assert (row["weighted_discount_rate_pct"], row["avg_line_discount_pct"]) == (Decimal("19.79"), Decimal("15.62"))
    assert (row["profit_margin_pct"], row["cost_ratio_pct"]) == (Decimal("12.47"), Decimal("87.53"))
    assert (row["customers"], row["products_sold"], row["loss_making_lines"]) == (793, 1894, 1871)
    assert (row["first_order_date"], row["last_order_date"]) == (date(2014, 1, 3), date(2017, 12, 30))


@pytest.mark.parametrize("name", sorted(REPORTS))
def test_every_report_is_read_only_and_unique_at_its_declared_grain(warehouse, name):
    report = REPORTS[name]
    result = run_report(warehouse, name)
    assert result.wrote_nothing
    assert len(set(result.columns)) == len(result.columns), "duplicate output column names"
    assert result.rows, "no rows on the real file"
    assert set(report.grain) <= set(result.columns)
    if not report.grain:
        assert len(result.rows) == 1
    else:
        keys = [tuple(row[k] for k in report.grain) for row in result.as_dicts()]
        assert len(keys) == len(set(keys)), f"{name} is not unique at grain {report.grain}"


def test_reports_run_in_a_repeatable_read_read_only_transaction(warehouse, monkeypatch):
    probe = ("SELECT current_setting('transaction_isolation') AS isolation, "
             "current_setting('transaction_read_only') AS read_only")
    monkeypatch.setattr(analytics, "load_sql", lambda report: probe)
    (row,) = run_report(warehouse, "kpi/01_kpi_scorecard").as_dicts()
    assert row == {"isolation": "repeatable read", "read_only": "on"}


def test_a_report_cannot_write(warehouse, monkeypatch):
    monkeypatch.setattr(analytics, "load_sql",
                        lambda report: "UPDATE warehouse.dim_ship_mode SET updated_at = updated_at WHERE false")
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        run_report(warehouse, "kpi/01_kpi_scorecard")


# ---------------------------------------------------------------------------------------------
# No double counting: grouped reports add up to the scorecard
# ---------------------------------------------------------------------------------------------

def test_additive_measures_of_grouped_reports_add_up_to_the_totals(warehouse):
    revenue, profit = BASELINE["revenue"], BASELINE["profit"]
    monthly = run(warehouse, "sales/01_monthly_trend")
    yearly = run(warehouse, "sales/02_yearly_trend")
    for rows in (monthly, yearly):
        assert (total(rows, "revenue"), total(rows, "profit")) == (revenue, profit)
        assert (total(rows, "order_lines"), total(rows, "units"), total(rows, "orders")) == (9994, 37873, 5009)
    assert monthly[-1]["year_month"] == "2017-12" and yearly[-1]["cumulative_revenue"] == revenue
    # every order has one customer, ship-to location, ship mode and order date: order counts add up
    for name in ("customers/03_segment_performance", "regional/01_region_performance",
                 "shipping/01_ship_mode_performance"):
        rows = run(warehouse, name)
        assert (total(rows, "revenue"), total(rows, "orders")) == (revenue, 5009), name
        assert total(rows, "profit") == profit, name
    states = [r for r in run(warehouse, "regional/02_state_city_performance", top_n=1000) if r["level"] == "state"]
    cities = [r for r in run(warehouse, "regional/02_state_city_performance", top_n=1000) if r["level"] == "city"]
    assert (len(states), len(cities)) == (49, 604)
    for rows in (states, cities):
        assert (total(rows, "revenue"), total(rows, "profit"), total(rows, "orders")) == (revenue, profit, 5009)
    bands = run(warehouse, "profitability/02_discount_impact")
    assert (total(bands, "order_lines"), total(bands, "revenue"), total(bands, "profit")) == (9994, revenue, profit)
    assert total(bands, "discount_amount") == BASELINE["discount_amount"]
    summary = by(run(warehouse, "profitability/01_profit_summary"), "period")
    years = [v for k, v in summary.items() if k != "Total"]
    for column in ("revenue", "profit", "cost", "gross_sales", "discount_amount", "loss_amount", "order_lines"):
        assert total(years, column) == summary["Total"][column], column
    assert summary["Total"]["loss_amount"] + summary["Total"]["profit_on_profitable_lines"] == profit
    pivot = run(warehouse, "regional/03_region_category")
    for row in pivot:
        parts = ("furniture", "office_supplies", "technology", "other")
        assert sum(row[f"{p}_revenue"] for p in parts) == row["revenue"]
        assert sum(row[f"{p}_profit"] for p in parts) == row["profit"]
    assert total(pivot, "revenue") == revenue
    cohorts = run(warehouse, "customers/06_cohort_retention")
    assert total(cohorts, "cohort_revenue") == revenue
    frequency = run(warehouse, "customers/04_purchase_frequency")
    assert (total(frequency, "customers"), total(frequency, "revenue")) == (793, revenue)
    assert sum(r["orders_per_customer"] * r["customers"] for r in frequency) == 5009
    discount_by_sub = run(warehouse, "products/03_discount_vs_profit")
    assert (total(discount_by_sub, "order_lines"), total(discount_by_sub, "revenue")) == (9994, revenue)
    duration = by(run(warehouse, "shipping/02_shipping_duration"), "level", "ship_mode_name", "region")
    overall = duration[("total", "All", "All")]
    assert overall["orders"] == 5009
    buckets = ("orders_0_days", "orders_1_day", "orders_2_days", "orders_3_days", "orders_4_days", "orders_5_days",
               "orders_6_days", "orders_7_plus_days")
    for row in duration.values():
        assert sum(row[b] for b in buckets) == row["orders"]
    trend = [r for r in run(warehouse, "shipping/03_shipping_trend") if r["ship_mode_name"] == "All"]
    assert (total(trend, "orders"), total(trend, "revenue")) == (5009, revenue)


def test_orders_overlap_across_categories_and_are_never_added_up(warehouse):
    rows = by(run(warehouse, "products/02_category_performance"), "level", "category", "sub_category")
    categories = [v for k, v in rows.items() if k[0] == "category"]
    sub_categories = [v for k, v in rows.items() if k[0] == "sub_category"]
    grand = rows[("total", "All", "All")]
    assert grand["orders"] == 5009
    assert total(categories, "orders") == 7050  # 1,717 orders contain more than one category
    assert total(sub_categories, "orders") > total(categories, "orders")
    assert total(categories, "revenue") == total(sub_categories, "revenue") == grand["revenue"] == BASELINE["revenue"]
    assert (len(categories), len(sub_categories)) == (3, 17)
    for row in categories:
        subs = [s for s in sub_categories if s["category"] == row["category"]]
        assert total(subs, "revenue") == row["revenue"]
        assert total(subs, "revenue_share_in_category_pct") == pytest.approx(Decimal(100), abs=Decimal("0.05"))
    assert grand["revenue_share_pct"] == Decimal("100.00")


# ---------------------------------------------------------------------------------------------
# Known Superstore reference figures (exact, from the source data)
# ---------------------------------------------------------------------------------------------

def test_known_superstore_figures(warehouse):
    yearly = by(run(warehouse, "sales/02_yearly_trend"), "year")
    assert {y: r["revenue"] for y, r in yearly.items()} == {
        2014: Decimal("484247.4981"), 2015: Decimal("470532.5090"),
        2016: Decimal("609205.5980"), 2017: Decimal("733215.2552")}
    assert [yearly[y]["revenue_yoy_growth_pct"] for y in (2014, 2015, 2016, 2017)] == [
        None, Decimal("-2.83"), Decimal("29.47"), Decimal("20.36")]
    categories = by(run(warehouse, "products/02_category_performance"), "level", "category", "sub_category")
    assert categories[("category", "Furniture", "All")]["profit_margin_pct"] == Decimal("2.49")
    assert categories[("category", "Technology", "All")]["profit"] == Decimal("145454.9481")
    regions = by(run(warehouse, "regional/01_region_performance"), "region")
    assert regions["West"]["revenue_rank"] == 1 and regions["South"]["revenue_rank"] == 4
    states = by([r for r in run(warehouse, "regional/02_state_city_performance", top_n=3) if r["level"] == "state"],
                "state")
    assert states["California"]["revenue_rank"] == 1 and states["California"]["revenue"] == Decimal("457687.6315")
    assert states["Texas"]["profit_rank_ascending"] == 1 and states["Texas"]["profit"] == Decimal("-25729.3563")
    assert {s for s, r in states.items() if r["in_bottom_n_profit"]} == {"Texas", "Ohio", "Pennsylvania"}
    customer = run(warehouse, "customers/02_customer_ranking", top_n=1)
    assert [(r["customer_id"], r["customer_name"], r["lifetime_revenue"]) for r in customer] == [
        ("SM-20320", "Sean Miller", Decimal("25043.0500"))]
    product = [r for r in run(warehouse, "products/01_product_ranking", top_n=1) if r["ranking_list"] == "top_revenue"]
    assert [(r["product_id"], r["revenue"]) for r in product] == [("TEC-CO-10004722", Decimal("61599.8240"))]
    months = run(warehouse, "sales/03_period_ranking", top_n=1)
    picked = {(r["period_type"], r["ranking_side"]): r["period_label"] for r in months}
    assert picked[("month", "top")] == "2017-11" and picked[("month", "bottom")] == "2014-02"
    modes = by(run(warehouse, "shipping/01_ship_mode_performance"), "ship_mode_name")
    assert {m: r["orders"] for m, r in modes.items()} == {
        "Same Day": 264, "First Class": 787, "Second Class": 964, "Standard Class": 2994}
    summary = run(warehouse, "customers/01_customer_summary")[0]
    assert (summary["customers"], summary["repeat_customers"], summary["one_time_customers"]) == (793, 781, 12)
    assert summary["repeat_customer_rate_pct"] == Decimal("98.49")


# ---------------------------------------------------------------------------------------------
# Independent pandas/Decimal oracle, report by report
# ---------------------------------------------------------------------------------------------

def _month_series(oracle):
    groups = oracle.measures(lambda x: (x.order_date.year, x.order_date.month))
    first, last = min(groups), max(groups)
    series, (y, m) = [], first
    while (y, m) <= last:
        g = groups.get((y, m), {"revenue": ZERO, "profit": ZERO, "orders": 0, "units": 0})
        series.append(((y, m), g))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return series


def test_monthly_trend_windows_match_the_oracle(warehouse, oracle):
    rows = run(warehouse, "sales/01_monthly_trend")
    series = _month_series(oracle)
    assert [(r["year"], r["month"]) for r in rows] == [k for k, _ in series]
    revenues = [g["revenue"] for _, g in series]
    for i, (row, ((year, _month), g)) in enumerate(zip(rows, series, strict=True)):
        assert (row["revenue"], row["profit"], row["orders"], row["units"]) == (
            g["revenue"], g["profit"], g["orders"], g["units"])
        assert row["revenue_mom_growth_pct"] == growth_pct(g["revenue"], revenues[i - 1] if i else None)
        assert row["revenue_yoy_growth_pct"] == growth_pct(g["revenue"], revenues[i - 12] if i >= 12 else None)
        assert row["profit_yoy_change"] == (g["profit"] - series[i - 12][1]["profit"] if i >= 12 else None)
        assert row["ytd_revenue"] == sum((s[1]["revenue"] for s in series[:i + 1] if s[0][0] == year), ZERO)
        window = revenues[max(0, i - 2):i + 1]
        assert (row["ma3_revenue"], row["ma3_months"]) == (rnd(sum(window, ZERO) / len(window), 4), len(window))
        assert row["profit_margin_pct"] == ratio_pct(g["profit"], g["revenue"])
        assert row["average_order_value"] == ratio(g["revenue"], g["orders"])


def test_period_ranking_matches_the_oracle_and_keeps_ties(warehouse, oracle):
    months = {f"{y}-{m:02d}": g["revenue"] for (y, m), g in _month_series(oracle)}
    quarters = defaultdict(lambda: ZERO)
    for (y, m), g in _month_series(oracle):
        quarters[f"{y}-Q{(m - 1) // 3 + 1}"] += g["revenue"]
    rows = run(warehouse, "sales/03_period_ranking", top_n=5)
    for period_type, values in (("month", months), ("quarter", dict(quarters))):
        top, bottom = ranks(values), ranks(values, descending=False)
        for side, rk in (("top", top), ("bottom", bottom)):
            expected = {(label, rank) for label, rank in rk.items() if rank <= 5}
            got = {(r["period_label"], r["revenue_rank"]) for r in rows
                   if (r["period_type"], r["ranking_side"]) == (period_type, side)}
            assert got == expected, (period_type, side)


def test_segment_region_and_ship_mode_reports_match_the_oracle(warehouse, oracle):
    for name, key, attr in (("customers/03_segment_performance", "segment", "segment"),
                            ("regional/01_region_performance", "region", "region"),
                            ("shipping/01_ship_mode_performance", "ship_mode_name", "ship_mode")):
        rows = by(run(warehouse, name), key)
        expected = oracle.measures(lambda x, a=attr: getattr(x, a))
        assert set(rows) == set(expected), name
        for k, e in expected.items():
            for column in ("revenue", "profit", "orders", "units", "profit_margin_pct", "average_order_value"):
                assert rows[k][column] == e[column], (name, k, column)
            assert rows[k]["revenue_share_pct"] == ratio_pct(e["revenue"], oracle.scorecard["revenue"])
    durations = defaultdict(list)
    for o in oracle.orders.values():
        assert o["single_valued"]  # the data property the order-grain design relies on
        durations[o["ship_mode"]].append(oracle.shipping_days(o))
    modes = by(run(warehouse, "shipping/01_ship_mode_performance"), "ship_mode_name")
    for mode, days in durations.items():
        assert modes[mode]["avg_shipping_days"] == rnd(Decimal(sum(days)) / len(days))
        assert (modes[mode]["min_shipping_days"], modes[mode]["max_shipping_days"]) == (min(days), max(days))


def test_state_and_city_reports_group_cities_by_state(warehouse, oracle):
    rows = run(warehouse, "regional/02_state_city_performance", top_n=1000)
    states = by([r for r in rows if r["level"] == "state"], "state")
    cities = by([r for r in rows if r["level"] == "city"], "state", "city")
    exp_states = oracle.measures(lambda x: x.state)
    exp_cities = oracle.measures(lambda x: (x.state, x.city))
    assert set(cities) == set(exp_cities) and len({c for _, c in cities}) == 531  # 531 names, 604 cities
    revenue_rank = ranks({s: e["revenue"] for s, e in exp_states.items()})
    for s, e in exp_states.items():
        assert (states[s]["revenue"], states[s]["profit"], states[s]["orders"]) == (e["revenue"], e["profit"],
                                                                                    e["orders"])
        assert states[s]["revenue_rank"] == revenue_rank[s]
    for (s, c), e in exp_cities.items():
        within = ranks({cc: v["revenue"] for (ss, cc), v in exp_cities.items() if ss == s})
        assert cities[(s, c)]["revenue"] == e["revenue"] and cities[(s, c)]["revenue_rank"] == within[c]
    top3 = run(warehouse, "regional/02_state_city_performance", top_n=3)
    for row in (r for r in top3 if r["level"] == "city"):
        assert row["revenue_rank"] <= 3


def test_category_and_discount_reports_match_the_oracle(warehouse, oracle):
    rows = by(run(warehouse, "products/02_category_performance"), "level", "category", "sub_category")
    for (category, sub), e in oracle.measures(lambda x: (x.category, x.sub_category)).items():
        row = rows[("sub_category", category, sub)]
        for column in ("revenue", "profit", "orders", "units", "gross_sales", "discount_amount", "profit_margin_pct"):
            assert row[column] == e[column], (sub, column)
        assert row["weighted_discount_rate_pct"] == ratio_pct(e["discount_amount"], e["gross_sales"])
    bands = by(run(warehouse, "profitability/02_discount_impact"), "band_order")
    for band, e in oracle.measures(lambda x: band_of(x.discount)).items():
        assert (bands[band]["order_lines"], bands[band]["revenue"], bands[band]["profit"]) == (
            e["order_lines"], e["revenue"], e["profit"])
        assert bands[band]["weighted_discount_rate_pct"] == ratio_pct(e["discount_amount"], e["gross_sales"])
    assert [bands[b]["profit_margin_pct"] for b in (1, 2, 3, 4)] == [
        Decimal("29.51"), Decimal("11.91"), Decimal("-15.30"), Decimal("-77.40")]
    by_sub = by(run(warehouse, "products/03_discount_vs_profit"), "sub_category", "band_order")
    expected = oracle.measures(lambda x: (x.sub_category, band_of(x.discount)))
    assert set(by_sub) == set(expected)
    for k, e in expected.items():
        assert (by_sub[k]["revenue"], by_sub[k]["profit"]) == (e["revenue"], e["profit"])


def test_product_reports_use_product_key_identity_and_match_the_oracle(warehouse, oracle):
    products = oracle.products
    assert len(products) == 1894 and len({pid for pid, _ in products}) == 1862  # DQ-04: ids are reused
    revenue = {k: v["revenue"] for k, v in products.items()}
    units = {k: v["units"] for k, v in products.items()}
    expected_lists = {
        "top_revenue": ranks(revenue), "top_units": ranks(units), "bottom_revenue": ranks(revenue, descending=False)}
    rows = run(warehouse, "products/01_product_ranking", top_n=10)
    for list_name, rk in expected_lists.items():
        got = {((r["product_id"], r["product_name"]), r["list_rank"]) for r in rows if r["ranking_list"] == list_name}
        assert got == {(k, v) for k, v in rk.items() if v <= 10}, list_name
    # a genuine tie in the real data: two products share units rank 4, so top 4 returns 5 rows and no rank 5
    top4 = [r["list_rank"] for r in run(warehouse, "products/01_product_ranking", top_n=4)
            if r["ranking_list"] == "top_units"]
    assert top4 == [1, 2, 3, 4, 4]
    dense = {(r["product_id"], r["product_name"]): r["sub_category_revenue_rank"]
             for r in run(warehouse, "products/01_product_ranking", top_n=1000) if r["ranking_list"] == "top_revenue"}
    sub_of = {x.product: x.sub_category for x in oracle.lines}
    for sub in set(sub_of.values()):
        expected = ranks({k: v["revenue"] for k, v in products.items() if sub_of[k] == sub}, dense=True)
        assert {k: dense[k] for k in expected if k in dense} == {k: v for k, v in expected.items() if k in dense}, sub
    losses = by(run(warehouse, "profitability/03_loss_making_products"), "product_id", "product_name")
    expected_losses = {k: v for k, v in products.items() if v["profit"] < 0}
    assert set(losses) == set(expected_losses) and len(losses) == 304
    loss_rank = ranks({k: v["profit"] for k, v in expected_losses.items()}, descending=False)
    for k, v in expected_losses.items():
        assert (losses[k]["profit"], losses[k]["revenue"], losses[k]["loss_rank"]) == (v["profit"], v["revenue"],
                                                                                       loss_rank[k])


def test_profit_contributors_match_the_oracle(warehouse, oracle):
    rows = run(warehouse, "profitability/04_profit_contributors", top_n=5)
    keys = {"product": lambda x: x.product, "sub_category": lambda x: x.sub_category, "state": lambda x: x.state,
            "customer": lambda x: x.customer_id}
    for dimension, key in keys.items():
        profit = {k: v["profit"] for k, v in oracle.measures(key).items()}
        for side, rk in (("top", ranks(profit)), ("bottom", ranks(profit, descending=False))):
            got = sorted((r["profit_rank"], r["profit"]) for r in rows
                         if (r["dimension"], r["ranking_side"]) == (dimension, side))
            assert got == sorted((rk[k], profit[k]) for k in profit if rk[k] <= 5), (dimension, side)


def test_customer_ranking_matches_the_oracle(warehouse, oracle):
    rows = run(warehouse, "customers/02_customer_ranking", top_n=25)
    revenue = {c: v["revenue"] for c, v in oracle.customers.items()}
    rk = ranks(revenue)
    assert {r["customer_id"]: r["revenue_rank"] for r in rows} == {c: v for c, v in rk.items() if v <= 25}
    grand = oracle.scorecard["revenue"]
    for row in rows:
        c = row["customer_id"]
        assert row["lifetime_revenue"] == revenue[c] and row["orders"] == oracle.customers[c]["orders"]
        better_or_equal = sum((v for v in revenue.values() if v >= revenue[c]), ZERO)
        assert row["cumulative_revenue_share_pct"] == ratio_pct(better_or_equal, grand)


def test_rfm_scores_match_the_oracle_for_every_customer(warehouse, oracle):
    rows = by(run(warehouse, "customers/05_rfm_segmentation"), "customer_id")
    expected = oracle.rfm
    assert set(rows) == set(expected) and len(rows) == 793
    for c, e in expected.items():
        row = rows[c]
        assert row["reference_date"] == date(2017, 12, 31)
        for column in ("recency_days", "frequency", "monetary", "r_score", "f_score", "m_score"):
            assert row[column] == e[column], (c, column)
        assert row["rfm_cell"] == f"{e['r_score']}{e['f_score']}{e['m_score']}"
    for metric, score in (("recency_days", "r_score"), ("frequency", "f_score"), ("monetary", "m_score")):
        seen = defaultdict(set)
        for row in rows.values():
            seen[row[metric]].add(row[score])
        assert all(len(s) == 1 for s in seen.values()), f"equal {metric} must give equal {score}"
        assert {row[score] for row in rows.values()} <= {1, 2, 3, 4, 5}
    best = min(rows.values(), key=lambda r: r["recency_days"])
    worst = max(rows.values(), key=lambda r: r["recency_days"])
    assert (best["r_score"], worst["r_score"]) == (5, 1)  # fewer days = better
    assert max(rows.values(), key=lambda r: r["monetary"])["m_score"] == 5


def test_cohort_retention_and_purchase_frequency_match_the_oracle(warehouse, oracle):
    rows = by(run(warehouse, "customers/06_cohort_retention"), "cohort_year", "activity_year")
    assert set(rows) == set(oracle.cohorts)
    for k, e in oracle.cohorts.items():
        for column in ("cohort_size", "active_customers", "retention_pct", "cohort_revenue"):
            assert rows[k][column] == e[column], (k, column)
    assert [rows[(2014, y)]["active_customers"] for y in (2014, 2015, 2016, 2017)] == [595, 437, 485, 517]
    assert all(rows[(y, y)]["retention_pct"] == Decimal("100.00") for y in (2014, 2015, 2016, 2017))
    assert rows[(2014, 2016)]["retention_pct"] == ratio_pct(Decimal(485), Decimal(595))  # original cohort size
    buckets = by(run(warehouse, "customers/04_purchase_frequency"), "orders_per_customer")
    assert set(buckets) == set(oracle.frequency_buckets)
    for n, e in oracle.frequency_buckets.items():
        assert (buckets[n]["customers"], buckets[n]["revenue"]) == (e["customers"], e["revenue"])
        expected_gap = ratio(Decimal(e["gap_total"]), Decimal(e["gap_count"])) if e["gap_count"] else None
        assert buckets[n]["avg_days_between_orders"] == expected_gap


def test_shipping_duration_is_measured_per_order(warehouse, oracle):
    rows = by(run(warehouse, "shipping/02_shipping_duration"), "level", "ship_mode_name", "region")
    days = defaultdict(list)
    for o in oracle.orders.values():
        d = oracle.shipping_days(o)
        days[("ship_mode_region", o["ship_mode"], o["region"])].append(d)
        days[("ship_mode", o["ship_mode"], "All")].append(d)
        days[("total", "All", "All")].append(d)
    assert set(rows) == set(days)
    for k, values in days.items():
        assert rows[k]["orders"] == len(values)
        assert rows[k]["avg_shipping_days"] == rnd(Decimal(sum(values)) / len(values))
        assert rows[k]["orders_0_days"] == values.count(0)
    order_days = [oracle.shipping_days(o) for o in oracle.orders.values()]
    order_average = rnd(Decimal(sum(order_days)) / len(order_days), 4)
    line_average = rnd(Decimal(sum((x.ship_date - x.order_date).days for x in oracle.lines)) / len(oracle.lines), 4)
    assert (order_average, line_average) == (Decimal("3.9575"), Decimal("3.9582"))  # the grain changes the answer
    assert rows[("total", "All", "All")]["avg_shipping_days"] == rnd(order_average)
    trend = run(warehouse, "shipping/03_shipping_trend")
    quarters = {(r["year_quarter"], r["ship_mode_name"]): r for r in trend}
    q = defaultdict(list)
    for o in oracle.orders.values():
        label = f"{o['order_date'].year}-Q{(o['order_date'].month - 1) // 3 + 1}"
        q[(label, o["ship_mode"])].append(oracle.shipping_days(o))
        q[(label, "All")].append(oracle.shipping_days(o))
    assert set(quarters) == set(q)
    for k, values in q.items():
        assert (quarters[k]["orders"], quarters[k]["avg_shipping_days"]) == (
            len(values), rnd(Decimal(sum(values)) / len(values)))


# ---------------------------------------------------------------------------------------------
# Date filtering
# ---------------------------------------------------------------------------------------------

def test_date_filters_are_inclusive_and_match_the_oracle(warehouse, lines):
    cases = [(date(2017, 1, 1), date(2017, 12, 31)), (date(2017, 11, 1), date(2017, 11, 30)),
             (date(2016, 3, 5), date(2016, 3, 5)), (None, date(2014, 1, 31)), (date(2017, 12, 30), None)]
    for date_from, date_to in cases:
        (row,) = run(warehouse, "kpi/01_kpi_scorecard", date_from=date_from, date_to=date_to)
        expected = Oracle(lines, date_from, date_to).scorecard
        for column, value in expected.items():
            assert row[column] == value, (date_from, date_to, column)
    (year_2017,) = run(warehouse, "kpi/01_kpi_scorecard", date_from="2017-01-01", date_to="2017-12-31")
    assert year_2017["revenue"] == Decimal("733215.2552")
    (november,) = run(warehouse, "kpi/01_kpi_scorecard", date_from="2017-11-01", date_to="2017-11-30")
    assert november["revenue"] == Decimal("118447.8250")
    (empty,) = run(warehouse, "kpi/01_kpi_scorecard", date_from="2018-06-01", date_to="2018-06-30")
    assert (empty["order_lines"], empty["revenue"], empty["profit_margin_pct"], empty["average_order_value"]) == (
        0, Decimal(0), None, None)
    filtered = Oracle(lines, date(2016, 1, 1), date(2016, 12, 31))
    segments = by(run(warehouse, "customers/03_segment_performance", date_from="2016-01-01", date_to="2016-12-31"),
                  "segment")
    for segment, e in filtered.measures(lambda x: x.segment).items():
        assert segments[segment]["revenue"] == e["revenue"]
    rfm = run(warehouse, "customers/05_rfm_segmentation", date_from="2014-01-01", date_to="2016-06-30")
    last = max(x.order_date for x in lines if x.order_date <= date(2016, 6, 30))
    assert {r["reference_date"] for r in rfm} == {date.fromordinal(last.toordinal() + 1)}  # day after the last order


def test_period_reports_select_whole_periods_and_keep_their_windows(warehouse):
    full = by(run(warehouse, "sales/01_monthly_trend"), "year_month")
    part = run(warehouse, "sales/01_monthly_trend", date_from="2017-01-15", date_to="2017-02-01")
    assert [r["year_month"] for r in part] == ["2017-01", "2017-02"]
    for row in part:  # whole months, and MoM / YoY / MA computed before the selection
        assert row == full[row["year_month"]]
    assert part[0]["revenue_mom_growth_pct"] is not None and part[0]["revenue_yoy_growth_pct"] is not None
    years = run(warehouse, "sales/02_yearly_trend", date_from="2016-06-01", date_to="2016-06-30")
    assert [(r["year"], r["revenue"], r["revenue_yoy_growth_pct"]) for r in years] == [
        (2016, Decimal("609205.5980"), Decimal("29.47"))]


# ---------------------------------------------------------------------------------------------
# Mutation checks: a plausible wrong formula, run through the same runner, must be caught
# ---------------------------------------------------------------------------------------------

MUTATIONS = [
    ("line-margin average", "kpi/01_kpi_scorecard",
     "ROUND(100 * SUM(f.profit_amount) / NULLIF(SUM(f.sales_amount), 0), 2)",
     "ROUND(100 * AVG(f.profit_amount / f.sales_amount), 2)", "profit_margin_pct"),
    ("AOV per line", "kpi/01_kpi_scorecard",
     "ROUND(SUM(f.sales_amount) / NULLIF(COUNT(DISTINCT f.order_id), 0), 2)",
     "ROUND(SUM(f.sales_amount) / NULLIF(COUNT(*), 0), 2)", "average_order_value"),
    ("simple discount average", "kpi/01_kpi_scorecard",
     "ROUND(100 * SUM(f.discount_amount) / NULLIF(SUM(f.gross_sales_amount), 0), 2)",
     "ROUND(100 * AVG(f.discount_rate), 2)", "weighted_discount_rate_pct"),
    ("gross as revenue", "kpi/01_kpi_scorecard", "COALESCE(SUM(f.sales_amount), 0)",
     "COALESCE(SUM(f.gross_sales_amount), 0)", "revenue"),
]


def _patch_sql(monkeypatch, name, old, new):
    original = analytics.load_sql

    def patched(report):
        sql = original(report)
        if report.name == name:
            assert sql.count(old) == 1, f"mutation anchor not found once in {name}"
            sql = sql.replace(old, new)
        return sql

    monkeypatch.setattr(analytics, "load_sql", patched)


@pytest.mark.parametrize(("label", "name", "old", "new", "column"), MUTATIONS, ids=[m[0] for m in MUTATIONS])
def test_wrong_kpi_formulas_are_detected(warehouse, oracle, monkeypatch, label, name, old, new, column):
    _patch_sql(monkeypatch, name, old, new)
    (row,) = run(warehouse, name)
    assert row[column] != oracle.scorecard[column], label


def test_ntile_scoring_would_break_equal_scores_for_equal_values(warehouse, monkeypatch):
    sql_old = "LEAST(5, 1 + FLOOR(5 * PERCENT_RANK() OVER (ORDER BY c.frequency ASC)))::integer"
    _patch_sql(monkeypatch, "customers/05_rfm_segmentation", sql_old, "NTILE(5) OVER (ORDER BY c.frequency ASC)")
    seen = defaultdict(set)
    for row in run(warehouse, "customers/05_rfm_segmentation"):
        seen[row["frequency"]].add(row["f_score"])
    assert any(len(scores) > 1 for scores in seen.values())


def test_previous_year_denominator_would_change_retention(warehouse, oracle, monkeypatch):
    _patch_sql(monkeypatch, "customers/06_cohort_retention",
               "COALESCE(a.active_customers, 0) / NULLIF(c.cohort_size, 0)",
               "COALESCE(a.active_customers, 0) / NULLIF(LAG(COALESCE(a.active_customers, 0), 1, "
               "c.cohort_size::bigint) OVER (PARTITION BY c.cohort_year ORDER BY a_year.activity_year), 0)")
    rows = by(run(warehouse, "customers/06_cohort_retention"), "cohort_year", "activity_year")
    assert rows[(2014, 2016)]["retention_pct"] != oracle.cohorts[(2014, 2016)]["retention_pct"]
