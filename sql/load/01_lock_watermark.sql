-- =============================================================================
-- load/01_lock_watermark.sql  S2 (decision P5-16)
-- Lock the watermark row of the source for the rest of the work transaction.
-- Runs only after S1 succeeded. The row is created beforehand by the control
-- connection (INSERT ... ON CONFLICT DO NOTHING), so exactly one row exists.
-- A lock_timeout here (SQLSTATE 55P03) maps to exit code 5.
-- last_order_date is the value BEFORE this batch is applied (late-arriving rule).
-- Parameters: %(source_name)s.
-- =============================================================================

SELECT last_loaded_batch_id, last_order_date
FROM audit.watermark
WHERE source_name = %(source_name)s
FOR UPDATE;
