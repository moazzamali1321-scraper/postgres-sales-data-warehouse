-- =============================================================================
-- quality/03_v_quality_check_history.sql   (Phase 8, P8-07)
-- Read-only history of the recorded reconciliation checks.
--
-- Grain: one row per recorded run (audit.quality_run) and check code in its
-- results (H01-H14, H09 only when the run used --expect-baseline). Runs are
-- never changed or removed, so the complete history stays visible.
--
-- Columns:
--   run-level      run_id, source_name, snapshot_started_at, recorded_at,
--                  expect_baseline, run_passed, exit_code, read_only_verified,
--                  success_load_count, h14_status, h14_outcome,
--                  compared_baseline_id (the baseline H14 compared with)
--   check-level    check_code, check_name, severity, check_status,
--                  affected_count, details (from the run's results JSON)
--   baseline made  baseline_id, baseline_kind ('automatic' or 'accepted'),
--   from this run  accepted_by, accepted_db_user, acceptance_reason,
--                  accepted_at (NULL when the run created no baseline)
--   detection      h14_detection: NULL when H14 passed; for a failed H14
--                  'resolved' once a baseline of the source is effective at
--                  or after the run's snapshot (normally an explicit
--                  acceptance), otherwise 'open'; resolved_by_baseline_id is
--                  that earliest such baseline. This is the rule H14 uses for
--                  open detections (sql/reconcile/h14_unexpected_changes.sql).
-- Everything is derived from audit.quality_run and audit.quality_baseline;
-- nothing is stored. Load history stays in audit.v_incremental_load_audit
-- (Phase 7); this view does not repeat it.
-- Safe to re-run: CREATE OR REPLACE VIEW; COMMENT ON overwrites.
-- =============================================================================

BEGIN;

CREATE OR REPLACE VIEW audit.v_quality_check_history AS
SELECT r.run_id,
       r.source_name,
       r.snapshot_started_at,
       r.recorded_at,
       r.expect_baseline,
       r.passed AS run_passed,
       r.exit_code,
       r.read_only_verified,
       r.success_load_count,
       c.key AS check_code,
       c.value ->> 'name' AS check_name,
       c.value ->> 'severity' AS severity,
       c.value ->> 'status' AS check_status,
       (c.value ->> 'affected_count')::bigint AS affected_count,
       c.value -> 'details' AS details,
       r.h14_status,
       r.h14_outcome,
       r.compared_baseline_id,
       made.baseline_id,
       made.kind AS baseline_kind,
       made.accepted_by,
       made.accepted_db_user,
       made.reason AS acceptance_reason,
       made.accepted_at,
       CASE WHEN r.h14_status = 'FAIL' THEN
                CASE WHEN resolved.baseline_id IS NULL THEN 'open' ELSE 'resolved' END
       END AS h14_detection,
       CASE WHEN r.h14_status = 'FAIL' THEN resolved.baseline_id END AS resolved_by_baseline_id
FROM audit.quality_run AS r
CROSS JOIN LATERAL jsonb_each(r.results) AS c (key, value)
LEFT JOIN LATERAL (
    SELECT b.baseline_id, b.kind, b.accepted_by, b.accepted_db_user, b.reason, b.accepted_at
    FROM audit.quality_baseline AS b
    WHERE b.run_id = r.run_id
    ORDER BY b.baseline_id
    LIMIT 1
) AS made ON true
LEFT JOIN LATERAL (
    SELECT b.baseline_id
    FROM audit.quality_baseline AS b
    WHERE b.source_name = r.source_name
      AND b.effective_snapshot_at >= r.snapshot_started_at
    ORDER BY b.effective_snapshot_at, b.baseline_id
    LIMIT 1
) AS resolved ON true;

COMMENT ON VIEW audit.v_quality_check_history IS
    'Read-only history of recorded reconciliation checks: one row per recorded run and check, with the baseline made from the run and whether a failed H14 detection is open or resolved (Phase 8, P8-07).';

COMMIT;
