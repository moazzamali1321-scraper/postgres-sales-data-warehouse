# ETL Strategy

**Phase:** 1 – Design (updated in Phase 3 to match the implemented schema). **No ETL code has been written yet.**

---

## 1. Workflow Overview

```mermaid
sequenceDiagram
    autonumber
    participant P as pipeline.py
    participant F as data/incoming
    participant C as audit schema
    participant S as staging schema
    participant W as warehouse schema

    P->>F: Discover batch files (sorted by period)
    P->>C: Checksum already SUCCESS?
    alt already loaded
        C-->>P: yes, log SKIPPED
    else new or previously failed
        P->>C: INSERT batch_log (RUNNING)
        P->>S: TRUNCATE + COPY into stg_sales_raw
        P->>S: Transform into stg_sales_clean
        S->>C: Quarantine invalid rows to rejected_rows
        P->>C: Run DQ checks, write dq_results
        alt blocking check failed
            P->>W: ROLLBACK
            P->>C: batch_log FAILED + error
        else all blocking checks passed
            P->>W: UPSERT dimensions
            P->>W: UPSERT fact_sales
            P->>C: Reconcile, advance watermark
            P->>W: COMMIT
            P->>C: batch_log SUCCESS + counts
            P->>F: Move file to data/archive
        end
    end
```

---

## 2. Initial Load

| Step | Action |
|---|---|
| 1 | Verify the raw file's SHA-256 against [source_data.md](source_data.md) §2 |
| 2 | Split the raw file by Order Date: `batch_000_initial_2014-2016.csv` (6,682 lines) and `batch_001_2017-01.csv` … `batch_012_2017-12.csv` |
| 3 | Create the schemas, tables, constraints and the dimension Unknown members. ✅ **Done in Phase 3** by `python -m src.database.init_db` (`sql/ddl/warehouse/01–07`) |
| 4 | Populate `dim_date` (2014-01-01 → 2018-12-31, 1,826 rows). ✅ **Done in Phase 3** (`08_populate_dim_date.sql`) |
| 5 | Initialise `audit.watermark` with `last_order_date = NULL` |
| 6 | Run the pipeline on `batch_000`, which goes through exactly the same code path as an incremental batch |
| 7 | Reconcile the warehouse totals against the batch file |

The initial load is simply **the first batch**. There is no separate "full load" code path to maintain or test.

---

## 3. Staging Process

- `stg_sales_raw` is **truncated** at the start of each batch, then filled with `COPY … FROM STDIN (FORMAT csv, HEADER true, ENCODING 'WIN1252')` streamed by psycopg.
- Every column is stored as `TEXT`. Lineage columns are added: `batch_id`, `source_file`, `source_line_no`, `ingested_at`.
- **Header validation** happens before `COPY`: the file's header must match the 21 expected column names exactly, or the batch fails immediately with a clear error.
- Row count check: lines read from the file = rows in `stg_sales_raw`.

---

## 4. Transformations (`stg_sales_raw` → `stg_sales_clean`)

| Rule | Transformation | Addresses |
|---|---|---|
| T-01 | `TRIM` all text; empty strings → `NULL` | general |
| T-02 | `to_date(order_date, 'FMMM/FMDD/YYYY')`, same for ship date | DQ-12 |
| T-03 | `LPAD(postal_code, 5, '0')` | DQ-02 |
| T-04 | Cast `Row ID`, `Quantity` → integer; `Sales`, `Discount`, `Profit` → numeric | type safety |
| T-05 | Convert from Windows-1252 to UTF-8 (handled by `COPY … ENCODING`) | DQ-03 |
| T-06 | `gross_sales_amount = sales / (1 − discount)`. **Computed by PostgreSQL** (STORED generated column on `fact_sales`); not calculated in the transform | BR-11 |
| T-07 | `discount_amount = gross_sales_amount − sales`. **Computed by PostgreSQL** (generated column) | BR-11 |
| T-08 | `cost_amount = sales − profit`. **Computed by PostgreSQL** (generated column) | BR-12 |
| T-09 | `date_key = to_char(date, 'YYYYMMDD')::int` for order and ship date | dim_date lookup |
| T-10 | In-batch dedup: `DISTINCT ON (source_row_id)`, keeping the highest `source_line_no` | duplicate handling |

The transform therefore produces only the source measures (`sales`, `quantity`, `discount`, `profit`); the three derived measures are always consistent with them. Formulas confirmed in Phase 3 against `business_requirements.md` §3 (Sales is net of discount).

Casting is done with **safe validation first** (regex or `pg_input_is_valid` on PostgreSQL 16+, with a regex fallback for older versions). A bad value therefore sends its row to quarantine instead of aborting the batch.

---

## 5. Dimension Loading

Order: `dim_ship_mode` → `dim_customer` → `dim_product` → `dim_location` (any order works, but all run **before** the fact).

```sql
-- Pattern only (illustrative, not yet implemented)
INSERT INTO warehouse.dim_customer (customer_id, customer_name, segment)
SELECT DISTINCT customer_id, customer_name, segment
FROM staging.stg_sales_clean
ON CONFLICT (customer_id) DO UPDATE
SET customer_name = EXCLUDED.customer_name,
    segment       = EXCLUDED.segment,
    updated_at    = now()
WHERE (dim_customer.customer_name, dim_customer.segment)
      IS DISTINCT FROM (EXCLUDED.customer_name, EXCLUDED.segment);
```

- **SCD Type 1:** attributes are overwritten only when they actually changed (`IS DISTINCT FROM`), so unchanged rows are not rewritten.
- Conflict targets are the business keys: `customer_id`; (`product_id`, `product_name`); (`country`, `state`, `city`, `postal_code`); `ship_mode_name`.

---

## 6. Fact Loading

1. Join `stg_sales_clean` to every dimension on its business key to get surrogate keys. A missed lookup in a **non-date** dimension falls back to `-1` (Unknown) and is counted as a DQ failure. `dim_date` has no Unknown member: order and ship dates must match a real date (rows with bad dates were already quarantined).
2. `INSERT … ON CONFLICT (source_row_id) DO UPDATE … WHERE … IS DISTINCT FROM …`. Insert and update only the source columns (`quantity`, `sales_amount`, `discount_rate`, `profit_amount`, keys, `order_id`, `batch_id`) and set `updated_at = now()`. `gross_sales_amount`, `discount_amount` and `cost_amount` are generated columns: PostgreSQL rejects writes to them and recalculates them automatically.
3. `RETURNING (xmax = 0) AS inserted` counts **inserted vs updated** rows. Unchanged rows = clean rows − inserted − updated.
4. Store the counts in `audit.batch_log`.

**Why `INSERT … ON CONFLICT` rather than `MERGE`?** It works on every supported PostgreSQL version (9.5+), whereas `MERGE` needs 15+. Both environments (16.16 cloud, 17.12 local) support either, but `ON CONFLICT` keeps the design portable.

---

## 7. Incremental Loading and Watermark Strategy

The source has **no `last_updated` column** (DQ-13), so change detection uses an **Order Date high-water mark plus a look-back window**:

| Element | Design |
|---|---|
| Watermark table | `audit.watermark(source_name PK, last_order_date, last_batch_id, updated_at)` |
| Selection rule | Process clean rows where `order_date > last_order_date − lookback_days` (or all rows when the watermark is NULL) |
| Look-back window | Configurable `ETL_LOOKBACK_DAYS` (default **7**) to capture late-arriving or corrected lines from the previous period |
| Older rows | Rows dated before the look-back window are **not silently dropped**: they are logged in `dq_results` as late-arriving and, by default, still UPSERTed |
| Advancing | `last_order_date = MAX(order_date)` of the batch, updated **inside the same transaction** as the fact load, so it can never move ahead of committed data |
| Idempotency | A re-run of any batch produces zero new rows: file-level checksum skip plus row-level UPSERT |

```mermaid
flowchart LR
    W[(audit.watermark<br/>last_order_date)] --> R{order_date vs<br/>watermark − lookback}
    R -->|newer| N[Insert as new]
    R -->|inside look-back| U[UPSERT<br/>update if changed]
    R -->|older than look-back| L[Flag late-arriving<br/>then UPSERT]
    N --> M[Advance watermark<br/>in same transaction]
    U --> M
    L --> M
```

**Testing incremental behaviour (later phase):** a test-only replay batch will contain (a) rows already loaded, (b) a changed value on a loaded row, and (c) a brand-new row. Expected result: 0 duplicates, 1 update, 1 insert.

---

## 8. Duplicate Handling

| Level | Type of duplicate | Mechanism |
|---|---|---|
| File | Same file delivered twice | SHA-256 registry in `audit.batch_log`, so the batch is `SKIPPED` |
| Batch | Same `Row ID` twice within one file | `DISTINCT ON (source_row_id)` in the clean step, with the count logged |
| Across batches | Same `Row ID` in a later file (overlap or replay) | `ON CONFLICT (source_row_id) DO UPDATE` |
| Dimensions | Same business key in many rows | `SELECT DISTINCT` + `ON CONFLICT` on the business key |
| Content | Identical lines with **different** Row IDs (DQ-06: Row IDs 3406/3407) | **Approved rule:** both rows are loaded, because Row ID is the record identity. DQ-C09 records a **warning** listing the Row IDs. Neither row is deleted or merged |

---

## 9. Data Quality Validation

| Check | Rule | Severity | On failure |
|---|---|---|---|
| DQ-C01 | Header matches the expected 21 columns | Blocking | Fail batch |
| DQ-C02 | Required fields not NULL (Row ID, Order ID, dates, Customer ID, Product ID, Sales, Quantity) | Row-level | Quarantine row |
| DQ-C03 | Dates parse and ship date ≥ order date | Row-level | Quarantine row |
| DQ-C04 | Quantity > 0, Sales > 0, 0 ≤ Discount < 1 | Row-level | Quarantine row |
| DQ-C05 | Postal code is 5 digits after padding | Row-level | Quarantine row |
| DQ-C06 | Region, Segment, Ship Mode, Category in allowed value lists | Row-level | Quarantine row |
| DQ-C07 | Rejected rows ≤ `ETL_MAX_REJECT_PCT` of the batch (default 5%) | Blocking | Fail batch |
| DQ-C08 | No Unknown (`-1`) customer, product, location or ship-mode keys in `fact_sales` for this batch | Blocking | Fail batch |
| DQ-C09 | Content duplicates with different Row IDs | Warning | Log the Row IDs in `dq_results`; load all rows |
| DQ-C10 | Late-arriving rows (older than the look-back) | Warning | Log only |
| DQ-C11 | **Reconciliation:** clean rows = inserted + updated + unchanged | Blocking | Fail batch |
| DQ-C12 | **Reconciliation:** `SUM(sales)`, `SUM(profit)`, `SUM(quantity)` in clean staging = the same sums in `fact_sales` for this batch's Row IDs | Blocking | Fail batch |
| DQ-C13 | Post-load warehouse checks: PK uniqueness, FK orphans = 0, business-key uniqueness | Blocking | Fail batch |

Full-history reconciliation (after all batches are loaded) must match the raw-file baseline in [business_requirements.md](business_requirements.md) §4.

---

## 10. Error Handling and Logging

| Concern | Approach |
|---|---|
| Transactions | One transaction per batch for dimensions + fact + watermark. Any exception triggers `ROLLBACK` |
| Batch status | `batch_log` is written in a **separate** short transaction, so a `FAILED` status survives the rollback |
| Exceptions | Custom exception classes (e.g. `SchemaMismatchError`, `DataQualityError`) are caught at the pipeline level, logged with the batch ID, and re-raised so the exit code is non-zero |
| Re-runs | A failed file stays in `incoming/`. After the cause is fixed, re-running processes it again safely, because nothing was committed |
| Logging | Python `logging` with a format of timestamp, level, module and batch ID, written to the console and to a rotating file in `logs/` |
| Log levels | INFO: batch start/end and counts · WARNING: DQ warnings, late rows · ERROR: failures with stack trace |
| Secrets | Connection strings are never logged; the password is masked |
| SQL safety | Parameterised queries for all values. Identifiers come only from code constants, never from file content |

---

## 11. Configuration (planned `.env` keys)

| Key | Example | Purpose |
|---|---|---|
| `DB_HOST` / `DB_PORT` | `localhost` / `5432` | Connection |
| `DB_NAME` | `sales_warehouse` | Target database |
| `DB_USER` / `DB_PASSWORD` | – | Credentials (never committed) |
| `ETL_LOOKBACK_DAYS` | `7` | Watermark look-back |
| `ETL_MAX_REJECT_PCT` | `5` | Reject threshold |
| `LOG_LEVEL` | `INFO` | Logging verbosity |

---

## 12. Approved Rules (2026-12-24)

| # | Rule |
|---|---|
| R-01 | The raw source file is **never modified**. Every correction is a documented transformation (§4) applied to staged copies |
| R-02 | Incremental loads are **idempotent**: re-running any batch creates no duplicates (§7, §8) |
| R-03 | Late-arriving rows are flagged (DQ-C10) and UPSERTed, never silently dropped (§7) |
| R-04 | Source-to-warehouse reconciliation (DQ-C11, DQ-C12) is mandatory for every batch, plus a full-history check |
| R-05 | Product business key = (`product_id`, `product_name`) for the dimension UPSERT and the fact lookup (re-verified in Phase 3: 32 IDs carry two distinct, concurrently sold products) |
| R-06 | DQ-06 duplicates (Row IDs 3406/3407) are both loaded, with a warning |
| R-07 | Cloud test results and local Windows results are reported separately |

## 13. Remaining Tunable Defaults

These can be changed through `.env` without a code change:

1. **Look-back window:** default 7 days (`ETL_LOOKBACK_DAYS`)
2. **Reject threshold:** default 5% (`ETL_MAX_REJECT_PCT`)
