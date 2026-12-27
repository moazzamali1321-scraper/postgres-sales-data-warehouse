-- =============================================================================
-- load_quality/l03_unknown_member_collision.sql  L03 (blocking, decision P5-06)
-- No business key of the batch equals the business key of an Unknown member
-- (key -1). The Unknown rows are joined, so their values are not hard-coded.
-- affected_count = distinct colliding business keys over the 4 dimensions.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s.
-- =============================================================================

WITH c AS (
    SELECT * FROM staging.stg_sales_clean WHERE batch_id = %(batch_id)s
), hits AS (
    SELECT 'dim_customer' AS dimension, c.customer_id::text AS business_key
    FROM c JOIN warehouse.dim_customer AS u ON u.customer_key = -1 AND u.customer_id = c.customer_id
    UNION
    SELECT 'dim_product', concat_ws(' / ', c.product_id, c.product_name)
    FROM c JOIN warehouse.dim_product AS u
         ON u.product_key = -1 AND u.product_id = c.product_id AND u.product_name = c.product_name
    UNION
    SELECT 'dim_location', concat_ws(' / ', c.country, c.state, c.city, c.postal_code)
    FROM c JOIN warehouse.dim_location AS u
         ON u.location_key = -1 AND u.country = c.country AND u.state = c.state
        AND u.city = c.city AND u.postal_code = c.postal_code
    UNION
    SELECT 'dim_ship_mode', c.ship_mode::text
    FROM c JOIN warehouse.dim_ship_mode AS u ON u.ship_mode_key = -1 AND u.ship_mode_name = c.ship_mode
)
SELECT count(*)::bigint AS affected_count,
       jsonb_build_object(
           'collisions', COALESCE((SELECT jsonb_agg(jsonb_build_object('dimension', dimension,
                                                                       'business_key', business_key)
                                                    ORDER BY dimension, business_key)
                                   FROM (SELECT * FROM hits ORDER BY dimension, business_key LIMIT 20) AS e),
                                  '[]'::jsonb)
       ) AS details
FROM hits;
