-- =============================================================================
-- 07_seed_unknown_members.sql
-- Seeds the "Unknown" member (surrogate key -1) of each non-date dimension.
--
-- The surrogate keys are GENERATED ALWAYS AS IDENTITY, so a normal INSERT that
-- supplies a key value is rejected. This script is the ONLY place that uses
-- OVERRIDING SYSTEM VALUE, and only for key -1:
--   * the ck_<table>_key CHECK constraints still reject any other manual key
--     (0 or negative), even with OVERRIDING SYSTEM VALUE;
--   * inserting -1 does not touch the identity sequence, so the first real
--     row still receives key 1.
-- dim_date has no Unknown member (decision D3); fact_sales has none.
--
-- Safe to re-run: ON CONFLICT DO NOTHING.
-- =============================================================================

BEGIN;

INSERT INTO warehouse.dim_customer (customer_key, customer_id, customer_name, segment)
OVERRIDING SYSTEM VALUE
VALUES (-1, 'UNKNOWN', 'Unknown', 'Unknown')
ON CONFLICT DO NOTHING;

INSERT INTO warehouse.dim_product (product_key, product_id, product_name, category, sub_category)
OVERRIDING SYSTEM VALUE
VALUES (-1, 'UNKNOWN', 'Unknown', 'Unknown', 'Unknown')
ON CONFLICT DO NOTHING;

INSERT INTO warehouse.dim_location (location_key, country, region, state, city, postal_code)
OVERRIDING SYSTEM VALUE
VALUES (-1, 'Unknown', 'Unknown', 'Unknown', 'Unknown', '00000')
ON CONFLICT DO NOTHING;

INSERT INTO warehouse.dim_ship_mode (ship_mode_key, ship_mode_name)
OVERRIDING SYSTEM VALUE
VALUES (-1, 'Unknown')
ON CONFLICT DO NOTHING;

COMMIT;
