-- Report: regional/02_state_city_performance
-- Title: State and city performance
-- Requirements: BR-09, BR-12
-- Grain: level, state, city
-- Parameters: date_from, date_to, top_n
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- level 'state': every state, ranked among all states (rank_scope 'all states');
-- in_top_n_revenue and in_bottom_n_profit flag the top_n states by revenue and
-- the bottom top_n by profit. level 'city': the top_n cities of each state by
-- revenue, ranked within their state (rank_scope 'within state'). Cities are
-- grouped by (state, city) because city names repeat across states; a city
-- with several postal codes is one row. Ranks are RANK() (ties share a rank).
WITH params AS (
    SELECT COALESCE(to_char(CAST(%(date_from)s AS date), 'YYYYMMDD')::integer, 0)      AS from_key,
           COALESCE(to_char(CAST(%(date_to)s AS date), 'YYYYMMDD')::integer, 99991231) AS to_key
), facts AS (
    SELECT f.*
    FROM warehouse.fact_sales AS f
    CROSS JOIN params AS p
    WHERE f.order_date_key BETWEEN p.from_key AND p.to_key
), located AS (
    SELECT f.order_id, f.customer_key, f.sales_amount, f.profit_amount, g.region, g.state, g.city
    FROM facts AS f
    JOIN warehouse.dim_location AS g ON g.location_key = f.location_key
), states AS (
    SELECT l.region, l.state,
           COUNT(DISTINCT l.order_id)     AS orders,
           COUNT(DISTINCT l.customer_key) AS customers,
           SUM(l.sales_amount)            AS revenue,
           SUM(l.profit_amount)           AS profit
    FROM located AS l
    GROUP BY l.region, l.state
), cities AS (
    SELECT l.region, l.state, l.city,
           COUNT(DISTINCT l.order_id)     AS orders,
           COUNT(DISTINCT l.customer_key) AS customers,
           SUM(l.sales_amount)            AS revenue,
           SUM(l.profit_amount)           AS profit
    FROM located AS l
    GROUP BY l.region, l.state, l.city
), total AS (
    SELECT SUM(s.revenue) AS revenue FROM states AS s
), ranked AS (
    SELECT 'state' AS level, 'all states' AS rank_scope, s.region, s.state, 'All' AS city,
           s.orders, s.customers, s.revenue, s.profit,
           RANK() OVER (ORDER BY s.revenue DESC) AS revenue_rank,
           RANK() OVER (ORDER BY s.profit DESC)  AS profit_rank,
           RANK() OVER (ORDER BY s.profit ASC)   AS profit_rank_ascending
    FROM states AS s
    UNION ALL
    SELECT 'city', 'within state', c.region, c.state, c.city,
           c.orders, c.customers, c.revenue, c.profit,
           RANK() OVER (PARTITION BY c.state ORDER BY c.revenue DESC),
           RANK() OVER (PARTITION BY c.state ORDER BY c.profit DESC),
           RANK() OVER (PARTITION BY c.state ORDER BY c.profit ASC)
    FROM cities AS c
)
SELECT r.level,
       r.rank_scope,
       r.region,
       r.state,
       r.city,
       r.revenue_rank,
       r.profit_rank,
       r.profit_rank_ascending,
       r.orders,
       r.customers,
       r.revenue,
       r.profit,
       ROUND(100 * r.profit / NULLIF(r.revenue, 0), 2)    AS profit_margin_pct,
       ROUND(r.revenue / NULLIF(r.orders, 0), 2)          AS average_order_value,
       ROUND(100 * r.revenue / NULLIF(t.revenue, 0), 2)   AS revenue_share_pct,
       CASE WHEN r.level = 'state' THEN r.revenue_rank <= CAST(%(top_n)s AS integer) END          AS in_top_n_revenue,
       CASE WHEN r.level = 'state' THEN r.profit_rank_ascending <= CAST(%(top_n)s AS integer) END AS in_bottom_n_profit
FROM ranked AS r
CROSS JOIN total AS t
WHERE r.level = 'state' OR r.revenue_rank <= CAST(%(top_n)s AS integer)
ORDER BY CASE r.level WHEN 'state' THEN 0 ELSE 1 END,
         CASE WHEN r.level = 'state' THEN r.revenue_rank END,
         r.state, r.revenue_rank, r.city;
