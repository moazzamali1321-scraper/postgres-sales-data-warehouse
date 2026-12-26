-- =============================================================================
-- quality/i02_order_year_mismatch.sql  I02 (info)
-- Valid rows whose Order ID year (e.g. CA-2016-...) differs from the order date
-- year (DQ-09). The order date is the source of truth.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s (run by src/etl/validation.py).
-- =============================================================================

SELECT count(*)::bigint AS affected_count,
       jsonb_build_object('row_ids', COALESCE(
           (SELECT jsonb_agg(source_row_id ORDER BY source_row_id) FROM (
                SELECT source_row_id FROM staging.stg_sales_clean
                WHERE batch_id = %(batch_id)s
                  AND CASE WHEN split_part(order_id, '-', 2) ~ '^[0-9]{4}$'
                           THEN split_part(order_id, '-', 2)::integer <> EXTRACT(YEAR FROM order_date)
                           ELSE false END
                ORDER BY source_row_id LIMIT 20) AS s), '[]'::jsonb)) AS details
FROM staging.stg_sales_clean
WHERE batch_id = %(batch_id)s
  AND CASE WHEN split_part(order_id, '-', 2) ~ '^[0-9]{4}$'
           THEN split_part(order_id, '-', 2)::integer <> EXTRACT(YEAR FROM order_date)
           ELSE false END;
