-- =============================================================================
-- reconcile/h01_missing_facts.sql  H01 (blocking, decision P6-03)
-- Every eligible Row ID has a current fact.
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
, missing AS (
    SELECT e.source_row_id FROM eligible AS e
    WHERE NOT EXISTS (SELECT 1 FROM facts AS f WHERE f.source_row_id = e.source_row_id)
)
SELECT (SELECT count(*) FROM missing)::bigint AS affected_count,
       jsonb_build_object(
           'eligible_row_ids', (SELECT count(*) FROM eligible),
           'loaded_batches', (SELECT count(*) FROM loaded),
           'example_row_ids', COALESCE((SELECT jsonb_agg(source_row_id ORDER BY source_row_id)
                                        FROM (SELECT source_row_id FROM missing ORDER BY source_row_id LIMIT 10) AS e),
                                       '[]'::jsonb)
       ) AS details;
