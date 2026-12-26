-- =============================================================================
-- audit/01_batch_log.sql
-- One row per extraction run (batch). Created before any staging table because
-- staging rows reference their batch.
--
-- Lifecycle: RUNNING (committed on its own) -> SUCCESS | FAILED | SKIPPED.
-- rows_inserted / rows_updated / rows_unchanged stay NULL until the fact-load phase.
--
-- Safe to re-run: CREATE TABLE / CREATE INDEX IF NOT EXISTS; COMMENT ON overwrites.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS audit.batch_log (
    batch_id         bigint        GENERATED ALWAYS AS IDENTITY,
    source_name      varchar(50)   NOT NULL,
    source_file      text          NOT NULL,
    file_sha256      char(64),
    file_size_bytes  bigint,
    source_header    jsonb,
    status           varchar(10)   NOT NULL DEFAULT 'RUNNING',
    rows_read        integer,
    rows_staged      integer,
    rows_valid       integer,
    rows_rejected    integer,
    rows_inserted    integer,
    rows_updated     integer,
    rows_unchanged   integer,
    error_message    text,
    started_at       timestamptz   NOT NULL DEFAULT now(),
    finished_at      timestamptz,
    updated_at       timestamptz   NOT NULL DEFAULT now(),

    CONSTRAINT pk_batch_log PRIMARY KEY (batch_id),
    CONSTRAINT ck_batch_log_key CHECK (batch_id > 0),
    CONSTRAINT ck_batch_log_status CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED', 'SKIPPED')),
    CONSTRAINT ck_batch_log_sha256 CHECK (file_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_batch_log_finished CHECK ((status = 'RUNNING') = (finished_at IS NULL)),
    CONSTRAINT ck_batch_log_counts CHECK (
        COALESCE(rows_read, 0) >= 0 AND COALESCE(rows_staged, 0) >= 0
        AND COALESCE(rows_valid, 0) >= 0 AND COALESCE(rows_rejected, 0) >= 0
    )
);

CREATE INDEX IF NOT EXISTS ix_batch_log_sha256_status ON audit.batch_log (file_sha256, status);

COMMENT ON TABLE audit.batch_log IS 'One row per extraction run (batch): source file, checksum, status, row counts, timings.';
COMMENT ON COLUMN audit.batch_log.batch_id IS 'Surrogate key (identity).';
COMMENT ON COLUMN audit.batch_log.source_name IS 'Logical source, e.g. superstore.';
COMMENT ON COLUMN audit.batch_log.source_file IS 'Source file path, relative to the project root when inside it.';
COMMENT ON COLUMN audit.batch_log.file_sha256 IS 'SHA-256 of the source file (lowercase hex); NULL if the file could not be read.';
COMMENT ON COLUMN audit.batch_log.file_size_bytes IS 'Source file size in bytes.';
COMMENT ON COLUMN audit.batch_log.source_header IS 'Header record as found in the file (JSON array).';
COMMENT ON COLUMN audit.batch_log.status IS 'RUNNING, SUCCESS, FAILED or SKIPPED.';
COMMENT ON COLUMN audit.batch_log.rows_read IS 'Data records parsed from the file (independent count, B01).';
COMMENT ON COLUMN audit.batch_log.rows_staged IS 'Records stored in staging.stg_sales_raw.';
COMMENT ON COLUMN audit.batch_log.rows_valid IS 'Records loaded into staging.stg_sales_clean.';
COMMENT ON COLUMN audit.batch_log.rows_rejected IS 'Distinct records with at least one rejection.';
COMMENT ON COLUMN audit.batch_log.rows_inserted IS 'Fact rows inserted (fact-load phase; NULL until then).';
COMMENT ON COLUMN audit.batch_log.rows_updated IS 'Fact rows updated (fact-load phase; NULL until then).';
COMMENT ON COLUMN audit.batch_log.rows_unchanged IS 'Fact rows unchanged (fact-load phase; NULL until then).';
COMMENT ON COLUMN audit.batch_log.error_message IS 'Failure or skip reason (no secrets).';
COMMENT ON COLUMN audit.batch_log.started_at IS 'When the batch started.';
COMMENT ON COLUMN audit.batch_log.finished_at IS 'When the batch finished (NULL while RUNNING).';
COMMENT ON COLUMN audit.batch_log.updated_at IS 'When the row was last changed.';

COMMIT;
