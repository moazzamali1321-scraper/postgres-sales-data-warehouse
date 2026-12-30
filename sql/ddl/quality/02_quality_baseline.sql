-- =============================================================================
-- audit.quality_baseline: trusted warehouse fingerprints (Phase 8, P8-06, D3)
-- =============================================================================
-- Insert-only history of trusted fingerprints, per source. H14 compares the
-- current fingerprint with the latest row of the source, ordered by
-- effective_snapshot_at, then baseline_id.
--   automatic: added by `reconcile_warehouse --record` for a run that passed
--              every check (exit 0, so H14 passed too);
--   accepted : added only by the explicit acceptance command for a run whose
--              H14 failed, with a reason and the accepting user.
-- A failed fingerprint can never become trusted automatically: the composite
-- foreign key copies passed and h14_status from the run, and
-- ck_quality_baseline_kind_run allows 'automatic' only for a passed run and
-- 'accepted' only for a run whose H14 failed.
-- The composite foreign key also guarantees that every copied value
-- (source, snapshot time, fingerprint, digests, load count) equals the run's.
-- Idempotent: safe to run repeatedly.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS audit.quality_baseline (
    baseline_id            bigint        GENERATED ALWAYS AS IDENTITY,
    source_name            varchar(50)   NOT NULL,
    run_id                 bigint        NOT NULL,
    kind                   varchar(10)   NOT NULL,
    effective_snapshot_at  timestamptz   NOT NULL,
    fingerprint_version    varchar(20)   NOT NULL,
    fingerprint            varchar(64)   NOT NULL,
    fingerprint_tables     jsonb         NOT NULL,
    success_load_count     bigint        NOT NULL,
    run_passed             boolean       NOT NULL,
    run_h14_status         varchar(4)    NOT NULL,
    accepted_by            varchar(100),
    accepted_db_user       varchar(100),
    reason                 text,
    accepted_at            timestamptz,
    created_at             timestamptz   NOT NULL DEFAULT now(),
    CONSTRAINT pk_quality_baseline PRIMARY KEY (baseline_id),
    CONSTRAINT ck_quality_baseline_key CHECK (baseline_id > 0),
    CONSTRAINT ck_quality_baseline_kind CHECK (kind IN ('automatic', 'accepted')),
    CONSTRAINT ck_quality_baseline_kind_run CHECK (
        CASE kind
            WHEN 'automatic' THEN run_passed AND run_h14_status = 'PASS'
            ELSE NOT run_passed AND run_h14_status = 'FAIL'
        END
    ),
    CONSTRAINT ck_quality_baseline_acceptance CHECK (
        CASE kind
            WHEN 'accepted' THEN
                btrim(COALESCE(accepted_by, '')) <> '' AND btrim(COALESCE(accepted_db_user, '')) <> ''
                AND btrim(COALESCE(reason, '')) <> '' AND accepted_at IS NOT NULL
            ELSE
                accepted_by IS NULL AND accepted_db_user IS NULL AND reason IS NULL AND accepted_at IS NULL
        END
    ),
    CONSTRAINT fk_quality_baseline_run FOREIGN KEY (
        run_id, source_name, effective_snapshot_at, fingerprint_version, fingerprint,
        fingerprint_tables, success_load_count, run_passed, run_h14_status
    ) REFERENCES audit.quality_run (
        run_id, source_name, snapshot_started_at, fingerprint_version, observed_fingerprint,
        fingerprint_tables, success_load_count, passed, h14_status
    )
);

CREATE INDEX IF NOT EXISTS ix_quality_baseline_source_effective
    ON audit.quality_baseline (source_name, effective_snapshot_at DESC, baseline_id DESC);

COMMENT ON TABLE audit.quality_baseline IS
    'Trusted warehouse fingerprints per source (automatic from passed runs, or explicitly accepted). Insert-only.';
COMMENT ON COLUMN audit.quality_baseline.baseline_id IS 'Surrogate key (identity).';
COMMENT ON COLUMN audit.quality_baseline.source_name IS 'Source whose reconciliation trusts this fingerprint.';
COMMENT ON COLUMN audit.quality_baseline.run_id IS 'Recorded run whose observed fingerprint is trusted (composite FK).';
COMMENT ON COLUMN audit.quality_baseline.kind IS 'automatic (passed run) or accepted (explicit acceptance of a failed H14).';
COMMENT ON COLUMN audit.quality_baseline.effective_snapshot_at IS 'Snapshot time of the run; orders baselines and detections.';
COMMENT ON COLUMN audit.quality_baseline.fingerprint_version IS 'Fingerprint specification of the trusted fingerprint.';
COMMENT ON COLUMN audit.quality_baseline.fingerprint IS 'Trusted SHA-256 warehouse fingerprint (hex).';
COMMENT ON COLUMN audit.quality_baseline.fingerprint_tables IS 'Trusted per-section digests (JSON object).';
COMMENT ON COLUMN audit.quality_baseline.success_load_count IS 'SUCCESS loads (all sources) visible when the run took its snapshot.';
COMMENT ON COLUMN audit.quality_baseline.run_passed IS 'Copy of quality_run.passed (enforced by the composite FK).';
COMMENT ON COLUMN audit.quality_baseline.run_h14_status IS 'Copy of quality_run.h14_status (enforced by the composite FK).';
COMMENT ON COLUMN audit.quality_baseline.accepted_by IS 'Person who accepted the fingerprint (accepted rows only).';
COMMENT ON COLUMN audit.quality_baseline.accepted_db_user IS 'session_user of the acceptance (accepted rows only).';
COMMENT ON COLUMN audit.quality_baseline.reason IS 'Why the changed warehouse state was accepted (accepted rows only).';
COMMENT ON COLUMN audit.quality_baseline.accepted_at IS 'When the acceptance was made (accepted rows only).';
COMMENT ON COLUMN audit.quality_baseline.created_at IS 'When this row was written.';

COMMIT;
