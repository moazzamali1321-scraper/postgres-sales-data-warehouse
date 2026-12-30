-- =============================================================================
-- reconcile/h11_watermark.sql  H11 (blocking, Phase 8 P8-02)
-- The watermark of the source agrees with its successful load history.
--
-- Derived independently from audit.load_log, audit.watermark and
-- staging.stg_sales_clean only (never from audit.v_incremental_load_audit).
-- History of the source: SUCCESS loads; "normal" = SUCCESS and not reprocess.
-- Failed loads never count (their work transaction was rolled back).
-- Expected values:
--   batch           batch of the latest normal SUCCESS load (by load_id)
--   last_load_id    latest SUCCESS load, normal or reprocess (a reprocess
--                   moves the pointer, sql/load/09)
--   last_order_date latest clean order date of the batches with a normal
--                   SUCCESS load (NULL when none, e.g. only zero-clean batches)
-- Invariants (each failure is named; affected_count = failed invariants):
--   W1 successful loads exist, so the watermark row must exist
--   W2 no successful load: no row, or a row whose values are all NULL
--   W3 last_loaded_batch_id = batch of the latest normal SUCCESS load
--   W4 last_load_id = latest SUCCESS load
--   W5 last_order_date = expected last_order_date
--   W6 normal SUCCESS loads, in load_id order, have strictly rising batch IDs
--   W7 every SUCCESS reprocess targets the batch of the latest normal SUCCESS
--      load with a lower load_id (load_log.decide refuses any other batch and
--      sql/load/09 updates only WHERE last_loaded_batch_id = batch)
--   W8 the batch of last_load_id = last_loaded_batch_id
-- W3-W5 are evaluated only when the row exists and loads succeeded (otherwise
-- W1 or W2 applies). W8 never fails alone: while W3 and W4 hold, the pointer
-- names the latest SUCCESS load, so a load of another batch there is a
-- reprocess of a batch other than the latest normal one, which breaks W7.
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
, history AS (
    SELECT l.load_id, l.batch_id, l.reprocess
    FROM audit.load_log AS l
    WHERE l.source_name = %(source_name)s
      AND l.status = 'SUCCESS'
), normal AS (
    SELECT h.load_id, h.batch_id FROM history AS h WHERE NOT h.reprocess
), expected AS (
    SELECT (SELECT count(*) FROM history) AS successful_loads,
           (SELECT count(*) FROM normal) AS normal_loads,
           (SELECT n.batch_id FROM normal AS n ORDER BY n.load_id DESC LIMIT 1) AS batch_id,
           (SELECT max(h.load_id) FROM history AS h) AS load_id,
           (SELECT max(c.order_date)
            FROM staging.stg_sales_clean AS c
            WHERE c.batch_id IN (SELECT n.batch_id FROM normal AS n)) AS last_order_date
), stored AS (
    SELECT w.last_loaded_batch_id, w.last_load_id, w.last_order_date,
           (SELECT l.batch_id FROM audit.load_log AS l WHERE l.load_id = w.last_load_id) AS batch_of_last_load
    FROM audit.watermark AS w
    WHERE w.source_name = %(source_name)s
), state AS (
    SELECT e.successful_loads, e.normal_loads, e.batch_id, e.load_id, e.last_order_date,
           (SELECT count(*) FROM stored) AS watermark_rows,
           s.last_loaded_batch_id, s.last_load_id, s.last_order_date AS stored_last_order_date,
           s.batch_of_last_load
    FROM expected AS e
    LEFT JOIN stored AS s ON true
), order_breaks AS (
    SELECT o.load_id, o.batch_id, o.previous_batch_id
    FROM (SELECT n.load_id, n.batch_id, lag(n.batch_id) OVER (ORDER BY n.load_id) AS previous_batch_id
          FROM normal AS n) AS o
    WHERE o.batch_id <= o.previous_batch_id
), reprocess_targets AS (
    SELECT h.load_id, h.batch_id,
           (SELECT n.batch_id FROM normal AS n WHERE n.load_id < h.load_id
            ORDER BY n.load_id DESC LIMIT 1) AS expected_batch_id
    FROM history AS h
    WHERE h.reprocess
), wrong_reprocess AS (
    SELECT * FROM reprocess_targets WHERE batch_id IS DISTINCT FROM expected_batch_id
), verdict AS (
    SELECT st.*,
           array_remove(ARRAY[
               CASE WHEN st.successful_loads > 0 AND st.watermark_rows = 0 THEN 'W1' END,
               CASE WHEN st.successful_loads = 0 AND st.watermark_rows > 0
                         AND (st.last_loaded_batch_id IS NOT NULL OR st.last_load_id IS NOT NULL
                              OR st.stored_last_order_date IS NOT NULL) THEN 'W2' END,
               CASE WHEN st.successful_loads > 0 AND st.watermark_rows > 0
                         AND st.last_loaded_batch_id IS DISTINCT FROM st.batch_id THEN 'W3' END,
               CASE WHEN st.successful_loads > 0 AND st.watermark_rows > 0
                         AND st.last_load_id IS DISTINCT FROM st.load_id THEN 'W4' END,
               CASE WHEN st.successful_loads > 0 AND st.watermark_rows > 0
                         AND st.stored_last_order_date IS DISTINCT FROM st.last_order_date THEN 'W5' END,
               CASE WHEN EXISTS (SELECT 1 FROM order_breaks) THEN 'W6' END,
               CASE WHEN EXISTS (SELECT 1 FROM wrong_reprocess) THEN 'W7' END,
               CASE WHEN st.watermark_rows > 0 AND st.last_load_id IS NOT NULL
                         AND st.batch_of_last_load IS DISTINCT FROM st.last_loaded_batch_id THEN 'W8' END
           ], NULL) AS failed_invariants
    FROM state AS st
)
SELECT cardinality(v.failed_invariants)::bigint AS affected_count,
       jsonb_build_object(
           'failed_invariants', to_jsonb(v.failed_invariants),
           'successful_loads', v.successful_loads,
           'normal_loads', v.normal_loads,
           'reprocess_loads', v.successful_loads - v.normal_loads,
           'watermark_row', v.watermark_rows > 0,
           'expected', jsonb_build_object('last_loaded_batch_id', v.batch_id, 'last_load_id', v.load_id,
                                          'last_order_date', v.last_order_date),
           'stored', CASE WHEN v.watermark_rows > 0 THEN
                         jsonb_build_object('last_loaded_batch_id', v.last_loaded_batch_id,
                                            'last_load_id', v.last_load_id,
                                            'last_order_date', v.stored_last_order_date,
                                            'batch_of_last_load', v.batch_of_last_load)
                     END,
           'order_breaks', COALESCE((
               SELECT jsonb_agg(jsonb_build_object('load_id', load_id, 'batch_id', batch_id,
                                                   'previous_batch_id', previous_batch_id) ORDER BY load_id)
               FROM (SELECT * FROM order_breaks ORDER BY load_id LIMIT 10) AS e), '[]'::jsonb),
           'wrong_reprocess', COALESCE((
               SELECT jsonb_agg(jsonb_build_object('load_id', load_id, 'batch_id', batch_id,
                                                   'expected_batch_id', expected_batch_id) ORDER BY load_id)
               FROM (SELECT * FROM wrong_reprocess ORDER BY load_id LIMIT 10) AS e), '[]'::jsonb)
       ) AS details
FROM verdict AS v;
