-- Report: customers/06_cohort_retention
-- Title: Yearly customer cohort retention
-- Requirements: BR-07, BR-13
-- Grain: cohort_year, activity_year
-- Parameters: date_from, date_to
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- Cohort = calendar year of the customer's first order in the period (customers
-- who bought before the period are not visible: left-censoring). One row per
-- cohort and every activity year from the cohort year to the last year with
-- orders, zero-activity years included. retention_pct = active customers /
-- ORIGINAL cohort size (100 in the cohort year itself); cohort_revenue is the
-- cohort's revenue in the activity year.
WITH params AS (
    SELECT COALESCE(to_char(CAST(%(date_from)s AS date), 'YYYYMMDD')::integer, 0)      AS from_key,
           COALESCE(to_char(CAST(%(date_to)s AS date), 'YYYYMMDD')::integer, 99991231) AS to_key
), facts AS (
    SELECT f.*
    FROM warehouse.fact_sales AS f
    CROSS JOIN params AS p
    WHERE f.order_date_key BETWEEN p.from_key AND p.to_key
), yearly AS (
    SELECT f.customer_key, d.year::integer AS order_year, SUM(f.sales_amount) AS revenue
    FROM facts AS f
    JOIN warehouse.dim_date AS d ON d.date_key = f.order_date_key
    GROUP BY f.customer_key, d.year
), first_year AS (
    SELECT y.customer_key, MIN(y.order_year) AS cohort_year FROM yearly AS y GROUP BY y.customer_key
), cohorts AS (
    SELECT fy.cohort_year, COUNT(*) AS cohort_size FROM first_year AS fy GROUP BY fy.cohort_year
), activity AS (
    SELECT fy.cohort_year, y.order_year AS activity_year,
           COUNT(*)       AS active_customers,
           SUM(y.revenue) AS cohort_revenue
    FROM yearly AS y
    JOIN first_year AS fy ON fy.customer_key = y.customer_key
    GROUP BY fy.cohort_year, y.order_year
)
SELECT c.cohort_year,
       a_year.activity_year,
       a_year.activity_year - c.cohort_year                                            AS years_since_first_order,
       c.cohort_size,
       COALESCE(a.active_customers, 0)                                                 AS active_customers,
       ROUND(100.0 * COALESCE(a.active_customers, 0) / NULLIF(c.cohort_size, 0), 2)    AS retention_pct,
       COALESCE(a.cohort_revenue, 0)                                                   AS cohort_revenue
FROM cohorts AS c
CROSS JOIN LATERAL generate_series(c.cohort_year, (SELECT MAX(y.order_year) FROM yearly AS y)) AS a_year(activity_year)
LEFT JOIN activity AS a ON a.cohort_year = c.cohort_year AND a.activity_year = a_year.activity_year
ORDER BY c.cohort_year, a_year.activity_year;
