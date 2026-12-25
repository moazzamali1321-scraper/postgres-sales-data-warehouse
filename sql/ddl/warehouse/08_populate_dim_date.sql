-- =============================================================================
-- 08_populate_dim_date.sql
-- Generates one dim_date row per day from 2014-01-01 to 2018-12-31 (1,826 rows).
-- The range covers every order date (2014-01-03..2017-12-30) and ship date
-- (latest 2018-01-05) in the source.
--
-- Uses integer day offsets (date + integer = date), so no time zones are involved.
-- Day and month names use the FM pattern (English, no padding, locale-independent).
-- ISO fields follow ISO 8601: EXTRACT(ISOYEAR), EXTRACT(WEEK), EXTRACT(ISODOW).
--
-- Safe to re-run: ON CONFLICT (date_key) DO NOTHING.
-- =============================================================================

BEGIN;

INSERT INTO warehouse.dim_date (
    date_key, full_date, year, quarter, month, month_name, year_month,
    day_of_month, day_of_week, day_name, iso_year, iso_week, is_weekend
)
SELECT
    (EXTRACT(YEAR FROM d) * 10000 + EXTRACT(MONTH FROM d) * 100 + EXTRACT(DAY FROM d))::integer,
    d,
    EXTRACT(YEAR FROM d)::smallint,
    EXTRACT(QUARTER FROM d)::smallint,
    EXTRACT(MONTH FROM d)::smallint,
    to_char(d, 'FMMonth'),
    to_char(d, 'YYYY-MM'),
    EXTRACT(DAY FROM d)::smallint,
    EXTRACT(ISODOW FROM d)::smallint,
    to_char(d, 'FMDay'),
    EXTRACT(ISOYEAR FROM d)::smallint,
    EXTRACT(WEEK FROM d)::smallint,
    EXTRACT(ISODOW FROM d) IN (6, 7)
FROM (
    SELECT DATE '2014-01-01' + offset_days AS d
    FROM generate_series(0, DATE '2018-12-31' - DATE '2014-01-01') AS offset_days
) AS calendar
ON CONFLICT (date_key) DO NOTHING;

COMMIT;
