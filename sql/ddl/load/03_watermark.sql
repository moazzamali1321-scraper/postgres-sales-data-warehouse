-- =============================================================================
-- audit.watermark: loading position per source (P5-04, P5-07)
-- =============================================================================
-- last_loaded_batch_id enforces strict ascending batch order; last_order_date
-- (MAX order date loaded so far, never moving backwards) is the reference for
-- the late-arriving warning (L08). Both are changed only inside the load
-- transaction, so they can never run ahead of committed facts. The loader
-- creates the row for a source on its first run. Idempotent.

BEGIN;

CREATE TABLE IF NOT EXISTS audit.watermark (
    source_name           varchar(50)   NOT NULL,
    last_loaded_batch_id  bigint,
    last_load_id          bigint,
    last_order_date       date,
    updated_at            timestamptz   NOT NULL DEFAULT now(),
    CONSTRAINT pk_watermark PRIMARY KEY (source_name),
    CONSTRAINT ck_watermark_ids CHECK ((last_loaded_batch_id IS NULL) = (last_load_id IS NULL)),
    CONSTRAINT fk_watermark_batch FOREIGN KEY (last_loaded_batch_id) REFERENCES audit.batch_log (batch_id),
    CONSTRAINT fk_watermark_load FOREIGN KEY (last_load_id) REFERENCES audit.load_log (load_id)
);

COMMENT ON TABLE audit.watermark IS 'Warehouse-loading position per source (strict batch order and late-arriving reference).';
COMMENT ON COLUMN audit.watermark.source_name IS 'Source system, e.g. superstore.';
COMMENT ON COLUMN audit.watermark.last_loaded_batch_id IS 'Highest extraction batch loaded successfully; later batches load strictly above it.';
COMMENT ON COLUMN audit.watermark.last_load_id IS 'The load that last advanced or reprocessed the watermark.';
COMMENT ON COLUMN audit.watermark.last_order_date IS 'Latest order date loaded so far (never moves backwards); reference for late-arriving rows.';
COMMENT ON COLUMN audit.watermark.updated_at IS 'When the row last changed.';

COMMIT;
