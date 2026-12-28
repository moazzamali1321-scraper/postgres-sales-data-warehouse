-- =============================================================================
-- reconcile/h05_latest_version.sql  H05 (blocking, decision P6-03)
-- Every current fact reflects the latest loaded version of its Row ID: no
-- loaded batch AFTER the fact's recorded batch delivers different values for
-- it. Earlier versions are history and are ignored; a later batch with equal
-- values is a no-op (the fact keeps its earlier batch_id by design).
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
, later AS (
    SELECT f.source_row_id, f.batch_id AS fact_batch_id, n.batch_id AS later_batch_id
    FROM facts AS f
    JOIN staging.stg_sales_clean AS o ON o.batch_id = f.batch_id AND o.source_row_id = f.source_row_id
    JOIN staging.stg_sales_clean AS n ON n.source_row_id = f.source_row_id AND n.batch_id > f.batch_id
    WHERE n.batch_id IN (SELECT batch_id FROM loaded)
      AND (n.order_id, n.order_date, n.ship_date, n.customer_id, n.product_id, n.product_name, n.country,
           n.state, n.city, n.postal_code, n.ship_mode, n.quantity, n.sales, n.discount, n.profit)
          IS DISTINCT FROM
          (o.order_id, o.order_date, o.ship_date, o.customer_id, o.product_id, o.product_name, o.country,
           o.state, o.city, o.postal_code, o.ship_mode, o.quantity, o.sales, o.discount, o.profit)
), stale AS (
    SELECT source_row_id, fact_batch_id, max(later_batch_id) AS latest_batch_id
    FROM later GROUP BY source_row_id, fact_batch_id
)
SELECT (SELECT count(*) FROM stale)::bigint AS affected_count,
       jsonb_build_object(
           'examples', COALESCE((SELECT jsonb_agg(jsonb_build_object('row_id', source_row_id,
                                                                     'fact_batch_id', fact_batch_id,
                                                                     'later_batch_id', latest_batch_id)
                                                  ORDER BY source_row_id)
                                 FROM (SELECT * FROM stale ORDER BY source_row_id LIMIT 10) AS e), '[]'::jsonb)
       ) AS details;
