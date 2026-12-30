-- Report: kpi/01_kpi_scorecard
-- Title: KPI scorecard
-- Requirements: BR-01, BR-02, BR-03, BR-10, BR-11, BR-12
-- Grain: one row
-- Parameters: date_from, date_to
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- Headline KPIs (docs/analytics.md, KPI catalogue). Additive measures are exact
-- sums of the stored 4-decimal values; ratios are computed from those sums
-- (never from per-line ratios) and rounded to 2 dp. revenue = SUM(sales_amount)
-- is NET of discount; gross sales = SUM(gross_sales_amount); cost is derived
-- (sales_amount - profit_amount), not observed. An empty period gives 0 for the
-- sums and NULL for every ratio.
WITH params AS (
    SELECT COALESCE(to_char(CAST(%(date_from)s AS date), 'YYYYMMDD')::integer, 0)      AS from_key,
           COALESCE(to_char(CAST(%(date_to)s AS date), 'YYYYMMDD')::integer, 99991231) AS to_key
), facts AS (
    SELECT f.*
    FROM warehouse.fact_sales AS f
    CROSS JOIN params AS p
    WHERE f.order_date_key BETWEEN p.from_key AND p.to_key
)
SELECT COUNT(*)                                                                         AS order_lines,
       COUNT(DISTINCT f.order_id)                                                       AS orders,
       COALESCE(SUM(f.quantity), 0)                                                     AS units,
       COUNT(DISTINCT f.product_key)                                                    AS products_sold,
       COUNT(DISTINCT f.customer_key)                                                   AS customers,
       COALESCE(SUM(f.sales_amount), 0)                                                 AS revenue,
       COALESCE(SUM(f.gross_sales_amount), 0)                                           AS gross_sales,
       COALESCE(SUM(f.discount_amount), 0)                                              AS discount_amount,
       ROUND(100 * SUM(f.discount_amount) / NULLIF(SUM(f.gross_sales_amount), 0), 2)    AS weighted_discount_rate_pct,
       ROUND(100 * AVG(f.discount_rate), 2)                                             AS avg_line_discount_pct,
       COALESCE(SUM(f.cost_amount), 0)                                                  AS cost,
       ROUND(100 * SUM(f.cost_amount) / NULLIF(SUM(f.sales_amount), 0), 2)             AS cost_ratio_pct,
       COALESCE(SUM(f.profit_amount), 0)                                                AS profit,
       ROUND(100 * SUM(f.profit_amount) / NULLIF(SUM(f.sales_amount), 0), 2)           AS profit_margin_pct,
       ROUND(SUM(f.sales_amount) / NULLIF(COUNT(DISTINCT f.order_id), 0), 2)            AS average_order_value,
       COUNT(*) FILTER (WHERE f.profit_amount < 0)                                      AS loss_making_lines,
       MIN(d.full_date)                                                                 AS first_order_date,
       MAX(d.full_date)                                                                 AS last_order_date
FROM facts AS f
LEFT JOIN warehouse.dim_date AS d ON d.date_key = f.order_date_key;
