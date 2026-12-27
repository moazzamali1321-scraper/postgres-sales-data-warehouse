-- =============================================================================
-- Foreign key fact_sales.batch_id -> audit.batch_log (P5-05, deferred decision D2)
-- =============================================================================
-- The column already exists (Phase 3, nullable). This only adds the deferred
-- foreign key, after audit.batch_log exists, which is why it runs after the
-- Phase 4 ETL DDL and not with the warehouse scripts. Added NOT VALID and then
-- validated, so it also works if facts already exist (NULLs are allowed).
-- Idempotent: the constraint is added only when missing, and validating an
-- already valid constraint does nothing.

BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'fk_fact_sales_batch'
          AND conrelid = 'warehouse.fact_sales'::regclass
    ) THEN
        ALTER TABLE warehouse.fact_sales
            ADD CONSTRAINT fk_fact_sales_batch FOREIGN KEY (batch_id)
            REFERENCES audit.batch_log (batch_id) NOT VALID;
    END IF;
END
$$;

ALTER TABLE warehouse.fact_sales VALIDATE CONSTRAINT fk_fact_sales_batch;

COMMENT ON COLUMN warehouse.fact_sales.batch_id IS
    'Lineage: the extraction batch (audit.batch_log) that last changed this fact; unchanged facts keep their earlier batch.';

COMMIT;
