-- =============================================================================
-- transform/02_reject_invalid_values.sql     Rules R02-R11 and R13
-- Each 21-field record is checked against every rule on its own, without
-- regard to duplicates (R12 runs afterwards). All failures are recorded,
-- one row per failed rule and column.
--
-- Missing values (empty or whitespace-only after trimming) fail R02 only; the
-- other rules skip empty values so a record is not reported twice for them.
-- raw_value is always the original, untrimmed value from raw_record.
--
-- Parameter: %(batch_id)s (run by src/etl/validation.py). Insert-only.
-- =============================================================================

-- R02: all 21 fields are required.
INSERT INTO audit.rejected_rows (batch_id, source_record_no, rule_code, column_name, raw_value, message)
SELECT r.batch_id, r.source_record_no, 'R02', c.column_name, e.value, 'Required value is missing'
FROM staging.stg_sales_raw AS r
CROSS JOIN LATERAL jsonb_array_elements_text(r.raw_record) WITH ORDINALITY AS e(value, position)
JOIN (VALUES
        (1, 'row_id'), (2, 'order_id'), (3, 'order_date'), (4, 'ship_date'), (5, 'ship_mode'),
        (6, 'customer_id'), (7, 'customer_name'), (8, 'segment'), (9, 'country'), (10, 'city'),
        (11, 'state'), (12, 'postal_code'), (13, 'region'), (14, 'product_id'), (15, 'category'),
        (16, 'sub_category'), (17, 'product_name'), (18, 'sales'), (19, 'quantity'), (20, 'discount'),
        (21, 'profit')
     ) AS c(position, column_name) ON c.position = e.position
WHERE r.batch_id = %(batch_id)s
  AND r.field_count = 21
  AND btrim(e.value, E' \t\r\n') = '';

-- R03: Row ID is a positive whole number.
INSERT INTO audit.rejected_rows (batch_id, source_record_no, rule_code, column_name, raw_value, message)
SELECT v.batch_id, v.source_record_no, 'R03', 'row_id', v.raw_record ->> 0,
       'Row ID must be a positive whole number'
FROM staging.v_stg_sales_raw_fields AS v
WHERE v.batch_id = %(batch_id)s
  AND v.row_id <> ''
  AND (v.row_id_int IS NULL OR v.row_id_int = 0);

-- R04: order and ship dates are strict M/D/YYYY real calendar dates.
INSERT INTO audit.rejected_rows (batch_id, source_record_no, rule_code, column_name, raw_value, message)
SELECT v.batch_id, v.source_record_no, 'R04', d.column_name, d.raw_value,
       'Not a valid M/D/YYYY calendar date'
FROM staging.v_stg_sales_raw_fields AS v
CROSS JOIN LATERAL (VALUES
        ('order_date', v.order_date, v.order_date_parsed, v.raw_record ->> 2),
        ('ship_date',  v.ship_date,  v.ship_date_parsed,  v.raw_record ->> 3)
     ) AS d(column_name, value, parsed, raw_value)
WHERE v.batch_id = %(batch_id)s
  AND d.value <> ''
  AND d.parsed IS NULL;

-- R05: ship date on or after order date (only when both dates are valid).
INSERT INTO audit.rejected_rows (batch_id, source_record_no, rule_code, column_name, raw_value, message)
SELECT v.batch_id, v.source_record_no, 'R05', 'ship_date', v.raw_record ->> 3,
       'Ship date ' || v.ship_date_parsed || ' is before order date ' || v.order_date_parsed
FROM staging.v_stg_sales_raw_fields AS v
WHERE v.batch_id = %(batch_id)s
  AND v.ship_date_parsed < v.order_date_parsed;

-- R06: quantity is a positive whole number.
INSERT INTO audit.rejected_rows (batch_id, source_record_no, rule_code, column_name, raw_value, message)
SELECT v.batch_id, v.source_record_no, 'R06', 'quantity', v.raw_record ->> 18,
       'Quantity must be a positive whole number'
FROM staging.v_stg_sales_raw_fields AS v
WHERE v.batch_id = %(batch_id)s
  AND v.quantity <> ''
  AND (v.quantity_int IS NULL OR v.quantity_int = 0);

-- R07: sales is a positive decimal with at most 4 decimals (fits numeric(12,4)).
INSERT INTO audit.rejected_rows (batch_id, source_record_no, rule_code, column_name, raw_value, message)
SELECT v.batch_id, v.source_record_no, 'R07', 'sales', v.raw_record ->> 17,
       'Sales must be a positive decimal with at most 4 decimals'
FROM staging.v_stg_sales_raw_fields AS v
WHERE v.batch_id = %(batch_id)s
  AND v.sales <> ''
  AND (v.sales_num IS NULL OR v.sales_num <= 0);

-- R08: discount is a decimal with at most 4 decimals, 0 <= discount < 1.
INSERT INTO audit.rejected_rows (batch_id, source_record_no, rule_code, column_name, raw_value, message)
SELECT v.batch_id, v.source_record_no, 'R08', 'discount', v.raw_record ->> 19,
       'Discount must be a decimal with at most 4 decimals and 0 <= discount < 1'
FROM staging.v_stg_sales_raw_fields AS v
WHERE v.batch_id = %(batch_id)s
  AND v.discount <> ''
  AND (v.discount_num IS NULL OR v.discount_num < 0 OR v.discount_num >= 1);

-- R09: profit is a decimal with at most 4 decimals (may be negative).
INSERT INTO audit.rejected_rows (batch_id, source_record_no, rule_code, column_name, raw_value, message)
SELECT v.batch_id, v.source_record_no, 'R09', 'profit', v.raw_record ->> 20,
       'Profit must be a decimal with at most 4 decimals'
FROM staging.v_stg_sales_raw_fields AS v
WHERE v.batch_id = %(batch_id)s
  AND v.profit <> ''
  AND v.profit_num IS NULL;

-- R10: postal code has 4 or 5 digits (4 = leading zero lost, DQ-02; padded later).
INSERT INTO audit.rejected_rows (batch_id, source_record_no, rule_code, column_name, raw_value, message)
SELECT v.batch_id, v.source_record_no, 'R10', 'postal_code', v.raw_record ->> 11,
       'Postal code must have 4 or 5 digits'
FROM staging.v_stg_sales_raw_fields AS v
WHERE v.batch_id = %(batch_id)s
  AND v.postal_code <> ''
  AND v.postal_code_5 IS NULL;

-- R11: segment, region, category and ship mode are in the allowed lists.
INSERT INTO audit.rejected_rows (batch_id, source_record_no, rule_code, column_name, raw_value, message)
SELECT v.batch_id, v.source_record_no, 'R11', a.column_name, a.raw_value,
       'Value is not one of: ' || array_to_string(a.allowed, ', ')
FROM staging.v_stg_sales_raw_fields AS v
CROSS JOIN LATERAL (VALUES
        ('segment',   v.segment,   v.raw_record ->> 7,  ARRAY['Consumer', 'Corporate', 'Home Office']),
        ('region',    v.region,    v.raw_record ->> 12, ARRAY['Central', 'East', 'South', 'West']),
        ('category',  v.category,  v.raw_record ->> 14, ARRAY['Furniture', 'Office Supplies', 'Technology']),
        ('ship_mode', v.ship_mode, v.raw_record ->> 4,
         ARRAY['Same Day', 'First Class', 'Second Class', 'Standard Class'])
     ) AS a(column_name, value, raw_value, allowed)
WHERE v.batch_id = %(batch_id)s
  AND a.value <> ''
  AND NOT (a.value = ANY (a.allowed));

-- R13: free-text values fit the target column sizes (after trimming).
INSERT INTO audit.rejected_rows (batch_id, source_record_no, rule_code, column_name, raw_value, message)
SELECT v.batch_id, v.source_record_no, 'R13', x.column_name, x.raw_value,
       'Value is longer than ' || x.max_length || ' characters'
FROM staging.v_stg_sales_raw_fields AS v
CROSS JOIN LATERAL (VALUES
        ('order_id',      v.order_id,      v.raw_record ->> 1,  20),
        ('customer_id',   v.customer_id,   v.raw_record ->> 5,  20),
        ('customer_name', v.customer_name, v.raw_record ->> 6,  100),
        ('country',       v.country,       v.raw_record ->> 8,  50),
        ('city',          v.city,          v.raw_record ->> 9,  100),
        ('state',         v.state,         v.raw_record ->> 10, 50),
        ('product_id',    v.product_id,    v.raw_record ->> 13, 20),
        ('sub_category',  v.sub_category,  v.raw_record ->> 15, 30),
        ('product_name',  v.product_name,  v.raw_record ->> 16, 255)
     ) AS x(column_name, value, raw_value, max_length)
WHERE v.batch_id = %(batch_id)s
  AND char_length(x.value) > x.max_length;
