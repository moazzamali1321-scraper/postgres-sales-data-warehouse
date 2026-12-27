-- =============================================================================
-- load/10_describe_batch.sql  (decision P5-07)
-- Facts about one requested batch, used only to explain a refusal of
-- --batch-id N (not found, other source, not SUCCESS, already loaded).
-- Read-only. Parameters: %(batch_id)s.
-- =============================================================================

SELECT b.batch_id,
       b.source_name,
       b.status,
       b.rows_valid,
       EXISTS (SELECT 1 FROM audit.load_log AS l
               WHERE l.batch_id = b.batch_id AND l.status = 'SUCCESS') AS loaded
FROM audit.batch_log AS b
WHERE b.batch_id = %(batch_id)s;
