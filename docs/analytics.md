# Analytics – Reporting & Analytical SQL (Phase 10)

**Project:** PostgreSQL Sales Data Warehouse
**Phase:** 10 – Reporting & Analytical SQL
**Status:** Implemented and verified in the cloud (2026-12-30) and on Windows 11 (1,176 tests passed, as reported by the project owner); committed in `9d8eb1b`.

The analytical layer answers business questions BR-01 … BR-15 ([business_requirements.md](business_requirements.md)) directly from the star schema. It is **23 read-only SQL reports** in `sql/analytics/` plus a small Python runner (`src/analytics/`). It adds **no** table, view, index, materialized view, dependency or server setting, and it changes no warehouse measure or Phase 1–9 behaviour.

---

## 1. Running a report

```powershell
python -m src.analytics.run_report --list                                   # the 23 reports
python -m src.analytics.run_report kpi/01_kpi_scorecard                     # CSV to standard output
python -m src.analytics.run_report sales/01_monthly_trend --from 2017-01-01 --to 2017-12-31
python -m src.analytics.run_report customers/02_customer_ranking --top-n 20 --csv reports\top_customers.csv
python -m src.analytics.run_report regional/01_region_performance --test   # TEST_DB_* settings
```

- **Read-only:** one `REPEATABLE READ READ ONLY` transaction that is always rolled back. A write is rejected by PostgreSQL (tested). The runner also checks that no transaction id was assigned.
- **Safe parameters:** a report name is looked up in the registry (`src/analytics/reports.py`) and never turned into a path from user input. Parameters are validated, then passed as **bound values** (`%(date_from)s`, `%(date_to)s`, `%(top_n)s`), never formatted into SQL.
- **Output:** CSV via the standard-library `csv` module, UTF-8, with a header row. Decimals are written as plain digits, dates as ISO, NULL as an empty field. Log messages go to standard error and `logs/run_report.log`.
- **Exit codes:** 0 written; 1 configuration error; 2 cannot connect (and argparse usage errors); 4 unexpected error; 5 unknown report or invalid parameter.
- **From Python:** `run_report(config, "sales/01_monthly_trend", {"date_from": "2017-01-01"})` returns columns, rows and `wrote_nothing`.

### 1.1 Parameters

| Parameter | Meaning | Validation |
|---|---|---|
| `date_from`, `date_to` | Inclusive **order-date** range; NULL = unbounded | `YYYY-MM-DD` or `datetime.date` (not a datetime); real calendar dates; `date_from <= date_to` |
| `top_n` | Rows per ranking side (default 10) | Whole number 1–1000; accepted **only** by the 5 ranking reports |

Two filter modes (each file's `-- Filter:` header says which):

| Mode | Reports | Behaviour |
|---|---|---|
| Order lines | All except `sales/*` | Only order lines with `order_date_key` in the range are aggregated |
| Whole periods | `sales/01`, `sales/02`, `sales/03` | Periods (months, quarters, years) **overlapping** the range are returned with their **whole-period** values. Windows (MoM, YoY, YTD, moving average) are computed over the full series **before** the selection, so the first selected month still has its comparisons. |

---

## 2. Conventions

- **Measures are the warehouse's own** ([data_model.md](data_model.md) §4, [business_requirements.md](business_requirements.md) §3); nothing is redefined:
  - **revenue** = `SUM(sales_amount)`, which is **net of discount**;
  - **gross sales** = `SUM(gross_sales_amount)`;
  - **cost** = `SUM(cost_amount)`, **derived** as sales − profit (the source has no cost).
- **Ratios are ratios of sums**, never averages of line ratios. For example, the margin is `SUM(profit_amount) / SUM(sales_amount)` and the weighted discount rate is `SUM(discount_amount) / SUM(gross_sales_amount)`. Every denominator is wrapped in `NULLIF(…, 0)`, so an empty group gives NULL instead of an error.
- **Rounding:** additive sums are exact (4 dp, as stored). Ratios, percentages and averages are `ROUND(…, 2)`; the moving average is rounded to 4 dp. PostgreSQL rounds half away from zero.
- **Grains** are declared in each file's `-- Grain:` header and in the registry, and tested for uniqueness:
  - **order grain** (one row per `order_id`) for AOV, purchase frequency, RFM, cohorts and shipping duration;
  - **customer grain** built on order grain;
  - **calendar spine** for trends.
- **Identity:**
  - a product is `product_key`, i.e. (`product_id`, `product_name`): 32 IDs name two products (DQ-04);
  - a city is (`state`, `city`): 531 city names cover 604 cities;
  - customers are counted from facts, because `dim_customer` also holds the Unknown member.
- **Orders are not additive across categories, sub-categories or products.** One order can contain several (1,717 orders span more than one category; category order counts add up to 7,050, not 5,009). They *are* additive across month, year, customer, segment, region, state, city and ship mode, because every order has exactly one of each. There is no order share or AOV by category.
- **Rankings** use `RANK()` and `DENSE_RANK()` on the business measure only, so genuine ties are kept: a top-N list can return more than N rows. Surrogate keys only order tied rows for presentation. Cumulative shares use a `RANGE` frame, so tied members share the same cumulative share.
- **Advanced SQL is used only where a report needs it:**
  - `LAG`: MoM, YoY, days between orders, shipping-trend change;
  - running totals: YTD, cumulative revenue and share;
  - moving average: 3 months;
  - `PERCENT_RANK`: RFM scores;
  - `FILTER` conditional aggregation: discount bands, the region × category pivot, duration buckets;
  - `GROUPING SETS`: subtotals.

---

## 3. Report catalogue

| # | Report (`sql/analytics/…sql`) | Requirements | Grain | Parameters | Content |
|---|---|---|---|---|---|
| 1 | `kpi/01_kpi_scorecard` | BR-01, 02, 03, 10, 11, 12 | one row | date range | Headline KPIs (section 4) |
| 2 | `sales/01_monthly_trend` | BR-04, 10, 12 | `year_month` | date range (periods) | Month spine; revenue, orders, units, profit, margin, AOV, MoM %, YoY %, profit YoY change, YTD revenue, 3-month moving average |
| 3 | `sales/02_yearly_trend` | BR-05, 10, 12 | `year` | date range (periods) | Year spine; YoY % for revenue and orders, profit change, cumulative revenue |
| 4 | `sales/03_period_ranking` | BR-04, 05 | `period_type, ranking_side, period_label` | date range (periods), `top_n` | Top and bottom months and quarters by revenue (zero-sales periods included) |
| 5 | `profitability/01_profit_summary` | BR-11, 12 | `period` | date range | Per year + Total: gross, discount, cost, cost ratio, profit, margin, loss lines and amount |
| 6 | `profitability/02_discount_impact` | BR-11, 12 | `band_order` | date range | BR-11 discount bands `0`, `(0, 0.20]`, `(0.20, 0.40]`, `> 0.40`, every band always returned |
| 7 | `profitability/03_loss_making_products` | BR-06, 12 | `product_key` | date range | Every product with total profit < 0, ranked by loss |
| 8 | `profitability/04_profit_contributors` | BR-06, 07, 09, 12 | `dimension, ranking_side, member_key` | date range, `top_n` | Top and bottom profit contributors: products, sub-categories, states, customers |
| 9 | `customers/01_customer_summary` | BR-07, 13 | one row | date range | Customers, repeat and one-time customers, repeat rate, orders per customer, lifetime revenue (mean, median, max) |
| 10 | `customers/02_customer_ranking` | BR-07, 10 | `customer_key` | date range, `top_n` | Top customers by lifetime revenue; profit and order ranks, share and cumulative share |
| 11 | `customers/03_segment_performance` | BR-10, 13 | `segment` | date range | Segment revenue, profit, margin, AOV, revenue per customer, shares |
| 12 | `customers/04_purchase_frequency` | BR-07 | `orders_per_customer` | date range | Customers by number of orders; average days between orders |
| 13 | `customers/05_rfm_segmentation` | BR-07, 13 | `customer_key` | date range | RFM metrics, scores 1–5, cell and segment (section 5) |
| 14 | `customers/06_cohort_retention` | BR-07, 13 | `cohort_year, activity_year` | date range | Yearly cohorts by first-order year; retention = active / **original** cohort size |
| 15 | `products/01_product_ranking` | BR-03, 06 | `ranking_list, product_key` | date range, `top_n` | Lists `top_revenue`, `top_units`, `bottom_revenue`; dense rank within sub-category; shares |
| 16 | `products/02_category_performance` | BR-03, 08, 11, 12 | `level, category, sub_category` | date range | Sub-category, category and total rows; shares of total and of the category |
| 17 | `products/03_discount_vs_profit` | BR-08, 11, 12 | `category, sub_category, band_order` | date range | Sub-category × discount band |
| 18 | `regional/01_region_performance` | BR-09, 10, 12 | `region` | date range | Region revenue, profit, margin, AOV, shares, ranks |
| 19 | `regional/02_state_city_performance` | BR-09, 12 | `level, state, city` | date range, `top_n` | All states, ranked and flagged (top-N revenue, bottom-N profit); top-N cities within each state |
| 20 | `regional/03_region_category` | BR-08, 09, 12 | `region` | date range | Pivot: revenue, profit, share and margin of each category per region |
| 21 | `shipping/01_ship_mode_performance` | BR-14, 15 | `ship_mode_name` | date range | Ship-mode sales, profit, margin, AOV, shares, order-level duration |
| 22 | `shipping/02_shipping_duration` | BR-14 | `level, ship_mode_name, region` | date range | Duration by ship mode × region, ship mode and total: average, median, minimum, maximum, orders per day count |
| 23 | `shipping/03_shipping_trend` | BR-14, 15 | `year_quarter, ship_mode_name` | date range | Quarterly duration and order revenue by ship mode and overall; change against the previous quarter |

Every BR-01 … BR-15 is covered (tested); the traceability table is in [business_requirements.md](business_requirements.md) §2.1.

---

## 4. KPI catalogue

| KPI | Definition and SQL | Columns | Grain | NULL / zero handling | Interpretation |
|---|---|---|---|---|---|
| Revenue | Net sales after discount: `SUM(sales_amount)` | `sales_amount` | Any | Empty set → 0 (`COALESCE`) | The top-line figure (BR-01); never called gross |
| Gross sales | Value before discount: `SUM(gross_sales_amount)` | generated column | Any | Empty set → 0 | Revenue before discount |
| Discount amount | `SUM(discount_amount)` | generated column | Any | Empty set → 0 | Revenue given away |
| Weighted discount rate % | `100 × SUM(discount_amount) / NULLIF(SUM(gross_sales_amount), 0)` | as above | Any | NULL without gross sales | The discount KPI: **19.79%** on the full file |
| Average line discount % | `100 × AVG(discount_rate)` | `discount_rate` | Any | NULL without lines | 15.62%; for comparison only, **not** "the discount rate" |
| Profit | `SUM(profit_amount)` | `profit_amount` | Any | Empty set → 0 | Can be negative |
| Profit margin % | `100 × SUM(profit_amount) / NULLIF(SUM(sales_amount), 0)` | both columns | Any | NULL without revenue | 12.47%; never an average of line margins |
| Cost / cost ratio % | `SUM(cost_amount)`; `100 × cost / revenue` | generated column | Any | NULLIF on the ratio | Derived, not observed |
| Orders | `COUNT(DISTINCT order_id)` | `order_id` | Any | 0 | Not additive across categories or products |
| Units | `SUM(quantity)` | `quantity` | Any | 0 | BR-03 |
| AOV | `SUM(sales_amount) / NULLIF(COUNT(DISTINCT order_id), 0)` | both columns | Overall, month, year, segment, region, state, ship mode, customer | NULL without orders | 458.61 overall |
| Unique customers | `COUNT(DISTINCT customer_key)` over facts | `customer_key` | Any | 0 | 793; not the dimension's row count |
| Repeat customer rate % | Customers with ≥ 2 orders ÷ customers | order counts | Overall | NULL without customers | 98.49% |
| Customer lifetime revenue | `SUM(sales_amount)` per customer over the loaded history (or the date range) | as above | Customer | – | **Observed** revenue 2014–2017, not a predicted CLV |
| MoM % / YoY % | `100 × (current / NULLIF(previous, 0) − 1)` on the gap-free spine | monthly or yearly series | Month / year | NULL for the first period or a zero base | For profit, the absolute change is shown instead (a percentage of a negative base is meaningless) |
| Share of total % | `100 × x / NULLIF(SUM(x) OVER (), 0)` | additive measure | Group | NULLIF | Profit shares can exceed 100 because some members lose money |
| Shipping duration (days) | `AVG(MAX(ship date) − MIN(order date))` per order | both date keys via `dim_date` | **Order** | – | Calendar days (weekends included). Descriptive only: **no SLA is defined, so no on-time or compliance claim is made** |
| Loss-making product | Product with `SUM(profit_amount) < 0` | – | Product | Products with exactly 0 profit are not loss-making | 304 products on the full file |
| RFM scores | Section 5 | order-level CTE | Customer | A single customer scores 1 | Relative to the analysed period |

---

## 5. RFM and cohort definitions

**Metrics:**
- **Reference date:** the day after the last order in the analysed period. On the supplied baseline file this is **2017-12-31**; today's date is never used.
- **Recency** = reference date − the customer's last order date, in days.
- **Frequency** = distinct orders.
- **Monetary** = revenue.

**Scores** are `LEAST(5, 1 + FLOOR(5 × PERCENT_RANK()))`, with directions chosen so that 5 is best:

| Score | Window | Better = |
|---|---|---|
| `r_score` | `PERCENT_RANK() OVER (ORDER BY recency_days DESC)` | fewer days |
| `f_score` | `PERCENT_RANK() OVER (ORDER BY frequency ASC)` | more orders |
| `m_score` | `PERCENT_RANK() OVER (ORDER BY monetary ASC)` | more revenue |

`PERCENT_RANK` gives equal values equal ranks, so **equal metrics always get equal scores** (tested). `NTILE` would split them, and a test proves it. Because of ties the buckets can be uneven; on the full file the frequency buckets are 195/134/223/82/159 customers.

**Segments**, first matching rule wins (illustrative rules, documented in the SQL header):

| Segment | Rule |
|---|---|
| Champions | r ≥ 4, f ≥ 4, m ≥ 4 |
| Loyal | r ≥ 3, f ≥ 4 |
| New or Recent | r ≥ 4, f ≤ 2 |
| At Risk | r ≤ 2, f ≥ 3 |
| Hibernating | r ≤ 2, f ≤ 2 |
| Potential Loyalist | r ≥ 3 |
| Needs Attention | everything else |

**Cohorts:**
- The cohort is the calendar year of a customer's first order in the period.
- One row is returned for every activity year from the cohort year to the last year with orders; zero-activity years are kept.
- `retention_pct` = active customers / the **original cohort size**. It is 100 in the cohort year. On the full file the 2014 cohort is 595 → 73.45% / 81.51% / 86.89%.
- Customers who bought before the period are not visible (left-censoring). The 2016 and 2017 cohorts are small (51 and 11 customers).

---

## 6. Testing

| Suite | Tests | What it proves |
|---|---|---|
| `tests/unit/test_analytics_reports.py` | 140 | Registry and file headers match (23 reports, every BR covered; the traceability table of business_requirements.md §2.1 equals the registry). Every file is a single read-only SELECT on the star schema with exactly its bound parameters and no stray `%`. Formula rules hold: no summed discount rate, no averaged line margins, `product_id` never grouped without `product_key`, `city` never without `state`, `PERCENT_RANK` directions, the cohort denominator, order-grain shipping, no `ROW_NUMBER`/`NTILE` in rankings. Parameter validation rejects bad dates, reversed ranges, datetimes, injection strings, out-of-range or boolean `top_n`, `top_n` on non-ranking reports, unknown names and path-like report names. CSV formatting is checked, and CLI exit codes are checked without a database. |
| `tests/integration/test_reports_real_file.py` | 48 | The **real file**, loaded once. The scorecard reproduces the §4 baseline exactly. All 23 reports are read-only and unique at their grain. A forced write fails (`ReadOnlySqlTransaction`). Grouped totals add up with no double counting; the category order overlap is 7,050 vs 5,009. Known Superstore figures match. Every report agrees with an **independent pandas + Decimal oracle** over the raw CSV: monthly windows, period ranks with ties, segments, regions, ship modes, states and cities, categories, discount bands, product lists and dense ranks, loss-making products, profit contributors, customer ranks and cumulative shares, RFM for all 793 customers, cohorts, purchase frequency, order-grain durations. Date filters are inclusive. Period reports return whole periods with windows computed before the selection. Mutation checks cover the scorecard formulas, `NTILE` scoring and the cohort denominator. |
| `tests/integration/test_reports_synthetic.py` | 10 | Hand-computed small batches: missing months and years on the spine, MoM/YoY with zero and missing bases, YTD reset, partial moving averages. Ties in `RANK`, `DENSE_RANK` and the cumulative share. Every discount band with NULL ratios; empty periods. Inclusive boundaries (leap day, first and last day). RFM directions, ties and segments. Cohort retention against the original size, including a zero-activity year. A multi-category order. Product IDs with two names; same-named cities in two states. Order-grain versus line-grain shipping (3.00 vs 4.00 days). |

The two existing project-wide SQL safety rules (`test_no_destructive_sql_in_project_scripts`, `test_no_destructive_statements`) also scan the 23 report files, adding 46 parametrized cases; the full suite is 1,176 tests.

Outside the suite, 22 deliberate mutations were run against these tests and **all 22 were caught**: 19 in the SQL (spine, LAG offset, moving-average frame, YTD reset, windows after the filter, `ROW_NUMBER` instead of `RANK`, `RANK` instead of `DENSE_RANK`, `ROWS` frame, RFM direction and reference date, cohort zero years, line-grain shipping, exclusive date start, band boundary, zero-profit losses, bottom-side rank, per-customer gaps, share base, state rank metric) and 3 in the runner (not read-only, `READ COMMITTED`, missing range check).

---

## 7. Performance (cloud PostgreSQL 16.16 only)

Measured by Claude in the **cloud** (PostgreSQL 16.16, default settings) on a scratch database loaded with the real file: 9,994 facts, `fact_sales` 182 pages, database 20 MiB. These are **not** local PostgreSQL 17 results; no local measurement has been made.

| Report | Rows | End-to-end median (ms, incl. connection) | Server execution median (ms) | 2017 filter, end-to-end (ms) |
|---|---|---|---|---|
| kpi/01_kpi_scorecard | 1 | 28.4 | 14.2 | 17.5 |
| sales/01_monthly_trend | 48 | 26.0 | 12.5 | 25.4 |
| sales/02_yearly_trend | 4 | 24.5 | 15.2 | 26.3 |
| sales/03_period_ranking | 40 | 27.1 | 19.9 | 22.3 |
| profitability/01_profit_summary | 5 | 21.1 | 5.9 | 15.9 |
| profitability/02_discount_impact | 4 | 20.4 | 7.1 | 17.0 |
| profitability/03_loss_making_products | 304 | 24.7 | 8.2 | 17.1 |
| profitability/04_profit_contributors | 80 | 48.0 | 34.1 | 32.6 |
| customers/01_customer_summary | 1 | 16.7 | 5.1 | 14.2 |
| customers/02_customer_ranking | 10 | 24.7 | 13.7 | 19.8 |
| customers/03_segment_performance | 3 | 27.8 | 13.3 | 18.1 |
| customers/04_purchase_frequency | 14 | 25.2 | 11.8 | 17.7 |
| customers/05_rfm_segmentation | 793 | 34.0 | 12.5 | 19.9 |
| customers/06_cohort_retention | 10 | 22.9 | 9.6 | 16.3 |
| products/01_product_ranking | 30 | 28.7 | 18.7 | 25.9 |
| products/02_category_performance | 21 | 40.0 | 26.7 | 24.7 |
| products/03_discount_vs_profit | 46 | 19.7 | 7.2 | 14.8 |
| regional/01_region_performance | 4 | 25.0 | 13.5 | 15.8 |
| regional/02_state_city_performance | 399 | 61.0 | 41.5 | 27.8 |
| regional/03_region_category | 4 | 19.5 | 7.7 | 14.2 |
| shipping/01_ship_mode_performance | 4 | 28.8 | 19.2 | 17.3 |
| shipping/02_shipping_duration | 21 | 24.3 | 14.9 | 19.9 |
| shipping/03_shipping_trend | 80 | 30.0 | 15.5 | 19.3 |

- **Totals:** all 23 reports in sequence took 0.62 s. Python's peak traced memory per run was at most 914 KiB (the RFM report's 793 rows); process RSS was 44 MiB. JIT never triggered.
- **Measurement note:** server times come from `EXPLAIN ANALYZE`, which includes per-node timing overhead.
- **Plans:** hash joins and one sequential scan of the 182-page fact table, which is optimal at this size. An order-date filter can use the existing `ix_fact_sales_order_date_key`.
- **No new database objects:** no index or materialized view is justified by this evidence. A materialized view would also have to be refreshed together with every load.

---

## 8. Limitations

- **Fictional data:** margins are illustrative, and cost is derived.
- **Type 1 dimensions:** a changed segment or category restates history.
- **Near-duplicate lines:** the pair of DQ-06 (281.37) is counted twice by design (two Row IDs).
- **Customer history:**
  - RFM and cohorts are relative to the analysed period;
  - customers active before 2014 are not visible;
  - RFM segment rules are illustrative and should be agreed with the business before use.
- **Shipping:** measured in calendar days with no SLA, so no compliance statement can be made.
- **Filtering:** period reports (`sales/*`) return whole periods. A date range that starts mid-month still shows the whole month (documented in each header).
- **The shipping-trend change** compares with the previous selected quarter in which that ship mode had orders.
- **Medians** use `percentile_cont` (computed in floating point), rounded to 2 or 4 dp.
- **Real-file tests:** they need an empty test warehouse, because the reports read the whole warehouse. The module fails clearly if it is not empty.
- **Test isolation:** the integration modules are named `test_reports_*`, so they run after the Phase 9 tests, whose planner-estimate assertions depend on the staging data in the test database.
  - At module end the real-file module removes its own warehouse, staging and audit rows (guarded `cleanup_loads` and `cleanup_batches`), then vacuums the touched tables (test database only).
  - With the earlier names, an intermittent failure of one Phase 9 estimate test was seen; it has not recurred since.
