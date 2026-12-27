-- =============================================================================
-- load/00_lock_extraction_shared.sql  S1 (decision P5-16)
-- First statement of every load work transaction: take the extraction
-- advisory key of the source in SHARED, transaction-level mode, try-only.
-- false = an extraction run holds the key (exclusive, session level), so the
-- loader stops with exit code 5 and writes nothing. While the loader holds it,
-- a new extraction cannot take its exclusive lock (it exits with code 5).
-- Released automatically at commit or rollback.
-- Parameters: %(lock_key)s = src.etl.batch_log.lock_key(source).
-- =============================================================================

SELECT pg_try_advisory_xact_lock_shared(hashtext(%(lock_key)s)) AS locked;
