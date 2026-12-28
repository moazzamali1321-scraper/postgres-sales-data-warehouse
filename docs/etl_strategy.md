# ETL Strategy

**Phase:** 1 – Design (updated in Phase 3 to match the implemented schema, in Phase 4 to match the implemented extraction and staging stage, in Phase 5 to match the implemented warehouse load, in Phase 6 for the measure mapping and full-history reconciliation, and in Phase 7 for incremental change detection, the audit view and the audit timestamps).

**Implementation status:** extraction, staging and validation (§3, §4.1, §9.1) are **implemented in Phase 4** (`python -m src.etl.extract_stage`). Dimension and fact loading, the watermark and the load checks (§5–§7, §9.2) are **implemented in Phase 5** as a separate command (`python -m src.etl.load_warehouse`). The full-history reconciliation (§9.3) is **implemented in Phase 6** (`python -m src.etl.reconcile_warehouse`, read-only). Phase 7 documents the existing incremental behaviour, corrects the load audit timestamps and adds the read-only view `audit.v_incremental_load_audit` (§7.3). Batch splitting and file archiving are still deferred.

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

The diagram is the Phase 1 design. As implemented, extraction (Phase 4, up to `dq_results`) and the warehouse load (Phase 5, §5–§7) are **two separate commands with two transactions**: `extract_stage` stages and validates a batch and marks it `SUCCESS`; `load_warehouse` later moves each `SUCCESS` batch into the warehouse in strict batch order, with its own audit table (`audit.load_log`) and checks (L01–L10). File archiving is still deferred.

---

## 2. Initial Load

| Step | Action |
|---|---|
| 1 | Verify the raw file's SHA-256 against [source_data.md](source_data.md) §2 |
| 2 | *(Deferred, decision P5-14.)* Split the raw file by Order Date into `batch_000_initial_2014-2016.csv` (6,682 lines) and monthly 2017 batches. Phase 5 loads the existing full-file batch as the initial load |
| 3 | Create the schemas, tables, constraints and the dimension Unknown members. ✅ **Done in Phase 3** by `python -m src.database.init_db` (`sql/ddl/warehouse/01–07`) |
| 4 | Populate `dim_date` (2014-01-01 → 2018-12-31, 1,826 rows). ✅ **Done in Phase 3** (`08_populate_dim_date.sql`) |
| 5 | Initialise `audit.watermark`. ✅ **Phase 5:** the loader creates the source's row on first use (nothing loaded = NULL batch, NULL last order date) |
| 6 | Run `extract_stage`, then `load_warehouse`. The initial load goes through exactly the same code path as an incremental batch |
| 7 | Reconcile the warehouse totals against the batch. ✅ **Phase 5:** checks L05–L07 and L10 for every batch |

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
| T-01 | Trim spaces, tabs, CR and LF at both ends of every value (Phase 1 design: empty strings → `NULL`; as implemented, empty values are **rejected** by R02, so no NULL ever reaches clean staging) | general |
| T-02 | Strict M/D/YYYY parse of order and ship date (`staging.try_parse_mdy_date`; designed as `to_date(…, 'FMMM/FMDD/YYYY')`) | DQ-12 |
| T-03 | `LPAD(postal_code, 5, '0')` | DQ-02 |
| T-04 | Cast `Row ID`, `Quantity` → integer; `Sales`, `Discount`, `Profit` → numeric | type safety |
| T-05 | Convert from Windows-1252 to UTF-8 (handled by `COPY … ENCODING`) | DQ-03 |
| T-06 | `gross_sales_amount = sales / (1 − discount)`. **Computed by PostgreSQL** (STORED generated column on `fact_sales`); not calculated in the transform | BR-11 |
| T-07 | `discount_amount = gross_sales_amount − sales`. **Computed by PostgreSQL** (generated column) | BR-11 |
| T-08 | `cost_amount = sales − profit`. **Computed by PostgreSQL** (generated column) | BR-12 |
| T-09 | `date_key` = YYYYMMDD integer for order and ship date (implemented as `EXTRACT(YEAR)*10000 + EXTRACT(MONTH)*100 + EXTRACT(DAY)`, equivalent to `to_char(date, 'YYYYMMDD')::int`) | dim_date lookup |
| T-10 | In-batch dedup (Phase 1 design: `DISTINCT ON (source_row_id)`, highest `source_line_no`). **As implemented in Phase 4: rule R12** (§3.4), ordered by `source_record_no` | duplicate handling |

**Phase 4 status:** T-01 (trimming; required values are rejected by R02 rather than set to NULL), T-02 (strict M/D/YYYY parsing, implemented without `to_date`), T-03 (padding of 4-digit codes), T-04 (validated casts) and T-05 (Windows-1252 decoding, done in Python) are implemented in the staging view and `stg_sales_clean`. T-10 is implemented as rule R12 (§3.4), which differs from the Phase 1 design in three ways: occurrences are ordered by `source_record_no` (the record's position in the file, which is also the order of its starting line) rather than `source_line_no`; Row IDs are compared by trimmed whole-number value, and malformed records whose first field parses take part (decisions V1, V2); every earlier occurrence is **rejected and listed** in `rejected_rows` instead of being silently dropped by `DISTINCT ON`, and if the latest occurrence is itself invalid, that Row ID gets no clean row. T-06–T-08 are the warehouse's generated columns (Phase 3) and T-09 is part of the warehouse load (Phase 5, `sql/load/07_classify_fact_rows.sql`); all are implemented. Phase 6 maps the roadmap's measure names onto these columns without changing them ([business_requirements.md](business_requirements.md) §3.1).

The transform therefore produces only the source measures (`sales`, `quantity`, `discount`, `profit`); the three derived measures are always consistent with them. Formulas confirmed in Phase 3 against `business_requirements.md` §3 (Sales is net of discount).

Casting is done with **safe validation first**: regex checks inside the three `staging.try_parse_*` functions, which return NULL instead of raising (works on PostgreSQL 15+). A bad value therefore sends its record to `audit.rejected_rows` instead of aborting the batch.

---

## 5. Dimension Loading (implemented in Phase 5)

Run order: `dim_ship_mode` → `dim_customer` → `dim_product` → `dim_location`, all **before** the fact and in the same work transaction (`sql/load/03`–`06`). Each script is a single statement with data-modifying CTEs:

1. **In-batch winner** per business key: `DISTINCT ON (key) ORDER BY key, order_date DESC, source_record_no DESC`, i.e. the attributes of the latest order, and on a tie the later line in the file (P5-06).
2. **Classify against the current dimension** (same snapshot): `insert` (key not present), `update` (attributes differ, `IS DISTINCT FROM`), `unchanged`.
3. **Upsert:** `INSERT … ON CONFLICT (business key) DO UPDATE SET <attributes>, updated_at = now() WHERE d.<key> <> -1 AND (<attributes>) IS DISTINCT FROM (EXCLUDED…)`. `dim_ship_mode` has no attributes and uses `DO NOTHING`.
4. **Return counts:** rows in batch, inserted, updated, unchanged, rows actually written, and example keys. Written ≠ inserted + updated fails check **L05**.

- **SCD Type 1:** attributes are overwritten only when they actually changed. Overwrites are reported by check **L09** (warning).
- **Unknown members (key −1) are never updated.** A batch whose business key equals an Unknown member's key is blocked before anything is written (check **L03**).
- Business keys: `customer_id`; (`product_id`, `product_name`); (`country`, `state`, `city`, `postal_code`); `ship_mode_name`.

---

## 6. Fact Loading (implemented in Phase 5)

1. **Classification** (`sql/load/07_classify_fact_rows.sql`) builds the temporary table `tmp_fact_load`: every clean row of the batch with its date keys (`YYYYMMDD`), dimension keys looked up by business key with `COALESCE(key, -1)` (P5-09), and one action:
   - `insert`: no fact with this `source_row_id`;
   - `stale`: the existing fact was last changed by a **later** batch (must be 0, check L05);
   - `unchanged`: all 11 compared columns are equal (`order_id`, both date keys, the 4 dimension keys, `quantity`, `sales_amount`, `discount_rate`, `profit_amount`);
   - `update`: otherwise.

   It also keeps the existing fact's `batch_id` and `updated_at` (for lineage check L07) and a late-arriving flag (§7). The table lives until the per-batch work connection is closed (the project's SQL never uses the words of destructive statements, so `ON COMMIT DROP` is not used).
2. **Upsert** (`08_upsert_fact_sales.sql`): only `insert` and `update` rows; `ON CONFLICT (source_row_id) DO UPDATE … WHERE (f.batch_id IS NULL OR f.batch_id <= EXCLUDED.batch_id) AND (11 columns) IS DISTINCT FROM (…)`. The row count must equal inserted + updated (L05). `gross_sales_amount`, `discount_amount` and `cost_amount` are generated columns and are never written.
3. **Lineage (P5-05):** `fact_sales.batch_id` = the extraction batch that last **changed** the fact. Unchanged facts keep their earlier `batch_id` and `updated_at`. `fact_sales.batch_id` now has a foreign key to `audit.batch_log` (`fk_fact_sales_batch`, nullable).
4. **Counts** go to `audit.load_log` (`facts_inserted`, `facts_updated`, `facts_unchanged`, `facts_stale`, `dimension_counts`). The reserved count columns in `audit.batch_log` stay NULL (P5-02).

**Why `INSERT … ON CONFLICT` rather than `MERGE`?** It works on every supported PostgreSQL version (9.5+), whereas `MERGE` needs 15+. Both environments (16.16 cloud, 17.12 local) support either, but `ON CONFLICT` keeps the design portable.

---

## 7. Incremental Loading, Ordering and Watermark (implemented in Phase 5)

The source has **no `last_updated` column** (DQ-13). The incremental unit is **one extraction batch**: every clean row of the batch is processed, and rows that look late are flagged, never dropped (P5-04).

| Element | Implementation |
|---|---|
| Watermark table | `audit.watermark(source_name PK, last_loaded_batch_id, last_load_id, last_order_date, updated_at)` |
| Order of batches (P5-07) | Strict ascending `batch_id`. Only the **lowest** batch above the watermark that is `RUNNING` or `SUCCESS`-and-not-loaded may be considered, and it loads only if it is `SUCCESS`. A `RUNNING` batch there stops the loader (exit 3). Nothing is ever skipped. `FAILED`/`SKIPPED` extraction batches are not loadable and do not block |
| Late-arriving rule | A row is late iff `order_date < last_order_date − ETL_LOOKBACK_DAYS` (strict), with `last_order_date` read from the locked watermark row **before** the batch is applied. No watermark = nothing is late. Late rows that are inserted or updated are counted by **L08** (warning); unchanged late rows appear only in its details |
| Look-back window | `ETL_LOOKBACK_DAYS`, integer 0–3650, default **7**; any other value is a configuration error (exit 1) |
| Advancing | Inside the same transaction as the fact load, conditional (exactly one row): normal load only when `COALESCE(last_loaded_batch_id, 0) < N`; `last_order_date = GREATEST(old, batch max)` |
| Reprocess | `--reprocess --batch-id N` only for the latest loaded batch (N = watermark batch); later batches never block it. It re-applies the batch, keeps the watermark batch and `last_order_date`, and sets `last_load_id` to the new load (`reprocess = true`) |
| Idempotency | Re-running the loader loads nothing new (exit 0); `--batch-id N` of a loaded batch is a no-op (exit 0); a replayed batch yields only `unchanged` facts |

```mermaid
flowchart LR
    W[(audit.watermark<br/>last_order_date)] --> R{order_date vs<br/>last_order_date − lookback}
    R -->|not older| N[Insert, update<br/>or unchanged]
    R -->|older| L[Same UPSERT<br/>flagged by L08]
    N --> M[Advance watermark<br/>in same transaction]
    L --> M
```

### 7.1 Admission and concurrency (decision P5-16)

| Connection | Settings | Steps |
|---|---|---|
| Control | autocommit, session `lock_timeout` 30 s | Loader advisory lock `sales_warehouse:load_warehouse:<source>` (try-only; held → exit 5) → create the watermark row if missing → mark abandoned `RUNNING` loads `FAILED` → insert each `RUNNING` load row **after** admission → record `FAILED` after a rollback |
| Work (new per batch) | explicit `READ COMMITTED`, `SET LOCAL lock_timeout` 30 s | **S1** `pg_try_advisory_xact_lock_shared` on the extraction key (false → exit 5, nothing written) → **S2** `SELECT … FROM audit.watermark … FOR UPDATE` → **S3** one admission statement (one snapshot) → L01–L03 → dimensions → classification → fact upsert → L04–L10 → watermark → load `SUCCESS` (conditional on `RUNNING`) → check results → `COMMIT` |

- While a loader holds the shared extraction key, a new extraction cannot take its exclusive lock and **exits with code 5**. While an extraction holds it, the loader exits with code 5. Without `--batch-id` the loader takes the key again for every batch, so an extraction can start between two batches; the loader then stops with exit 5.
- The control connection never waits on locks held by its own work transaction.
- If the loader's control connection dies, its loader lock is released; another loader marks the old load `FAILED` and then waits for the old watermark lock. The old work transaction finds its load no longer `RUNNING` and rolls back, so a batch can never be loaded twice.
- Lock timeout (55P03), deadlock (40P01) and serialization failure (40001) map to exit 5 (a `FAILED` load row is recorded if one exists). A statement timeout is exit 4.

### 7.2 Exit codes of `load_warehouse`

| Code | Meaning |
|---|---|
| 0 | Loaded, nothing to load, or the requested batch is already loaded |
| 1 | Configuration error (including `ETL_LOOKBACK_DAYS`, `--reprocess` without `--batch-id`, bad `--batch-id`) |
| 2 | The control connection cannot connect |
| 3 | Request refused (order, status, source, anomaly) or a blocking check failed |
| 4 | Unexpected error (including the work connection failing to open and statement timeouts) |
| 5 | Retry later: another loader or an extraction is running, or a lock timeout, deadlock or serialization failure |

### 7.3 Change detection, audit and timestamps (Phase 7)

Phase 7 found the incremental pipeline of Phases 4–5 complete and kept it unchanged: the batch-based watermark, its conditional advance, strict ascending order, S1–S3 admission, classification, both UPSERTs, reprocessing, R12, W01 and the 3406/3407 policy. Phase 7 adds tests for the scenarios below (T1–T7), the audit view and the timestamp correction.

**Watermark.** The watermark is batch-based, because the source has no modification timestamp: `last_loaded_batch_id` decides which batch may load next, `last_order_date` is only the reference for late-arriving rows (L08), and `last_load_id` names the load that last moved or reprocessed it. A failed load cannot move it (the advance is part of the rolled-back work transaction).

**How new and changed records are detected:**

| Situation | Detected by | Result |
|---|---|---|
| Same file delivered again (same SHA-256 as a `SUCCESS` batch of the source) | Extraction (`find_successful_batch`) | New batch row `SKIPPED`, nothing staged; the loader finds nothing new (exit 0). `--force` stages it as a new batch, whose rows then classify as `unchanged` |
| Changed file | Different SHA-256 | New batch; every row is staged and compared |
| New Row ID | No fact with this `source_row_id` | `insert` |
| Same Row ID, any of the 11 compared columns different (order, dates, the 4 dimension keys, quantity, sales, discount, profit) | Row comparison (`IS DISTINCT FROM`) | `update`; `batch_id` becomes the new batch |
| Business-key change (for example Customer ID, or Product ID / Product Name; also location and ship mode) | The dimension key changes, so the row compares different | A new dimension member is inserted, the fact is updated to it, and the old member stays |
| Attribute-only change (customer name, segment, category, sub-category, region, …) | Type 1 dimension upsert | The dimension member is overwritten (L09 warning, counted in `dimension_counts`); the fact counts as `unchanged` and keeps its `batch_id` |
| Same Row ID twice in one file | R12 | The latest occurrence is staged; earlier ones are rejected |
| Invalid later version of a loaded Row ID | Row rules R01–R13 | The new version is rejected; the fact keeps its earlier values and `batch_id` |
| Same Row ID identical in a later batch | Row comparison | `unchanged`; lineage kept |
| Order date older than `last_order_date − ETL_LOOKBACK_DAYS` | L08 | Loaded normally, flagged as late |

**Limitations.** A Row ID that is missing from a later file is **not** treated as deleted: a batch is not defined as a full snapshot of the source, so deletions are not detected and no fact is ever removed. An attribute-only change is visible in the dimension counts and L09, not in the fact counts.

**Audit view.** `audit.v_incremental_load_audit` ([data_model.md](data_model.md) §8.8) shows one row per batch and load attempt: file and checksum, extraction counts and checks, load status, start and completion time, fact and dimension counts, failed and warning check codes, error messages, whether the watermark advanced and its batch and `last_order_date` before and after. It reads the existing tables only.

**Audit timestamps (P7-01).** PostgreSQL `now()` is the start of the current transaction. A successful load finalises its `load_log` row inside the work transaction, which started (S1) before the load row was inserted, so `finished_at` used to be **earlier** than `started_at`; `watermark.updated_at` and `load_check_results.checked_at` had the same value. Since Phase 7 these three use `clock_timestamp()`, so every new load satisfies `started_at ≤ watermark.updated_at ≤ finished_at`, and check results are never earlier than `started_at`. Fact and dimension `updated_at` keep `now()` (the load's transaction time, which lineage check L07 relies on). Existing audit rows are not rewritten; the view shows `load_finished_at` as NULL where the stored value is earlier than `started_at`. `batch_log.finished_at` of a successful extraction still records its transaction start (outside the Phase 7 scope), so the view does not show it.

---

## 8. Duplicate Handling

| Level | Type of duplicate | Mechanism |
|---|---|---|
| File | Same file delivered twice | SHA-256 registry in `audit.batch_log`, so the batch is `SKIPPED` |
| Batch | Same `Row ID` twice within one file | Rule **R12** (§3.4, implemented in Phase 4): only the occurrence with the highest `source_record_no` can be clean (and only if it passes every rule); every earlier occurrence is kept in raw staging and listed in `rejected_rows` with R12 |
| Across batches | Same `Row ID` in a later file (overlap or replay) | `ON CONFLICT (source_row_id) DO UPDATE` |
| Dimensions | Same business key in many rows | `DISTINCT ON (business key)` choosing the latest order (ties: highest `source_record_no`), then `ON CONFLICT` on the business key (§5) |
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

### 9.2 Warehouse-load checks (implemented in Phase 5)

Every load attempt writes one `audit.load_check_results` row per check that ran: **10 rows** when the load reaches the end; L01–L03 only when a pre-check blocks. Status rule: BLOCKING → `FAIL` when the affected count is above 0; WARNING → `WARN`; INFO → always `PASS`. Any blocking failure rolls the whole batch back; the load is recorded as `FAILED` together with the results.

| Code | Severity | When | Rule |
|---|---|---|---|
| L01 | Blocking | before writing | Batch is `SUCCESS`, belongs to the source, and its clean rows = `rows_valid` |
| L02 | Blocking | before writing | Every order and ship date exists in `dim_date` (P5-08) |
| L03 | Blocking | before writing | No business key equals an Unknown member's key (the −1 rows are joined, not hard-coded) |
| L04 | Blocking | after the upsert | No fact of the batch references an Unknown (−1) customer, product, location or ship mode (design DQ-C08) |
| L05 | Blocking | after the upsert | inserted + updated + unchanged + stale = clean rows; stale = 0; fact upsert rows = inserted + updated; every dimension wrote exactly inserted + updated (design DQ-C11) |
| L06 | Blocking | after the upsert | Row-level `EXCEPT` in both directions between the batch (with computed date keys and business keys) and the facts read back through the dimensions, plus totals: rows, sales, profit, quantity, distinct orders (design DQ-C12) |
| L07 | Blocking | after the upsert | Lineage: inserted/updated facts carry this batch and this transaction's timestamps; unchanged facts keep their previous `batch_id` and `updated_at`; full coverage; table-wide counts agree |
| L08 | Warning | after the upsert | Late-arriving rows inserted or updated (§7; design DQ-C10) |
| L09 | Warning | after the upsert | Dimension attributes overwritten (Type 1) |
| L10 | Info | after the upsert | Warehouse totals (facts, sales, profit, quantity, orders, dimension rows) |

DQ-C01–C07 and DQ-C09 are covered by the extraction checks (§9.1). DQ-C13 (PK, FK and business-key integrity) is enforced by the warehouse constraints themselves.

**Results on the real Sample Superstore file (cloud):** first load of the full-file batch: all checks `PASS`; 9,994 facts inserted; dimension rows added 793 customers, 1,894 products, 632 locations, 4 ship modes; totals sales 2,297,200.8603, profit 286,397.0217, quantity 37,873, 5,009 orders; watermark `last_order_date` 2017-12-30. **Local main database (your PC):** the production load ran on 2026-12-27 with the same result: 9,994 facts inserted, all checks `PASS`, watermark 2017-12-30 (`logs/load_warehouse.log`).

Full-history reconciliation (after all batches are loaded) must match the raw-file baseline in [business_requirements.md](business_requirements.md) §4; implemented in Phase 6 (§9.3).

### 9.3 Full-history reconciliation (implemented in Phase 6)

`python -m src.etl.reconcile_warehouse [--test] [--expect-baseline]` checks the **current** warehouse against **all** successfully loaded batches of the source, across UPSERT history. It is strictly read-only: one `REPEATABLE READ READ ONLY` transaction (one consistent snapshot; PostgreSQL rejects any write), always rolled back; no advisory lock, no `lock_timeout` change, nothing written to any table (no `audit` row, no `updated_at`). It finally confirms that the transaction was never assigned a transaction id (PostgreSQL assigns one only when something is written). It therefore runs safely while a load or an extraction holds its locks.

**Scope** (identical in every script, `sql/reconcile/h01`–`h09`):
- *loaded batches* = batches of the source with at least one `SUCCESS` load (normal or reprocess);
- *eligible Row IDs* = the **distinct** Row IDs of those batches' clean rows, so an earlier version of a Row ID is history, never a missing fact;
- *facts in scope* = facts whose `batch_id` belongs to the source, or is NULL.

| Code | Severity | Rule |
|---|---|---|
| H01 | Blocking | Missing facts: every eligible Row ID has a current fact |
| H02 | Blocking | Extra facts: no fact for a Row ID that no loaded batch delivered |
| H03 | Blocking | Lineage: each fact's `batch_id` is a loaded batch of the source that contains its Row ID (`no_batch`, `batch_not_loaded`, `row_not_in_batch`) |
| H04 | Blocking | Values: each fact equals the clean row of **its recorded batch**: order ID, both date keys, business keys read back through the dimensions, quantity, sales, discount, profit (counts per column) |
| H05 | Blocking | Latest version: no loaded batch **after** the fact's batch holds different values for the Row ID (a later identical row is a no-op, so the fact keeps its earlier batch, as in §6) |
| H06 | Blocking | References: no Unknown (−1) or dangling dimension key and no date key outside `dim_date` (the foreign keys already prevent dangling keys; this is defence in depth) |
| H07 | Blocking | Identities: `gross = ROUND(sales/(1−discount),4)`, `gross − discount_amount = sales`, `sales − cost = profit` |
| H08 | Info | Totals: facts, orders, sales, profit, quantity, gross, discount, cost, average order value, scope counts |
| H09 | Blocking, only with `--expect-baseline` | The totals equal the exact raw-file baseline ([business_requirements.md](business_requirements.md) §4); use it only when the warehouse holds exactly the full raw file |

Each result is logged with its details (counts and up to 10 example Row IDs) to the console and `logs/reconcile_warehouse.log`. Exit codes: **0** all checks passed; **1** configuration error; **2** cannot connect; **3** a check failed (or a write was detected); **4** unexpected error (for example the load tables are missing: run `init_db`).

**Results on the real Sample Superstore file (cloud):** the full-file load followed by a forced replay batch and a reprocess: all nine checks `PASS` with `--expect-baseline`; every baseline metric matches exactly; no transaction id assigned.

---

## 10. Error Handling and Logging

| Concern | Approach |
|---|---|
| Transactions | Extraction (Phase 4): one work transaction per batch for COPY + rejections + clean load + checks + `SUCCESS`. Warehouse load (Phase 5): one work transaction (and one work connection) per batch for dimensions + facts + checks + watermark + load `SUCCESS`; the loader stops at the first failure (P5-13). Any exception triggers `ROLLBACK` |
| Concurrency | Extraction: per-source advisory lock; a second run exits with code 5 and writes nothing. A `RUNNING` batch left by a crash is marked `FAILED` by the next run. Batches are only finalised while still `RUNNING`, so an abandoned batch can never be turned into `SUCCESS` (§3.1). Loading: loader lock plus a shared transaction-level lock on the extraction key and the locked watermark row (§7.1). An extraction that exits with code 5 may mean that a load is running |
| Batch and load status | `batch_log` and `load_log` failures are written in a **separate** short transaction on the control connection, so a `FAILED` status survives the rollback. Only a `RUNNING` row is ever finalised |
| Exceptions | Custom exception classes (e.g. `SchemaMismatchError`, `DataQualityError`) are caught at the pipeline level, logged with the batch ID, and re-raised so the exit code is non-zero |
| Re-runs | A failed file stays in `incoming/`. After the cause is fixed, re-running processes it again safely, because nothing was committed |
| Logging | Python `logging` with a format of timestamp, level, module and batch ID, written to the console and to a rotating file (`logs/extract_stage.log` for extraction, `logs/load_warehouse.log` for the load) |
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
| `ETL_LOOKBACK_DAYS` | `7` | Late-arriving look-back in days, integer 0–3650 (**used from Phase 5**, check L08) |
| `ETL_MAX_REJECT_PCT` | `5` | Reject threshold for B03, 0–100 (**used from Phase 4**) |
| `LOG_LEVEL` | `INFO` | Logging verbosity |

---

## 12. Approved Rules (2026-12-24)

| # | Rule |
|---|---|
| R-01 | The raw source file is **never modified**. Every correction is a documented transformation (§4) applied to staged copies |
| R-02 | Incremental loads are **idempotent**: re-running any batch creates no duplicates (§7, §8) |
| R-03 | Late-arriving rows are flagged (DQ-C10, implemented as L08) and UPSERTed, never silently dropped (§7) |
| R-04 | Source-to-warehouse reconciliation (DQ-C11, DQ-C12; implemented as L05–L07) is mandatory for every batch, plus a full-history check (implemented in Phase 6 as H01–H09, §9.3) |
| R-05 | Product business key = (`product_id`, `product_name`) for the dimension UPSERT and the fact lookup (re-verified in Phase 3: 32 IDs carry two distinct, concurrently sold products) |
| R-06 | DQ-06 duplicates (Row IDs 3406/3407) are both loaded, with a warning (same decision as A-05 in PROJECT_PROGRESS.md; implemented in Phase 4 as check W01) |
| R-07 | Cloud test results and local Windows results are reported separately |

## 13. Remaining Tunable Defaults

These can be changed through `.env` without a code change:

1. **Look-back window:** default 7 days (`ETL_LOOKBACK_DAYS`)
2. **Reject threshold:** default 5% (`ETL_MAX_REJECT_PCT`)
