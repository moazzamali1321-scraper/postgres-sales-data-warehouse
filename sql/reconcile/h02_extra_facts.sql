-- =============================================================================
-- reconcile/h02_extra_facts.sql  H02 (blocking, decision P6-03)
-- No current fact exists for a Row ID that no loaded batch delivered.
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
, extra AS (
    SELECT f.source_row_id, f.batch_id FROM facts AS f
    WHERE NOT EXISTS (SELECT 1 FROM eligible AS e WHERE e.source_row_id = f.source_row_id)
)
SELECT (SELECT count(*) FROM extra)::bigint AS affected_count,
       jsonb_build_object(
           'facts_in_scope', (SELECT count(*) FROM facts),
           'examples', COALESCE((SELECT jsonb_agg(jsonb_build_object('row_id', source_row_id, 'batch_id', batch_id)
                                                  ORDER BY source_row_id)
                                 FROM (SELECT * FROM extra ORDER BY source_row_id LIMIT 10) AS e), '[]'::jsonb)
       ) AS details;
