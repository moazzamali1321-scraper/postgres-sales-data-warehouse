-- =============================================================================
-- audit.load_log: one row per warehouse-load attempt (Phase 5, decision P5-02)
-- =============================================================================
-- A load moves the clean staging rows of ONE successful extraction batch into
-- the warehouse. Extraction status stays in audit.batch_log; load status lives
-- here, so a batch can be retried or reprocessed without touching batch_log.
-- Only a RUNNING load is ever finalised (conditional update in the loader).
-- The partial unique index allows at most one non-reprocess SUCCESS per batch.
-- Idempotent: safe to run repeatedly.

BEGIN;

CREATE TABLE IF NOT EXISTS audit.load_log (
    load_id           bigint        GENERATED ALWAYS AS IDENTITY,
    batch_id          bigint        NOT NULL,
    source_name       varchar(50)   NOT NULL,
    status            varchar(10)   NOT NULL DEFAULT 'RUNNING',
    reprocess         boolean       NOT NULL DEFAULT false,
    rows_clean        integer,
    facts_inserted    integer,
    facts_updated     integer,
    facts_unchanged   integer,
    facts_stale       integer,
    dimension_counts  jsonb,
    error_message     text,
    started_at        timestamptz   NOT NULL DEFAULT now(),
    finished_at       timestamptz,
    updated_at        timestamptz   NOT NULL DEFAULT now(),
    CONSTRAINT pk_load_log PRIMARY KEY (load_id),
    CONSTRAINT ck_load_log_key CHECK (load_id > 0),
    CONSTRAINT ck_load_log_status CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED', 'SKIPPED')),
    CONSTRAINT ck_load_log_finished CHECK ((status = 'RUNNING') = (finished_at IS NULL)),
    CONSTRAINT ck_load_log_counts CHECK (
        COALESCE(rows_clean, 0) >= 0 AND COALESCE(facts_inserted, 0) >= 0
        AND COALESCE(facts_updated, 0) >= 0 AND COALESCE(facts_unchanged, 0) >= 0
        AND COALESCE(facts_stale, 0) >= 0
    ),
    CONSTRAINT ck_load_log_dimension_counts CHECK (
        dimension_counts IS NULL OR jsonb_typeof(dimension_counts) = 'object'
    ),
    CONSTRAINT fk_load_log_batch FOREIGN KEY (batch_id) REFERENCES audit.batch_log (batch_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_load_log_batch_success
    ON audit.load_log (batch_id) WHERE status = 'SUCCESS' AND NOT reprocess;
CREATE INDEX IF NOT EXISTS ix_load_log_source_status ON audit.load_log (source_name, status);

COMMENT ON TABLE audit.load_log IS
    'One row per warehouse-load attempt of one successful extraction batch (Phase 5).';
COMMENT ON COLUMN audit.load_log.load_id IS 'Surrogate key (identity).';
COMMENT ON COLUMN audit.load_log.batch_id IS 'FK to audit.batch_log: the extraction batch whose clean rows were loaded.';
COMMENT ON COLUMN audit.load_log.source_name IS 'Source system, e.g. superstore.';
COMMENT ON COLUMN audit.load_log.status IS 'RUNNING, SUCCESS, FAILED or SKIPPED. Only a RUNNING load is ever finalised.';
COMMENT ON COLUMN audit.load_log.reprocess IS 'True for an explicit --reprocess of the latest loaded batch.';
COMMENT ON COLUMN audit.load_log.rows_clean IS 'Clean staging rows of the batch.';
COMMENT ON COLUMN audit.load_log.facts_inserted IS 'Facts inserted by this load.';
COMMENT ON COLUMN audit.load_log.facts_updated IS 'Facts whose values actually changed.';
COMMENT ON COLUMN audit.load_log.facts_unchanged IS 'Facts already identical (left untouched, lineage kept).';
COMMENT ON COLUMN audit.load_log.facts_stale IS 'Facts last changed by a newer batch (must be 0; check L05).';
COMMENT ON COLUMN audit.load_log.dimension_counts IS 'Inserted/updated/unchanged members per dimension (JSON object).';
COMMENT ON COLUMN audit.load_log.error_message IS 'Failure reason (FAILED only), password removed.';
COMMENT ON COLUMN audit.load_log.started_at IS 'When the load was admitted.';
COMMENT ON COLUMN audit.load_log.finished_at IS 'When the load was finalised (NULL while RUNNING).';
COMMENT ON COLUMN audit.load_log.updated_at IS 'When the row last changed.';

COMMIT;
