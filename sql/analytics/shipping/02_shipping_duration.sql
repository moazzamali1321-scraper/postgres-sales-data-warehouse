-- Report: shipping/02_shipping_duration
-- Title: Shipping duration by ship mode and region
-- Requirements: BR-14
-- Grain: level, ship_mode_name, region
-- Parameters: date_from, date_to
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- GROUPING SETS: ship mode x region, each ship mode (region = 'All') and all
-- orders (both 'All'). The orders_N_days columns count orders by duration
-- (conditional aggregation); they add up to orders.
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
    SELECT f.order_id, m.ship_mode_name, g.region,
           MAX(sd.full_date) - MIN(od.full_date) AS shipping_days
    FROM facts AS f
    JOIN warehouse.dim_date AS od ON od.date_key = f.order_date_key
    JOIN warehouse.dim_date AS sd ON sd.date_key = f.ship_date_key
    JOIN warehouse.dim_ship_mode AS m ON m.ship_mode_key = f.ship_mode_key
    JOIN warehouse.dim_location AS g ON g.location_key = f.location_key
    GROUP BY f.order_id, m.ship_mode_name, g.region
), grouped AS (
    SELECT GROUPING(o.ship_mode_name) AS g_mode, GROUPING(o.region) AS g_region,
           o.ship_mode_name, o.region,
           COUNT(*)                                                                    AS orders,
           ROUND(AVG(o.shipping_days), 2)                                              AS avg_shipping_days,
           ROUND(CAST(percentile_cont(0.5) WITHIN GROUP (ORDER BY o.shipping_days) AS numeric), 2) AS median_shipping_days,
           MIN(o.shipping_days)                                                        AS min_shipping_days,
           MAX(o.shipping_days)                                                        AS max_shipping_days,
           COUNT(*) FILTER (WHERE o.shipping_days = 0)                                 AS orders_0_days,
           COUNT(*) FILTER (WHERE o.shipping_days = 1)                                 AS orders_1_day,
           COUNT(*) FILTER (WHERE o.shipping_days = 2)                                 AS orders_2_days,
           COUNT(*) FILTER (WHERE o.shipping_days = 3)                                 AS orders_3_days,
           COUNT(*) FILTER (WHERE o.shipping_days = 4)                                 AS orders_4_days,
           COUNT(*) FILTER (WHERE o.shipping_days = 5)                                 AS orders_5_days,
           COUNT(*) FILTER (WHERE o.shipping_days = 6)                                 AS orders_6_days,
           COUNT(*) FILTER (WHERE o.shipping_days >= 7)                                AS orders_7_plus_days
    FROM orders AS o
    GROUP BY GROUPING SETS ((o.ship_mode_name, o.region), (o.ship_mode_name), ())
)
SELECT CASE WHEN g.g_mode = 1 THEN 'total' WHEN g.g_region = 1 THEN 'ship_mode' ELSE 'ship_mode_region' END AS level,
       CASE WHEN g.g_mode = 1 THEN 'All' ELSE g.ship_mode_name END   AS ship_mode_name,
       CASE WHEN g.g_region = 1 THEN 'All' ELSE g.region END         AS region,
       g.orders, g.avg_shipping_days, g.median_shipping_days, g.min_shipping_days, g.max_shipping_days,
       g.orders_0_days, g.orders_1_day, g.orders_2_days, g.orders_3_days, g.orders_4_days,
       g.orders_5_days, g.orders_6_days, g.orders_7_plus_days
FROM grouped AS g
ORDER BY g.g_mode, g.ship_mode_name, g.g_region DESC, g.region;
