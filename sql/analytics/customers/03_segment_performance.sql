-- Report: customers/03_segment_performance
-- Title: Customer segment performance
-- Requirements: BR-10, BR-13
-- Grain: segment
-- Parameters: date_from, date_to
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- One row per customer segment (Type 1: the customer's current segment).
-- Every order belongs to exactly one customer, so the orders of the segments
-- add up to the total and orders_share_pct adds up to 100.
WITH params AS (
    SELECT COALESCE(to_char(CAST(%(date_from)s AS date), 'YYYYMMDD')::integer, 0)      AS from_key,
           COALESCE(to_char(CAST(%(date_to)s AS date), 'YYYYMMDD')::integer, 99991231) AS to_key
), facts AS (
    SELECT f.*
    FROM warehouse.fact_sales AS f
    CROSS JOIN params AS p
    WHERE f.order_date_key BETWEEN p.from_key AND p.to_key
), per_segment AS (
    SELECT c.segment,
           COUNT(DISTINCT f.customer_key) AS customers,
           COUNT(DISTINCT f.order_id)     AS orders,
           COUNT(*)                       AS order_lines,
           SUM(f.quantity)                AS units,
           SUM(f.sales_amount)            AS revenue,
           SUM(f.profit_amount)           AS profit
    FROM facts AS f
    JOIN warehouse.dim_customer AS c ON c.customer_key = f.customer_key
    GROUP BY c.segment
)
SELECT s.segment,
       s.customers,
       s.orders,
       s.order_lines,
       s.units,
       s.revenue,
       s.profit,
       ROUND(100 * s.profit / NULLIF(s.revenue, 0), 2)                             AS profit_margin_pct,
       ROUND(s.revenue / NULLIF(s.orders, 0), 2)                                   AS average_order_value,
       ROUND(s.revenue / NULLIF(s.customers, 0), 4)                                AS revenue_per_customer,
       ROUND(100 * s.revenue / NULLIF(SUM(s.revenue) OVER (), 0), 2)               AS revenue_share_pct,
       ROUND(100.0 * s.orders / NULLIF(SUM(s.orders) OVER (), 0), 2)               AS orders_share_pct,
       ROUND(100 * s.profit / NULLIF(SUM(s.profit) OVER (), 0), 2)                 AS profit_share_pct
FROM per_segment AS s
ORDER BY s.revenue DESC, s.segment;
