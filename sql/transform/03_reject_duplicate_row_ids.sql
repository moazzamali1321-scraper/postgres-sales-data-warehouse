-- =============================================================================
-- transform/03_reject_duplicate_row_ids.sql      Rule R12
-- Runs AFTER the record-level rules (02) so the outcome never depends on order.
--
-- Occurrences of a Row ID within the batch are grouped by its whole-number
-- value after trimming ('7', ' 7' and '007' are the same Row ID, decision V2).
-- ALL occurrences take part, valid or invalid, including malformed records
-- whose first field reads as a Row ID (decision V1, the conservative choice).
-- The highest record number is the candidate; every earlier occurrence gets
-- R12 in addition to any rejections it already has.
--
-- Consequence: if the last occurrence is invalid, the Row ID gets no clean row.
-- An earlier occurrence can never be promoted, because it already has R12.
--
-- Parameter: %(batch_id)s (run by src/etl/validation.py). Insert-only.
-- =============================================================================

WITH occurrences AS (
    SELECT v.batch_id, v.source_record_no, v.row_id_int AS row_id_value, v.raw_record ->> 0 AS raw_value
    FROM staging.v_stg_sales_raw_fields AS v
    WHERE v.batch_id = %(batch_id)s
      AND v.row_id_int > 0
    UNION ALL
    SELECT m.batch_id, m.source_record_no, m.row_id_value, m.raw_value
    FROM (
        SELECT r.batch_id,
               r.source_record_no,
               staging.try_parse_int(btrim(r.raw_record ->> 0, E' \t\r\n')) AS row_id_value,
               r.raw_record ->> 0 AS raw_value
        FROM staging.stg_sales_raw AS r
        WHERE r.batch_id = %(batch_id)s
          AND r.field_count <> 21
          AND r.field_count >= 1
    ) AS m
    WHERE m.row_id_value > 0
),
ranked AS (
    SELECT o.*, max(o.source_record_no) OVER (PARTITION BY o.row_id_value) AS last_record_no
    FROM occurrences AS o
)
INSERT INTO audit.rejected_rows (batch_id, source_record_no, rule_code, column_name, raw_value, message)
SELECT batch_id,
       source_record_no,
       'R12',
       'row_id',
       raw_value,
       'Duplicate Row ID ' || row_id_value || ': superseded by record ' || last_record_no
FROM ranked
WHERE source_record_no < last_record_no;
