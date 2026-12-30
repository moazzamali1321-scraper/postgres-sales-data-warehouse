-- =============================================================================
-- staging/02_v_stg_sales_raw_fields.sql
-- Named, trimmed and parsed view over 21-field raw records.
--
-- This is the ONLY place that maps JSON array positions 0..20 to column names
-- and the ONLY place that defines parsing. Validation (sql/transform) and the
-- clean load read from this view.
--
-- Parse helpers never raise errors: they return NULL for anything that is not
-- valid, so one bad value cannot abort a batch. Dates are parsed explicitly as
-- M/D/YYYY, independent of the server's DateStyle setting.
-- Phase 9 (Step 3): the helpers are not declared STRICT. PostgreSQL inlines a
-- single-expression SQL function only when that cannot change NULL behaviour,
-- and a CASE body is not strict, so STRICT kept them from being inlined (about
-- 4x slower). The result is unchanged: a NULL input fails the regular
-- expression test, so every helper still returns NULL for NULL.
-- Trimming removes spaces, tabs, CR and LF at both ends (rule T-01).
--
-- Safe to re-run: CREATE OR REPLACE.
-- =============================================================================

BEGIN;

CREATE OR REPLACE FUNCTION staging.try_parse_int(value text)
RETURNS integer
LANGUAGE sql IMMUTABLE PARALLEL SAFE
AS $$
    SELECT CASE WHEN value ~ '^[0-9]{1,9}$' THEN value::integer END
$$;

CREATE OR REPLACE FUNCTION staging.try_parse_decimal4(value text)
RETURNS numeric
LANGUAGE sql IMMUTABLE PARALLEL SAFE
AS $$
    -- At most 8 integer digits and 4 decimals: fits numeric(12,4) without rounding.
    SELECT CASE WHEN value ~ '^-?[0-9]{1,8}([.][0-9]{1,4})?$' THEN value::numeric END
$$;

CREATE OR REPLACE FUNCTION staging.try_parse_mdy_date(value text)
RETURNS date
LANGUAGE sql IMMUTABLE PARALLEL SAFE
AS $$
    -- Nested CASE guarantees evaluation order, so no cast or make_date() call
    -- ever sees an invalid value.
    SELECT CASE WHEN value ~ '^[0-9]{1,2}/[0-9]{1,2}/[0-9]{4}$' THEN
        CASE WHEN split_part(value, '/', 1)::integer BETWEEN 1 AND 12
              AND split_part(value, '/', 3)::integer >= 1 THEN
            CASE WHEN split_part(value, '/', 2)::integer BETWEEN 1 AND EXTRACT(DAY FROM (
                        make_date(split_part(value, '/', 3)::integer, split_part(value, '/', 1)::integer, 1)
                        + INTERVAL '1 month' - INTERVAL '1 day'))::integer
                 THEN make_date(split_part(value, '/', 3)::integer,
                                split_part(value, '/', 1)::integer,
                                split_part(value, '/', 2)::integer)
            END
        END
    END
$$;

CREATE OR REPLACE VIEW staging.v_stg_sales_raw_fields AS
SELECT
    f.*,
    staging.try_parse_int(f.row_id)              AS row_id_int,
    staging.try_parse_mdy_date(f.order_date)     AS order_date_parsed,
    staging.try_parse_mdy_date(f.ship_date)      AS ship_date_parsed,
    staging.try_parse_int(f.quantity)            AS quantity_int,
    staging.try_parse_decimal4(f.sales)          AS sales_num,
    staging.try_parse_decimal4(f.discount)       AS discount_num,
    staging.try_parse_decimal4(f.profit)         AS profit_num,
    CASE WHEN f.postal_code ~ '^[0-9]{4,5}$' THEN lpad(f.postal_code, 5, '0') END AS postal_code_5
FROM (
    SELECT
        r.batch_id,
        r.source_record_no,
        r.source_line_no,
        r.raw_record,
        btrim(r.raw_record ->> 0,  E' \t\r\n') AS row_id,
        btrim(r.raw_record ->> 1,  E' \t\r\n') AS order_id,
        btrim(r.raw_record ->> 2,  E' \t\r\n') AS order_date,
        btrim(r.raw_record ->> 3,  E' \t\r\n') AS ship_date,
        btrim(r.raw_record ->> 4,  E' \t\r\n') AS ship_mode,
        btrim(r.raw_record ->> 5,  E' \t\r\n') AS customer_id,
        btrim(r.raw_record ->> 6,  E' \t\r\n') AS customer_name,
        btrim(r.raw_record ->> 7,  E' \t\r\n') AS segment,
        btrim(r.raw_record ->> 8,  E' \t\r\n') AS country,
        btrim(r.raw_record ->> 9,  E' \t\r\n') AS city,
        btrim(r.raw_record ->> 10, E' \t\r\n') AS state,
        btrim(r.raw_record ->> 11, E' \t\r\n') AS postal_code,
        btrim(r.raw_record ->> 12, E' \t\r\n') AS region,
        btrim(r.raw_record ->> 13, E' \t\r\n') AS product_id,
        btrim(r.raw_record ->> 14, E' \t\r\n') AS category,
        btrim(r.raw_record ->> 15, E' \t\r\n') AS sub_category,
        btrim(r.raw_record ->> 16, E' \t\r\n') AS product_name,
        btrim(r.raw_record ->> 17, E' \t\r\n') AS sales,
        btrim(r.raw_record ->> 18, E' \t\r\n') AS quantity,
        btrim(r.raw_record ->> 19, E' \t\r\n') AS discount,
        btrim(r.raw_record ->> 20, E' \t\r\n') AS profit
    FROM staging.stg_sales_raw AS r
    WHERE r.field_count = 21
) AS f;

COMMENT ON VIEW staging.v_stg_sales_raw_fields IS
    'Trimmed, named and parsed fields of 21-field raw records. Single source of the position mapping and parse rules.';
COMMENT ON FUNCTION staging.try_parse_int(text) IS 'Non-negative whole number (1-9 digits) or NULL. Never raises.';
COMMENT ON FUNCTION staging.try_parse_decimal4(text) IS 'Decimal with <= 8 integer digits and <= 4 decimals, or NULL. Never raises.';
COMMENT ON FUNCTION staging.try_parse_mdy_date(text) IS 'Strict M/D/YYYY real calendar date, or NULL. Never raises; ignores DateStyle.';

COMMIT;
