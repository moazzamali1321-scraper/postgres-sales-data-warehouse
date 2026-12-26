-- =============================================================================
-- quality/i01_postal_codes_padded.sql  I01 (info)
-- Valid rows whose 4-digit postal code was zero-padded to 5 digits (DQ-02).
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s (run by src/etl/validation.py).
-- =============================================================================

SELECT count(*)::bigint AS affected_count,
       jsonb_build_object('rule', 'lpad(postal_code, 5, ''0'')') AS details
FROM staging.stg_sales_clean AS c
JOIN staging.stg_sales_raw AS r
  ON r.batch_id = c.batch_id
 AND r.source_record_no = c.source_record_no
WHERE c.batch_id = %(batch_id)s
  AND char_length(btrim(r.raw_record ->> 11, E' \t\r\n')) = 4;
