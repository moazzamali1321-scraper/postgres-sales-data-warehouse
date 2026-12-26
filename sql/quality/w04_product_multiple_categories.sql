-- =============================================================================
-- quality/w04_product_multiple_categories.sql  W04 (warning)
-- (product_id, product_name) pairs in more than one category/sub-category.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s (run by src/etl/validation.py).
-- =============================================================================

WITH pairs AS (
    SELECT product_id, product_name
    FROM staging.stg_sales_clean
    WHERE batch_id = %(batch_id)s
    GROUP BY product_id, product_name
    HAVING count(DISTINCT (category, sub_category)) > 1
)
SELECT count(*)::bigint AS affected_count,
       jsonb_build_object('products', COALESCE(
           (SELECT jsonb_agg(jsonb_build_array(product_id, product_name) ORDER BY product_id, product_name)
            FROM (SELECT * FROM pairs ORDER BY product_id, product_name LIMIT 20) AS s), '[]'::jsonb)) AS details
FROM pairs;
