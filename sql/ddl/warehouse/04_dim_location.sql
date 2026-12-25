-- =============================================================================
-- 04_dim_location.sql
-- Ship-to location dimension (replaces dim_store; the source has no stores).
-- Hierarchy: Country > Region > State > City > Postal Code (BR-09).
--
-- Surrogate key: location_key (identity, GENERATED ALWAYS). -1 = Unknown member.
-- Business key: (country, state, city, postal_code). Postal codes are stored
-- zero-padded to 5 digits (DQ-02).
--
-- Safe to re-run: CREATE TABLE IF NOT EXISTS; COMMENT ON overwrites.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS warehouse.dim_location (
    location_key  integer      GENERATED ALWAYS AS IDENTITY,
    country       varchar(50)  NOT NULL,
    region        varchar(20)  NOT NULL,
    state         varchar(50)  NOT NULL,
    city          varchar(100) NOT NULL,
    postal_code   char(5)      NOT NULL,
    created_at    timestamptz  NOT NULL DEFAULT now(),
    updated_at    timestamptz  NOT NULL DEFAULT now(),

    CONSTRAINT pk_dim_location PRIMARY KEY (location_key),
    CONSTRAINT uq_dim_location_business_key UNIQUE (country, state, city, postal_code),
    CONSTRAINT ck_dim_location_key CHECK (location_key = -1 OR location_key > 0),
    CONSTRAINT ck_dim_location_postal_code CHECK (postal_code ~ '^[0-9]{5}$'),
    CONSTRAINT ck_dim_location_region CHECK (
        region IN ('Central', 'East', 'South', 'West', 'Unknown')
    )
);

COMMENT ON TABLE warehouse.dim_location IS
    'Ship-to sales location of the order (replaces dim_store). -1 = Unknown member.';
COMMENT ON COLUMN warehouse.dim_location.location_key IS 'Surrogate key (identity). -1 is reserved for the Unknown member.';
COMMENT ON COLUMN warehouse.dim_location.country IS 'Business key part 1: country.';
COMMENT ON COLUMN warehouse.dim_location.region IS 'Sales region: Central, East, South or West (Unknown for the -1 member).';
COMMENT ON COLUMN warehouse.dim_location.state IS 'Business key part 2: state.';
COMMENT ON COLUMN warehouse.dim_location.city IS 'Business key part 3: city.';
COMMENT ON COLUMN warehouse.dim_location.postal_code IS 'Business key part 4: 5-digit postal code, zero-padded.';
COMMENT ON COLUMN warehouse.dim_location.created_at IS 'Audit: when the row was inserted.';
COMMENT ON COLUMN warehouse.dim_location.updated_at IS 'Audit: when the row was last changed (maintained by ETL SQL).';

COMMIT;
