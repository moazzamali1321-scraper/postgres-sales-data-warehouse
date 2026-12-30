"""Phase 10: report logic on small synthetic batches with hand-computed answers.

Each test loads its own rows through the real extraction and load (``load_env``:
own ``t5_`` source, guarded per-test cleanup), so the warehouse holds exactly
these rows while the reports run. The expected values below are worked out by
hand, independently of the SQL: calendar spine and missing months, LAG, YoY,
running totals and moving averages, genuine ranking ties, NULL and zero
denominators, inclusive date boundaries, RFM scores and segments, cohort
retention against the original cohort size, category order overlap, product and
city identity, and shipping duration at order grain.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from src.analytics.reports import run_report
from tests.csv_factory import make_row

pytestmark = pytest.mark.integration

D = Decimal


def line(row_id: int, order_date: date, sales: str = "100", *, ship_days: int = 2, order_id: str | None = None,
         profit: str = "10", **overrides) -> list[str]:
    ship = date.fromordinal(order_date.toordinal() + ship_days)
    return make_row(row_id, order_id=order_id or f"CA-{order_date.year}-{100000 + row_id}",
                    order_date=f"{order_date.month}/{order_date.day}/{order_date.year}",
                    ship_date=f"{ship.month}/{ship.day}/{ship.year}", sales=sales, quantity="1", discount="0",
                    profit=profit, **overrides)


def customer(n: int) -> dict[str, str]:
    return {"customer_id": f"ZZ-{10000 + n}", "customer_name": f"Customer {n}"}


def product(n: int, sub_category: str = "Bookcases", category: str = "Furniture", name: str | None = None) -> dict:
    return {"product_id": f"FUR-ZZ-{10000000 + n}", "product_name": name or f"Product {n}",
            "category": category, "sub_category": sub_category}


def report(env, name, **params):
    result = run_report(env.config, name, params)
    assert result.wrote_nothing
    return result.as_dicts()


def load(env, rows):
    extracted = env.extract(rows)
    assert extracted.status == "SUCCESS", extracted.message
    assert env.load().status == "LOADED"
    assert env.scalar("SELECT count(*) FROM warehouse.fact_sales") == len(rows), "warehouse must hold only this test"


def test_monthly_spine_fills_missing_months_and_windows_use_it(load_env):
    load(load_env, [
        line(1, date(2016, 1, 10), "100", profit="10"),
        line(2, date(2016, 3, 10), "300", profit="30"),
        line(3, date(2017, 1, 10), "150", profit="5"),
        line(4, date(2017, 3, 5), "50", profit="-20"),
    ])
    rows = {r["year_month"]: r for r in report(load_env, "sales/01_monthly_trend")}
    assert list(rows) == [f"2016-{m:02d}" for m in range(1, 13)] + ["2017-01", "2017-02", "2017-03"]
    feb = rows["2016-02"]  # a month without sales: zeros, NULL ratios
    assert (feb["revenue"], feb["orders"], feb["profit_margin_pct"], feb["average_order_value"]) == (0, 0, None, None)
    assert rows["2016-01"]["revenue_mom_growth_pct"] is None  # no previous month
    assert rows["2016-03"]["revenue_mom_growth_pct"] is None  # previous month is 0
    assert rows["2016-04"]["revenue_mom_growth_pct"] == D("-100.00")
    assert rows["2017-01"]["revenue_yoy_growth_pct"] == D("50.00")  # 150 vs 100 twelve rows earlier
    assert rows["2017-02"]["revenue_yoy_growth_pct"] is None  # February 2016 had no sales
    assert rows["2017-03"]["revenue_yoy_growth_pct"] == D("-83.33")  # 50 vs 300
    assert rows["2017-01"]["profit_yoy_change"] == D("-5.0000")
    assert [rows[m]["ytd_revenue"] for m in ("2016-01", "2016-02", "2016-03", "2016-12", "2017-01", "2017-03")] == [
        D(100), D(100), D(400), D(400), D(150), D(200)]  # resets each year
    assert [(rows[m]["ma3_revenue"], rows[m]["ma3_months"]) for m in ("2016-01", "2016-02", "2016-03", "2016-04")] == [
        (D("100.0000"), 1), (D("50.0000"), 2), (D("133.3333"), 3), (D("100.0000"), 3)]
    selected = report(load_env, "sales/01_monthly_trend", date_from="2017-03-01", date_to="2017-03-31")
    assert selected == [rows["2017-03"]]  # LAG(12) still sees 2016-03 outside the selection


def test_yearly_spine_and_growth_with_a_missing_year(load_env):
    load(load_env, [line(1, date(2014, 5, 1), "100"), line(2, date(2016, 5, 1), "200")])
    rows = {r["year"]: r for r in report(load_env, "sales/02_yearly_trend")}
    assert list(rows) == [2014, 2015, 2016]
    assert (rows[2015]["revenue"], rows[2015]["revenue_yoy_growth_pct"]) == (0, D("-100.00"))
    assert rows[2016]["revenue_yoy_growth_pct"] is None  # 2015 had no sales: zero denominator
    assert [rows[y]["cumulative_revenue"] for y in (2014, 2015, 2016)] == [D(100), D(100), D(300)]


def test_rankings_keep_genuine_ties(load_env):
    load(load_env, [
        line(1, date(2016, 1, 5), "100", **product(1), **customer(1)),
        line(2, date(2016, 2, 5), "100", **product(2), **customer(2)),
        line(3, date(2016, 3, 5), "50", **product(3), **customer(3)),
        line(4, date(2016, 4, 5), "80", **product(4, "Chairs"), **customer(4)),
    ])
    top1 = [r for r in report(load_env, "products/01_product_ranking", top_n=1) if r["ranking_list"] == "top_revenue"]
    assert sorted((r["product_id"], r["list_rank"]) for r in top1) == [("FUR-ZZ-10000001", 1), ("FUR-ZZ-10000002", 1)]
    top3 = report(load_env, "products/01_product_ranking", top_n=3)
    revenue_list = [(r["product_id"][-1], r["list_rank"]) for r in top3 if r["ranking_list"] == "top_revenue"]
    assert sorted(revenue_list) == [("1", 1), ("2", 1), ("4", 3)]  # RANK leaves a gap after a tie
    assert [rank for _, rank in revenue_list] == [1, 1, 3]  # ordered by rank; key order only within a tie
    dense = {r["product_id"][-1]: r["sub_category_revenue_rank"] for r in top3 if r["ranking_list"] == "top_revenue"}
    assert dense == {"1": 1, "2": 1, "4": 1}
    bottom = [(r["product_id"][-1], r["list_rank"]) for r in top3 if r["ranking_list"] == "bottom_revenue"]
    assert sorted(bottom, key=lambda b: (b[1], b[0])) == [("3", 1), ("4", 2), ("1", 3), ("2", 3)]
    all_products = {r["product_id"][-1]: r for r in report(load_env, "products/01_product_ranking", top_n=10)
                    if r["ranking_list"] == "top_revenue"}
    assert all_products["3"]["sub_category_revenue_rank"] == 2  # DENSE_RANK in Bookcases: 100, 100, 50 -> 1, 1, 2
    assert all_products["1"]["cumulative_revenue_share_pct"] == all_products["2"]["cumulative_revenue_share_pct"]
    customers = report(load_env, "customers/02_customer_ranking", top_n=1)
    assert len({r["cumulative_revenue_share_pct"] for r in customers}) == 1  # RANGE frame: ties share it
    assert customers[0]["cumulative_revenue_share_pct"] == D("60.61")  # (100 + 100) / 330
    assert sorted((r["customer_id"], r["revenue_rank"]) for r in customers) == [("ZZ-10001", 1), ("ZZ-10002", 1)]
    months = report(load_env, "sales/03_period_ranking", top_n=1)
    top_months = [r["period_label"] for r in months if (r["period_type"], r["ranking_side"]) == ("month", "top")]
    assert top_months == ["2016-01", "2016-02"]


def test_zero_denominators_give_null_ratios_not_errors(load_env):
    load(load_env, [line(1, date(2016, 6, 1), "100", profit="0")])
    bands = {r["band_order"]: r for r in report(load_env, "profitability/02_discount_impact")}
    assert list(bands) == [1, 2, 3, 4]  # every band, also the empty ones
    assert (bands[1]["order_lines"], bands[1]["weighted_discount_rate_pct"], bands[1]["profit_margin_pct"]) == (
        1, D("0.00"), D("0.00"))
    for empty in (2, 3, 4):
        row = bands[empty]
        assert (row["order_lines"], row["revenue"], row["weighted_discount_rate_pct"], row["profit_margin_pct"],
                row["line_share_pct"], row["loss_line_pct"]) == (0, 0, None, None, D("0.00"), None)
    (nothing,) = report(load_env, "kpi/01_kpi_scorecard", date_from="2017-01-01")
    assert (nothing["orders"], nothing["revenue"], nothing["average_order_value"], nothing["profit_margin_pct"],
            nothing["weighted_discount_rate_pct"], nothing["cost_ratio_pct"]) == (0, 0, None, None, None, None)
    assert report(load_env, "profitability/03_loss_making_products") == []  # zero profit is not a loss
    (summary,) = report(load_env, "customers/01_customer_summary", date_from="2017-01-01")
    assert (summary["customers"], summary["repeat_customer_rate_pct"], summary["avg_lifetime_revenue"]) == (
        0, None, None)


def test_date_filters_are_inclusive_at_both_ends(load_env):
    load(load_env, [line(1, date(2016, 2, 29), "1"), line(2, date(2016, 3, 1), "10"),
                    line(3, date(2016, 3, 31), "100"), line(4, date(2016, 4, 1), "1000")])
    for date_from, date_to, revenue in (("2016-03-01", "2016-03-31", D(110)), ("2016-03-31", "2016-03-31", D(100)),
                                        ("2016-03-01", "2016-03-01", D(10)), (None, "2016-02-29", D(1)),
                                        ("2016-04-01", None, D(1000)), ("2016-03-02", "2016-03-30", D(0))):
        (row,) = report(load_env, "kpi/01_kpi_scorecard", date_from=date_from, date_to=date_to)
        assert row["revenue"] == revenue, (date_from, date_to)


def _rfm_rows():
    orders = {  # customer -> order dates and revenue per order
        1: [(date(2017, 6, 1), "600")],
        2: [(date(2017, 12, 20), "100")],
        3: [(date(2016, 1, 5), "50"), (date(2017, 3, 1), "50")],
        4: [(date(2015, 1, 5), "100"), (date(2016, 1, 5), "100"), (date(2017, 11, 1), "100")],
        5: [(date(2015, 2, 5), "200"), (date(2015, 6, 5), "200"), (date(2017, 8, 1), "200")],
        6: [(date(2014, 3, 5), "50"), (date(2016, 3, 5), "50"), (date(2016, 6, 5), "50"), (date(2017, 12, 30), "50")],
    }
    rows, row_id = [], 1
    for c, items in orders.items():
        for d, sales in items:
            rows.append(line(row_id, d, sales, **customer(c)))
            row_id += 1
    return rows


def test_rfm_scores_direction_ties_and_segments(load_env):
    load(load_env, _rfm_rows())
    rows = {int(r["customer_id"][-1]): r for r in report(load_env, "customers/05_rfm_segmentation")}
    assert {r["reference_date"] for r in rows.values()} == {date(2017, 12, 31)}
    assert {c: r["recency_days"] for c, r in rows.items()} == {1: 213, 2: 11, 3: 305, 4: 60, 5: 152, 6: 1}
    assert {c: r["frequency"] for c, r in rows.items()} == {1: 1, 2: 1, 3: 2, 4: 3, 5: 3, 6: 4}
    # n = 6, so score = 1 + FLOOR(5 * (rank - 1) / 5) = rank, capped at 5; tied values share the rank
    assert {c: r["r_score"] for c, r in rows.items()} == {3: 1, 1: 2, 5: 3, 4: 4, 2: 5, 6: 5}  # fewer days = better
    assert {c: r["f_score"] for c, r in rows.items()} == {1: 1, 2: 1, 3: 3, 4: 4, 5: 4, 6: 5}  # more orders = better
    assert {c: r["m_score"] for c, r in rows.items()} == {2: 1, 3: 1, 6: 3, 4: 4, 1: 5, 5: 5}  # more revenue = better
    assert {c: r["rfm_segment"] for c, r in rows.items()} == {
        1: "Hibernating", 2: "New or Recent", 3: "At Risk", 4: "Champions", 5: "Loyal", 6: "Loyal"}
    assert rows[4]["rfm_cell"] == "444"


def test_cohort_retention_uses_the_original_cohort_size(load_env):
    load(load_env, _rfm_rows())
    rows = {(r["cohort_year"], r["activity_year"]): r for r in report(load_env, "customers/06_cohort_retention")}
    assert sorted(rows) == [(2014, 2014), (2014, 2015), (2014, 2016), (2014, 2017), (2015, 2015), (2015, 2016),
                            (2015, 2017), (2016, 2016), (2016, 2017), (2017, 2017)]
    cohort_2015 = [(rows[(2015, y)]["active_customers"], rows[(2015, y)]["retention_pct"]) for y in (2015, 2016, 2017)]
    assert cohort_2015 == [(2, D("100.00")), (1, D("50.00")), (2, D("100.00"))]  # 2/2, not 2/1 in 2017
    assert rows[(2017, 2017)]["cohort_size"] == 2 and rows[(2015, 2016)]["cohort_revenue"] == D(100)
    zero_year = rows[(2014, 2015)]  # the 2014 cohort (customer 6) did not buy in 2015: the row is still there
    assert (zero_year["active_customers"], zero_year["retention_pct"], zero_year["cohort_revenue"]) == (0, D("0.00"), 0)
    assert rows[(2014, 2016)]["retention_pct"] == D("100.00")
    freq = {r["orders_per_customer"]: r for r in report(load_env, "customers/04_purchase_frequency")}
    assert {n: r["customers"] for n, r in freq.items()} == {1: 2, 2: 1, 3: 2, 4: 1}
    assert freq[1]["avg_days_between_orders"] is None
    assert freq[2]["avg_days_between_orders"] == D("421.00")  # 2016-01-05 -> 2017-03-01
    (summary,) = report(load_env, "customers/01_customer_summary")
    assert (summary["customers"], summary["repeat_customers"], summary["repeat_customer_rate_pct"]) == (
        6, 4, D("66.67"))


def test_orders_spanning_categories_are_counted_once_overall(load_env):
    load(load_env, [
        line(1, date(2016, 5, 1), "100", order_id="CA-2016-900001", **product(1)),
        line(2, date(2016, 5, 1), "200", order_id="CA-2016-900001", **product(2, "Phones", "Technology")),
        line(3, date(2016, 5, 2), "50", order_id="CA-2016-900002", **product(3)),
    ])
    rows = {(r["level"], r["category"], r["sub_category"]): r
            for r in report(load_env, "products/02_category_performance")}
    assert rows[("total", "All", "All")]["orders"] == 2
    assert rows[("category", "Furniture", "All")]["orders"] == 2
    assert rows[("category", "Technology", "All")]["orders"] == 1
    (score,) = report(load_env, "kpi/01_kpi_scorecard")
    assert (score["orders"], score["average_order_value"]) == (2, D("175.00"))  # 350 / 2 orders, not 3 lines


def test_product_identity_and_city_identity(load_env):
    load(load_env, [
        line(1, date(2016, 7, 1), "10", **product(1, name="Same Id A")),
        line(2, date(2016, 7, 2), "20", **product(1, name="Same Id B")),
        line(3, date(2016, 7, 3), "30", city="Springfield", state="Illinois", region="Central", postal_code="62701"),
        line(4, date(2016, 7, 4), "40", city="Springfield", state="Missouri", region="Central", postal_code="65801"),
    ])
    ranked = [r for r in report(load_env, "products/01_product_ranking", top_n=10)
              if r["ranking_list"] == "top_revenue"]
    same_id = [r for r in ranked if r["product_id"] == "FUR-ZZ-10000001"]
    assert sorted((r["product_name"], r["revenue"]) for r in same_id) == [("Same Id A", D(10)), ("Same Id B", D(20))]
    assert len({r["product_key"] for r in same_id}) == 2
    cities = [r for r in report(load_env, "regional/02_state_city_performance", top_n=10) if r["level"] == "city"]
    springfield = sorted((r["state"], r["revenue"]) for r in cities if r["city"] == "Springfield")
    assert springfield == [("Illinois", D(30)), ("Missouri", D(40))]


def test_shipping_duration_is_averaged_per_order_not_per_line(load_env):
    load(load_env, [
        line(1, date(2016, 8, 1), ship_days=5, order_id="CA-2016-800001", ship_mode="Standard Class"),
        line(2, date(2016, 8, 1), ship_days=5, order_id="CA-2016-800001", ship_mode="Standard Class"),
        line(3, date(2016, 8, 1), ship_days=5, order_id="CA-2016-800001", ship_mode="Standard Class"),
        line(4, date(2016, 8, 2), ship_days=1, order_id="CA-2016-800002", ship_mode="Standard Class"),
    ])
    (mode,) = report(load_env, "shipping/01_ship_mode_performance")
    assert (mode["orders"], mode["order_lines"], mode["avg_shipping_days"]) == (2, 4, D("3.00"))  # per line: 4.00
    duration = {(r["level"], r["ship_mode_name"], r["region"]): r
                for r in report(load_env, "shipping/02_shipping_duration")}
    total = duration[("total", "All", "All")]
    assert (total["orders"], total["orders_1_day"], total["orders_5_days"], total["median_shipping_days"]) == (
        2, 1, 1, D("3.00"))
    (quarter, all_modes) = report(load_env, "shipping/03_shipping_trend")
    assert (quarter["ship_mode_name"], all_modes["ship_mode_name"], all_modes["avg_shipping_days"]) == (
        "Standard Class", "All", D("3.00"))
