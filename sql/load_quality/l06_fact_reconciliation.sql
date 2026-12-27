-- =============================================================================
-- load_quality/l06_fact_reconciliation.sql  L06 (blocking)
-- Row-level reconciliation of the batch against the warehouse, both ways:
-- expected = clean rows with computed date keys and their business keys;
-- actual   = facts of those row ids joined to the dimensions, reading the
--            dimensions' business keys back.
-- Plus totals: rows, sales, profit, quantity, distinct orders.
-- affected_count = rows only in expected + rows only in actual + mismatched totals.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s.
-- =============================================================================

WITH expected AS (
    SELECT c.source_row_id, c.order_id,
           (EXTRACT(YEAR FROM c.order_date) * 10000 + EXTRACT(MONTH FROM c.order_date) * 100
            + EXTRACT(DAY FROM c.order_date))::integer AS order_date_key,
           (EXTRACT(YEAR FROM c.ship_date) * 10000 + EXTRACT(MONTH FROM c.ship_date) * 100
            + EXTRACT(DAY FROM c.ship_date))::integer  AS ship_date_key,
           c.customer_id, c.product_id, c.product_name,
           c.country, c.state, c.city, c.postal_code, c.ship_mode,
           c.quantity, c.sales, c.discount, c.profit
    FROM staging.stg_sales_clean AS c
    WHERE c.batch_id = %(batch_id)s
), actual AS (
    SELECT f.source_row_id, f.order_id, f.order_date_key, f.ship_date_key,
           dc.customer_id, dp.product_id, dp.product_name,
           dl.country, dl.state, dl.city, dl.postal_code, ds.ship_mode_name,
           f.quantity, f.sales_amount, f.discount_rate, f.profit_amount
    FROM warehouse.fact_sales AS f
    JOIN warehouse.dim_customer  AS dc ON dc.customer_key = f.customer_key
    JOIN warehouse.dim_product   AS dp ON dp.product_key = f.product_key
    JOIN warehouse.dim_location  AS dl ON dl.location_key = f.location_key
    JOIN warehouse.dim_ship_mode AS ds ON ds.ship_mode_key = f.ship_mode_key
    WHERE f.source_row_id IN (SELECT source_row_id FROM expected)
), only_expected AS (
    SELECT * FROM expected EXCEPT SELECT * FROM actual
), only_actual AS (
    SELECT * FROM actual EXCEPT SELECT * FROM expected
), te AS (
    SELECT count(*) AS n, COALESCE(sum(sales), 0) AS sales, COALESCE(sum(profit), 0) AS profit,
           COALESCE(sum(quantity), 0) AS quantity, count(DISTINCT order_id) AS orders
    FROM expected
), ta AS (
    SELECT count(*) AS n, COALESCE(sum(f.sales_amount), 0) AS sales, COALESCE(sum(f.profit_amount), 0) AS profit,
           COALESCE(sum(f.quantity), 0) AS quantity, count(DISTINCT f.order_id) AS orders
    FROM warehouse.fact_sales AS f
    WHERE f.source_row_id IN (SELECT source_row_id FROM expected)
), diff AS (
    SELECT (SELECT count(*) FROM only_expected) AS only_expected,
           (SELECT count(*) FROM only_actual)   AS only_actual
)
SELECT (diff.only_expected + diff.only_actual
        + (te.n <> ta.n)::integer + (te.sales <> ta.sales)::integer + (te.profit <> ta.profit)::integer
        + (te.quantity <> ta.quantity)::integer + (te.orders <> ta.orders)::integer)::bigint AS affected_count,
       jsonb_build_object(
           'rows_only_in_batch', diff.only_expected,
           'rows_only_in_warehouse', diff.only_actual,
           'batch_totals', jsonb_build_object('rows', te.n, 'sales', te.sales, 'profit', te.profit,
                                              'quantity', te.quantity, 'orders', te.orders),
           'warehouse_totals', jsonb_build_object('rows', ta.n, 'sales', ta.sales, 'profit', ta.profit,
                                                  'quantity', ta.quantity, 'orders', ta.orders),
           'example_row_ids', COALESCE((SELECT jsonb_agg(source_row_id ORDER BY source_row_id)
                                        FROM (SELECT source_row_id FROM only_expected
                                              UNION SELECT source_row_id FROM only_actual
                                              ORDER BY source_row_id LIMIT 10) AS e), '[]'::jsonb)
       ) AS details
FROM diff, te, ta;
