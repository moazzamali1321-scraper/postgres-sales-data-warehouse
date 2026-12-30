-- Report: products/02_category_performance
-- Title: Category and sub-category performance
-- Requirements: BR-03, BR-08, BR-11, BR-12
-- Grain: level, category, sub_category
-- Parameters: date_from, date_to
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- GROUPING SETS: one row per sub-category, one per category (sub_category =
-- 'All') and a total (category = 'All'). ORDERS ARE NOT ADDITIVE here: one order
-- can contain several categories, so the orders of the categories add up to
-- more than the total orders; no order share or AOV is shown for that reason.
-- revenue_share_pct is of the period total; revenue_share_in_category_pct is a
-- sub-category's share of its category.
WITH params AS (
    SELECT COALESCE(to_char(CAST(%(date_from)s AS date), 'YYYYMMDD')::integer, 0)      AS from_key,
           COALESCE(to_char(CAST(%(date_to)s AS date), 'YYYYMMDD')::integer, 99991231) AS to_key
), facts AS (
    SELECT f.*
    FROM warehouse.fact_sales AS f
    CROSS JOIN params AS p
    WHERE f.order_date_key BETWEEN p.from_key AND p.to_key
), grouped AS (
    SELECT GROUPING(p.category)                AS g_category,
           GROUPING(p.sub_category)            AS g_sub_category,
           p.category, p.sub_category,
           COUNT(*)                            AS order_lines,
           COUNT(DISTINCT f.order_id)          AS orders,
           COUNT(DISTINCT f.product_key)       AS products_sold,
           SUM(f.quantity)                     AS units,
           SUM(f.sales_amount)                 AS revenue,
           SUM(f.gross_sales_amount)           AS gross_sales,
           SUM(f.discount_amount)              AS discount_amount,
           SUM(f.profit_amount)                AS profit,
           COUNT(*) FILTER (WHERE f.profit_amount < 0) AS loss_making_lines
    FROM facts AS f
    JOIN warehouse.dim_product AS p ON p.product_key = f.product_key
    GROUP BY GROUPING SETS ((p.category, p.sub_category), (p.category), ())
)
SELECT CASE WHEN g.g_category = 1 THEN 'total' WHEN g.g_sub_category = 1 THEN 'category' ELSE 'sub_category' END AS level,
       CASE WHEN g.g_category = 1 THEN 'All' ELSE g.category END                         AS category,
       CASE WHEN g.g_sub_category = 1 THEN 'All' ELSE g.sub_category END                 AS sub_category,
       g.order_lines,
       g.orders,
       g.products_sold,
       g.units,
       g.revenue,
       g.gross_sales,
       g.discount_amount,
       ROUND(100 * g.discount_amount / NULLIF(g.gross_sales, 0), 2)                      AS weighted_discount_rate_pct,
       g.profit,
       ROUND(100 * g.profit / NULLIF(g.revenue, 0), 2)                                   AS profit_margin_pct,
       g.loss_making_lines,
       ROUND(100 * g.revenue / NULLIF(t.revenue, 0), 2)                                  AS revenue_share_pct,
       ROUND(100 * g.profit / NULLIF(t.profit, 0), 2)                                    AS profit_share_pct,
       ROUND(100 * g.revenue / NULLIF(c.revenue, 0), 2)                                  AS revenue_share_in_category_pct
FROM grouped AS g
CROSS JOIN (SELECT revenue, profit FROM grouped WHERE g_category = 1) AS t
LEFT JOIN grouped AS c ON g.g_sub_category = 0 AND c.g_category = 0 AND c.g_sub_category = 1
                      AND c.category = g.category
ORDER BY g.g_category, g.category, g.g_sub_category DESC, g.sub_category;
