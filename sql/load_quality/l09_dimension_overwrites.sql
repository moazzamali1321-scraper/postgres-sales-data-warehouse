-- =============================================================================
-- load_quality/l09_dimension_overwrites.sql  L09 (warning, decision P5-06)
-- Type 1 overwrites in this transaction: dimension rows created earlier whose
-- attributes were changed now (updated_at = now() and created_at <> now()).
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- No parameters.
-- =============================================================================

WITH o AS (
    SELECT (SELECT count(*) FROM warehouse.dim_customer
            WHERE updated_at = now() AND created_at <> now()) AS customer,
           (SELECT count(*) FROM warehouse.dim_product
            WHERE updated_at = now() AND created_at <> now()) AS product,
           (SELECT count(*) FROM warehouse.dim_location
            WHERE updated_at = now() AND created_at <> now()) AS location,
           (SELECT count(*) FROM warehouse.dim_ship_mode
            WHERE updated_at = now() AND created_at <> now()) AS ship_mode
)
SELECT (customer + product + location + ship_mode)::bigint AS affected_count,
       jsonb_build_object('customer', customer, 'product', product,
                          'location', location, 'ship_mode', ship_mode) AS details
FROM o;
