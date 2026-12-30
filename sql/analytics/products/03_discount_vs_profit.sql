-- Report: products/03_discount_vs_profit
-- Title: Discount versus profitability by sub-category
-- Requirements: BR-08, BR-11, BR-12
-- Grain: category, sub_category, band_order
-- Parameters: date_from, date_to
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- Sub-category x BR-11 discount band (the same bands as
-- profitability/02_discount_impact); only combinations with order lines are
-- returned. revenue_share_in_sub_category_pct shows how much of the
-- sub-category's revenue is sold in each band.
WITH params AS (
    SELECT COALESCE(to_char(CAST(%(date_from)s AS date), 'YYYYMMDD')::integer, 0)      AS from_key,
           COALESCE(to_char(CAST(%(date_to)s AS date), 'YYYYMMDD')::integer, 99991231) AS to_key
), facts AS (
    SELECT f.*
    FROM warehouse.fact_sales AS f
    CROSS JOIN params AS p
    WHERE f.order_date_key BETWEEN p.from_key AND p.to_key
), bands (band_order, discount_band) AS (
    VALUES (1, '0 (no discount)'), (2, '(0, 0.20]'), (3, '(0.20, 0.40]'), (4, '> 0.40')
), banded AS (
    SELECT f.*,
           CASE WHEN f.discount_rate = 0 THEN 1
                WHEN f.discount_rate <= 0.20 THEN 2
                WHEN f.discount_rate <= 0.40 THEN 3
                ELSE 4 END AS band_order
    FROM facts AS f
), grouped AS (
    SELECT p.category, p.sub_category, x.band_order,
           COUNT(*)                                    AS order_lines,
           SUM(x.sales_amount)                         AS revenue,
           SUM(x.gross_sales_amount)                   AS gross_sales,
           SUM(x.discount_amount)                      AS discount_amount,
           SUM(x.profit_amount)                        AS profit,
           COUNT(*) FILTER (WHERE x.profit_amount < 0) AS loss_making_lines
    FROM banded AS x
    JOIN warehouse.dim_product AS p ON p.product_key = x.product_key
    GROUP BY p.category, p.sub_category, x.band_order
)
SELECT g.category,
       g.sub_category,
       g.band_order,
       b.discount_band,
       g.order_lines,
       g.revenue,
       g.discount_amount,
       ROUND(100 * g.discount_amount / NULLIF(g.gross_sales, 0), 2)                                AS weighted_discount_rate_pct,
       g.profit,
       ROUND(100 * g.profit / NULLIF(g.revenue, 0), 2)                                             AS profit_margin_pct,
       g.loss_making_lines,
       ROUND(100 * g.revenue / NULLIF(SUM(g.revenue) OVER (PARTITION BY g.sub_category), 0), 2)    AS revenue_share_in_sub_category_pct
FROM grouped AS g
JOIN bands AS b ON b.band_order = g.band_order
ORDER BY g.category, g.sub_category, g.band_order;
