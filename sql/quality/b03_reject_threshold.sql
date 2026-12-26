-- =============================================================================
-- quality/b03_reject_threshold.sql  B03 (blocking)
-- Rejected records must not exceed max_reject_pct of staged records
-- (ETL_MAX_REJECT_PCT, default 5). Exactly at the threshold passes. Exact
-- numeric arithmetic: rejected * 100 > pct * staged.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s, %(max_reject_pct)s (run by src/etl/validation.py).
-- =============================================================================

WITH counts AS (
    SELECT (SELECT count(*) FROM staging.stg_sales_raw WHERE batch_id = %(batch_id)s) AS staged,
           (SELECT count(DISTINCT source_record_no) FROM audit.rejected_rows WHERE batch_id = %(batch_id)s)
               AS rejected
)
SELECT (CASE WHEN staged > 0 AND rejected * 100 > %(max_reject_pct)s * staged THEN 1 ELSE 0 END)::bigint
           AS affected_count,
       jsonb_build_object(
           'rows_staged', staged,
           'rows_rejected', rejected,
           'max_reject_pct', (%(max_reject_pct)s)::text
       ) AS details
FROM counts;
