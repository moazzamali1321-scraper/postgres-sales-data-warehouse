-- =============================================================================
-- quality/w01_content_duplicates.sql  W01 (warning)
-- Valid rows identical in every business column but with different Row IDs
-- (approved rule: both are kept, e.g. Row IDs 3406/3407). affected_count = groups.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s (run by src/etl/validation.py).
-- =============================================================================

WITH groups AS (
    SELECT array_agg(source_row_id ORDER BY source_row_id) AS row_ids
    FROM staging.stg_sales_clean
    WHERE batch_id = %(batch_id)s
    GROUP BY order_id, order_date, ship_date, ship_mode, customer_id, customer_name, segment, country,
             city, state, postal_code, region, product_id, category, sub_category, product_name,
             sales, quantity, discount, profit
    HAVING count(*) > 1
)
SELECT count(*)::bigint AS affected_count,
       jsonb_build_object('row_id_groups', COALESCE(
           (SELECT jsonb_agg(to_jsonb(row_ids) ORDER BY row_ids)
            FROM (SELECT row_ids FROM groups ORDER BY row_ids LIMIT 20) AS s), '[]'::jsonb)) AS details
FROM groups;
