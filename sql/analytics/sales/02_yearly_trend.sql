-- Report: sales/02_yearly_trend
-- Title: Yearly sales trend
-- Requirements: BR-05, BR-10, BR-12
-- Grain: year
-- Parameters: date_from, date_to
-- Filter: years overlapping [date_from, date_to] are returned; their values are always whole years
--
-- One row per calendar year from the first to the last year with sales (a year
-- without sales is a row with zeros). Growth is computed over the full series
-- before the selection, so the first selected year keeps its YoY value.
--   revenue_yoy_growth_pct / orders_yoy_growth_pct  100 * (this year / last year - 1); NULL without a non-zero base
--   profit_yoy_change                               profit - last year's profit
--   cumulative_revenue                              running total from the first year
WITH params AS (
    SELECT CAST(%(date_from)s AS date) AS date_from, CAST(%(date_to)s AS date) AS date_to
), bounds AS (
    SELECT MIN(order_date_key) / 10000 AS first_year, MAX(order_date_key) / 10000 AS last_year
    FROM warehouse.fact_sales
), spine AS (
    SELECT y.year::integer AS year
    FROM bounds AS b
    CROSS JOIN LATERAL generate_series(b.first_year, b.last_year) AS y(year)
), yearly AS (
    SELECT d.year,
           COUNT(*)                       AS order_lines,
           COUNT(DISTINCT f.order_id)     AS orders,
           COUNT(DISTINCT f.customer_key) AS customers,
           COUNT(DISTINCT d.month)        AS months_with_sales,
           SUM(f.quantity)                AS units,
           SUM(f.sales_amount)            AS revenue,
           SUM(f.gross_sales_amount)      AS gross_sales,
           SUM(f.discount_amount)         AS discount_amount,
           SUM(f.profit_amount)           AS profit
    FROM warehouse.fact_sales AS f
    JOIN warehouse.dim_date AS d ON d.date_key = f.order_date_key
    GROUP BY d.year
), series AS (
    SELECT s.year,
           COALESCE(y.order_lines, 0)       AS order_lines,
           COALESCE(y.orders, 0)            AS orders,
           COALESCE(y.customers, 0)         AS customers,
           COALESCE(y.months_with_sales, 0) AS months_with_sales,
           COALESCE(y.units, 0)             AS units,
           COALESCE(y.revenue, 0)           AS revenue,
           COALESCE(y.gross_sales, 0)       AS gross_sales,
           COALESCE(y.discount_amount, 0)   AS discount_amount,
           COALESCE(y.profit, 0)            AS profit
    FROM spine AS s
    LEFT JOIN yearly AS y ON y.year = s.year
), measured AS (
    SELECT s.*,
           LAG(s.revenue) OVER w                                  AS previous_year_revenue,
           LAG(s.orders) OVER w                                   AS previous_year_orders,
           LAG(s.profit) OVER w                                   AS previous_year_profit,
           SUM(s.revenue) OVER (w ROWS UNBOUNDED PRECEDING)       AS cumulative_revenue
    FROM series AS s
    WINDOW w AS (ORDER BY s.year)
)
SELECT m.year,
       m.order_lines,
       m.orders,
       m.customers,
       m.months_with_sales,
       m.units,
       m.revenue,
       m.gross_sales,
       m.discount_amount,
       m.profit,
       ROUND(100 * m.profit / NULLIF(m.revenue, 0), 2)                              AS profit_margin_pct,
       ROUND(m.revenue / NULLIF(m.orders, 0), 2)                                    AS average_order_value,
       ROUND(100 * (m.revenue / NULLIF(m.previous_year_revenue, 0) - 1), 2)         AS revenue_yoy_growth_pct,
       ROUND(100 * (m.orders::numeric / NULLIF(m.previous_year_orders, 0) - 1), 2)  AS orders_yoy_growth_pct,
       m.profit - m.previous_year_profit                                            AS profit_yoy_change,
       m.cumulative_revenue
FROM measured AS m
CROSS JOIN params AS p
WHERE (p.date_from IS NULL OR m.year >= EXTRACT(YEAR FROM p.date_from))
  AND (p.date_to IS NULL OR m.year <= EXTRACT(YEAR FROM p.date_to))
ORDER BY m.year;
