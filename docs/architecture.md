# Warehouse Architecture

**Phase:** 1 – Design only. Components below are **planned**; none are implemented yet.

---

## 1. High-Level Data Flow

```mermaid
flowchart LR
    subgraph SRC["1. Source"]
        RAW["data/raw/<br/>superstore_raw.csv<br/>(pinned SHA-256)"]
        INC["data/incoming/<br/>batch files<br/>(initial + monthly)"]
        RAW -->|split by order date| INC
    end

    subgraph STG["2. Staging layer — schema: staging"]
        SR["stg_sales_raw<br/>all TEXT, as received"]
    end

    subgraph TRN["3. Transformation layer — SQL in staging"]
        SC["stg_sales_clean<br/>typed, cleaned, deduplicated"]
        REJ["audit.rejected_rows<br/>quarantine"]
    end

    subgraph DWH["4. Data warehouse — schema: warehouse"]
        DIMS["dim_date · dim_customer<br/>dim_product · dim_location<br/>dim_ship_mode"]
        FACT["fact_sales"]
        DIMS --> FACT
    end

    subgraph ANL["5. Analytics"]
        Q["sql/analytics/<br/>BR-01 … BR-15 queries"]
    end

    CTL[("audit schema<br/>batch_log · watermark<br/>dq_results")]

    INC -->|Python + psycopg COPY| SR
    SR -->|SQL cast and cleanse| SC
    SR -.->|failed rules| REJ
    SC -->|UPSERT| DIMS
    SC -->|UPSERT| FACT
    FACT --> Q
    DIMS --> Q

    CTL -.->|controls and audits| INC
    CTL -.-> SR
    CTL -.-> FACT
```

**Processing principle:** Python *orchestrates and moves* data (files → staging). PostgreSQL *transforms* it with set-based SQL (staging → warehouse). Heavy work stays inside the database, which keeps memory use on the local PC low.

---

## 2. Layer Responsibilities

### Layer 1 – Source

| Item | Detail |
|---|---|
| Contents | The immutable raw file (`data/raw/`) and batch files generated from it (`data/incoming/`) |
| Responsibility | Provide data exactly as received. The raw file is **never modified** |
| Controls | SHA-256 checksum verified before use; each batch file is checksummed when registered |
| After processing | Successful files move to `data/archive/`; failed files stay in `incoming/` for re-run |

### Layer 2 – Staging (`staging` schema)

| Item | Detail |
|---|---|
| Table | `staging.stg_sales_raw`: one TEXT column per source column, plus `batch_id`, `source_file`, `source_line_no`, `ingested_at` |
| Responsibility | Land data quickly and losslessly. **No business logic, no type casting** |
| Why all TEXT? | A malformed value (e.g. a bad date) cannot make the load fail; it is caught and quarantined by the next layer |
| Load method | PostgreSQL `COPY` through psycopg, streamed from the file (no full DataFrame in memory) |
| Lifetime | Transient: truncated before each batch. Batch history lives in `audit.batch_log` |

### Layer 3 – Transformation (SQL, `staging` schema)

| Item | Detail |
|---|---|
| Table | `staging.stg_sales_clean`: typed and cleaned rows for the current batch |
| Responsibility | Type casting, standardisation, derivations, validation, in-batch deduplication |
| Key rules | Parse `M/D/YYYY` dates · zero-pad postal codes · trim text · cast numerics · derive gross sales, discount amount and cost |
| Validation | Rows failing a blocking rule go to `audit.rejected_rows` with the rule name and the raw values |
| Dedup | Keep one row per `source_row_id` within the batch (latest line wins) |

### Layer 4 – Data warehouse (`warehouse` schema)

| Item | Detail |
|---|---|
| Tables | 5 dimensions + `fact_sales` ([data_model.md](data_model.md)) |
| Responsibility | Store conformed, historical, query-ready data with full referential integrity |
| Load method | Dimensions first, then fact. `INSERT … ON CONFLICT … DO UPDATE` on business keys |
| Integrity | Primary keys, foreign keys, unique business keys, CHECK constraints, "unknown" members |
| Transactions | Dimension + fact loads for one batch commit **atomically**: a failed batch leaves the warehouse unchanged |

### Layer 5 – Analytics

| Item | Detail |
|---|---|
| Contents | Version-controlled SQL in `sql/analytics/`, one file per business question (BR-01 … BR-15) |
| Responsibility | Answer the business questions directly from the star schema |
| Consumers | Analysts, pytest business-calculation tests, and any BI tool that connects to PostgreSQL |

### Control plane – `audit` schema

| Table | Purpose |
|---|---|
| `audit.batch_log` | One row per batch: file name, checksum, status (`RUNNING`/`SUCCESS`/`FAILED`/`SKIPPED`), row counts (read, staged, rejected, inserted, updated, unchanged), timings, error message |
| `audit.watermark` | High-water mark per source: last successfully loaded `order_date` and batch ID |
| `audit.rejected_rows` | Quarantined rows with the failed rule and the original values |
| `audit.dq_results` | Result of every data quality check per batch (check name, severity, pass/fail, failing-row count) |

---

## 3. Incremental Loading Support

The architecture supports incremental loading at two levels.

```mermaid
flowchart TD
    A[New batch file in data/incoming] --> B{Checksum already<br/>loaded with SUCCESS?}
    B -->|Yes| S[Mark SKIPPED<br/>idempotent re-run]
    B -->|No| C[Read watermark<br/>last_order_date]
    C --> D[COPY file into stg_sales_raw]
    D --> E[Clean, validate, dedup<br/>into stg_sales_clean]
    E --> F{Blocking DQ<br/>checks pass?}
    F -->|No| X[ROLLBACK<br/>batch FAILED, file kept]
    F -->|Yes| G[UPSERT dimensions]
    G --> H[UPSERT fact_sales<br/>on source_row_id]
    H --> I[Reconcile counts and sums]
    I --> J[Advance watermark<br/>COMMIT, batch SUCCESS]
    J --> K[Archive file]
```

1. **File level:** a checksum registry in `audit.batch_log` stops the same file from being processed twice.
2. **Row level:** UPSERT on business keys means overlapping or re-delivered rows update rather than duplicate. The watermark limits processing to new data, plus a configurable look-back window for late-arriving lines.

Full details: [etl_strategy.md](etl_strategy.md).

---

## 4. Environments

| Environment | Purpose | PostgreSQL | Status |
|---|---|---|---|
| **Cloud development** | Claude builds and runs automated tests during each phase | 16.16 (native Linux), `sales_warehouse` + `sales_warehouse_test`, non-superuser role | ✅ Phase 2 and Phase 3 verified by Claude |
| **Local – Windows 11** | Your verification run and day-to-day use | **17.12 in Docker** (container `sales-warehouse-db`), `sales_warehouse` + `sales_warehouse_test`; Python 3.13.5 `.venv` on D | ✅ Phase 2 verified by you (2026-12-24) · ⏸️ Phase 3 local verification pending |

Both environments run the **same code**. Differences are isolated in configuration (`.env`): host, port, database name, user and password. Paths are built with `pathlib` so they work on both Windows and Linux. Setup steps: [environment_setup.md](environment_setup.md).

### 4.1 Database layout (Phase 2 schemas + Phase 3 star schema)

| Object | Name | Purpose | Created in |
|---|---|---|---|
| Database | `sales_warehouse` (UTF-8) | The warehouse | Phase 2 |
| Schema | `staging` | Raw source data as received and intermediate cleansing tables (no tables yet) | Phase 2 |
| Schema | `warehouse` | Star schema fact and dimension tables | Phase 2 |
| Schema | `audit` | ETL control: batch tracking, watermarks, rejected rows, DQ results (no tables yet) | Phase 2 |
| Tables | `warehouse.dim_date`, `dim_customer`, `dim_product`, `dim_location`, `dim_ship_mode`, `fact_sales` | Star schema ([data_model.md](data_model.md)) | Phase 3 |
| Reference data | 1,826 `dim_date` rows; one Unknown member (key `-1`) in each non-date dimension | Seeded by DDL scripts 07–08 | Phase 3 |
| Test database | `sales_warehouse_test` | Integration tests only (name must end with `_test`) | Phase 2 |

No source data is loaded yet: `fact_sales` is empty until the ETL phase.

### 4.2 Database access components

```mermaid
flowchart LR
    ENV[".env / environment variables"] --> CFG["config.py<br/>load_database_config()<br/>validated DatabaseConfig"]
    CFG --> CON["connection.py<br/>get_connection()<br/>database_connection()"]
    CON --> PG[(PostgreSQL)]
    CON --> INIT["init_db.py<br/>database + schemas + star schema"]
    CON --> CHK["check_connection.py<br/>version, database, schemas"]
    CON --> VER["verify_schema.py<br/>tables, columns, constraints,<br/>indexes, seed data"]
    SQL["sql/setup/*.sql<br/>sql/ddl/warehouse/*.sql"] --> INIT
    SPEC["schema_spec.py<br/>expected structure"] --> VER
```

- **One place for settings:** every module gets its connection settings from `config.py`.
- **One way to connect:** `database_connection()` commits on success, rolls back on error, always closes, and enforces `DB_CONNECT_TIMEOUT`.
- **No secrets in output:** the password is excluded from `repr`, error messages are scrubbed, and logs show only `user@host:port/db`.

---

## 5. Planned Project Structure

> ✅ = exists now (after Phase 3). Everything else is planned and will be created in the phase that first needs it. No empty folders are created in advance.

```text
D:\postgres-sales-data-warehouse\
├── README.md                    ✅
├── PROJECT_PROGRESS.md          ✅
├── requirements.txt             ✅ approved dependencies (exact pins)
├── pytest.ini                   ✅ test paths, markers (integration)
├── .gitignore                   ✅ excludes .env, .venv, logs, raw data
├── .env.example                 ✅ configuration template (tracked); real .env is git-ignored
├── docs\                        ✅ all project documentation
├── data\
│   ├── raw\                     ✅ superstore_raw.csv (never modified, git-ignored) + .sha256
│   ├── incoming\                # batch files awaiting load
│   ├── archive\                 # successfully loaded batch files
│   └── processed\               # optional exports
├── sql\
│   ├── setup\                   ✅ 01_create_database.sql, 02_create_schemas.sql
│   ├── ddl\warehouse\           ✅ 01–06 tables/constraints/indexes, 07 Unknown members, 08 dim_date
│   ├── transform\               # staging → clean SQL
│   ├── load\                    # dimension and fact UPSERTs
│   ├── quality\                 # DQ check queries
│   └── analytics\               # BR-01 … BR-15 queries
├── src\                         ✅ Python package
│   ├── logging_config.py        ✅ shared logging setup
│   └── database\                ✅ config, connection, init_db, check_connection, schema_spec, verify_schema
├── tests\                       ✅ unit\ (no DB) and integration\ (dedicated *_test DB only)
├── config\                      # non-secret config files, if ever needed
├── scripts\                     # one-off utilities (e.g. batch file splitter)
├── logs\                        # rotating log files (git-ignored)
└── .venv\                       # created on each machine; never copied (git-ignored)
```

---

## 6. Design Principles

| Principle | How it is applied |
|---|---|
| Idempotency | Checksum registry + UPSERT + atomic batch transactions |
| Separation of concerns | Raw landing, cleansing and modelling are separate layers and schemas |
| Push-down processing | Set-based SQL in PostgreSQL rather than row-by-row Python |
| Low memory footprint | Streaming `COPY`; no full-history DataFrames |
| Auditability | Every row in `fact_sales` carries the `batch_id` that last wrote it |
| Security | Credentials only via environment variables or `.env`; parameterised SQL everywhere |
| Portability | Same code in cloud and on Windows; configuration-only differences |
