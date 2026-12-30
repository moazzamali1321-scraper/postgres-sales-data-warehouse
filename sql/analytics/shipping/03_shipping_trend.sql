-- Report: shipping/03_shipping_trend
-- Title: Shipping duration trend by quarter
-- Requirements: BR-14, BR-15
-- Grain: year_quarter, ship_mode_name
-- Parameters: date_from, date_to
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- Quarter of the ORDER date x ship mode, plus one row per quarter for all ship
-- modes (ship_mode_name = 'All'). avg_days_change is the change of the average
-- against the previous selected quarter in which the same ship mode had orders
-- (LAG over this report's rows; NULL for the first).
-- Shipping duration is measured at ORDER grain: shipping_days = the order's
-- latest ship date - its order date, in calendar days (weekends included).
-- Every order has one order date, ship date and ship mode in this warehouse, so
-- one order is one row; durations are descriptive only: no SLA is defined, so
-- nothing here measures on-time delivery or SLA compliance.
WITH params AS (
    SELECT COALESCE(to_char(CAST(%(date_from)s AS date), 'YYYYMMDD')::integer, 0)      AS from_key,
           COALESCE(to_char(CAST(%(date_to)s AS date), 'YYYYMMDD')::integer, 99991231) AS to_key
), facts AS (
    SELECT f.*
    FROM warehouse.fact_sales AS f
    CROSS JOIN params AS p
    WHERE f.order_date_key BETWEEN p.from_key AND p.to_key
), orders AS (
    SELECT f.order_id, m.ship_mode_name, od.year, od.quarter,
           MAX(sd.full_date) - MIN(od.full_date) AS shipping_days,
           SUM(f.sales_amount)                   AS order_revenue
    FROM facts AS f
    JOIN warehouse.dim_date AS od ON od.date_key = f.order_date_key
    JOIN warehouse.dim_date AS sd ON sd.date_key = f.ship_date_key
    JOIN warehouse.dim_ship_mode AS m ON m.ship_mode_key = f.ship_mode_key
    GROUP BY f.order_id, m.ship_mode_name, od.year, od.quarter
), grouped AS (
    SELECT o.year, o.quarter,
           CASE WHEN GROUPING(o.ship_mode_name) = 1 THEN 'All' ELSE o.ship_mode_name END AS ship_mode_name,
           COUNT(*)                                                                    AS orders,
           SUM(o.order_revenue)                                                        AS revenue,
           AVG(o.shipping_days)                                                        AS avg_days_exact,
           ROUND(CAST(percentile_cont(0.5) WITHIN GROUP (ORDER BY o.shipping_days) AS numeric), 2) AS median_shipping_days,
           MAX(o.shipping_days)                                                        AS max_shipping_days
    FROM orders AS o
    GROUP BY GROUPING SETS ((o.year, o.quarter, o.ship_mode_name), (o.year, o.quarter))
)
SELECT g.year::text || '-Q' || g.quarter::text                                                AS year_quarter,
       g.year,
       g.quarter,
       g.ship_mode_name,
       g.orders,
       g.revenue,
       ROUND(g.avg_days_exact, 2)                                                             AS avg_shipping_days,
       g.median_shipping_days,
       g.max_shipping_days,
       ROUND(g.avg_days_exact - LAG(g.avg_days_exact) OVER (PARTITION BY g.ship_mode_name ORDER BY g.year, g.quarter), 2)
                                                                                               AS avg_days_change
FROM grouped AS g
ORDER BY g.year, g.quarter, CASE WHEN g.ship_mode_name = 'All' THEN 1 ELSE 0 END, g.ship_mode_name;
