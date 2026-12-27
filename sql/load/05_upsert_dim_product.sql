-- =============================================================================
-- load/05_upsert_dim_product.sql  (decision P5-06, Type 1)
-- Business key (product_id, product_name); attributes category, sub_category.
-- In-batch winner per key: latest order_date, then highest source_record_no.
-- The Unknown member (key -1) is never updated; collisions are blocked by L03.
-- Returns one row: rows_in_batch, inserted, updated, unchanged, written, examples.
-- Parameters: %(batch_id)s.
-- =============================================================================

WITH src AS (
    SELECT DISTINCT ON (product_id, product_name) product_id, product_name, category, sub_category
    FROM staging.stg_sales_clean
    WHERE batch_id = %(batch_id)s
    ORDER BY product_id, product_name, order_date DESC, source_record_no DESC
), classified AS (
    SELECT s.product_id, s.product_name, s.category, s.sub_category,
           CASE WHEN d.product_key IS NULL THEN 'insert'
                WHEN d.product_key = -1 THEN 'unknown'
                WHEN (d.category, d.sub_category) IS DISTINCT FROM (s.category, s.sub_category) THEN 'update'
                ELSE 'unchanged' END AS action
    FROM src AS s
    LEFT JOIN warehouse.dim_product AS d
           ON d.product_id = s.product_id AND d.product_name = s.product_name
), written AS (
    INSERT INTO warehouse.dim_product AS d (product_id, product_name, category, sub_category)
    SELECT product_id, product_name, category, sub_category FROM classified WHERE action IN ('insert', 'update')
    ON CONFLICT (product_id, product_name) DO UPDATE
        SET category     = EXCLUDED.category,
            sub_category = EXCLUDED.sub_category,
            updated_at   = now()
        WHERE d.product_key <> -1
          AND (d.category, d.sub_category) IS DISTINCT FROM (EXCLUDED.category, EXCLUDED.sub_category)
    RETURNING d.product_id
)
SELECT (SELECT count(*) FROM classified)::bigint                              AS rows_in_batch,
       (SELECT count(*) FROM classified WHERE action = 'insert')::bigint      AS inserted,
       (SELECT count(*) FROM classified WHERE action = 'update')::bigint      AS updated,
       (SELECT count(*) FROM classified WHERE action = 'unchanged')::bigint   AS unchanged,
       (SELECT count(*) FROM written)::bigint                                 AS written,
       COALESCE((SELECT jsonb_agg(concat_ws(' / ', product_id, product_name) ORDER BY product_id, product_name)
                 FROM (SELECT product_id, product_name FROM classified WHERE action = 'update'
                       ORDER BY product_id, product_name LIMIT 10) AS e), '[]'::jsonb) AS examples;
