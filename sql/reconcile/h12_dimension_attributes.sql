-- =============================================================================
-- reconcile/h12_dimension_attributes.sql  H12 (blocking, Phase 8 P8-03)
-- The Type 1 attributes of every dimension member delivered by the source's
-- loaded batches equal what the loader's own rules leave behind.
--
-- In-batch winner: exactly as sql/load/04-06 pick it, per batch:
--   customer  DISTINCT ON (customer_id)                      -> (customer_name, segment)
--   product   DISTINCT ON (product_id, product_name)         -> (category, sub_category)
--   location  DISTINCT ON (country, state, city, postal_code) -> region
--   ORDER BY <key>, order_date DESC, source_record_no DESC
-- Across loads: every SUCCESS load (normal or reprocess, any source, since the
-- dimensions are shared) overwrites the members of its batch with that
-- batch's winner, whatever the order dates (Type 1). The expected value is
-- the winner of the last SUCCESS load that delivered the member, by load_id.
-- The Unknown member (key -1) is never overwritten and is skipped.
--
-- Concurrency (window-based candidates): loads of one source are serialised
-- by its loader lock, so load_id order is commit order and the check is
-- exact for single-source loads and for sequential multi-source loads.
-- Loads of different sources may run at the same time, and a lower load_id
-- may then commit last. A delivering load of ANOTHER source is therefore also
-- an accepted candidate when its window overlaps the last delivering load's
-- window, each window widened by a fixed safety margin of 2 seconds:
--   window = [started_at, max(finished_at, latest checked_at of its checks)];
--   the end is unknown (open) when finished_at < started_at (rows written
--   before the P7-01 timestamp fix).
-- This reduces concurrency-related false failures, but the margin is NOT a
-- mathematically guaranteed bound: accuracy depends on the margin covering
-- the interval between the recorded load end and the transaction commit.
-- A hand edit to the value of an overlapping candidate is not detected.
--
-- affected_count = members whose stored attributes match no candidate
-- (or that are missing from the dimension).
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
, settings AS (
    SELECT interval '2 seconds' AS margin
), load_windows AS (
    SELECT l.load_id, l.batch_id, l.source_name, l.started_at,
           CASE WHEN l.finished_at < l.started_at THEN NULL
                ELSE GREATEST(l.finished_at,
                              (SELECT max(r.checked_at) FROM audit.load_check_results AS r
                               WHERE r.load_id = l.load_id))
           END AS ended_at
    FROM audit.load_log AS l
    WHERE l.status = 'SUCCESS'
), delivered_batches AS (
    SELECT DISTINCT w.batch_id FROM load_windows AS w
), batch_winners AS (
    SELECT 'customer' AS dimension, c.batch_id, jsonb_build_array(c.customer_id) AS member,
           jsonb_build_array(c.customer_name, c.segment) AS attrs
    FROM (SELECT DISTINCT ON (s.batch_id, s.customer_id) s.batch_id, s.customer_id, s.customer_name, s.segment
          FROM staging.stg_sales_clean AS s
          WHERE s.batch_id IN (SELECT batch_id FROM delivered_batches)
          ORDER BY s.batch_id, s.customer_id, s.order_date DESC, s.source_record_no DESC) AS c
    UNION ALL
    SELECT 'product', p.batch_id, jsonb_build_array(p.product_id, p.product_name),
           jsonb_build_array(p.category, p.sub_category)
    FROM (SELECT DISTINCT ON (s.batch_id, s.product_id, s.product_name)
                 s.batch_id, s.product_id, s.product_name, s.category, s.sub_category
          FROM staging.stg_sales_clean AS s
          WHERE s.batch_id IN (SELECT batch_id FROM delivered_batches)
          ORDER BY s.batch_id, s.product_id, s.product_name, s.order_date DESC, s.source_record_no DESC) AS p
    UNION ALL
    SELECT 'location', g.batch_id, jsonb_build_array(g.country, g.state, g.city, g.postal_code),
           jsonb_build_array(g.region)
    FROM (SELECT DISTINCT ON (s.batch_id, s.country, s.state, s.city, s.postal_code)
                 s.batch_id, s.country, s.state, s.city, s.postal_code, s.region
          FROM staging.stg_sales_clean AS s
          WHERE s.batch_id IN (SELECT batch_id FROM delivered_batches)
          ORDER BY s.batch_id, s.country, s.state, s.city, s.postal_code, s.order_date DESC,
                   s.source_record_no DESC) AS g
), deliveries AS (
    SELECT bw.dimension, bw.member, bw.attrs, w.load_id, w.source_name, w.started_at, w.ended_at,
           bool_or(bw.batch_id IN (SELECT batch_id FROM loaded)) OVER member_loads AS in_scope,
           first_value(w.load_id) OVER latest_first AS last_load_id,
           first_value(bw.attrs) OVER latest_first AS last_attrs,
           first_value(w.source_name) OVER latest_first AS last_source_name,
           first_value(w.started_at) OVER latest_first AS last_started_at,
           first_value(w.ended_at) OVER latest_first AS last_ended_at
    FROM batch_winners AS bw
    JOIN load_windows AS w ON w.batch_id = bw.batch_id
    WINDOW member_loads AS (PARTITION BY bw.dimension, bw.member),
           latest_first AS (PARTITION BY bw.dimension, bw.member ORDER BY w.load_id DESC)
), candidates AS (
    SELECT d.*
    FROM deliveries AS d
    CROSS JOIN settings AS t
    WHERE d.in_scope
      AND (d.load_id = d.last_load_id
           OR (d.source_name <> d.last_source_name
               AND d.started_at <= COALESCE(d.last_ended_at, 'infinity'::timestamptz) + t.margin
               AND d.last_started_at <= COALESCE(d.ended_at, 'infinity'::timestamptz) + t.margin))
), stored AS (
    SELECT 'customer' AS dimension, jsonb_build_array(d.customer_id) AS member,
           jsonb_build_array(d.customer_name, d.segment) AS attrs, d.customer_key = -1 AS is_unknown
    FROM warehouse.dim_customer AS d
    UNION ALL
    SELECT 'product', jsonb_build_array(d.product_id, d.product_name), jsonb_build_array(d.category, d.sub_category),
           d.product_key = -1
    FROM warehouse.dim_product AS d
    UNION ALL
    SELECT 'location', jsonb_build_array(d.country, d.state, d.city, d.postal_code), jsonb_build_array(d.region),
           d.location_key = -1
    FROM warehouse.dim_location AS d
), per_member AS (
    -- Phase 9: hashed lookups. The stored members (a few thousand rows) are matched
    -- with IN (hashed subplans), so the plan no longer depends on the row estimate
    -- of the candidates (a 1-row estimate turned the former LEFT JOIN on jsonb keys
    -- into a nested loop: 14.9 s, Phase 9 audit). Same rules: a member matches when
    -- its stored attributes equal the winner of any candidate load.
    SELECT c.dimension, c.member, c.last_attrs AS expected_attrs, c.last_load_id,
           bool_or((c.dimension, c.member, c.attrs) IN (SELECT st.dimension, st.member, st.attrs FROM stored AS st))
               AS matches_candidate,
           array_agg(c.load_id ORDER BY c.load_id) AS candidate_load_ids
    FROM candidates AS c
    GROUP BY c.dimension, c.member, c.last_attrs, c.last_load_id
), checked AS (
    SELECT m.dimension, m.member, m.expected_attrs, m.last_load_id, m.matches_candidate, m.candidate_load_ids,
           (m.dimension, m.member) NOT IN (SELECT st.dimension, st.member FROM stored AS st) AS missing,
           (m.dimension, m.member) IN (SELECT st.dimension, st.member FROM stored AS st WHERE st.is_unknown)
               AS is_unknown,
           (m.dimension, m.member, m.expected_attrs) IN (SELECT st.dimension, st.member, st.attrs FROM stored AS st)
               AS matches_last
    FROM per_member AS m
), differing AS (
    SELECT d.*,
           (SELECT st.attrs FROM stored AS st WHERE st.dimension = d.dimension AND st.member = d.member)
               AS stored_attrs
    FROM checked AS d
    WHERE NOT d.is_unknown AND (d.missing OR NOT d.matches_candidate)
)
SELECT (SELECT count(*) FROM differing)::bigint AS affected_count,
       jsonb_build_object(
           'margin_seconds', (SELECT extract(epoch FROM margin)::int FROM settings),
           'members_checked', (SELECT count(*) FROM checked WHERE NOT is_unknown),
           'members_differing', (SELECT count(*) FROM differing),
           'missing_members', (SELECT count(*) FROM differing WHERE missing),
           'unknown_members_skipped', (SELECT count(*) FROM checked WHERE is_unknown),
           'resolved_by_concurrency_window', (SELECT count(*) FROM checked
                                              WHERE NOT is_unknown AND matches_candidate AND NOT matches_last),
           'dimensions', (SELECT jsonb_object_agg(k.dimension, jsonb_build_object(
                                     'members_checked', (SELECT count(*) FROM checked AS c
                                                         WHERE c.dimension = k.dimension AND NOT c.is_unknown),
                                     'members_differing', (SELECT count(*) FROM differing AS f
                                                           WHERE f.dimension = k.dimension)))
                          FROM (VALUES ('customer'), ('product'), ('location')) AS k (dimension)),
           'examples', COALESCE((
               SELECT jsonb_agg(jsonb_build_object('dimension', e.dimension, 'member', e.member,
                                                   'stored', e.stored_attrs, 'expected', e.expected_attrs,
                                                   'last_load_id', e.last_load_id,
                                                   'candidate_load_ids', to_jsonb(e.candidate_load_ids))
                                ORDER BY e.dimension, e.member)
               FROM (SELECT * FROM differing ORDER BY dimension, member LIMIT 10) AS e), '[]'::jsonb)
       ) AS details;
