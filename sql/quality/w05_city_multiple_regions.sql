-- =============================================================================
-- quality/w05_city_multiple_regions.sql  W05 (warning)
-- (country, state, city) found in more than one sales region.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s (run by src/etl/validation.py).
-- =============================================================================

WITH cities AS (
    SELECT country, state, city
    FROM staging.stg_sales_clean
    WHERE batch_id = %(batch_id)s
    GROUP BY country, state, city
    HAVING count(DISTINCT region) > 1
)
SELECT count(*)::bigint AS affected_count,
       jsonb_build_object('cities', COALESCE(
           (SELECT jsonb_agg(jsonb_build_array(country, state, city) ORDER BY country, state, city)
            FROM (SELECT * FROM cities ORDER BY country, state, city LIMIT 20) AS s), '[]'::jsonb)) AS details
FROM cities;
