-- =============================================================================
-- reconcile/h10_staging_evidence.sql  H10 (blocking, Phase 8 P8-01)
-- The staging evidence of every loaded batch is intact. H01-H09 treat clean
-- staging as the ground truth, so this check verifies that ground truth.
--
-- Part A - counts, per loaded batch (each failure is named):
--   status            batch_log.status = 'SUCCESS'
--   rows_read         rows_read = rows_staged
--   raw_rows          raw staging rows = rows_staged
--   record_numbers    raw record numbers are exactly 1..n
--   clean_rows        clean staging rows = rows_valid
--   rejected_records  distinct rejected records (rejected_rows) = rows_rejected
--   outcome_partition rows_valid + rows_rejected = rows_staged
--   valid_and_rejected no record is both clean and rejected
-- Part B - row-level rebuild: transform/04 builds every clean row as a
--   projection of staging.v_stg_sales_raw_fields minus the rejected records.
--   That projection is repeated here with the identical column mapping and
--   compared with stg_sales_clean in both directions (Phase 9: one FULL JOIN on
--   the unique record key with a row-wise IS NOT DISTINCT FROM over all 23
--   columns, the same result as the former two EXCEPTs). It detects
--   a changed clean value, an added or removed clean row, a changed raw value
--   and a removed rejection entry (the record then rebuilds as valid).
--   validated_at (extraction metadata) is not compared.
-- Zero clean rows: a SUCCESS batch whose records were all rejected has
--   rows_valid = 0, no clean rows, rejected records = rows_staged (>= 1) and an
--   empty rebuild on both sides, so it passes.
-- Limitations: raw and clean rows changed consistently together cannot be
--   detected without the source file; the check assumes today's transform
--   view is the one that extracted the history.
--
-- Scope (identical in every reconcile script):
--   loaded   = batches of the source with at least one SUCCESS load (normal
--              or reprocess) in audit.load_log;
--   facts    = facts whose batch_id belongs to the source, or is NULL;
--   eligible = DISTINCT source_row_id over the clean rows of loaded batches,
--              so earlier versions of a Row ID are never counted as missing.
-- affected_count = batches with a count failure + distinct records whose
-- rebuilt and stored clean rows differ.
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
, counts AS (
    SELECT b.batch_id, b.status, b.rows_read, b.rows_staged, b.rows_valid, b.rows_rejected,
           r.n AS raw_rows, r.min_no, r.max_no, cl.n AS clean_rows, rj.n AS rejected_records,
           vr.n AS valid_and_rejected
    FROM audit.batch_log AS b
    CROSS JOIN LATERAL (SELECT count(*) AS n, min(x.source_record_no) AS min_no, max(x.source_record_no) AS max_no
                        FROM staging.stg_sales_raw AS x WHERE x.batch_id = b.batch_id) AS r
    CROSS JOIN LATERAL (SELECT count(*) AS n FROM staging.stg_sales_clean AS x WHERE x.batch_id = b.batch_id) AS cl
    CROSS JOIN LATERAL (SELECT count(DISTINCT x.source_record_no) AS n
                        FROM audit.rejected_rows AS x WHERE x.batch_id = b.batch_id) AS rj
    CROSS JOIN LATERAL (SELECT count(*) AS n
                        FROM staging.stg_sales_clean AS x
                        WHERE x.batch_id = b.batch_id
                          AND EXISTS (SELECT 1 FROM audit.rejected_rows AS j
                                      WHERE j.batch_id = x.batch_id
                                        AND j.source_record_no = x.source_record_no)) AS vr
    WHERE b.batch_id IN (SELECT batch_id FROM loaded)
), batch_failures AS (
    SELECT c.*,
           array_remove(ARRAY[
               CASE WHEN c.status IS DISTINCT FROM 'SUCCESS' THEN 'status' END,
               CASE WHEN c.rows_read IS DISTINCT FROM c.rows_staged THEN 'rows_read' END,
               CASE WHEN c.raw_rows IS DISTINCT FROM c.rows_staged THEN 'raw_rows' END,
               CASE WHEN c.raw_rows > 0 AND (c.min_no <> 1 OR c.max_no <> c.raw_rows) THEN 'record_numbers' END,
               CASE WHEN c.clean_rows IS DISTINCT FROM c.rows_valid THEN 'clean_rows' END,
               CASE WHEN c.rejected_records IS DISTINCT FROM c.rows_rejected THEN 'rejected_records' END,
               CASE WHEN c.rows_valid + c.rows_rejected IS DISTINCT FROM c.rows_staged THEN 'outcome_partition' END,
               CASE WHEN c.valid_and_rejected > 0 THEN 'valid_and_rejected' END
           ], NULL) AS failures
    FROM counts AS c
), bad_batches AS (
    SELECT * FROM batch_failures WHERE cardinality(failures) > 0
), rebuilt AS (
    -- identical projection and filter to sql/transform/04_load_stg_sales_clean.sql
    SELECT v.batch_id, v.source_record_no, v.row_id_int, v.order_id, v.order_date_parsed, v.ship_date_parsed,
           v.ship_mode, v.customer_id, v.customer_name, v.segment, v.country, v.city, v.state, v.postal_code_5,
           v.region, v.product_id, v.category, v.sub_category, v.product_name, v.sales_num, v.quantity_int,
           v.discount_num, v.profit_num
    FROM staging.v_stg_sales_raw_fields AS v
    WHERE v.batch_id IN (SELECT batch_id FROM loaded)
      AND NOT EXISTS (
          SELECT 1
          FROM audit.rejected_rows AS j
          WHERE j.batch_id = v.batch_id
            AND j.source_record_no = v.source_record_no
      )
), stored AS (
    -- the columns transform/04 inserts, in the same order
    SELECT s.batch_id, s.source_record_no, s.source_row_id, s.order_id, s.order_date, s.ship_date, s.ship_mode,
           s.customer_id, s.customer_name, s.segment, s.country, s.city, s.state, s.postal_code, s.region,
           s.product_id, s.category, s.sub_category, s.product_name, s.sales, s.quantity, s.discount, s.profit
    FROM staging.stg_sales_clean AS s
    WHERE s.batch_id IN (SELECT batch_id FROM loaded)
), paired AS (
    -- Phase 9: one FULL JOIN on the unique key (batch_id, source_record_no) of both
    -- sides (pk_stg_sales_raw, uq_stg_sales_clean_record) with a row-wise
    -- IS NOT DISTINCT FROM over the same 23 columns in the same order replaces the
    -- two EXCEPTs: the same rows are reported (EXCEPT also compares with "not
    -- distinct" equality), without materialising both wide sides twice. Exact: no
    -- digest is involved.
    SELECT COALESCE(r.batch_id, s.batch_id) AS batch_id,
           COALESCE(r.source_record_no, s.source_record_no) AS source_record_no,
           r.row_id_int, s.source_row_id,
           r.batch_id IS NOT NULL AS in_rebuilt,
           s.batch_id IS NOT NULL AS in_stored,
           COALESCE(
               (r.batch_id, r.source_record_no, r.row_id_int, r.order_id, r.order_date_parsed, r.ship_date_parsed,
                r.ship_mode, r.customer_id, r.customer_name, r.segment, r.country, r.city, r.state, r.postal_code_5,
                r.region, r.product_id, r.category, r.sub_category, r.product_name, r.sales_num, r.quantity_int,
                r.discount_num, r.profit_num)
               IS NOT DISTINCT FROM
               (s.batch_id, s.source_record_no, s.source_row_id, s.order_id, s.order_date, s.ship_date, s.ship_mode,
                s.customer_id, s.customer_name, s.segment, s.country, s.city, s.state, s.postal_code, s.region,
                s.product_id, s.category, s.sub_category, s.product_name, s.sales, s.quantity, s.discount,
                s.profit)
               AND r.batch_id IS NOT NULL AND s.batch_id IS NOT NULL, false) AS same
    FROM rebuilt AS r
    FULL JOIN stored AS s ON s.batch_id = r.batch_id AND s.source_record_no = r.source_record_no
), differing AS (
    SELECT batch_id, source_record_no, row_id_int AS source_row_id, 'rebuilt_not_stored' AS side
    FROM paired
    WHERE in_rebuilt AND NOT same
    UNION ALL
    SELECT batch_id, source_record_no, source_row_id, 'stored_not_rebuilt' AS side
    FROM paired
    WHERE in_stored AND NOT same
), comparison AS (
    SELECT count(*) FILTER (WHERE in_stored) AS clean_rows_checked,
           count(*) FILTER (WHERE NOT same) AS records_differing,
           count(*) FILTER (WHERE in_rebuilt AND NOT same) AS rows_rebuilt_not_stored,
           count(*) FILTER (WHERE in_stored AND NOT same) AS rows_stored_not_rebuilt
    FROM paired
)
SELECT ((SELECT count(*) FROM bad_batches) + (SELECT records_differing FROM comparison))::bigint AS affected_count,
       jsonb_build_object(
           'loaded_batches', (SELECT count(*) FROM loaded),
           'clean_rows_checked', (SELECT clean_rows_checked FROM comparison),
           'batches_with_count_failures', (SELECT count(*) FROM bad_batches),
           'count_failures', COALESCE((
               SELECT jsonb_agg(jsonb_build_object(
                          'batch_id', batch_id, 'failures', to_jsonb(failures), 'status', status,
                          'rows_read', rows_read, 'rows_staged', rows_staged, 'rows_valid', rows_valid,
                          'rows_rejected', rows_rejected, 'raw_rows', raw_rows, 'clean_rows', clean_rows,
                          'rejected_records', rejected_records, 'valid_and_rejected', valid_and_rejected)
                      ORDER BY batch_id)
               FROM (SELECT * FROM bad_batches ORDER BY batch_id LIMIT 10) AS e), '[]'::jsonb),
           'records_differing', (SELECT records_differing FROM comparison),
           'rows_rebuilt_not_stored', (SELECT rows_rebuilt_not_stored FROM comparison),
           'rows_stored_not_rebuilt', (SELECT rows_stored_not_rebuilt FROM comparison),
           'examples', COALESCE((
               SELECT jsonb_agg(jsonb_build_object('batch_id', batch_id, 'source_record_no', source_record_no,
                                                   'source_row_id', source_row_id, 'side', side)
                                ORDER BY batch_id, source_record_no, side)
               FROM (SELECT * FROM differing ORDER BY batch_id, source_record_no, side LIMIT 10) AS e),
               '[]'::jsonb)
       ) AS details;
