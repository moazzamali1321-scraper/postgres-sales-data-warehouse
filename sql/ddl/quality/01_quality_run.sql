-- =============================================================================
-- audit.quality_run: one row per recorded reconciliation run (Phase 8, P8-05)
-- =============================================================================
-- Written only by `reconcile_warehouse --record`, after the read-only
-- reconciliation snapshot has completed, on a separate connection, in one
-- INSERT. Insert-only: the project never updates or removes these rows.
-- Only completed runs are recorded (exit 0 or 3, decision D2), failed runs
-- included.
--
-- results: JSON object keyed by check code, e.g.
--   {"H01": {"name": ..., "severity": ..., "status": ..., "affected_count": ..., "details": {...}}, ...}
-- The H14 entry carries the fingerprint and the load snapshot reference; the
-- dedicated columns below must equal it (CHECK ck_quality_run_h14_values), so
-- columns and JSON can never disagree.
--
-- Load snapshot reference (taken inside the reconciliation snapshot):
--   success_load_count  = number of SUCCESS rows in audit.load_log (all sources)
--   max_success_load_id = highest SUCCESS load_id visible (NULL when none)
--   db_snapshot         = pg_current_snapshot() of the reconciliation snapshot
-- Idempotent: safe to run repeatedly.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS audit.quality_run (
    run_id                bigint        GENERATED ALWAYS AS IDENTITY,
    source_name           varchar(50)   NOT NULL,
    snapshot_started_at   timestamptz   NOT NULL,
    checks_finished_at    timestamptz   NOT NULL,
    recorded_at           timestamptz   NOT NULL DEFAULT now(),
    expect_baseline       boolean       NOT NULL,
    passed                boolean       NOT NULL,
    exit_code             smallint      NOT NULL,
    read_only_verified    boolean       NOT NULL,
    success_load_count    bigint        NOT NULL,
    max_success_load_id   bigint,
    db_snapshot           text          NOT NULL,
    fingerprint_version   varchar(20)   NOT NULL,
    observed_fingerprint  varchar(64)   NOT NULL,
    fingerprint_tables    jsonb         NOT NULL,
    results               jsonb         NOT NULL,
    h14_status            varchar(4)    NOT NULL,
    h14_outcome           varchar(40)   NOT NULL,
    compared_baseline_id  bigint,
    CONSTRAINT pk_quality_run PRIMARY KEY (run_id),
    CONSTRAINT ck_quality_run_key CHECK (run_id > 0),
    CONSTRAINT ck_quality_run_source CHECK (btrim(source_name) <> ''),
    CONSTRAINT ck_quality_run_exit_code CHECK (exit_code IN (0, 3)),
    CONSTRAINT ck_quality_run_passed CHECK (passed = (exit_code = 0) AND (NOT passed OR read_only_verified)),
    CONSTRAINT ck_quality_run_times CHECK (
        checks_finished_at >= snapshot_started_at AND recorded_at >= checks_finished_at
    ),
    CONSTRAINT ck_quality_run_loads CHECK (
        success_load_count >= 0 AND (success_load_count = 0) = (max_success_load_id IS NULL)
    ),
    CONSTRAINT ck_quality_run_snapshot CHECK (db_snapshot ~ '^[0-9]+:[0-9]+:([0-9]+(,[0-9]+)*)?$'),
    CONSTRAINT ck_quality_run_fingerprint CHECK (
        fingerprint_version ~ '^sha256-v[0-9]+$' AND observed_fingerprint ~ '^[0-9a-f]{64}$'
        AND jsonb_typeof(fingerprint_tables) = 'object'
    ),
    CONSTRAINT ck_quality_run_results CHECK (jsonb_typeof(results) = 'object' AND results ? 'H14'),
    CONSTRAINT ck_quality_run_h14 CHECK (
        h14_outcome IN ('no_trusted_baseline', 'invariant_changed', 'unresolved_detection', 'unchanged',
                        'changed_since_trusted_baseline', 'loads_since_baseline', 'version_changed')
        AND h14_status = CASE WHEN h14_outcome IN ('invariant_changed', 'unresolved_detection',
                                                   'changed_since_trusted_baseline')
                              THEN 'FAIL' ELSE 'PASS' END
        AND (h14_status = 'PASS' OR NOT passed)
    ),
    -- IS NOT DISTINCT FROM, not "=": a missing JSON key must fail the check
    -- (a CHECK that evaluates to NULL would pass).
    CONSTRAINT ck_quality_run_h14_values CHECK (
        h14_status IS NOT DISTINCT FROM results #>> '{H14,status}'
        AND h14_outcome IS NOT DISTINCT FROM results #>> '{H14,details,outcome}'
        AND observed_fingerprint IS NOT DISTINCT FROM results #>> '{H14,details,fingerprint}'
        AND fingerprint_version IS NOT DISTINCT FROM results #>> '{H14,details,fingerprint_version}'
        AND fingerprint_tables IS NOT DISTINCT FROM results #> '{H14,details,fingerprint_tables}'
        AND success_load_count IS NOT DISTINCT FROM (results #>> '{H14,details,success_load_count}')::bigint
        AND max_success_load_id IS NOT DISTINCT FROM (results #>> '{H14,details,max_success_load_id}')::bigint
        AND compared_baseline_id IS NOT DISTINCT FROM (results #>> '{H14,details,compared_baseline_id}')::bigint
    ),
    -- Target of the composite foreign key from audit.quality_baseline: a baseline
    -- can only copy the exact values of an existing run.
    CONSTRAINT uq_quality_run_baseline_source UNIQUE (
        run_id, source_name, snapshot_started_at, fingerprint_version, observed_fingerprint,
        fingerprint_tables, success_load_count, passed, h14_status
    )
);

CREATE INDEX IF NOT EXISTS ix_quality_run_source_snapshot
    ON audit.quality_run (source_name, snapshot_started_at DESC);

COMMENT ON TABLE audit.quality_run IS
    'One row per recorded reconciliation run (reconcile_warehouse --record, Phase 8). Insert-only.';
COMMENT ON COLUMN audit.quality_run.run_id IS 'Surrogate key (identity).';
COMMENT ON COLUMN audit.quality_run.source_name IS 'Source reconciled, e.g. superstore.';
COMMENT ON COLUMN audit.quality_run.snapshot_started_at IS 'Start of the read-only reconciliation snapshot (now() inside it).';
COMMENT ON COLUMN audit.quality_run.checks_finished_at IS 'When the last check finished (clock_timestamp() inside the snapshot).';
COMMENT ON COLUMN audit.quality_run.recorded_at IS 'When this row was written (separate transaction after the snapshot).';
COMMENT ON COLUMN audit.quality_run.expect_baseline IS 'True when the run used --expect-baseline (H09).';
COMMENT ON COLUMN audit.quality_run.passed IS 'True when every check passed and the snapshot was verified read-only (exit 0).';
COMMENT ON COLUMN audit.quality_run.exit_code IS 'Reconciliation exit code: 0 passed, 3 a check failed.';
COMMENT ON COLUMN audit.quality_run.read_only_verified IS 'True when the snapshot was never assigned a transaction id.';
COMMENT ON COLUMN audit.quality_run.success_load_count IS 'SUCCESS loads visible in the snapshot, all sources (load snapshot reference).';
COMMENT ON COLUMN audit.quality_run.max_success_load_id IS 'Highest SUCCESS load_id visible in the snapshot, all sources.';
COMMENT ON COLUMN audit.quality_run.db_snapshot IS 'pg_current_snapshot() of the reconciliation snapshot (xmin:xmax:xip).';
COMMENT ON COLUMN audit.quality_run.fingerprint_version IS 'Warehouse fingerprint specification, e.g. sha256-v1.';
COMMENT ON COLUMN audit.quality_run.observed_fingerprint IS 'SHA-256 warehouse content fingerprint observed by this run (hex).';
COMMENT ON COLUMN audit.quality_run.fingerprint_tables IS 'Per-section SHA-256 digests of the fingerprint (JSON object).';
COMMENT ON COLUMN audit.quality_run.results IS 'All check results of the run, keyed by check code (JSON object).';
COMMENT ON COLUMN audit.quality_run.h14_status IS 'H14 status of the run (PASS or FAIL); equals results.H14.status.';
COMMENT ON COLUMN audit.quality_run.h14_outcome IS 'H14 outcome code; equals results.H14.details.outcome.';
COMMENT ON COLUMN audit.quality_run.compared_baseline_id IS 'Trusted baseline H14 compared with (NULL when none).';

COMMIT;
