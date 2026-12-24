# PostgreSQL Sales Data Warehouse

A data engineering portfolio project that builds a **star-schema sales data warehouse** in PostgreSQL. It has a Python-orchestrated ETL pipeline, **incremental loading**, UPSERT-based deduplication, data quality checks, reconciliation and pytest coverage.

> **Current status: Phase 2 complete (environment and database setup): verified in the cloud and on Windows 11.**
> Available now: validated configuration, a reusable PostgreSQL connection module, idempotent database and schema setup (`staging`, `warehouse`, `audit`), a connectivity checker and 52 pytest tests.
> No tables, ETL or data loads exist yet.
> Verified: **cloud** (PostgreSQL 16.16, 52/52 tests) and **local Windows 11** (PostgreSQL 17.12 in Docker, all tests and connection check passed, as reported by the project owner).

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
    A[CSV batch files] -->|Python + COPY| B[staging<br/>raw TEXT]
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

## ETL Highlights (planned)

- Initial load = the first batch; history split into 1 initial batch and 12 monthly 2017 batches
- File-level idempotency (SHA-256 registry) and row-level UPSERT on business keys
- Order Date watermark with a configurable look-back window for late-arriving rows
- Quarantine table for invalid rows; 13 data quality and reconciliation checks
- Atomic batch transactions, with batch audit logging in the `audit` schema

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
python -m src.database.init_db     # creates sales_warehouse + schemas (safe to re-run)
python -m src.database.check_connection
pytest -m "not integration"        # unit tests; see the setup guide for integration tests
```

## Project Layout (current)

```text
├── data/raw/            superstore_raw.csv (git-ignored) + .sha256
├── docs/                project documentation
├── sql/setup/           01_create_database.sql, 02_create_schemas.sql
├── src/database/        config, connection, init_db, check_connection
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
