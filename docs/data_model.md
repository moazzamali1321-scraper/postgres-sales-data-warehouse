# Data Model – Star Schema

**Phase:** designed in Phase 1; **implemented in Phase 3** (2026-12-24). Staging and audit tables (§8) implemented in Phase 4 (2026-12-25). Load tables and the `fact_sales.batch_id` foreign key (§8.7) implemented in Phase 5 (2026-12-27). Measure mapping and the unit-price view `warehouse.v_fact_sales_measures` (§4.1) added in Phase 6 (2026-12-28). The incremental-load audit view `audit.v_incremental_load_audit` (§8.8) added in Phase 7 (2026-12-28). The quality tables `audit.quality_run`, `audit.quality_baseline` (§8.9) and the view `audit.v_quality_check_history` (§8.10) added in Phase 8 (2026-12-30).
**Target schema:** `warehouse` (PostgreSQL)
**DDL:** [`sql/ddl/warehouse/`](../sql/ddl/warehouse/) · **Machine-readable spec:** [`src/database/schema_spec.py`](../src/database/schema_spec.py) · **Check:** `python -m src.database.verify_schema`

> **Status:** tables, constraints, indexes, Unknown members and the date dimension are created and verified in the cloud (PostgreSQL 16.16) and locally (PostgreSQL 17.12, Phases 3–6, as you reported). The main database was populated by the Phase 5 production load on 2026-12-27 (9,994 facts; evidence: `logs/load_warehouse.log` on the D drive). The Phase 6 view is verified locally (Phase 6 committed as `3d73ed6`). The Phase 7 audit view is verified in the cloud and locally (as you reported on 2026-12-28: `init_db` and `verify_schema` passed on the test and main databases); Phase 7 is not committed yet.

---

## 1. Design Decisions at a Glance

| Decision | Choice | Reason |
|---|---|---|
| Modelling approach | Kimball star schema | Simple joins and fast aggregation for BI |
| Fact grain | **One row per source order line** (`Row ID`) | The lowest level available. Order + product is not unique (DQ-07) |
| Keys | Integer surrogate keys on the non-date dimensions and the fact; natural business keys kept as UNIQUE columns | Isolates the warehouse from source key problems (e.g. reused Product IDs) |
| Date key | Integer `YYYYMMDD` derived from the date (not an identity) | Readable, sortable, standard practice |
| `dim_store` | **Not created.** Replaced by `dim_location` | The source has no stores; it has a ship-to geography with sales regions |
| Additional dimensions | `dim_location`, `dim_ship_mode` | Location varies per order, not per customer (DQ-08); ship mode supports BR-14/15 |
| Degenerate dimension | `order_id` on the fact | Orders have no attributes beyond what the dimensions already hold |
| Role-playing dimension | `dim_date` used twice (order date, ship date) | One date table, two relationships |
| Unknown members | Key `-1` in `dim_customer`, `dim_product`, `dim_location`, `dim_ship_mode`. **None in `dim_date`** (Phase 3 decision D3) | Dates are mandatory; unparseable dates are quarantined in staging |
| Derived measures | **STORED generated columns** (D4/R3) | They can never disagree with the source measures |
| Audit columns | `created_at` + `updated_at` on **all six tables** (R2) | One consistent rule |
| History handling | SCD Type 1 (overwrite) | The source has no attribute change history ([§6](#6-slowly-changing-dimensions)) |

---

## 2. Star Schema Diagram

```mermaid
erDiagram
    DIM_DATE ||--o{ FACT_SALES : "order_date_key"
    DIM_DATE ||--o{ FACT_SALES : "ship_date_key"
    DIM_CUSTOMER ||--o{ FACT_SALES : "customer_key"
    DIM_PRODUCT ||--o{ FACT_SALES : "product_key"
    DIM_LOCATION ||--o{ FACT_SALES : "location_key"
    DIM_SHIP_MODE ||--o{ FACT_SALES : "ship_mode_key"

    FACT_SALES {
        bigint sales_key PK "identity, > 0"
        integer source_row_id UK "business key (Row ID)"
        varchar order_id "degenerate dimension"
        integer order_date_key FK
        integer ship_date_key FK
        integer customer_key FK
        integer product_key FK
        integer location_key FK
        smallint ship_mode_key FK
        integer quantity
        numeric sales_amount
        numeric discount_rate
        numeric profit_amount
        numeric gross_sales_amount "generated"
        numeric discount_amount "generated"
        numeric cost_amount "generated"
        bigint batch_id "nullable, FK audit.batch_log"
        timestamptz created_at
        timestamptz updated_at
    }
    DIM_DATE {
        integer date_key PK "YYYYMMDD"
        date full_date UK
        smallint year
        smallint quarter
        smallint month
        varchar month_name
        char year_month "YYYY-MM"
        smallint day_of_month
        smallint day_of_week "ISO 1-7"
        varchar day_name
        smallint iso_year "ISO 8601"
        smallint iso_week "ISO 8601"
        boolean is_weekend
        timestamptz created_at
        timestamptz updated_at
    }
    DIM_CUSTOMER {
        integer customer_key PK "identity, -1 = Unknown"
        varchar customer_id UK "business key"
        varchar customer_name
        varchar segment
        timestamptz created_at
        timestamptz updated_at
    }
    DIM_PRODUCT {
        integer product_key PK "identity, -1 = Unknown"
        varchar product_id "business key part 1"
        varchar product_name "business key part 2"
        varchar category
        varchar sub_category
        timestamptz created_at
        timestamptz updated_at
    }
    DIM_LOCATION {
        integer location_key PK "identity, -1 = Unknown"
        varchar country "business key part 1"
        varchar region
        varchar state "business key part 2"
        varchar city "business key part 3"
        char postal_code "business key part 4"
        timestamptz created_at
        timestamptz updated_at
    }
    DIM_SHIP_MODE {
        smallint ship_mode_key PK "identity, -1 = Unknown"
        varchar ship_mode_name UK "business key"
        timestamptz created_at
        timestamptz updated_at
    }
```

---

## 3. Dimension Tables

**Rules for every table**
- All columns are `NOT NULL`, except the three generated fact measures and `fact_sales.batch_id`.
- `created_at` and `updated_at` are `timestamptz NOT NULL DEFAULT now()`. `updated_at` is maintained by ETL SQL, not triggers (D9).
- Every table and column has a `COMMENT ON` description (data dictionary in the database).
- Constraint names follow `pk_`, `uq_`, `ck_`, `fk_` and `ix_` prefixes.

**Surrogate keys (R4, as corrected)**
- `dim_customer`, `dim_product`, `dim_location`, `dim_ship_mode`: `GENERATED ALWAYS AS IDENTITY` plus `CHECK (key = -1 OR key > 0)`.
- `fact_sales.sales_key`: `GENERATED ALWAYS AS IDENTITY` plus `CHECK (sales_key > 0)` (no Unknown member).
- `dim_date.date_key`: derived from the date; not an identity.

**Unknown members** (seeded by `07_seed_unknown_members.sql`)

| Table | Key | Business key and attributes |
|---|---|---|
| `dim_customer` | -1 | `UNKNOWN` · Unknown · segment Unknown |
| `dim_product` | -1 | (`UNKNOWN`, `Unknown`) · category Unknown · sub-category Unknown |
| `dim_location` | -1 | (Unknown, Unknown, Unknown, `00000`) · region Unknown |
| `dim_ship_mode` | -1 | Unknown |

How `-1` gets into a `GENERATED ALWAYS` column without weakening it:
- Only the seed script uses `INSERT … OVERRIDING SYSTEM VALUE` (a unit test enforces this). Any normal insert that supplies a key is rejected with `GeneratedAlways`.
- The `ck_*_key` checks still reject `0` or any other negative key, even with the override.
- Inserting `-1` does not advance the identity sequence (start 1, increment 1), so real rows still start at key 1.

### 3.1 `dim_date`

| Column | Type | Notes |
|---|---|---|
| `date_key` **PK** | integer | `YYYYMMDD`, e.g. 20161108. CHECK: equals the date |
| `full_date` **UK** | date | business key |
| `year`, `quarter`, `month` | smallint | CHECK: quarter 1–4, month 1–12, year matches the date |
| `month_name` | varchar(10) | English, e.g. November |
| `year_month` | char(7) | `YYYY-MM`, for monthly reporting (BR-04) |
| `day_of_month` | smallint | 1–31 |
| `day_of_week` | smallint | ISO 8601: Monday = 1 … Sunday = 7 |
| `day_name` | varchar(10) | English, e.g. Tuesday |
| `iso_year` | smallint | **ISO 8601 week-numbering year** (new in Phase 3). CHECK: within ±1 of `year` |
| `iso_week` | smallint | ISO 8601 week 1–53. Always use together with `iso_year` (e.g. 2016-01-01 is 2015-W53) |
| `is_weekend` | boolean | CHECK: true exactly for days 6–7 |
| `created_at`, `updated_at` | timestamptz | audit |

- **Population:** 1,826 rows generated by `08_populate_dim_date.sql` for 2014-01-01 → 2018-12-31, covering every order date and ship date (latest ship date 2018-01-05). ISO fields come from PostgreSQL's `EXTRACT(ISOYEAR | WEEK | ISODOW)`.
- **No Unknown member.**

### 3.2 `dim_customer`

| Column | Type | Notes |
|---|---|---|
| `customer_key` **PK** | integer identity | `-1` = Unknown |
| `customer_id` **UK** | varchar(20) | business key, e.g. CG-12520 |
| `customer_name` | varchar(100) | |
| `segment` | varchar(20) | CHECK: Consumer, Corporate, Home Office, Unknown |
| `created_at`, `updated_at` | timestamptz | audit |

- Expected rows after loading: **793** (+1 Unknown). Profiling confirmed one name and one segment per Customer ID.
- City and state are deliberately **not** customer attributes (DQ-08).

### 3.3 `dim_product`

| Column | Type | Notes |
|---|---|---|
| `product_key` **PK** | integer identity | `-1` = Unknown |
| `product_id` | varchar(20) | business key part 1 |
| `product_name` | varchar(255) | business key part 2 |
| `category` | varchar(30) | CHECK: Furniture, Office Supplies, Technology, Unknown |
| `sub_category` | varchar(30) | 17 values (no CHECK) |
| `created_at`, `updated_at` | timestamptz | audit |
| **UNIQUE** (`product_id`, `product_name`) | | composite business key (R1) |

- Expected rows after loading: **1,894** (+1 Unknown).
- **Why a composite business key? (re-verified in Phase 3)**
  - 32 of 1,862 Product IDs carry two different names (337 order lines).
  - Every one of those 32 pairs has two different list prices.
  - In all 32 cases, both names were sold in overlapping periods. So this is not a rename over time, and SCD Type 2 would not fit.
  - The pairs always share a sub-category.
  - They are different products sharing a code. `UNIQUE (product_id)` would merge them and distort BR-06.
- **Group product analysis by `product_key`**, not `product_id`. The ETL phase will log a DQ warning listing these IDs.
- Category → Sub-Category → Product is kept **denormalised** (a star, not a snowflake).

### 3.4 `dim_location` (replaces `dim_store`)

| Column | Type | Notes |
|---|---|---|
| `location_key` **PK** | integer identity | `-1` = Unknown |
| `country` | varchar(50) | business key part 1 |
| `region` | varchar(20) | CHECK: Central, East, South, West, Unknown |
| `state` | varchar(50) | business key part 2 |
| `city` | varchar(100) | business key part 3 |
| `postal_code` | char(5) | business key part 4; CHECK: exactly 5 digits (zero-padded, DQ-02) |
| `created_at`, `updated_at` | timestamptz | audit |
| **UNIQUE** (`country`, `state`, `city`, `postal_code`) | | composite business key |

- Expected rows after loading: **632** (+1 Unknown).
- Hierarchy for drill-down (BR-09): Country → Region → State → City → Postal Code.

### 3.5 `dim_ship_mode`

| Column | Type | Notes |
|---|---|---|
| `ship_mode_key` **PK** | smallint identity | `-1` = Unknown |
| `ship_mode_name` **UK** | varchar(20) | CHECK: Same Day, First Class, Second Class, Standard Class, Unknown |
| `created_at`, `updated_at` | timestamptz | audit |

- Expected rows after loading: **4** (+1 Unknown). Supports BR-14 and BR-15.

---

## 4. Fact Table – `fact_sales`

**Grain:** one row per order line in the source (`Row ID`).

| Column | Type | Role |
|---|---|---|
| `sales_key` **PK** | bigint identity | surrogate key; CHECK `> 0` |
| `source_row_id` **UK** | integer | business key: source `Row ID`; the **UPSERT conflict target**; CHECK `> 0` |
| `order_id` | varchar(20) | degenerate dimension (BR-02, BR-10) |
| `order_date_key` **FK** | integer → `dim_date` | role: order date |
| `ship_date_key` **FK** | integer → `dim_date` | role: ship date |
| `customer_key` **FK** | integer → `dim_customer` | |
| `product_key` **FK** | integer → `dim_product` | |
| `location_key` **FK** | integer → `dim_location` | |
| `ship_mode_key` **FK** | smallint → `dim_ship_mode` | |
| `quantity` | integer | additive; CHECK `> 0` |
| `sales_amount` | numeric(12,4) | additive; net revenue after discount; CHECK `> 0` |
| `discount_rate` | numeric(5,4) | non-additive; CHECK `0 ≤ x < 1` |
| `profit_amount` | numeric(12,4) | additive; may be negative |
| `gross_sales_amount` | numeric(14,4) | **generated**: `ROUND(sales_amount / NULLIF(1 - discount_rate, 0), 4)` |
| `discount_amount` | numeric(14,4) | **generated**: `ROUND(sales_amount / NULLIF(1 - discount_rate, 0) - sales_amount, 4)` |
| `cost_amount` | numeric(14,4) | **generated**: `sales_amount - profit_amount` |
| `batch_id` | bigint, nullable | lineage: the extraction batch that last **changed** the fact; unchanged facts keep their earlier batch. FK `fk_fact_sales_batch` → `audit.batch_log` (D2, added in Phase 5 by `sql/ddl/load/04_fact_sales_batch_fk.sql`; created `NOT VALID`, then validated) |
| `created_at`, `updated_at` | timestamptz | audit (`created_at` = first load time; replaces the Phase 1 name `loaded_at`) |

**Constraints:**
- `ck_fact_sales_ship_after_order` (`ship_date_key >= order_date_key`; always valid because dates have no Unknown member).
- Six foreign keys with the default `NO ACTION` rule, so a dimension row that is still referenced cannot be removed.
- All foreign-key columns are `NOT NULL`. A non-date lookup that fails uses `-1` instead of NULL.

**Generated columns:**
- Declared `STORED` explicitly, because current PostgreSQL documentation makes virtual the default kind.
- `discount_amount` repeats the division, because a generation expression may not reference another generated column.
- The ETL inserts only the source measures. PostgreSQL recalculates the derived ones on every insert and update. Writing to them is rejected.
- `NULLIF` prevents a division-by-zero error; `ck_fact_sales_discount_rate` rejects such a row with a clear check violation (tested).
- The three columns are nullable only because of that guard. For every valid row they are populated.
- Exact-decimal check on all 9,994 source rows: 4-decimal rounding introduces 0.0000 error per row.

**Indexes:** `ix_fact_sales_order_date_key`, `_ship_date_key`, `_customer_key`, `_product_key`, `_location_key`, `_ship_mode_key`, `ix_fact_sales_order_id`. Primary key and unique constraints add 12 more, for 19 indexes in total in `warehouse`.

**Measure additivity:**

| Measure | Additive across all dimensions? |
|---|---|
| quantity, sales, gross sales, discount amount, profit, cost | ✅ Fully additive |
| discount_rate | ❌ Non-additive: report as a weighted average (`SUM(discount_amount)/SUM(gross_sales_amount)`) |
| AOV, margin % | ❌ Ratios: always computed from additive sums, never stored |
| unit_price_gross, unit_price_net (view) | ❌ Per-line ratios: average them as `SUM(gross_sales_amount)/SUM(quantity)` or `SUM(sales_amount)/SUM(quantity)`, never by summing |

### 4.1 Measure mapping and unit-price view (Phase 6)

Roadmap terms map onto the existing columns without renaming anything ([business_requirements.md](business_requirements.md) §3.1):

| Roadmap term | Warehouse column |
|---|---|
| `unit_price` | `unit_price_gross` (view) |
| `sales_amount` (= quantity × unit_price) | `gross_sales_amount` |
| `discount` | `discount_amount` |
| `net_sales` | `sales_amount` (net of discount, as delivered by the source) |
| `cost` | `cost_amount` |
| `profit` | `profit_amount` |

Identities: `gross_sales_amount − discount_amount = sales_amount` and `sales_amount − cost_amount = profit_amount` (checked by reconciliation check H07).

**`warehouse.v_fact_sales_measures`** (`sql/ddl/warehouse/09_v_fact_sales_measures.sql`, created by `init_db`, checked by `verify_schema`): one row per `fact_sales` row with the keys, all measures and

| Column | Expression |
|---|---|
| `unit_price_gross` | `gross_sales_amount / NULLIF(quantity, 0)` |
| `unit_price_net` | `sales_amount / NULLIF(quantity, 0)` |

Nothing is stored and `fact_sales` is unchanged. `NULLIF` makes the division safe (a zero quantity would give NULL); `ck_fact_sales_quantity` already guarantees `quantity > 0`. The prices are not rounded (exact formulas); round for display only. Real data (cloud): row 1 gives 130.98 for both prices (no discount); `unit_price_gross × quantity = gross_sales_amount` on all 9,994 rows.

---

## 5. Relationships

| From (fact) | To (dimension) | Cardinality | FK constraint |
|---|---|---|---|
| `fact_sales.order_date_key` | `dim_date.date_key` | many-to-one | `fk_fact_sales_order_date` |
| `fact_sales.ship_date_key` | `dim_date.date_key` | many-to-one (role-playing) | `fk_fact_sales_ship_date` |
| `fact_sales.customer_key` | `dim_customer.customer_key` | many-to-one | `fk_fact_sales_customer` |
| `fact_sales.product_key` | `dim_product.product_key` | many-to-one | `fk_fact_sales_product` |
| `fact_sales.location_key` | `dim_location.location_key` | many-to-one | `fk_fact_sales_location` |
| `fact_sales.ship_mode_key` | `dim_ship_mode.ship_mode_key` | many-to-one | `fk_fact_sales_ship_mode` |
| `fact_sales.batch_id` | `audit.batch_log.batch_id` | many-to-one, nullable (lineage, outside the star) | `fk_fact_sales_batch` (Phase 5) |

Dimensions never join to each other directly. All analysis goes through the fact, which keeps the star schema shape.

---

## 6. Slowly Changing Dimensions

- **Current choice: SCD Type 1** (overwrite in place, update `updated_at` in the ETL SQL). Implemented in Phase 5: within one batch the attributes of the latest order win (ties: the later line in the file); attributes are rewritten only when they differ; the Unknown members (key −1) are never updated; overwrites are reported by load check L09 ([etl_strategy.md](etl_strategy.md) §5).
- **Why not Type 2 yet:** profiling found no attribute changes over time. Each customer has one name and one segment; each product has one category and one sub-category. Type 2 would add complexity with nothing to track.
- **Extension point:** if a future batch changes an attribute, a dimension can move to Type 2 by adding `valid_from`, `valid_to` and `is_current` columns, without changing the fact grain.

---

## 7. Requirements Traceability

| Requirement | Fact columns | Dimension(s) |
|---|---|---|
| BR-01 Total revenue | `sales_amount` | – |
| BR-02 Total orders | `order_id` | – |
| BR-03 Products sold | `quantity`, `product_key` | `dim_product` |
| BR-04 Monthly performance | all measures | `dim_date` (`year_month`) |
| BR-05 Yearly performance | all measures | `dim_date` (`year`) |
| BR-06 Top products | `sales_amount`, `quantity` | `dim_product` (group by `product_key`) |
| BR-07 Top customers | `sales_amount`, `order_id`, `profit_amount` | `dim_customer` |
| BR-08 Sales by category | `sales_amount`, `profit_amount` | `dim_product` (`category`, `sub_category`) |
| BR-09 Sales by city/region | `sales_amount`, `order_id` | `dim_location` |
| BR-10 Average order value | `sales_amount`, `order_id` | any |
| BR-11 Discount analysis | `discount_rate`, `discount_amount`, `gross_sales_amount`, `profit_amount` | any |
| BR-12 Profit analysis | `profit_amount`, `cost_amount`, `sales_amount` | any |
| BR-13 Segment analysis | all measures | `dim_customer` (`segment`) |
| BR-14 Shipping lead time | `order_date_key`, `ship_date_key` | `dim_date` ×2, `dim_ship_mode` |
| BR-15 Ship-mode mix | `sales_amount`, `profit_amount` | `dim_ship_mode` |

Every business requirement is answerable from this model. A unit test checks that all of these columns exist in the schema spec.

---

## 8. Supporting Schemas (outside the star) – implemented in Phase 4

Created by `python -m src.database.init_db` (scripts `sql/ddl/audit/` and `sql/ddl/staging/`, applied in an explicit order after the warehouse DDL) and checked by `verify_schema`. **No staging or audit table has a foreign key into `warehouse`**, and nothing in Phase 4 writes to the star schema.

```mermaid
erDiagram
    BATCH_LOG ||--o{ STG_SALES_RAW : "batch_id"
    STG_SALES_RAW ||--o| STG_SALES_CLEAN : "batch_id, source_record_no"
    STG_SALES_RAW ||--o{ REJECTED_ROWS : "batch_id, source_record_no"
    BATCH_LOG ||--o{ DQ_RESULTS : "batch_id"
```

### 8.1 `audit.batch_log`: one row per extraction run

| Column | Type | Notes |
|---|---|---|
| `batch_id` | bigint identity | PK, `> 0` |
| `source_name`, `source_file` | varchar | `superstore`; path relative to the project when inside it |
| `file_sha256` | char(64), nullable | lower-case hex (CHECK); NULL only when the file could not be read (F01) |
| `file_size_bytes` | bigint, nullable | |
| `source_header` | jsonb, nullable | header as found (also stored when F04 fails) |
| `status` | varchar | `RUNNING` / `SUCCESS` / `FAILED` / `SKIPPED` (CHECK); `finished_at` required unless RUNNING. Only a `RUNNING` batch can be finalised (the code updates `WHERE status = 'RUNNING'`) |
| `rows_read`, `rows_staged`, `rows_valid`, `rows_rejected` | integer, nullable | `>= 0` |
| `rows_inserted`, `rows_updated`, `rows_unchanged` | integer, nullable | reserved for the warehouse load (always NULL in Phase 4) |
| `error_message` | text | at most 2,000 characters, password-scrubbed |
| `started_at`, `finished_at`, `updated_at` | timestamptz | |

Index `ix_batch_log_sha256_status` supports the "identical file already loaded" lookup.

### 8.2 `staging.stg_sales_raw`: every record, with its decoded field values (append-only by convention)

No project code deletes, truncates or updates these rows. This is not enforced by the database: the ETL role owns the table.

| Column | Type | Notes |
|---|---|---|
| `batch_id` | bigint | FK → `audit.batch_log` |
| `source_record_no` | integer | 1…n within the file; PK (`batch_id`, `source_record_no`) |
| `source_line_no` | integer | line on which the record ends |
| `raw_record` | jsonb | array of the decoded field values as strings, in source order, not trimmed or converted (CHECK: is an array). Value-level only: quoting, line endings and bytes are not kept; the CSV file (SHA-256 in `batch_log`) is the byte-level source of truth |
| `field_count` | integer | **STORED generated**: `jsonb_array_length(raw_record)` |
| `ingested_at` | timestamptz | |

### 8.3 `staging.v_stg_sales_raw_fields` and parse functions

View over `stg_sales_raw` with the 21 fields trimmed and named (`row_id` … `profit`), plus `row_id_int`, `order_date_parsed`, `ship_date_parsed`, `quantity_int`, `sales_num`, `discount_num`, `profit_num` and `postal_code_5`. The parse functions `staging.try_parse_int`, `try_parse_decimal4` and `try_parse_mdy_date` return NULL instead of raising. They are `LANGUAGE sql IMMUTABLE PARALLEL SAFE` and, since Phase 9, **not `STRICT`**: a `STRICT` SQL function whose body is a `CASE` cannot be inlined by the planner, so every call was a real function call. Each body already returns NULL for a NULL argument (the regular-expression test of its `CASE` is NULL, so the `CASE` returns NULL), so the results are identical; an integration test compares both definitions on every distinct source value plus edge cases. `init_db` replaces the definitions on an existing database (`CREATE OR REPLACE FUNCTION`), and `verify_schema` reports a function that is still `STRICT`.

### 8.4 `staging.stg_sales_clean`: typed valid records

One row per valid record. PK (`batch_id`, `source_row_id`), unique (`batch_id`, `source_record_no`), FK to the raw record. Columns and sizes mirror the warehouse (`order_id` varchar(20), `customer_name` varchar(100), `product_name` varchar(255), `postal_code` char(5), money as `numeric(12,4)`, `discount` `numeric(5,4)` …). CHECKs repeat the row rules (quantity > 0, sales > 0, 0 ≤ discount < 1, ship ≥ order date, 5-digit postal code, allowed segment/region/category/ship-mode values; `Unknown` is **not** allowed here).

### 8.5 `audit.rejected_rows`: why a record was not loaded

One row per (batch, record, rule, column): `rule_code` (`R01`–`R13`), `column_name` (NULL for whole-record rules), `raw_value` (the **untrimmed** original), `message`. Unique with `NULLS NOT DISTINCT` (PostgreSQL 15+), FK to the raw record.

### 8.6 `audit.dq_results`: one row per check per batch

`check_code` (`F01`…`I04`, unique per batch), `check_name`, `severity` (`BLOCKING`/`ROW`/`WARNING`/`INFO`), `status` (`PASS`/`FAIL`/`WARN`), `affected_count`, `details` (jsonb with examples and totals). The check catalogue is in [etl_strategy.md](etl_strategy.md) §9.1.

Object counts verified by `verify_schema`: 5 audit/staging tables, 33 primary/unique/check constraints, 4 foreign keys, 1 view, 3 functions.

### 8.7 Load tables – implemented in Phase 5

Created by `init_db` from `sql/ddl/load/01`–`04` (applied after the audit/staging DDL, idempotent) and checked by `verify_schema` ("Load objects PASSED"). They only reference `audit.batch_log` and each other.

```mermaid
erDiagram
    BATCH_LOG ||--o{ LOAD_LOG : "batch_id"
    LOAD_LOG ||--o{ LOAD_CHECK_RESULTS : "load_id"
    BATCH_LOG |o--o{ WATERMARK : "last_loaded_batch_id"
    LOAD_LOG |o--o{ WATERMARK : "last_load_id"
    BATCH_LOG |o--o{ FACT_SALES : "batch_id"
```

**`audit.load_log`**: one row per load attempt of one extraction batch.

| Column | Type | Notes |
|---|---|---|
| `load_id` | bigint identity | PK, `> 0` |
| `batch_id` | bigint | FK `fk_load_log_batch` → `audit.batch_log` |
| `source_name` | varchar(50) | |
| `status` | varchar(10) | `RUNNING` / `SUCCESS` / `FAILED` / `SKIPPED` (CHECK); `finished_at` required unless RUNNING. Only a `RUNNING` load is finalised |
| `reprocess` | boolean | true for `--reprocess` loads |
| `rows_clean`, `facts_inserted`, `facts_updated`, `facts_unchanged`, `facts_stale` | integer, nullable | `>= 0`; fact counts are recorded only for `SUCCESS` |
| `dimension_counts` | jsonb, nullable | object per dimension: rows in batch, inserted, updated, unchanged, written, examples |
| `error_message` | text | at most 2,000 characters, password-scrubbed |
| `started_at`, `finished_at`, `updated_at` | timestamptz | `started_at` = when the load row was inserted (after admission). Since Phase 7 (P7-01) `finished_at` and `updated_at` are the actual time (`clock_timestamp()`); `SUCCESS` rows written before Phase 7 hold the start of their work transaction, which is earlier than `started_at` |

Partial unique index `uq_load_log_batch_success (batch_id) WHERE status = 'SUCCESS' AND NOT reprocess`: at most one normal successful load per batch (reprocess loads may repeat). Index `ix_load_log_source_status (source_name, status)`.

**`audit.load_check_results`**: one row per check per load (`L01`–`L10`, unique per load), same shape as `dq_results`: `check_code`, `check_name`, `severity` (`BLOCKING`/`WARNING`/`INFO`), `status` (`PASS`/`FAIL`/`WARN`), `affected_count`, `details`, `checked_at` (since Phase 7 the actual time the result was recorded). FK `fk_load_check_results_load` → `audit.load_log`.

**`audit.watermark`**: one row per source. `source_name` PK; `last_loaded_batch_id` (FK `fk_watermark_batch`) and `last_load_id` (FK `fk_watermark_load`), both NULL until the first load (CHECK `ck_watermark_ids`); `last_order_date` (latest order date loaded, used by the late-arriving rule); `updated_at` (since Phase 7 the actual time of the last advance or reprocess, between the load's `started_at` and `finished_at`).

Object counts verified by `verify_schema`: 3 load tables, 15 primary/unique/check constraints, 5 foreign keys (including `fk_fact_sales_batch`), 2 indexes, 1 view (§8.8).

No table structure changed in Phase 7; existing audit rows were not rewritten.

### 8.8 `audit.v_incremental_load_audit` – implemented in Phase 7

Read-only view (`sql/ddl/load/05_v_incremental_load_audit.sql`, applied by `init_db` after the load tables, checked by `verify_schema` with the load objects). Nothing is stored; every value is derived from `batch_log`, `load_log`, `load_check_results`, `dq_results`, `watermark` and `stg_sales_clean`.

**Grain:** one row per extraction batch and load attempt. A batch with no load attempt (`SKIPPED` or `FAILED` extraction, or a `SUCCESS` batch not loaded yet) has one row with NULL load columns; a batch loaded several times (retry, reprocess) has one row per attempt. Check results are aggregated before the join, so they never multiply rows. Order with `ORDER BY source_name, batch_id, load_id`.

| Columns | Meaning |
|---|---|
| `source_name`, `batch_id`, `extraction_status`, `source_file`, `file_sha256`, `extraction_started_at` | The extraction batch (`batch_log.finished_at` is not shown: for a `SUCCESS` extraction it still records the transaction start) |
| `rows_read`, `rows_staged`, `rows_valid`, `rows_rejected` | Extraction counts |
| `extraction_failed_check_codes`, `extraction_warning_check_codes`, `extraction_error_message` | `dq_results` codes with status `FAIL` / `WARN` (text arrays, empty if none, NULL if no results) and the batch error or skip reason |
| `load_id`, `load_status`, `reprocess`, `load_started_at`, `load_finished_at` | The load attempt. `load_finished_at` is NULL while `RUNNING` and for rows whose stored `finished_at` is earlier than `started_at` (`SUCCESS` loads before Phase 7) |
| `rows_clean`, `facts_inserted`, `facts_updated`, `facts_unchanged`, `facts_stale`, `dimension_counts` | Load counts (fact counts only for `SUCCESS`) |
| `failed_check_codes`, `warning_check_codes`, `error_message` | `load_check_results` codes with status `FAIL` / `WARN` (empty if none, NULL if no results) and the load error |
| `watermark_advanced` | true for a `SUCCESS` normal load; false for `FAILED` loads and reprocesses; NULL while `RUNNING` or without a load |
| `previous_watermark_batch_id`, `new_watermark_batch_id`, `previous_last_order_date`, `new_last_order_date` | The watermark before and after the attempt, rebuilt from the loads of the source in `load_id` order: the highest batch of the earlier advancing loads, and the latest clean order date of those batches (the `GREATEST` rule of the advance). NULL before the first load; the `new_` values are NULL while `RUNNING` |
| `is_current_watermark_load` | The load is `audit.watermark.last_load_id` of its source **now**: the current watermark pointer, not a historical value. A load that was current turns false once a later load advances or reprocesses the watermark. All other columns describe the attempt itself and do not change after later loads |

### 8.9 Quality tables – implemented in Phase 8

Created by `init_db` from `sql/ddl/quality/01`–`02` (applied after the load DDL, idempotent) and checked by `verify_schema` ("Quality objects PASSED"). Both are **insert-only**: written only by `reconcile_warehouse --record` and `accept_quality_baseline` ([etl_strategy.md](etl_strategy.md) §9.5–9.6); no project code updates or removes their rows.

**`audit.quality_run`**: one row per recorded reconciliation run (exit 0 or 3).

| Columns | Meaning |
|---|---|
| `run_id` | Identity key |
| `source_name`, `expect_baseline` | The source reconciled and whether H09 ran |
| `snapshot_started_at`, `checks_finished_at`, `recorded_at`, `db_snapshot` | Start of the read-only snapshot (`now()` inside it), end of the last check, time of recording, `pg_current_snapshot()` |
| `passed`, `exit_code`, `read_only_verified` | Run outcome (`passed` = exit 0 and verified read-only) |
| `success_load_count`, `max_success_load_id` | `SUCCESS` loads visible in the snapshot (all sources) |
| `fingerprint_version`, `observed_fingerprint`, `fingerprint_tables` | The H14 fingerprint (`sha256-v1`) and its table digests |
| `results` | JSON object per check code: `name`, `severity`, `status`, `affected_count`, `details` |
| `h14_status`, `h14_outcome`, `compared_baseline_id` | The H14 result and the baseline it compared with |

Constraints keep the H14 columns equal to `results.H14` (`ck_quality_run_h14_values`), allow only the seven H14 outcomes with their status, and tie `passed` to exit 0 and the read-only proof. Index `ix_quality_run_source_snapshot (source_name, snapshot_started_at DESC)`.

**`audit.quality_baseline`**: insert-only history of trusted fingerprints per source; H14 uses the latest row (`effective_snapshot_at DESC, baseline_id DESC`, index `ix_quality_baseline_source_effective`).

| Columns | Meaning |
|---|---|
| `baseline_id`, `run_id`, `kind` | Identity key, the run it was made from, `automatic` (passed run, by `--record`) or `accepted` (failed H14, by `accept_quality_baseline`) |
| `source_name`, `effective_snapshot_at`, `fingerprint_version`, `fingerprint`, `fingerprint_tables`, `success_load_count`, `run_passed`, `run_h14_status` | Copied from the run; the composite foreign key `fk_quality_baseline_run` guarantees every copied value equals the run's |
| `accepted_by`, `accepted_db_user`, `reason`, `accepted_at` | Required exactly for `accepted` rows (`ck_quality_baseline_acceptance`) |
| `created_at` | Insert time |

`ck_quality_baseline_kind_run` allows `automatic` only for a passed run and `accepted` only for a run whose H14 failed, so a failed fingerprint can never become trusted automatically.

### 8.10 `audit.v_quality_check_history` – implemented in Phase 8

Read-only view (`sql/ddl/quality/03_v_quality_check_history.sql`, applied by `init_db` after the quality tables, checked by `verify_schema` with the quality objects). **Grain:** one row per recorded run and check code in its `results` (H09 only for `--expect-baseline` runs). Nothing is stored.

| Columns | Meaning |
|---|---|
| `run_id`, `source_name`, `snapshot_started_at`, `recorded_at`, `expect_baseline`, `run_passed`, `exit_code`, `read_only_verified`, `success_load_count` | The run |
| `check_code`, `check_name`, `severity`, `check_status`, `affected_count`, `details` | The check result |
| `h14_status`, `h14_outcome`, `compared_baseline_id` | The run's H14 result (repeated on each check row) |
| `baseline_id`, `baseline_kind`, `accepted_by`, `accepted_db_user`, `acceptance_reason`, `accepted_at` | The baseline made from this run, if any |
| `h14_detection`, `resolved_by_baseline_id` | NULL when H14 passed; for a failed H14 `open`, or `resolved` once a baseline of the source is effective at or after the run's snapshot (the earliest such baseline) |
