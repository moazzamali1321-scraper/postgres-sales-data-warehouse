-- =============================================================================
-- transform/01_reject_field_count.sql            Rule R01
-- Records that do not have exactly 21 fields cannot be mapped to columns.
-- They stay in staging.stg_sales_raw and are rejected here.
--
-- Parameter: %(batch_id)s (run by src/etl/validation.py). Insert-only.
-- =============================================================================

INSERT INTO audit.rejected_rows (batch_id, source_record_no, rule_code, column_name, raw_value, message)
SELECT r.batch_id,
       r.source_record_no,
       'R01',
       NULL,
       r.field_count::text,
       'Expected 21 fields, found ' || r.field_count
FROM staging.stg_sales_raw AS r
WHERE r.batch_id = %(batch_id)s
  AND r.field_count <> 21;
