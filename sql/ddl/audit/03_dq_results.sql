-- =============================================================================
-- audit/03_dq_results.sql
-- Result of every data quality check per batch: file checks F01..F07,
-- row rules R01..R13, batch reconciliation B01..B04, warnings W01..W05 and
-- informational checks I01..I04.
--
-- Rows are written in the batch transaction on success, or by a separate
-- write after rollback on failure, so failed batches keep their results.
-- Safe to re-run: CREATE TABLE IF NOT EXISTS; COMMENT ON overwrites.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS audit.dq_results (
    dq_result_id    bigint         GENERATED ALWAYS AS IDENTITY,
    batch_id        bigint         NOT NULL,
    check_code      varchar(10)    NOT NULL,
    check_name      varchar(200)   NOT NULL,
    severity        varchar(10)    NOT NULL,
    status          varchar(4)     NOT NULL,
    affected_count  bigint         NOT NULL DEFAULT 0,
    details         jsonb,
    checked_at      timestamptz    NOT NULL DEFAULT now(),

    CONSTRAINT pk_dq_results PRIMARY KEY (dq_result_id),
    CONSTRAINT ck_dq_results_key CHECK (dq_result_id > 0),
    CONSTRAINT uq_dq_results_check UNIQUE (batch_id, check_code),
    CONSTRAINT ck_dq_results_check_code CHECK (check_code ~ '^[FRBWI][0-9]{2}$'),
    CONSTRAINT ck_dq_results_severity CHECK (severity IN ('BLOCKING', 'ROW', 'WARNING', 'INFO')),
    CONSTRAINT ck_dq_results_status CHECK (status IN ('PASS', 'FAIL', 'WARN')),
    CONSTRAINT ck_dq_results_affected CHECK (affected_count >= 0),
    CONSTRAINT fk_dq_results_batch FOREIGN KEY (batch_id) REFERENCES audit.batch_log (batch_id)
);

COMMENT ON TABLE audit.dq_results IS 'Data quality check results per batch (F, R, B, W and I checks).';
COMMENT ON COLUMN audit.dq_results.dq_result_id IS 'Surrogate key (identity).';
COMMENT ON COLUMN audit.dq_results.batch_id IS 'FK to audit.batch_log.';
COMMENT ON COLUMN audit.dq_results.check_code IS 'Check code, e.g. F02, R04, B04, W01, I03.';
COMMENT ON COLUMN audit.dq_results.check_name IS 'Check description.';
COMMENT ON COLUMN audit.dq_results.severity IS 'BLOCKING, ROW, WARNING or INFO.';
COMMENT ON COLUMN audit.dq_results.status IS 'PASS, FAIL or WARN.';
COMMENT ON COLUMN audit.dq_results.affected_count IS 'Records, groups or measures affected (meaning depends on the check).';
COMMENT ON COLUMN audit.dq_results.details IS 'Supporting values and up to 20 examples (exact numbers stored as text).';
COMMENT ON COLUMN audit.dq_results.checked_at IS 'When the check ran.';

COMMIT;
