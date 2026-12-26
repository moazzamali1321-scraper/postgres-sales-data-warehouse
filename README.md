# PostgreSQL Sales Data Warehouse

A data engineering portfolio project that builds a **star-schema sales data warehouse** in PostgreSQL. It has a Python-orchestrated ETL pipeline, **incremental loading**, UPSERT-based deduplication, data quality checks, reconciliation and pytest coverage.

> **Current status: Phase 4 (data extraction & staging) is complete: verified in the cloud and on local Windows 11.**
> Available now: validated configuration and connection module; idempotent setup of the database, schemas, the **star schema** (5 dimensions + `fact_sales`) and the **staging and audit tables**; an **extraction command** that stages every raw CSV record with its decoded field values unchanged (JSONB arrays), applies 7 file checks, 13 row rules and 4 blocking reconciliation checks (including exact totals), and logs every batch; verification commands; 389 pytest tests.
> Source data reaches **staging only**: the warehouse tables stay empty until the warehouse-load phase.
> Verified: Phases 2 and 3 in the **cloud** and on **local Windows 11** (PostgreSQL 17.12 in Docker, reported by the project owner; Phase 3 at commit `97dc117`). Phase 4 in the **cloud** (PostgreSQL 16.16: 373/373 tests ×2 before the audit fixes, 389/389 after them) and on **local Windows 11** (PostgreSQL 17.12, reported by the project owner: database setup and schema verification passed on the test and main databases, real CSV extraction succeeded with 9,994 valid and 0 rejected records, identical re-run skipped). After the approved audit fixes, the full suite also passed locally: **389/389** on `sales_warehouse_test` (Python 3.13.5), with `init_db --test` and `verify_schema --test` passing.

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
    F[(audit<br/>batch log · watermark · DQ)] -.-> B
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

Planned (warehouse load):

- Initial load = the first batch; history split into 1 initial batch and 12 monthly 2017 batches
- Row-level UPSERT on business keys; Order Date watermark with a configurable look-back window
- Atomic dimension + fact loading with source-to-warehouse reconciliation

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
python -m src.database.init_db     # database + schemas + star schema + staging/audit (safe to re-run)
python -m src.database.check_connection
python -m src.database.verify_schema  # star schema and ETL objects match the spec
python -m src.etl.extract_stage    # stage data\raw\superstore_raw.csv (re-run = SKIPPED)
pytest -m "not integration"        # unit tests; see the setup guide for integration tests
```

## Project Layout (current)

```text
├── data/raw/            superstore_raw.csv (git-ignored) + .sha256
├── docs/                project documentation
├── sql/setup/           01_create_database.sql, 02_create_schemas.sql
├── sql/ddl/warehouse/   01–06 tables, 07 Unknown members, 08 date dimension
├── sql/ddl/audit/       batch_log, rejected_rows, dq_results
├── sql/ddl/staging/     stg_sales_raw, typed view + parse functions, stg_sales_clean
├── sql/transform/       row rules R01–R13 and clean load (insert-only)
├── sql/quality/         B01–B04, W01–W05, I01–I04 (read-only)
├── src/database/        config, connection, init_db, check_connection, schema_spec, verify_schema
├── src/etl/             source_spec, source_file, batch_log, staging_loader, validation, extract_stage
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
