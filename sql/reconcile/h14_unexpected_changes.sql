-- =============================================================================
-- reconcile/h14_unexpected_changes.sql  H14 (blocking, Phase 8 P8-06)
-- The warehouse has not changed since the trusted baseline of the source,
-- except through successful loads.
--
-- Fingerprint sha256-v1 (PostgreSQL built-in sha256(), canonical jsonb text):
--   one line per row = jsonb_build_array(<values>)::text; lines sorted
--   COLLATE "C", joined with a newline, encoded UTF-8; table digest =
--   hex sha256 of that text (of '' for an empty table). Overall fingerprint
--   = hex sha256 of jsonb_build_object('version', 'sha256-v1', 'tables',
--   <object of table digests>)::text.
--   fact_sales      source_row_id, order_id, order and ship date, customer_id,
--                   product_id, product_name, country, state, city,
--                   postal_code, ship_mode_name, quantity, sales_amount,
--                   discount_rate, profit_amount (business keys resolved
--                   through the dimensions, by key lookup maps)
--   dim_customer    customer_id, customer_name, segment       (key <> -1)
--   dim_product     product_id, product_name, category, sub_category
--   dim_location    country, region, state, city, postal_code
--   dim_ship_mode   ship_mode_name
--   dim_date        every column except the timestamps        (load-invariant)
--   unknown_members every column of each key -1 row but the timestamps
--                                                             (load-invariant)
--   Excluded: surrogate keys, batch_id (decision D5), created_at/updated_at,
--   generated measures (gross_sales_amount, discount_amount, cost_amount).
--
-- Trusted baseline = the latest audit.quality_baseline row of the source
-- (effective_snapshot_at DESC, baseline_id DESC). An open detection = a
-- recorded run of the source whose H14 failed after that baseline. "Loads
-- since" = more SUCCESS loads (all sources) than the baseline recorded.
-- Outcomes, first match wins:
--   no_trusted_baseline            PASS  no baseline for the source
--   version_changed                PASS  baseline uses another fingerprint version
--   invariant_changed              FAIL  dim_date or Unknown digests differ
--   unresolved_detection           FAIL  open detection and loads since
--   unchanged                      PASS  no loads since, fingerprint equal
--   changed_since_trusted_baseline FAIL  no loads since, fingerprint differs
--   loads_since_baseline           PASS  loads since, no open detection
-- A failed result never becomes trusted by itself: only an explicit, audited
-- acceptance (kind 'accepted') resolves it. This script only reads.
-- Known limitations: a change followed by a load before any recorded
-- detection is not detected; a change made and reverted between runs is not
-- detected; forged audit rows (e.g. a fake SUCCESS load) are outside the
-- guarantee.
--
-- Scope (identical in every reconcile script):
--   loaded   = batches of the source with at least one SUCCESS load (normal
--              or reprocess) in audit.load_log;
--   facts    = facts whose batch_id belongs to the source, or is NULL;
--   eligible = DISTINCT source_row_id over the clean rows of loaded batches,
--              so earlier versions of a Row ID are never counted as missing.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(source_name)s (run by src/etl/reconcile_warehouse.py).
-- =============================================================================

WITH loaded AS (
    SELECT b.batch_id
    FROM audit.batch_log AS b
    WHERE b.source_name = %(source_name)s
      AND EXISTS (SELECT 1 FROM audit.load_log AS l WHERE l.batch_id = b.batch_id AND l.status = 'SUCCESS')
), facts AS (
    SELECT f.*
    FROM warehouse.fact_sales AS f
    WHERE f.batch_id IS NULL
       OR f.batch_id IN (SELECT batch_id FROM audit.batch_log WHERE source_name = %(source_name)s)
), eligible AS (
    SELECT DISTINCT c.source_row_id
    FROM staging.stg_sales_clean AS c
    WHERE c.batch_id IN (SELECT batch_id FROM loaded)
)
, key_maps AS (
    -- surrogate key -> business key, built once. Lookups instead of joins keep
    -- the plan independent of table statistics (no join order to get wrong
    -- right after a bulk load); every key exists (foreign keys of fact_sales).
    SELECT (SELECT jsonb_object_agg(d.date_key, d.full_date) FROM warehouse.dim_date AS d) AS dates,
           (SELECT jsonb_object_agg(d.customer_key, jsonb_build_array(d.customer_id))
            FROM warehouse.dim_customer AS d) AS customers,
           (SELECT jsonb_object_agg(d.product_key, jsonb_build_array(d.product_id, d.product_name))
            FROM warehouse.dim_product AS d) AS products,
           (SELECT jsonb_object_agg(d.location_key, jsonb_build_array(d.country, d.state, d.city, d.postal_code))
            FROM warehouse.dim_location AS d) AS locations,
           (SELECT jsonb_object_agg(d.ship_mode_key, jsonb_build_array(d.ship_mode_name))
            FROM warehouse.dim_ship_mode AS d) AS ship_modes
), lines AS (
    SELECT 'fact_sales' AS table_name,
           jsonb_build_array(f.source_row_id, f.order_id,
                             k.dates -> f.order_date_key::text, k.dates -> f.ship_date_key::text,
                             k.customers -> f.customer_key::text -> 0,
                             k.products -> f.product_key::text -> 0, k.products -> f.product_key::text -> 1,
                             k.locations -> f.location_key::text -> 0, k.locations -> f.location_key::text -> 1,
                             k.locations -> f.location_key::text -> 2, k.locations -> f.location_key::text -> 3,
                             k.ship_modes -> f.ship_mode_key::text -> 0,
                             f.quantity, f.sales_amount, f.discount_rate, f.profit_amount)::text
               AS line
    FROM warehouse.fact_sales AS f
    CROSS JOIN key_maps AS k
    UNION ALL
    SELECT 'dim_customer', jsonb_build_array(d.customer_id, d.customer_name, d.segment)::text
    FROM warehouse.dim_customer AS d WHERE d.customer_key <> -1
    UNION ALL
    SELECT 'dim_product', jsonb_build_array(d.product_id, d.product_name, d.category, d.sub_category)::text
    FROM warehouse.dim_product AS d WHERE d.product_key <> -1
    UNION ALL
    SELECT 'dim_location', jsonb_build_array(d.country, d.region, d.state, d.city, d.postal_code)::text
    FROM warehouse.dim_location AS d WHERE d.location_key <> -1
    UNION ALL
    SELECT 'dim_ship_mode', jsonb_build_array(d.ship_mode_name)::text
    FROM warehouse.dim_ship_mode AS d WHERE d.ship_mode_key <> -1
    UNION ALL
    SELECT 'dim_date', jsonb_build_array(d.date_key, d.full_date, d.year, d.quarter, d.month, d.month_name,
                                         d.year_month, d.day_of_month, d.day_of_week, d.day_name, d.iso_year,
                                         d.iso_week, d.is_weekend)::text
    FROM warehouse.dim_date AS d
    UNION ALL
    SELECT 'unknown_members', jsonb_build_array('customer', d.customer_key, d.customer_id, d.customer_name,
                                                d.segment)::text
    FROM warehouse.dim_customer AS d WHERE d.customer_key = -1
    UNION ALL
    SELECT 'unknown_members', jsonb_build_array('product', d.product_key, d.product_id, d.product_name,
                                                d.category, d.sub_category)::text
    FROM warehouse.dim_product AS d WHERE d.product_key = -1
    UNION ALL
    SELECT 'unknown_members', jsonb_build_array('location', d.location_key, d.country, d.region, d.state,
                                                d.city, d.postal_code)::text
    FROM warehouse.dim_location AS d WHERE d.location_key = -1
    UNION ALL
    SELECT 'unknown_members', jsonb_build_array('ship_mode', d.ship_mode_key, d.ship_mode_name)::text
    FROM warehouse.dim_ship_mode AS d WHERE d.ship_mode_key = -1
), digests AS (
    SELECT t.table_name,
           encode(sha256(convert_to(COALESCE(
               (SELECT string_agg(l.line, E'\n' ORDER BY l.line COLLATE "C")
                FROM lines AS l WHERE l.table_name = t.table_name), ''), 'UTF8')), 'hex') AS digest
    FROM (VALUES ('fact_sales'), ('dim_customer'), ('dim_product'), ('dim_location'), ('dim_ship_mode'),
                 ('dim_date'), ('unknown_members')) AS t (table_name)
), observed AS (
    SELECT 'sha256-v1'::text AS version,
           (SELECT jsonb_object_agg(table_name, digest) FROM digests) AS tables
), current_state AS (
    SELECT o.version, o.tables,
           encode(sha256(convert_to(jsonb_build_object('version', o.version, 'tables', o.tables)::text, 'UTF8')),
                  'hex') AS fingerprint,
           (SELECT count(*) FROM audit.load_log AS l WHERE l.status = 'SUCCESS') AS success_load_count,
           (SELECT max(l.load_id) FROM audit.load_log AS l WHERE l.status = 'SUCCESS') AS max_success_load_id
    FROM observed AS o
), baseline AS (
    SELECT b.*
    FROM audit.quality_baseline AS b
    WHERE b.source_name = %(source_name)s
    ORDER BY b.effective_snapshot_at DESC, b.baseline_id DESC
    LIMIT 1
), compared AS (
    SELECT s.*, b.baseline_id, b.kind AS baseline_kind, b.run_id AS baseline_run_id,
           b.effective_snapshot_at AS baseline_snapshot_at, b.fingerprint_version AS baseline_version,
           b.fingerprint AS baseline_fingerprint, b.fingerprint_tables AS baseline_tables,
           b.success_load_count AS baseline_load_count,
           (SELECT count(*) FROM audit.quality_run AS r
            WHERE r.source_name = %(source_name)s AND r.h14_status = 'FAIL'
              AND r.snapshot_started_at > b.effective_snapshot_at) AS open_detections,
           COALESCE((SELECT jsonb_agg(k.key ORDER BY k.key)
                     FROM jsonb_object_keys(s.tables) AS k (key)
                     WHERE b.fingerprint_tables ->> k.key IS DISTINCT FROM s.tables ->> k.key), '[]'::jsonb)
               AS changed_tables,
           (SELECT count(*) FROM (VALUES ('dim_date'), ('unknown_members')) AS i (key)
            WHERE b.fingerprint_tables ->> i.key IS DISTINCT FROM s.tables ->> i.key) AS invariants_changed
    FROM current_state AS s
    LEFT JOIN baseline AS b ON true
), verdict AS (
    SELECT c.*,
           c.success_load_count > c.baseline_load_count AS loads_since,
           CASE WHEN c.baseline_id IS NULL THEN 'no_trusted_baseline'
                WHEN c.baseline_version <> c.version THEN 'version_changed'
                WHEN c.invariants_changed > 0 THEN 'invariant_changed'
                WHEN c.open_detections > 0 AND c.success_load_count > c.baseline_load_count
                    THEN 'unresolved_detection'
                WHEN c.success_load_count <= c.baseline_load_count AND c.fingerprint = c.baseline_fingerprint
                    THEN 'unchanged'
                WHEN c.success_load_count <= c.baseline_load_count THEN 'changed_since_trusted_baseline'
                ELSE 'loads_since_baseline'
           END AS outcome
    FROM compared AS c
)
SELECT (CASE v.outcome
            WHEN 'invariant_changed' THEN v.invariants_changed
            WHEN 'unresolved_detection' THEN v.open_detections
            WHEN 'changed_since_trusted_baseline' THEN GREATEST(jsonb_array_length(v.changed_tables), 1)
            ELSE 0
        END)::bigint AS affected_count,
       jsonb_build_object(
           'outcome', v.outcome,
           'fingerprint', v.fingerprint,
           'fingerprint_version', v.version,
           'fingerprint_tables', v.tables,
           'success_load_count', v.success_load_count,
           'max_success_load_id', v.max_success_load_id,
           'compared_baseline_id', v.baseline_id,
           'baseline', CASE WHEN v.baseline_id IS NOT NULL THEN
                           jsonb_build_object('kind', v.baseline_kind, 'run_id', v.baseline_run_id,
                                              'effective_snapshot_at', v.baseline_snapshot_at,
                                              'fingerprint_version', v.baseline_version,
                                              'success_load_count', v.baseline_load_count)
                       END,
           'changed_tables', CASE WHEN v.baseline_id IS NOT NULL AND v.baseline_version = v.version
                                  THEN v.changed_tables ELSE '[]'::jsonb END,
           'loads_since_baseline', CASE WHEN v.baseline_id IS NOT NULL
                                        THEN v.success_load_count - v.baseline_load_count END,
           'open_detections', COALESCE(v.open_detections, 0)
       ) AS details
FROM verdict AS v;
