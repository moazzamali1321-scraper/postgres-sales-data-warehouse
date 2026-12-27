-- =============================================================================
-- load_quality/l01_batch_eligible.sql  L01 (blocking)
-- The batch exists, belongs to the source, is SUCCESS, and its clean rows
-- equal batch_log.rows_valid.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s, %(source_name)s (run by src/etl/load_checks.py).
-- =============================================================================

WITH c AS (
    SELECT count(*) AS n FROM staging.stg_sales_clean WHERE batch_id = %(batch_id)s
), b AS (
    SELECT status, source_name, rows_valid FROM audit.batch_log WHERE batch_id = %(batch_id)s
)
SELECT (CASE WHEN b.status = 'SUCCESS' AND b.source_name = %(source_name)s AND b.rows_valid = c.n
             THEN 0 ELSE 1 END)::bigint AS affected_count,
       jsonb_build_object(
           'batch_found', b.status IS NOT NULL,
           'status', b.status,
           'batch_source', b.source_name,
           'expected_source', %(source_name)s::text,
           'rows_valid', b.rows_valid,
           'rows_clean', c.n
       ) AS details
FROM c
LEFT JOIN b ON true;
