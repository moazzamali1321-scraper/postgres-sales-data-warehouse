-- =============================================================================
-- load_quality/l08_late_arriving.sql  L08 (warning, decision P5-04)
-- Late-arriving rows that were inserted or updated: order_date earlier than
-- the watermark's last_order_date (before this batch) minus the lookback.
-- Unchanged late rows are reported in details only. No watermark = none late.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(last_order_date)s (date or NULL), %(lookback_days)s.
-- =============================================================================

WITH late AS (
    SELECT source_row_id, order_date, action FROM tmp_fact_load WHERE is_late
)
SELECT count(*) FILTER (WHERE action IN ('insert', 'update'))::bigint AS affected_count,
       jsonb_build_object(
           'last_order_date', %(last_order_date)s::date,
           'lookback_days', %(lookback_days)s::integer,
           'late_before', %(last_order_date)s::date - %(lookback_days)s::integer,
           'inserted', count(*) FILTER (WHERE action = 'insert'),
           'updated', count(*) FILTER (WHERE action = 'update'),
           'unchanged', count(*) FILTER (WHERE action = 'unchanged'),
           'oldest_order_date', min(order_date),
           'example_row_ids', COALESCE((SELECT jsonb_agg(source_row_id ORDER BY source_row_id)
                                        FROM (SELECT source_row_id FROM late
                                              WHERE action IN ('insert', 'update')
                                              ORDER BY source_row_id LIMIT 10) AS e), '[]'::jsonb)
       ) AS details
FROM late;
