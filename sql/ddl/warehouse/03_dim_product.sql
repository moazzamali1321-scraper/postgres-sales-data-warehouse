-- =============================================================================
-- 03_dim_product.sql
-- Product dimension (SCD Type 1), denormalised Category > Sub-Category > Product.
--
-- Surrogate key: product_key (identity, GENERATED ALWAYS). -1 = Unknown member.
-- Business key: (product_id, product_name) - composite, by design.
--   Evidence (docs/source_data.md DQ-04): 32 Product IDs each carry two
--   different product names with different list prices, sold in overlapping
--   periods. They are different products sharing a code, so Product ID alone
--   is NOT unique. Analyse products by product_key, not product_id.
--
-- Safe to re-run: CREATE TABLE IF NOT EXISTS; COMMENT ON overwrites.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS warehouse.dim_product (
    product_key   integer      GENERATED ALWAYS AS IDENTITY,
    product_id    varchar(20)  NOT NULL,
    product_name  varchar(255) NOT NULL,
    category      varchar(30)  NOT NULL,
    sub_category  varchar(30)  NOT NULL,
    created_at    timestamptz  NOT NULL DEFAULT now(),
    updated_at    timestamptz  NOT NULL DEFAULT now(),

    CONSTRAINT pk_dim_product PRIMARY KEY (product_key),
    CONSTRAINT uq_dim_product_id_name UNIQUE (product_id, product_name),
    CONSTRAINT ck_dim_product_key CHECK (product_key = -1 OR product_key > 0),
    CONSTRAINT ck_dim_product_category CHECK (
        category IN ('Furniture', 'Office Supplies', 'Technology', 'Unknown')
    )
);

COMMENT ON TABLE warehouse.dim_product IS
    'Product dimension (SCD Type 1). Business key = (product_id, product_name); -1 = Unknown member.';
COMMENT ON COLUMN warehouse.dim_product.product_key IS 'Surrogate key (identity). -1 is reserved for the Unknown member.';
COMMENT ON COLUMN warehouse.dim_product.product_id IS 'Business key part 1: source Product ID (not unique on its own; see DQ-04).';
COMMENT ON COLUMN warehouse.dim_product.product_name IS 'Business key part 2: source Product Name.';
COMMENT ON COLUMN warehouse.dim_product.category IS 'Furniture, Office Supplies or Technology (Unknown for the -1 member).';
COMMENT ON COLUMN warehouse.dim_product.sub_category IS 'One of 17 source sub-categories.';
COMMENT ON COLUMN warehouse.dim_product.created_at IS 'Audit: when the row was inserted.';
COMMENT ON COLUMN warehouse.dim_product.updated_at IS 'Audit: when the row was last changed (maintained by ETL SQL).';

COMMIT;
