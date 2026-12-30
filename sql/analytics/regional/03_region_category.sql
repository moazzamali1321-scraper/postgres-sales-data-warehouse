-- Report: regional/03_region_category
-- Title: Category performance by region
-- Requirements: BR-08, BR-09, BR-12
-- Grain: region
-- Parameters: date_from, date_to
-- Filter: order lines whose order date is in [date_from, date_to] (inclusive; NULL = unbounded)
--
-- One row per region with the three categories as columns (conditional
-- aggregation with FILTER). other_revenue / other_profit hold any line whose
-- product is outside the three categories (the Unknown member), so the
-- category columns always add up to the region total. *_share_pct is the
-- category's share of the region's revenue; *_margin_pct is the category's
-- margin in the region (NULL without revenue).
WITH params AS (
    SELECT COALESCE(to_char(CAST(%(date_from)s AS date), 'YYYYMMDD')::integer, 0)      AS from_key,
           COALESCE(to_char(CAST(%(date_to)s AS date), 'YYYYMMDD')::integer, 99991231) AS to_key
), facts AS (
    SELECT f.*
    FROM warehouse.fact_sales AS f
    CROSS JOIN params AS p
    WHERE f.order_date_key BETWEEN p.from_key AND p.to_key
), joined AS (
    SELECT g.region, p.category, f.sales_amount, f.profit_amount
    FROM facts AS f
    JOIN warehouse.dim_location AS g ON g.location_key = f.location_key
    JOIN warehouse.dim_product AS p ON p.product_key = f.product_key
)
SELECT j.region,
       SUM(j.sales_amount)                                                                               AS revenue,
       SUM(j.profit_amount)                                                                              AS profit,
       ROUND(100 * SUM(j.profit_amount) / NULLIF(SUM(j.sales_amount), 0), 2)                             AS profit_margin_pct,
       COALESCE(SUM(j.sales_amount) FILTER (WHERE j.category = 'Furniture'), 0)                          AS furniture_revenue,
       COALESCE(SUM(j.sales_amount) FILTER (WHERE j.category = 'Office Supplies'), 0)                    AS office_supplies_revenue,
       COALESCE(SUM(j.sales_amount) FILTER (WHERE j.category = 'Technology'), 0)                         AS technology_revenue,
       COALESCE(SUM(j.sales_amount) FILTER (WHERE j.category NOT IN ('Furniture', 'Office Supplies', 'Technology')), 0) AS other_revenue,
       COALESCE(SUM(j.profit_amount) FILTER (WHERE j.category = 'Furniture'), 0)                         AS furniture_profit,
       COALESCE(SUM(j.profit_amount) FILTER (WHERE j.category = 'Office Supplies'), 0)                   AS office_supplies_profit,
       COALESCE(SUM(j.profit_amount) FILTER (WHERE j.category = 'Technology'), 0)                        AS technology_profit,
       COALESCE(SUM(j.profit_amount) FILTER (WHERE j.category NOT IN ('Furniture', 'Office Supplies', 'Technology')), 0) AS other_profit,
       ROUND(100 * SUM(j.sales_amount) FILTER (WHERE j.category = 'Furniture') / NULLIF(SUM(j.sales_amount), 0), 2)       AS furniture_share_pct,
       ROUND(100 * SUM(j.sales_amount) FILTER (WHERE j.category = 'Office Supplies') / NULLIF(SUM(j.sales_amount), 0), 2) AS office_supplies_share_pct,
       ROUND(100 * SUM(j.sales_amount) FILTER (WHERE j.category = 'Technology') / NULLIF(SUM(j.sales_amount), 0), 2)      AS technology_share_pct,
       ROUND(100 * SUM(j.profit_amount) FILTER (WHERE j.category = 'Furniture')
             / NULLIF(SUM(j.sales_amount) FILTER (WHERE j.category = 'Furniture'), 0), 2)                AS furniture_margin_pct,
       ROUND(100 * SUM(j.profit_amount) FILTER (WHERE j.category = 'Office Supplies')
             / NULLIF(SUM(j.sales_amount) FILTER (WHERE j.category = 'Office Supplies'), 0), 2)          AS office_supplies_margin_pct,
       ROUND(100 * SUM(j.profit_amount) FILTER (WHERE j.category = 'Technology')
             / NULLIF(SUM(j.sales_amount) FILTER (WHERE j.category = 'Technology'), 0), 2)               AS technology_margin_pct
FROM joined AS j
GROUP BY j.region
ORDER BY j.region;
