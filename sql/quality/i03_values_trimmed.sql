-- =============================================================================
-- quality/i03_values_trimmed.sql  I03 (info)
-- Field values of valid records that had leading/trailing whitespace removed
-- (rule T-01). affected_count = values, not records.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s (run by src/etl/validation.py).
-- =============================================================================

SELECT count(*)::bigint AS affected_count,
       jsonb_build_object('trim_characters', 'space, tab, CR, LF') AS details
FROM staging.stg_sales_clean AS c
JOIN staging.stg_sales_raw AS r
  ON r.batch_id = c.batch_id
 AND r.source_record_no = c.source_record_no
CROSS JOIN LATERAL jsonb_array_elements_text(r.raw_record) AS e(value)
WHERE c.batch_id = %(batch_id)s
  AND e.value <> btrim(e.value, E' \t\r\n');
