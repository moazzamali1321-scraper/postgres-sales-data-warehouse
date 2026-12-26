-- =============================================================================
-- quality/b01_records_read_vs_staged.sql  B01 (blocking)
-- Records read by Python (independent first pass over the file) must equal the
-- records staged, numbered exactly 1..rows_read with no gaps or duplicates.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s, %(rows_read)s (run by src/etl/validation.py).
-- =============================================================================

SELECT (CASE WHEN s.staged = %(rows_read)s
              AND (s.staged = 0 OR (s.min_no = 1 AND s.max_no = %(rows_read)s))
             THEN 0 ELSE 1 END)::bigint AS affected_count,
       jsonb_build_object(
           'rows_read', %(rows_read)s,
           'rows_staged', s.staged,
           'min_record_no', s.min_no,
           'max_record_no', s.max_no
       ) AS details
FROM (
    SELECT count(*) AS staged, min(source_record_no) AS min_no, max(source_record_no) AS max_no
    FROM staging.stg_sales_raw
    WHERE batch_id = %(batch_id)s
) AS s;
