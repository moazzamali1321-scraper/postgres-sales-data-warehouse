# Data Model – Initial Star Schema Proposal

**Phase:** 1 – Design only. **No tables have been created.**
**Target schema:** `warehouse` (PostgreSQL)

---

## 1. Design Decisions at a Glance

| Decision | Choice | Reason |
|---|---|---|
| Modelling approach | Kimball star schema | Simple joins and fast aggregation for BI |
| Fact grain | **One row per source order line** (`Row ID`) | The lowest level available. Order + product is not unique (DQ-07) |
| Keys | Integer surrogate keys on every dimension, natural business keys kept as unique columns | Isolates the warehouse from source key problems (e.g. reused Product IDs) |
| Date key | Smart integer `YYYYMMDD` | Readable, sortable, standard practice |
| `dim_store` | **Not created.** Replaced by `dim_location` | The source has no stores; it has a ship-to geography with sales regions |
| Additional dimensions | `dim_location` (required), `dim_ship_mode` (small, recommended) | Location varies per order, not per customer (DQ-08); ship mode supports BR-14/15 |
| Degenerate dimension | `order_id` on the fact | Orders have no attributes beyond what the dimensions already hold |
| Role-playing dimension | `dim_date` used twice (order date, ship date) | One date table, two relationships |
| History handling | SCD Type 1 (overwrite) for now | The source has no attribute change history ([§6](#6-slowly-changing-dimensions)) |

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
        bigint sales_key PK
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
        numeric gross_sales_amount
        numeric discount_amount
        numeric profit_amount
        numeric cost_amount
        bigint batch_id
        timestamptz loaded_at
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
        smallint iso_week
        boolean is_weekend
    }
    DIM_CUSTOMER {
        integer customer_key PK
        varchar customer_id UK "business key"
        varchar customer_name
        varchar segment
        timestamptz created_at
        timestamptz updated_at
    }
    DIM_PRODUCT {
        integer product_key PK
        varchar product_id "business key part 1"
        varchar product_name "business key part 2"
        varchar category
        varchar sub_category
        timestamptz created_at
        timestamptz updated_at
    }
    DIM_LOCATION {
        integer location_key PK
        varchar country "business key part 1"
        varchar region
        varchar state "business key part 2"
        varchar city "business key part 3"
        char postal_code "business key part 4"
        timestamptz created_at
        timestamptz updated_at
    }
    DIM_SHIP_MODE {
        smallint ship_mode_key PK
        varchar ship_mode_name UK "business key"
        timestamptz created_at
    }
```

---

## 3. Dimension Tables

All surrogate keys are `GENERATED ALWAYS AS IDENTITY`, except `dim_date.date_key`, which is derived from the date. Every dimension also gets an **"Unknown" member with key `-1`**, so a fact row always has a valid foreign key even if a lookup fails.

### 3.1 `dim_date`

| Column | Type | Notes |
|---|---|---|
| `date_key` **PK** | integer | `YYYYMMDD`, e.g. 20161108 |
| `full_date` **UK** | date | |
| `year`, `quarter`, `month` | smallint | |
| `month_name` | varchar(10) | e.g. November |
| `year_month` | char(7) | `YYYY-MM`, for monthly reporting (BR-04) |
| `day_of_month`, `day_of_week`, `iso_week` | smallint | ISO conventions |
| `day_name` | varchar(10) | |
| `is_weekend` | boolean | |

- **Population:** generated (not sourced) with `generate_series` for 2014-01-01 → 2018-12-31, which covers order dates and ship dates (latest ship date is 2018-01-05).
- **Business key:** `full_date`.

### 3.2 `dim_customer`

| Column | Type | Notes |
|---|---|---|
| `customer_key` **PK** | integer | surrogate |
| `customer_id` **UK** | varchar(20) | business key, e.g. CG-12520 |
| `customer_name` | varchar(100) | |
| `segment` | varchar(20) | Consumer / Corporate / Home Office; CHECK constraint |
| `created_at`, `updated_at` | timestamptz | audit |

- Expected rows: **793** (+1 unknown). Profiling confirmed one name and one segment per Customer ID.
- City and state are deliberately **not** customer attributes (DQ-08).

### 3.3 `dim_product`

| Column | Type | Notes |
|---|---|---|
| `product_key` **PK** | integer | surrogate |
| `product_id` | varchar(20) | business key part 1 |
| `product_name` | varchar(255) | business key part 2 |
| `category` | varchar(30) | 3 values |
| `sub_category` | varchar(30) | 17 values |
| `created_at`, `updated_at` | timestamptz | audit |
| **UNIQUE** (`product_id`, `product_name`) | | composite business key |

- Expected rows: **1,894** (+1 unknown).
- **Why a composite business key?** 32 Product IDs each carry two different product names, and those pairs also have different list prices, so they are genuinely different products sharing a code (DQ-04). Keying on Product ID alone would merge them and misstate product rankings (BR-06).
- Category → Sub-Category → Product is kept **denormalised** in this one table (a star, not a snowflake).

### 3.4 `dim_location` (replaces `dim_store`)

| Column | Type | Notes |
|---|---|---|
| `location_key` **PK** | integer | surrogate |
| `country` | varchar(50) | United States |
| `region` | varchar(20) | Central / East / South / West |
| `state` | varchar(50) | |
| `city` | varchar(100) | |
| `postal_code` | char(5) | zero-padded (DQ-02) |
| `created_at`, `updated_at` | timestamptz | audit |
| **UNIQUE** (`country`, `state`, `city`, `postal_code`) | | composite business key |

- Expected rows: **632** (+1 unknown).
- Hierarchy for drill-down (BR-09): Country → Region → State → City → Postal Code. Profiling found that each city maps to exactly one region.
- Represents the **ship-to sales location of the order**, which is the closest real equivalent of a "store / sales region" in this dataset.

### 3.5 `dim_ship_mode`

| Column | Type | Notes |
|---|---|---|
| `ship_mode_key` **PK** | smallint | surrogate |
| `ship_mode_name` **UK** | varchar(20) | business key |
| `created_at` | timestamptz | |

- Expected rows: **4** (+1 unknown). Supports BR-14 and BR-15.
- *Alternative considered:* keeping ship mode as a text column on the fact. A small dimension was preferred because it keeps the fact narrow and the model consistent.

---

## 4. Fact Table – `fact_sales`

**Grain:** one row per order line in the source (`Row ID`).

| Column | Type | Role |
|---|---|---|
| `sales_key` **PK** | bigint identity | surrogate key |
| `source_row_id` **UK** | integer | business key: source `Row ID`; the **UPSERT conflict target** |
| `order_id` | varchar(20) | degenerate dimension (BR-02, BR-10) |
| `order_date_key` **FK** | integer → `dim_date` | role: order date |
| `ship_date_key` **FK** | integer → `dim_date` | role: ship date |
| `customer_key` **FK** | integer → `dim_customer` | |
| `product_key` **FK** | integer → `dim_product` | |
| `location_key` **FK** | integer → `dim_location` | |
| `ship_mode_key` **FK** | smallint → `dim_ship_mode` | |
| `quantity` | integer | additive measure, CHECK > 0 |
| `sales_amount` | numeric(12,4) | additive; net revenue, CHECK > 0 |
| `discount_rate` | numeric(5,4) | non-additive; CHECK 0 ≤ x < 1 |
| `gross_sales_amount` | numeric(14,4) | additive; derived |
| `discount_amount` | numeric(14,4) | additive; derived |
| `profit_amount` | numeric(12,4) | additive; may be negative |
| `cost_amount` | numeric(14,4) | additive; derived |
| `batch_id` | bigint → `audit.batch_log` | lineage: which load wrote or last changed the row |
| `loaded_at`, `updated_at` | timestamptz | audit |

**Constraints (planned):** CHECK `ship_date_key >= order_date_key`; all FKs NOT NULL (an unknown member is used instead of NULL).

**Indexes (planned):** a B-tree on each FK column, plus on `order_id`. The table is small (about 10k rows), so further indexing is unnecessary until the analytical queries are profiled.

**Measure additivity:**

| Measure | Additive across all dimensions? |
|---|---|
| quantity, sales, gross sales, discount amount, profit, cost | ✅ Fully additive |
| discount_rate | ❌ Non-additive: report as a weighted average (`SUM(discount_amount)/SUM(gross_sales_amount)`) |
| AOV, margin % | ❌ Ratios: always computed from additive sums, never stored |

---

## 5. Relationships

| From (fact) | To (dimension) | Cardinality | Join |
|---|---|---|---|
| `fact_sales.order_date_key` | `dim_date.date_key` | many-to-one | inner |
| `fact_sales.ship_date_key` | `dim_date.date_key` | many-to-one | inner (role-playing) |
| `fact_sales.customer_key` | `dim_customer.customer_key` | many-to-one | inner |
| `fact_sales.product_key` | `dim_product.product_key` | many-to-one | inner |
| `fact_sales.location_key` | `dim_location.location_key` | many-to-one | inner |
| `fact_sales.ship_mode_key` | `dim_ship_mode.ship_mode_key` | many-to-one | inner |

Dimensions never join to each other directly. All analysis goes through the fact, which keeps the star schema shape.

---

## 6. Slowly Changing Dimensions

- **Current choice: SCD Type 1** (overwrite in place, update `updated_at`).
- **Why not Type 2 yet:** profiling found no attribute changes over time. Each customer has one name and one segment, and each product has one category and one sub-category. Type 2 would add complexity with nothing to track.
- **Extension point:** if a future batch changes an attribute (e.g. a customer's segment), the design can move that dimension to Type 2 by adding `valid_from`, `valid_to` and `is_current` columns, without changing the fact grain.

---

## 7. Requirements Traceability

| Requirement | Fact columns | Dimension(s) |
|---|---|---|
| BR-01 Total revenue | `sales_amount` | – |
| BR-02 Total orders | `order_id` | – |
| BR-03 Products sold | `quantity`, `product_key` | `dim_product` |
| BR-04 Monthly performance | all measures | `dim_date` (`year_month`) |
| BR-05 Yearly performance | all measures | `dim_date` (`year`) |
| BR-06 Top products | `sales_amount`, `quantity` | `dim_product` |
| BR-07 Top customers | `sales_amount`, `order_id`, `profit_amount` | `dim_customer` |
| BR-08 Sales by category | `sales_amount`, `profit_amount` | `dim_product` (`category`, `sub_category`) |
| BR-09 Sales by city/region | `sales_amount`, `order_id` | `dim_location` |
| BR-10 Average order value | `sales_amount`, `order_id` | any |
| BR-11 Discount analysis | `discount_rate`, `discount_amount`, `gross_sales_amount`, `profit_amount` | any |
| BR-12 Profit analysis | `profit_amount`, `cost_amount`, `sales_amount` | any |
| BR-13 Segment analysis | all measures | `dim_customer` (`segment`) |
| BR-14 Shipping lead time | `order_date_key`, `ship_date_key` | `dim_date` ×2, `dim_ship_mode` |
| BR-15 Ship-mode mix | `sales_amount`, `profit_amount` | `dim_ship_mode` |

Every business requirement is answerable from this model without changing it.

---

## 8. Supporting Schemas (outside the star)

| Schema | Tables (planned) | Purpose |
|---|---|---|
| `staging` | `stg_sales_raw`, `stg_sales_clean` | Landing and cleansing area ([etl_strategy.md](etl_strategy.md)) |
| `audit` | `batch_log`, `watermark`, `rejected_rows`, `dq_results` | Load control, auditing, quarantine, DQ results |
