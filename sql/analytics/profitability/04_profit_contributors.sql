-- Report: profitability/04_profit_contributors
-- Title: Highest and lowest profit contributors
-- Requirements: BR-06, BR-07, BR-09, BR-12
-- Grain: dimension, ranking_side, member_key
-- Parameters: date_from, date_to, top_n
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- Top and bottom top_n members by profit for four dimensions: product
-- (member_key = product_key), sub_category, state and customer (customer_key).
-- RANK() keeps genuine ties, so a side can return more than top_n rows.
-- profit_share_pct = member profit / total profit of the dimension: because many
-- members lose money, positive shares can add up to more than 100.
WITH params AS (
    SELECT COALESCE(to_char(CAST(%(date_from)s AS date), 'YYYYMMDD')::integer, 0)      AS from_key,
           COALESCE(to_char(CAST(%(date_to)s AS date), 'YYYYMMDD')::integer, 99991231) AS to_key
), facts AS (
    SELECT f.*
    FROM warehouse.fact_sales AS f
    CROSS JOIN params AS p
    WHERE f.order_date_key BETWEEN p.from_key AND p.to_key
), members AS (
    SELECT 'product' AS dimension, f.product_key::text AS member_key,
           p.product_id || ' | ' || p.product_name AS member_label, f.sales_amount, f.profit_amount
    FROM facts AS f JOIN warehouse.dim_product AS p ON p.product_key = f.product_key
    UNION ALL
    SELECT 'sub_category', p.sub_category, p.category || ' / ' || p.sub_category, f.sales_amount, f.profit_amount
    FROM facts AS f JOIN warehouse.dim_product AS p ON p.product_key = f.product_key
    UNION ALL
    SELECT 'state', g.state, g.region || ' / ' || g.state, f.sales_amount, f.profit_amount
    FROM facts AS f JOIN warehouse.dim_location AS g ON g.location_key = f.location_key
    UNION ALL
    SELECT 'customer', f.customer_key::text, c.customer_id || ' | ' || c.customer_name, f.sales_amount, f.profit_amount
    FROM facts AS f JOIN warehouse.dim_customer AS c ON c.customer_key = f.customer_key
), grouped AS (
    SELECT m.dimension, m.member_key, m.member_label,
           SUM(m.sales_amount)  AS revenue,
           SUM(m.profit_amount) AS profit
    FROM members AS m
    GROUP BY m.dimension, m.member_key, m.member_label
), ranked AS (
    SELECT g.*,
           RANK() OVER (PARTITION BY g.dimension ORDER BY g.profit DESC) AS rank_desc,
           RANK() OVER (PARTITION BY g.dimension ORDER BY g.profit ASC)  AS rank_asc,
           SUM(g.profit) OVER (PARTITION BY g.dimension)                 AS dimension_profit
    FROM grouped AS g
), sides AS (
    SELECT r.*, 'top' AS ranking_side, r.rank_desc AS profit_rank
    FROM ranked AS r CROSS JOIN (SELECT CAST(%(top_n)s AS integer) AS top_n) AS t
    WHERE r.rank_desc <= t.top_n
    UNION ALL
    SELECT r.*, 'bottom', r.rank_asc
    FROM ranked AS r CROSS JOIN (SELECT CAST(%(top_n)s AS integer) AS top_n) AS t
    WHERE r.rank_asc <= t.top_n
)
SELECT s.dimension,
       s.ranking_side,
       s.profit_rank,
       s.member_key,
       s.member_label,
       s.revenue,
       s.profit,
       ROUND(100 * s.profit / NULLIF(s.revenue, 0), 2)          AS profit_margin_pct,
       ROUND(100 * s.profit / NULLIF(s.dimension_profit, 0), 2) AS profit_share_pct
FROM sides AS s
ORDER BY s.dimension, s.ranking_side DESC, s.profit_rank, s.member_label;
