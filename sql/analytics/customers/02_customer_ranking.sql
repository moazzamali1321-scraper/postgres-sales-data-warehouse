-- Report: customers/02_customer_ranking
-- Title: Top customers by lifetime revenue
-- Requirements: BR-07, BR-10
-- Grain: customer_key
-- Parameters: date_from, date_to, top_n
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- Customers with revenue_rank <= top_n. Ranks are RANK() on the business
-- measure only (ties share a rank, so more than top_n rows can be returned);
-- customer_key only orders tied rows for presentation. Shares are of the
-- period's total revenue of all customers; cumulative_revenue_share_pct uses
-- a RANGE frame on revenue, so tied customers get the same cumulative share.
WITH params AS (
    SELECT COALESCE(to_char(CAST(%(date_from)s AS date), 'YYYYMMDD')::integer, 0)      AS from_key,
           COALESCE(to_char(CAST(%(date_to)s AS date), 'YYYYMMDD')::integer, 99991231) AS to_key
), facts AS (
    SELECT f.*
    FROM warehouse.fact_sales AS f
    CROSS JOIN params AS p
    WHERE f.order_date_key BETWEEN p.from_key AND p.to_key
), per_customer AS (
    SELECT f.customer_key,
           COUNT(DISTINCT f.order_id) AS orders,
           SUM(f.quantity)            AS units,
           SUM(f.sales_amount)        AS lifetime_revenue,
           SUM(f.profit_amount)       AS profit,
           MIN(d.full_date)           AS first_order_date,
           MAX(d.full_date)           AS last_order_date
    FROM facts AS f
    JOIN warehouse.dim_date AS d ON d.date_key = f.order_date_key
    GROUP BY f.customer_key
), ranked AS (
    SELECT c.*,
           RANK() OVER (ORDER BY c.lifetime_revenue DESC)             AS revenue_rank,
           RANK() OVER (ORDER BY c.profit DESC)                       AS profit_rank,
           RANK() OVER (ORDER BY c.orders DESC)                       AS orders_rank,
           SUM(c.lifetime_revenue) OVER ()                            AS total_revenue,
           SUM(c.lifetime_revenue) OVER (ORDER BY c.lifetime_revenue DESC) AS cumulative_revenue
    FROM per_customer AS c
)
SELECT r.revenue_rank,
       r.customer_key,
       cu.customer_id,
       cu.customer_name,
       cu.segment,
       r.orders,
       r.units,
       r.lifetime_revenue,
       r.profit,
       ROUND(100 * r.profit / NULLIF(r.lifetime_revenue, 0), 2)              AS profit_margin_pct,
       ROUND(r.lifetime_revenue / NULLIF(r.orders, 0), 2)                    AS average_order_value,
       ROUND(100 * r.lifetime_revenue / NULLIF(r.total_revenue, 0), 2)       AS revenue_share_pct,
       ROUND(100 * r.cumulative_revenue / NULLIF(r.total_revenue, 0), 2)     AS cumulative_revenue_share_pct,
       r.profit_rank,
       r.orders_rank,
       r.first_order_date,
       r.last_order_date
FROM ranked AS r
JOIN warehouse.dim_customer AS cu ON cu.customer_key = r.customer_key
WHERE r.revenue_rank <= CAST(%(top_n)s AS integer)
ORDER BY r.revenue_rank, r.customer_key;
