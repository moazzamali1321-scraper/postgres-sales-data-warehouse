-- Report: products/01_product_ranking
-- Title: Product ranking by revenue and units
-- Requirements: BR-03, BR-06
-- Grain: ranking_list, product_key
-- Parameters: date_from, date_to, top_n
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- Three lists: top_revenue (revenue_rank <= top_n), top_units (units_rank <=
-- top_n) and bottom_revenue (lowest revenue first). Product identity is
-- product_key = (product_id, product_name), never product_id alone (DQ-04).
-- RANK() keeps genuine ties (a list can exceed top_n rows); product_key only
-- orders tied rows. sub_category_revenue_rank is DENSE_RANK() within the
-- sub-category. Shares are of the period's total revenue; the cumulative share
-- uses a RANGE frame on revenue, so tied products share it.
WITH params AS (
    SELECT COALESCE(to_char(CAST(%(date_from)s AS date), 'YYYYMMDD')::integer, 0)      AS from_key,
           COALESCE(to_char(CAST(%(date_to)s AS date), 'YYYYMMDD')::integer, 99991231) AS to_key
), facts AS (
    SELECT f.*
    FROM warehouse.fact_sales AS f
    CROSS JOIN params AS p
    WHERE f.order_date_key BETWEEN p.from_key AND p.to_key
), per_product AS (
    SELECT f.product_key,
           COUNT(*)                   AS order_lines,
           COUNT(DISTINCT f.order_id) AS orders,
           SUM(f.quantity)            AS units,
           SUM(f.sales_amount)        AS revenue,
           SUM(f.profit_amount)       AS profit
    FROM facts AS f
    GROUP BY f.product_key
), ranked AS (
    SELECT x.*, p.product_id, p.product_name, p.category, p.sub_category,
           RANK() OVER (ORDER BY x.revenue DESC)                                    AS revenue_rank,
           RANK() OVER (ORDER BY x.units DESC)                                      AS units_rank,
           RANK() OVER (ORDER BY x.revenue ASC)                                     AS revenue_rank_ascending,
           DENSE_RANK() OVER (PARTITION BY p.sub_category ORDER BY x.revenue DESC)  AS sub_category_revenue_rank,
           SUM(x.revenue) OVER ()                                                   AS total_revenue,
           SUM(x.revenue) OVER (ORDER BY x.revenue DESC)                            AS cumulative_revenue
    FROM per_product AS x
    JOIN warehouse.dim_product AS p ON p.product_key = x.product_key
), lists AS (
    SELECT 1 AS list_order, 'top_revenue' AS ranking_list, r.revenue_rank AS list_rank, r.*
    FROM ranked AS r WHERE r.revenue_rank <= CAST(%(top_n)s AS integer)
    UNION ALL
    SELECT 2, 'top_units', r.units_rank, r.*
    FROM ranked AS r WHERE r.units_rank <= CAST(%(top_n)s AS integer)
    UNION ALL
    SELECT 3, 'bottom_revenue', r.revenue_rank_ascending, r.*
    FROM ranked AS r WHERE r.revenue_rank_ascending <= CAST(%(top_n)s AS integer)
)
SELECT l.ranking_list,
       l.list_rank,
       l.product_key,
       l.product_id,
       l.product_name,
       l.category,
       l.sub_category,
       l.order_lines,
       l.orders,
       l.units,
       l.revenue,
       l.profit,
       ROUND(100 * l.profit / NULLIF(l.revenue, 0), 2)                    AS profit_margin_pct,
       ROUND(100 * l.revenue / NULLIF(l.total_revenue, 0), 2)             AS revenue_share_pct,
       ROUND(100 * l.cumulative_revenue / NULLIF(l.total_revenue, 0), 2)  AS cumulative_revenue_share_pct,
       l.revenue_rank,
       l.units_rank,
       l.sub_category_revenue_rank
FROM lists AS l
ORDER BY l.list_order, l.list_rank, l.product_key;
