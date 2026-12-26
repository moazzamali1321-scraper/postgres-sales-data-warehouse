-- =============================================================================
-- quality/b02_outcome_partition.sql  B02 (blocking)
-- Every staged record has exactly one outcome: valid (clean) or rejected.
-- rows_valid + rows_rejected = rows_staged, and no record is both.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s (run by src/etl/validation.py).
-- =============================================================================

WITH staged AS (
    SELECT count(*) AS n FROM staging.stg_sales_raw WHERE batch_id = %(batch_id)s
), valid AS (
    SELECT count(*) AS n FROM staging.stg_sales_clean WHERE batch_id = %(batch_id)s
), rejected AS (
    SELECT count(DISTINCT source_record_no) AS n FROM audit.rejected_rows WHERE batch_id = %(batch_id)s
), both_outcomes AS (
    SELECT count(*) AS n
    FROM staging.stg_sales_clean AS c
    WHERE c.batch_id = %(batch_id)s
      AND EXISTS (SELECT 1 FROM audit.rejected_rows AS j
                  WHERE j.batch_id = c.batch_id AND j.source_record_no = c.source_record_no)
)
SELECT (CASE WHEN valid.n + rejected.n = staged.n AND both_outcomes.n = 0 THEN 0 ELSE 1 END)::bigint
           AS affected_count,
       jsonb_build_object(
           'rows_staged', staged.n,
           'rows_valid', valid.n,
           'rows_rejected', rejected.n,
           'valid_and_rejected', both_outcomes.n
       ) AS details
FROM staged, valid, rejected, both_outcomes;
