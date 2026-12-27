-- =============================================================================
-- load_quality/l05_row_accounting.sql  L05 (blocking)
-- Every clean row got exactly one action, nothing is stale, the fact upsert
-- wrote exactly inserted + updated rows, and every dimension upsert wrote
-- exactly its inserted + updated rows (mismatches counted by Python).
-- affected_count = number of failed conditions + dimension mismatches.
-- Returns one row: (affected_count bigint, details jsonb). Read-only.
-- Parameters: %(batch_id)s, %(fact_rowcount)s, %(dimension_mismatches)s,
--             %(dimension_counts)s (jsonb).
-- =============================================================================

WITH t AS (
    SELECT count(*) FILTER (WHERE action = 'insert')    AS inserted,
           count(*) FILTER (WHERE action = 'update')    AS updated,
           count(*) FILTER (WHERE action = 'unchanged') AS unchanged,
           count(*) FILTER (WHERE action = 'stale')     AS stale,
           count(*)                                     AS total
    FROM tmp_fact_load
), c AS (
    SELECT count(*) AS n FROM staging.stg_sales_clean WHERE batch_id = %(batch_id)s
)
SELECT ((t.inserted + t.updated + t.unchanged + t.stale <> c.n)::integer
        + (t.total <> c.n)::integer
        + (t.stale <> 0)::integer
        + (t.inserted + t.updated <> %(fact_rowcount)s::bigint)::integer
        + %(dimension_mismatches)s::integer)::bigint AS affected_count,
       jsonb_build_object(
           'rows_clean', c.n,
           'inserted', t.inserted,
           'updated', t.updated,
           'unchanged', t.unchanged,
           'stale', t.stale,
           'fact_upsert_rowcount', %(fact_rowcount)s::bigint,
           'dimension_mismatches', %(dimension_mismatches)s::integer,
           'dimensions', %(dimension_counts)s::jsonb
       ) AS details
FROM t, c;
