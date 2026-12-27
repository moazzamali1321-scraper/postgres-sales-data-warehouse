-- =============================================================================
-- load/02_admission_state.sql  S3 (decisions P5-07, P5-16)
-- One statement, one snapshot: every batch of the source that is RUNNING, or
-- SUCCESS and not yet loaded, with its position relative to the watermark.
-- Python (load_log.resolve_request) decides from these rows alone:
--   any row at or below the watermark -> refuse (anomaly, exit 3);
--   lowest row above the watermark RUNNING -> refuse (exit 3);
--   lowest row SUCCESS -> load it; no rows -> nothing to load (exit 0).
-- Read-only. Parameters: %(source_name)s.
-- =============================================================================

WITH wm AS (
    SELECT COALESCE(last_loaded_batch_id, 0) AS w
    FROM audit.watermark
    WHERE source_name = %(source_name)s
)
SELECT b.batch_id,
       b.status,
       b.started_at,
       (b.batch_id <= wm.w) AS at_or_below_watermark
FROM audit.batch_log AS b
CROSS JOIN wm
WHERE b.source_name = %(source_name)s
  AND (b.status = 'RUNNING'
       OR (b.status = 'SUCCESS'
           AND NOT EXISTS (SELECT 1 FROM audit.load_log AS l
                           WHERE l.batch_id = b.batch_id AND l.status = 'SUCCESS')))
ORDER BY b.batch_id;
