-- =============================================================================
-- reconcile/h13_dimension_provenance.sql  H13 (blocking, Phase 8 P8-04)
-- Every customer, product and location member of the warehouse comes from
-- successfully loaded source data.
--
-- Rules (the dimensions are shared, so support comes from every source):
--   member      = a dimension row other than the Unknown member (key -1);
--                 natural keys as in sql/load/04-06:
--                   customer (customer_id), product (product_id, product_name),
--                   location (country, state, city, postal_code)
--   supported   = its natural key occurs in the clean rows of at least one
--                 batch with a SUCCESS load (normal or reprocess, any source)
--   unsupported = not supported: BLOCKING (affected_count)
--   unused      = supported but referenced by no fact (e.g. after a Row ID
--                 moved to another member): INFORMATION ONLY, in details
-- The Unknown member is skipped: its seed values are guarded by H14's
-- load-invariant digest. Responsibilities kept elsewhere: attribute values
-- (H12), fact references to dimension rows (H06), fact values (H04),
-- staging evidence (H10), watermark (H11). Ship mode is not checked.
-- Because support is global, an unsupported member fails the run of every
-- source.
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
, delivered_batches AS (
    SELECT DISTINCT l.batch_id FROM audit.load_log AS l WHERE l.status = 'SUCCESS'
), delivered AS MATERIALIZED (
    -- Phase 9: the distinct natural keys of every batch with a SUCCESS load, built
    -- once (one scan of the clean rows). The members are then matched against
    -- these small key sets (hashed lookups) instead of probing every staged row;
    -- the rules are unchanged.
    SELECT DISTINCT s.customer_id, s.product_id, s.product_name, s.country, s.state, s.city, s.postal_code
    FROM staging.stg_sales_clean AS s
    WHERE s.batch_id IN (SELECT batch_id FROM delivered_batches)
), supported_customers AS MATERIALIZED (
    SELECT DISTINCT customer_id FROM delivered
), supported_products AS MATERIALIZED (
    SELECT DISTINCT product_id, product_name FROM delivered
), supported_locations AS MATERIALIZED (
    SELECT DISTINCT country, state, city, postal_code FROM delivered
), members AS (
    -- COALESCE: a NULL from IN must never hide an unsupported member
    SELECT 'customer' AS dimension, jsonb_build_array(d.customer_id) AS member,
           COALESCE(d.customer_id IN (SELECT k.customer_id FROM supported_customers AS k), false) AS supported,
           COALESCE(d.customer_key IN (SELECT f.customer_key FROM warehouse.fact_sales AS f), false) AS used
    FROM warehouse.dim_customer AS d
    WHERE d.customer_key <> -1
    UNION ALL
    SELECT 'product', jsonb_build_array(d.product_id, d.product_name),
           COALESCE((d.product_id, d.product_name) IN (SELECT k.product_id, k.product_name
                                                       FROM supported_products AS k), false),
           COALESCE(d.product_key IN (SELECT f.product_key FROM warehouse.fact_sales AS f), false)
    FROM warehouse.dim_product AS d
    WHERE d.product_key <> -1
    UNION ALL
    SELECT 'location', jsonb_build_array(d.country, d.state, d.city, d.postal_code),
           COALESCE((d.country, d.state, d.city, d.postal_code) IN (
               SELECT k.country, k.state, k.city, k.postal_code FROM supported_locations AS k), false),
           COALESCE(d.location_key IN (SELECT f.location_key FROM warehouse.fact_sales AS f), false)
    FROM warehouse.dim_location AS d
    WHERE d.location_key <> -1
)
SELECT (SELECT count(*) FROM members WHERE NOT supported)::bigint AS affected_count,
       jsonb_build_object(
           'members_checked', (SELECT count(*) FROM members),
           'unsupported_members', (SELECT count(*) FROM members WHERE NOT supported),
           'unused_members', (SELECT count(*) FROM members WHERE supported AND NOT used),
           'dimensions', (SELECT jsonb_object_agg(k.dimension, jsonb_build_object(
                                     'members_checked', (SELECT count(*) FROM members AS m
                                                         WHERE m.dimension = k.dimension),
                                     'unsupported', (SELECT count(*) FROM members AS m
                                                     WHERE m.dimension = k.dimension AND NOT m.supported),
                                     'unused', (SELECT count(*) FROM members AS m
                                                WHERE m.dimension = k.dimension AND m.supported AND NOT m.used)))
                          FROM (VALUES ('customer'), ('product'), ('location')) AS k (dimension)),
           'unsupported_examples', COALESCE((
               SELECT jsonb_agg(jsonb_build_object('dimension', e.dimension, 'member', e.member, 'used', e.used)
                                ORDER BY e.dimension, e.member)
               FROM (SELECT * FROM members WHERE NOT supported ORDER BY dimension, member LIMIT 10) AS e),
               '[]'::jsonb),
           'unused_examples', COALESCE((
               SELECT jsonb_agg(jsonb_build_object('dimension', e.dimension, 'member', e.member)
                                ORDER BY e.dimension, e.member)
               FROM (SELECT * FROM members WHERE supported AND NOT used ORDER BY dimension, member LIMIT 10) AS e),
               '[]'::jsonb)
       ) AS details;
