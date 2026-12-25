# Project Progress

**Project:** PostgreSQL Sales Data Warehouse
**Location:** `D:\postgres-sales-data-warehouse`
**Last updated:** 2026-12-24

---

## Phase Status

| Phase | Title | Status | Tested in cloud | Verified locally (Windows 11) |
|---|---|---|---|---|
| 1 | Project Understanding & Requirements | ✅ **Completed and approved** (2026-12-24) | Documentation checks only | Not applicable: no runnable code |
| 2 | Environment & Database Setup | ✅ **Completed**: cloud verified and locally verified (2026-12-24) | ✅ 52/52 pytest passed (×2 runs) + CLI checks (PostgreSQL 16.16) | ✅ **Verified on Windows 11** (run and reported by you): 41 unit + all integration tests passed, connection check passed (PostgreSQL 17.12 in Docker) |
| 3 | Data Warehouse Design & Schema Implementation | 🟡 **Implemented and cloud-verified** (2026-12-24) · ⏸️ local pending | ✅ 173/173 pytest passed (×2 runs, plus 173/173 on a brand-new database) + `verify_schema` PASSED (PostgreSQL 16.16) | ⏸️ **Not run yet.** Commands in the Phase 3 section below |
| 4+ | Defined by future phase prompts | ⏸️ Not started | – | – |

> **Testing policy:** "Tested in cloud" = verified in the cloud development environment (PostgreSQL 16.16, Python 3.13.18). "Verified locally" = run by you on the Windows 11 PC and reported back. Claude cannot execute commands on that machine, so local results are recorded **as you reported them**.

---

## Phase 3 – Data Warehouse Design & Schema Implementation 🟡 cloud verified · ⏸️ local pending

**Objective:** Implement the approved star schema in the `warehouse` schema (5 dimensions + `fact_sales`), with keys, constraints, indexes, Unknown members and the date dimension. No source data, staging logic or ETL.

### Approved decisions applied

| # | Decision |
|---|---|
| D1 | Warehouse tables only; no `staging`/`audit` tables yet |
| D2 | `fact_sales.batch_id` nullable, no foreign key yet |
| D3 | No Unknown member in `dim_date` |
| D4 / R3 | Derived measures as **STORED generated columns** with `ROUND(…, 4)` and a `NULLIF` guard: gross = sales ÷ (1 − discount); discount = gross − sales; cost = sales − profit |
| D5 | Allowed-value CHECKs on segment, category, region, ship mode (plus `Unknown`) |
| D6 | Unknown members seeded; `dim_date` populated (1,826 days) |
| D7 | `init_db` extended; new `verify_schema` command |
| D8 | Phase 2 "no tables" test replaced by a "6 / 0 / 0 tables per schema" test |
| D9 | `updated_at` maintained by ETL SQL (no triggers) |
| D10 | `iso_year` added next to `iso_week` (ISO 8601) |
| D11 | No test-only reset script |
| R1 | Product business key stays **UNIQUE (`product_id`, `product_name`)**: 32 IDs carry two distinct products with different list prices, sold concurrently |
| R2 | `created_at` + `updated_at` on all six tables (fact `loaded_at` renamed to `created_at`) |
| R4 (corrected) | `CHECK (key = -1 OR key > 0)` on the four non-date dimension keys; `CHECK (sales_key > 0)` on the fact; `dim_date.date_key` is not an identity |
| R5 | Unknown values: `UNKNOWN` / `Unknown` / `00000` |
| R6 | `data_model.md` and `etl_strategy.md` updated |

### Deliverables

| File | Status | Purpose |
|---|---|---|
| `sql/ddl/warehouse/01_dim_date.sql` … `05_dim_ship_mode.sql` | new | Dimension tables, constraints, comments |
| `sql/ddl/warehouse/06_fact_sales.sql` | new | Fact table, 6 FKs, 6 checks, 3 generated measures, 7 indexes |
| `sql/ddl/warehouse/07_seed_unknown_members.sql` | new | Key `-1` members (the only use of `OVERRIDING SYSTEM VALUE`) |
| `sql/ddl/warehouse/08_populate_dim_date.sql` | new | 1,826 dates with ISO year/week |
| `src/database/schema_spec.py` | new | Expected structure (single source of truth) |
| `src/database/verify_schema.py` | new | Read-only schema verification CLI (exit codes 0–4) |
| `src/database/init_db.py` | modified | Applies warehouse DDL after schemas; `--test`, `--schemas-only` options |
| `tests/unit/test_warehouse_ddl.py` | new | 33 tests: DDL rules, order, R4, formulas, init_db orchestration |
| `tests/unit/test_verify_schema.py` | new | 27 tests: spec consistency, comparison logic, CLI |
| `tests/integration/test_warehouse_schema.py` | new | 61 tests: structure, rerun, dim_date, ISO, keys, generated measures, constraints |
| `tests/integration/conftest.py` | modified | `rollback_conn` fixture (all row-level work rolled back) |
| `tests/integration/test_database_integration.py` | modified | D8 table-count test replacement |
| Docs | modified | `data_model.md`, `etl_strategy.md`, `architecture.md`, `environment_setup.md`, `business_requirements.md`, `README.md`, this file |

### Database objects (in `warehouse`)

| Object | Count |
|---|---|
| Tables | 6 (`dim_date`, `dim_customer`, `dim_product`, `dim_location`, `dim_ship_mode`, `fact_sales`) |
| Primary keys / unique keys / checks | 6 / 6 / 25 (37 total) |
| Foreign keys | 6 (all on `fact_sales`) |
| Indexes | 19 (12 from PK/UK + 7 secondary on `fact_sales`) |
| Seed rows | `dim_date` 1,826; one `-1` member in each of the 4 non-date dimensions; `fact_sales` 0 |

### Cloud verification (Claude, PostgreSQL 16.16, Python 3.13.18)

| Check | Result |
|---|---|
| psql: all setup + DDL scripts on a brand-new database, ×2, then a 3rd run on the Python-built test DB | ✅ exit 0 every time |
| `init_db --test` upgrading the existing Phase 2 test database | ✅ |
| `init_db` on the cloud main `sales_warehouse` | ✅ |
| `verify_schema` (fresh DB, test DB, main DB) | ✅ PASSED: 6 tables, 37 constraints, 6 FKs, 7 secondary indexes |
| `pytest` full suite on `sales_warehouse_test` | ✅ **173 passed, 0 failed, 0 skipped**, run 1 and run 2 |
| `pytest` full suite on a database that did not exist before the run | ✅ **173 passed** (one test-isolation bug was found by this run and fixed first; see issues) |
| `pytest` without a test DB | ✅ 101 passed, 72 skipped |
| `pytest -m "not integration"` | ✅ 101 passed, 72 deselected |
| Safety guard with `TEST_DB_NAME=sales_warehouse` | ✅ refused (exit 2) |
| Data left behind by tests | ✅ none: test DB holds only seed rows |
| `check_connection` (Phase 2 regression) | ✅ PASSED |
| Lint (ruff E/F/W/I/B/UP) | ✅ clean |

### Issues found and resolved

| Issue | Resolution |
|---|---|
| A unit test for `init_db --test` didn't clear `TEST_DB_*` environment variables, so it failed when the test DB had a different name (real environment variables correctly override `.env`) | Test now clears those variables; re-verified on a brand-new DB and the standard test DB |

### Limitations

- Verified on PostgreSQL 16 only. Your PostgreSQL 17.12 run is pending. No feature used is version-specific beyond PostgreSQL 12 (stored generated columns).
- `CREATE TABLE IF NOT EXISTS` does not alter an existing table with a different definition; `verify_schema` detects this.
- The FK from `fact_sales.batch_id` to `audit.batch_log` is deferred to the ETL phase (D2).

### Local Windows verification (you)

| Step | Status |
|---|---|
| Unit tests, integration tests on `sales_warehouse_test`, `init_db` + `verify_schema` on `sales_warehouse` | ⏸️ pending |

---

## Phase 2 – Environment & Database Setup ✅ Completed (cloud + local)

**Objective:** Prepare the Python and PostgreSQL environment, create the database and schemas, and provide reusable configuration and connection components. No tables, ETL or loading.

### Environment assessment (2026-12-24)

| Item | Local Windows 11 (folder names only; no commands could run) | Cloud |
|---|---|---|
| Python | 3.13 and 3.14 folders present (`AppData\Local\Programs\Python`) | 3.13.18 |
| Git | `C:\Program Files\Git` present; version unknown | 2.43.0 |
| PostgreSQL | Not found in Windows program folders. Docker/WSL contents can't be inspected | 16.16 running |
| Docker | Docker Desktop installed; disk on `D:\DockerDesktopData\DockerDesktopWSL` | Client only, no daemon |
| WSL | Ubuntu disk folder `D:\WSL\Ubuntu` | n/a |
| Project dir | `D:\postgres-sales-data-warehouse` ✅ | mirrored for testing |
| `requirements.txt` | Present (Phase 1); unchanged in Phase 2 | Installed exactly; `pip check` clean |
| `.gitignore` | Present; `.env` ignored, `.env.example` tracked (re-verified) | – |
| Local shell | ❌ Still unavailable: needs ~17 GB of free disk space | – |

### Deliverables

| File | Purpose |
|---|---|
| `.env.example` | Configuration template (tracked; no real credentials) |
| `pytest.ini` | Test paths, `integration` marker, strict markers |
| `sql/setup/01_create_database.sql` | Creates `sales_warehouse` if missing (psql `\gexec`; `-v db_name=` override) |
| `sql/setup/02_create_schemas.sql` | `staging`, `warehouse`, `audit` + descriptions (plain SQL, idempotent) |
| `src/__init__.py`, `src/logging_config.py` | Package marker; shared logging setup |
| `src/database/__init__.py` | Public API exports |
| `src/database/config.py` | python-dotenv loading, validation, clear errors, password-safe `DatabaseConfig` |
| `src/database/connection.py` | psycopg 3 `get_connection()` + `database_connection()` context manager, timeouts, sanitised errors with hints |
| `src/database/init_db.py` | Python equivalent of the setup SQL (no psql needed on Windows) |
| `src/database/check_connection.py` | Version, current database, schema checks, exit codes 0–4 |
| `tests/conftest.py`, `tests/unit/*` (3 files) | 41 unit tests, no database needed |
| `tests/integration/*` (2 files) | 11 integration tests; skipped unless `TEST_DB_NAME` is set; refuses names not ending in `_test` |
| `docs/environment_setup.md` | New: cloud vs local setup, PostgreSQL options, PowerShell steps, troubleshooting |

Updated: `README.md`, `PROJECT_PROGRESS.md`, `docs/architecture.md`, `docs/technology_stack.md`, plus `docs/etl_strategy.md` and `docs/data_model.md` (control schema renamed `etl` → `audit`, settings renamed `PG*` → `DB_*`, database renamed `sales_dwh` → `sales_warehouse`, as specified in Phase 2).

### Cloud test results (cloud only, not local)

| Test | Result |
|---|---|
| `pip install -r requirements.txt` in a fresh Python 3.13.18 venv | ✅ all pins installed; `pip check` clean |
| psql: `01_create_database.sql` ×2 | ✅ run 1 created the database; run 2 skipped it; exit 0 both |
| psql: `02_create_schemas.sql` ×2 | ✅ run 2 printed "already exists, skipping"; exit 0 both |
| `python -m src.database.init_db` ×2 | ✅ exit 0 both; idempotent |
| `python -m src.database.check_connection` | ✅ exit 0: PostgreSQL 16.16, `sales_warehouse`, 3/3 schemas |
| Failure: unknown database / wrong password / missing settings / schemas missing / closed port | ✅ exit 2 / 2 / 1 / 3 / 2, each with a clear hint |
| Password leak scan of all CLI output | ✅ 0 occurrences |
| Connect-timeout path (unroutable host) | ⚠️ **Not testable in the cloud**: the sandbox refuses instead of hanging. Covered by a unit test that checks the timeout is passed to libpq |
| `pytest` without a test DB | ✅ 40 passed, 11 skipped (before the final unit test was added) |
| `pytest` with `sales_warehouse_test` (created fresh by the Python initialiser) | ✅ **52 passed**, then **52 passed** again on re-run |
| `pytest -m "not integration"` | ✅ 41 passed, 11 deselected |
| Safety guard with `TEST_DB_NAME=sales_warehouse` | ✅ refused before touching the database (exit 2) |
| Tables created in project schemas | ✅ 0 (Phase 2 scope respected) |
| Docker / PostgreSQL 18 | ⚠️ Not testable in the cloud (no Docker daemon; only PostgreSQL 16 is available) |

### Verified local environment (Windows 11, reported 2026-12-24)

| Item | Value |
|---|---|
| OS | Windows 11 |
| Python | 3.13.5, in `D:\postgres-sales-data-warehouse\.venv` (created on the PC, not copied) |
| PostgreSQL | **17.12** in Docker container **`sales-warehouse-db`** (the existing PostgreSQL 17 setup was reused; no PostgreSQL 18 installed) |
| Main database | `sales_warehouse` |
| Test database | `sales_warehouse_test` |
| Storage | Docker storage and all project files on the D drive |
| Configuration | `.env` (connection settings) and `.env.postgres` (container settings) in the project root; both git-ignored |
| Git | Repository initialised; initial commit `4bd43b9` |

### Local Windows test results (run and reported by you, not executed by Claude)

| Test | Result |
|---|---|
| `.venv` created with Python 3.13.5 | ✅ |
| `pip install -r requirements.txt` | ✅ |
| `pip check` | ✅ passed |
| Unit tests (`pytest -m "not integration"`) | ✅ 41/41 passed |
| Integration tests against `sales_warehouse_test` | ✅ all passed (exact count not reported; the suite has 11) |
| Combined `python -m pytest -v` | ✅ passed |
| `python -m src.database.check_connection` | ✅ passed |
| Schemas `staging`, `warehouse`, `audit` | ✅ verified |

### Cloud vs local at a glance

| | Cloud (Claude) | Local Windows 11 (you) |
|---|---|---|
| Python | 3.13.18 | 3.13.5 |
| PostgreSQL | 16.16 (native, Linux) | 17.12 (Docker) |
| Unit tests | 41/41 ✅ | 41/41 ✅ |
| Integration tests | 11/11 ✅ (×2) | all ✅ |
| Connection check | ✅ | ✅ |
| Schema setup re-run safety | ✅ psql ×2 + Python ×2 | not separately reported |
| Who ran it | Claude | You |

### Decisions and findings

| # | Item |
|---|---|
| P2-01 | Control schema is `audit` (Phase 2 spec); all docs updated from `etl` |
| P2-02 | Settings use `DB_*` / `TEST_DB_*` names; `.env` loaded by python-dotenv; real environment variables take precedence |
| P2-03 | PostgreSQL 14 reached end of support on 2026-11-12. Code still works on 14+, but local recommendation is **18.x**; `check_connection` warns on 14 |
| P2-04 | Recommended local route: reuse an existing 15+ server if Step 0 finds one, else Docker `postgres:18-alpine`. **Outcome:** the existing PostgreSQL 17.12 Docker setup was reused (container `sales-warehouse-db`); 17 is supported until Nov 2029 |
| P2-05 | `init_db.py` added so Windows needs no `psql` |
| P2-06 | Integration tests isolated: `TEST_DB_*` settings, `_test` name guard, never drop anything |

### Open items

| # | Item |
|---|---|
| O-01 | ✅ Closed: local PostgreSQL = existing Docker PostgreSQL 17.12 |
| O-02 | ✅ Closed: Part B run on Windows; results recorded above |
| O-03 | Optional later: a least-privilege application role instead of `postgres` for ETL |
| O-04 | Optional check: confirm no secrets were committed, with `git ls-files | Select-String '\.env'` (expected output: only `.env.example`) |

---

## Phase 1 – Project Understanding & Requirements ✅

**Objective:** Define the business scope, requirements, source data, architecture, dimensional model, ETL strategy and technology stack. Nothing is implemented in this phase.

### Deliverables

| File | Content | Status |
|---|---|---|
| `README.md` | Overview, status, dataset source/licence/checksum, document index | ✅ |
| `PROJECT_PROGRESS.md` | This file | ✅ |
| `requirements.txt` | Approved, pinned Python dependencies | ✅ |
| `.gitignore` | Excludes `.env`, `.venv`, pip cache, logs, backups, raw data | ✅ |
| `data/raw/superstore_raw.csv` | Pinned raw dataset (never modified; git-ignored) | ✅ |
| `data/raw/superstore_raw.csv.sha256` | Checksum for verification (tracked in Git) | ✅ |
| `docs/business_requirements.md` | Scenario, BR-01…BR-15, measures, reconciliation baseline, NFRs | ✅ |
| `docs/source_data.md` | Dataset evaluation, columns, counts, 13 DQ findings, licensing, acquisition record | ✅ |
| `docs/architecture.md` | 5-layer architecture, incremental flow, folder plan | ✅ |
| `docs/data_model.md` | Star schema, grain, keys, constraints, traceability | ✅ |
| `docs/etl_strategy.md` | Load, watermark, dedup, DQ checks, error handling, approved rules | ✅ |
| `docs/technology_stack.md` | Stack, approved dependencies, versions, local setup notes | ✅ |

### Verification performed

| Check | Where | Result |
|---|---|---|
| Project folder | Local PC | `D:\postgres-sales-data-warehouse` exists; access granted to this folder only |
| Local software discovery (folder names only) | Local PC | Python 3.13/3.14 and Git found; Docker Desktop and WSL Ubuntu data folders on D. **PostgreSQL not found** in standard Windows paths |
| Local command execution | Local PC | ❌ Not possible: the desktop shell needs ~17 GB of free disk space. Not pursued, to protect C drive space |
| PostgreSQL accessibility | Cloud | ✅ 16.16 started and answered queries |
| Dataset profiling | Cloud (pandas) | 9,994 × 21 profiled; 13 DQ findings |
| Raw file on D drive | Local PC via file bridge | ✅ Saved, read back, SHA-256 matches |
| Windows wheel availability | Cloud (download test) | ✅ All 4 pinned packages have `cp313-win_amd64` / pure-Python wheels |
| `.gitignore` behaviour | Cloud (throw-away `git init`) | ✅ Raw CSV ignored, `.sha256` tracked (details in the final report) |
| Documentation consistency | Cloud (automated script) | ✅ All files present; 0 broken links; BR-01…BR-15 traced to the model; DQ references defined |
| Mermaid diagrams | Cloud (Mermaid 11 parser) | ✅ 6/6 parse. Not yet viewed rendered on GitHub |

### Approved decisions (2026-12-24)

| # | Decision |
|---|---|
| A-01 | **Project path:** keep `D:\postgres-sales-data-warehouse`; do not move. (The `D:\Projects\…` path in the Phase 1 prompt is superseded.) |
| A-02 | **Dataset:** Sample Superstore (21 columns, 9,994 lines, 2014–2017), SHA-256 `58fb59c6…6c4b7a97` |
| A-03 | **Dataset file:** the cloud-verified copy is saved in `data\raw\` and kept out of Git; source, checksum, encoding, licensing and acquisition are documented in `docs/source_data.md` |
| A-04 | **Dependencies:** `psycopg[binary]` and `python-dotenv` added (alongside pandas and pytest) in `requirements.txt` |
| A-05 | **DQ-06 duplicates:** Row IDs 3406 and 3407 are **both loaded** and flagged with a DQ warning; neither is deleted |

### Project rules (approved)

| # | Rule |
|---|---|
| P-01 | Preserve the raw source data without modification |
| P-02 | All cleaning and corrections go through documented transformation logic |
| P-03 | Incremental loading is idempotent: re-running a batch creates no duplicates |
| P-04 | Late-arriving records are detected, flagged and UPSERTed, not dropped |
| P-05 | Source-to-warehouse reconciliation checks for every batch and for the full history |
| P-06 | Product business key = (Product ID, Product Name) |
| P-07 | Cloud and local Windows test results are reported separately |
| P-08 | Local testing is never reported as passed until it has been run on the Windows PC |
| P-09 | All project files and datasets stay on the D drive |

### Design decisions (from Phase 1 analysis)

| # | Decision | Rationale |
|---|---|---|
| D-01 | Develop and test in the cloud; deliverables saved to the D drive | Your instruction |
| D-02 | Fact grain = one source order line (Row ID) | Order + product is not unique (DQ-07) |
| D-03 | `dim_store` replaced by `dim_location` | The source has no stores; location varies per order (DQ-08) |
| D-04 | `INSERT … ON CONFLICT` instead of `MERGE` | Works on PostgreSQL 9.5+; local version unknown |
| D-05 | Order Date watermark + 7-day look-back + UPSERT | The source has no update timestamp (DQ-13) |
| D-06 | SCD Type 1 | No attribute history in the source |

### Still open (not blocking Phase 2)

| # | Item | Needed by |
|---|---|---|
| O-01 | Local PostgreSQL route → moved to Phase 2 open items | – |
| O-02 | Tunable defaults: look-back of 7 days, reject threshold of 5% | Can change any time through `.env` |

### Limitations

- Local Python, Git and PostgreSQL details are inferred from folder names only; no local commands could be run.
- Dataset figures were verified on a GitHub mirror of the Kaggle file (Kaggle is blocked from the cloud environment).
- No formal dataset licence exists; the raw file is therefore kept out of Git.

---

## Change Log

| Date | Phase | Change |
|---|---|---|
| 2026-12-24 | 1 | Initial documentation set created |
| 2026-12-24 | 1 | Phase 1 approved. Raw dataset + checksum saved, `requirements.txt` and `.gitignore` added, licensing and acquisition documented, approved decisions and rules recorded |
| 2026-12-24 | 2 | Config, connection module, setup SQL, init and check CLIs, 52 tests, environment_setup.md; `etl`→`audit`, `PG*`→`DB_*` renames across docs. Cloud-verified; local pending |
| 2026-12-24 | 2 | Cloud implementation approved. Step 0 expanded into a read-only Docker/PostgreSQL 17 discovery checklist |
| 2026-12-24 | 2 | **Phase 2 completed.** Local Windows 11 verification reported (Python 3.13.5, PostgreSQL 17.12 in Docker `sales-warehouse-db`, all tests and connection check passed; Git commit `4bd43b9`). Documentation only; no code or database changes |
| 2026-12-24 | 3 | Phase 3 implemented: warehouse DDL (8 scripts), `schema_spec`, `verify_schema`, `init_db` extension, 121 new tests (173 total); docs updated. Cloud-verified (173/173 ×2); local pending |
