-- =============================================================================
-- transform/04_load_stg_sales_clean.sql
-- Loads the typed, trimmed values of every record that:
--   * has 21 fields (only those appear in the view),
--   * is the last occurrence of its Row ID (earlier ones carry R12), and
--   * has NO rejection of any kind.
-- Postal codes are zero-padded to 5 digits. Values are never rounded: the
-- rules guarantee they fit the column types exactly.
--
-- Parameter: %(batch_id)s (run by src/etl/validation.py). Insert-only.
-- =============================================================================

INSERT INTO staging.stg_sales_clean (
    batch_id, source_record_no, source_row_id, order_id, order_date, ship_date, ship_mode,
    customer_id, customer_name, segment, country, city, state, postal_code, region,
    product_id, category, sub_category, product_name, sales, quantity, discount, profit
)
SELECT v.batch_id, v.source_record_no, v.row_id_int, v.order_id, v.order_date_parsed, v.ship_date_parsed,
       v.ship_mode, v.customer_id, v.customer_name, v.segment, v.country, v.city, v.state, v.postal_code_5,
       v.region, v.product_id, v.category, v.sub_category, v.product_name, v.sales_num, v.quantity_int,
       v.discount_num, v.profit_num
FROM staging.v_stg_sales_raw_fields AS v
WHERE v.batch_id = %(batch_id)s
  AND NOT EXISTS (
      SELECT 1
      FROM audit.rejected_rows AS j
      WHERE j.batch_id = v.batch_id
        AND j.source_record_no = v.source_record_no
  );
