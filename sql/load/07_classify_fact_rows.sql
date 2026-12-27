-- =============================================================================
-- load/07_classify_fact_rows.sql  (decisions P5-04, P5-05, P5-09)
-- Build tmp_fact_load: one row per clean row of the batch with its warehouse
-- keys and the action the fact upsert will take:
--   insert    - no fact with this source_row_id yet
--   stale     - the fact was last changed by a LATER batch (must be 0, L05)
--   unchanged - all 11 compared columns equal the existing fact
--   update    - otherwise
-- Compared columns: order_id, order/ship date keys, the 4 dimension keys,
-- quantity, sales_amount, discount_rate, profit_amount.
-- Dimension keys missing from a dimension become -1 (blocked by L04).
-- prior_batch_id / prior_updated_at keep the existing fact's lineage (L07).
-- is_late: order_date < last_order_date - lookback_days (strict; NULL
-- watermark = never late) (L08).
-- The temporary table lives until the work connection is closed; every batch
-- uses a new work connection, and a rollback also undoes the CREATE.
-- Parameters: %(batch_id)s, %(last_order_date)s (date or NULL), %(lookback_days)s.
-- =============================================================================

CREATE TEMP TABLE tmp_fact_load (
    source_row_id    integer        PRIMARY KEY,
    source_record_no integer        NOT NULL,
    order_id         varchar(20)    NOT NULL,
    order_date       date           NOT NULL,
    order_date_key   integer        NOT NULL,
    ship_date_key    integer        NOT NULL,
    customer_key     integer        NOT NULL,
    product_key      integer        NOT NULL,
    location_key     integer        NOT NULL,
    ship_mode_key    smallint       NOT NULL,
    quantity         integer        NOT NULL,
    sales_amount     numeric(12,4)  NOT NULL,
    discount_rate    numeric(5,4)   NOT NULL,
    profit_amount    numeric(12,4)  NOT NULL,
    action           varchar(9)     NOT NULL,
    prior_batch_id   bigint,
    prior_updated_at timestamptz,
    is_late          boolean        NOT NULL
);

INSERT INTO tmp_fact_load
WITH src AS (
    SELECT c.source_row_id,
           c.source_record_no,
           c.order_id,
           c.order_date,
           (EXTRACT(YEAR FROM c.order_date) * 10000 + EXTRACT(MONTH FROM c.order_date) * 100
            + EXTRACT(DAY FROM c.order_date))::integer                     AS order_date_key,
           (EXTRACT(YEAR FROM c.ship_date) * 10000 + EXTRACT(MONTH FROM c.ship_date) * 100
            + EXTRACT(DAY FROM c.ship_date))::integer                      AS ship_date_key,
           COALESCE(dc.customer_key, -1)                                   AS customer_key,
           COALESCE(dp.product_key, -1)                                    AS product_key,
           COALESCE(dl.location_key, -1)                                   AS location_key,
           COALESCE(ds.ship_mode_key, -1)::smallint                        AS ship_mode_key,
           c.quantity,
           c.sales      AS sales_amount,
           c.discount   AS discount_rate,
           c.profit     AS profit_amount
    FROM staging.stg_sales_clean AS c
    LEFT JOIN warehouse.dim_customer  AS dc ON dc.customer_id = c.customer_id
    LEFT JOIN warehouse.dim_product   AS dp ON dp.product_id = c.product_id AND dp.product_name = c.product_name
    LEFT JOIN warehouse.dim_location  AS dl ON dl.country = c.country AND dl.state = c.state
                                           AND dl.city = c.city AND dl.postal_code = c.postal_code
    LEFT JOIN warehouse.dim_ship_mode AS ds ON ds.ship_mode_name = c.ship_mode
    WHERE c.batch_id = %(batch_id)s
)
SELECT s.source_row_id, s.source_record_no, s.order_id, s.order_date, s.order_date_key, s.ship_date_key,
       s.customer_key, s.product_key, s.location_key, s.ship_mode_key,
       s.quantity, s.sales_amount, s.discount_rate, s.profit_amount,
       CASE
           WHEN f.sales_key IS NULL THEN 'insert'
           WHEN f.batch_id > %(batch_id)s THEN 'stale'
           WHEN (f.order_id, f.order_date_key, f.ship_date_key, f.customer_key, f.product_key, f.location_key,
                 f.ship_mode_key, f.quantity, f.sales_amount, f.discount_rate, f.profit_amount)
                IS NOT DISTINCT FROM
                (s.order_id, s.order_date_key, s.ship_date_key, s.customer_key, s.product_key, s.location_key,
                 s.ship_mode_key, s.quantity, s.sales_amount, s.discount_rate, s.profit_amount) THEN 'unchanged'
           ELSE 'update'
       END                                                                  AS action,
       f.batch_id                                                           AS prior_batch_id,
       f.updated_at                                                         AS prior_updated_at,
       COALESCE(s.order_date < %(last_order_date)s::date - %(lookback_days)s::integer, false) AS is_late
FROM src AS s
LEFT JOIN warehouse.fact_sales AS f ON f.source_row_id = s.source_row_id;
