-- Report: customers/05_rfm_segmentation
-- Title: RFM segmentation
-- Requirements: BR-07, BR-13
-- Grain: customer_key
-- Parameters: date_from, date_to
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- reference_date = the day after the last order in the period (2017-12-31 for
-- the full baseline file; never today's date). recency_days = reference_date -
-- the customer's last order date (>= 1). frequency = distinct orders.
-- monetary = revenue (net sales).
-- Scores 1-5: score = LEAST(5, 1 + FLOOR(5 * PERCENT_RANK())), with the
-- direction chosen so that 5 is best:
--   r_score  PERCENT_RANK() OVER (ORDER BY recency_days DESC)  fewer days     -> higher score
--   f_score  PERCENT_RANK() OVER (ORDER BY frequency ASC)      more orders    -> higher score
--   m_score  PERCENT_RANK() OVER (ORDER BY monetary ASC)       more revenue   -> higher score
-- PERCENT_RANK gives equal values the same rank, so equal metrics always get
-- equal scores (buckets can therefore be uneven; a single customer scores 1).
-- rfm_segment rules, first match wins:
--   Champions           r >= 4 and f >= 4 and m >= 4
--   Loyal               r >= 3 and f >= 4
--   New or Recent       r >= 4 and f <= 2
--   At Risk             r <= 2 and f >= 3
--   Hibernating         r <= 2 and f <= 2
--   Potential Loyalist  r >= 3
--   Needs Attention     everything else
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
), reference AS (
    SELECT MAX(o.order_date) + 1 AS reference_date FROM orders AS o
), per_customer AS (
    SELECT o.customer_key,
           MIN(o.order_date)                     AS first_order_date,
           MAX(o.order_date)                     AS last_order_date,
           r.reference_date,
           r.reference_date - MAX(o.order_date)  AS recency_days,
           COUNT(*)                              AS frequency,
           SUM(o.order_revenue)                  AS monetary
    FROM orders AS o
    CROSS JOIN reference AS r
    GROUP BY o.customer_key, r.reference_date
), scored AS (
    SELECT c.*,
           LEAST(5, 1 + FLOOR(5 * PERCENT_RANK() OVER (ORDER BY c.recency_days DESC)))::integer AS r_score,
           LEAST(5, 1 + FLOOR(5 * PERCENT_RANK() OVER (ORDER BY c.frequency ASC)))::integer     AS f_score,
           LEAST(5, 1 + FLOOR(5 * PERCENT_RANK() OVER (ORDER BY c.monetary ASC)))::integer      AS m_score
    FROM per_customer AS c
)
SELECT s.customer_key,
       cu.customer_id,
       cu.customer_name,
       cu.segment,
       s.first_order_date,
       s.last_order_date,
       s.reference_date,
       s.recency_days,
       s.frequency,
       s.monetary,
       s.r_score,
       s.f_score,
       s.m_score,
       s.r_score::text || s.f_score::text || s.m_score::text AS rfm_cell,
       CASE WHEN s.r_score >= 4 AND s.f_score >= 4 AND s.m_score >= 4 THEN 'Champions'
            WHEN s.r_score >= 3 AND s.f_score >= 4 THEN 'Loyal'
            WHEN s.r_score >= 4 AND s.f_score <= 2 THEN 'New or Recent'
            WHEN s.r_score <= 2 AND s.f_score >= 3 THEN 'At Risk'
            WHEN s.r_score <= 2 AND s.f_score <= 2 THEN 'Hibernating'
            WHEN s.r_score >= 3 THEN 'Potential Loyalist'
            ELSE 'Needs Attention' END                         AS rfm_segment
FROM scored AS s
JOIN warehouse.dim_customer AS cu ON cu.customer_key = s.customer_key
ORDER BY s.monetary DESC, s.customer_key;
