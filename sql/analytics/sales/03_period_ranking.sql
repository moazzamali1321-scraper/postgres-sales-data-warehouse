-- Report: sales/03_period_ranking
-- Title: Top and bottom performing periods
-- Requirements: BR-04, BR-05
-- Grain: period_type, ranking_side, period_label
-- Parameters: date_from, date_to, top_n
-- Filter: months and quarters overlapping [date_from, date_to]; their values are always whole periods
--
-- Months and quarters between the first and the last month with sales (zero-sales
-- periods included, so they can rank at the bottom), ranked by revenue within the
-- selected periods. RANK() keeps genuine ties: with ties a side can return more
-- than top_n rows, and tied periods share a rank. A period can appear on both
-- sides when there are few periods. revenue_share_pct is the share of the
-- selected periods' revenue of the same period type.
WITH params AS (
    SELECT CAST(%(date_from)s AS date) AS date_from,
           CAST(%(date_to)s AS date)   AS date_to,
           CAST(%(top_n)s AS integer)  AS top_n
), bounds AS (
    SELECT MIN(order_date_key) AS first_key, MAX(order_date_key) AS last_key FROM warehouse.fact_sales
), active_days AS (
    SELECT c.year, c.quarter, c.month
    FROM warehouse.dim_date AS c
    CROSS JOIN bounds AS b
    WHERE c.date_key BETWEEN b.first_key AND b.last_key
), periods AS (
    SELECT 'month' AS period_type, d.year_month::text AS period_label,
           MIN(d.full_date) AS period_start, MAX(d.full_date) AS period_end
    FROM warehouse.dim_date AS d
    WHERE (d.year, d.month) IN (SELECT a.year, a.month FROM active_days AS a)
    GROUP BY d.year_month
    UNION ALL
    SELECT 'quarter', d.year::text || '-Q' || d.quarter::text,
           MIN(d.full_date), MAX(d.full_date)
    FROM warehouse.dim_date AS d
    WHERE (d.year, d.quarter) IN (SELECT a.year, a.quarter FROM active_days AS a)
    GROUP BY d.year, d.quarter
), selected AS (
    SELECT pe.*
    FROM periods AS pe
    CROSS JOIN params AS p
    WHERE (p.date_from IS NULL OR pe.period_end >= p.date_from)
      AND (p.date_to IS NULL OR pe.period_start <= p.date_to)
), daily AS (
    SELECT d.full_date,
           COUNT(DISTINCT f.order_id) AS orders,
           SUM(f.sales_amount)        AS revenue,
           SUM(f.profit_amount)       AS profit
    FROM warehouse.fact_sales AS f
    JOIN warehouse.dim_date AS d ON d.date_key = f.order_date_key
    GROUP BY d.full_date
), valued AS (
    SELECT s.period_type, s.period_label, s.period_start, s.period_end,
           COALESCE(SUM(dy.orders), 0)  AS orders,
           COALESCE(SUM(dy.revenue), 0) AS revenue,
           COALESCE(SUM(dy.profit), 0)  AS profit
    FROM selected AS s
    LEFT JOIN daily AS dy ON dy.full_date BETWEEN s.period_start AND s.period_end
    GROUP BY s.period_type, s.period_label, s.period_start, s.period_end
), ranked AS (
    SELECT v.*,
           RANK() OVER (PARTITION BY v.period_type ORDER BY v.revenue DESC) AS rank_desc,
           RANK() OVER (PARTITION BY v.period_type ORDER BY v.revenue ASC)  AS rank_asc,
           SUM(v.revenue) OVER (PARTITION BY v.period_type)                 AS type_revenue
    FROM valued AS v
), sides AS (
    SELECT r.*, 'top' AS ranking_side, r.rank_desc AS revenue_rank
    FROM ranked AS r CROSS JOIN params AS p
    WHERE r.rank_desc <= p.top_n
    UNION ALL
    SELECT r.*, 'bottom', r.rank_asc
    FROM ranked AS r CROSS JOIN params AS p
    WHERE r.rank_asc <= p.top_n
)
SELECT s.period_type,
       s.ranking_side,
       s.revenue_rank,
       s.period_label,
       s.period_start,
       s.period_end,
       s.orders,
       s.revenue,
       s.profit,
       ROUND(100 * s.profit / NULLIF(s.revenue, 0), 2)       AS profit_margin_pct,
       ROUND(100 * s.revenue / NULLIF(s.type_revenue, 0), 2) AS revenue_share_pct
FROM sides AS s
ORDER BY s.period_type, s.ranking_side DESC, s.revenue_rank, s.period_start;
