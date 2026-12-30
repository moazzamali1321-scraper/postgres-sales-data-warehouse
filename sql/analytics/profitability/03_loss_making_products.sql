-- Report: profitability/03_loss_making_products
-- Title: Loss-making products
-- Requirements: BR-06, BR-12
-- Grain: product_key
-- Parameters: date_from, date_to
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- Every product whose total profit in the period is negative (products with
-- exactly zero profit are not loss-making). Product identity is product_key,
-- i.e. (product_id, product_name): one product_id can name two products (DQ-04).
-- loss_rank: RANK() by profit ascending (largest loss = 1); ties share a rank.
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
           COUNT(*)                                     AS order_lines,
           COUNT(*) FILTER (WHERE f.profit_amount < 0)  AS loss_making_lines,
           SUM(f.quantity)                              AS units,
           SUM(f.sales_amount)                          AS revenue,
           SUM(f.gross_sales_amount)                    AS gross_sales,
           SUM(f.discount_amount)                       AS discount_amount,
           SUM(f.profit_amount)                         AS profit
    FROM facts AS f
    GROUP BY f.product_key
    HAVING SUM(f.profit_amount) < 0
)
SELECT RANK() OVER (ORDER BY x.profit ASC)                                   AS loss_rank,
       x.product_key,
       p.product_id,
       p.product_name,
       p.category,
       p.sub_category,
       x.order_lines,
       x.loss_making_lines,
       x.units,
       x.revenue,
       x.discount_amount,
       ROUND(100 * x.discount_amount / NULLIF(x.gross_sales, 0), 2)          AS weighted_discount_rate_pct,
       x.profit,
       ROUND(100 * x.profit / NULLIF(x.revenue, 0), 2)                       AS profit_margin_pct
FROM per_product AS x
JOIN warehouse.dim_product AS p ON p.product_key = x.product_key
ORDER BY loss_rank, x.product_key;
