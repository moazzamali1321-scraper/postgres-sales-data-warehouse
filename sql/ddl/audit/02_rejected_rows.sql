-- =============================================================================
-- audit/02_rejected_rows.sql
-- One row per failed row-level rule (R01..R13) per staged record.
-- Created after staging.stg_sales_raw because every rejection references the
-- raw record it belongs to (the full raw record is obtained by joining to it).
--
-- UNIQUE ... NULLS NOT DISTINCT needs PostgreSQL 15+ (Phase 4 decision V5).
-- Safe to re-run: CREATE TABLE IF NOT EXISTS; COMMENT ON overwrites.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS audit.rejected_rows (
    rejected_row_id   bigint        GENERATED ALWAYS AS IDENTITY,
    batch_id          bigint        NOT NULL,
    source_record_no  integer       NOT NULL,
    rule_code         varchar(10)   NOT NULL,
    column_name       varchar(50),
    raw_value         text,
    message           text          NOT NULL,
    rejected_at       timestamptz   NOT NULL DEFAULT now(),

    CONSTRAINT pk_rejected_rows PRIMARY KEY (rejected_row_id),
    CONSTRAINT ck_rejected_rows_key CHECK (rejected_row_id > 0),
    CONSTRAINT ck_rejected_rows_rule_code CHECK (rule_code ~ '^R[0-9]{2}$'),
    CONSTRAINT uq_rejected_rows_rule UNIQUE NULLS NOT DISTINCT (batch_id, source_record_no, rule_code, column_name),
    CONSTRAINT fk_rejected_rows_raw FOREIGN KEY (batch_id, source_record_no)
        REFERENCES staging.stg_sales_raw (batch_id, source_record_no)
);

COMMENT ON TABLE audit.rejected_rows IS 'Row-level rule failures (R01..R13); one row per failed rule per record.';
COMMENT ON COLUMN audit.rejected_rows.rejected_row_id IS 'Surrogate key (identity).';
COMMENT ON COLUMN audit.rejected_rows.batch_id IS 'Batch of the rejected record.';
COMMENT ON COLUMN audit.rejected_rows.source_record_no IS 'Rejected record (FK with batch_id to staging.stg_sales_raw).';
COMMENT ON COLUMN audit.rejected_rows.rule_code IS 'Rule that failed, R01..R13.';
COMMENT ON COLUMN audit.rejected_rows.column_name IS 'Column that failed, or NULL for record-level rules.';
COMMENT ON COLUMN audit.rejected_rows.raw_value IS 'Offending decoded field value from raw_record, untrimmed (not the original bytes or quoting).';
COMMENT ON COLUMN audit.rejected_rows.message IS 'Human-readable reason.';
COMMENT ON COLUMN audit.rejected_rows.rejected_at IS 'When the rejection was recorded.';

COMMIT;
