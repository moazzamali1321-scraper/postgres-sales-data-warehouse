-- Report: regional/01_region_performance
-- Title: Region performance
-- Requirements: BR-09, BR-10, BR-12
-- Grain: region
-- Parameters: date_from, date_to
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- One row per sales region of the ship-to location (there are no stores).
-- Every order has one ship-to location, so the orders of the regions add up to
-- the total. Customers are NOT additive: one customer can ship to several
-- regions. Ranks are RANK() (ties share a rank).
WITH params AS (
    SELECT COALESCE(to_char(CAST(%(date_from)s AS date), 'YYYYMMDD')::integer, 0)      AS from_key,
           COALESCE(to_char(CAST(%(date_to)s AS date), 'YYYYMMDD')::integer, 99991231) AS to_key
), facts AS (
    SELECT f.*
    FROM warehouse.fact_sales AS f
    CROSS JOIN params AS p
    WHERE f.order_date_key BETWEEN p.from_key AND p.to_key
), per_region AS (
    SELECT g.region,
           COUNT(DISTINCT f.customer_key) AS customers,
           COUNT(DISTINCT f.order_id)     AS orders,
           COUNT(*)                       AS order_lines,
           SUM(f.quantity)                AS units,
           SUM(f.sales_amount)            AS revenue,
           SUM(f.profit_amount)           AS profit
    FROM facts AS f
    JOIN warehouse.dim_location AS g ON g.location_key = f.location_key
    GROUP BY g.region
)
SELECT RANK() OVER (ORDER BY r.revenue DESC)                                    AS revenue_rank,
       r.region,
       r.customers,
       r.orders,
       r.order_lines,
       r.units,
       r.revenue,
       r.profit,
       ROUND(100 * r.profit / NULLIF(r.revenue, 0), 2)                          AS profit_margin_pct,
       ROUND(r.revenue / NULLIF(r.orders, 0), 2)                                AS average_order_value,
       ROUND(100 * r.revenue / NULLIF(SUM(r.revenue) OVER (), 0), 2)            AS revenue_share_pct,
       ROUND(100 * r.profit / NULLIF(SUM(r.profit) OVER (), 0), 2)              AS profit_share_pct,
       ROUND(100.0 * r.orders / NULLIF(SUM(r.orders) OVER (), 0), 2)            AS orders_share_pct,
       RANK() OVER (ORDER BY r.profit DESC)                                     AS profit_rank,
       RANK() OVER (ORDER BY 100 * r.profit / NULLIF(r.revenue, 0) DESC NULLS LAST) AS margin_rank
FROM per_region AS r
ORDER BY revenue_rank, r.region;
