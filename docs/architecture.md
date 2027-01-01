# Warehouse Architecture

**Phase:** 1 – Design, updated through Phase 11. Components marked as implemented exist. Phases 1–11 are implemented and verified in the cloud and on Windows 11. Phases 1–10 are committed (latest commit `9d8eb1b`); Phase 11 is locally verified but not yet committed. The main database was loaded on 2026-12-27. Batch-file splitting and file archiving remain **planned**.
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
        SR["stg_sales_raw<br/>JSONB records,<br/>decoded field values"]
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
        Q["sql/analytics/<br/>23 reports, BR-01 … BR-15"]
    end

    CTL[("audit schema<br/>batch_log · dq_results<br/>load_log · watermark")]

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
| Table | `staging.stg_sales_raw` (**implemented in Phase 4**): each record as a JSONB array of strings (`raw_record`), with `batch_id`, `source_record_no`, `source_line_no`, a generated integer `field_count` and `ingested_at` |
| Responsibility | Land every record quickly with its decoded field values unchanged. **No business logic, no trimming, no type casting** |
| Why JSONB arrays? | Records with the wrong number of fields (20, 22, 0, 40,000…) and malformed values cannot make the load fail; they are kept with their field values and rejected by the next layer |
| What is preserved | Value level, not byte level: every record, its field count and its decoded field values in order. Original quoting, doubled quotes, line endings and bytes are not kept in the table; the CSV file, identified by its SHA-256 in `audit.batch_log`, remains the byte-level source of truth |
| Load method | PostgreSQL `COPY` through psycopg, streamed record by record from Python's strict `csv` reader (no DataFrame in memory) |
| Lifetime | **Append-only by convention**: no project code truncates or deletes staging rows; every batch stays, keyed by `batch_id`. Not enforced by the database: the ETL role owns the tables and could still change or delete them. Batch history lives in `audit.batch_log` |

### Layer 3 – Transformation (SQL, `staging` schema)

| Item | Detail |
|---|---|
| Table | `staging.stg_sales_clean` (**implemented in Phase 4**): typed, trimmed rows for each batch's valid records, read through the view `staging.v_stg_sales_raw_fields` |
| Responsibility | Type casting, standardisation, validation, in-batch deduplication. (Derived measures are generated columns on `fact_sales`.) |
| Key rules | Strict `M/D/YYYY` dates · zero-pad 4-digit postal codes · trim text · validated numeric casts |
| Validation | Records failing a row rule (R01–R13) go to `audit.rejected_rows` with the rule, column and untrimmed raw value; batch checks (B01–B04) fail the whole batch |
| Dedup | Rule R12: per trimmed whole-number Row ID, only the occurrence with the highest `source_record_no` can be clean (if it passes every rule); earlier occurrences are rejected with R12 and listed |

### Layer 4 – Data warehouse (`warehouse` schema)

| Item | Detail |
|---|---|
| Tables | 5 dimensions + `fact_sales` ([data_model.md](data_model.md)) |
| Responsibility | Store conformed, historical, query-ready data with full referential integrity |
| Load method | ✅ Phase 5 (`python -m src.etl.load_warehouse`): dimensions first, then fact. `INSERT … ON CONFLICT … DO UPDATE` on business keys; one extraction batch at a time, in strict batch order |
| Integrity | Primary keys, foreign keys, unique business keys, CHECK constraints, "unknown" members |
| Transactions | Dimension + fact loads for one batch commit **atomically**: a failed batch leaves the warehouse unchanged |

### Layer 5 – Analytics

| Item | Detail |
|---|---|
| Contents | ✅ Phase 10: 23 version-controlled, read-only SQL reports in `sql/analytics/<area>/` (kpi, sales, profitability, customers, products, regional, shipping) covering BR-01 … BR-15; registry and CSV runner in `src/analytics/` ([analytics.md](analytics.md)) |
| Responsibility | Answer the business questions directly from the star schema |
| Consumers | Analysts (`python -m src.analytics.run_report`), pytest business-calculation tests, and any BI tool that connects to PostgreSQL |
| Access | One `REPEATABLE READ READ ONLY` transaction per report, always rolled back; parameters bound, never formatted into SQL |
| Objects | None added: no table, view, index or materialized view (cloud PostgreSQL 16 evidence: every report under 70 ms on 9,994 facts) |

### Control plane – `audit` schema

| Table | Purpose |
|---|---|
| `audit.batch_log` ✅ Phase 4 | One row per batch: file name, checksum, header, status (`RUNNING`/`SUCCESS`/`FAILED`/`SKIPPED`), row counts (read, staged, valid, rejected; inserted/updated/unchanged reserved and left NULL, P5-02), timings, error message |
| `audit.load_log` ✅ Phase 5 | One row per load attempt of one batch: status, reprocess flag, fact and dimension counts, error message |
| `audit.load_check_results` ✅ Phase 5 | Result of every load check (L01–L10) per load |
| `audit.watermark` ✅ Phase 5 | Per source: last loaded batch, the load that moved it, and the latest loaded `order_date` |
| `audit.rejected_rows` ✅ Phase 4 | Rejected records with the failed rule, column and original value |
| `audit.dq_results` ✅ Phase 4 | Result of every data quality check per batch (code, name, severity, status, affected count, JSON details) |
| `audit.quality_run` ✅ Phase 8 | One row per recorded reconciliation run (`reconcile_warehouse --record`): every H-check result, the H14 fingerprint and outcome (insert-only) |
| `audit.quality_baseline` ✅ Phase 8 | Trusted H14 fingerprints per source: `automatic` (passed runs) or explicitly `accepted` (failed H14, with reason and user; insert-only) |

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
2. **Row level:** UPSERT on business keys means overlapping or re-delivered rows update rather than duplicate.
3. **Batch level (Phase 5):** extraction and loading are separate commands. The loader takes `SUCCESS` batches in strict ascending order, never skips one, and records its progress in `audit.watermark`. Every clean row of a batch is processed; rows older than the watermark's last order date minus the look-back window are flagged as late-arriving (warning), not dropped.

The diagram above is the Phase 1 single-pipeline design; as implemented, the steps up to "Blocking DQ checks" belong to `extract_stage` and the steps from "UPSERT dimensions" to "Advance watermark" to `load_warehouse`, each with its own transaction.

Full details: [etl_strategy.md](etl_strategy.md).

---

## 4. Environments

| Environment | Purpose | PostgreSQL | Status |
|---|---|---|---|
| **Cloud development** | Code is developed and the automated tests are run during each phase | 16.16 (native Linux), `sales_warehouse` + `sales_warehouse_test`, non-superuser role | ✅ Every phase verified before delivery (results in [PROJECT_PROGRESS.md](../PROJECT_PROGRESS.md)) |
| **Local – Windows 11** | Local verification and day-to-day use | **17.12 in Docker** (container `sales-warehouse-db`), `sales_warehouse` + `sales_warehouse_test`; Python 3.13.5 `.venv` on D | ✅ Phases 2–11 verified locally by the project owner. Phase 11: 916 unit tests passed, 415 integration tests passed, 7 skipped; real Docker restore test passed separately; Ruff and PowerShell syntax checks passed. Phase 11 not yet committed. |
| **Continuous integration** (Phase 11) | Lint, unit and integration tests on every push and pull request | `postgres:17` service container, `sales_warehouse_test` only | Workflow validated with actionlint; not yet run on GitHub (no remote configured) |

Both environments run the **same code**. Differences are isolated in configuration (`.env`): host, port, database name, user and password. Paths are built with `pathlib` so they work on both Windows and Linux. Setup steps: [environment_setup.md](environment_setup.md).

### 4.1 Database layout (Phase 2 schemas, Phase 3 star schema, Phase 4 staging and audit, Phase 5 load tables, Phase 6 and 7 views, Phase 8 quality tables)

| Object | Name | Purpose | Created in |
|---|---|---|---|
| Database | `sales_warehouse` (UTF-8) | The warehouse | Phase 2 |
| Schema | `staging` | Raw source records (decoded field values) and typed clean staging tables | Phase 2 |
| Schema | `warehouse` | Star schema fact and dimension tables | Phase 2 |
| Schema | `audit` | ETL control: batch tracking, watermarks, rejected rows, DQ results | Phase 2 |
| Tables | `warehouse.dim_date`, `dim_customer`, `dim_product`, `dim_location`, `dim_ship_mode`, `fact_sales` | Star schema ([data_model.md](data_model.md)) | Phase 3 |
| Reference data | 1,826 `dim_date` rows; one Unknown member (key `-1`) in each non-date dimension | Seeded by DDL scripts 07–08 | Phase 3 |
| Tables | `staging.stg_sales_raw`, `staging.stg_sales_clean`, `audit.batch_log`, `audit.rejected_rows`, `audit.dq_results` | Extraction and staging ([data_model.md](data_model.md) §8) | Phase 4 |
| View, functions | `staging.v_stg_sales_raw_fields`; `staging.try_parse_int`, `try_parse_decimal4`, `try_parse_mdy_date` (inlinable, not `STRICT`, since Phase 9) | Typed, trimmed access to raw records | Phase 4 (Phase 9) |
| Tables | `audit.load_log`, `audit.load_check_results`, `audit.watermark`; FK `fact_sales.batch_id` → `audit.batch_log` | Warehouse load ([data_model.md](data_model.md) §8.7) | Phase 5 |
| View | `warehouse.v_fact_sales_measures` (fact measures plus `unit_price_gross`, `unit_price_net`; nothing stored) | Reporting ([data_model.md](data_model.md) §4.1) | Phase 6 |
| View | `audit.v_incremental_load_audit` (one row per batch and load attempt; nothing stored) | Incremental-load audit ([data_model.md](data_model.md) §8.8) | Phase 7 |
| Tables, view | `audit.quality_run`, `audit.quality_baseline` (insert-only); `audit.v_quality_check_history` (one row per recorded run and check) | Data quality history and trusted baselines ([data_model.md](data_model.md) §8.9–8.10) | Phase 8 |
| Test database | `sales_warehouse_test` | Integration tests only (name must end with `_test`) | Phase 2 |

Source data reaches staging through `extract_stage` (Phase 4) and the star schema through `load_warehouse` (Phase 5); the main database was loaded on 2026-12-27 (9,994 facts). `reconcile_warehouse` (Phase 6) checks the whole warehouse against all loaded batches without writing anything ([etl_strategy.md](etl_strategy.md) §9.3). Phase 7 keeps this architecture: loading stays batch-incremental (one extraction batch at a time, batch-based watermark), and `audit.v_incremental_load_audit` reports its history ([etl_strategy.md](etl_strategy.md) §7.3). Phase 8 extends the reconciliation to H01–H14 (staging evidence, watermark, dimension attributes and provenance, unexpected changes against a trusted SHA-256 baseline); the checks stay read-only, and only the opt-in `--record` and the explicit `accept_quality_baseline` write audit rows ([etl_strategy.md](etl_strategy.md) §9.4–9.7).

### 4.2 Database access components

```mermaid
flowchart LR
    ENV[".env / environment variables"] --> CFG["config.py<br/>load_database_config()<br/>validated DatabaseConfig"]
    CFG --> CON["connection.py<br/>get_connection()<br/>database_connection()"]
    CON --> PG[(PostgreSQL)]
    CON --> INIT["init_db.py<br/>database + schemas + star schema"]
    CON --> CHK["check_connection.py<br/>version, database, schemas"]
    CON --> VER["verify_schema.py<br/>tables, columns, constraints,<br/>indexes, seed data, ETL objects"]
    CON --> EXT["etl/extract_stage.py<br/>file checks, COPY, rules,<br/>reconciliation, batch log"]
    CON --> LOAD["etl/load_warehouse.py<br/>admission, dimensions, facts,<br/>checks L01-L10, watermark"]
    SQL["sql/setup/*.sql<br/>sql/ddl/warehouse/*.sql<br/>sql/ddl/audit|staging|load/*.sql"] --> INIT
    TQ["sql/transform/*.sql<br/>sql/quality/*.sql"] --> EXT
    LQ["sql/load/*.sql<br/>sql/load_quality/*.sql"] --> LOAD
    CON --> REC["etl/reconcile_warehouse.py<br/>read-only full-history<br/>checks H01-H14"]
    RQ["sql/reconcile/*.sql"] --> REC
    REC -->|"--record"| QR["etl/quality_runs.py<br/>quality runs, baselines,<br/>locks"]
    ACC["etl/accept_quality_baseline.py<br/>explicit acceptance"] --> QR
    QR --> CON
    SPEC["schema_spec.py<br/>expected structure"] --> VER
    PIPE["pipeline/run_pipeline.py<br/>connection → schema → extract →<br/>load → reconcile → record? → reports?"] --> CHK
    PIPE --> VER
    PIPE --> EXT
    PIPE --> LOAD
    PIPE --> REC
    PIPE --> RPT["analytics/reports.py<br/>read-only reports, CSV"]
    BAK["database/backup.py<br/>pg_dump -Fc, validation,<br/>SHA-256, retention"] --> CON
    RST["database/verify_restore.py<br/>restore into a new *_test DB,<br/>checks, comparison"] --> CON
    HC["database/check_test_database.py<br/>read-only health check"] --> CON
```

- **One place for settings:** every module gets its connection settings from `config.py`.
- **One way to connect:** `database_connection()` commits on success, rolls back on error, always closes, and enforces `DB_CONNECT_TIMEOUT`.
- **No secrets in output:** the password is excluded from `repr`, error messages are scrubbed, and logs show only `user@host:port/db`.
- **Test-database guard (Phase 11):** whenever `TEST_DB_*` settings are loaded, the name must end with `_test`, must not be a reserved database and must differ from `DB_NAME`; otherwise the configuration fails before any connection.

---

## 5. Planned Project Structure

> ✅ = exists now (after Phase 11). Everything else is planned and will be created in the phase that first needs it. No empty folders are created in advance.

```text
D:\postgres-sales-data-warehouse\
├── README.md                    ✅
├── PROJECT_PROGRESS.md          ✅
├── requirements.txt             ✅ runtime dependencies (exact pins)
├── requirements-dev.txt         ✅ development dependencies: -r requirements.txt + pytest, pandas, ruff (Phase 11)
├── pyproject.toml               ✅ ruff configuration only (Phase 11)
├── .github\workflows\ci.yml     ✅ CI: lint, unit and integration tests on PostgreSQL 17 (Phase 11)
├── pytest.ini                   ✅ test paths, markers (integration)
├── .gitignore                   ✅ excludes .env, .venv, caches, logs, backups, reports, raw data
├── .env.example                 ✅ configuration template (tracked); real .env is git-ignored
├── docs\                        ✅ all project documentation
├── data\
│   ├── raw\                     ✅ superstore_raw.csv (never modified, git-ignored) + .sha256
│   ├── incoming\                # batch files awaiting load
│   ├── archive\                 # successfully loaded batch files
│   └── processed\               # optional exports
├── sql\
│   ├── setup\                   ✅ 01_create_database.sql, 02_create_schemas.sql
│   ├── ddl\warehouse\           ✅ 01–06 tables/constraints/indexes, 07 Unknown members, 08 dim_date, 09 unit-price view
│   ├── ddl\audit\               ✅ batch_log, rejected_rows, dq_results
│   ├── ddl\staging\             ✅ stg_sales_raw, typed view + parse functions, stg_sales_clean
│   ├── ddl\load\                ✅ load_log, load_check_results, watermark, fact_sales.batch_id FK, incremental audit view (Phase 7)
│   ├── ddl\quality\             ✅ quality_run, quality_baseline, quality history view (Phase 8)
│   ├── transform\               ✅ R01–R13 rejections, clean load (insert-only)
│   ├── load\                    ✅ admission (locks, state), dimension and fact UPSERTs, watermark
│   ├── load_quality\            ✅ L01–L10 load checks (read-only)
│   ├── reconcile\               ✅ H01–H14 full-history reconciliation (read-only; Phase 6, H10–H14 Phase 8)
│   ├── quality\                 ✅ B01–B04, W01–W05, I01–I04 (read-only)
│   └── analytics\               ✅ 23 read-only reports in kpi\, sales\, profitability\, customers\, products\, regional\, shipping\ (Phase 10)
├── src\                         ✅ Python package
│   ├── logging_config.py        ✅ shared logging setup
│   ├── database\                ✅ config, connection, init_db, check_connection, schema_spec, verify_schema;
│                                   backup, verify_restore, check_test_database (Phase 11)
│   ├── etl\                     ✅ source_spec, source_file, batch_log, staging_loader, validation, extract_stage;
│                                   load_spec, load_log, warehouse_loader, load_checks, load_warehouse (Phase 5);
│                                   reconcile_warehouse (Phase 6); quality_runs, accept_quality_baseline (Phase 8)
│   ├── analytics\               ✅ reports (registry, validation, read-only run, CSV), run_report CLI (Phase 10)
│   └── pipeline\                ✅ run_pipeline: the full pipeline in one command (Phase 11)
├── tests\                       ✅ unit\ (no DB) and integration\ (dedicated *_test DB only)
├── config\                      # non-secret config files, if ever needed
├── scripts\                     ✅ run_pipeline.ps1, backup_database.ps1, verify_restore.ps1 (Phase 11)
├── logs\                        ✅ rotating log files per command (init_db, check_connection, verify_schema, extract_stage, load_warehouse,
│                                   reconcile_warehouse, accept_quality_baseline, run_report, pipeline, backup, verify_restore, check_test_database),
│                                   pipeline_runs.jsonl, run_pipeline_ps.log (git-ignored)
├── backups\                     ✅ <db>_YYYYMMDD_HHMMSS.dump + .sha256 + .json, newest 7 valid kept (git-ignored)
├── reports\                     ✅ report exports; pipeline exports in reports\<run_id>\ (git-ignored)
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

---

## 7. Performance (Phase 9)

Phase 9 kept every layer, table, check and lock of Phases 1–8 and changed only how PostgreSQL plans the existing SQL:

| Component | Change | Effect (cloud, PostgreSQL 16.16) |
|---|---|---|
| Extraction (`extract_stage`) | `ANALYZE (SKIP_LOCKED)` of the staging key columns inside the batch transaction, before the checks | Repeated extraction of the full file 52–72 s → about 2–3 s (I01, B04, I03 no longer use 1-row estimates) |
| Load (`load_warehouse`) | `ANALYZE (SKIP_LOCKED)` of `fact_sales` and the four written dimensions inside the load transaction, before L04–L10 | Loads slightly faster; a reconciliation right after a load no longer meets stale statistics (H12 14.5 s → 0.11 s, H06 about 1 s → 14 ms) |
| Typed view | Parse functions no longer `STRICT`, so they are inlined | Parsing about 4× faster |
| Reconciliation (`reconcile_warehouse`) | `SET LOCAL jit = off` inside the read-only snapshot; H10, H12, H13 rewritten to exact hashed or keyed comparisons | Full reconciliation at 12 batches 10.3 s → 4.9 s |

Statistics are refreshed with `SKIP_LOCKED`, so a refresh never waits for another session: a table that is locked by a concurrent batch or by autovacuum is skipped, which can only make that batch's plans slower, never its results different. JIT is disabled only for the reconciliation transaction; no server setting is changed. Details, benchmarks and limitations: [etl_strategy.md §14](etl_strategy.md#14-performance-phase-9).

---

## 8. Analytics (Phase 10)

The analytics layer reads only the star schema (`warehouse.fact_sales` and its five dimensions), through 23 SELECT-only files in `sql/analytics/`. Each file declares its report name, requirements, grain, parameters and filter mode in a machine-checked header. `src/analytics/reports.py` is the only entry point: it looks a report up in its registry, validates `date_from`, `date_to` and `top_n`, binds them as parameters, runs the file in a `REPEATABLE READ READ ONLY` transaction that is rolled back, and exports CSV with the standard library. Nothing in Phases 1–9 changed: no measure, check, lock, table or fingerprint. Definitions, the report catalogue, tests and cloud benchmarks: [analytics.md](analytics.md).

---

## 9. Pipeline Orchestration and Operations (Phase 11)

Phase 11 adds orchestration and operational safety around the existing components without changing any of them: no measure, check, lock, table, fingerprint or command exit code changed.

```mermaid
flowchart LR
    S1[1. connection<br/>check_connection] --> S2[2. schema<br/>verify_schema checks]
    S2 --> S3[3. extract<br/>run_extract]
    S3 -->|SUCCESS or SKIPPED| S4[4. load<br/>run_load]
    S4 -->|LOADED or NOTHING| S5[5. reconcile<br/>H01-H14 read-only]
    S5 -->|--record only| S6[6. record<br/>record_run]
    S5 -->|passed, --report only| S7[7. reports<br/>reports/run_id/]
    S6 --> S7
    S7 --> S8[8. summary<br/>pipeline.log, pipeline_runs.jsonl]
    S1 & S2 & S3 & S4 & S5 -.->|blocking failure| X[stop with exit 1-10]
```

| Component | Responsibility | Writes |
|---|---|---|
| `src/pipeline/run_pipeline.py` | Runs the stages in order, stops at the first blocking failure, maps each outcome to one documented exit code (0–10), logs a summary with run, batch, load and quality-run IDs | What the reused stages write; `logs\pipeline.log`, `logs\pipeline_runs.jsonl`, `reports\<run_id>\` |
| `scripts\run_pipeline.ps1` | Task Scheduler entry point: project root, `.venv`, arguments passed through, exact exit code | `logs\run_pipeline_ps.log` |
| `src/database/backup.py` (+ `scripts\backup_database.ps1`) | `pg_dump -Fc` (inside the Docker container by default), validation, SHA-256 sidecar, evidence, retention of 7 valid backups | `backups\` only |
| `src/database/verify_restore.py` (+ `scripts\verify_restore.ps1`) | Restore into a new `*_test` database, schema/reconciliation/KPI checks, comparison with the evidence; separate guarded `drop` | The new restore database only |
| `src/database/check_test_database.py` | Read-only health check of the test database | Nothing |
| `.github/workflows/ci.yml` | Lint and tests against a throwaway PostgreSQL 17 service | Nothing outside the CI job |

Design rules: the pipeline never initialises or upgrades the database (`init_db` stays a deliberate step), never records a quality run without `--record`, never accepts an H14 baseline, never uses `--force` or `--reprocess`, and exports only registered reports. "No new data" (`SKIPPED`, `NOTHING`) is success, and reconciliation still runs. Operating instructions: [operations.md](operations.md).
