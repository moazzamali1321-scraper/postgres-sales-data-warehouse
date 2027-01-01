# Operations Guide

**Phase:** 11 – Pipeline orchestration and production readiness.
**Scope:** day-to-day operation of the warehouse on Windows 11 (PowerShell, PostgreSQL 17 in Docker) and on Linux. Every command runs from the project root, `D:\postgres-sales-data-warehouse`, unless stated otherwise.

Related documents: [environment_setup.md](environment_setup.md) (first installation), [etl_strategy.md](etl_strategy.md) (rules and checks), [architecture.md](architecture.md) (components), [analytics.md](analytics.md) (reports).

---

## Contents

1. [Installation](#1-installation)
2. [Environment configuration](#2-environment-configuration)
3. [Docker and PostgreSQL startup](#3-docker-and-postgresql-startup)
4. [Database initialisation](#4-database-initialisation)
5. [Schema verification](#5-schema-verification)
6. [Extraction](#6-extraction)
7. [Warehouse loading](#7-warehouse-loading)
8. [Reconciliation](#8-reconciliation)
9. [Full pipeline execution](#9-full-pipeline-execution)
10. [Scheduling](#10-scheduling)
11. [Exit codes](#11-exit-codes)
12. [Failures and recovery](#12-failures-and-recovery)
13. [LOCKED, FAILED, RETRY and REFUSED](#13-locked-failed-retry-and-refused)
14. [`--force` and `--reprocess` safeguards](#14---force-and---reprocess-safeguards)
15. [H14 trusted-baseline workflow](#15-h14-trusted-baseline-workflow)
16. [Quality recording is opt-in](#16-quality-recording-is-opt-in)
17. [Backup](#17-backup)
18. [Restore verification](#18-restore-verification)
19. [Test database health and reset](#19-test-database-health-and-reset)
20. [Running tests and ruff](#20-running-tests-and-ruff)
21. [Continuous integration](#21-continuous-integration)

---

## 1. Installation

Prerequisites: Python 3.13, Git, Docker Desktop with a PostgreSQL 17 container (or any PostgreSQL 15+ server). Full first-time steps: [environment_setup.md](environment_setup.md).

```powershell
cd D:\postgres-sales-data-warehouse
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt       # runtime only: psycopg, python-dotenv
python -m pip install -r requirements-dev.txt   # development: adds pytest, pandas, ruff (includes requirements.txt)
```

`requirements.txt` holds only what the pipeline needs at run time. `requirements-dev.txt` includes it with `-r` and adds the test and lint tools, so the two never pin the same package twice.

## 2. Environment configuration

Settings come from the process environment, then from the git-ignored `.env` file (real environment variables win). `.env.example` is the tracked template; never commit `.env`.

| Group | Variables | Notes |
|---|---|---|
| Main database | `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_SSLMODE`, `DB_CONNECT_TIMEOUT`, `DB_STATEMENT_TIMEOUT_MS`, `DB_APPLICATION_NAME`, `DB_MAINTENANCE_DB` | Used by every command without `--test` |
| Test database | the same keys with the `TEST_DB_` prefix | Used with `--test` and by the integration tests |
| ETL | `ETL_MAX_REJECT_PCT` (default 5), `ETL_LOOKBACK_DAYS` (default 7) | Reject threshold (B03) and late-arrival window (L08) |
| Logging | `LOG_LEVEL` (default `INFO`) | `DEBUG` adds tracebacks for unexpected errors |

**Test-database safety (Phase 11, G13).** Whenever the `TEST_DB_*` settings are loaded, `TEST_DB_NAME` must be a valid PostgreSQL identifier that ends with `_test` (for example `sales_warehouse_test`), must not be `postgres` or a template database, and must not equal `DB_NAME` (case-insensitive). Otherwise every command stops with a `ConfigurationError` **before any connection is opened**; there is no fallback to the main database. `DB_NAME` itself is unchanged.

Passwords are never printed: the configuration object hides the password from `repr`, log lines show only `user@host:port/database`, and error messages are scrubbed.

## 3. Docker and PostgreSQL startup

The local server is the Docker container `sales-warehouse-db` (PostgreSQL 17, host port 5433 in the verified setup).

```powershell
docker start sales-warehouse-db               # start the database server
docker ps --filter name=sales-warehouse-db     # Status "Up ..."
python -m src.database.check_connection        # exit 0: connected, schemas present
docker stop sales-warehouse-db                 # optional, frees memory
```

If the container is stopped, every command reports a connection error (exit 2); the pipeline adds the hint `docker start sales-warehouse-db`. Docker Desktop must be running for `docker start`, for backups in Docker mode and for any scheduled run.

## 4. Database initialisation

```powershell
python -m src.database.init_db            # main database
python -m src.database.init_db --test     # test database
```

`init_db` creates the database if it is missing and applies every DDL group in order (schemas, warehouse, staging and audit, load, quality). It is idempotent: re-running it adds missing objects, replaces views and functions, and never drops, truncates or deletes data. Run it after pulling a new version (it is the upgrade path); `verify_schema` afterwards confirms the result.

The pipeline **never runs `init_db` itself**: a missing or outdated schema stops the pipeline at stage 2 with exit 3 and the instruction to run `init_db`.

Options: `--test`, `--skip-create-database`, `--schemas-only`, `--env-file PATH`, `--log-file PATH` (default `logs\init_db.log`; since Phase 11 the console output is also written to this rotating file).

## 5. Schema verification

```powershell
python -m src.database.verify_schema           # main database
python -m src.database.verify_schema --test    # test database
python -m src.database.check_connection        # connectivity and the three schemas only
```

`verify_schema` is read-only. It compares tables, columns, constraints, indexes, views, functions and seed data with `src/database/schema_spec.py` and prints the row count of each warehouse table. Default log files: `logs\verify_schema.log`, `logs\check_connection.log` (`--log-file PATH` to change).

## 6. Extraction

```powershell
python -m src.etl.extract_stage --dry-run      # file checks F01-F07 only, no database
python -m src.etl.extract_stage                # stage data\raw\superstore_raw.csv
python -m src.etl.extract_stage --file data\incoming\superstore_2018_01.csv
```

One batch per run, in one transaction: file checks F01–F07, row rules R01–R13, blocking reconciliation B01–B04, warnings W01–W05 and information I01–I04, all recorded in `audit.dq_results`. An identical file that already succeeded is `SKIPPED` (exit 0, nothing staged). The raw file is only read. Log: `logs\extract_stage.log`.

## 7. Warehouse loading

```powershell
python -m src.etl.load_warehouse --list        # read-only status of batches, loads and the watermark
python -m src.etl.load_warehouse               # load every pending SUCCESS batch, in batch order
```

Each batch loads in its own transaction (Type 1 dimensions, fact UPSERT with lineage, checks L01–L10, watermark). "Nothing to load" is exit 0. Log: `logs\load_warehouse.log`.

## 8. Reconciliation

```powershell
python -m src.etl.reconcile_warehouse                     # H01-H08, H10-H14, read-only
python -m src.etl.reconcile_warehouse --expect-baseline   # also H09: totals = the documented raw-file baseline
```

Reconciliation runs in one `REPEATABLE READ READ ONLY` snapshot and writes nothing. Since Phase 11 its summary line names the H14 outcome, for example:

```text
Reconciliation PASSED for source 'superstore' (14 checks; H14=no_trusted_baseline; read-only, no transaction id assigned)
```

Use `--expect-baseline` only on a warehouse that holds exactly the full raw file. Log: `logs\reconcile_warehouse.log`.

## 9. Full pipeline execution

`python -m src.pipeline.run_pipeline` runs the existing commands' logic in one process, in this order, and stops at the first stage that does not succeed:

| # | Stage | Reuses | Notes |
|---|---|---|---|
| 1 | `connection` | `check_connection.run_checks` | A stopped server or container is reported with the Docker hint |
| 2 | `schema` | `verify_schema` checks | Read-only; never initialises or upgrades |
| 3 | `extract` | `run_extract` | `SKIPPED` = no new data, not a failure; locks and timeouts unchanged |
| 4 | `load` | `run_load` | Starts only after `SUCCESS` or `SKIPPED`; `NOTHING` = no new data |
| 5 | `reconcile` | `run_reconciliation` | Always runs after a successful load stage, also with no new data |
| 6 | `record` | `record_run` | Only with `--record` (section 16) |
| 7 | `reports` | `run_report`, `write_result_csv` | Only with `--report`; registered names only; each in a read-only transaction |
| 8 | summary | – | One summary line in the log, one JSON line in `logs\pipeline_runs.jsonl` |

```powershell
python -m src.pipeline.run_pipeline --help
python -m src.pipeline.run_pipeline --dry-run                       # the plan; connects to nothing, writes no files
python -m src.pipeline.run_pipeline                                 # main database, default source file
python -m src.pipeline.run_pipeline --expect-baseline               # include H09
python -m src.pipeline.run_pipeline --file data\incoming\superstore_2018_01.csv
python -m src.pipeline.run_pipeline --report kpi/01_kpi_scorecard --report sales/01_monthly_trend
python -m src.pipeline.run_pipeline --record                        # opt-in quality recording
python -m src.pipeline.run_pipeline --test --dry-run                # plan against the test database
```

| Option | Effect |
|---|---|
| `--file PATH` | Source CSV (default `data\raw\superstore_raw.csv`) |
| `--expect-baseline` | Also run H09 |
| `--record` | Record the quality run after reconciliation (never accepts a baseline) |
| `--report NAME` | Export a registered report (repeatable), e.g. `kpi/01_kpi_scorecard`; list: `python -m src.analytics.run_report --list` |
| `--test` | Use the `TEST_DB_*` database |
| `--dry-run` | Print the plan; no connection, no execution, no log or report file |
| `--log-file PATH` | Rotating log (default `logs\pipeline.log`) |
| `--runs-file PATH` / `--no-runs-file` | JSON-lines run history (default `logs\pipeline_runs.jsonl`) |
| `--env-file PATH` | Configuration file (default `.env`) |

Report names are checked against the registry before anything runs (an unknown name or a path is exit 1). Exports go to `reports\<run_id>\<area>__<report>.csv`; there is no option to write elsewhere. Reports run only after a passed reconciliation.

**Run summary.** The last log line shows the run ID (`YYYYMMDDTHHMMSSZ-xxxxxx`), every stage status, the batch ID, load IDs, quality-run ID (and an automatic baseline ID when one was added), the H14 outcome, the target and the exit code, for example:

```text
Pipeline run 20270101T020000Z-3fa2c1 finished: exit 0 (success (including no new data)) | connection=OK(PostgreSQL 17.12) schema=OK
extract=SKIPPED(batch 2: no new data (identical file already loaded in batch 1)) load=NOTHING(no new data to load)
reconcile=PASSED(13 checks; H14=unchanged) record=NOT_REQUESTED reports=NOT_REQUESTED | batch=2 loads=- quality_run=- H14=unchanged
| target=sales_admin@localhost:5433/sales_warehouse
```

Stage statuses: `OK`, `PASSED`, `RECORDED`, `EXPORTED` (done); `SKIPPED`, `NOTHING` (done, no new data); `FAILED`, `LOCKED`, `RETRY`, `REFUSED` (stopped here); `NOT_RUN` (not reached); `NOT_REQUESTED` (option not given). `logs\pipeline_runs.jsonl` holds the same facts as one JSON object per run (`no_new_data` is `true` when extraction was `SKIPPED`). Neither file ever contains a password.

## 10. Scheduling

The wrapper `scripts\run_pipeline.ps1` changes to the project root, activates `.venv`, runs the pipeline with every argument passed through, appends a start and an end line to `logs\run_pipeline_ps.log`, and exits with the pipeline's exact exit code.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File D:\postgres-sales-data-warehouse\scripts\run_pipeline.ps1 --dry-run
echo $LASTEXITCODE
```

**Windows Task Scheduler (GUI).**

1. Task Scheduler → *Create Task…* (not *Basic Task*). Name: `Sales warehouse pipeline`.
2. *General*: "Run only when user is logged on" is the simplest choice, because Docker Desktop runs in the user session. "Run whether user is logged on or not" needs Docker Desktop to be started at sign-in and the account's password stored by Windows.
3. *Triggers*: New → Daily, for example 02:30.
4. *Actions*: New → Start a program.
   - Program/script: `C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe`
   - Arguments: `-NoProfile -ExecutionPolicy Bypass -File "D:\postgres-sales-data-warehouse\scripts\run_pipeline.ps1" --expect-baseline`
   - Start in: `D:\postgres-sales-data-warehouse`
5. *Settings*: "Do not start a new instance" if the task is already running; stop the task if it runs longer than 1 hour.

**The same with `schtasks`** (an example; run it only when a scheduled task is wanted):

```powershell
schtasks /Create /TN "Sales warehouse pipeline" /SC DAILY /ST 02:30 /RL LIMITED /F `
  /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -File \"D:\postgres-sales-data-warehouse\scripts\run_pipeline.ps1\" --expect-baseline"
schtasks /Query /TN "Sales warehouse pipeline" /V /FO LIST     # last run time and last result (= exit code)
schtasks /Run /TN "Sales warehouse pipeline"                    # run now
schtasks /Delete /TN "Sales warehouse pipeline" /F              # remove
```

Notes:

- **Working directory and environment:** the wrapper sets the working directory itself, and the pipeline reads `.env` from the project root, so no environment variables need to be configured in the task.
- **Docker dependency:** the container must be running at the scheduled time. Either keep it running (`docker update --restart unless-stopped sales-warehouse-db` while Docker Desktop starts at sign-in) or run `docker start sales-warehouse-db` before the pipeline in a small wrapper of your own. A stopped container gives exit 2.
- **Recording in scheduled runs:** add `--record` to the arguments only after the first trusted H14 baseline was established manually (section 15).
- **Inspecting a failed run:** *Last Run Result* in Task Scheduler is the exit code (0x0 = success; 0x7 = 7, retry later, and so on; section 11). Then read, newest last: `logs\run_pipeline_ps.log` (start, arguments, exit code), `logs\pipeline.log` (every stage, the reason, the summary line) and the last line of `logs\pipeline_runs.jsonl`. Stage-specific details are in the audit tables (`audit.batch_log`, `audit.dq_results`, `audit.load_log`, `audit.load_check_results`).

**Linux cron** (for a Linux deployment of the same code):

```cron
30 2 * * * cd /opt/postgres-sales-data-warehouse && .venv/bin/python -m src.pipeline.run_pipeline --expect-baseline >> logs/cron.log 2>&1
```

## 11. Exit codes

**Pipeline (`src.pipeline.run_pipeline`, `scripts\run_pipeline.ps1`).** A separate table: the individual commands keep their own codes (below).

| Code | Meaning | What to do |
|---|---|---|
| 0 | Success, including "no new data" (extract `SKIPPED`, load `NOTHING`) | Nothing |
| 1 | Configuration or option error (`.env`, unsafe `TEST_DB_NAME`, unknown report name) | Fix the setting or option |
| 2 | Database unavailable (server or container stopped, wrong credentials) | `docker start sales-warehouse-db`; check `.env` |
| 3 | Schema verification failed | `python -m src.database.init_db`, then re-run |
| 4 | Extraction failed (blocking check or unexpected error) | `audit.dq_results` of the batch; section 12 |
| 5 | Load failed or refused | `audit.load_check_results`; section 12 |
| 6 | Reconciliation failed | `logs\pipeline.log` `FAIL` lines; section 15 for H14 |
| 7 | Locked or retryable: another extraction or load is running, or a lock timed out | Re-run later |
| 8 | Reconciliation passed but `--record` could not record the quality run | Re-run `reconcile_warehouse --record` later |
| 9 | A report could not be exported | Check the report name and the log; the warehouse is unaffected |
| 10 | Internal error in the pipeline itself | Read the log; report it |

**Individual commands** (unchanged by Phase 11):

| Command | 0 | 1 | 2 | 3 | 4 | 5 | 6 |
|---|---|---|---|---|---|---|---|
| `check_connection` | OK | configuration | connect | schemas missing | database error | – | – |
| `verify_schema` | OK | configuration | connect | mismatch | database error | – | – |
| `init_db` | OK | configuration | connect | unexpected | – | – | – |
| `extract_stage` | `SUCCESS` / `SKIPPED` | configuration | connect | blocking check failed | unexpected | locked | – |
| `load_warehouse` | loaded / nothing / already loaded | configuration | connect | refused or blocking check | unexpected | retry later | – |
| `reconcile_warehouse` | passed | configuration | connect | a check failed | unexpected | – | passed, not recorded |
| `accept_quality_baseline` | accepted | configuration | connect | refused | unexpected | – | – |
| `run_report` | OK | configuration | connect | – | unexpected | invalid report or parameter | – |
| `backup` (Phase 11) | backup OK | configuration | – | dump or validation failed | unexpected | – | – |
| `verify_restore verify` (Phase 11) | verified | configuration / unsafe target | connect | backup missing, checksum or archive | target exists | restore failed | check or comparison failed (7 = unexpected) |
| `check_test_database` (Phase 11) | clean | configuration | connect | schema mismatch | findings to review | database error | – |

## 12. Failures and recovery

| Situation | What happened | Recovery |
|---|---|---|
| Extraction exit 3 (blocking) | The batch is `FAILED`; its staging rows were rolled back; the warehouse is unchanged | Read the batch's `FAIL` rows in `audit.dq_results` (and `audit.rejected_rows`); fix the file (never edit the pinned raw file); re-run |
| Extraction exit 4 | Unexpected error; nothing staged; the batch is `FAILED` if it could still be updated, otherwise the next run marks it `FAILED` as abandoned | Fix the cause (e.g. `init_db` for missing tables); re-run |
| Load exit 3 | Refused (order, status, orphaned `RUNNING` batch) or a blocking load check failed; the batch's changes were rolled back | `python -m src.etl.load_warehouse --list`; read `audit.load_check_results`; for an orphaned `RUNNING` batch run `extract_stage` once (it marks it `FAILED`) |
| Load exit 4 | Unexpected error, rolled back | Fix the cause; re-run |
| Reconciliation exit 3 | A check failed; nothing was changed | Read the `FAIL` line (counts and examples); H14: section 15 |
| Pipeline stopped at `extract` | Nothing was loaded; reconciliation did not run | As for the extraction, then re-run the pipeline |
| Pipeline stopped at `load` with exit 7 | The extracted batch is `SUCCESS` and stays pending | Re-run the pipeline later: the next run loads it (and any newer batch) in order |
| Interrupted run (PC shut down, Ctrl+C) | The open transaction was rolled back by PostgreSQL | Re-run; an abandoned `RUNNING` batch is marked `FAILED` by the next extraction |

Every stage is transactional per batch, so a failure never leaves half a batch in the warehouse.

## 13. LOCKED, FAILED, RETRY and REFUSED

| State | Where | Meaning | Action |
|---|---|---|---|
| `LOCKED` | extraction or load | Another extraction or load of the source holds the advisory lock (a load also blocks extraction) | Wait and re-run (pipeline exit 7, command exit 5) |
| `RETRY` | load | Lock timeout, deadlock or serialization failure; the batch was rolled back | Re-run (pipeline exit 7, command exit 5) |
| `FAILED` | batch or load | A blocking check failed or an unexpected error occurred; rolled back | Section 12 |
| `REFUSED` | load | The requested batch is not the next one, is not `SUCCESS`, belongs to another source, or an orphaned `RUNNING` batch exists | `load_warehouse --list`; load in order |

Locks are released when the holding connection closes, so a crashed process never leaves a lock behind.

## 14. `--force` and `--reprocess` safeguards

- `extract_stage --force` stages a file again although an identical file already succeeded. It creates a **new** batch (old batches stay); the loader then re-applies the same rows, which changes nothing in the facts. Use it only to re-run the checks on purpose. The pipeline never uses `--force`.
- `load_warehouse --reprocess --batch-id N` re-applies the **latest loaded** batch only (N must equal the watermark batch); it repairs drifted facts, and unchanged facts keep their lineage. Any other batch is refused (exit 3). The pipeline never reprocesses.
- Both are manual operations; take a backup first (section 17).

## 15. H14 trusted-baseline workflow

H14 compares a SHA-256 fingerprint of the whole warehouse with the source's latest trusted baseline in `audit.quality_baseline` ([etl_strategy.md](etl_strategy.md) §9.4). Until a baseline exists the outcome is `no_trusted_baseline` (a pass).

**Establishing the first production baseline (manual).** Neither the pipeline nor any scheduled task accepts a baseline. The first one is established deliberately:

1. Back up the database (section 17) and run `python -m src.etl.reconcile_warehouse --expect-baseline` (read-only). Every check must pass; note the H14 fingerprint (current production value: `7a170f6fd48c1e63894275d360371238e20b0ea044c0e7a1a006fd55d4562ac0`).
2. Record that passed run manually: `python -m src.etl.reconcile_warehouse --expect-baseline --record`. A passed run with a new state adds an `automatic` baseline (Phase 8 rule); check it with `SELECT * FROM audit.quality_baseline ORDER BY baseline_id DESC LIMIT 1;`.
3. From then on H14 reports `unchanged` or `loads_since_baseline`; `--record` may be added to scheduled pipeline runs.

**When H14 fails** (`changed_since_trusted_baseline`, `unresolved_detection` or `invariant_changed`): the warehouse changed outside a load. Investigate first (`changed_tables` in the log, `audit.v_quality_check_history`). Only if the change is legitimate, record the failed run and accept it explicitly:

```powershell
python -m src.etl.reconcile_warehouse --record                                  # exit 3, recorded as run N
python -m src.etl.accept_quality_baseline --run-id N --reason "why the change is legitimate"
python -m src.etl.reconcile_warehouse --record                                  # exit 0, H14 unchanged
```

Acceptance is refused unless run N is the latest recorded run, H14 was its only failure and the snapshot was read-only.

## 16. Quality recording is opt-in

- `reconcile_warehouse` and the pipeline write nothing unless `--record` is given.
- With `--record`, one `audit.quality_run` row is written for the completed run (passed or failed), plus an `automatic` baseline for a passed run with a new state (Phase 8 rule, section 15). The pipeline reports it in the summary (`quality_run=N automatic_baseline=M`).
- The pipeline never calls `accept_quality_baseline` and never accepts a failed H14 result.
- If recording fails after a passed reconciliation, the pipeline exits 8 (`reconcile_warehouse --record` exits 6); after a failed reconciliation it exits 6.

## 17. Backup

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\backup_database.ps1             # main database, Docker mode
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\backup_database.ps1 --keep 7 --container sales-warehouse-db
python -m src.database.backup --mode local --pg-bin "C:\Program Files\PostgreSQL\17\bin"    # local client tools instead of Docker
python -m src.database.backup --test                                                        # the test database
```

What happens:

1. **Evidence** (read-only, best effort): exact row count of every `warehouse`, `audit` and `staging` table, the H14 fingerprint and the KPI scorecard, read just before the dump and stored next to the backup as `<file>.json`. If it cannot be collected the backup continues with a warning (`--no-evidence` skips it).
2. **Dump:** `docker exec -e PGPASSWORD sales-warehouse-db pg_dump --no-password -U <user> -Fc -d <db>`, streamed into `backups\<db>_YYYYMMDD_HHMMSS.dump.partial`. The PostgreSQL 17 client tools of the server image are used, so nothing is installed on Windows. The password reaches `pg_dump` only through the `PGPASSWORD` environment variable, never on a command line, and is masked in all messages.
3. **Validation:** the file starts with the `PGDMP` signature and `pg_restore --list` reads it; its table of contents must contain the `warehouse.fact_sales` data.
4. **Checksum:** the file is renamed to `.dump`, its SHA-256 is written to `<file>.sha256` (`sha256sum` format, checkable with `Get-FileHash`) and verified against the file on disk.
5. **Retention:** only after steps 2–4 succeeded, valid backups of the same database beyond the newest 7 (`--keep`) are deleted with their sidecars. Valid means: the name matches `<db>_YYYYMMDD_HHMMSS.dump`, the `.sha256` exists and matches. Invalid backups, `.partial` leftovers and other files (such as `sales_warehouse_pre_phase5_20261227_104004.dump`) are never deleted; they are listed as warnings.

A failed or interrupted dump deletes only its own `.partial` file and never touches an existing backup; an existing backup name is never overwritten. `backups\` is git-ignored, so backups are never committed. Log: `logs\backup.log`.

## 18. Restore verification

A backup is proven only by restoring it. The restore always goes into a **new, separate `*_test` database**:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify_restore.ps1 verify --backup backups\sales_warehouse_20270101_023000.dump
python -m src.database.verify_restore verify --backup <file> --target sales_warehouse_restore_test
python -m src.database.verify_restore drop --target sales_warehouse_restore_test --confirm sales_warehouse_restore_test
```

`verify` stops at the first failure:

| # | Step | Guard |
|---|---|---|
| 1 | Target guard | Valid identifier ending with `_test`; not `DB_NAME`, not `TEST_DB_NAME`, not `postgres` or a template (default `sales_warehouse_restore_test`) |
| 2 | Checksum | The `.sha256` sidecar must exist and match, before any database access |
| 3 | Archive | `pg_restore --list` must read it |
| 4 | Target is new | An existing database is never overwritten (exit 4) |
| 5 | Restore | `pg_restore --no-owner --no-privileges --exit-on-error` into the new database; never `--clean` or `--create` |
| 6 | Checks | Schema verification, read-only reconciliation (H01–H14) and the KPI scorecard on the restored database |
| 7 | Comparison | Row count of every table, H14 fingerprint and KPI scorecard against the evidence recorded at backup time |

The summary lists every check as `PASS` or `FAIL`, e.g. `Restore verification VERIFIED: 11/11 checks passed`. The restored database is left in place for inspection, also after a failure. Removing it is the separate `drop` command, which repeats the name guard and requires `--confirm` with the exact name. Backups without a `.sha256` (such as the pre-Phase 5 backup) are refused.

## 19. Test database health and reset

**Health check (read-only, no cleanup):**

```powershell
python -m src.database.check_test_database
```

It reports schema problems, leftover test-source rows (`t5_…` batches, loads, watermarks, quality rows), `RUNNING` batches or loads, staging rows of other sources (for example from a manual run against the test database), the staging volume (large leftovers make the Phase 9 planner-estimate test less stable) and whether the real-file tests can run (file present and SHA-256 matching). Verdict: `CLEAN` (exit 0) or `REVIEW` (exit 4; the suite can still run). It never changes anything.

**Reset procedure** (manual, only for the test database, only when the health check or repeated test failures call for it):

1. Confirm the name: `TEST_DB_NAME` in `.env` ends with `_test` (e.g. `sales_warehouse_test`).
2. Confirm it is **not** the main database: it differs from `DB_NAME`.
3. Stop everything that uses it: no pytest run, no pipeline or command with `--test`.
4. Drop and recreate **only the test database**, for example through the container:
   ```powershell
   docker exec -it sales-warehouse-db psql -U <user> -d postgres -c "DROP DATABASE sales_warehouse_test;"
   ```
   Type the name by hand and read it twice; never run this with `sales_warehouse`.
5. `python -m src.database.init_db --test` (creates it again with every object).
6. `python -m src.database.verify_schema --test` (must pass).

The test fixtures clean up after themselves; a reset is needed only after interrupted runs or manual runs against the test database.

## 20. Running tests and ruff

```powershell
python -m pytest tests\unit                    # no database needed
python -m pytest                               # full suite: needs TEST_DB_* (name ending with _test)
python -m ruff check --select E,F,W,I,B,UP --line-length 120 .
python -m ruff check .                         # same rules, from pyproject.toml
git diff --check
```

- Integration tests run only against the `TEST_DB_*` database; the session refuses to start if the configuration is unsafe.
- Tests that need the real CSV are marked `needs_real_file`. They are **skipped only when the file is absent**, with a reason; a present but changed file is not skipped: its checksum test fails. All synthetic tests always run.
- Known limitation: the Phase 9 test `test_extraction_refreshes_statistics_inside_its_transaction_before_the_checks` asserts a planner estimate and can fail intermittently when the test database holds a lot of leftover staging data (section 19). It is deliberately left unchanged.

## 21. Continuous integration

`.github/workflows/ci.yml` runs on every push and pull request (and manually):

1. Ubuntu 24.04, Python 3.13, a throwaway `postgres:17` service container.
2. PostgreSQL 17 client tools from the PostgreSQL apt repository (for the restore tests).
3. `pip install -r requirements-dev.txt`.
4. A guard step: `TEST_DB_NAME` must end with `_test` and differ from `DB_NAME`.
5. `ruff check --select E,F,W,I,B,UP --line-length 120 .`
6. Command-line smoke tests without a database (`--help`, pipeline `--dry-run`).
7. Unit tests, then `init_db --test` and `verify_schema --test`, then the integration tests. The raw CSV is not in the repository, so the `needs_real_file` tests are skipped; everything else runs, including backup and restore through the service container.
8. The read-only test-database health check; logs are uploaded as an artifact on failure.

Only `TEST_DB_*` points at the service database; `DB_NAME` is set solely as the guards' reference and is never created or used. No repository secrets are needed: the service password exists only inside the job.

**Status badge:** after the repository is published, add `![CI](https://github.com/<owner>/<repository>/actions/workflows/ci.yml/badge.svg)` to the README with the real owner and repository name.
