# PostgreSQL Sales Data Warehouse


[![CI](https://github.com/moazzamali1321-scraper/postgres-sales-data-warehouse/actions/workflows/ci.yml/badge.svg)](https://github.com/moazzamali1321-scraper/postgres-sales-data-warehouse/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.13-blue?logo=python&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-4169E1?logo=postgresql&logoColor=white)

A production-oriented **PostgreSQL Sales Data Warehouse** featuring a star-schema architecture, Python-based incremental ETL, automated data quality checks, full-history reconciliation, 23 analytical SQL reports, pipeline orchestration, and validated backup and recovery.

**Project Status:** Phases 1–11 completed and committed. Verified locally on Windows 11 and in the cloud development environment. GitHub Actions CI successfully passed.

**Latest Commit:** `520b28b` — Pipeline Orchestration & Production Readiness

**Repository:** [moazzamali1321-scraper/postgres-sales-data-warehouse](https://github.com/moazzamali1321-scraper/postgres-sales-data-warehouse)

**Documentation:** [Project Progress](PROJECT_PROGRESS.md) · [Architecture](docs/architecture.md) · [Operations Guide](docs/operations.md)

---



## Overview

**Superstore Retail Co.** is a fictional US retail business selling office supplies, furniture and technology to Consumer, Corporate and Home Office customers across four regions.

This data warehouse addresses 15 business requirements (BR-01 to BR-15), covering:

- Sales revenue, orders, units and business trends
- Product, customer, category and regional performance
- Profitability, discount impact and average order value
- Customer segmentation, RFM analysis and cohort retention
- Shipping performance

Full requirements: [Business Requirements](docs/business_requirements.md).

### Source Dataset

The project uses the **Sample Superstore** dataset:

| Dataset Metric | Value |
|---|---:|
| Source columns | 21 |
| Order lines | 9,994 |
| Orders | 5,009 |
| Customers | 793 |
| Products | 1,894 |
| Ship-to locations | 632 |
| Date range | Jan 2014 – Dec 2017 |

- Original source: Tableau Sample Superstore dataset, also available on [Kaggle](https://www.kaggle.com/datasets/vivek468/superstore-dataset-final).
- The raw file is not committed because no formal licence is stated. Download it to `data/raw/superstore_raw.csv` and verify it against `data/raw/superstore_raw.csv.sha256` (SHA-256: `58fb59c63089e564d835e4aabe19d371757de1137a5bf1888243ae386c4b7a97`, Windows-1252).
- The source file is never modified. Data cleaning and transformation happen in documented SQL.

Acquisition details: [Source Data Documentation](docs/source_data.md).

## Architecture

The project follows a layered architecture in PostgreSQL, with Python coordinating the ETL workflow and SQL handling data transformation.

```mermaid
flowchart LR
    A[CSV Batch File] -->|Python + COPY| B[Raw Staging<br/>JSONB Records]
    B -->|SQL Cleansing + Validation| C[Clean Staging<br/>Typed Rows]
    C -->|Transactional UPSERT| D[Warehouse<br/>Star Schema]
    D --> R[Reconciliation<br/>H01–H14]
    D --> E[23 Analytical Reports]

    F[(Audit Schema<br/>Batches, Loads, Watermarks<br/>Quality Results)] -.-> B
    F -.-> D

    P{{Pipeline Orchestrator}} -.-> B
    P -.-> D
    P -.-> R
    P -.-> E
```

### Warehouse Data Model

The warehouse uses a star schema with one fact table and five dimensions.

| Table | Type | Grain / Business Key |
|---|---|---|
| `fact_sales` | Fact | One row per source order line (`Row ID`) |
| `dim_date` | Role-playing dimension (order date and ship date) | One row per calendar day |
| `dim_customer` | Dimension | `customer_id` |
| `dim_product` | Dimension | (`product_id`, `product_name`) |
| `dim_location` | Dimension | Country, state, city and postal code |
| `dim_ship_mode` | Dimension | `ship_mode_name` |

Details: [Architecture](docs/architecture.md) · [Data Model](docs/data_model.md).

## Technology Stack

| Area | Technologies |
|---|---|
| Database | PostgreSQL 17, SQL |
| Programming | Python 3.13 |
| Database access | psycopg 3 |
| Configuration | python-dotenv |
| Testing | pytest, pandas |
| Code quality | Ruff |
| Automation | PowerShell, GitHub Actions |
| Version control | Git, GitHub |

The implementation deliberately avoids Airflow, Spark, Kafka and dbt because the project's data volume does not require distributed processing or additional orchestration infrastructure.

Dependencies: [Runtime](requirements.txt) · [Development](requirements-dev.txt).

## Features

### 1. Extraction and Staging

- Preserves every decoded CSV record as a JSONB array, including malformed records.
- Implements file-level checks (F01–F07), row-level rules (R01–R13) and blocking reconciliation checks (B01–B04).
- Maintains rejection evidence and deterministic duplicate `Row ID` resolution.
- Uses one transaction per batch, skips identical files and applies advisory locks to prevent concurrent extraction.

### 2. Incremental Warehouse Loading

- Processes successful batches in strict order, one batch per transaction.
- Maintains Type 1 dimensions and performs fact UPSERTs using `source_row_id`.
- Writes only new or changed fact rows while preserving batch lineage.
- Tracks watermarks and flags late-arriving records instead of silently dropping them.
- Runs 10 warehouse load checks (L01–L10).

### 3. Data Quality and Reconciliation

- Executes 14 read-only full-history reconciliation checks (H01–H14).
- Validates fact completeness, lineage, measures, dimension references, staging evidence and watermark consistency.
- Uses a SHA-256 warehouse fingerprint to detect unexpected changes against a trusted baseline.
- Records quality runs only when explicitly requested.
- Requires explicit, audited acceptance before trusting a failed fingerprint baseline.

### 4. Performance Optimization

Cloud benchmarks demonstrated:

| Operation | Before | After |
|---|---:|---:|
| Repeated full-file extraction | ~72 s | ~3 s |
| Full reconciliation at 12 batches | 10.3 s | 4.9 s |

Optimizations include transaction-aware planner statistics, inlinable parsing functions and targeted SQL rewrites. Results remained identical in the benchmark tests.

### 5. Pipeline Orchestration

- Runs connection checks, schema verification, extraction, loading and reconciliation through one command.
- Supports optional quality recording and analytical report exports.
- Stops at the first blocking failure and returns documented exit codes.
- Treats skipped or unchanged data as successful no-new-data outcomes.
- Includes a PowerShell wrapper for Windows Task Scheduler and JSON Lines run history.

### 6. Backup and Recovery

- Creates validated custom-format `pg_dump` backups.
- Verifies archive integrity and stores SHA-256 checksums.
- Records backup evidence, including row counts, warehouse fingerprint and KPI scorecard.
- Retains the seven newest valid backups.
- Restores only into a separate, new `_test` database.
- Verifies restored schema, reconciliation results and KPI evidence against the original backup.



## Pipeline

```powershell
python -m src.pipeline.run_pipeline --dry-run          # the plan; connects to nothing
python -m src.pipeline.run_pipeline --expect-baseline --report kpi/01_kpi_scorecard
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_pipeline.ps1 --expect-baseline   # for Task Scheduler
```

| Exit | Meaning |
|---|---|
| 0 | Success, including "no new data" |
| 1 | Configuration or option error |
| 2 | Database unavailable |
| 3 | Schema verification failed (run `init_db`) |
| 4 | Extraction failed |
| 5 | Load failed or refused |
| 6 | Reconciliation failed |
| 7 | Locked or retryable |
| 8 | Quality run could not be recorded |
| 9 | Report export failed |
| 10 | Internal error |

The individual commands remain available and keep their own exit codes: `init_db`, `check_connection`, `verify_schema`, `extract_stage`, `load_warehouse`, `reconcile_warehouse`, `accept_quality_baseline`, `run_report`, `backup`, `verify_restore`, `check_test_database`. Operations guide: [docs/operations.md](docs/operations.md).

## Analytics

23 read-only SQL reports in `sql/analytics/` (KPI scorecard; sales trends and rankings; profitability and discount impact; customer ranking, segments, purchase frequency, RFM and cohort retention; product and category performance; regional performance; shipping performance). Each runs in a `REPEATABLE READ READ ONLY` transaction with bound parameters and exports CSV:

```powershell
python -m src.analytics.run_report --list
python -m src.analytics.run_report kpi/01_kpi_scorecard
python -m src.analytics.run_report sales/01_monthly_trend --from 2017-01-01 --to 2017-12-31 --csv reports\monthly_2017.csv
```

Measures follow one definition everywhere: revenue = net `SUM(sales_amount)`, margin = `SUM(profit) / SUM(sales)`, weighted discount = `SUM(discount) / SUM(gross sales)`, AOV per distinct order. Details: [docs/analytics.md](docs/analytics.md).

## Baseline Results

The production warehouse holds the full source file and reproduces the documented baseline exactly (reconciliation H09, KPI scorecard):

| Measure | Value |
|---|---|
| Order lines (facts) | 9,994 |
| Orders | 5,009 |
| Customers / products / locations | 793 / 1,894 / 632 |
| Revenue (net sales) | 2,297,200.8603 |
| Gross sales | 2,863,935.04 |
| Discount | 566,734.1797 |
| Cost | 2,010,803.8386 |
| Profit | 286,397.0217 |
| Units | 37,873 |
| Average order value | 458.61 |
| Reconciliation | H01–H14 executed; H14 reported `no_trusted_baseline`; production baseline acceptance remains pending. Fingerprint: `7a170f6f…d4562ac0` |


## Testing & Quality Assurance

The project includes **1,338 automated pytest tests**: 916 unit tests and 422 integration tests.

### Verification Results

| Environment | Result |
|---|---|
| Cloud development (PostgreSQL 16.16) | 1,337 passed, 1 skipped; verified twice |
| Local Windows 11 (PostgreSQL 17) | 916 unit tests passed; 415 integration tests passed, 7 skipped |
| Real Docker restore test | 1 passed separately on Windows 11 |
| GitHub Actions CI (PostgreSQL 17) | Passed successfully |

### Test Coverage

- Integration tests run only against a dedicated database ending in `_test`, separate from the production database.
- Real-CSV tests use the `needs_real_file` marker. They skip only when the source file is absent; checksum mismatches fail.
- Analytical results are validated against exact baselines, published Superstore figures and an independent pandas/Decimal oracle.
- Concurrency, incremental loading, failure handling, backup/restore safety and end-to-end pipeline scenarios are covered.
- Ruff linting uses `E,F,W,I,B,UP` rules with a 120-character line limit.

### Run Tests Locally

```powershell
# Install development dependencies
python -m pip install -r requirements-dev.txt

# Run unit tests
python -m pytest tests/unit

# Run complete test suite
python -m pytest

# Run lint checks
python -m ruff check --select E,F,W,I,B,UP --line-length 120 .
```

**CI:** GitHub Actions automatically runs linting, unit tests and integration tests using a PostgreSQL 17 service container. The workflow is defined in [.github/workflows/ci.yml](.github/workflows/ci.yml).

**Note:** The raw Superstore CSV is not committed to this repository. Tests requiring that file are skipped when it is unavailable. The Windows integration results also include environment-dependent skips; the real Docker restore test was executed separately and passed.



## Backup and Recovery

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify_restore.ps1 verify --backup backups\sales_warehouse_YYYYMMDD_HHMMSS.dump
```

Backups are validated with `pg_restore --list`, checksummed (SHA-256 sidecar) and kept 7 deep; an existing backup is never deleted before a new one has passed validation. Restores go only into a new `*_test` database, never with `--clean` or `--create`, and are verified by schema checks, reconciliation and a comparison of row counts, fingerprint and KPI scorecard with the evidence recorded at backup time. See [docs/operations.md §17–18](docs/operations.md#17-backup).

## Quick Start (Windows 11, PowerShell)

Prerequisites: Python 3.13, Git, Docker Desktop with a PostgreSQL 17 container (or any PostgreSQL 15+ server). Full steps: [docs/environment_setup.md](docs/environment_setup.md).

```powershell
cd D:\postgres-sales-data-warehouse
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
Copy-Item .env.example .env                       # then fill in the connection settings
docker start sales-warehouse-db
python -m src.database.init_db                    # idempotent setup of every schema object
python -m src.database.verify_schema
python -m src.pipeline.run_pipeline --expect-baseline
python -m src.analytics.run_report kpi/01_kpi_scorecard
```

## Project Layout

```text
├── .github/workflows/ci.yml   lint and tests on a PostgreSQL 17 service container
├── data/raw/                  superstore_raw.csv (not committed) + .sha256
├── docs/                      requirements, source data, architecture, model, ETL, analytics, operations
├── scripts/                   run_pipeline.ps1, backup_database.ps1, verify_restore.ps1
├── sql/setup/, sql/ddl/       database, schemas, warehouse, staging, audit, load and quality objects
├── sql/transform/, quality/   row rules, clean load, batch checks
├── sql/load/, load_quality/   dimension and fact UPSERTs, watermark, load checks
├── sql/reconcile/             H01–H14 (read-only)
├── sql/analytics/             23 read-only reports
├── src/database/              config, connection, init_db, check_connection, verify_schema,
│                              backup, verify_restore, check_test_database
├── src/etl/                   extraction, load, reconciliation, quality runs
├── src/analytics/             report registry and runner
├── src/pipeline/              run_pipeline
├── tests/unit/, integration/  unit tests; integration tests on *_test databases only
├── requirements.txt, requirements-dev.txt, pyproject.toml, pytest.ini, .env.example
└── README.md, PROJECT_PROGRESS.md
```

## Documentation

| Document | Purpose |
|---|---|
| [PROJECT_PROGRESS.md](PROJECT_PROGRESS.md) | Phase status, verification results, decisions, change log |
| [docs/business_requirements.md](docs/business_requirements.md) | Scenario, business questions, measures, reconciliation baseline |
| [docs/source_data.md](docs/source_data.md) | Dataset evaluation, profiling, acquisition |
| [docs/architecture.md](docs/architecture.md) | Layers, components, pipeline, environments |
| [docs/data_model.md](docs/data_model.md) | Star schema design |
| [docs/etl_strategy.md](docs/etl_strategy.md) | Extraction, loading, watermark, checks, reconciliation, performance |
| [docs/analytics.md](docs/analytics.md) | Reports, KPI catalogue, RFM and cohort rules |
| [docs/operations.md](docs/operations.md) | Running, scheduling, exit codes, recovery, backup, restore, CI |
| [docs/technology_stack.md](docs/technology_stack.md) | Tools, versions, compatibility |
| [docs/environment_setup.md](docs/environment_setup.md) | Installation on Windows 11 and Linux, configuration, troubleshooting |

## Security

Credentials are never stored in code or committed: configuration comes from environment variables or a git-ignored `.env` file, passwords are hidden from logs and error messages, and the backup tools pass the password only through the `PGPASSWORD` environment variable of the child process. All SQL is parameterised.
