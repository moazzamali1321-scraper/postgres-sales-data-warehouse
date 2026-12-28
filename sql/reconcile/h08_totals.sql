-- =============================================================================
-- reconcile/h08_totals.sql  H08 (info, decision P6-03)
-- Totals of the current facts in scope, plus scope counts. Always PASS.
-- affected_count = current facts in scope.
--
-- Scope (identical in every reconcile script):
--   loaded   = batches of the source with at least one SUCCESS load (normal
--              or reprocess) in audit.load_log;
--   facts    = facts whose batch_id belongs to the source, or is NULL;
--   eligible = DISTINCT source_row_id over the clean rows of loaded batches,
--              so earlier versions of a Row ID are never counted as missing.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(source_name)s (run by src/etl/reconcile_warehouse.py).
-- =============================================================================

WITH loaded AS (
    SELECT b.batch_id
    FROM audit.batch_log AS b
    WHERE b.source_name = %(source_name)s
      AND EXISTS (SELECT 1 FROM audit.load_log AS l WHERE l.batch_id = b.batch_id AND l.status = 'SUCCESS')
), facts AS (
    SELECT f.*
    FROM warehouse.fact_sales AS f
    WHERE f.batch_id IS NULL
       OR f.batch_id IN (SELECT batch_id FROM audit.batch_log WHERE source_name = %(source_name)s)
), eligible AS (
    SELECT DISTINCT c.source_row_id
    FROM staging.stg_sales_clean AS c
    WHERE c.batch_id IN (SELECT batch_id FROM loaded)
)
SELECT (SELECT count(*) FROM facts)::bigint AS affected_count,
       jsonb_build_object(
           'loaded_batches', (SELECT count(*) FROM loaded),
           'eligible_row_ids', (SELECT count(*) FROM eligible),
           'facts', count(*),
           'facts_out_of_scope', (SELECT count(*) FROM warehouse.fact_sales) - count(*),
           'orders', count(DISTINCT order_id),
           'sales', COALESCE(sum(sales_amount), 0),
           'profit', COALESCE(sum(profit_amount), 0),
           'quantity', COALESCE(sum(quantity), 0),
           'gross_sales', COALESCE(sum(gross_sales_amount), 0),
           'discount', COALESCE(sum(discount_amount), 0),
           'cost', COALESCE(sum(cost_amount), 0),
           'average_order_value', ROUND(sum(sales_amount) / NULLIF(count(DISTINCT order_id), 0), 2)
       ) AS details
FROM facts;
