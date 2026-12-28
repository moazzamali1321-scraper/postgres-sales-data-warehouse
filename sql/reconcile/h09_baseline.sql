-- =============================================================================
-- reconcile/h09_baseline.sql  H09 (blocking, only with --expect-baseline, decision P6-03)
-- The current facts in scope reproduce the documented raw-file baseline
-- exactly (business_requirements.md §4; values in src/etl/reconcile_warehouse.py).
-- affected_count = number of metrics that differ.
--
-- Scope (identical in every reconcile script):
--   loaded   = batches of the source with at least one SUCCESS load (normal
--              or reprocess) in audit.load_log;
--   facts    = facts whose batch_id belongs to the source, or is NULL;
--   eligible = DISTINCT source_row_id over the clean rows of loaded batches,
--              so earlier versions of a Row ID are never counted as missing.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(source_name)s, %(rows)s, %(orders)s, %(sales)s, %(profit)s,
--             %(quantity)s, %(gross_sales)s, %(discount)s, %(cost)s, %(average_order_value)s (run by src/etl/reconcile_warehouse.py).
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
, actual AS (
    SELECT count(*)::bigint                                   AS rows,
           count(DISTINCT order_id)::bigint                   AS orders,
           COALESCE(sum(sales_amount), 0)                     AS sales,
           COALESCE(sum(profit_amount), 0)                    AS profit,
           COALESCE(sum(quantity), 0)::bigint                 AS quantity,
           COALESCE(sum(gross_sales_amount), 0)               AS gross_sales,
           COALESCE(sum(discount_amount), 0)                  AS discount,
           COALESCE(sum(cost_amount), 0)                      AS cost,
           ROUND(sum(sales_amount) / NULLIF(count(DISTINCT order_id), 0), 2) AS average_order_value
    FROM facts
), metrics AS (
    SELECT m.metric, m.expected, m.actual
    FROM actual AS a
    CROSS JOIN LATERAL (VALUES
        ('rows',                %(rows)s::numeric,                a.rows::numeric),
        ('orders',              %(orders)s::numeric,              a.orders::numeric),
        ('sales',               %(sales)s::numeric,               a.sales),
        ('profit',              %(profit)s::numeric,              a.profit),
        ('quantity',            %(quantity)s::numeric,            a.quantity::numeric),
        ('gross_sales',         %(gross_sales)s::numeric,         a.gross_sales),
        ('discount',            %(discount)s::numeric,            a.discount),
        ('cost',                %(cost)s::numeric,                a.cost),
        ('average_order_value', %(average_order_value)s::numeric, a.average_order_value)
    ) AS m(metric, expected, actual)
)
SELECT count(*) FILTER (WHERE expected IS DISTINCT FROM actual)::bigint AS affected_count,
       jsonb_build_object(
           'metrics', jsonb_object_agg(metric, jsonb_build_object('expected', expected, 'actual', actual,
                                                                  'match', expected IS NOT DISTINCT FROM actual))
       ) AS details
FROM metrics;
