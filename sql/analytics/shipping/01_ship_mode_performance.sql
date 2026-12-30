-- Report: shipping/01_ship_mode_performance
-- Title: Ship-mode performance
-- Requirements: BR-14, BR-15
-- Grain: ship_mode_name
-- Parameters: date_from, date_to
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- One row per ship mode: line-level sales measures plus order-level shipping
-- duration.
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
), lines AS (
    SELECT f.ship_mode_key,
           COUNT(*)                   AS order_lines,
           COUNT(DISTINCT f.order_id) AS orders,
           SUM(f.quantity)            AS units,
           SUM(f.sales_amount)        AS revenue,
           SUM(f.profit_amount)       AS profit
    FROM facts AS f
    GROUP BY f.ship_mode_key
), orders AS (
    SELECT f.order_id, f.ship_mode_key, MAX(sd.full_date) - MIN(od.full_date) AS shipping_days
    FROM facts AS f
    JOIN warehouse.dim_date AS od ON od.date_key = f.order_date_key
    JOIN warehouse.dim_date AS sd ON sd.date_key = f.ship_date_key
    GROUP BY f.order_id, f.ship_mode_key
), durations AS (
    SELECT o.ship_mode_key,
           ROUND(AVG(o.shipping_days), 2) AS avg_shipping_days,
           MIN(o.shipping_days)           AS min_shipping_days,
           MAX(o.shipping_days)           AS max_shipping_days
    FROM orders AS o
    GROUP BY o.ship_mode_key
)
SELECT m.ship_mode_name,
       l.orders,
       l.order_lines,
       l.units,
       l.revenue,
       l.profit,
       ROUND(100 * l.profit / NULLIF(l.revenue, 0), 2)                     AS profit_margin_pct,
       ROUND(l.revenue / NULLIF(l.orders, 0), 2)                           AS average_order_value,
       ROUND(100.0 * l.orders / NULLIF(SUM(l.orders) OVER (), 0), 2)       AS orders_share_pct,
       ROUND(100 * l.revenue / NULLIF(SUM(l.revenue) OVER (), 0), 2)       AS revenue_share_pct,
       ROUND(100 * l.profit / NULLIF(SUM(l.profit) OVER (), 0), 2)         AS profit_share_pct,
       d.avg_shipping_days,
       d.min_shipping_days,
       d.max_shipping_days
FROM lines AS l
JOIN durations AS d ON d.ship_mode_key = l.ship_mode_key
JOIN warehouse.dim_ship_mode AS m ON m.ship_mode_key = l.ship_mode_key
ORDER BY d.avg_shipping_days, m.ship_mode_name;
