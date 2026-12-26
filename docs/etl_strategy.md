# ETL Strategy

**Phase:** 1 – Design (updated in Phase 3 to match the implemented schema, and in Phase 4 to match the implemented extraction and staging stage).

**Implementation status:** extraction, staging and validation (§3, §4.1, §9.1) are **implemented in Phase 4** (`python -m src.etl.extract_stage`). Dimension and fact loading (§5–§7) are **not implemented yet**; nothing is written to the `warehouse` schema.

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
        P->>S: COPY (append) into stg_sales_raw as JSONB arrays
        S->>C: Record invalid records in rejected_rows (R01-R13)
        P->>S: Load valid records into stg_sales_clean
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

Phase 4 implements the steps up to and including `dq_results` (the extraction stage, §3). The `warehouse` steps and file archiving are designed here but belong to a later phase.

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

## 3. Extraction and Staging (implemented in Phase 4)

Command: `python -m src.etl.extract_stage [--file PATH] [--force] [--dry-run] [--test]`. Code: `src/etl/`; SQL: `sql/transform/`, `sql/quality/`.

### 3.1 Run sequence

| Step | What happens | Where it is committed |
|---|---|---|
| 1 | Take the advisory lock `pg_try_advisory_lock(hashtext('sales_warehouse:extract_stage:superstore'))`. If another run holds it, exit **5** without writing anything | – |
| 2 | Mark any batch of this source still `RUNNING` (a crashed run) as `FAILED` ("Abandoned …") | control connection (autocommit) |
| 3 | Insert a `RUNNING` row in `audit.batch_log` (file path, SHA-256, size) | control connection, committed immediately |
| 4 | If a `SUCCESS` batch already has the same SHA-256: mark this batch `SKIPPED`, exit **0**. `--force` loads it again as a new batch | control connection |
| 5 | File checks **F01–F07** (blocking). Python reads the whole file once and counts the records independently (for B01) | – |
| 6 | **One work transaction:** `COPY` every record into `staging.stg_sales_raw` → rejection rules **R01–R13** into `audit.rejected_rows` → valid records into `staging.stg_sales_clean` → checks **B01–B04, W01–W05, I01–I04** → batch `SUCCESS` with counts (only if the batch is still `RUNNING`, see below) → results into `audit.dq_results` → `COMMIT` | work connection |
| 7 | On any blocking failure or error: `ROLLBACK` the work transaction, then write `FAILED`, the error message and every check result computed so far with a **separate** write, so the failure record survives. This also applies to unexpected errors after step 3 but outside the work transaction (for example a file that cannot be read during the checks) | control connection |

Exit codes: 0 success/skipped · 1 configuration · 2 cannot connect · 3 blocking check failed · 4 unexpected runtime or database error · 5 another run in progress. `--dry-run` runs F01–F07 only and never connects to the database.

**Unexpected errors (exit 4).** Any unexpected runtime or database error returns exit code 4, including errors before a batch exists (for example the audit tables were never created) or outside the work transaction. Messages have the database password removed; the full traceback is logged at `DEBUG` level only (`LOG_LEVEL=DEBUG`). If a batch exists and is still `RUNNING`, it is marked `FAILED`. If recording the failure itself fails (for example the connection was lost), the result and log keep **both** errors, the batch stays `RUNNING`, and the next run marks it `FAILED` as abandoned. Problems after the commit (such as writing the summary log) cannot turn a committed `SUCCESS` into a failure.

**Safe status transitions.** `finish_batch` only finalises a batch whose status is still `RUNNING` (`… WHERE batch_id = … AND status = 'RUNNING'`) and reports whether exactly one row changed. If the advisory lock is lost (its control connection drops), another run may mark the batch `FAILED` as abandoned while the work transaction is still running. The work transaction then finds the batch no longer `RUNNING`, rolls back everything it staged and reports `FAILED` (exit 4), so a false `SUCCESS` cannot be committed. Whichever writer reaches the batch row first wins, because the UPDATE takes the row lock and the other writer re-checks the status after it commits. No additional transaction-level advisory lock is needed for this.

### 3.2 Raw staging: `staging.stg_sales_raw`

- **Append-only (by convention).** No project code runs `TRUNCATE` or `DELETE` on staging: every batch's records stay, keyed by (`batch_id`, `source_record_no`), and a new batch never changes earlier ones.
- **Append-only is a code convention, not a database guarantee.** No production SQL or Python deletes, truncates or updates staging rows (static unit tests check `sql/` and `src/` for `DELETE`/`DROP`/`TRUNCATE`). The database does not enforce it: the ETL role owns the staging tables and could still delete or change them, for example through a manual query. Enforcing it (a separate least-privilege role or a blocking trigger) is not part of Phase 4.
- Each record is stored as Python's `csv` module (strict mode) parsed it: a JSONB array of strings in `raw_record`, one element per field, in source order, with no trimming, padding or type conversion (leading zeros, spaces and empty strings are kept).
- **What "lossless" means here: value level, not byte level.** The table preserves every record, its field count and its decoded field values (Windows-1252 bytes decoded to text, including line breaks inside quoted fields). It does **not** preserve the original byte representation: which fields were quoted, doubled quotes (`""` is stored as `"`), the delimiters, the line-ending style (CRLF vs LF) or the byte encoding. The header row is stored once per batch in `audit.batch_log.source_header`. The CSV file itself, identified by its SHA-256 in `audit.batch_log` (and checked against `<file>.sha256` by F02), remains the byte-level source of truth.
- `field_count` is an `integer` **STORED generated column** computed by PostgreSQL (`jsonb_array_length`), so malformed records with 20, 22, 0 or 40,000 fields are preserved and visible, then rejected by R01.
- `source_line_no` is the file line on which the record ends (records can span lines inside quotes).
- The file is decoded as Windows-1252 line by line in Python; an undefined byte (F03) or a NUL character (F06, which JSONB cannot store) fails the batch with the line number.

### 3.3 Typed view and clean staging

- `staging.v_stg_sales_raw_fields` exposes the 21 fields **trimmed** (`btrim(x, E' \t\r\n')`) with readable names, plus parsed values from three functions that **never raise**: `staging.try_parse_int`, `staging.try_parse_decimal4` and `staging.try_parse_mdy_date` (strict M/D/YYYY, real calendar dates, independent of the server's `DateStyle`).
- `staging.stg_sales_clean` holds one typed row per valid record (no rejected_rows entry), with column sizes and allowed-value checks matching the warehouse. Postal codes with 4 digits are left-padded to 5 (`lpad`).

### 3.4 Duplicate Row IDs within a batch (approved v3 rule)

Occurrences are grouped by the **whole-number value** of their trimmed first field (so `106`, ` 106` and `0106` are the same Row ID; decision V2). Every occurrence takes part, whether valid, invalid or malformed (a record with the wrong field count whose first field parses; decision V1). Within each group, only the occurrence with the **highest `source_record_no`** (the latest record in the file) is a candidate for clean staging; every earlier occurrence gets **R12** in addition to any other rule it breaks, so it can never be promoted. If the latest occurrence is itself invalid (or malformed), that Row ID has no clean row. All occurrences stay in raw staging. Implemented in `sql/transform/03_reject_duplicate_row_ids.sql`, which runs after the record-level rules.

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
| T-10 | In-batch dedup (Phase 1 design: `DISTINCT ON (source_row_id)`, highest `source_line_no`). **As implemented in Phase 4: rule R12** (§3.4), ordered by `source_record_no` | duplicate handling |

**Phase 4 status:** T-01 (trimming; required values are rejected by R02 rather than set to NULL), T-02 (strict M/D/YYYY parsing, implemented without `to_date`), T-03 (padding of 4-digit codes), T-04 (validated casts) and T-05 (Windows-1252 decoding, done in Python) are implemented in the staging view and `stg_sales_clean`. T-10 is implemented as rule R12 (§3.4), which differs from the Phase 1 design in three ways: occurrences are ordered by `source_record_no` (the record's position in the file, which is also the order of its starting line) rather than `source_line_no`; Row IDs are compared by trimmed whole-number value, and malformed records whose first field parses take part (decisions V1, V2); every earlier occurrence is **rejected and listed** in `rejected_rows` instead of being silently dropped by `DISTINCT ON`, and if the latest occurrence is itself invalid, that Row ID gets no clean row. T-06–T-09 belong to the warehouse load.

The transform therefore produces only the source measures (`sales`, `quantity`, `discount`, `profit`); the three derived measures are always consistent with them. Formulas confirmed in Phase 3 against `business_requirements.md` §3 (Sales is net of discount).

Casting is done with **safe validation first**: regex checks inside the three `staging.try_parse_*` functions, which return NULL instead of raising (works on PostgreSQL 15+). A bad value therefore sends its record to `audit.rejected_rows` instead of aborting the batch.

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
| Batch | Same `Row ID` twice within one file | Rule **R12** (§3.4, implemented in Phase 4): only the occurrence with the highest `source_record_no` can be clean (and only if it passes every rule); every earlier occurrence is kept in raw staging and listed in `rejected_rows` with R12 |
| Across batches | Same `Row ID` in a later file (overlap or replay) | `ON CONFLICT (source_row_id) DO UPDATE` |
| Dimensions | Same business key in many rows | `SELECT DISTINCT` + `ON CONFLICT` on the business key |
| Content | Identical lines with **different** Row IDs (DQ-06: Row IDs 3406/3407) | **Approved (DQ-06):** both rows are loaded, because Row ID is the record identity. Check **W01** (Phase 4; designed as DQ-C09) records a **warning** listing the Row IDs. Neither row is deleted or merged |

---

## 9. Data Quality Validation

### 9.1 Extraction-stage checks (implemented in Phase 4)

Every batch writes one `audit.dq_results` row per check: **33 rows** for a batch that reaches the end. Status rules: BLOCKING/ROW → `FAIL` when the affected count is above 0; WARNING → `WARN`; INFO → always `PASS`.

| Codes | Severity | Checks | On failure |
|---|---|---|---|
| F01–F07 | Blocking | File readable · SHA-256 matches `<file>.sha256` when present · Windows-1252 decoding · exact 21-column header · at least one record · no NUL · strict CSV quoting | Batch `FAILED`, nothing staged |
| R01–R13 | Row | 21 fields · required values · Row ID positive integer · M/D/YYYY dates · ship ≥ order date · quantity positive integer · sales > 0 (≤ 4 decimals) · 0 ≤ discount < 1 · profit (≤ 4 decimals) · postal code 4–5 digits · allowed values · duplicate Row ID superseded (R12) · fits column size | Record listed in `rejected_rows` (one row per rule and column); not loaded into clean staging |
| B01 | Blocking | Python's independent record count = records staged, numbered 1…n | Batch `FAILED` |
| B02 | Blocking | Every staged record is valid **or** rejected, never both, never neither | Batch `FAILED` |
| B03 | Blocking | `rejected × 100 ≤ ETL_MAX_REJECT_PCT × staged` (exact integer/decimal arithmetic; 5% passes at exactly 5%) | Batch `FAILED` |
| B04 | Blocking | **Exact numeric reconciliation inside PostgreSQL:** sum of sales, profit (numeric) and quantity (bigint), plus the set of distinct Order IDs, in `stg_sales_clean` = the same values computed from the raw JSONB of the same records (both `EXCEPT` directions) | Batch `FAILED` |
| W01–W05 | Warning | Identical lines with different Row IDs (valid rows equal in all 20 business columns after trimming and typing) · Product ID with several names · customer with several names/segments · product with several categories · city in several regions | Logged with examples |
| I01–I04 | Info | Postal codes padded · Order ID year ≠ order-date year · values trimmed · valid-row totals | Logged |

**Results on the real Sample Superstore file** (cloud; locally confirmed on 2026-12-26: `SUCCESS`, 9,994 read / staged / valid, 0 rejected, identical re-run `SKIPPED`): all F, R and B checks pass; 9,994 read = staged = valid, 0 rejected; W01 = 1 group: Row IDs 3406/3407 (source issue **DQ-06**; approved: both loaded, warning only), W02 = 32, W03–W05 = 0; I01 = 438, I02 = 7, I03 = 16, I04 = 9,994. B04 totals: sales 2,297,200.8603, profit 286,397.0217, quantity 37,873, 5,009 distinct orders (both sides).

### 9.2 Warehouse-load checks (design; later phase)

The DQ-C IDs below are the Phase 1 design. DQ-C01–C07 and DQ-C09 are now covered by F04, R02–R11, B03 and W01; the remaining checks apply to the warehouse load.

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
| Transactions | Extraction (Phase 4): one work transaction per batch for COPY + rejections + clean load + checks + `SUCCESS`. Warehouse load (later): one transaction per batch for dimensions + fact + watermark. Any exception triggers `ROLLBACK` |
| Concurrency | Per-source advisory lock; a second run exits with code 5 and writes nothing. A `RUNNING` batch left by a crash is marked `FAILED` by the next run. Batches are only finalised while still `RUNNING`, so an abandoned batch can never be turned into `SUCCESS` (§3.1) |
| Batch status | `batch_log` is written in a **separate** short transaction, so a `FAILED` status survives the rollback |
| Exceptions | Custom exception classes (e.g. `SchemaMismatchError`, `DataQualityError`) are caught at the pipeline level, logged with the batch ID, and re-raised so the exit code is non-zero |
| Re-runs | A failed file stays in `incoming/`. After the cause is fixed, re-running processes it again safely, because nothing was committed |
| Logging | Python `logging` with a format of timestamp, level, module and batch ID, written to the console and to a rotating file (`logs/extract_stage.log` for the extraction stage) |
| Log levels | INFO: batch start/end and counts · WARNING: DQ warnings, late rows · ERROR: failures with stack trace |
| Secrets | Connection strings are never logged; the password is masked |
| SQL safety | Parameterised queries for all values. Identifiers come only from code constants, never from file content |

---

## 11. Configuration (`.env` keys)

| Key | Example | Purpose |
|---|---|---|
| `DB_HOST` / `DB_PORT` | `localhost` / `5432` | Connection |
| `DB_NAME` | `sales_warehouse` | Target database |
| `DB_USER` / `DB_PASSWORD` | – | Credentials (never committed) |
| `ETL_LOOKBACK_DAYS` | `7` | Watermark look-back (later phase; not read yet) |
| `ETL_MAX_REJECT_PCT` | `5` | Reject threshold for B03, 0–100 (**used from Phase 4**) |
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
| R-06 | DQ-06 duplicates (Row IDs 3406/3407) are both loaded, with a warning (same decision as A-05 in PROJECT_PROGRESS.md; implemented in Phase 4 as check W01) |
| R-07 | Cloud test results and local Windows results are reported separately |

## 13. Remaining Tunable Defaults

These can be changed through `.env` without a code change:

1. **Look-back window:** default 7 days (`ETL_LOOKBACK_DAYS`)
2. **Reject threshold:** default 5% (`ETL_MAX_REJECT_PCT`)
