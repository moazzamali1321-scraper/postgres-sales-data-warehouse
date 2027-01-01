# PostgreSQL Sales Data Warehouse

<!-- CI badge: after publishing the repository, replace OWNER/REPOSITORY and uncomment:
[![CI](https://github.com/OWNER/REPOSITORY/actions/workflows/ci.yml/badge.svg)](https://github.com/OWNER/REPOSITORY/actions/workflows/ci.yml)
-->

A data engineering portfolio project: a **star-schema sales data warehouse** in PostgreSQL with a Python-orchestrated, **incremental and idempotent ETL pipeline**, data quality checks at every stage, full-history reconciliation with a tamper-evident SHA-256 fingerprint, 23 read-only analytical SQL reports, validated backups with restore verification, and an automated test suite of 1,338 tests.

**Status:** Phases 1–11 are implemented and verified in the cloud development environment and on Windows 11 (PostgreSQL 17). Phases 1–10 are committed (latest commit `9d8eb1b`); Phase 11 is locally verified but not yet committed. Details: [PROJECT_PROGRESS.md](PROJECT_PROGRESS.md).

---

## Overview

**Superstore Retail Co.** is a fictional US retailer of office supplies, furniture and technology selling to Consumer, Corporate and Home Office customers in four regions. The warehouse answers 15 business questions (BR-01 … BR-15): revenue, orders and units, monthly and yearly trends, top products and customers, category and regional performance, average order value, discount impact, profitability, customer segments, RFM and cohort retention, and shipping performance ([docs/business_requirements.md](docs/business_requirements.md)).

**Source data:** *Sample Superstore* (21 columns, 9,994 order lines, January 2014 – December 2017; 5,009 orders, 793 customers, 1,894 products, 632 ship-to locations).

- Original source: Tableau sample data ("Sample - Superstore"), also on [Kaggle](https://www.kaggle.com/datasets/vivek468/superstore-dataset-final).
- No licence is formally stated, so the raw file is **not committed**. Download it to `data/raw/superstore_raw.csv` and verify it against the tracked checksum `data/raw/superstore_raw.csv.sha256` (SHA-256 `58fb59c63089e564d835e4aabe19d371757de1137a5bf1888243ae386c4b7a97`, Windows-1252); see [docs/source_data.md §6](docs/source_data.md#6-acquisition-record-).
- The raw file is never modified; all cleaning happens in documented SQL.

## Architecture

```mermaid
flowchart LR
    A[CSV batch file] -->|Python + COPY| B[staging<br/>raw JSONB records]
    B -->|SQL cleanse + validate| C[staging<br/>clean typed rows]
    C -->|UPSERT, one batch per transaction| D[warehouse<br/>star schema]
    D --> R[reconciliation<br/>H01-H14, read-only]
    D --> E[23 analytical reports]
    F[(audit<br/>batches · DQ results · loads · watermark · quality runs)] -.-> B
    F -.-> D
    P{{run_pipeline}} -. orchestrates .-> B
    P -.-> D
    P -.-> R
    P -.-> E
```

Python orchestrates and moves data; PostgreSQL transforms it with set-based SQL. Each layer has its own schema (`staging`, `warehouse`, `audit`). Details: [docs/architecture.md](docs/architecture.md).

| Table | Type | Grain / business key |
|---|---|---|
| `fact_sales` | Fact | One row per source order line (`Row ID`) |
| `dim_date` | Role-playing dimension (order and ship date) | One row per calendar day |
| `dim_customer` | Dimension | `customer_id` |
| `dim_product` | Dimension | (`product_id`, `product_name`) |
| `dim_location` | Dimension (region hierarchy) | (`country`, `state`, `city`, `postal_code`) |
| `dim_ship_mode` | Dimension | `ship_mode_name` |

Star schema details: [docs/data_model.md](docs/data_model.md).

## Technology Stack

PostgreSQL 17 (Docker) · SQL · Python 3.13 · psycopg 3 · python-dotenv · pytest · pandas (tests only) · ruff · PowerShell · GitHub Actions · Git. Deliberately no Airflow, Spark, Kafka or dbt: the data volume does not need them. Pinned versions: [requirements.txt](requirements.txt) (runtime) and [requirements-dev.txt](requirements-dev.txt) (development). Details: [docs/technology_stack.md](docs/technology_stack.md).

## Features

**Extraction and staging** — every CSV record lands as a JSONB array of its decoded field values, so even malformed records are kept; 33 recorded checks per batch (file checks F01–F07, row rules R01–R13 with a rejection log, blocking reconciliation B01–B04 with exact totals inside PostgreSQL, warnings and information); duplicate Row IDs resolved deterministically; one transaction per batch; identical files are skipped; advisory locks prevent concurrent runs.

**Incremental warehouse loading** — successful batches load in strict order, one per transaction: Type 1 dimensions, a fact UPSERT on `source_row_id` that writes only new or changed rows with batch lineage, a watermark, late-arriving rows flagged (never dropped), 10 load checks (L01–L10), and concurrency safety tested with threads, killed connections and timeouts.

**Data quality and reconciliation** — a read-only full-history reconciliation (H01–H14): missing and extra facts, lineage, values, latest versions, references, measure identities, totals, the exact raw-file baseline, staging evidence, watermark consistency, dimension attributes and provenance, and unexpected changes detected through a SHA-256 fingerprint of the whole warehouse against a trusted baseline. Quality runs are recorded only on request, and a failed fingerprint check can only be trusted through an explicit, audited acceptance.

**Performance** — planner statistics refreshed inside the batch transactions, inlinable parse functions and exact rewrites of the heaviest checks: repeated extraction of the full file about 72 s → 3 s and full reconciliation 10.3 s → 4.9 s at 12 batches (cloud benchmarks), with identical results.

**Pipeline orchestration (Phase 11)** — one command runs connection check → schema verification → extraction → load → reconciliation → optional quality recording → optional report export, stops at the first blocking failure, treats "no new data" as success, and returns a documented exit code; a PowerShell wrapper for Windows Task Scheduler; run history as JSON lines.

**Backup and recovery (Phase 11)** — checksummed `pg_dump` backups with archive validation, evidence (row counts, fingerprint, KPI scorecard) and retention of the 7 newest valid backups; restore verification into a separate `*_test` database that checks the schema, reconciliation and KPIs and compares them with the evidence.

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

## Testing

1,338 pytest tests (916 unit tests that need no database, 422 integration tests):

- integration tests run **only** against a dedicated database whose name ends with `_test` and differs from `DB_NAME`; the configuration refuses anything else before connecting;
- tests that need the real CSV are marked `needs_real_file` and skip only when the file is absent (a changed file fails);
- business figures are checked against the exact baseline, published Superstore figures and an independent pandas/Decimal oracle; concurrency, failure, restore and end-to-end pipeline scenarios are covered;
- ruff (`E,F,W,I,B,UP`, line length 120) and `git diff --check` are part of every verification;
- GitHub Actions runs lint, unit and integration tests against a throwaway PostgreSQL 17 service ([.github/workflows/ci.yml](.github/workflows/ci.yml)).

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest tests\unit
python -m pytest                                   # needs TEST_DB_* in .env
python -m ruff check .
```

Results are reported separately for the cloud development environment and the local Windows machine; a local result is recorded only after it has been run there.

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
