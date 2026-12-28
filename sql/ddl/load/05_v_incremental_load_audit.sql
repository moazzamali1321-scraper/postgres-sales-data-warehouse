-- =============================================================================
-- load/05_v_incremental_load_audit.sql   (Phase 7, decision P7-02)
-- Read-only consolidated history of incremental loading.
--
-- Grain: one row per extraction batch and warehouse-load attempt.
--   * a batch with no load attempt (SKIPPED or FAILED extraction, or a
--     SUCCESS batch not loaded yet) appears once, with NULL load columns;
--   * a batch loaded more than once (retry after a failure, reprocess)
--     appears once per attempt; the complete attempt history is kept.
-- Check results are aggregated per load (load_check_results) and per batch
-- (dq_results) before the join, so they never multiply rows.
--
-- Everything is derived from the existing audit and staging tables; nothing is
-- stored and no table changes. Rules:
--   load_finished_at   audit.load_log.finished_at only when it is not earlier
--                      than started_at. SUCCESS loads finalised before P7-01
--                      recorded the start of their transaction (earlier than
--                      started_at); for those it is NULL. The raw value stays
--                      in audit.load_log.
--   batch_log.finished_at is not shown: it still records the transaction
--                      start for SUCCESS extractions (outside P7 scope).
--   watermark_advanced true for a SUCCESS non-reprocess load: the conditional
--                      advance (sql/load/09) commits with it and moves the
--                      batch. false for FAILED loads and for reprocesses
--                      (batch and last_order_date stay). NULL while RUNNING
--                      and when there is no load attempt.
--   previous_/new_watermark_batch_id, previous_/new_last_order_date
--                      the watermark before and after the attempt, rebuilt
--                      from the loads of the same source in load_id order
--                      (loads of a source are serialised by the loader lock).
--                      The batch is the highest batch of earlier advancing
--                      loads (strict ascending order); last_order_date is the
--                      latest clean order date of those batches (the same
--                      GREATEST rule as sql/load/09). NULL before the first
--                      load, and the new_ values are NULL while RUNNING.
--   is_current_watermark_load
--                      the load is audit.watermark.last_load_id of its source
--                      NOW (the current watermark pointer). It is not historical:
--                      a row that was the current load turns false once a later
--                      load advances or reprocesses the watermark. Every other
--                      column describes the attempt itself and stays stable.
-- Order rows with ORDER BY source_name, batch_id, load_id.
--
-- Safe to re-run: CREATE OR REPLACE VIEW; COMMENT ON overwrites.
-- =============================================================================

BEGIN;

CREATE OR REPLACE VIEW audit.v_incremental_load_audit AS
WITH batch_order_dates AS (
    SELECT batch_id, max(order_date) AS max_order_date
    FROM staging.stg_sales_clean
    GROUP BY batch_id
),
load_history AS (
    SELECT l.load_id,
           l.source_name,
           l.batch_id,
           (l.status = 'SUCCESS' AND NOT l.reprocess) AS advanced,
           d.max_order_date
    FROM audit.load_log AS l
    LEFT JOIN batch_order_dates AS d ON d.batch_id = l.batch_id
),
load_watermark AS (
    SELECT h.load_id,
           max(h.batch_id) FILTER (WHERE h.advanced) OVER before_load  AS previous_watermark_batch_id,
           max(h.batch_id) FILTER (WHERE h.advanced) OVER through_load AS new_watermark_batch_id,
           max(h.max_order_date) FILTER (WHERE h.advanced) OVER before_load  AS previous_last_order_date,
           max(h.max_order_date) FILTER (WHERE h.advanced) OVER through_load AS new_last_order_date
    FROM load_history AS h
    WINDOW before_load  AS (PARTITION BY h.source_name ORDER BY h.load_id
                            ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING),
           through_load AS (PARTITION BY h.source_name ORDER BY h.load_id
                            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
),
load_checks AS (
    SELECT load_id,
           COALESCE(array_agg(check_code::text ORDER BY check_code) FILTER (WHERE status = 'FAIL'),
                    '{}'::text[]) AS failed_check_codes,
           COALESCE(array_agg(check_code::text ORDER BY check_code) FILTER (WHERE status = 'WARN'),
                    '{}'::text[]) AS warning_check_codes
    FROM audit.load_check_results
    GROUP BY load_id
),
batch_checks AS (
    SELECT batch_id,
           COALESCE(array_agg(DISTINCT check_code::text ORDER BY check_code::text) FILTER (WHERE status = 'FAIL'),
                    '{}'::text[]) AS failed_check_codes,
           COALESCE(array_agg(DISTINCT check_code::text ORDER BY check_code::text) FILTER (WHERE status = 'WARN'),
                    '{}'::text[]) AS warning_check_codes
    FROM audit.dq_results
    GROUP BY batch_id
)
SELECT b.source_name,
       b.batch_id,
       b.status                        AS extraction_status,
       b.source_file,
       b.file_sha256,
       b.started_at                    AS extraction_started_at,
       b.rows_read,
       b.rows_staged,
       b.rows_valid,
       b.rows_rejected,
       bc.failed_check_codes           AS extraction_failed_check_codes,
       bc.warning_check_codes          AS extraction_warning_check_codes,
       b.error_message                 AS extraction_error_message,
       l.load_id,
       l.status                        AS load_status,
       l.reprocess,
       l.started_at                    AS load_started_at,
       CASE WHEN l.finished_at >= l.started_at THEN l.finished_at END AS load_finished_at,
       l.rows_clean,
       l.facts_inserted,
       l.facts_updated,
       l.facts_unchanged,
       l.facts_stale,
       l.dimension_counts,
       lc.failed_check_codes,
       lc.warning_check_codes,
       l.error_message,
       CASE WHEN l.load_id IS NULL OR l.status = 'RUNNING' THEN NULL
            ELSE l.status = 'SUCCESS' AND NOT l.reprocess END                        AS watermark_advanced,
       lw.previous_watermark_batch_id,
       CASE WHEN l.status <> 'RUNNING' THEN lw.new_watermark_batch_id END            AS new_watermark_batch_id,
       lw.previous_last_order_date,
       CASE WHEN l.status <> 'RUNNING' THEN lw.new_last_order_date END               AS new_last_order_date,
       CASE WHEN l.load_id IS NOT NULL
            THEN COALESCE(l.load_id = w.last_load_id, false) END                     AS is_current_watermark_load
FROM audit.batch_log AS b
LEFT JOIN audit.load_log   AS l  ON l.batch_id = b.batch_id
LEFT JOIN load_watermark   AS lw ON lw.load_id = l.load_id
LEFT JOIN load_checks      AS lc ON lc.load_id = l.load_id
LEFT JOIN batch_checks     AS bc ON bc.batch_id = b.batch_id
LEFT JOIN audit.watermark  AS w  ON w.source_name = b.source_name;

COMMENT ON VIEW audit.v_incremental_load_audit IS
    'Incremental-load history (P7-02): one row per extraction batch and load attempt, derived read-only '
    'from batch_log, load_log, load_check_results, dq_results, watermark and stg_sales_clean.';

COMMIT;
