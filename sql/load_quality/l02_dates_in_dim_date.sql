-- =============================================================================
-- load_quality/l02_dates_in_dim_date.sql  L02 (blocking, decision P5-08)
-- Every order date and ship date of the batch exists in warehouse.dim_date.
-- affected_count = clean rows with at least one missing date.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s.
-- =============================================================================

WITH missing AS (
    SELECT c.source_row_id, c.order_date, c.ship_date
    FROM staging.stg_sales_clean AS c
    WHERE c.batch_id = %(batch_id)s
      AND (NOT EXISTS (SELECT 1 FROM warehouse.dim_date AS d WHERE d.full_date = c.order_date)
           OR NOT EXISTS (SELECT 1 FROM warehouse.dim_date AS d WHERE d.full_date = c.ship_date))
)
SELECT count(*)::bigint AS affected_count,
       jsonb_build_object(
           'dim_date_first', (SELECT min(full_date) FROM warehouse.dim_date),
           'dim_date_last', (SELECT max(full_date) FROM warehouse.dim_date),
           'examples', COALESCE((SELECT jsonb_agg(jsonb_build_object('row_id', source_row_id,
                                                                     'order_date', order_date,
                                                                     'ship_date', ship_date)
                                                  ORDER BY source_row_id)
                                 FROM (SELECT * FROM missing ORDER BY source_row_id LIMIT 10) AS e), '[]'::jsonb)
       ) AS details
FROM missing;
