-- =============================================================================
-- load/06_upsert_dim_location.sql  (decision P5-06, Type 1)
-- Business key (country, state, city, postal_code); attribute region.
-- In-batch winner per key: latest order_date, then highest source_record_no.
-- The Unknown member (key -1) is never updated; collisions are blocked by L03.
-- Returns one row: rows_in_batch, inserted, updated, unchanged, written, examples.
-- Parameters: %(batch_id)s.
-- =============================================================================

WITH src AS (
    SELECT DISTINCT ON (country, state, city, postal_code) country, state, city, postal_code, region
    FROM staging.stg_sales_clean
    WHERE batch_id = %(batch_id)s
    ORDER BY country, state, city, postal_code, order_date DESC, source_record_no DESC
), classified AS (
    SELECT s.country, s.state, s.city, s.postal_code, s.region,
           CASE WHEN d.location_key IS NULL THEN 'insert'
                WHEN d.location_key = -1 THEN 'unknown'
                WHEN d.region IS DISTINCT FROM s.region THEN 'update'
                ELSE 'unchanged' END AS action
    FROM src AS s
    LEFT JOIN warehouse.dim_location AS d
           ON d.country = s.country AND d.state = s.state AND d.city = s.city AND d.postal_code = s.postal_code
), written AS (
    INSERT INTO warehouse.dim_location AS d (country, region, state, city, postal_code)
    SELECT country, region, state, city, postal_code FROM classified WHERE action IN ('insert', 'update')
    ON CONFLICT (country, state, city, postal_code) DO UPDATE
        SET region     = EXCLUDED.region,
            updated_at = now()
        WHERE d.location_key <> -1
          AND d.region IS DISTINCT FROM EXCLUDED.region
    RETURNING d.location_key
)
SELECT (SELECT count(*) FROM classified)::bigint                              AS rows_in_batch,
       (SELECT count(*) FROM classified WHERE action = 'insert')::bigint      AS inserted,
       (SELECT count(*) FROM classified WHERE action = 'update')::bigint      AS updated,
       (SELECT count(*) FROM classified WHERE action = 'unchanged')::bigint   AS unchanged,
       (SELECT count(*) FROM written)::bigint                                 AS written,
       COALESCE((SELECT jsonb_agg(concat_ws(' / ', country, state, city, postal_code)
                                  ORDER BY country, state, city, postal_code)
                 FROM (SELECT country, state, city, postal_code FROM classified WHERE action = 'update'
                       ORDER BY country, state, city, postal_code LIMIT 10) AS e), '[]'::jsonb) AS examples;
