-- =============================================================================
-- load/03_upsert_dim_ship_mode.sql  (decision P5-06)
-- Add ship modes of the batch that are not in warehouse.dim_ship_mode yet.
-- The dimension has no descriptive attributes, so rows are never updated.
-- Classification is made against the state before the insert (same snapshot);
-- "written" is the number of rows the insert actually returned.
-- Returns one row: rows_in_batch, inserted, updated, unchanged, written, examples.
-- Parameters: %(batch_id)s.
-- =============================================================================

WITH src AS (
    SELECT DISTINCT ship_mode AS ship_mode_name
    FROM staging.stg_sales_clean
    WHERE batch_id = %(batch_id)s
), classified AS (
    SELECT s.ship_mode_name,
           CASE WHEN d.ship_mode_key IS NULL THEN 'insert' ELSE 'unchanged' END AS action
    FROM src AS s
    LEFT JOIN warehouse.dim_ship_mode AS d ON d.ship_mode_name = s.ship_mode_name
), written AS (
    INSERT INTO warehouse.dim_ship_mode (ship_mode_name)
    SELECT ship_mode_name FROM classified WHERE action = 'insert'
    ON CONFLICT (ship_mode_name) DO NOTHING
    RETURNING ship_mode_name
)
SELECT (SELECT count(*) FROM classified)::bigint                              AS rows_in_batch,
       (SELECT count(*) FROM classified WHERE action = 'insert')::bigint      AS inserted,
       0::bigint                                                              AS updated,
       (SELECT count(*) FROM classified WHERE action = 'unchanged')::bigint   AS unchanged,
       (SELECT count(*) FROM written)::bigint                                 AS written,
       COALESCE((SELECT jsonb_agg(ship_mode_name ORDER BY ship_mode_name)
                 FROM (SELECT ship_mode_name FROM classified WHERE action = 'insert'
                       ORDER BY ship_mode_name LIMIT 10) AS e), '[]'::jsonb)  AS examples;
