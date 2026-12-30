-- Report: profitability/02_discount_impact
-- Title: Discount impact by discount band
-- Requirements: BR-11, BR-12
-- Grain: band_order
-- Parameters: date_from, date_to
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- The BR-11 discount bands on discount_rate: 0 (no discount), (0, 0.20],
-- (0.20, 0.40] and > 0.40. Every band is returned, also when it has no lines
-- (zeros and NULL ratios). weighted_discount_rate_pct = discount / gross sales
-- of the band; avg_line_discount_pct is the plain average of the line rates and
-- is shown only for comparison.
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
)
SELECT b.band_order,
       b.discount_band,
       COUNT(x.sales_key)                                                                AS order_lines,
       ROUND(100.0 * COUNT(x.sales_key) / NULLIF(SUM(COUNT(x.sales_key)) OVER (), 0), 2) AS line_share_pct,
       MIN(x.discount_rate)                                                              AS min_discount_rate,
       MAX(x.discount_rate)                                                              AS max_discount_rate,
       COALESCE(SUM(x.sales_amount), 0)                                                  AS revenue,
       COALESCE(SUM(x.gross_sales_amount), 0)                                            AS gross_sales,
       COALESCE(SUM(x.discount_amount), 0)                                               AS discount_amount,
       ROUND(100 * SUM(x.discount_amount) / NULLIF(SUM(x.gross_sales_amount), 0), 2)     AS weighted_discount_rate_pct,
       ROUND(100 * AVG(x.discount_rate), 2)                                              AS avg_line_discount_pct,
       COALESCE(SUM(x.profit_amount), 0)                                                 AS profit,
       ROUND(100 * SUM(x.profit_amount) / NULLIF(SUM(x.sales_amount), 0), 2)            AS profit_margin_pct,
       COUNT(*) FILTER (WHERE x.profit_amount < 0)                                       AS loss_making_lines,
       ROUND(100.0 * COUNT(*) FILTER (WHERE x.profit_amount < 0) / NULLIF(COUNT(x.sales_key), 0), 2) AS loss_line_pct
FROM bands AS b
LEFT JOIN banded AS x ON x.band_order = b.band_order
GROUP BY b.band_order, b.discount_band
ORDER BY b.band_order;
