-- =============================================================================
-- load_quality/l04_no_unknown_keys.sql  L04 (blocking, decision P5-09)
-- After the upsert, no fact of this batch's rows points at an Unknown member
-- (-1) in any of the 4 dimensions.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s.
-- =============================================================================

WITH bad AS (
    SELECT f.source_row_id, f.customer_key, f.product_key, f.location_key, f.ship_mode_key
    FROM warehouse.fact_sales AS f
    JOIN staging.stg_sales_clean AS c ON c.source_row_id = f.source_row_id AND c.batch_id = %(batch_id)s
    WHERE -1 IN (f.customer_key, f.product_key, f.location_key, f.ship_mode_key)
)
SELECT count(*)::bigint AS affected_count,
       jsonb_build_object(
           'customer', count(*) FILTER (WHERE customer_key = -1),
           'product', count(*) FILTER (WHERE product_key = -1),
           'location', count(*) FILTER (WHERE location_key = -1),
           'ship_mode', count(*) FILTER (WHERE ship_mode_key = -1),
           'example_row_ids', COALESCE((SELECT jsonb_agg(source_row_id ORDER BY source_row_id)
                                        FROM (SELECT source_row_id FROM bad ORDER BY source_row_id LIMIT 10) AS e),
                                       '[]'::jsonb)
       ) AS details
FROM bad;
