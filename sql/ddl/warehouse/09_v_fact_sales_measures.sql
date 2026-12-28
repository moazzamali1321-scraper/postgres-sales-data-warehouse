-- =============================================================================
-- 09_v_fact_sales_measures.sql   (Phase 6, decision P6-02)
-- Read-only reporting view over warehouse.fact_sales that adds per-unit prices.
-- Grain and rows are exactly those of fact_sales; nothing is stored.
--
--   unit_price_gross = gross_sales_amount / quantity   (price before discount)
--   unit_price_net   = sales_amount / quantity         (price after discount)
--
-- NULLIF makes the division safe (quantity = 0 gives NULL, never an error);
-- ck_fact_sales_quantity (quantity > 0) means it cannot happen for stored facts.
-- Prices are not rounded: they are exactly the approved formulas.
-- The existing measures and their names are unchanged (business_requirements.md §3):
--   gross_sales_amount - discount_amount = sales_amount
--   sales_amount       - cost_amount     = profit_amount
--
-- Safe to re-run: CREATE OR REPLACE VIEW; COMMENT ON overwrites.
-- =============================================================================

BEGIN;

CREATE OR REPLACE VIEW warehouse.v_fact_sales_measures AS
SELECT f.sales_key,
       f.source_row_id,
       f.order_id,
       f.order_date_key,
       f.ship_date_key,
       f.customer_key,
       f.product_key,
       f.location_key,
       f.ship_mode_key,
       f.quantity,
       f.discount_rate,
       f.gross_sales_amount,
       f.discount_amount,
       f.sales_amount,
       f.cost_amount,
       f.profit_amount,
       f.gross_sales_amount / NULLIF(f.quantity, 0) AS unit_price_gross,
       f.sales_amount / NULLIF(f.quantity, 0)       AS unit_price_net
FROM warehouse.fact_sales AS f;

COMMENT ON VIEW warehouse.v_fact_sales_measures IS
    'Fact measures plus unit prices (P6-02). One row per fact_sales row; nothing stored.';
COMMENT ON COLUMN warehouse.v_fact_sales_measures.unit_price_gross IS
    'gross_sales_amount / quantity: unit price before discount (NULL if quantity were 0).';
COMMENT ON COLUMN warehouse.v_fact_sales_measures.unit_price_net IS
    'sales_amount / quantity: unit price after discount (NULL if quantity were 0).';

COMMIT;
