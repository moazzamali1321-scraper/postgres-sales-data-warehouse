-- =============================================================================
-- audit.load_check_results: result of every warehouse-load check (P5-03)
-- =============================================================================
-- One row per load attempt and check code L01-L10. Kept separate from
-- audit.dq_results because one extraction batch can be loaded more than once
-- (retry after failure, or reprocess). Idempotent.

BEGIN;

CREATE TABLE IF NOT EXISTS audit.load_check_results (
    load_check_id   bigint         GENERATED ALWAYS AS IDENTITY,
    load_id         bigint         NOT NULL,
    check_code      varchar(10)    NOT NULL,
    check_name      varchar(200)   NOT NULL,
    severity        varchar(10)    NOT NULL,
    status          varchar(4)     NOT NULL,
    affected_count  bigint         NOT NULL DEFAULT 0,
    details         jsonb,
    checked_at      timestamptz    NOT NULL DEFAULT now(),
    CONSTRAINT pk_load_check_results PRIMARY KEY (load_check_id),
    CONSTRAINT ck_load_check_results_key CHECK (load_check_id > 0),
    CONSTRAINT uq_load_check_results_check UNIQUE (load_id, check_code),
    CONSTRAINT ck_load_check_results_check_code CHECK (check_code ~ '^L[0-9]{2}$'),
    CONSTRAINT ck_load_check_results_severity CHECK (severity IN ('BLOCKING', 'WARNING', 'INFO')),
    CONSTRAINT ck_load_check_results_status CHECK (status IN ('PASS', 'FAIL', 'WARN')),
    CONSTRAINT ck_load_check_results_affected CHECK (affected_count >= 0),
    CONSTRAINT fk_load_check_results_load FOREIGN KEY (load_id) REFERENCES audit.load_log (load_id)
);

COMMENT ON TABLE audit.load_check_results IS 'Warehouse-load check results per load attempt (L01-L10).';
COMMENT ON COLUMN audit.load_check_results.load_check_id IS 'Surrogate key (identity).';
COMMENT ON COLUMN audit.load_check_results.load_id IS 'FK to audit.load_log.';
COMMENT ON COLUMN audit.load_check_results.check_code IS 'Check code L01-L10.';
COMMENT ON COLUMN audit.load_check_results.check_name IS 'Check description.';
COMMENT ON COLUMN audit.load_check_results.severity IS 'BLOCKING, WARNING or INFO.';
COMMENT ON COLUMN audit.load_check_results.status IS 'PASS, FAIL or WARN.';
COMMENT ON COLUMN audit.load_check_results.affected_count IS 'Rows or measures affected (meaning depends on the check).';
COMMENT ON COLUMN audit.load_check_results.details IS 'Supporting values and up to 20 examples (exact numbers stored as text).';
COMMENT ON COLUMN audit.load_check_results.checked_at IS 'When the check ran.';

COMMIT;
