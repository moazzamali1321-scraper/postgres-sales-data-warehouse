-- =============================================================================
-- load/04_upsert_dim_customer.sql  (decision P5-06, Type 1)
-- Insert new customers and overwrite changed attributes of existing ones.
-- In-batch winner per customer_id: latest order_date, then highest
-- source_record_no. The Unknown member (key -1) is never updated; collisions
-- with its business key are blocked earlier by check L03.
-- Classification is made against the state before the upsert (same snapshot);
-- "written" is the number of rows the upsert actually inserted or updated.
-- Returns one row: rows_in_batch, inserted, updated, unchanged, written, examples.
-- Parameters: %(batch_id)s.
-- =============================================================================

WITH src AS (
    SELECT DISTINCT ON (customer_id) customer_id, customer_name, segment
    FROM staging.stg_sales_clean
    WHERE batch_id = %(batch_id)s
    ORDER BY customer_id, order_date DESC, source_record_no DESC
), classified AS (
    SELECT s.customer_id, s.customer_name, s.segment,
           CASE WHEN d.customer_key IS NULL THEN 'insert'
                WHEN d.customer_key = -1 THEN 'unknown'
                WHEN (d.customer_name, d.segment) IS DISTINCT FROM (s.customer_name, s.segment) THEN 'update'
                ELSE 'unchanged' END AS action
    FROM src AS s
    LEFT JOIN warehouse.dim_customer AS d ON d.customer_id = s.customer_id
), written AS (
    INSERT INTO warehouse.dim_customer AS d (customer_id, customer_name, segment)
    SELECT customer_id, customer_name, segment FROM classified WHERE action IN ('insert', 'update')
    ON CONFLICT (customer_id) DO UPDATE
        SET customer_name = EXCLUDED.customer_name,
            segment       = EXCLUDED.segment,
            updated_at    = now()
        WHERE d.customer_key <> -1
          AND (d.customer_name, d.segment) IS DISTINCT FROM (EXCLUDED.customer_name, EXCLUDED.segment)
    RETURNING d.customer_id
)
SELECT (SELECT count(*) FROM classified)::bigint                              AS rows_in_batch,
       (SELECT count(*) FROM classified WHERE action = 'insert')::bigint      AS inserted,
       (SELECT count(*) FROM classified WHERE action = 'update')::bigint      AS updated,
       (SELECT count(*) FROM classified WHERE action = 'unchanged')::bigint   AS unchanged,
       (SELECT count(*) FROM written)::bigint                                 AS written,
       COALESCE((SELECT jsonb_agg(customer_id ORDER BY customer_id)
                 FROM (SELECT customer_id FROM classified WHERE action = 'update'
                       ORDER BY customer_id LIMIT 10) AS e), '[]'::jsonb)     AS examples;
