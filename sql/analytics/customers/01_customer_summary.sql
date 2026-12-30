-- Report: customers/01_customer_summary
-- Title: Customer summary
-- Requirements: BR-07, BR-13
-- Grain: one row
-- Parameters: date_from, date_to
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- Customers are counted from the facts (COUNT DISTINCT customer_key), never
-- from dim_customer, which also holds the Unknown member (-1). A repeat
-- customer has at least 2 distinct orders in the period. Lifetime revenue is
-- the customer's observed revenue in the period (not a predicted CLV).
-- Medians use percentile_cont and are returned as numeric.
WITH params AS (
    SELECT COALESCE(to_char(CAST(%(date_from)s AS date), 'YYYYMMDD')::integer, 0)      AS from_key,
           COALESCE(to_char(CAST(%(date_to)s AS date), 'YYYYMMDD')::integer, 99991231) AS to_key
), facts AS (
    SELECT f.*
    FROM warehouse.fact_sales AS f
    CROSS JOIN params AS p
    WHERE f.order_date_key BETWEEN p.from_key AND p.to_key
), orders AS (
    SELECT f.customer_key, f.order_id, SUM(f.sales_amount) AS order_revenue
    FROM facts AS f
    GROUP BY f.customer_key, f.order_id
), per_customer AS (
    SELECT o.customer_key, COUNT(*) AS orders, SUM(o.order_revenue) AS lifetime_revenue
    FROM orders AS o
    GROUP BY o.customer_key
)
SELECT COUNT(*)                                                                       AS customers,
       COUNT(*) FILTER (WHERE c.orders >= 2)                                          AS repeat_customers,
       COUNT(*) FILTER (WHERE c.orders = 1)                                           AS one_time_customers,
       ROUND(100.0 * COUNT(*) FILTER (WHERE c.orders >= 2) / NULLIF(COUNT(*), 0), 2)  AS repeat_customer_rate_pct,
       COALESCE(SUM(c.orders), 0)                                                     AS orders,
       ROUND(AVG(c.orders), 2)                                                        AS avg_orders_per_customer,
       ROUND(CAST(percentile_cont(0.5) WITHIN GROUP (ORDER BY c.orders) AS numeric), 2) AS median_orders_per_customer,
       MAX(c.orders)                                                                  AS max_orders_per_customer,
       COALESCE(SUM(c.lifetime_revenue), 0)                                           AS revenue,
       ROUND(AVG(c.lifetime_revenue), 4)                                              AS avg_lifetime_revenue,
       ROUND(CAST(percentile_cont(0.5) WITHIN GROUP (ORDER BY c.lifetime_revenue) AS numeric), 4) AS median_lifetime_revenue,
       MAX(c.lifetime_revenue)                                                        AS max_lifetime_revenue
FROM per_customer AS c;
