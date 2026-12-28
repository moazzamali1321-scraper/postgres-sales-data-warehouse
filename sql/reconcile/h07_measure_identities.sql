-- =============================================================================
-- reconcile/h07_measure_identities.sql  H07 (blocking, decision P6-03)
-- The approved measure definitions hold on every current fact
-- (business_requirements.md §3):
--   gross_sales_amount = ROUND(sales_amount / (1 - discount_rate), 4)
--   gross_sales_amount - discount_amount = sales_amount
--   sales_amount - cost_amount = profit_amount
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
, chk AS (
    SELECT f.source_row_id,
           f.gross_sales_amount IS DISTINCT FROM ROUND(f.sales_amount / NULLIF(1 - f.discount_rate, 0), 4) AS gross,
           (f.gross_sales_amount - f.discount_amount) IS DISTINCT FROM f.sales_amount AS discount,
           (f.sales_amount - f.cost_amount) IS DISTINCT FROM f.profit_amount AS cost
    FROM facts AS f
), bad AS (
    SELECT * FROM chk WHERE gross OR discount OR cost
)
SELECT (SELECT count(*) FROM bad)::bigint AS affected_count,
       jsonb_build_object(
           'gross_formula', (SELECT count(*) FROM bad WHERE gross),
           'gross_minus_discount_equals_sales', (SELECT count(*) FROM bad WHERE discount),
           'sales_minus_cost_equals_profit', (SELECT count(*) FROM bad WHERE cost),
           'example_row_ids', COALESCE((SELECT jsonb_agg(source_row_id ORDER BY source_row_id)
                                        FROM (SELECT source_row_id FROM bad ORDER BY source_row_id LIMIT 10) AS e),
                                       '[]'::jsonb)
       ) AS details;
