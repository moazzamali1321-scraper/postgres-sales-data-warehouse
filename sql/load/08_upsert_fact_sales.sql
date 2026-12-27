-- =============================================================================
-- load/08_upsert_fact_sales.sql  (decisions P5-05, P5-06)
-- Insert new facts and update changed ones from tmp_fact_load.
-- batch_id = the extraction batch that last CHANGED the fact: unchanged facts
-- are not written and keep their earlier batch_id and updated_at.
-- The WHERE guard never lets an older batch overwrite a fact changed by a
-- later batch, and skips rows whose values did not change.
-- Generated columns (gross_sales_amount, discount_amount, cost_amount) are
-- never written. Row count must equal inserted + updated (check L05).
-- Parameters: %(batch_id)s.
-- =============================================================================

INSERT INTO warehouse.fact_sales AS f (
    source_row_id, order_id, order_date_key, ship_date_key, customer_key, product_key, location_key,
    ship_mode_key, quantity, sales_amount, discount_rate, profit_amount, batch_id
)
SELECT t.source_row_id, t.order_id, t.order_date_key, t.ship_date_key, t.customer_key, t.product_key,
       t.location_key, t.ship_mode_key, t.quantity, t.sales_amount, t.discount_rate, t.profit_amount,
       %(batch_id)s::bigint
FROM tmp_fact_load AS t
WHERE t.action IN ('insert', 'update')
ON CONFLICT (source_row_id) DO UPDATE
    SET order_id       = EXCLUDED.order_id,
        order_date_key = EXCLUDED.order_date_key,
        ship_date_key  = EXCLUDED.ship_date_key,
        customer_key   = EXCLUDED.customer_key,
        product_key    = EXCLUDED.product_key,
        location_key   = EXCLUDED.location_key,
        ship_mode_key  = EXCLUDED.ship_mode_key,
        quantity       = EXCLUDED.quantity,
        sales_amount   = EXCLUDED.sales_amount,
        discount_rate  = EXCLUDED.discount_rate,
        profit_amount  = EXCLUDED.profit_amount,
        batch_id       = EXCLUDED.batch_id,
        updated_at     = now()
    WHERE (f.batch_id IS NULL OR f.batch_id <= EXCLUDED.batch_id)
      AND (f.order_id, f.order_date_key, f.ship_date_key, f.customer_key, f.product_key, f.location_key,
           f.ship_mode_key, f.quantity, f.sales_amount, f.discount_rate, f.profit_amount)
          IS DISTINCT FROM
          (EXCLUDED.order_id, EXCLUDED.order_date_key, EXCLUDED.ship_date_key, EXCLUDED.customer_key,
           EXCLUDED.product_key, EXCLUDED.location_key, EXCLUDED.ship_mode_key, EXCLUDED.quantity,
           EXCLUDED.sales_amount, EXCLUDED.discount_rate, EXCLUDED.profit_amount);
