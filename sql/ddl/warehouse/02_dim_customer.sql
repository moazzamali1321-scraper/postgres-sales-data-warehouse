-- =============================================================================
-- 02_dim_customer.sql
-- Customer dimension (SCD Type 1).
--
-- Surrogate key: customer_key (identity, GENERATED ALWAYS). -1 is reserved
-- for the "Unknown" member seeded by 07_seed_unknown_members.sql.
-- Business key: customer_id.
-- City/state are NOT customer attributes: location varies per order (DQ-08).
--
-- Safe to re-run: CREATE TABLE IF NOT EXISTS; COMMENT ON overwrites.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS warehouse.dim_customer (
    customer_key   integer      GENERATED ALWAYS AS IDENTITY,
    customer_id    varchar(20)  NOT NULL,
    customer_name  varchar(100) NOT NULL,
    segment        varchar(20)  NOT NULL,
    created_at     timestamptz  NOT NULL DEFAULT now(),
    updated_at     timestamptz  NOT NULL DEFAULT now(),

    CONSTRAINT pk_dim_customer PRIMARY KEY (customer_key),
    CONSTRAINT uq_dim_customer_customer_id UNIQUE (customer_id),
    CONSTRAINT ck_dim_customer_key CHECK (customer_key = -1 OR customer_key > 0),
    CONSTRAINT ck_dim_customer_segment CHECK (
        segment IN ('Consumer', 'Corporate', 'Home Office', 'Unknown')
    )
);

COMMENT ON TABLE warehouse.dim_customer IS
    'Customer dimension (SCD Type 1). One row per customer_id; -1 = Unknown member.';
COMMENT ON COLUMN warehouse.dim_customer.customer_key IS 'Surrogate key (identity). -1 is reserved for the Unknown member.';
COMMENT ON COLUMN warehouse.dim_customer.customer_id IS 'Business key from the source, e.g. CG-12520.';
COMMENT ON COLUMN warehouse.dim_customer.customer_name IS 'Customer name.';
COMMENT ON COLUMN warehouse.dim_customer.segment IS 'Consumer, Corporate or Home Office (Unknown for the -1 member).';
COMMENT ON COLUMN warehouse.dim_customer.created_at IS 'Audit: when the row was inserted.';
COMMENT ON COLUMN warehouse.dim_customer.updated_at IS 'Audit: when the row was last changed (maintained by ETL SQL).';

COMMIT;
