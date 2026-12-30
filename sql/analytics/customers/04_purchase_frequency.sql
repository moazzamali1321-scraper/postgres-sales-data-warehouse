-- Report: customers/04_purchase_frequency
-- Title: Customer purchase frequency
-- Requirements: BR-07
-- Grain: orders_per_customer
-- Parameters: date_from, date_to
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- Distribution of customers by their number of distinct orders. Days between
-- orders: LAG over each customer's orders by order date (order_id breaks
-- same-day ties; the gap is then 0 either way). avg_days_between_orders is the
-- mean over all gaps of the bucket's customers (NULL for one-time customers).
WITH params AS (
    SELECT COALESCE(to_char(CAST(%(date_from)s AS date), 'YYYYMMDD')::integer, 0)      AS from_key,
           COALESCE(to_char(CAST(%(date_to)s AS date), 'YYYYMMDD')::integer, 99991231) AS to_key
), facts AS (
    SELECT f.*
    FROM warehouse.fact_sales AS f
    CROSS JOIN params AS p
    WHERE f.order_date_key BETWEEN p.from_key AND p.to_key
), orders AS (
    SELECT f.customer_key, f.order_id, MIN(d.full_date) AS order_date, SUM(f.sales_amount) AS order_revenue
    FROM facts AS f
    JOIN warehouse.dim_date AS d ON d.date_key = f.order_date_key
    GROUP BY f.customer_key, f.order_id
), gaps AS (
    SELECT o.customer_key,
           o.order_revenue,
           o.order_date - LAG(o.order_date) OVER (PARTITION BY o.customer_key ORDER BY o.order_date, o.order_id) AS gap_days
    FROM orders AS o
), per_customer AS (
    SELECT g.customer_key,
           COUNT(*)            AS orders,
           SUM(g.order_revenue) AS revenue,
           SUM(g.gap_days)     AS gap_days_total,
           COUNT(g.gap_days)   AS gap_count
    FROM gaps AS g
    GROUP BY g.customer_key
), buckets AS (
    SELECT c.orders AS orders_per_customer,
           COUNT(*)              AS customers,
           SUM(c.revenue)        AS revenue,
           SUM(c.gap_days_total) AS gap_days_total,
           SUM(c.gap_count)      AS gap_count
    FROM per_customer AS c
    GROUP BY c.orders
)
SELECT b.orders_per_customer,
       b.customers,
       ROUND(100.0 * b.customers / NULLIF(SUM(b.customers) OVER (), 0), 2)                              AS customer_share_pct,
       ROUND(100.0 * SUM(b.customers) OVER (ORDER BY b.orders_per_customer)
             / NULLIF(SUM(b.customers) OVER (), 0), 2)                                                   AS cumulative_customer_share_pct,
       b.revenue,
       ROUND(100 * b.revenue / NULLIF(SUM(b.revenue) OVER (), 0), 2)                                   AS revenue_share_pct,
       ROUND(b.revenue / NULLIF(b.customers, 0), 4)                                                    AS avg_revenue_per_customer,
       ROUND(b.gap_days_total::numeric / NULLIF(b.gap_count, 0), 2)                                    AS avg_days_between_orders
FROM buckets AS b
ORDER BY b.orders_per_customer;
