-- =============================================================================
-- quality/i04_valid_row_totals.sql  I04 (info)
-- Totals of the valid rows, for reconciliation with the source baseline.
-- affected_count = valid rows. Exact totals are stored as text.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s (run by src/etl/validation.py).
-- =============================================================================

SELECT count(*)::bigint AS affected_count,
       jsonb_build_object(
           'valid_rows', count(*),
           'total_sales', COALESCE(sum(sales), 0)::text,
           'total_profit', COALESCE(sum(profit), 0)::text,
           'total_quantity', COALESCE(sum(quantity::bigint), 0)::text,
           'distinct_orders', count(DISTINCT order_id),
           'min_order_date', min(order_date)::text,
           'max_order_date', max(order_date)::text
       ) AS details
FROM staging.stg_sales_clean
WHERE batch_id = %(batch_id)s;
