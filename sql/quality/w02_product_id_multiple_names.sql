-- =============================================================================
-- quality/w02_product_id_multiple_names.sql  W02 (warning)
-- Product IDs that carry more than one product name (DQ-04; product business
-- key is (product_id, product_name), decision R1). affected_count = IDs.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s (run by src/etl/validation.py).
-- =============================================================================

WITH ids AS (
    SELECT product_id, count(DISTINCT product_name) AS names
    FROM staging.stg_sales_clean
    WHERE batch_id = %(batch_id)s
    GROUP BY product_id
    HAVING count(DISTINCT product_name) > 1
)
SELECT count(*)::bigint AS affected_count,
       jsonb_build_object('product_ids', COALESCE(
           (SELECT jsonb_agg(product_id ORDER BY product_id)
            FROM (SELECT product_id FROM ids ORDER BY product_id LIMIT 20) AS s), '[]'::jsonb)) AS details
FROM ids;
