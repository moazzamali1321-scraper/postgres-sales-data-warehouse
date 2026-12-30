-- Report: sales/01_monthly_trend
-- Title: Monthly sales trend
-- Requirements: BR-04, BR-10, BR-12
-- Grain: year_month
-- Parameters: date_from, date_to
-- Filter: months overlapping [date_from, date_to] are returned; their values are always whole months
--
-- One row per calendar month from the first to the last month with sales, on a
-- gap-free calendar spine from warehouse.dim_date: a month without sales is a
-- row with zeros, so LAG(1) is always the previous month and LAG(12) the same
-- month one year earlier. All window functions run over the full series BEFORE
-- the date selection, so the first selected month still has its MoM, YoY,
-- year-to-date and moving-average values.
--   revenue_mom_growth_pct  100 * (revenue / previous month - 1); NULL if there is no previous month or it is 0
--   revenue_yoy_growth_pct  the same against the same month one year earlier
--   profit_yoy_change       profit - profit of the same month a year earlier (a percentage of a negative base is meaningless)
--   ytd_revenue             running total within the calendar year
--   ma3_revenue             average revenue of this and up to 2 previous months (ma3_months says how many)
WITH params AS (
    SELECT CAST(%(date_from)s AS date) AS date_from, CAST(%(date_to)s AS date) AS date_to
), bounds AS (
    SELECT MIN(order_date_key) AS first_key, MAX(order_date_key) AS last_key FROM warehouse.fact_sales
), spine AS (
    SELECT d.year, d.month, d.year_month, MIN(d.full_date) AS month_start, MAX(d.full_date) AS month_end
    FROM warehouse.dim_date AS d
    WHERE (d.year, d.month) IN (
        SELECT c.year, c.month
        FROM warehouse.dim_date AS c
        CROSS JOIN bounds AS b
        WHERE c.date_key BETWEEN b.first_key AND b.last_key
    )
    GROUP BY d.year, d.month, d.year_month
), monthly AS (
    SELECT d.year, d.month,
           COUNT(*)                   AS order_lines,
           COUNT(DISTINCT f.order_id) AS orders,
           SUM(f.quantity)            AS units,
           SUM(f.sales_amount)        AS revenue,
           SUM(f.profit_amount)       AS profit
    FROM warehouse.fact_sales AS f
    JOIN warehouse.dim_date AS d ON d.date_key = f.order_date_key
    GROUP BY d.year, d.month
), series AS (
    SELECT s.year, s.month, s.year_month, s.month_start, s.month_end,
           COALESCE(m.order_lines, 0) AS order_lines,
           COALESCE(m.orders, 0)      AS orders,
           COALESCE(m.units, 0)       AS units,
           COALESCE(m.revenue, 0)     AS revenue,
           COALESCE(m.profit, 0)      AS profit
    FROM spine AS s
    LEFT JOIN monthly AS m ON m.year = s.year AND m.month = s.month
), measured AS (
    SELECT s.*,
           LAG(s.revenue) OVER w                                   AS previous_month_revenue,
           LAG(s.revenue, 12) OVER w                               AS same_month_last_year_revenue,
           LAG(s.profit, 12) OVER w                                AS same_month_last_year_profit,
           SUM(s.revenue) OVER (PARTITION BY s.year ORDER BY s.month) AS ytd_revenue,
           AVG(s.revenue) OVER (w ROWS BETWEEN 2 PRECEDING AND CURRENT ROW)  AS ma3_revenue,
           COUNT(*) OVER (w ROWS BETWEEN 2 PRECEDING AND CURRENT ROW)        AS ma3_months
    FROM series AS s
    WINDOW w AS (ORDER BY s.year, s.month)
)
SELECT m.year,
       m.month,
       m.year_month,
       m.month_start,
       m.month_end,
       m.order_lines,
       m.orders,
       m.units,
       m.revenue,
       m.profit,
       ROUND(100 * m.profit / NULLIF(m.revenue, 0), 2)                                       AS profit_margin_pct,
       ROUND(m.revenue / NULLIF(m.orders, 0), 2)                                             AS average_order_value,
       ROUND(100 * (m.revenue / NULLIF(m.previous_month_revenue, 0) - 1), 2)                 AS revenue_mom_growth_pct,
       ROUND(100 * (m.revenue / NULLIF(m.same_month_last_year_revenue, 0) - 1), 2)           AS revenue_yoy_growth_pct,
       m.profit - m.same_month_last_year_profit                                              AS profit_yoy_change,
       m.ytd_revenue,
       ROUND(m.ma3_revenue, 4)                                                               AS ma3_revenue,
       m.ma3_months
FROM measured AS m
CROSS JOIN params AS p
WHERE (p.date_from IS NULL OR m.month_end >= p.date_from)
  AND (p.date_to IS NULL OR m.month_start <= p.date_to)
ORDER BY m.year, m.month;
