-- =============================================================================
-- staging/03_stg_sales_clean.sql
-- Typed, trimmed and validated rows: one row per Row ID per batch.
--
-- Loaded by sql/transform/04_load_stg_sales_clean.sql with only records that
-- have 21 fields, are the last occurrence of their Row ID and have no
-- rejection of any kind. Column sizes match the warehouse exactly.
-- Derived measures (gross sales, discount amount, cost) are NOT stored here:
-- PostgreSQL computes them in warehouse.fact_sales (Phase 3 decision D4).
--
-- Append-only (P4-04). Safe to re-run: CREATE TABLE IF NOT EXISTS.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS staging.stg_sales_clean (
    batch_id          bigint         NOT NULL,
    source_record_no  integer        NOT NULL,
    source_row_id     integer        NOT NULL,
    order_id          varchar(20)    NOT NULL,
    order_date        date           NOT NULL,
    ship_date         date           NOT NULL,
    ship_mode         varchar(20)    NOT NULL,
    customer_id       varchar(20)    NOT NULL,
    customer_name     varchar(100)   NOT NULL,
    segment           varchar(20)    NOT NULL,
    country           varchar(50)    NOT NULL,
    city              varchar(100)   NOT NULL,
    state             varchar(50)    NOT NULL,
    postal_code       char(5)        NOT NULL,
    region            varchar(20)    NOT NULL,
    product_id        varchar(20)    NOT NULL,
    category          varchar(30)    NOT NULL,
    sub_category      varchar(30)    NOT NULL,
    product_name      varchar(255)   NOT NULL,
    sales             numeric(12,4)  NOT NULL,
    quantity          integer        NOT NULL,
    discount          numeric(5,4)   NOT NULL,
    profit            numeric(12,4)  NOT NULL,
    validated_at      timestamptz    NOT NULL DEFAULT now(),

    CONSTRAINT pk_stg_sales_clean PRIMARY KEY (batch_id, source_row_id),
    CONSTRAINT uq_stg_sales_clean_record UNIQUE (batch_id, source_record_no),
    CONSTRAINT fk_stg_sales_clean_raw FOREIGN KEY (batch_id, source_record_no)
        REFERENCES staging.stg_sales_raw (batch_id, source_record_no),
    CONSTRAINT ck_stg_sales_clean_row_id CHECK (source_row_id > 0),
    CONSTRAINT ck_stg_sales_clean_quantity CHECK (quantity > 0),
    CONSTRAINT ck_stg_sales_clean_sales CHECK (sales > 0),
    CONSTRAINT ck_stg_sales_clean_discount CHECK (discount >= 0 AND discount < 1),
    CONSTRAINT ck_stg_sales_clean_ship_after_order CHECK (ship_date >= order_date),
    CONSTRAINT ck_stg_sales_clean_postal_code CHECK (postal_code ~ '^[0-9]{5}$'),
    CONSTRAINT ck_stg_sales_clean_segment CHECK (segment IN ('Consumer', 'Corporate', 'Home Office')),
    CONSTRAINT ck_stg_sales_clean_region CHECK (region IN ('Central', 'East', 'South', 'West')),
    CONSTRAINT ck_stg_sales_clean_category CHECK (category IN ('Furniture', 'Office Supplies', 'Technology')),
    CONSTRAINT ck_stg_sales_clean_ship_mode CHECK (
        ship_mode IN ('Same Day', 'First Class', 'Second Class', 'Standard Class')
    )
);

COMMENT ON TABLE staging.stg_sales_clean IS
    'Validated, typed, trimmed source rows; one per Row ID per batch. Input for the warehouse load phase.';
COMMENT ON COLUMN staging.stg_sales_clean.batch_id IS 'FK (with source_record_no) to the raw record.';
COMMENT ON COLUMN staging.stg_sales_clean.source_record_no IS 'Raw record this row came from.';
COMMENT ON COLUMN staging.stg_sales_clean.source_row_id IS 'Source Row ID as an integer; unique per batch.';
COMMENT ON COLUMN staging.stg_sales_clean.postal_code IS 'Zero-padded 5-digit postal code (DQ-02).';
COMMENT ON COLUMN staging.stg_sales_clean.sales IS 'Source Sales (net of discount), exact.';
COMMENT ON COLUMN staging.stg_sales_clean.discount IS 'Source Discount as a fraction 0 <= x < 1.';
COMMENT ON COLUMN staging.stg_sales_clean.profit IS 'Source Profit, may be negative.';
COMMENT ON COLUMN staging.stg_sales_clean.validated_at IS 'When the row passed validation.';

COMMIT;
