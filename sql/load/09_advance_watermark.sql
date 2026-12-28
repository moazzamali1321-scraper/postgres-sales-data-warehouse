-- =============================================================================
-- load/09_advance_watermark.sql  (decisions P5-04, P5-07, P5-16)
-- Move the watermark of the source to the loaded batch, inside the work
-- transaction (the row is already locked by S2). Conditional: the caller
-- requires exactly one updated row.
--   normal load: only when the watermark is below the batch;
--                last_order_date = GREATEST(old, batch max) (NULLs ignored).
--   reprocess:   only when the watermark already is this batch; batch and
--                last_order_date stay, last_load_id becomes the reprocess load.
-- updated_at = clock_timestamp() (P7-01): the actual time of the advance.
-- now() would be the start of the work transaction, earlier than the
-- load's started_at. Facts and dimensions keep now() (lineage, L07).
-- Parameters: %(source_name)s, %(batch_id)s, %(load_id)s, %(reprocess)s.
-- =============================================================================

UPDATE audit.watermark
SET last_loaded_batch_id = %(batch_id)s::bigint,
    last_load_id         = %(load_id)s::bigint,
    last_order_date      = CASE
                               WHEN %(reprocess)s::boolean THEN last_order_date
                               ELSE GREATEST(last_order_date,
                                             (SELECT max(order_date) FROM staging.stg_sales_clean
                                              WHERE batch_id = %(batch_id)s::bigint))
                           END,
    updated_at           = clock_timestamp()
WHERE source_name = %(source_name)s
  AND CASE
          WHEN %(reprocess)s::boolean THEN last_loaded_batch_id = %(batch_id)s::bigint
          ELSE COALESCE(last_loaded_batch_id, 0) < %(batch_id)s::bigint
      END;
