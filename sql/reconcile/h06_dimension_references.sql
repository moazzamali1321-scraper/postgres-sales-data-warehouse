-- =============================================================================
-- reconcile/h06_dimension_references.sql  H06 (blocking, decision P6-03)
-- Every current fact references existing dimension rows and dim_date keys,
-- and no Unknown member (-1).
--
-- Scope (identical in every reconcile script):
--   loaded   = batches of the source with at least one SUCCESS load (normal
--              or reprocess) in audit.load_log;
--   facts    = facts whose batch_id belongs to the source, or is NULL;
--   eligible = DISTINCT source_row_id over the clean rows of loaded batches,
--              so earlier versions of a Row ID are never counted as missing.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(source_name)s (run by src/etl/reconcile_warehouse.py).
-- =============================================================================

WITH loaded AS (
    SELECT b.batch_id
    FROM audit.batch_log AS b
    WHERE b.source_name = %(source_name)s
      AND EXISTS (SELECT 1 FROM audit.load_log AS l WHERE l.batch_id = b.batch_id AND l.status = 'SUCCESS')
), facts AS (
    SELECT f.*
    FROM warehouse.fact_sales AS f
    WHERE f.batch_id IS NULL
       OR f.batch_id IN (SELECT batch_id FROM audit.batch_log WHERE source_name = %(source_name)s)
), eligible AS (
    SELECT DISTINCT c.source_row_id
    FROM staging.stg_sales_clean AS c
    WHERE c.batch_id IN (SELECT batch_id FROM loaded)
)
, refs AS (
    SELECT f.source_row_id,
           NOT EXISTS (SELECT 1 FROM warehouse.dim_date AS d WHERE d.date_key = f.order_date_key)
               OR NOT EXISTS (SELECT 1 FROM warehouse.dim_date AS d WHERE d.date_key = f.ship_date_key) AS bad_date,
           f.customer_key = -1 OR NOT EXISTS (SELECT 1 FROM warehouse.dim_customer AS d
                                              WHERE d.customer_key = f.customer_key) AS bad_customer,
           f.product_key = -1 OR NOT EXISTS (SELECT 1 FROM warehouse.dim_product AS d
                                             WHERE d.product_key = f.product_key) AS bad_product,
           f.location_key = -1 OR NOT EXISTS (SELECT 1 FROM warehouse.dim_location AS d
                                              WHERE d.location_key = f.location_key) AS bad_location,
           f.ship_mode_key = -1 OR NOT EXISTS (SELECT 1 FROM warehouse.dim_ship_mode AS d
                                               WHERE d.ship_mode_key = f.ship_mode_key) AS bad_ship_mode
    FROM facts AS f
), bad AS (
    SELECT * FROM refs WHERE bad_date OR bad_customer OR bad_product OR bad_location OR bad_ship_mode
)
SELECT (SELECT count(*) FROM bad)::bigint AS affected_count,
       jsonb_build_object(
           'date', (SELECT count(*) FROM bad WHERE bad_date),
           'customer', (SELECT count(*) FROM bad WHERE bad_customer),
           'product', (SELECT count(*) FROM bad WHERE bad_product),
           'location', (SELECT count(*) FROM bad WHERE bad_location),
           'ship_mode', (SELECT count(*) FROM bad WHERE bad_ship_mode),
           'example_row_ids', COALESCE((SELECT jsonb_agg(source_row_id ORDER BY source_row_id)
                                        FROM (SELECT source_row_id FROM bad ORDER BY source_row_id LIMIT 10) AS e),
                                       '[]'::jsonb)
       ) AS details;
