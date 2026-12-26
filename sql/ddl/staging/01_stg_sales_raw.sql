-- =============================================================================
-- staging/01_stg_sales_raw.sql
-- Landing table: every parsed source record, whatever its shape.
--
-- raw_record holds the record's DECODED field values (Windows-1252 decoded to
-- text by the CSV parser) as a JSON array of strings, in source order, with no
-- trimming or type conversion (empty values kept as ""). It does NOT keep the
-- original bytes, quoting style, doubled quotes or line endings; the source
-- file, identified by batch_log.file_sha256, is the byte-level source of truth.
-- Records with the wrong number of fields (20, 22, 0, 40,000 ...) are kept
-- here and rejected later (R01). field_count is calculated by PostgreSQL.
--
-- Append-only by convention: no project code deletes or truncates these rows.
-- The database does not enforce this (the ETL role owns the table).
-- Safe to re-run: CREATE TABLE IF NOT EXISTS; COMMENT ON overwrites.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS staging.stg_sales_raw (
    batch_id          bigint       NOT NULL,
    source_record_no  integer      NOT NULL,
    source_line_no    integer      NOT NULL,
    raw_record        jsonb        NOT NULL,
    field_count       integer      GENERATED ALWAYS AS (
                          CASE WHEN jsonb_typeof(raw_record) = 'array' THEN jsonb_array_length(raw_record) END
                      ) STORED,
    ingested_at       timestamptz  NOT NULL DEFAULT now(),

    CONSTRAINT pk_stg_sales_raw PRIMARY KEY (batch_id, source_record_no),
    CONSTRAINT ck_stg_sales_raw_is_array CHECK (jsonb_typeof(raw_record) = 'array'),
    CONSTRAINT ck_stg_sales_raw_record_no CHECK (source_record_no > 0),
    CONSTRAINT ck_stg_sales_raw_line_no CHECK (source_line_no > 0),
    CONSTRAINT fk_stg_sales_raw_batch FOREIGN KEY (batch_id) REFERENCES audit.batch_log (batch_id)
);

COMMENT ON TABLE staging.stg_sales_raw IS
    'Every parsed source record of every batch: decoded field values in source order (JSON array of strings); not the original bytes, quoting or line endings.';
COMMENT ON COLUMN staging.stg_sales_raw.batch_id IS 'FK to audit.batch_log.';
COMMENT ON COLUMN staging.stg_sales_raw.source_record_no IS '1-based data record number in file order (header excluded).';
COMMENT ON COLUMN staging.stg_sales_raw.source_line_no IS 'File line on which the record ends.';
COMMENT ON COLUMN staging.stg_sales_raw.raw_record IS 'Decoded fields as a JSON array of strings, untrimmed, in source order.';
COMMENT ON COLUMN staging.stg_sales_raw.field_count IS 'Generated: number of fields in raw_record (21 expected).';
COMMENT ON COLUMN staging.stg_sales_raw.ingested_at IS 'When the record was staged.';

COMMIT;
