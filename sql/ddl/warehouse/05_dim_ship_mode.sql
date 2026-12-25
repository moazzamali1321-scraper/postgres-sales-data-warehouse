-- =============================================================================
-- 05_dim_ship_mode.sql
-- Ship mode dimension (supports BR-14 shipping lead time and BR-15 ship-mode mix).
--
-- Surrogate key: ship_mode_key (smallint identity, GENERATED ALWAYS). -1 = Unknown.
-- Business key: ship_mode_name.
--
-- Safe to re-run: CREATE TABLE IF NOT EXISTS; COMMENT ON overwrites.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS warehouse.dim_ship_mode (
    ship_mode_key   smallint     GENERATED ALWAYS AS IDENTITY,
    ship_mode_name  varchar(20)  NOT NULL,
    created_at      timestamptz  NOT NULL DEFAULT now(),
    updated_at      timestamptz  NOT NULL DEFAULT now(),

    CONSTRAINT pk_dim_ship_mode PRIMARY KEY (ship_mode_key),
    CONSTRAINT uq_dim_ship_mode_name UNIQUE (ship_mode_name),
    CONSTRAINT ck_dim_ship_mode_key CHECK (ship_mode_key = -1 OR ship_mode_key > 0),
    CONSTRAINT ck_dim_ship_mode_name CHECK (
        ship_mode_name IN ('Same Day', 'First Class', 'Second Class', 'Standard Class', 'Unknown')
    )
);

COMMENT ON TABLE warehouse.dim_ship_mode IS
    'Ship mode dimension. One row per ship mode; -1 = Unknown member.';
COMMENT ON COLUMN warehouse.dim_ship_mode.ship_mode_key IS 'Surrogate key (identity). -1 is reserved for the Unknown member.';
COMMENT ON COLUMN warehouse.dim_ship_mode.ship_mode_name IS 'Business key: Same Day, First Class, Second Class or Standard Class.';
COMMENT ON COLUMN warehouse.dim_ship_mode.created_at IS 'Audit: when the row was inserted.';
COMMENT ON COLUMN warehouse.dim_ship_mode.updated_at IS 'Audit: when the row was last changed (maintained by ETL SQL).';

COMMIT;
