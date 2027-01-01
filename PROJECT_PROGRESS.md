# Project Progress

**Project:** PostgreSQL Sales Data Warehouse
**Location:** `D:\postgres-sales-data-warehouse`
**Last updated:** 2026-12-31

---

## Phase Status

| Phase | Title | Status | Tested in cloud | Verified locally (Windows 11) |
|---|---|---|---|---|
| 1 | Project Understanding & Requirements | ✅ **Completed and approved** (2026-12-24) | Documentation checks only | Not applicable: no runnable code |
| 2 | Environment & Database Setup | ✅ **Completed**: cloud verified and locally verified (2026-12-24) | ✅ 52/52 pytest passed (×2 runs) + CLI checks (PostgreSQL 16.16) | ✅ **Verified on Windows 11** (run and reported by the project owner): 41 unit + all integration tests passed, connection check passed (PostgreSQL 17.12 in Docker) |
| 3 | Data Warehouse Design & Schema Implementation | ✅ **Completed and locally verified** — commit `97dc117` | ✅ 173/173 pytest passed (×2 runs, plus 173/173 on a brand-new database) + `verify_schema` PASSED (PostgreSQL 16.16) | ✅ **Verified on Windows 11** (run and reported by the project owner), commit `97dc117` |
| 4 | Data Extraction & Staging | ✅ **Completed: cloud verified and locally verified** (2026-12-26) | ✅ 373/373 pytest passed (×2 runs) before the audit fixes; **389/389** after them + real-file extraction, `verify_schema` PASSED (PostgreSQL 16.16) | ✅ **Verified on Windows 11** (run and reported by the project owner, PostgreSQL 17.12): `init_db` + `verify_schema` PASSED on the test and main databases; real CSV extraction `SUCCESS` (9,994 read / staged / valid, 0 rejected); identical re-run `SKIPPED`. After the audit fixes: `init_db --test` + `verify_schema --test` PASSED and the full pytest suite **389 passed** on `sales_warehouse_test` |
| 5 | Warehouse Loading | ✅ **Completed: cloud verified and locally verified** — commit `a6daf45` | ✅ **602/602** pytest passed (×2 runs) + DDL ×2 on a fresh database, `verify_schema` PASSED, real-file load with exact totals (PostgreSQL 16.16) | ✅ **Verified on Windows 11** (confirmed by the project owner on 2026-12-28; no local test count was provided, so none is recorded). Production load on the main database 2026-12-27: 9,994 facts, L01–L10 all `PASS` (from `logs\load_warehouse.log`) |
| 6 | Data Transformation & Warehouse Loading | ✅ **Completed: cloud verified and locally verified** — commit `3d73ed6` | ✅ **684/684** pytest passed (×2 runs) + view DDL ×2, `verify_schema` PASSED, real-file reconciliation with exact baseline (PostgreSQL 16.16) | ✅ **Verified on Windows 11** (confirmed by the project owner on 2026-12-28: full test suite passed, production `verify_schema` passed, H01–H09 passed with all baseline figures matching, working tree clean after commit; no local test count was provided, so none is recorded). Log: `logs\reconcile_warehouse.log` 2026-12-28 09:47 |
| 7 | Incremental Data Loading | ✅ **Implemented, cloud verified and locally verified** (2026-12-28); committed — `752b538` | ✅ **714/714** pytest passed (×2 runs) + DDL ×2 on a fresh database, `verify_schema` PASSED, real file in 14 incremental batches with exact baseline (PostgreSQL 16.16) | ✅ **Verified on Windows 11**: 713 full-suite tests passed plus the new regression test run separately (1 passed); the 714-test suite was not run locally in one go. Test and main database `init_db` and `verify_schema` PASSED; H01–H09 PASS with every baseline figure matching (details in the Phase 7 section) |
| 8 | Data Quality & Validation | ✅ **Implemented, cloud verified and locally verified** (2026-12-30); committed — `6d5d279` (with Phase 9) | ✅ **913/913** pytest passed (×2 runs) + `init_db`/`verify_schema` on the test, a fresh and an upgraded database, real-file history H01–H14 PASS with `--expect-baseline` (PostgreSQL 16.16) | ✅ **Verified on Windows 11** (project owner's reports): Steps 1–6 as recorded below; after Steps 7–12, **913 passed** and production reconciliation 14 checks passed |
| 9 | Performance Optimization | ✅ **Implemented, cloud verified and locally verified** (2026-12-30); committed — `6d5d279`; production H14 baseline acceptance pending | ✅ **932/932** pytest passed (×2 runs) + `init_db`/`verify_schema` on the test, a fresh and an upgraded database; before/after content identical; benchmarks (PostgreSQL 16.16, cloud only) | ✅ **Verified on Windows 11** (PostgreSQL 17, the project owner's report): test `init_db`/`verify_schema` PASSED, 932 passed ×2, ruff passed, `git diff --check` clean, main `init_db`/`verify_schema` PASSED, production reconciliation 14/14 PASS (H14 `no_trusted_baseline`) |
| 10 | Reporting & Analytical SQL | ✅ **Implemented, cloud verified and locally verified**; committed — `9d8eb1b` | ✅ **1,176/1,176** pytest passed (×2 runs): 23 reports checked against the exact baseline, published Superstore figures and an independent pandas/Decimal oracle; 22/22 mutants caught; benchmarks (PostgreSQL 16.16, cloud only) | ✅ **Verified on Windows 11** (project owner's report): **1,176 passed** |
| 11 | Pipeline Orchestration & Production Readiness | ✅ **Implemented, cloud verified and locally verified** (2027-01-01); not committed | ✅ **1,338 tests** collected: 1,337 passed and 1 skipped, ×2 runs; CI simulated without raw CSV; ruff, `git diff --check`, actionlint clean (PostgreSQL 16.16, cloud only) | ✅ **Verified on Windows 11**: 916 unit tests passed; 415 integration tests passed and 7 skipped; real Docker restore test passed separately; full suite passed after test database reset; Ruff passed; pipeline dry-run passed; schema verification and test-database health check passed; all three PowerShell scripts passed syntax checks. |
| 12+ | Defined by future phase prompts | ⏸️ Not started | – | – |

> **Testing policy:** "Tested in cloud" = verified in the cloud development environment (PostgreSQL 16.16, Python 3.13.18). "Verified locally" = run by the project owner on the Windows 11 machine and reported back. The cloud development environment cannot execute commands on that machine, so local results are recorded **as reported**.

---

## Phase 11 – Pipeline Orchestration & Production Readiness ✅ implemented, cloud verified and locally verified (2027-01-01); not committed

**Objective:** make the warehouse operable as a whole: one pipeline command over the existing steps, documented exit codes, scheduling, validated backups with restore verification, test-database safety and health checks, development tooling and CI, and public-portfolio documentation. Implemented in one coordinated round from the approved Phase 11 audit and design, on top of commit `9d8eb1b` (branch `master`). No Phase 1–10 business logic, SQL measure, H01–H14 result, H14 fingerprint or existing command exit code was changed; no production data was changed; nothing has been committed or pushed, and no remote was configured.

### Approved decisions

| # | Decision |
|---|---|
| P11-D1 | Quality recording is opt-in: the pipeline records only with `--record`. The first production H14 baseline is established manually; no baseline is ever accepted automatically |
| P11-D2 | Neutral, professional public wording in this file; history, dates, commits, decisions, test results and limitations preserved |
| P11-D3 | No `LICENSE` file and no implied licence |
| P11-D4 | The intermittent Phase 9 planner-estimate test is left unchanged (implementation and assertions) |
| P11-D5 | Backups: keep the newest 7 valid backups in `backups\` |
| P11-D6 | Stack: Python, PostgreSQL 17, Docker, PowerShell, GitHub Actions; no Airflow, Spark or Kafka |
| P11-D7 | No commit, push or remote change; local verification and the commit are done by the project owner |

### Deliverables

| Workstream | Change | Files |
|---|---|---|
| G13 test-database safety | `TEST_DB_NAME` must be a valid identifier ending with `_test`, not reserved, and different from `DB_NAME` (case-insensitive); checked inside `load_database_config` for the test prefix, so every `--test` command and the test session fail with `ConfigurationError` before connecting; `DB_NAME` unchanged | `src/database/config.py`, `tests/integration/conftest.py` |
| G8 real-file guard | Shared `needs_real_file` marker: skipped only when the CSV is absent (with a reason); a changed file fails its checksum test; synthetic tests always run | `tests/integration/real_file.py`, `tests/integration/conftest.py`; marker on the real-file tests of `test_incremental_loading.py`, `test_load_warehouse.py`, `test_performance_optimizations.py` (import and two decorators only), `test_reconcile_warehouse.py`, `test_reports_real_file.py` |
| G1/G3/G5 pipeline | `python -m src.pipeline.run_pipeline`: connection → schema verification → extraction → load → reconciliation → optional `--record` → optional `--report` export → summary; stops at the first blocking failure; `SKIPPED`/`NOTHING` are success and reconciliation still runs; separate exit codes 0–10; `--dry-run` connects to nothing and writes no file; `logs\pipeline.log`, `logs\pipeline_runs.jsonl`, `reports\<run_id>\` | `src/pipeline/__init__.py`, `src/pipeline/run_pipeline.py` |
| G6 reconciliation summary | Summary line names the H14 outcome (`… (14 checks; H14=no_trusted_baseline; …)`); results, fingerprint and exit codes unchanged; `log_report` exposed for the pipeline | `src/etl/reconcile_warehouse.py` |
| G4 logging | `--log-file` (defaults `logs\init_db.log`, `logs\verify_schema.log`, `logs\check_connection.log`) through `configure_logging`; console output unchanged | `src/database/init_db.py`, `verify_schema.py`, `check_connection.py` |
| G2 scheduling | PowerShell wrapper (project root, `.venv`, arguments passed through, exact exit code, `logs\run_pipeline_ps.log`); Task Scheduler, `schtasks` and cron instructions; no scheduled task created | `scripts/run_pipeline.ps1`, `docs/operations.md` §10 |
| G12 backup and restore | `pg_dump -Fc` (inside the Docker container by default, or local tools), `PGDMP` + `pg_restore --list` validation, SHA-256 sidecar, read-only evidence (table counts, H14 fingerprint, KPI scorecard), retention of 7 valid backups only after the new one validated; restore only into a new `*_test` database (never `DB_NAME`/`TEST_DB_NAME`, never `--clean`/`--create`, never over an existing database), checksum first, then schema, reconciliation, scorecard and comparison with the evidence; separate guarded `drop` with `--confirm` | `src/database/backup.py`, `src/database/verify_restore.py`, `scripts/backup_database.ps1`, `scripts/verify_restore.ps1` |
| G9 health check | Read-only `check_test_database`: schema, leftover test-source rows, `RUNNING` batches/loads, staging volume and sources, real-file readiness; verdict `CLEAN`/`REVIEW`; no cleanup; reset procedure documented | `src/database/check_test_database.py`, `docs/operations.md` §19 |
| G10 tooling | `requirements-dev.txt` (`-r requirements.txt` + pytest 9.2.0, pandas 3.1.2, ruff 0.17.8); pytest and pandas moved out of `requirements.txt` with unchanged pins; `pyproject.toml` with the ruff rules | `requirements.txt`, `requirements-dev.txt`, `pyproject.toml` |
| G11 CI | GitHub Actions: Python 3.13, `postgres:17` service, PostgreSQL 17 client tools, guard step, ruff, CLI smoke tests, unit tests, `init_db`/`verify_schema --test`, integration tests (real-file tests skip), health check; no secrets | `.github/workflows/ci.yml` |
| G19 Git hygiene | `.ruff_cache/` and `*.dump.partial` ignored; all existing rules kept | `.gitignore` |
| G7 tests | 162 new tests (1,176 → 1,338): pipeline with fakes and end to end, test-database safety, logging, real-file guard, backup and restore (fake tools, local tools, stand-in Docker), health check | `tests/unit/conftest.py`, `test_pipeline.py`, `test_test_database_safety.py`, `test_backup.py`, `test_check_test_database.py`; `tests/integration/scratch_db.py`, `test_pipeline_end_to_end.py`, `test_real_file_guard.py`, `test_restore_verification.py`, `test_test_database_health.py` |
| G14–G16 docs | New `docs/operations.md` (21 sections); README rewritten for the public portfolio; this file reworded neutrally; `docs/architecture.md` (§9, components, structure, the duplicated Phase 10 status sentence fixed), `docs/environment_setup.md`, `docs/technology_stack.md`, `docs/analytics.md` (status line) | `docs/*.md`, `README.md`, `PROJECT_PROGRESS.md` |

**One existing rule test was extended:** `tests/unit/test_etl_sql_rules.py::test_no_destructive_sql_in_production_python` forbids `DROP DATABASE` in `src/`. The approved guarded removal of a restore database (`verify_restore drop`) needs exactly one such statement, so the test now allows exactly that one statement in `src/database/verify_restore.py` and still rejects any other destructive statement anywhere in `src/`.

### Pipeline exit codes

0 success (including no new data) · 1 configuration or option error · 2 database unavailable · 3 schema verification failed · 4 extraction failed · 5 load failed or refused · 6 reconciliation failed · 7 locked or retryable · 8 quality run not recorded after a passed reconciliation · 9 report export failed · 10 internal error. Details: [docs/operations.md](docs/operations.md) §11.

### Cloud verification (development environment, PostgreSQL 16.16, Python 3.13.18)

- **Full suite twice:** 1,338 tests collected (916 unit, 422 integration); **1,337 passed, 1 skipped** in 122 s and 125 s. The skipped test runs the restore through a real Docker container and is opt-in (`SALES_DWH_TEST_DOCKER_CONTAINER`); the cloud has no PostgreSQL container image (Docker Hub is blocked there).
- **All 1,176 earlier tests are still present**; the only changes to existing test files are the `needs_real_file` markers (and one `import pytest`), the test-database config guard in `tests/integration/conftest.py`, and the rule-test allow-list described above. The Phase 9 planner-estimate test is unchanged and passed in both runs.
- **Static checks:** ruff passed (`E,F,W,I,B,UP`, line length 120, also via `pyproject.toml`); `git diff --check` equivalent against the `9d8eb1b` tree clean; actionlint 1.7.12 found no problem in the workflow; every Mermaid diagram renders (Mermaid 11); every relative Markdown link and anchor resolves.
- **CI simulation** (copy of the project without the raw CSV, fresh virtual environment from `requirements-dev.txt`, `pip check` clean, fresh `_test` database): ruff passed; CLI smoke tests passed; 916 unit tests passed; `init_db --test` and `verify_schema --test` passed; integration **357 passed, 65 skipped** (64 real-file tests with the "not present" reason, 1 opt-in Docker test); health check `CLEAN`. The workflow itself has not run on GitHub (no remote).
- **Pipeline on a scratch `_test` database with the real file:** first run `extract=OK` (9,994 valid), `load=OK`, `reconcile=PASSED` (14 checks with `--expect-baseline`, H14 `no_trusted_baseline`), `record=RECORDED`, scorecard exported, exit 0; the H14 fingerprint equals the production value `7a170f6fd48c1e63894275d360371238e20b0ea044c0e7a1a006fd55d4562ac0`. Second run: `extract=SKIPPED`, `load=NOTHING`, `reconcile=PASSED` (H14 `unchanged`), exit 0. No password in the log or run history.
- **Backup and restore on scratch `_test` databases:** backup (local tools) 1.9 MB, 321 TOC entries, checksum verified; restore verification 11/11 checks (row counts of 16 tables, H14 fingerprint and KPI scorecard equal); a second restore into the same target refused (exit 4); unsafe targets refused (exit 1); `drop` refused without the exact `--confirm`, then dropped. The Docker mode was exercised end to end with a stand-in `docker` command that runs the same client tools; a real `docker exec` was not possible in the cloud.
- **Not executed in the cloud:** the PowerShell scripts (no PowerShell available); PostgreSQL 17 (cloud uses 16.16); Windows Task Scheduler.
- The cloud test database still holds the earlier leftover staging rows (`superstore`, 20 batches) and one leftover `t5_` batch from 2026-12-30; the health check reports them as `REVIEW`; they were left untouched.

### Limitations and risks

- `--record` follows the Phase 8 rule: a passed run with a new state adds an `automatic` baseline. The first production `--record` therefore establishes the first trusted baseline; it should be run manually after review (operations.md §15) before `--record` is added to a scheduled run.
- The Phase 9 planner-estimate test remains sensitive to leftover staging data in the test database (P11-D4); the health check reports the staging volume.
- Backups in Docker mode depend on Docker Desktop and the container running; a backup taken while data changes compares against evidence read just before the dump (reported as a difference by the restore check).
- Restore verification needs the role to have `CREATEDB` and leaves the restored database in place until it is dropped explicitly.
- Scheduling with "run whether user is logged on or not" needs Docker Desktop to start without a user session; the documented default is "run only when user is logged on".
- CI installs PostgreSQL 17 client tools from the PostgreSQL apt repository at run time; an outage there fails the job.

### Local verification steps (Windows 11)

```powershell
python -m pip install -r requirements-dev.txt
python -m src.database.init_db --test ; python -m src.database.verify_schema --test
python -m src.database.check_test_database          # read-only; CLEAN or REVIEW
$env:SALES_DWH_TEST_DOCKER_CONTAINER = "sales-warehouse-db"   # optional: also run the restore test through the container
python -m pytest                                    # 1,338 collected; restore tests skip without local pg_dump/pg_restore 17
python -m pytest                                    # second run
python -m ruff check --select E,F,W,I,B,UP --line-length 120 .
git diff --check
python -m src.pipeline.run_pipeline --help
python -m src.pipeline.run_pipeline --dry-run
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_pipeline.ps1 --dry-run ; echo $LASTEXITCODE
python -m src.pipeline.run_pipeline --expect-baseline    # main database: expect extract SKIPPED, load NOTHING, 14 checks, exit 0
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\backup_database.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify_restore.ps1 verify --backup backups\<new file>.dump
python -m src.database.verify_restore drop --target sales_warehouse_restore_test --confirm sales_warehouse_restore_test
```

### Local Windows verification (reported by the project owner)

Windows 11, Python 3.13.5, PostgreSQL 17 in Docker (`sales-warehouse-db`), project `.venv`.

| # | Check | Result |
|---|---|---|
| 1 | Focused Phase 11 critical tests | ✅ **137 passed** |
| 2 | Full unit test suite | ✅ **916 passed** |
| 3 | Integration test suite | ✅ **415 passed, 7 skipped** |
| 4 | Real Docker restore test (`test_real_docker_container`) | ✅ **1 passed** separately, using `SALES_DWH_TEST_DOCKER_CONTAINER=sales-warehouse-db` |
| 5 | Test database initialization (`init_db --test`) | ✅ PASSED after approved reset of `sales_warehouse_test` |
| 6 | Schema verification (`verify_schema --test`) | ✅ PASSED |
| 7 | Test database health check (`check_test_database`) | ✅ CLEAN; zero test batches, running batches, staging rows or warehouse facts |
| 8 | Full test suite after test database reset | ✅ Project owner reported all tests passed; exact final summary was not recorded |
| 9 | Ruff | ✅ All checks passed |
| 10 | Pipeline `--dry-run` | ✅ PASSED; no database connection or writes |
| 11 | PowerShell scripts syntax checks | ✅ All three scripts passed syntax parsing; end-to-end wrapper execution not yet verified |
| 12 | CI workflow file | ✅ Manually copied to `.github/workflows/ci.yml`; GitHub Actions has not yet run |

**Integration skips:** five tests required `pg_dump`/`pg_restore` on PATH, one POSIX Docker stand-in was skipped on Windows, and one real Docker test was initially skipped until its environment variable was configured. The real Docker restore test subsequently passed separately.

The reset was limited to `sales_warehouse_test` and was explicitly approved by the project owner. The production database was not reset or modified as part of this verification.

Phase 11 is locally verified but remains uncommitted and unpushed.

---

## Phase 10 – Reporting & Analytical SQL ✅ implemented, cloud verified and locally verified — commit `9d8eb1b`

**Objective:** a read-only analytical SQL layer over the existing star schema that answers BR-01 … BR-15 with the warehouse's own measures. Implemented in one round from the approved Phase 10 audit and design, on top of commit `6d5d279` (branch `master`). No table, view, index, materialized view, dependency or server setting was added; no Phase 1–9 file was changed except documentation; H01–H14 and the H14 fingerprint are untouched; no production data was changed; nothing was committed or pushed in that round (the project owner committed it later as `9d8eb1b`).

### Deliverables

| Item | Files |
|---|---|
| 23 SELECT-only reports with machine-checked headers (report, title, requirements, grain, parameters, filter) | `sql/analytics/kpi/01_kpi_scorecard.sql`; `sql/analytics/sales/01_monthly_trend.sql`, `02_yearly_trend.sql`, `03_period_ranking.sql`; `sql/analytics/profitability/01_profit_summary.sql`, `02_discount_impact.sql`, `03_loss_making_products.sql`, `04_profit_contributors.sql`; `sql/analytics/customers/01_customer_summary.sql`, `02_customer_ranking.sql`, `03_segment_performance.sql`, `04_purchase_frequency.sql`, `05_rfm_segmentation.sql`, `06_cohort_retention.sql`; `sql/analytics/products/01_product_ranking.sql`, `02_category_performance.sql`, `03_discount_vs_profit.sql`; `sql/analytics/regional/01_region_performance.sql`, `02_state_city_performance.sql`, `03_region_category.sql`; `sql/analytics/shipping/01_ship_mode_performance.sql`, `02_shipping_duration.sql`, `03_shipping_trend.sql` |
| Runner: registry, parameter validation (`date_from`, `date_to`, `top_n`), bound parameters, `REPEATABLE READ READ ONLY` transaction, CSV export (standard library), CLI | `src/analytics/__init__.py`, `src/analytics/reports.py`, `src/analytics/run_report.py` |
| Tests: 140 unit, 48 real-file integration, 10 synthetic integration | `tests/unit/test_analytics_reports.py`, `tests/integration/test_reports_real_file.py`, `tests/integration/test_reports_synthetic.py`, `tests/integration/analytics_oracle.py` (independent pandas/Decimal reference) |
| Documentation | new [docs/analytics.md](docs/analytics.md) (report catalogue, KPI catalogue, RFM and cohort rules, tests, cloud benchmarks, limitations); `docs/business_requirements.md` §2.1 (BR → report traceability, tested against the registry); `docs/architecture.md` (Layer 5, §8); `README.md`; this file |

### Correctness rules implemented

- **Measures:**
  - revenue = `SUM(sales_amount)` (net of discount), gross = `SUM(gross_sales_amount)`;
  - weighted discount = `SUM(discount_amount) / SUM(gross_sales_amount)`, margin = `SUM(profit_amount) / SUM(sales_amount)`;
  - AOV = revenue / distinct orders;
  - cost is derived; never averages of line ratios.
- **Grain and identity:**
  - no order double counting across categories (category order counts add up to 7,050 against 5,009 orders, and this is tested);
  - product = `product_key`; city = (state, city);
  - shipping duration at order grain, in calendar days, with no SLA claim.
- **Rankings and scoring:**
  - `RANK` / `DENSE_RANK` on business metrics keep genuine ties; surrogate keys only order tied rows;
  - RFM: `PERCENT_RANK` with documented directions (fewer days, more orders and more revenue score higher), equal values give equal scores 1–5, reference date 2017-12-31 on the baseline file;
  - cohort retention uses the original cohort size as the denominator.

### Cloud verification (development environment, PostgreSQL 16.16, Python 3.13.18)

- **Full suite:** 1,176 tests: the 932 earlier tests (none removed), 198 new analytics tests, and 46 new parametrized cases of two existing SQL safety rules that now also scan the 23 report files.
  - **Intermittent failure found and isolated.** With the first module names, 3 of 11 full runs had 1 failure (1,175 passed), always the same Phase 9 test: `test_extraction_refreshes_statistics_inside_its_transaction_before_the_checks`. Its planner-estimate assertion saw 4 rows instead of at least 60.
  - Over the same period the untouched Phase 9 code (`6d5d279`) passed 3 of 3 runs on the same database.
  - Cause: the Phase 10 integration modules ran before that test (alphabetical order) and changed the staging data it samples. Staging rows stay until the end of the pytest session, so the real file's extra 10,000 rows, or autovacuum on the tables they touched, changes what the in-transaction `ANALYZE (SKIP_LOCKED)` sees. Results are never affected; only that estimate is.
  - Fix, without changing any Phase 1–9 file:
    - the modules are named `test_reports_*`, so they run after every Phase 9 test;
    - the real-file module removes its own staging and audit rows at module end (`cleanup_batches`) and vacuums the touched tables (test database only).
  - Afterwards: 1,176 passed in 3 of 3 consecutive full runs on the final code.
  - Two points to note:
    - that Phase 9 test stays sensitive to how much data the test database holds; hardening it would be a separate change;
    - the cloud test database also holds 30,207 leftover staging rows from earlier phases (2026-12-25 to 12-29), which were left untouched.
- **Static checks:** ruff passed (`E,F,W,I,B,UP`, line length 120); `git diff --check` clean.
- **Real file:** the scorecard reproduces the baseline exactly (9,994 lines; 5,009 orders; revenue 2,297,200.8603; profit 286,397.0217; 37,873 units; AOV 458.61; gross 2,863,935.0400; discount 566,734.1797; cost 2,010,803.8386).
- **Oracle:** every report matches the independent pandas/Decimal oracle.
- **Mutation checks:** 22 of 22 mutants caught (19 SQL, 3 runner); one mutant first written as an equivalent change was replaced by a real one, and two survivors led to two added synthetic cases (tied customers, a zero-activity cohort year).
- **Benchmarks (cloud only):** all 23 reports in sequence 0.62 s; per report 17–61 ms end to end including the connection; JIT never triggered; Python peak traced memory at most 914 KiB. No index or materialized view is justified. Full table: [docs/analytics.md](docs/analytics.md) §7.

### Limitations

See [docs/analytics.md](docs/analytics.md) §8:
- **Data:** fictional data and derived cost; Type 1 dimensions restate history.
- **Customer analysis:** RFM and cohorts are relative to the analysed period; RFM segment rules are illustrative.
- **Shipping:** calendar days, no SLA.
- **Filtering:** period reports return whole periods.
- **Tests:** the real-file tests need an empty test warehouse.

### Local verification steps (Windows 11)

```powershell
python -m pytest                                                         # 1,176 expected
python -m ruff check --select E,F,W,I,B,UP --line-length 120 .
git diff --check
python -m src.analytics.run_report --list
python -m src.analytics.run_report kpi/01_kpi_scorecard                 # main database, read-only: the baseline figures
python -m src.analytics.run_report sales/01_monthly_trend --csv reports\monthly_trend.csv
```

### Local Windows verification (reported by the project owner)

- Full test suite: **1,176 passed** (Windows 11, PostgreSQL 17).
- Committed by the project owner as `9d8eb1b` ("feat: add analytical reporting and SQL reports") on `master`.

---

## Phase 9 – Performance Optimization ✅ implemented, cloud verified and locally verified (2026-12-30) — commit `6d5d279`; production H14 baseline acceptance pending

**Objective:** remove the bottlenecks found by the Phase 9 audit (Step 1, read-only) without changing any result, quality rule, fingerprint or concurrency guarantee. All approved optimization steps (1, 2, 3 and 4A–4D) were implemented and completed in one round on top of the Phase 8 working tree (branch `master`, base commit `752b538`). No production data was changed, no server setting was changed, no index or dependency was added, and nothing has been committed or pushed.

### Optimizations

| Step | Change | Files |
|---|---|---|
| 1 | `ANALYZE (SKIP_LOCKED)` of the staging key columns inside the extraction transaction, after the clean load and before I01/B04/I03 and every other check | `src/etl/validation.py`, `src/etl/extract_stage.py` |
| 2 | `ANALYZE (SKIP_LOCKED)` of `fact_sales` and the four written dimensions inside the load transaction, after the fact UPSERT and before L04–L10 (chosen over post-commit: the post-load checks benefit and the statistics commit atomically with the load) | `src/etl/warehouse_loader.py`, `src/etl/load_warehouse.py` |
| 3 | `STRICT` removed from the three parse functions so they are inlined; `verify_schema` checks volatility and strictness; `init_db` upgrades existing databases | `sql/ddl/staging/02_v_stg_sales_raw_fields.sql`, `src/database/schema_spec.py`, `src/database/verify_schema.py` |
| 4A | `SET LOCAL jit = off` inside the read-only reconciliation transaction only | `src/etl/reconcile_warehouse.py` |
| 4B–4D | Exact rewrites: H13 distinct key sets, H12 hashed winner lookups, H10 one keyed `FULL JOIN` with row-wise `IS NOT DISTINCT FROM` (no digest) | `sql/reconcile/h13_dimension_provenance.sql`, `h12_dimension_attributes.sql`, `h10_staging_evidence.sql` |
| Tests | 6 unit and 13 integration tests; the static H10/H13 SQL-shape tests now pin the new forms (no behaviour test changed) | `tests/unit/test_performance_rules.py`, `tests/integration/test_performance_optimizations.py`, `tests/unit/test_quality_rules.py`, `tests/unit/test_reconcile_rules.py` |
| Docs | Optimizations, rationale, benchmarks, concurrency and limitations | [docs/etl_strategy.md](docs/etl_strategy.md) §14, `docs/architecture.md` §7, `docs/data_model.md` §8.3, `README.md`, this file |

### Cloud verification (development environment, PostgreSQL 16.16, Python 3.13.18)

- Full pytest suite **932 passed** twice (170 s and 169 s); ruff passed (`E,F,W,I,B,UP`, line length 120); `git diff --check` clean; all 913 Phase 8 tests still present (collect-only comparison) plus 19 new ones.
- `init_db` + `verify_schema` PASSED on a brand-new database (twice) and on an existing older database, where `verify_schema` first reported the three `STRICT` functions and passed after `init_db`.
- Correctness: two cloud scratch scenarios with the Phase 8 and the Phase 9 code (full, incremental, forced replay, reprocess, rejected rows, a failed batch, `--record`, an H14 detection and its acceptance) gave identical step logs, identical quality-run results and H14 fingerprints (only the baseline timestamp differs), and identical content digests of every staging, audit, dimension and fact table by business key. One difference: on a new database, new dimension members receive their surrogate keys in a different order (now business-key order), because the dimension UPSERT has no `ORDER BY` and its plan changed with fresh statistics; no check, fingerprint or business value depends on surrogate keys, and existing keys are never renumbered (see §14.3). H10, H12 and H13 returned identical results to the Phase 8 SQL in all 188 reconciliations of the test suite (15, 13 and 5 failing scenarios included). The parse functions match their `STRICT` versions on every distinct field value of the source file plus 42 edge cases.
- Mutation checks: 12 of 13 mutants were caught (removed refreshes, blocking `ANALYZE`, `STRICT` re-added, JIT left on, H10 one direction or a column ignored, H12 winner and missing-member lookups, H13 staging scope and product key). The surviving mutant (H10 `=` instead of `IS NOT DISTINCT FROM`) is equivalent because every compared clean column is `NOT NULL`; the null-safe form is kept to match `EXCEPT` exactly.
- Benchmarks (**cloud PostgreSQL 16.16 only**, not local PostgreSQL 17; same harness, Phase 8 code → Phase 9 code): repeated full-file extraction 71.9 s → 2.7 s; first extraction 4.2 s → 2.5 s; full reconciliation 17.6 s → 0.8 s right after a first load, 10.3 s → 4.9 s at 12 batches; small incremental load 0.15 s → 0.18 s (refresh cost). Full table: [docs/etl_strategy.md](docs/etl_strategy.md) §14.2. Database size and Python memory unchanged.

### Limitations

See [docs/etl_strategy.md](docs/etl_strategy.md) §14.3: a refresh skips a table that another session has locked (correct results, possibly slower plans for that batch); a rolled-back batch can leave inflated row estimates until the next `ANALYZE`; plans can vary slightly because statistics are sampled; new surrogate keys may be numbered in another order than before; the existing Phase 5 dimension-row wait between concurrent loads of different sources is unchanged; H10, H12 and H14 still grow with the history; an existing database reports the three functions in `verify_schema` until `init_db` is run.

### Local verification steps (Windows 11)

```powershell
python -m src.database.init_db --test ; python -m src.database.verify_schema --test
pytest                                                    # 932 expected
python -m ruff check --select E,F,W,I,B,UP --line-length 120 .
git diff --check
python -m src.database.init_db ; python -m src.database.verify_schema   # main database: replaces the 3 parse functions only
python -m src.etl.reconcile_warehouse --expect-baseline   # read-only; 14 checks
```

### Local Windows verification (reported by the project owner)

Reported by the project owner on 2026-12-30 (Windows 11, PostgreSQL 17). No performance benchmark was run locally; the benchmark figures above are cloud PostgreSQL 16.16 results only.

| # | Command | Result |
|---|---|---|
| 1 | `python -m src.database.init_db --test` | ✅ PASSED |
| 2 | `python -m src.database.verify_schema --test` | ✅ PASSED |
| 3 | `python -m pytest` (first run) | ✅ **932 passed** |
| 4 | `python -m ruff check --select E,F,W,I,B,UP --line-length 120 .` | ✅ All checks passed |
| 5 | `git diff --check` | ✅ No whitespace errors (only the normal Windows LF/CRLF warnings) |
| 6 | `python -m pytest` (second run) | ✅ **932 passed** |
| 7 | `python -m src.database.init_db` (main database) | ✅ PASSED |
| 8 | `python -m src.database.verify_schema` (main database) | ✅ PASSED |
| 9 | `python -m src.etl.reconcile_warehouse --expect-baseline` (main database) | ✅ **14 checks PASSED** (H01–H14) |

- Main warehouse after the run: `dim_date` 1,826, `dim_customer` 794, `dim_product` 1,895, `dim_location` 633, `dim_ship_mode` 5, `fact_sales` 9,994.
- Reconciliation details: H10 staging differences 0; H12 dimension mismatches 0; H13 unsupported members 0; H14 unexpected changes 0.
- H14 outcome **`no_trusted_baseline`**; observed fingerprint `7a170f6fd48c1e63894275d360371238e20b0ea044c0e7a1a006fd55d4562ac0`.
- **Pending:** no trusted H14 baseline has been accepted on the production database. Accepting one (`--record`, then `accept_quality_baseline`) is a separate, explicit step that has not been done.

---

## Phase 8 – Data Quality & Validation ✅ implemented, cloud verified and locally verified (2026-12-30) — commit `6d5d279`

**Objective:** close the data-quality gaps of the Phase 1–7 checks (audit G1–G8) with new reconciliation checks, a recorded quality history and an explicit, audited way to trust detected changes, without changing the loader or any Phase 1–7 behaviour. Implemented one approved step at a time (Steps 1–6, each reviewed and locally verified by the project owner), then Steps 7–12 together. No production data was changed, no baseline was accepted on any production database, and nothing has been committed or pushed.

### Approved decisions applied

| # | Decision |
|---|---|
| D1 | `--record`: exit **6** when reconciliation passed but recording failed; a failed reconciliation keeps exit 3 |
| D2 | Only completed runs (exit 0 or 3) are recorded, failed runs included |
| D3 | Trusted baseline per source; no automatic acceptance of a failed H14 |
| D4 | H12 window-based candidates for concurrent sources, fixed 2-second margin (not a guaranteed bound) |
| D5 | `batch_id` excluded from the H14 fingerprint |
| D6 | Phase 8 DDL is required (missing table: exit 4, "run init_db") |
| D7 | Separate DDL group `sql/ddl/quality` and `verify_quality` |
| D8 | No loader fingerprinting, triggers or CDC |
| 2026-12-29 | H13 support from successful loads of **any** source; customer, product and location only; Unknown member skipped; H14 check only in Steps 5–6 |
| 2026-12-30 | Dedicated L06 failure test included (P8-09); automatic-baseline state = fingerprint version + fingerprint + `SUCCESS` load count; history view grain = run × check; all relevant docs updated |

### Deliverables

| Step | Item | Files |
|---|---|---|
| 1 | Quality tables and verification | `sql/ddl/quality/01_quality_run.sql`, `02_quality_baseline.sql`; `init_db`, `schema_spec`, `verify_schema` (`verify_quality`) |
| 2–6 | Reconciliation checks H10–H14 (blocking) | `sql/reconcile/h10_staging_evidence.sql` … `h14_unexpected_changes.sql`; registered in `reconcile_warehouse` |
| 7 | `reconcile_warehouse --record` | `src/etl/quality_runs.py`, `src/etl/reconcile_warehouse.py` |
| 8 | `accept_quality_baseline` | `src/etl/accept_quality_baseline.py` |
| 9 | `audit.v_quality_check_history` | `sql/ddl/quality/03_v_quality_check_history.sql` |
| 10 | Quality check catalogue H01–H14 | [docs/etl_strategy.md](docs/etl_strategy.md) §9.4 (checked against the registry by a unit test) |
| P8-09 | Dedicated L06 failure test | `tests/integration/test_load_warehouse.py::test_l06_value_mismatch_alone_blocks_and_rolls_back` |
| 11 | Workflow, locking, insert-only and regression tests | `tests/integration/test_quality_recording.py`, `test_quality_validation.py`, `test_quality_runs.py`, `test_quality_baseline.py`; `tests/unit/test_quality_rules.py`, `test_reconcile_rules.py` |
| 12 | Documentation | `docs/etl_strategy.md` §9.3–9.9, `docs/data_model.md` §8.9–8.10, `docs/architecture.md`, `README.md`, this file |

### Cloud verification (development environment, PostgreSQL 16.16, Python 3.13.18)

- Full pytest suite **913 passed** twice (218 s and 171 s); ruff passed; `git diff --check` clean.
- `init_db --test` + `verify_schema --test`: "Quality objects PASSED: 2 quality tables, 18 constraints, 1 foreign keys, 2 indexes, 1 view(s)"; the same on a brand-new database and on an upgraded database holding the real-file history.
- Real-file history (full load, forced replay, reprocess): all 14 checks PASS with `--expect-baseline`; `--record` added run 1 with an automatic baseline (0.03 s), run 2 recorded `unchanged` without a new baseline; reconciliation about 4 s; the view answers in milliseconds.
- Mutation checks: every weakened rule was caught (H13/H14: 14; Steps 7–9 and P8-09: 13).
- A transient slow plan of the Phase 4 check I01 (about 28 s) was seen in some cloud runs; it is outside Phase 8 and unchanged.

### Limitations

See [docs/etl_strategy.md](docs/etl_strategy.md) §9.8: the three approved H14 limitations (a change followed by a load before a recorded detection; a change reverted between runs; forged audit rows), count-based "loads since", acceptance of the latest run only, the approximate H12 window for concurrent sources, ship modes not checked by H13, and insert-only enforced by code, constraints and tests rather than triggers.

### Local verification steps (Windows 11)

```powershell
python -m src.database.init_db --test ; python -m src.database.verify_schema --test
pytest                                                    # 913 expected
python -m src.etl.reconcile_warehouse --test --record     # writes test-database audit rows only
python -m src.database.init_db ; python -m src.database.verify_schema   # main database: adds the view
python -m src.etl.reconcile_warehouse --expect-baseline   # read-only; 14 checks
```

`--record` on the main database starts the production quality history; acceptance there is a deliberate decision after reviewing a failed H14 run.

### Local Windows verification (reported by the project owner)

- Step 1: `init_db --test` and `verify_schema --test` PASSED; 55 focused and 773 full-suite tests passed; ruff passed; `git diff --check` clean.
- Step 2 (H10): 73 focused and 797 full-suite tests passed; test reconciliation 9 checks, production 10 checks passed; production H10: 9,994 clean rows, zero differences.
- Step 3 (H11): 95 focused and 821 full-suite tests passed; test reconciliation 10 checks, production 11 checks passed.
- Step 4 (H12): 841 full-suite tests passed; test reconciliation 11 checks, production 12 checks passed.
- Steps 5–6 (H13, H14): 879 full-suite tests passed; production schema verified; production reconciliation 14 checks passed; ruff passed.
- Steps 7–12: full suite **913 passed**; production reconciliation 14 checks passed.

---

## Phase 7 – Incremental Data Loading ✅ implemented, cloud verified and locally verified (2026-12-28) — commit `752b538`

**Objective:** a reliable incremental ETL pipeline: watermark, last successful load timestamp, detection of new and updated records, UPSERT strategy, duplicate prevention, incremental load audit. The gap analysis (2026-12-28, approved) found the watermark, new and changed record detection, the UPSERT strategy and duplicate prevention already complete in Phases 4–5. Two items were partial: the last successful load timestamp (the stored completion time was the start of the load transaction) and the incremental load audit (spread over four tables). Phase 7 adds only the approved scope P7-01 … P7-05. The Phase 4–6 behaviour is unchanged, no production data was touched, and nothing has been committed or pushed.

### Approved scope applied

| # | Item | Implementation |
|---|---|---|
| P7-01 | Audit timestamps | `clock_timestamp()` instead of `now()` for `load_log.finished_at` and `updated_at` (`finish_load`), `load_check_results.checked_at` (`insert_check_results`, explicit value; the table default is unchanged) and `watermark.updated_at` (`sql/load/09_advance_watermark.sql`). Fact and dimension `updated_at` keep `now()` (lineage check L07). No table changed, no historical row rewritten, `batch_log` untouched |
| P7-02 | Audit view | `sql/ddl/load/05_v_incremental_load_audit.sql`: `audit.v_incremental_load_audit`, one row per batch and load attempt, derived read-only from existing tables ([data_model.md](docs/data_model.md) §8.8). Registered in `init_db` (`LOAD_DDL_SCRIPTS`), `schema_spec` (`LOAD_VIEWS`) and `verify_schema` (`verify_load` checks it; `verify_etl` skips it) |
| P7-03 | Tests T1–T6 | Identical file `SKIPPED`, then nothing to load; R12 in a later batch; business-key change; invalid later version; attribute-only change; timestamp order |
| P7-04 | Test T7 | Real file split in the test's temporary folder into 2014–2016 plus 12 monthly 2017 batches, loaded in order, baseline H09 checked; then a correction batch |
| P7-05 | Documentation | Watermark, change detection, checksum, UPSERT and duplicate policies, attribute-only changes, deletion limitation, view, timestamps ([etl_strategy.md](docs/etl_strategy.md) §7.3); Phase 6 recorded as complete (`3d73ed6`) |
| O1–O3 | Not implemented (as approved) | No `batch_log` timestamp fix, no dedicated watermark column, no deletion detection |

### Deliverables

| File | Status | Purpose |
|---|---|---|
| `sql/ddl/load/05_v_incremental_load_audit.sql` | new | Incremental-load audit view |
| `tests/unit/test_incremental_audit_rules.py` | new | 17 unit tests: timestamp SQL, unchanged fact/dimension `now()`, view script and spec |
| `tests/integration/test_incremental_loading.py` | new | 11 integration tests: T1–T7, view grain and watermark history, read-only view, `verify_load` drift, and (after the read-only watermark audit) the view's watermark against the real `audit.watermark` after every attempt |
| `src/etl/load_log.py` | modified | P7-01 (`finish_load`, `insert_check_results`) |
| `sql/load/09_advance_watermark.sql` | modified | P7-01 (`updated_at`) |
| `src/database/init_db.py`, `schema_spec.py`, `verify_schema.py` | modified | View registration and check; `Load objects PASSED … 1 view(s)` |
| `tests/unit/test_warehouse_ddl.py` | modified | Script `load/05` in the expected list |
| `docs/etl_strategy.md`, `data_model.md`, `architecture.md`, `environment_setup.md`, `README.md`, this file | modified | Phase 7 documentation and status |

### Cloud verification (development environment, PostgreSQL 16.16, Python 3.13.18)

| Check | Result |
|---|---|
| `pytest` full suite on `sales_warehouse_test` | ✅ **714 passed, 0 failed, 0 skipped**, run 1 (153.2 s) and run 2 (99.9 s), after the watermark regression test was added: 684 existing + 28 new tests + 2 new parameter cases (the new SQL file in the two "no destructive SQL" tests). Before that test: 713 passed, twice (196.2 s and 64.1 s) |
| `pytest -m "not integration"` | ✅ 517 passed, 197 deselected |
| `pytest` without a test database | ✅ 518 passed, 196 skipped |
| New tests against the pre-Phase-7 code (P7-01 reverted in a scratch copy) | ✅ 7 fail as expected (T6, T7, the view test, 4 unit rules); T1–T5 pass, because they test existing behaviour |
| DDL: `init_db --test` ×2 on `sales_warehouse_test`, ×2 on a brand-new database, once on the scratch database holding real loads | ✅ no errors; `verify_schema` PASSED each time (`Load objects PASSED: 3 load tables, 15 constraints, 5 foreign keys, 2 indexes, 1 view(s)`) |
| View on the scratch database with pre-Phase-7 loads (full file, reprocess, forced replay) | ✅ 3 rows; `load_finished_at` NULL for all three (stored values earlier than `started_at`); watermark chain none → 1 → 1 (reprocess, not advanced) → 2; last order date 2017-12-30; `reconcile_warehouse --expect-baseline` still exit 0 |
| View read-only | ✅ `information_schema.views`: not updatable, not insertable; `UPDATE` rejected |
| Test database after each run | ✅ clean: 0 facts, 0 loads, 0 watermarks, only the Unknown members (and the two batches that were already there) |
| Lint (ruff E/F/W/I/B/UP, line length 120) and `git diff --no-index --check` against `3d73ed6` | ✅ clean |
| Diff against `3d73ed6` | ✅ only the files listed above |

**T7 (real file, incremental):** 14 batches (6,682 rows for 2014–2016, then 107–462 per month of 2017), each `SUCCESS`, loaded in strict order, only inserts, L08 `PASS` for every batch, timestamps in order for every load. After batch 14: `reconcile_warehouse --expect-baseline` H01–H09 `PASS` with every baseline figure matching (9,994 facts, 5,009 orders, sales 2,297,200.8603); the view shows the watermark chain batch by batch, ending at 2017-12-30. Correction batch (Row ID 1 Sales 261.96 → 300.00, Row ID 2 resent unchanged): 1 updated, 1 unchanged, L08 warning for Row ID 1 (a late update, still applied); the full history reconciles (H01–H08 `PASS`, sales 2,297,238.9003), and H09 fails only on sales, gross sales, cost and average order value, exactly by the 38.04 correction.

### Limitations

- Deletions are not detected: a Row ID missing from a later batch keeps its fact (a batch is not a full snapshot).
- Audit rows written before Phase 7 keep their stored timestamps; the view shows `load_finished_at` NULL for those successful loads (main database: load 1 of 2026-12-27).
- `batch_log.finished_at` of a successful extraction still records its transaction start (optional item O1, not approved); the view does not show it.
- `--expect-baseline` is meaningful only while the warehouse holds exactly the raw file without corrections (T7 shows the expected difference after a correction).
- No production batch-splitting tool; T7 splits the file only inside the test.

### Local verification steps (Windows 11)

1. `python -m src.database.init_db --test` then `python -m src.database.verify_schema --test` (the load line ends with `1 view(s)`).
2. `python -m pytest -v` (expect **714 passed** on `sales_warehouse_test`).
3. `python -m src.database.init_db` (adds only the view; no table or row changes), `python -m src.database.verify_schema`, then `python -m src.etl.reconcile_warehouse --expect-baseline` (expect exit 0, H01–H09 `PASS`; it changes nothing).
4. Optional, read-only: `SELECT * FROM audit.v_incremental_load_audit ORDER BY batch_id, load_id;` (expect batch 1, load 1 `SUCCESS`, `load_finished_at` empty, `watermark_advanced` true, new watermark batch 1, 2017-12-30, current watermark load; plus one row for each other batch, if any, such as a `SKIPPED` re-run of the same file).

### Local Windows verification (reported by the project owner; recorded 2026-12-28)

| # | Check | Result |
|---|---|---|
| 1 | `python -m src.database.init_db --test` | ✅ PASSED |
| 2 | `python -m src.database.verify_schema --test` | ✅ PASSED |
| 3 | Full `pytest` suite on `sales_warehouse_test` | ✅ **713 passed** |
| 4 | New regression test `test_view_watermark_matches_the_real_watermark_after_every_attempt`, run separately | ✅ **1 passed** |
| 5 | Ruff | ✅ PASSED |
| 6 | `git diff --check` | ✅ no whitespace errors (only the normal LF/CRLF warnings) |
| 7 | `python -m src.database.init_db` (main database) | ✅ PASSED |
| 8 | `python -m src.database.verify_schema` (main database) | ✅ PASSED |
| 9 | `python -m src.etl.reconcile_warehouse --expect-baseline` (main database) | ✅ H01–H09 all `PASS`; every original baseline figure matches |

Locally, Phase 7 was tested as 713 full-suite tests plus the separately executed regression test; the full 714-test suite was not run locally in one go. The 714/714 result (twice) is the cloud verification. Phase 7 is not committed or pushed.

---

## Phase 6 – Data Transformation & Warehouse Loading ✅ cloud verified and locally verified — commit `3d73ed6`

**Objective:** Close the Phase 6 roadmap (cleaning, NULL handling, duplicates, type conversions, business calculations, dimension and fact loading, SQL transformations). The gap analysis (2026-12-28, approved) found that cleaning, NULL handling, duplicates, conversions, dimension and fact loading and the SQL transformations were already complete (Phases 3–5). Phase 6 therefore adds only the approved scope P6-01 … P6-05; nothing in Phases 1–5 was rebuilt, and no production data was touched. Committed by the project owner as `3d73ed6`.

### Approved scope applied

| # | Item | Implementation |
|---|---|---|
| P6-01 | Measure mapping | Roadmap terms mapped onto the existing columns in [business_requirements.md](docs/business_requirements.md) §3.1 and [data_model.md](docs/data_model.md) §4.1; identities `gross_sales_amount − discount_amount = sales_amount` and `sales_amount − cost_amount = profit_amount` documented. No column renamed, no formula changed |
| P6-02 | Unit-price view | `sql/ddl/warehouse/09_v_fact_sales_measures.sql`: `warehouse.v_fact_sales_measures` with `unit_price_gross = gross_sales_amount / NULLIF(quantity, 0)` and `unit_price_net = sales_amount / NULLIF(quantity, 0)`. Nothing stored; `fact_sales` unchanged. Applied by `init_db` (warehouse script 09) and checked by `verify_schema` (`WAREHOUSE_VIEWS`) |
| P6-03 | Full-history reconciliation | `python -m src.etl.reconcile_warehouse [--test] [--expect-baseline]`; checks H01–H09 in `sql/reconcile/` ([etl_strategy.md](docs/etl_strategy.md) §9.3). Eligible Row IDs = distinct Row IDs of successfully loaded batches; each fact compared with the clean row of its recorded batch; later loaded versions must not differ. One `REPEATABLE READ READ ONLY` transaction, rolled back; no advisory locks; read-only evidence = no transaction id assigned. Exit codes 0/1/2/3/4 |
| P6-04 | Tests | `tests/unit/test_reconcile_rules.py`, `tests/integration/test_reconcile_warehouse.py`, plus the view in `test_warehouse_ddl.py` |
| P6-05 | Documentation | Stale statements C3–C6 corrected; Phase 5 local verification recorded from the project owner's confirmation and the log evidence only |
| P6-06 | Out of scope | Batch splitting, replay file and analytical queries not implemented |

### Deliverables

| File | Status | Purpose |
|---|---|---|
| `sql/ddl/warehouse/09_v_fact_sales_measures.sql` | new | Unit-price view |
| `sql/reconcile/h01`–`h09` (9 files) | new | Reconciliation checks (read-only, one row `(affected_count, details)` each) |
| `src/etl/reconcile_warehouse.py` | new | Check registry, baseline constants, read-only runner and CLI |
| `tests/unit/test_reconcile_rules.py`, `tests/integration/test_reconcile_warehouse.py` | new | Unit and integration tests |
| `src/database/schema_spec.py`, `src/database/verify_schema.py` | modified | `WAREHOUSE_VIEWS` spec; view check in `verify_warehouse`; view count in the PASSED line |
| `tests/unit/test_warehouse_ddl.py` | modified | Script 09 in the expected list; view columns and safe-division test |
| `sql/ddl/warehouse/06_fact_sales.sql` | modified (comments only) | C5: stale `batch_id` and "future UPSERT" comments; the column comment now equals the one `load/04` sets |
| `docs/business_requirements.md`, `data_model.md`, `etl_strategy.md`, `architecture.md`, `environment_setup.md`, `README.md`, this file | modified | P6-01 mapping, exact baseline column, §9.3, C3–C6 corrections, Phase 6 status |

### Cloud verification (development environment, PostgreSQL 16.16, Python 3.13.18)

| Check | Result |
|---|---|
| View DDL applied twice (`init_db --test` ×2, and twice via psql on the scratch database) | ✅ no errors; `verify_schema --test` PASSED (warehouse, ETL objects, Load objects) |
| `pytest` full suite on `sales_warehouse_test` | ✅ **684 passed, 0 failed, 0 skipped**, run 1 (234.9 s) and run 2 (238.8 s) |
| `pytest -m "not integration"` | ✅ 498 passed, 186 deselected |
| `pytest` without a test database | ✅ 499 passed, 185 skipped (one integration-folder test needs no database); run with `--basetemp` on local disk (see *Issues*) |
| Test database after each run | ✅ clean: 0 facts, 0 loads, 0 watermarks, only the Unknown members |
| Lint (ruff E/F/W/I/B/UP, line length 120) and `git diff --no-index --check` | ✅ clean |
| Phase 1–5 regression | ✅ all earlier tests pass; no Phase 4/5 production file changed (diff against `a6daf45`) |

**Real Sample Superstore reconciliation (cloud scratch database `p5_smoke_test`: full-file load, forced replay batch, reprocess):** `reconcile_warehouse --expect-baseline` exit 0; H01–H09 all `PASS`; 2 loaded batches, 9,994 eligible Row IDs, 9,994 facts; every baseline metric matches exactly (sales 2,297,200.8603, profit 286,397.0217, quantity 37,873, orders 5,009, gross 2,863,935.04, discount 566,734.1797, cost 2,010,803.8386, AOV 458.61); no transaction id assigned. View: 9,994 rows; row 1 unit prices 130.98; `unit_price_gross × quantity = gross_sales_amount` on every row.

### Issues found and resolved

| Issue | Resolution |
|---|---|
| Two test expectations of my own were wrong while writing the suite (a 2030 order date tripped the ship-after-order check before the FK under test; PostgreSQL divides `numeric` to 16 decimals) | Tests corrected; the code was right |
| Cloud only: a third pytest run in a row reported 79 *setup* errors (`File exists: .pytest_tmp`) because the cloud output folder is a network mount that could not delete two leftover temp folders | Environment, not code: the same run with `--basetemp` on local disk passed with 0 errors. Does not apply to the Windows machine; no project file changed |

### Limitations

- `--expect-baseline` is meaningful only while the warehouse holds exactly the full raw file; after future incremental batches the baseline will legitimately differ.
- Reconciliation scope is one source (Superstore); facts with `batch_id` NULL count as in scope for every source.
- Dangling dimension or date keys cannot be created (the foreign keys reject them), so H06 is tested for Unknown (−1) references and the FK behaviour only.

### Local Windows verification (reported by the project owner; recorded 2026-12-28)

| Item | Evidence | Result |
|---|---|---|
| Commit | `.git/refs/heads/master` = `3d73ed6` | ✅ |
| Full test suite on `sales_warehouse_test` | Project owner's confirmation (no count provided, so none is recorded) | ✅ passed |
| `verify_schema` on the main database | Project owner's confirmation | ✅ passed |
| `reconcile_warehouse --expect-baseline` on the main database | Project owner's confirmation and `logs\reconcile_warehouse.log` (2026-12-28 09:47–09:48: `sales_admin@localhost:5433/sales_warehouse`, 1 loaded batch, 9,994 eligible Row IDs and facts, H01–H09 `PASS`, every baseline metric matching, read-only, no transaction id assigned) | ✅ passed |
| Working tree after the commit | Project owner's confirmation | ✅ clean |

---

## Phase 5 – Warehouse Loading ✅ cloud verified and locally verified — commit `a6daf45`

**Objective:** Load successful extraction batches from clean staging into the star schema: Type 1 dimensions, fact UPSERT with lineage, watermark, load checks, safe concurrency with extraction, and reprocessing of the latest batch. Implemented exactly as the approved final technical design (P5-01 … P5-16, checks L01–L10). Committed as `a6daf45`. The first production load was run by the project owner on 2026-12-27 after a backup (see *Local Windows verification* below).

### Approved decisions applied

| # | Decision | Implementation |
|---|---|---|
| P5-01 | Separate command | `python -m src.etl.load_warehouse` (`--batch-id`, `--reprocess`, `--list`, `--test`, `--env-file`, `--log-file`) |
| P5-02 | Own load audit table | `audit.load_log` (one row per attempt); the reserved count columns of `audit.batch_log` stay NULL |
| P5-03 | Check results table | `audit.load_check_results`, codes `L01`–`L10` |
| P5-04 | Incremental unit and late-arriving rule | One extraction batch, all clean rows. Late iff `order_date < last_order_date − ETL_LOOKBACK_DAYS` (strict), `last_order_date` read from the locked watermark row before the batch; no watermark = none late. L08 counts only inserted/updated late rows (warning). `last_order_date = GREATEST(old, batch max)`. `ETL_LOOKBACK_DAYS` integer 0–3650, default 7, otherwise exit 1 |
| P5-05 | Lineage | FK `fk_fact_sales_batch` (`fact_sales.batch_id` → `audit.batch_log`, nullable, default action; added `NOT VALID`, then validated). `batch_id` = the batch that last **changed** the fact |
| P5-06 | Type 1 dimensions | In-batch winner `DISTINCT ON (key) ORDER BY key, order_date DESC, source_record_no DESC`; attributes rewritten only when different; Unknown members never updated (`WHERE key <> -1`); collisions block (L03) |
| P5-07 | Strict order | Only the lowest `RUNNING`-or-loadable batch above the watermark may load, and only if `SUCCESS`; `--batch-id N` never skips; `--reprocess` only for the latest loaded batch, later batches do not block it; no skip mechanism |
| P5-08 | Dates outside `dim_date` | Block the load (L02) |
| P5-09 | Missing dimension keys | `COALESCE(key, -1)`; L04 blocks any −1 key |
| P5-10 | Checks | L01–L10 (L01–L07 blocking, L08–L09 warning, L10 info) |
| P5-11 | Loader lock and safe finalisation | Try-only advisory lock `sales_warehouse:load_warehouse:<source>`; load rows finalised only while `RUNNING`; partial unique index `uq_load_log_batch_success` |
| P5-12 | Test-only cleanup | `tests/integration/cleanup.py` extended to load rows, facts, test-source watermarks and unreferenced dimension rows created during a test; same three guards |
| P5-13 | Transactions | One work transaction per batch; the loader stops at the first failure |
| P5-14 | Initial load | The existing full-file batch; batch splitting deferred |
| P5-15 | Phase 4 untouched | No Phase 4 production file changed; helpers copied into `load_warehouse.py` |
| P5-16 | Admission and concurrency (revised) | Work connection: explicit `READ COMMITTED`, `SET LOCAL lock_timeout '30s'`; **S1** shared transaction-level try-lock on the extraction key (false → exit 5, nothing written); **S2** watermark row `FOR UPDATE`; **S3** one admission statement. Control connection: autocommit, session `lock_timeout` 30 s; loader lock → watermark row if missing → abandoned loads `FAILED` → `RUNNING` load row only after admission. Order of work, conditional watermark advance and `SUCCESS`, rollback + `FAILED` through the control connection, exit-code mapping (55P03/40P01/40001 → 5, statement timeout → 4) as approved |

### Deliverables

| File | Status | Purpose |
|---|---|---|
| `sql/ddl/load/01_load_log.sql`, `02_load_check_results.sql`, `03_watermark.sql`, `04_fact_sales_batch_fk.sql` | new | Load tables, indexes, comments; FK on `fact_sales.batch_id` (idempotent) |
| `sql/load/00`–`10` (11 files) | new | S1, S2, S3; four dimension upserts; fact classification; fact upsert; watermark advance; describe batch |
| `sql/load_quality/l01`–`l10` (10 files) | new | Load checks (read-only, one row `(affected_count, details)` each) |
| `src/etl/load_spec.py`, `load_log.py`, `warehouse_loader.py`, `load_checks.py`, `load_warehouse.py` | new | Spec and check registry; load lifecycle, admission decision (`resolve_request`, pure); warehouse writes; checks; orchestration and CLI |
| `src/database/init_db.py` | modified | Applies the 4 load DDL scripts after the ETL DDL; `include_load`; `--schemas-only` skips them |
| `src/database/schema_spec.py`, `verify_schema.py` | modified | Load object spec; `verify_load` ("Load objects PASSED"); `verify_etl` ignores the load tables |
| `.env.example` | modified | `ETL_LOOKBACK_DAYS=7` |
| `tests/unit/test_load_rules.py` | new | SQL rules, registry, admission decisions, lookback validation, CLI exit codes |
| `tests/integration/test_load_warehouse.py`, `test_load_concurrency.py`, `test_extract_invariants.py`, `load_helpers.py` | new | Loading, checks, ordering, late-arriving, reprocess; concurrency, kills, timeouts, isolation; invariants I1/I2; shared helpers |
| `tests/integration/cleanup.py`, `conftest.py` | modified | P5-12 cleanup; `load_env` fixture |
| `tests/unit/test_warehouse_ddl.py`, `test_verify_schema.py`, `tests/integration/test_database_integration.py`, `test_warehouse_schema.py` | modified | Expected init calls and `include_load`; `verify_load`; audit tables 3 → 6; FK-aware Phase 3 schema tests (see *Deviations*) |
| `docs/etl_strategy.md`, `data_model.md`, `architecture.md`, `environment_setup.md`, `README.md`, this file | modified | Phase 5 documentation |

### Database objects added

| Schema | Objects |
|---|---|
| `audit` | `load_log` (+ partial unique index `uq_load_log_batch_success`, index `ix_load_log_source_status`), `load_check_results`, `watermark` |
| `warehouse` | FK `fk_fact_sales_batch` on `fact_sales.batch_id` (no new tables) |
| Totals (checked by `verify_schema`) | 3 tables, 15 primary/unique/check constraints, 5 foreign keys, 2 indexes |

### Cloud verification (development environment, PostgreSQL 16.16, Python 3.13.18)

| Check | Result |
|---|---|
| All DDL (Phases 2–5) on a brand-new database (`p5_smoke_test`), applied twice | ✅ both runs complete; `verify_schema` PASSED (warehouse, ETL objects, Load objects) |
| `init_db --test` upgrading the Phase 4 test database, then `verify_schema --test` | ✅ PASSED; `fk_fact_sales_batch` validated |
| `pytest` full suite on `sales_warehouse_test` | ✅ **602 passed, 0 failed, 0 skipped**, run 1 (172.9 s) and run 2 (150.6 s) |
| `pytest -m "not integration"` | ✅ 435 passed, 167 deselected |
| `pytest` without a test database | ✅ 436 passed, 166 skipped (one integration-folder test needs no database) |
| Test database after each run | ✅ clean: 0 facts, 0 loads, 0 watermarks, only the Unknown members; only the two older manual batches remain |
| Lint (ruff E/F/W/I/B/UP, line length 120) and `git diff --no-index --check` | ✅ clean |
| Phase 4 regression (all Phase 4 tests, unchanged) | ✅ pass |

**Real Sample Superstore load (cloud scratch database `p5_smoke_test`, not the test or main database):** extraction `SUCCESS`, then `load_warehouse` exit 0: all 10 checks `PASS`; 9,994 facts inserted; dimension rows 794 customers, 1,895 products, 633 locations, 5 ship modes (with the Unknown members); sales **2,297,200.8603**, profit **286,397.0217**, quantity **37,873**, **5,009** orders; order dates 2014-01-03 … 2017-12-30, ship dates up to 2018-01-05; watermark batch 1, `last_order_date` 2017-12-30. Re-run → nothing to load; `--batch-id 1` → already loaded; `--reprocess --batch-id 1` → 9,994 unchanged; `--reprocess --batch-id 2` → refused (exit 3); `--force` extraction + load → 9,994 unchanged, facts keep `batch_id` 1, watermark moved to batch 2. The same real-file load also runs in the integration suite.

**Scenarios covered by integration tests:** first load and audit rows; re-run and already-loaded no-ops; identical replay (lineage kept); changed row (update, new batch); Type 1 winner and overwrite warning; L02, L03, L04, L05, L07 failures (everything rolled back, `FAILED` + results recorded, batch still loadable); unexpected error (exit 4); deadlock and serialization (exit 5); statement timeout (exit 4); strict order 1/2/3; `FAILED` extraction batches; orphaned `RUNNING` batch; other-source and missing batches; anomaly below the watermark; late-arriving boundaries (lookback 7 → threshold 2017-12-23; lookback 0; leap day 2016-02-29; no watermark; old-only batch; unchanged replay; updated old row); reprocess RP1–RP8 (no-op, drift repair with lineage, non-latest refused, nothing loaded refused, later pending/RUNNING batches ignored, stale facts block, extraction running → exit 5). Concurrency: second loader and extraction locked out during a load; second loader locked out between batches; load during extraction; extraction between batches stops the loader; **batch 2 `RUNNING` / batch 3 `SUCCESS` with `mark_abandoned` patched → batch 3 never loads first**; real protocol prevents batch 3 while batch 2 extracts; uncommitted and unfinished batch rows under the extraction lock; `SUCCESS` committed before and after admission (extraction control killed); `REPEATABLE READ` server default overridden; lost loader lock (control killed, second loader, no double load); killed loader control; killed work connection; watermark and control lock timeouts. Invariants: I1 (lock key unchanged; shared holder → extraction exit 5, no batch row), I2 (extraction never writes warehouse or load tables).

### Deviations from the approved plan (reported, no change in behaviour)

| Item | Plan | Implemented | Why |
|---|---|---|---|
| `tmp_fact_load` lifetime | `CREATE TEMP TABLE … ON COMMIT DROP` | Plain `CREATE TEMP TABLE`, with a **new work connection per batch** (closed after the batch) | An existing project rule test forbids the words of destructive statements in every SQL file, comments included; the temporary table still never outlives its batch, and a rollback also undoes the `CREATE` |
| Load SQL file names | — | S1 and S2 are separate files (`00_lock_extraction_shared.sql`, `01_lock_watermark.sql`) executed separately | S2 must never run after S1 returned false |
| `lock_timeout` on the work connection | `SET LOCAL lock_timeout '30s'` | `set_config('lock_timeout', '30s', true)` right after S1 | Same effect (transaction-local), parameterised |
| Extra existing-test updates | Only the listed tests | Also `test_warehouse_schema.py`: constraint count 43 → 44 and `batch_id` test using a real (rolled-back) batch row, plus a new FK-violation test | Direct consequence of the approved FK (P5-05) |
| Unit test file name | — | `tests/unit/test_load_rules.py` | `test_load_warehouse.py` would clash with the integration file of the same name (pytest import mismatch) |
| Fact counts on a failed load | Not specified | `load_log` records `rows_clean` on failure; fact and dimension counts only on `SUCCESS` | A rolled-back load wrote nothing; the attempted counts are in the check details |

### Limitations

- One source format (Superstore); multi-source loads would share `fact_sales.source_row_id`, which is unique across sources.
- Batch splitting (initial + monthly batches) and file archiving are still deferred (P5-14).
- After an orphaned `RUNNING` batch the loader refuses until an extraction run marks it `FAILED` (by design: nothing is skipped).
- The cloud test database still holds the two batches from the first manual Phase 4 run (cloud only).

### Local Windows verification (reported by the project owner; recorded 2026-12-28)

Recorded only from the project owner's confirmation and the evidence on the D drive; the cloud environment cannot run commands on the Windows machine.

| Item | Evidence | Status |
|---|---|---|
| Phase 5 local verification (test database, test suite) | Project owner's confirmation on 2026-12-28 ("Phase 5 is already locally verified") | ✅ Verified; **no local test count was provided, so none is recorded** |
| Commit | `.git/refs/heads/master` = `a6daf45` | ✅ |
| Backup before the production load | `backups\sales_warehouse_pre_phase5_20261227_104004.dump`, 1,384,532 bytes | ✅ |
| Production load (main `sales_warehouse`, `sales_admin@localhost:5433`) | `logs\load_warehouse.log`, 2026-12-27 10:43–10:45: `--list` (batch 1 `SUCCESS`, 9,994 valid, not loaded; batch 2 `SKIPPED`) → load 1 for batch 1: L01–L10 all `PASS`, **9,994 facts inserted**, 0 updated, 0 unchanged → `--list`: watermark batch 1 (load 1), last order date 2017-12-30 → re-run: *Nothing to load* | ✅ |

---

## Phase 4 – Data Extraction & Staging ✅ cloud verified and locally verified (2026-12-26)

**Objective:** Stage every record of the raw Sample Superstore CSV in PostgreSQL with its decoded field values unchanged (see *Raw staging* below for exactly what is and is not preserved), validate it, keep typed clean rows in staging, and record every batch, rejection and check result. **Nothing is loaded into the warehouse dimensions or `fact_sales`.** Implemented exactly as the approved plan v3.

### Approved decisions applied (plan v3)

| Area | Decision |
|---|---|
| Raw staging (P4-07) | Flexible JSONB staging: each record is a JSONB array of its decoded field values, in source order, with no trimming, padding or type conversion. Value-level only: the original bytes, quoting style and line endings are not kept in the table; the CSV file (SHA-256 in `batch_log`) remains the byte-level source of truth. `field_count` is an **integer STORED generated column** computed by PostgreSQL, so records with 20, 22, 0 or 40,000 fields are preserved and rejected by R01 |
| Lifetime | Append-only staging **by convention**: no `TRUNCATE` or `DELETE` anywhere in production SQL or Python. Not enforced by the database (the ETL role owns the tables); see the audit fixes below |
| Clean staging | Typed `staging.stg_sales_clean`, sized like the warehouse, fed from a trimmed view with parse functions that never raise |
| Audit | `audit.batch_log`, `audit.rejected_rows`, `audit.dq_results` |
| Checks | F01–F07 blocking file checks · R01–R13 row rules · B01–B04 blocking batch reconciliation · W01–W05 warnings · I01–I04 info (33 results per completed batch) |
| Duplicates (V1, V2) | Rule R12: occurrences are grouped by the trimmed whole-number Row ID (V2: `7`, ` 7` and `007` are one Row ID), counting valid, invalid and malformed records whose first field parses (V1). Only the occurrence with the highest `source_record_no` (latest in the file) can become clean; every earlier one gets R12. If that latest occurrence is itself invalid, the Row ID has no clean row |
| B04 | Exact numeric reconciliation inside PostgreSQL: sales and profit as `numeric`, quantity as `bigint`, distinct Order IDs compared in both directions, over the same valid records |
| Concurrency and re-runs | Advisory lock per source (exit 5); identical file → `SKIPPED`; `--force` reloads as a new batch |
| Transactions | `RUNNING` committed first on a control connection; one work transaction for COPY + rules + clean load + checks + `SUCCESS`; on failure: rollback, then `FAILED` + results written separately |
| Test cleanup (P4-09) | Test-only (`tests/integration/cleanup.py`), three guards (name ends `_test`, not `DB_NAME`, live `current_database()` ends `_test`), only batch IDs registered by the current session through `on_batch_created(batch_id)`, called right after the `RUNNING` record is committed |
| Existing tests (P4-10) | Phase 3 table-count test now expects staging 2 / warehouse 6 / audit 3; `init_db` and `verify_schema` unit tests updated |
| PostgreSQL version (V5) | Minimum **15** (`UNIQUE NULLS NOT DISTINCT`); cloud 16.16 and local 17.12 qualify |

### Deliverables

| File | Status | Purpose |
|---|---|---|
| `sql/ddl/audit/01_batch_log.sql`, `02_rejected_rows.sql`, `03_dq_results.sql` | new | Audit tables |
| `sql/ddl/staging/01_stg_sales_raw.sql`, `02_v_stg_sales_raw_fields.sql`, `03_stg_sales_clean.sql` | new | Raw staging, typed view + 3 parse functions, clean staging |
| `sql/transform/01–04_*.sql` | new | R01; R02–R11 + R13; R12; clean load (all insert-only) |
| `sql/quality/*.sql` (13 files) | new | B01–B04, W01–W05, I01–I04 (read-only) |
| `src/etl/` (`source_spec`, `source_file`, `batch_log`, `staging_loader`, `validation`, `extract_stage`) | new | Extraction pipeline and CLI (`python -m src.etl.extract_stage`) |
| `src/database/init_db.py` | modified | Applies the 6 ETL DDL scripts in an explicit order; `include_etl`; `--schemas-only` skips them |
| `src/database/schema_spec.py`, `verify_schema.py` | modified | ETL object spec; `verify_etl` (tables, constraints, FKs, indexes, view, functions) |
| `tests/csv_factory.py` | new | Synthetic CSV builder |
| `tests/integration/cleanup.py`, `conftest.py` | new / modified | Guarded test-only cleanup; session batch registry; `extract` fixture |
| `tests/integration/test_extract_stage.py` | new | 33 integration tests |
| `tests/unit/test_source_file.py`, `test_etl_sql_rules.py`, `test_extract_cli.py` | new | 32 + 79 + 32 unit tests |
| `tests/unit/test_warehouse_ddl.py`, `test_verify_schema.py`, `tests/integration/test_database_integration.py` | modified | P4-10 updates |
| `pytest.ini`, `.gitignore`, `.env.example` | modified | `--basetemp=.pytest_tmp` (temp files stay on D), `.pytest_tmp/` ignored, `ETL_MAX_REJECT_PCT=5` |
| Docs | modified | `etl_strategy.md`, `architecture.md`, `data_model.md`, `environment_setup.md`, `README.md`, this file |

### Database objects added

| Schema | Objects |
|---|---|
| `audit` | `batch_log`, `rejected_rows`, `dq_results` |
| `staging` | `stg_sales_raw`, `stg_sales_clean`, view `v_stg_sales_raw_fields`, functions `try_parse_int`, `try_parse_decimal4`, `try_parse_mdy_date` |
| Totals (checked by `verify_schema`) | 5 tables, 33 primary/unique/check constraints, 4 foreign keys, 1 view, 3 functions |
| `warehouse` | **Unchanged** (no new objects, no FK from staging/audit into it) |

### Cloud verification (development environment, PostgreSQL 16.16, Python 3.13.18)

| Check | Result |
|---|---|
| All Phase 4 DDL via psql on a brand-new database, ×2 | ✅ exit 0, 0 failures both times; `verify_schema` PASSED there |
| `init_db --test` upgrading the Phase 3 test database | ✅ 6 ETL scripts applied |
| `verify_schema --test` | ✅ warehouse PASSED + ETL objects PASSED |
| `pytest` full suite on `sales_warehouse_test` | ✅ **373 passed, 0 failed, 0 skipped**, run 1 and run 2 |
| `pytest -m "not integration"` | ✅ 268 passed, 105 deselected |
| `pytest` without a test DB | ✅ 269 passed, 104 skipped |
| Batches left behind by the test session | ✅ none: cleanup removed every registered batch; no unregistered batches |
| `extract_stage --dry-run` on the real file | ✅ exit 0, F01–F07 PASS, 9,994 records |
| Lint (ruff E/F/W/I/B/UP, line length 120) | ✅ clean |
| Raw CSV SHA-256 after all runs | ✅ unchanged `58fb59c6…6c4b7a97` |

**Real Sample Superstore extraction (cloud test database):** batch `SUCCESS`, exit 0, about 3 seconds.

| Measure | Result |
|---|---|
| Read / staged / valid / rejected | 9,994 / 9,994 / 9,994 / 0 |
| Every `raw_record` vs Python's own CSV parse | ✅ identical for all 9,994 records |
| F01–F07, R01–R13 | ✅ all PASS (0 affected) |
| B01 records read = staged | ✅ PASS |
| B02 valid/rejected partition | ✅ PASS |
| B03 reject threshold (5%) | ✅ PASS (0%) |
| B04 exact totals (clean = raw) | ✅ PASS: sales **2,297,200.8603**, profit **286,397.0217**, quantity **37,873**, distinct orders **5,009 / 5,009**, 0 Order IDs only on either side |
| Warnings | W01 = 1 group: Row IDs 3406/3407 (source issue **DQ-06**; approved: both loaded, warning only), W02 = 32 Product IDs with two names, W03–W05 = 0 |
| Info | I01 = 438 postal codes padded, I02 = 7, I03 = 16 values trimmed, I04 = 9,994 |
| Re-run with the identical file | ✅ `SKIPPED`, exit 0, nothing staged |
| `--force` re-run | ✅ new `SUCCESS` batch; the earlier batch untouched |
| Warehouse tables | ✅ unchanged: `fact_sales` 0 rows, dimensions hold only seed rows |

**Failure paths covered by integration tests:** every F check (missing file, checksum mismatch, undefined byte, wrong header, header only, NUL, broken quoting); B01 broken on purpose; B03 at exactly 5% (passes) and 6% (fails); B04 with zero valid rows; a crash after COPY (everything rolled back, batch `FAILED`); a concurrent run (exit 5, nothing written); an abandoned `RUNNING` batch; every row rule; 8 duplicate scenarios; cleanup removing only recorded batches.

### Issues found and resolved

| Issue | Resolution |
|---|---|
| `ETL_MAX_REJECT_PCT=NaN` (or `Infinity`) crashed with a Python `InvalidOperation` instead of a configuration error | Now rejected with a clear configuration error (exit 1); covered by tests |
| Test-only corrections while writing the suite (a synthetic-file helper argument clash; an assumption about postal codes: 11 source rows already read `05408`, so 449 clean codes start with `0`, of which exactly the 438 padded ones came from 4-digit values) | Tests corrected; the pipeline was right |

### Audit fixes (2026-12-26, approved items M1, M2, M3, M4, L4)

A read-only audit found no critical defects. These approved fixes were then applied (cloud-tested and locally verified on the test database; not yet committed):

| Item | Change |
|---|---|
| M1 – exit codes and error handling (`src/etl/extract_stage.py`) | Unexpected runtime or database errors now return exit code **4** everywhere, including before a batch exists (e.g. audit tables missing), instead of a traceback with exit code 1. Messages have the password removed; the full traceback is logged at DEBUG level only. Once a batch exists, any later unexpected error marks it `FAILED` (separate write, as before). Recording a failure never raises: if it fails too, both errors are kept in the result and log, and the next run marks the batch abandoned. A failure while releasing the lock no longer masks the real error. Errors after commit (summary logging) cannot turn a committed `SUCCESS` into a failure |
| M2 – safe status transitions (`src/etl/batch_log.py`) | `finish_batch` only updates a batch that is still `RUNNING` and returns whether exactly one row changed. `SUCCESS` is set before commit; if the batch is no longer `RUNNING` (another run declared it abandoned after a lost lock), the work transaction rolls back and the run reports `FAILED` (exit 4). `FAILED`/`SKIPPED` writes use the same condition. **No transaction-level advisory lock was added:** the conditional UPDATE takes the batch row lock, so of two competing writers exactly one sees `RUNNING`, in either order |
| M3 – tests | New `tests/integration/test_extract_failures.py` (11 tests): B02 and B04 failures (FAILED, everything rolled back, all 33 results recorded), W03/W04/W05 positive cases (exact counts, batch still `SUCCESS`), unexpected errors after batch creation, failed failure-recording, post-commit logging error, `finish_batch` transitions, and the lock-loss race. 5 new unit tests in `tests/unit/test_extract_cli.py` (exit 4, password hidden, traceback at DEBUG, lock-release failure). The 6 M1/M2 regression tests were also run against the pre-fix code, where all 6 failed |
| M4 – documentation | Append-only is now described as a code convention that the database does not enforce (`etl_strategy.md`, `architecture.md`, `data_model.md`, `README.md`, this file) |
| L4 – SQL comments | `sql/ddl/staging/01_stg_sales_raw.sql` and `sql/ddl/audit/02_rejected_rows.sql` now describe decoded field values and order, not original bytes, quoting or line endings. Comment-only; re-running `init_db` updates the stored comments |

**Cloud verification of the fixes (PostgreSQL 16.16, `sales_warehouse_test` only):** unit 273 passed; new integration file 11 passed; full suite **389 passed, 0 failed, 0 skipped**; without a test database 274 passed, 115 skipped; `init_db --test` ×2 and `verify_schema --test` PASSED; lint clean; no batches left behind.

**Local verification of the fixes (run and reported by the project owner, 2026-12-26):** Windows 11, Python 3.13.5, test database `sales_warehouse_test` only.

| Command | Result |
|---|---|
| `python -m src.database.init_db --test` | ✅ PASSED |
| `python -m src.database.verify_schema --test` | ✅ PASSED |
| `pytest -v` (full suite) | ✅ **389 passed** in 670.43 s (0:11:10) |
| `git diff --check` | ✅ no whitespace errors (only the normal LF-to-CRLF warnings) |

The main database (`sales_warehouse`) was **not** re-initialised after the fixes, so it still has the earlier wording of the two SQL comments changed by L4 (comment text only).

### ✅ Resolved issue: raw CSV on the D drive was modified (found and resolved 2026-12-25)

| Item | Detail |
|---|---|
| Finding | `data\raw\superstore_raw.csv` on D was re-saved at 2026-12-25 11:07 UTC (16:07 PKT): 2,287,795 bytes instead of 2,287,806, SHA-256 `5f273bb7…6cbfa57c` instead of `58fb59c6…6c4b7a97` |
| Exact change | 11 cells only: Postal Code `05408` → `5408` (all other 209,863 data cells, the header, encoding and CRLF line endings were identical). This is the typical result of saving a CSV from Excel. The development workflow had never written to this file |
| Effect (before the fix) | `extract_stage` would stop with **F02** (checksum mismatch, exit 3) by design |
| Resolution (approved by the project owner) | The Excel-modified file was first backed up as `data\raw\superstore_raw.EXCEL_MODIFIED_backup_2026-12-25.csv` (kept; git-ignored like the rest of `data\raw\` except `*.sha256`). The byte-identical verified original was then restored from the cloud copy. The `.sha256` sidecar was not modified |
| Verification | Restored file read back from D: SHA-256 `58fb59c63089e564d835e4aabe19d371757de1137a5bf1888243ae386c4b7a97` = sidecar (exact match, `sha256sum -c` OK); 2,287,806 bytes; 9,994 data records + header, all 21 fields; Windows-1252, CRLF, no BOM. The local extraction then passed F02 and succeeded |

### Limitations

- The first local Phase 4 verification (database commands and the real-file extraction, PostgreSQL 17.12) did not include the full pytest suite. The full suite (389 tests, including the audit-fix tests) was then run locally after the audit fixes and passed (see *Audit fixes*). The main database was not re-initialised after the fixes.
- The cloud test database still holds two batches from the first manual end-to-end run (before the test suite existed). This is cloud only; the local databases are unaffected.
- Staging is append-only by code convention only; the ETL database role can still delete or change staging rows (no least-privilege role or blocking trigger yet). It grows with every `--force` run. There is no purge command (by decision); a retention policy can be added later.
- Only the Superstore 21-column format is supported (`src/etl/source_spec.py`).
- `rows_inserted/updated/unchanged` in `batch_log` stay NULL until the warehouse load exists; `fact_sales.batch_id` still has no FK (D2).
- On Windows, a CSV held open by another program may not be readable (F01); close it without saving.

### Local Windows verification (reported by the project owner, 2026-12-26)

Windows 11, PostgreSQL 17.12 in Docker `sales-warehouse-db`, project `.venv`. Results as reported; the cloud environment cannot run commands on the Windows machine.

| Step | Command | Status |
|---|---|---|
| 1 | `python -m src.database.init_db --test` | ✅ PASSED |
| 2 | `python -m src.database.verify_schema --test` | ✅ PASSED |
| 3 | `python -m src.database.init_db` then `python -m src.database.verify_schema` (main) | ✅ PASSED |
| 4 | `python -m src.etl.extract_stage` (main) | ✅ `SUCCESS`: 9,994 read, 9,994 staged, 9,994 valid, 0 rejected |
| 5 | `python -m src.etl.extract_stage` again (identical file) | ✅ `SKIPPED` |
| 6 | `pytest -v` (full suite) | ➖ Not run in this first local verification (the suite then had 373 tests). ✅ Run later, after the audit fixes: **389 passed** (see *Audit fixes*) |

---

## Phase 3 – Data Warehouse Design & Schema Implementation ✅ Completed and locally verified — commit `97dc117`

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

### Cloud verification (development environment, PostgreSQL 16.16, Python 3.13.18)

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

- Cloud verification used PostgreSQL 16; the local run on PostgreSQL 17.12 passed (commit `97dc117`). No feature used is version-specific beyond PostgreSQL 12 (stored generated columns).
- `CREATE TABLE IF NOT EXISTS` does not alter an existing table with a different definition; `verify_schema` detects this.
- The FK from `fact_sales.batch_id` to `audit.batch_log` is deferred to the warehouse-load phase (D2). (`audit.batch_log` now exists since Phase 4.)

### Local Windows verification (reported by the project owner)

| Step | Status |
|---|---|
| Unit tests, integration tests on `sales_warehouse_test`, `init_db` + `verify_schema` on `sales_warehouse` | ✅ **passed** (run and reported by the project owner; PostgreSQL 17.12 in Docker `sales-warehouse-db`, Python 3.13.5) |
| Git | ✅ committed locally as `97dc117` ("feat: implement PostgreSQL sales warehouse star schema"); working tree clean |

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

### Local Windows test results (run and reported by the project owner)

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

| | Cloud | Local Windows 11 |
|---|---|---|
| Python | 3.13.18 | 3.13.5 |
| PostgreSQL | 16.16 (native, Linux) | 17.12 (Docker) |
| Unit tests | 41/41 ✅ | 41/41 ✅ |
| Integration tests | 11/11 ✅ (×2) | all ✅ |
| Connection check | ✅ | ✅ |
| Schema setup re-run safety | ✅ psql ×2 + Python ×2 | not separately reported |
| Who ran it | Cloud development environment | Project owner |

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
| A-05 | **DQ-06 duplicates:** Row IDs 3406 and 3407 are **both loaded** and flagged with a DQ warning; neither is deleted (recorded as rule R-06 in `docs/etl_strategy.md`; implemented in Phase 4 as check W01) |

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
| D-01 | Develop and test in the cloud; deliverables saved to the D drive | Project owner's instruction |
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
| 2026-12-25 | 3 | **Phase 3 completed and locally verified** on Windows 11 (reported by the project owner), commit `97dc117` |
| 2026-12-25 | 4 | Phase 4 implemented (plan v3): audit and staging DDL (6 scripts), transform (4) and quality (13) SQL, `src/etl/` pipeline and CLI, `verify_etl`, guarded test-only cleanup, 200 new tests (373 total); docs updated. Cloud-verified (373/373 ×2, real file exact reconciliation); local pending |
| 2026-12-25 | 4 | Raw CSV on D found modified by an Excel save (11 postal codes); backed up and the verified original restored (SHA-256 matches the sidecar), with the project owner's approval |
| 2026-12-26 | 4 | **Phase 4 locally verified** on Windows 11 / PostgreSQL 17.12 (reported by the project owner): `init_db` + `verify_schema` PASSED (test and main), real CSV extraction SUCCESS (9,994 valid, 0 rejected), identical re-run SKIPPED; full pytest suite not re-run locally. Documentation corrected (W01 → DQ-06 reference, raw-staging wording, R12/T-10 wording). No code, SQL, test or configuration changes |
| 2026-12-26 | 4 | Read-only implementation audit: no critical defects; M1–M4 and L4 approved and fixed (exit-code handling, conditional batch finalisation, 16 new tests, append-only and SQL-comment wording). Cloud: 389/389 passed |
| 2026-12-26 | 4 | Post-fix review approved with minor recommendations. **Audit fixes locally verified** (reported by the project owner): `init_db --test` + `verify_schema --test` PASSED, `pytest -v` 389 passed in 670.43 s, `git diff --check` clean. Test counts in the docs updated to 389. Not yet committed |
| 2026-12-27 | 5 | Phase 5 implemented (approved final design P5-01…P5-16): load DDL (4 scripts), load SQL (11) and load checks (10), `src/etl` loader modules and CLI, `verify_load`, P5-12 cleanup, 213 new tests (602 total); docs updated. Cloud-verified (602/602 ×2, real-file load with exact totals); local pending; first production load not run; not committed |
| 2026-12-27 | 5 | **Phase 5 committed** (`a6daf45`); production load run by the project owner after a backup: 9,994 facts, all load checks `PASS` (from `logs/load_warehouse.log`) |
| 2026-12-28 | 6 | Read-only Phase 6 gap analysis approved: tasks A–D, F, H already complete; E and G partially (measure naming, full-history reconciliation) |
| 2026-12-28 | 6 | Phase 6 implemented (P6-01…P6-05): measure mapping, view `v_fact_sales_measures`, read-only `reconcile_warehouse` (H01–H09), 82 new tests (684 total), stale docs C3–C6 corrected, Phase 5 local evidence recorded. Cloud-verified (684/684 ×2); local pending; not committed |
| 2026-12-28 | 6 | **Phase 6 committed** (`3d73ed6`) and locally verified (project owner's confirmation; reconcile log on the D drive) |
| 2026-12-28 | 7 | Read-only Phase 7 gap analysis approved: watermark, new/changed detection, UPSERT and duplicate prevention complete; last successful load timestamp and incremental audit partial |
| 2026-12-28 | 7 | Phase 7 implemented (P7-01…P7-05): audit timestamps via `clock_timestamp()`, view `audit.v_incremental_load_audit`, tests T1–T7 (27 new tests, 713 total), docs. Cloud-verified (713/713 ×2); local pending; not committed |
| 2026-12-28 | 7 | Read-only audit of the view's watermark reconstruction: no defect (running max = `GREATEST` advance). Added the regression test `test_view_watermark_matches_the_real_watermark_after_every_attempt` (714 total) and clarified that `is_current_watermark_load` is the current watermark pointer. Cloud-verified (714/714 ×2); local pending; not committed |
| 2026-12-28 | 7 | **Phase 7 locally verified** (project owner's report): test and main database `init_db` and `verify_schema` PASSED; 713 full-suite tests passed plus the new regression test separately (1 passed); ruff PASSED; `git diff --check` clean (LF/CRLF warnings only); H01–H09 PASS with every baseline figure matching. Not committed |
| 2026-12-29 | 8 | Phase 8 audit and plan approved (P8-01…P8-10, D1–D8). Steps 1–4 implemented one at a time: quality tables and `verify_quality`, H10, H11, H12; each cloud-verified and then locally verified by the project owner (773, 797, 821, 841 tests) |
| 2026-12-29 | 8 | Steps 5–6: H13 and the H14 check (SHA-256 `sha256-v1`); cloud 879/879 ×2; locally verified by the project owner (879 passed, production 14 checks passed) |
| 2026-12-30 | 8 | Steps 7–12: `--record`, `accept_quality_baseline`, `audit.v_quality_check_history`, catalogue H01–H14, dedicated L06 test, workflow tests, docs. Cloud-verified (913/913 ×2); local pending; no production baseline accepted; not committed |
| 2026-12-30 | 8 | **Phase 8 locally verified** (project owner's report): full suite 913 passed; production reconciliation 14 checks passed. Not committed |
| 2026-12-30 | 9 | Phase 9 Step 1: read-only performance audit (no project change) |
| 2026-12-30 | 9 | Phase 9 implemented in one round: statistics refresh in extraction and load, inlinable parse functions, reconciliation JIT off and H10/H12/H13 rewrites, 19 new tests (932 total), docs. Cloud-verified (932/932 ×2); before/after content identical; local pending; not committed |
| 2026-12-30 | 9 | **Phase 9 locally verified** (project owner's report, Windows 11, PostgreSQL 17): test and main `init_db`/`verify_schema` PASSED; 932 passed ×2; ruff passed; `git diff --check` clean; production reconciliation `--expect-baseline` 14/14 PASS, H14 `no_trusted_baseline`. No local benchmark; production H14 baseline acceptance pending. Not committed |
| 2026-12-30 | 8, 9 | Phases 8 and 9 committed (project owner's report): commit `6d5d279` on `master` |
| 2026-12-30 | 10 | Phase 10 audit and design (read-only, no project change); approved |
| 2026-12-30 | 10 | Phase 10 implemented in one round: 23 read-only analytical reports, runner and CSV export, 198 new tests (1,176 total), docs/analytics.md and doc updates. Cloud-verified (1,176/1,176 ×2); local pending; not committed |
| 2026-12-30 | 10 | **Phase 10 locally verified** (project owner's report: 1,176 passed) and committed as `9d8eb1b` ("feat: add analytical reporting and SQL reports") |
| 2026-12-31 | 11 | Phase 11 audit (read-only, no project change) and implementation design approved (G1–G19, decisions P11-D1…D7) |
| 2026-12-31 | 11 | Phase 11 implemented in one round: test-database guard, real-file guard, pipeline runner with exit codes 0–10, H14 outcome in the reconciliation summary, `--log-file` for three commands, PowerShell wrappers and scheduling guide, backup with retention and restore verification, test-database health check, `requirements-dev.txt`, `pyproject.toml`, CI workflow, `docs/operations.md`, public README and neutral documentation; 162 new tests (1,338 total). Cloud-verified (1,337 passed + 1 opt-in skip, ×2; CI simulated without the raw CSV); local pending; not committed |
