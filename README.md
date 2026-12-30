# PostgreSQL Sales Data Warehouse

A data engineering portfolio project that builds a **star-schema sales data warehouse** in PostgreSQL. It has a Python-orchestrated ETL pipeline, **incremental loading**, UPSERT-based deduplication, data quality checks, reconciliation and pytest coverage.

> **Current status: Phase 10 (reporting & analytical SQL: 23 read-only reports in `sql/analytics/` and a read-only CSV runner) is implemented and verified in the cloud (1,176/1,176 tests, twice); local Windows verification is pending and Phase 10 is not committed.** Phases 8 and 9 are committed (latest commit `6d5d279`) and were verified locally on Windows by the project owner (PostgreSQL 17: 932 tests twice; production reconciliation 14 checks passed); no trusted H14 baseline has been accepted on the production database. Phase 7 (incremental data loading) is committed, cloud verified and locally verified. Phase 6 is complete (commit `3d73ed6`, locally verified as confirmed by the project owner: full test suite, schema verification and H01–H09 with every baseline figure matching). The main warehouse is populated: the production load on 2026-12-27 inserted 9,994 facts with all 10 load checks passing (`logs/load_warehouse.log`).
> Available now: validated configuration and connection module; idempotent setup of the database, schemas, the **star schema** (5 dimensions + `fact_sales`), the **staging and audit tables** and the **load tables**; an **extraction command** that stages every raw CSV record with its decoded field values unchanged (JSONB arrays), applies 7 file checks, 13 row rules and 4 blocking reconciliation checks (including exact totals), and logs every batch; a **warehouse-load command** that moves successful batches into the star schema in strict order (Type 1 dimensions, fact UPSERT with lineage, watermark, 10 load checks, safe concurrency with extraction); a **read-only reconciliation command** that checks the whole warehouse against every loaded batch and, optionally, the raw-file baseline; a **unit-price view**; a read-only **incremental-load audit view** (one row per batch and load attempt, with watermark movement); a quality history with recorded runs and audited baseline acceptance (Phase 8); **23 read-only analytical reports** with a CSV runner (Phase 10); verification commands; 1,176 pytest tests.
> Phase 10 in the **cloud** (PostgreSQL 16.16): 1,176/1,176 tests, twice. Phase 9: 932/932 tests, twice; Phase 8: 913/913 tests, twice. Phase 7 in the **cloud**: 714/714 tests, twice; the real file loaded as 14 incremental batches (2014–2016, then each month of 2017) reconciles with every baseline figure matching exactly. Phase 6 in the cloud: 684/684 tests, twice. Phase 5 in the cloud: 602/602 tests, twice.
> Verified (earlier phases): Phases 2 and 3 in the **cloud** and on **local Windows 11** (PostgreSQL 17.12 in Docker, reported by the project owner; Phase 3 at commit `97dc117`). Phase 4 in the **cloud** (PostgreSQL 16.16: 373/373 tests ×2 before the audit fixes, 389/389 after them) and on **local Windows 11** (PostgreSQL 17.12, reported by the project owner: database setup and schema verification passed on the test and main databases, real CSV extraction succeeded with 9,994 valid and 0 rejected records, identical re-run skipped). After the approved audit fixes, the full suite also passed locally: **389/389** on `sales_warehouse_test` (Python 3.13.5), with `init_db --test` and `verify_schema --test` passing.

---

## Business Scenario

**Superstore Retail Co.** is a fictional US retailer of office supplies, furniture and technology. It sells to Consumer, Corporate and Home Office customers and ships across four sales regions. The warehouse answers 15 business questions, including revenue, orders, units, monthly and yearly trends, top products and customers, category and regional performance, average order value, discount impact and profit.

Details: [docs/business_requirements.md](docs/business_requirements.md)

## Source Data

**Sample Superstore** (21 columns, 9,994 order lines, Jan 2014 – Dec 2017): 5,009 orders, 793 customers, 1,894 products and 632 ship-to locations. It was chosen because it is the only small candidate dataset that supports discount and profit analysis.

- **Original source:** Tableau sample data ("Sample - Superstore"); also on [Kaggle](https://www.kaggle.com/datasets/vivek468/superstore-dataset-final)
- **Licence:** none formally stated, so the raw file is **not committed** to this repository
- **Local copy:** `data\raw\superstore_raw.csv`, which is never modified. All cleaning happens in documented SQL transformations
- **SHA-256:** `58fb59c63089e564d835e4aabe19d371757de1137a5bf1888243ae386c4b7a97` (tracked in `data/raw/superstore_raw.csv.sha256`)
- **Encoding:** Windows-1252

After cloning, download the file and verify the checksum as described in [docs/source_data.md §6](docs/source_data.md#6-acquisition-record-).

Details and data quality findings: [docs/source_data.md](docs/source_data.md)

## Architecture

```mermaid
flowchart LR
    A[CSV batch files] -->|Python + COPY| B[staging<br/>raw JSONB records]
    B -->|SQL cleanse + validate| C[staging<br/>clean typed]
    C -->|UPSERT| D[warehouse<br/>star schema]
    D --> E[Analytical SQL]
    F[(audit<br/>batch log · DQ · load log · watermark)] -.-> B
    F -.-> D
```

Details: [docs/architecture.md](docs/architecture.md)

## Star Schema

| Table | Type | Grain / business key |
|---|---|---|
| `fact_sales` | Fact | One row per source order line (`Row ID`) |
| `dim_date` | Dimension (role-playing: order and ship date) | One row per calendar day |
| `dim_customer` | Dimension | `customer_id` |
| `dim_product` | Dimension | (`product_id`, `product_name`) |
| `dim_location` | Dimension (replaces store; region hierarchy) | (`country`, `state`, `city`, `postal_code`) |
| `dim_ship_mode` | Dimension | `ship_mode_name` |

Details: [docs/data_model.md](docs/data_model.md)

## ETL Highlights

Implemented (Phase 4, extraction and staging):

- Append-only raw staging (by convention: no project code deletes or truncates it; the database role is not restricted): every CSV record stored as a JSONB array of its decoded field values (no trimming or type conversion), with a PostgreSQL-computed `field_count`, so even malformed records are kept. This is value-level preservation; the CSV file (SHA-256 recorded per batch) remains the byte-level source of truth
- 33 recorded checks per batch: file checks F01–F07, row rules R01–R13 (with a per-record rejection log), blocking reconciliation B01–B04 (independent record count, valid/rejected partition, reject threshold, **exact numeric totals and Order IDs inside PostgreSQL**), warnings W01–W05 and info I01–I04
- Duplicate Row IDs (rule R12): only the latest occurrence in the file (highest `source_record_no`) can be loaded, and only if valid; every earlier one is rejected and listed
- One transaction per batch; failures roll back and are still logged. File-level idempotency (identical file → `SKIPPED`, `--force` to reload); advisory lock against concurrent runs

Implemented (Phase 5, warehouse load, `python -m src.etl.load_warehouse`):

- One extraction batch per load transaction, in **strict ascending batch order**; nothing is ever skipped, an orphaned `RUNNING` batch stops the loader, and `--reprocess` re-applies only the latest loaded batch
- Type 1 dimensions (latest order wins within a batch; Unknown members never updated) and a fact UPSERT on `source_row_id` that writes only new or changed rows; `fact_sales.batch_id` records the batch that last changed each fact (now a foreign key)
- 10 load checks per batch (L01–L07 blocking: eligibility, dates, Unknown-member collisions and keys, row accounting, **row-level and total reconciliation**, lineage; L08 late-arriving rows and L09 Type 1 overwrites as warnings; L10 totals)
- Watermark (`last_loaded_batch_id`, `last_order_date`) advanced in the same transaction; late-arriving rows (older than the last order date minus `ETL_LOOKBACK_DAYS`) are flagged, never dropped
- Concurrency-safe: loader lock, a shared transaction-level lock on the extraction key, a locked watermark row, explicit `READ COMMITTED` and lock timeouts; tested with threads, killed connections and timeouts

Implemented (Phase 6, `python -m src.etl.reconcile_warehouse`):

- Roadmap measure terms mapped onto the existing columns without renaming anything (`sales_amount` is **net** of discount; `gross_sales_amount − discount_amount = sales_amount`; `sales_amount − cost_amount = profit_amount`)
- View `warehouse.v_fact_sales_measures` with `unit_price_gross` and `unit_price_net` (safe division, nothing stored)
- Read-only full-history reconciliation (H01–H09): missing and extra facts, lineage, values against each fact's own batch, latest version across UPSERT history, dimension references, measure identities, totals and the exact raw-file baseline; one read-only snapshot, no locks, nothing written

Implemented (Phase 7, incremental data loading):

- The existing batch-based incremental pipeline is documented and tested end to end: identical file `SKIPPED` and nothing new loaded; duplicate Row IDs in a later batch (R12); business-key changes (new dimension member, fact moved, old member kept); an invalid later version rejected while the loaded fact keeps its values and lineage; attribute-only changes (Type 1, fact unchanged, L09 warning)
- The real file split into 14 batches in a test (2014–2016 plus each month of 2017), loaded in order and reconciled against the exact baseline, then a correction batch: the history still reconciles and the baseline differs exactly by the correction
- View `audit.v_incremental_load_audit`: one row per batch and load attempt with counts, check codes, errors and the watermark before and after (read-only, derived from the existing tables)
- Load completion, check and watermark timestamps now record the actual time (`clock_timestamp()`), so `started_at ≤ watermark.updated_at ≤ finished_at`; fact and dimension timestamps are unchanged. Deletions in the source are not detected (a batch is not a full snapshot)

Implemented (Phase 8, data quality and validation):

- Reconciliation extended to **H01–H14**: staging evidence of every loaded batch (H10), watermark consistency (H11), Type 1 dimension attributes with a concurrency window (H12), dimension member provenance (H13) and unexpected warehouse changes (H14) against a trusted **SHA-256 fingerprint** (`sha256-v1`, PostgreSQL built-in `sha256()` over canonical jsonb rows; `batch_id` and timestamps excluded); catalogue in [docs/etl_strategy.md](docs/etl_strategy.md) §9.4
- `reconcile_warehouse --record`: records every completed run (passed or failed) in the insert-only `audit.quality_run`, and an automatic baseline only for a passed run with a new state; exit 6 when a passed run could not be recorded
- `accept_quality_baseline --run-id N --reason "..."`: the only way to trust a failed H14 result (latest run, H14 its only failure, audited reason and user); open detections stay open across loads until then
- View `audit.v_quality_check_history`: one row per recorded run and check, with baselines, acceptances and open or resolved detections

Implemented (Phase 9, performance optimization; results identical, only faster):

- Planner statistics refreshed inside the extraction and load transactions (`ANALYZE (SKIP_LOCKED)` of the written key columns, never waiting for a lock): repeated extraction of the full file about 52–72 s → about 2–3 s in the cloud
- Parse functions no longer `STRICT`, so PostgreSQL inlines them (about 4× faster parsing, identical results on every source value)
- Reconciliation: `SET LOCAL jit = off` inside its read-only transaction only, and exact rewrites of H10 (one keyed `FULL JOIN` instead of two `EXCEPT`s), H12 and H13 (hashed lookups): full reconciliation at 12 batches 10.3 s → 4.9 s, and no 15-second outlier right after a load
- No index, dependency or server setting added; benchmarks (cloud PostgreSQL 16.16 only) and limitations in [docs/etl_strategy.md](docs/etl_strategy.md) §14

Implemented (Phase 10, reporting & analytical SQL; details in [docs/analytics.md](docs/analytics.md)):

- 23 read-only SQL reports in `sql/analytics/` (KPI scorecard; sales, profitability, customer, product, regional and shipping analysis) covering BR-01 … BR-15, built on the existing measures (revenue = net `SUM(sales_amount)`, margin = `SUM(profit) / SUM(sales)`, weighted discount = `SUM(discount) / SUM(gross sales)`, AOV per distinct order)
- Correct grains by design: order grain for AOV, RFM, cohorts and shipping duration; a gap-free calendar spine for MoM / YoY / moving averages; product = `product_key`; city = (state, city); ties kept by `RANK` / `DENSE_RANK`; RFM with `PERCENT_RANK` (reference date 2017-12-31 on the baseline file); cohort retention against the original cohort size
- `python -m src.analytics.run_report`: report registry, validated and bound parameters (`--from`, `--to`, `--top-n`), one `REPEATABLE READ READ ONLY` transaction, CSV export with the standard library
- Tested against the exact baseline, published Superstore figures and an independent pandas/Decimal oracle; no new table, view, index, materialized view or dependency (cloud PostgreSQL 16: every report under 70 ms)

Still planned: a production tool that splits the history into batch files; file archiving.

Details: [docs/etl_strategy.md](docs/etl_strategy.md)

## Technology Stack

PostgreSQL · SQL · Python 3.13 · pandas · psycopg 3 · python-dotenv · pytest · Git. Nothing heavier (no Airflow, Spark or Docker stacks). Pinned versions are in [requirements.txt](requirements.txt).

Details: [docs/technology_stack.md](docs/technology_stack.md)

## Documentation Index

| Document | Purpose |
|---|---|
| [PROJECT_PROGRESS.md](PROJECT_PROGRESS.md) | Phase status, decisions, open items |
| [docs/business_requirements.md](docs/business_requirements.md) | Scenario, business questions, measures, reconciliation baseline |
| [docs/source_data.md](docs/source_data.md) | Dataset evaluation and profiling |
| [docs/architecture.md](docs/architecture.md) | Layers, responsibilities, incremental flow, folder plan |
| [docs/data_model.md](docs/data_model.md) | Star schema design |
| [docs/etl_strategy.md](docs/etl_strategy.md) | ETL workflow, watermark, dedup, DQ, logging |
| [docs/analytics.md](docs/analytics.md) | Phase 10 reports, KPI catalogue, RFM and cohort rules, tests, cloud benchmarks |
| [docs/technology_stack.md](docs/technology_stack.md) | Tools, versions, compatibility |
| [docs/environment_setup.md](docs/environment_setup.md) | Cloud vs local setup, PostgreSQL options, PowerShell steps, troubleshooting |

## Quick Start (Windows 11, PowerShell)

Prerequisite: a PostgreSQL **15+** server (18.x recommended). Options and full steps are in [docs/environment_setup.md](docs/environment_setup.md).

```powershell
cd D:\postgres-sales-data-warehouse
$env:PIP_CACHE_DIR = "D:\postgres-sales-data-warehouse\.pip-cache"
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt

Copy-Item .env.example .env        # then edit .env with your connection details
python -m src.database.init_db     # database + schemas + star schema + staging/audit/load/quality (safe to re-run)
python -m src.database.check_connection
python -m src.database.verify_schema  # star schema, views, ETL, load and quality objects match the spec
python -m src.etl.extract_stage    # stage data\raw\superstore_raw.csv (re-run = SKIPPED)
python -m src.etl.load_warehouse --list   # read-only: batches, loads and the watermark
# Back up the database first (see docs/environment_setup.md), then:
python -m src.etl.load_warehouse   # load all pending successful batches (re-run = nothing to load)
python -m src.etl.reconcile_warehouse --expect-baseline  # read-only full-history check (exit 0 = all PASS)
python -m src.etl.reconcile_warehouse --record           # same checks, then record the run (audit.quality_run)
python -m src.etl.accept_quality_baseline --run-id N --reason "..."  # only after reviewing a failed H14 run
python -m src.analytics.run_report --list                  # the 23 read-only reports
python -m src.analytics.run_report kpi/01_kpi_scorecard   # CSV to standard output (--csv FILE, --from, --to, --top-n)
pytest -m "not integration"        # unit tests; see the setup guide for integration tests
```

## Project Layout (current)

```text
├── data/raw/            superstore_raw.csv (git-ignored) + .sha256
├── docs/                project documentation
├── sql/setup/           01_create_database.sql, 02_create_schemas.sql
├── sql/ddl/warehouse/   01–06 tables, 07 Unknown members, 08 date dimension, 09 unit-price view
├── sql/ddl/audit/       batch_log, rejected_rows, dq_results
├── sql/ddl/staging/     stg_sales_raw, typed view + parse functions, stg_sales_clean
├── sql/ddl/load/        load_log, load_check_results, watermark, fact_sales.batch_id FK, incremental audit view
├── sql/transform/       row rules R01–R13 and clean load (insert-only)
├── sql/quality/         B01–B04, W01–W05, I01–I04 (read-only)
├── sql/load/            admission (locks, state), dimension and fact UPSERTs, watermark
├── sql/load_quality/    L01–L10 load checks (read-only)
├── sql/reconcile/       H01–H14 full-history reconciliation (read-only)
├── sql/analytics/       23 read-only reports: kpi, sales, profitability, customers, products, regional, shipping
├── src/database/        config, connection, init_db, check_connection, schema_spec, verify_schema
├── src/etl/             source_spec, source_file, batch_log, staging_loader, validation, extract_stage,
│                        load_spec, load_log, warehouse_loader, load_checks, load_warehouse, reconcile_warehouse
├── src/analytics/       reports (registry, validation, read-only run, CSV), run_report (CLI)
├── src/logging_config.py
├── tests/unit/          no database needed
├── tests/integration/   dedicated *_test database only
├── .env.example  .gitignore  pytest.ini  requirements.txt
└── README.md  PROJECT_PROGRESS.md
```

## Testing Policy

Each phase reports **cloud test results** (cloud development environment) and **local Windows results** separately. A local result is recorded only after it has actually been run on the Windows machine.

## Security

Credentials are never stored in code or committed to Git. Configuration is read from environment variables or a git-ignored `.env` file.
