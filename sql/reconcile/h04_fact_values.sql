-- =============================================================================
-- reconcile/h04_fact_values.sql  H04 (blocking, decision P6-03)
-- Every current fact equals the clean row of its recorded batch: order ID,
-- date keys, business keys read back through the dimensions, and the four
-- source measures. Facts without such a clean row are reported by H03.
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
, cmp AS (
    SELECT f.source_row_id, f.batch_id,
           f.order_id IS DISTINCT FROM c.order_id AS order_id,
           f.order_date_key IS DISTINCT FROM (EXTRACT(YEAR FROM c.order_date) * 10000
                + EXTRACT(MONTH FROM c.order_date) * 100 + EXTRACT(DAY FROM c.order_date))::integer AS order_date,
           f.ship_date_key IS DISTINCT FROM (EXTRACT(YEAR FROM c.ship_date) * 10000
                + EXTRACT(MONTH FROM c.ship_date) * 100 + EXTRACT(DAY FROM c.ship_date))::integer AS ship_date,
           dc.customer_id IS DISTINCT FROM c.customer_id AS customer,
           (dp.product_id, dp.product_name) IS DISTINCT FROM (c.product_id, c.product_name) AS product,
           (dl.country, dl.state, dl.city, dl.postal_code)
               IS DISTINCT FROM (c.country, c.state, c.city, c.postal_code) AS location,
           ds.ship_mode_name IS DISTINCT FROM c.ship_mode AS ship_mode,
           f.quantity IS DISTINCT FROM c.quantity AS quantity,
           f.sales_amount IS DISTINCT FROM c.sales AS sales,
           f.discount_rate IS DISTINCT FROM c.discount AS discount,
           f.profit_amount IS DISTINCT FROM c.profit AS profit
    FROM facts AS f
    JOIN staging.stg_sales_clean AS c ON c.batch_id = f.batch_id AND c.source_row_id = f.source_row_id
    LEFT JOIN warehouse.dim_customer  AS dc ON dc.customer_key = f.customer_key
    LEFT JOIN warehouse.dim_product   AS dp ON dp.product_key = f.product_key
    LEFT JOIN warehouse.dim_location  AS dl ON dl.location_key = f.location_key
    LEFT JOIN warehouse.dim_ship_mode AS ds ON ds.ship_mode_key = f.ship_mode_key
), bad AS (
    SELECT * FROM cmp
    WHERE order_id OR order_date OR ship_date OR customer OR product OR location OR ship_mode
       OR quantity OR sales OR discount OR profit
)
SELECT (SELECT count(*) FROM bad)::bigint AS affected_count,
       jsonb_build_object(
           'facts_compared', (SELECT count(*) FROM cmp),
           'columns', jsonb_build_object(
               'order_id', (SELECT count(*) FROM bad WHERE order_id),
               'order_date_key', (SELECT count(*) FROM bad WHERE order_date),
               'ship_date_key', (SELECT count(*) FROM bad WHERE ship_date),
               'customer', (SELECT count(*) FROM bad WHERE customer),
               'product', (SELECT count(*) FROM bad WHERE product),
               'location', (SELECT count(*) FROM bad WHERE location),
               'ship_mode', (SELECT count(*) FROM bad WHERE ship_mode),
               'quantity', (SELECT count(*) FROM bad WHERE quantity),
               'sales_amount', (SELECT count(*) FROM bad WHERE sales),
               'discount_rate', (SELECT count(*) FROM bad WHERE discount),
               'profit_amount', (SELECT count(*) FROM bad WHERE profit)),
           'examples', COALESCE((SELECT jsonb_agg(jsonb_build_object('row_id', source_row_id, 'batch_id', batch_id)
                                                  ORDER BY source_row_id)
                                 FROM (SELECT * FROM bad ORDER BY source_row_id LIMIT 10) AS e), '[]'::jsonb)
       ) AS details;
