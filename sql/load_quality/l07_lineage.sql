-- =============================================================================
-- load_quality/l07_lineage.sql  L07 (blocking, decision P5-05)
-- Lineage of the batch, from tmp_fact_load (now() = this transaction's start):
--   a inserted rows:  fact batch_id = N and created_at = now()
--   b updated rows:   fact batch_id = N and updated_at = now()
--   c unchanged rows: fact keeps its prior batch_id and prior updated_at
--   d coverage:       tmp rows = clean rows, unique, each with a fact
--   e totals:         facts with updated_at = now() = inserted + updated;
--                     facts with batch_id = N = inserted + updated
--                     + unchanged rows whose prior batch_id was N
-- affected_count = sum of all violations.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s.
-- =============================================================================

WITH j AS (
    SELECT t.action, t.source_row_id, t.prior_batch_id, t.prior_updated_at,
           f.sales_key, f.batch_id, f.created_at, f.updated_at
    FROM tmp_fact_load AS t
    LEFT JOIN warehouse.fact_sales AS f ON f.source_row_id = t.source_row_id
), v AS (
    SELECT count(*) FILTER (WHERE action = 'insert'
                              AND NOT (batch_id IS NOT DISTINCT FROM %(batch_id)s::bigint
                                       AND created_at = now()))                         AS a_inserted,
           count(*) FILTER (WHERE action = 'update'
                              AND NOT (batch_id IS NOT DISTINCT FROM %(batch_id)s::bigint
                                       AND updated_at = now()))                         AS b_updated,
           count(*) FILTER (WHERE action = 'unchanged'
                              AND (batch_id IS DISTINCT FROM prior_batch_id
                                   OR updated_at IS DISTINCT FROM prior_updated_at))    AS c_unchanged,
           count(*) FILTER (WHERE sales_key IS NULL)                                    AS d_without_fact,
           count(*) - count(DISTINCT source_row_id)                                     AS d_duplicates,
           count(*)                                                                     AS tmp_rows,
           count(*) FILTER (WHERE action IN ('insert', 'update'))                       AS written,
           count(*) FILTER (WHERE action IN ('insert', 'update')
                               OR (action = 'unchanged'
                                   AND prior_batch_id = %(batch_id)s::bigint))          AS expected_batch_facts
    FROM j
), c AS (
    SELECT count(*) AS n FROM staging.stg_sales_clean WHERE batch_id = %(batch_id)s
), f AS (
    SELECT count(*) FILTER (WHERE updated_at = now())                      AS touched_now,
           count(*) FILTER (WHERE batch_id = %(batch_id)s::bigint)         AS batch_facts
    FROM warehouse.fact_sales
)
SELECT (v.a_inserted + v.b_updated + v.c_unchanged + v.d_without_fact + v.d_duplicates
        + (v.tmp_rows <> c.n)::integer
        + (f.touched_now <> v.written)::integer
        + (f.batch_facts <> v.expected_batch_facts)::integer)::bigint AS affected_count,
       jsonb_build_object(
           'a_inserted_wrong_lineage', v.a_inserted,
           'b_updated_wrong_lineage', v.b_updated,
           'c_unchanged_lineage_changed', v.c_unchanged,
           'd_rows_without_fact', v.d_without_fact,
           'd_duplicate_rows', v.d_duplicates,
           'd_tmp_rows', v.tmp_rows,
           'd_clean_rows', c.n,
           'e_facts_touched_now', f.touched_now,
           'e_expected_touched', v.written,
           'e_facts_with_batch', f.batch_facts,
           'e_expected_with_batch', v.expected_batch_facts
       ) AS details
FROM v, c, f;
