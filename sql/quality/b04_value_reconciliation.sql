-- =============================================================================
-- quality/b04_value_reconciliation.sql  B04 (blocking)
-- For the SAME set of valid records (clean rows joined back to their raw rows),
-- totals computed from the typed clean columns must equal totals cast directly
-- from the raw JSON, to the last digit:
--   sales and profit: numeric (unbounded raw cast, never rounded)
--   quantity: bigint
--   Order IDs: equal distinct counts AND identical sets in both directions.
-- No floating-point types are used. COALESCE makes an empty batch compare 0 = 0.
-- affected_count = number of measures that differ (0-4). Totals are stored as
-- text in details so they keep full precision.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s (run by src/etl/validation.py).
-- =============================================================================

WITH valid_rows AS (
    SELECT c.sales, c.profit, c.quantity, c.order_id, r.raw_record
    FROM staging.stg_sales_clean AS c
    JOIN staging.stg_sales_raw AS r
      ON r.batch_id = c.batch_id
     AND r.source_record_no = c.source_record_no
    WHERE c.batch_id = %(batch_id)s
), totals AS (
    SELECT COALESCE(sum(sales), 0)::numeric                          AS clean_sales,
           COALESCE(sum((raw_record ->> 17)::numeric), 0)::numeric   AS raw_sales,
           COALESCE(sum(profit), 0)::numeric                         AS clean_profit,
           COALESCE(sum((raw_record ->> 20)::numeric), 0)::numeric   AS raw_profit,
           COALESCE(sum(quantity::bigint), 0)::bigint                AS clean_quantity,
           COALESCE(sum((raw_record ->> 18)::bigint), 0)::bigint     AS raw_quantity,
           count(DISTINCT order_id)                                  AS clean_orders,
           count(DISTINCT btrim(raw_record ->> 1, E' \t\r\n'))      AS raw_orders
    FROM valid_rows
), order_sets AS (
    SELECT (SELECT count(*) FROM (
                SELECT order_id::text FROM valid_rows
                EXCEPT
                SELECT btrim(raw_record ->> 1, E' \t\r\n') FROM valid_rows) AS a) AS clean_only,
           (SELECT count(*) FROM (
                SELECT btrim(raw_record ->> 1, E' \t\r\n') FROM valid_rows
                EXCEPT
                SELECT order_id::text FROM valid_rows) AS b) AS raw_only
)
SELECT ((CASE WHEN t.clean_sales = t.raw_sales THEN 0 ELSE 1 END)
      + (CASE WHEN t.clean_profit = t.raw_profit THEN 0 ELSE 1 END)
      + (CASE WHEN t.clean_quantity = t.raw_quantity THEN 0 ELSE 1 END)
      + (CASE WHEN t.clean_orders = t.raw_orders AND o.clean_only = 0 AND o.raw_only = 0 THEN 0 ELSE 1 END)
       )::bigint AS affected_count,
       jsonb_build_object(
           'sales_match', t.clean_sales = t.raw_sales,
           'clean_sales', t.clean_sales::text,
           'raw_sales', t.raw_sales::text,
           'profit_match', t.clean_profit = t.raw_profit,
           'clean_profit', t.clean_profit::text,
           'raw_profit', t.raw_profit::text,
           'quantity_match', t.clean_quantity = t.raw_quantity,
           'clean_quantity', t.clean_quantity::text,
           'raw_quantity', t.raw_quantity::text,
           'orders_match', t.clean_orders = t.raw_orders AND o.clean_only = 0 AND o.raw_only = 0,
           'clean_distinct_orders', t.clean_orders,
           'raw_distinct_orders', t.raw_orders,
           'orders_only_in_clean', o.clean_only,
           'orders_only_in_raw', o.raw_only
       ) AS details
FROM totals AS t, order_sets AS o;
