-- Report: profitability/01_profit_summary
-- Title: Profit summary
-- Requirements: BR-11, BR-12
-- Grain: period
-- Parameters: date_from, date_to
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- One row per order year plus a 'Total' row (GROUPING SETS). Cost is DERIVED
-- (sales_amount - profit_amount); the source has no cost column. Margins and
-- rates are ratios of sums, never averages of line ratios.
--   loss_amount                 sum of the negative line profits (<= 0)
--   profit_on_profitable_lines  sum of the positive line profits
--   loss_line_pct               share of order lines with negative profit
WITH params AS (
    SELECT COALESCE(to_char(CAST(%(date_from)s AS date), 'YYYYMMDD')::integer, 0)      AS from_key,
           COALESCE(to_char(CAST(%(date_to)s AS date), 'YYYYMMDD')::integer, 99991231) AS to_key
), facts AS (
    SELECT f.*
    FROM warehouse.fact_sales AS f
    CROSS JOIN params AS p
    WHERE f.order_date_key BETWEEN p.from_key AND p.to_key
)
SELECT CASE WHEN GROUPING(d.year) = 1 THEN 'Total' ELSE d.year::text END                AS period,
       COUNT(*)                                                                        AS order_lines,
       SUM(f.sales_amount)                                                             AS revenue,
       SUM(f.gross_sales_amount)                                                       AS gross_sales,
       SUM(f.discount_amount)                                                          AS discount_amount,
       ROUND(100 * SUM(f.discount_amount) / NULLIF(SUM(f.gross_sales_amount), 0), 2)   AS weighted_discount_rate_pct,
       SUM(f.cost_amount)                                                              AS cost,
       ROUND(100 * SUM(f.cost_amount) / NULLIF(SUM(f.sales_amount), 0), 2)            AS cost_ratio_pct,
       SUM(f.profit_amount)                                                            AS profit,
       ROUND(100 * SUM(f.profit_amount) / NULLIF(SUM(f.sales_amount), 0), 2)          AS profit_margin_pct,
       COUNT(*) FILTER (WHERE f.profit_amount < 0)                                     AS loss_making_lines,
       ROUND(100.0 * COUNT(*) FILTER (WHERE f.profit_amount < 0) / NULLIF(COUNT(*), 0), 2) AS loss_line_pct,
       COALESCE(SUM(f.profit_amount) FILTER (WHERE f.profit_amount < 0), 0)            AS loss_amount,
       COALESCE(SUM(f.profit_amount) FILTER (WHERE f.profit_amount > 0), 0)            AS profit_on_profitable_lines
FROM facts AS f
JOIN warehouse.dim_date AS d ON d.date_key = f.order_date_key
GROUP BY GROUPING SETS ((d.year), ())
ORDER BY GROUPING(d.year), d.year;
