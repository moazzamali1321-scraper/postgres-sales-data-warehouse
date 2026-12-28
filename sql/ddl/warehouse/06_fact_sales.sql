-- =============================================================================
-- 06_fact_sales.sql
-- Sales fact table. Grain: one row per source order line (source Row ID).
--
-- Surrogate key: sales_key (bigint identity, GENERATED ALWAYS, always > 0;
--   the fact has no Unknown member).
-- Business key: source_row_id (UPSERT conflict target of the Phase 5 load).
-- Degenerate dimension: order_id.
-- Derived measures are STORED generated columns (Phase 3 decision D4/R3), so
-- they can never disagree with the source measures:
--   gross_sales_amount = sales / (1 - discount)        (Sales is net of discount)
--   discount_amount    = gross_sales_amount - sales
--   cost_amount        = sales - profit
-- NULLIF guards the division; ck_fact_sales_discount_rate rejects discount >= 1.
-- batch_id is nullable; its foreign key to audit.batch_log (fk_fact_sales_batch,
-- decision D2) is added by sql/ddl/load/04_fact_sales_batch_fk.sql in Phase 5.
--
-- Safe to re-run: CREATE TABLE / CREATE INDEX IF NOT EXISTS; COMMENT ON overwrites.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS warehouse.fact_sales (
    sales_key           bigint         GENERATED ALWAYS AS IDENTITY,
    source_row_id       integer        NOT NULL,
    order_id            varchar(20)    NOT NULL,
    order_date_key      integer        NOT NULL,
    ship_date_key       integer        NOT NULL,
    customer_key        integer        NOT NULL,
    product_key         integer        NOT NULL,
    location_key        integer        NOT NULL,
    ship_mode_key       smallint       NOT NULL,
    quantity            integer        NOT NULL,
    sales_amount        numeric(12,4)  NOT NULL,
    discount_rate       numeric(5,4)   NOT NULL,
    profit_amount       numeric(12,4)  NOT NULL,
    gross_sales_amount  numeric(14,4)  GENERATED ALWAYS AS (
                            ROUND(sales_amount / NULLIF(1 - discount_rate, 0), 4)
                        ) STORED,
    discount_amount     numeric(14,4)  GENERATED ALWAYS AS (
                            ROUND(sales_amount / NULLIF(1 - discount_rate, 0) - sales_amount, 4)
                        ) STORED,
    cost_amount         numeric(14,4)  GENERATED ALWAYS AS (
                            sales_amount - profit_amount
                        ) STORED,
    batch_id            bigint,
    created_at          timestamptz    NOT NULL DEFAULT now(),
    updated_at          timestamptz    NOT NULL DEFAULT now(),

    CONSTRAINT pk_fact_sales PRIMARY KEY (sales_key),
    CONSTRAINT uq_fact_sales_source_row_id UNIQUE (source_row_id),
    CONSTRAINT ck_fact_sales_key CHECK (sales_key > 0),
    CONSTRAINT ck_fact_sales_source_row_id CHECK (source_row_id > 0),
    CONSTRAINT ck_fact_sales_quantity CHECK (quantity > 0),
    CONSTRAINT ck_fact_sales_sales_amount CHECK (sales_amount > 0),
    CONSTRAINT ck_fact_sales_discount_rate CHECK (discount_rate >= 0 AND discount_rate < 1),
    CONSTRAINT ck_fact_sales_ship_after_order CHECK (ship_date_key >= order_date_key),

    CONSTRAINT fk_fact_sales_order_date FOREIGN KEY (order_date_key)
        REFERENCES warehouse.dim_date (date_key),
    CONSTRAINT fk_fact_sales_ship_date FOREIGN KEY (ship_date_key)
        REFERENCES warehouse.dim_date (date_key),
    CONSTRAINT fk_fact_sales_customer FOREIGN KEY (customer_key)
        REFERENCES warehouse.dim_customer (customer_key),
    CONSTRAINT fk_fact_sales_product FOREIGN KEY (product_key)
        REFERENCES warehouse.dim_product (product_key),
    CONSTRAINT fk_fact_sales_location FOREIGN KEY (location_key)
        REFERENCES warehouse.dim_location (location_key),
    CONSTRAINT fk_fact_sales_ship_mode FOREIGN KEY (ship_mode_key)
        REFERENCES warehouse.dim_ship_mode (ship_mode_key)
);

-- Foreign-key and degenerate-dimension indexes (join and filter support).
CREATE INDEX IF NOT EXISTS ix_fact_sales_order_date_key ON warehouse.fact_sales (order_date_key);
CREATE INDEX IF NOT EXISTS ix_fact_sales_ship_date_key  ON warehouse.fact_sales (ship_date_key);
CREATE INDEX IF NOT EXISTS ix_fact_sales_customer_key   ON warehouse.fact_sales (customer_key);
CREATE INDEX IF NOT EXISTS ix_fact_sales_product_key    ON warehouse.fact_sales (product_key);
CREATE INDEX IF NOT EXISTS ix_fact_sales_location_key   ON warehouse.fact_sales (location_key);
CREATE INDEX IF NOT EXISTS ix_fact_sales_ship_mode_key  ON warehouse.fact_sales (ship_mode_key);
CREATE INDEX IF NOT EXISTS ix_fact_sales_order_id       ON warehouse.fact_sales (order_id);

COMMENT ON TABLE warehouse.fact_sales IS
    'Sales fact. Grain: one row per source order line (Row ID).';
COMMENT ON COLUMN warehouse.fact_sales.sales_key IS 'Surrogate key (identity, always > 0).';
COMMENT ON COLUMN warehouse.fact_sales.source_row_id IS 'Business key: source Row ID; UPSERT conflict target.';
COMMENT ON COLUMN warehouse.fact_sales.order_id IS 'Degenerate dimension: source Order ID (BR-02, BR-10).';
COMMENT ON COLUMN warehouse.fact_sales.order_date_key IS 'FK to dim_date (role: order date).';
COMMENT ON COLUMN warehouse.fact_sales.ship_date_key IS 'FK to dim_date (role: ship date).';
COMMENT ON COLUMN warehouse.fact_sales.customer_key IS 'FK to dim_customer.';
COMMENT ON COLUMN warehouse.fact_sales.product_key IS 'FK to dim_product.';
COMMENT ON COLUMN warehouse.fact_sales.location_key IS 'FK to dim_location (ship-to location).';
COMMENT ON COLUMN warehouse.fact_sales.ship_mode_key IS 'FK to dim_ship_mode.';
COMMENT ON COLUMN warehouse.fact_sales.quantity IS 'Units on the order line (additive).';
COMMENT ON COLUMN warehouse.fact_sales.sales_amount IS 'Source Sales: net line revenue after discount, USD (additive).';
COMMENT ON COLUMN warehouse.fact_sales.discount_rate IS 'Source Discount as a fraction 0 <= x < 1 (non-additive).';
COMMENT ON COLUMN warehouse.fact_sales.profit_amount IS 'Source Profit, may be negative (additive).';
COMMENT ON COLUMN warehouse.fact_sales.gross_sales_amount IS 'Generated: sales_amount / (1 - discount_rate), rounded to 4 dp.';
COMMENT ON COLUMN warehouse.fact_sales.discount_amount IS 'Generated: gross_sales_amount - sales_amount, rounded to 4 dp.';
COMMENT ON COLUMN warehouse.fact_sales.cost_amount IS 'Generated: sales_amount - profit_amount.';
COMMENT ON COLUMN warehouse.fact_sales.batch_id IS 'Lineage: the extraction batch (audit.batch_log) that last changed this fact; unchanged facts keep their earlier batch.';
COMMENT ON COLUMN warehouse.fact_sales.created_at IS 'Audit: when the row was first loaded.';
COMMENT ON COLUMN warehouse.fact_sales.updated_at IS 'Audit: when the row was last changed (maintained by ETL SQL).';

COMMIT;
