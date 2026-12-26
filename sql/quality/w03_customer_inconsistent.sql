-- =============================================================================
-- quality/w03_customer_inconsistent.sql  W03 (warning)
-- Customer IDs with more than one name or segment. affected_count = IDs.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s (run by src/etl/validation.py).
-- =============================================================================

WITH ids AS (
    SELECT customer_id
    FROM staging.stg_sales_clean
    WHERE batch_id = %(batch_id)s
    GROUP BY customer_id
    HAVING count(DISTINCT customer_name) > 1 OR count(DISTINCT segment) > 1
)
SELECT count(*)::bigint AS affected_count,
       jsonb_build_object('customer_ids', COALESCE(
           (SELECT jsonb_agg(customer_id ORDER BY customer_id)
            FROM (SELECT customer_id FROM ids ORDER BY customer_id LIMIT 20) AS s), '[]'::jsonb)) AS details
FROM ids;
