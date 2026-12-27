-- =============================================================================
-- load_quality/l10_warehouse_totals.sql  L10 (info)
-- Warehouse totals after the load (all sources). Always PASS.
-- affected_count = total fact rows.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- No parameters.
-- =============================================================================

SELECT (SELECT count(*) FROM warehouse.fact_sales)::bigint AS affected_count,
       jsonb_build_object(
           'facts', (SELECT count(*) FROM warehouse.fact_sales),
           'sales', (SELECT COALESCE(sum(sales_amount), 0) FROM warehouse.fact_sales),
           'profit', (SELECT COALESCE(sum(profit_amount), 0) FROM warehouse.fact_sales),
           'quantity', (SELECT COALESCE(sum(quantity), 0) FROM warehouse.fact_sales),
           'orders', (SELECT count(DISTINCT order_id) FROM warehouse.fact_sales),
           'customers', (SELECT count(*) FROM warehouse.dim_customer),
           'products', (SELECT count(*) FROM warehouse.dim_product),
           'locations', (SELECT count(*) FROM warehouse.dim_location),
           'ship_modes', (SELECT count(*) FROM warehouse.dim_ship_mode)
       ) AS details;
