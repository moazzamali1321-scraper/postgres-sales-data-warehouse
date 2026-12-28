-- =============================================================================
-- reconcile/h03_lineage.sql  H03 (blocking, decision P6-03)
-- Every current fact records a loaded batch of the source that actually
-- delivered its Row ID (fact_sales.batch_id = the batch that last changed it).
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
, bad AS (
    SELECT f.source_row_id, f.batch_id,
           CASE
               WHEN f.batch_id IS NULL THEN 'no_batch'
               WHEN f.batch_id NOT IN (SELECT batch_id FROM loaded) THEN 'batch_not_loaded'
               ELSE 'row_not_in_batch'
           END AS reason
    FROM facts AS f
    WHERE f.batch_id IS NULL
       OR f.batch_id NOT IN (SELECT batch_id FROM loaded)
       OR NOT EXISTS (SELECT 1 FROM staging.stg_sales_clean AS c
                      WHERE c.batch_id = f.batch_id AND c.source_row_id = f.source_row_id)
)
SELECT (SELECT count(*) FROM bad)::bigint AS affected_count,
       jsonb_build_object(
           'no_batch', (SELECT count(*) FROM bad WHERE reason = 'no_batch'),
           'batch_not_loaded', (SELECT count(*) FROM bad WHERE reason = 'batch_not_loaded'),
           'row_not_in_batch', (SELECT count(*) FROM bad WHERE reason = 'row_not_in_batch'),
           'examples', COALESCE((SELECT jsonb_agg(jsonb_build_object('row_id', source_row_id, 'batch_id', batch_id,
                                                                     'reason', reason) ORDER BY source_row_id)
                                 FROM (SELECT * FROM bad ORDER BY source_row_id LIMIT 10) AS e), '[]'::jsonb)
       ) AS details;
