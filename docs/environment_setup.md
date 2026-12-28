# Environment Setup

**Phase:** 2 – Environment & Database Setup
**Last verified:** 2026-12-24. Cloud: by Claude. Local Windows 11: by you (results reported back)

This guide has two separate parts:

- **[Part A – Cloud development environment](#part-a--cloud-development-environment)**: where the code was built and tested by Claude. Results there are **cloud results only**.
- **[Part B – Local Windows 11 setup](#part-b--local-windows-11-setup)**: the steps **you** run on your PC. ✅ **Completed and verified on Windows 11 on 2026-12-24** (see [Verified local configuration](#verified-local-configuration)).

---

## 1. Required Software

| Software | Version | Needed for | Notes |
|---|---|---|---|
| Python | **3.13** | All project code | Already installed on your PC (`py -3.13`) |
| PostgreSQL server | **15 or later** (17.12 verified locally; 16.16 verified in the cloud) | The warehouse | 14 reached end of community support on 12 Nov 2026. For a *new* install, 18.x is recommended. See [§3](#3-postgresql-options-windows) |
| Git | any 2.x | Version control | Already installed on your PC |
| `psql` client | optional | Running the `.sql` setup scripts directly | Not required: `python -m src.database.init_db` does the same job |
| Python packages | see [`requirements.txt`](../requirements.txt) | – | psycopg 3.3.11 (binary, bundles libpq 18.7), python-dotenv 1.2.4, pandas 3.1.2, pytest 9.2.0 |

`psycopg[binary]` includes its own PostgreSQL client library, so **no PostgreSQL client install is needed on Windows** for the Python code.

---

## Part A – Cloud Development Environment

Used by Claude to develop and test. It is completely separate from your PC; nothing here is copied to Windows except the source files.

| Item | Value (verified 2026-12-24) |
|---|---|
| OS | Linux (Ubuntu 24.04) |
| Python | 3.13.18, in a cloud-only virtual environment **outside** the project folder |
| Packages | Installed from `requirements.txt` exactly; `pip check`: no broken requirements |
| PostgreSQL | 16.16 (current minor of 16) on `127.0.0.1:5432`, `scram-sha-256` authentication |
| Login role | `dwh_cloud`: **not** a superuser, has `CREATEDB`; random password stored only in the cloud workspace |
| Databases | `sales_warehouse` (created with psql), `sales_warehouse_test` (created by the Python initialiser during tests) |

Cloud test results are recorded in [PROJECT_PROGRESS.md](../PROJECT_PROGRESS.md).

---

## Part B – Local Windows 11 Setup

> All commands are **Windows PowerShell**, run from `D:\postgres-sales-data-warehouse` unless stated otherwise.
> Nothing below installs anything until you choose to run it.

### Verified local configuration

This is the setup actually in use on your PC, reported on 2026-12-24 after running Part B. Claude cannot run commands on this machine, so these are **your** results.

| Item | Value |
|---|---|
| OS | Windows 11 |
| Python | 3.13.5, virtual environment `D:\postgres-sales-data-warehouse\.venv` |
| PostgreSQL | **17.12**, Docker container **`sales-warehouse-db`** (existing PostgreSQL 17 setup reused; Option A with version 17 instead of 18) |
| Databases | `sales_warehouse` (main), `sales_warehouse_test` (integration tests) |
| Schemas | `staging`, `warehouse`, `audit`: verified |
| Storage | Docker storage and all project files on the D drive |
| Configuration files | `.env` (project connection settings) and `.env.postgres` (container settings), both git-ignored by the `.env` / `.env.*` rules. Real values are not recorded in the docs |
| Git | Repository initialised in the project folder; initial commit `4bd43b9` |

| Local check | Result (reported) |
|---|---|
| `pip install -r requirements.txt` + `pip check` | ✅ passed |
| `pytest -m "not integration"` | ✅ 41/41 passed |
| Integration tests (`sales_warehouse_test`) | ✅ all passed |
| `python -m pytest -v` (combined) | ✅ passed |
| `python -m src.database.check_connection` | ✅ passed; 3/3 schemas present |
| Phase 3: tests, `init_db` and `verify_schema` | ✅ passed (Git commit `97dc117`) |
| Phase 4: `init_db --test` + `verify_schema --test` | ✅ PASSED (reported 2026-12-26, PostgreSQL 17.12) |
| Phase 4: `init_db` + `verify_schema` (main `sales_warehouse`) | ✅ PASSED |
| Phase 4: `python -m src.etl.extract_stage` (main, real CSV) | ✅ `SUCCESS`: 9,994 read, 9,994 staged, 9,994 valid, 0 rejected |
| Phase 4: same command again (identical file) | ✅ `SKIPPED` |
| Phase 4 audit fixes: `init_db --test` + `verify_schema --test` | ✅ PASSED (reported 2026-12-26; the main database was not re-initialised after the fixes) |
| Phase 4: full `pytest` suite | ✅ **389 passed** in 670.43 s (0:11:10) on `sales_warehouse_test`, Python 3.13.5, after the audit fixes (cloud: 373/373 twice before the fixes, 389/389 after them) |
| Phase 5: local verification | ✅ **Verified** (confirmed by you on 2026-12-28; no local test count was provided, so none is recorded; cloud: 602/602 twice) |
| Phase 5: backup before the first production load | ✅ `backups\sales_warehouse_pre_phase5_20261227_104004.dump` (1,384,532 bytes) on the D drive |
| Phase 5: first production load (main `sales_warehouse`, from `logs\load_warehouse.log`) | ✅ 2026-12-27: `--list` showed batch 1 `SUCCESS` (9,994 valid) not loaded; `load_warehouse` loaded batch 1 as load 1: **9,994 facts inserted**, L01–L10 all `PASS`; watermark batch 1, last order date 2017-12-30; a re-run reported *Nothing to load* |
| Phase 6: local verification | ✅ **Verified** (confirmed by you on 2026-12-28: full test suite passed, `verify_schema` passed on the main database, H01–H09 passed with every baseline figure matching, working tree clean after commit `3d73ed6`; no local test count was provided, so none is recorded). Log evidence: `logs\reconcile_warehouse.log` (2026-12-28 09:47, main database, `--expect-baseline`: H01–H09 `PASS`, read-only) |
| Phase 7: local verification | ✅ **Verified** (on 2026-12-28 you reported: `init_db --test` and `verify_schema --test` PASSED; full `pytest` suite 713 passed; the new regression test `test_view_watermark_matches_the_real_watermark_after_every_attempt` run separately, 1 passed (the 714-test suite was not run locally in one go); ruff PASSED; `git diff --check` no whitespace errors (only LF/CRLF warnings); on the main database `init_db` and `verify_schema` PASSED and `reconcile_warehouse --expect-baseline` H01–H09 all `PASS` with every original baseline figure matching). Cloud: 714/714, twice (§8). Phase 7 is not committed yet |

**Daily use with this setup:**

```powershell
cd D:\postgres-sales-data-warehouse
docker start sales-warehouse-db          # if it is not already running
.\.venv\Scripts\Activate.ps1
python -m src.database.check_connection  # expect: Connection check PASSED
python -m src.database.verify_schema     # expect: Schema verification PASSED + ETL objects PASSED + Load objects PASSED
python -m src.etl.extract_stage          # Phase 4: stage the raw CSV (an identical re-run is SKIPPED)
python -m src.etl.load_warehouse --list  # Phase 5: read-only status of batches, loads and the watermark
python -m src.etl.load_warehouse         # Phase 5: load pending SUCCESS batches (back up first, §6.2)
python -m src.etl.reconcile_warehouse    # Phase 6: read-only full-history reconciliation (§6.3)
# Phase 7: read-only incremental-load history (§6.4), e.g. in psql:
#   SELECT * FROM audit.v_incremental_load_audit ORDER BY batch_id, load_id;
# ... work ...
docker stop sales-warehouse-db           # optional, frees RAM
```

> Steps 0–9 below remain the reference for rebuilding the environment on another machine.

### 2. Step 0 – Read-only discovery (run first)

These commands only **read** information. They do not install, start, stop, create, delete or reconfigure anything.

> **Never run during discovery:** `docker run`, `docker start`/`stop`, `docker compose up`, `docker rm`, `docker volume rm`, any `prune`, `wsl --shutdown`/`--unregister`, or edits to `.wslconfig`.
> **Privacy:** plain `docker inspect` prints the container's environment, including `POSTGRES_PASSWORD`. The commands below filter that out. Remove any password before sharing output.

**Docker must be running for sections 1–4.** If `docker version` reports that it can't connect to the engine, open Docker Desktop from the Start menu and wait for "Engine running". Opening Docker Desktop changes no settings. It may, however, auto-start containers whose restart policy is `always` or `unless-stopped`.

#### 0.1 – Docker engine

```powershell
cd D:\postgres-sales-data-warehouse
docker version --format 'Client {{.Client.Version}} | Server {{.Server.Version}}'
docker context ls
```

#### 0.2 – PostgreSQL images (is PostgreSQL 17 available?)

```powershell
docker images --format 'table {{.Repository}}:{{.Tag}}\t{{.ID}}\t{{.Size}}\t{{.CreatedSince}}' | Select-String -Pattern 'REPOSITORY|postgres|postgis|pg'

# Exact PostgreSQL version baked into an image, WITHOUT running it.
# Replace postgres:17 with the REPOSITORY:TAG shown above.
docker image inspect postgres:17 --format '{{range .Config.Env}}{{println .}}{{end}}' | Select-String '^PG_MAJOR|^PG_VERSION|^PGDATA'
docker image inspect postgres:17 --format 'Volumes={{json .Config.Volumes}}'
```

#### 0.3 – PostgreSQL containers (does one exist? is it running?)

```powershell
docker ps -a --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'

# For each PostgreSQL container found, set its name once:
$pg = 'PUT-CONTAINER-NAME-HERE'

# Safe summary (no environment, so no password)
docker inspect $pg --format 'Image={{.Config.Image}} | State={{.State.Status}} | Started={{.State.StartedAt}} | Restart={{.HostConfig.RestartPolicy.Name}}'
docker inspect $pg --format 'Ports={{json .NetworkSettings.Ports}}'
docker inspect $pg --format '{{range .Mounts}}{{.Type}} | name={{.Name}} | source={{.Source}} | dest={{.Destination}}{{println}}{{end}}'

# Version / user / default DB variables only (POSTGRES_PASSWORD filtered out)
docker inspect $pg --format '{{range .Config.Env}}{{println .}}{{end}}' | Select-String '^PG_MAJOR|^PG_VERSION|^PGDATA|^POSTGRES_USER|^POSTGRES_DB'

# Last log lines (shows whether the database started cleanly)
docker logs --tail 15 $pg
```

**Only if the container is already running** (do not start it), run these read-only queries:

```powershell
# Use the POSTGRES_USER value from above if it is not 'postgres'
docker exec $pg psql -U postgres -tAc 'SELECT version();'
docker exec $pg psql -U postgres -tAc 'SELECT datname FROM pg_database ORDER BY 1;'
docker exec $pg psql -U postgres -tAc 'SHOW port;'
```

#### 0.4 – Docker resources and storage

```powershell
docker info --format 'Server={{.ServerVersion}} | CPUs={{.NCPU}} | MemoryBytes={{.MemTotal}} | Root={{.DockerRootDir}} | OS={{.OperatingSystem}}'
docker system df
docker volume ls

# Size of Docker's and WSL's virtual disks on D
Get-ChildItem D:\DockerDesktopData, D:\WSL -Recurse -Filter *.vhdx -ErrorAction SilentlyContinue |
  Select-Object FullName, @{n='SizeGB';e={[math]::Round($_.Length/1GB,2)}}
```

#### 0.5 – Port 5432/5433 listeners

```powershell
Get-NetTCPConnection -LocalPort 5432,5433 -State Listen -ErrorAction SilentlyContinue |
  Select-Object LocalAddress, LocalPort, OwningProcess,
    @{n='Process';e={(Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName}}
```

#### 0.6 – WSL (list and view only)

```powershell
wsl --list --verbose
wsl --status
if (Test-Path "$env:USERPROFILE\.wslconfig") { Get-Content "$env:USERPROFILE\.wslconfig" } else { 'No .wslconfig (WSL defaults in use)' }
```

#### 0.7 – Windows, Python and Git

```powershell
Get-CimInstance Win32_ComputerSystem | Select-Object @{n='TotalRAM_GB';e={[math]::Round($_.TotalPhysicalMemory/1GB,1)}}
Get-CimInstance Win32_OperatingSystem | Select-Object @{n='FreeRAM_GB';e={[math]::Round($_.FreePhysicalMemory/1MB,1)}}
Get-PSDrive C, D | Select-Object Name, @{n='UsedGB';e={[math]::Round($_.Used/1GB,1)}}, @{n='FreeGB';e={[math]::Round($_.Free/1GB,1)}}
Get-Service -Name *postgres* -ErrorAction SilentlyContinue
py -0p
git --version
```

**Please send me the output.** It tells us whether the existing PostgreSQL 17 can be reused, which would mean no installation.

### 3. PostgreSQL Options (Windows)

| | **A. Docker Desktop** | **B. Native, portable on D** | **C. WSL 2 Ubuntu** |
|---|---|---|---|
| Already installed | ✅ Docker Desktop (data disk already on `D:\DockerDesktopData`) | ❌ needs a download | ✅ Ubuntu (disk on `D:\WSL\Ubuntu`), but no PostgreSQL confirmed |
| New software | Only the `postgres:18-alpine` image | PostgreSQL binaries (zip, no installer) | `apt install postgresql` **inside** Ubuntu |
| Data location | Docker volume inside Docker's disk on D | Any D folder you choose | Inside the Ubuntu disk on D |
| C-drive impact | None new | None (no installer, no service) | None new |
| RAM use | **Highest**: Docker Desktop runs a Linux VM | **Lowest**: one PostgreSQL process | Medium: the WSL VM runs |
| Setup effort | **Lowest**: one command | Medium: a few commands | Medium |
| Changes Docker/WSL? | Adds a container and volume only (no settings change) | No | Changes the Ubuntu distro's packages |
| Easy to remove | ✅ `docker rm` + `docker volume rm` | ✅ delete the folder | ⚠️ `apt remove` inside Ubuntu |

#### Recommendation

1. **Run Step 0 first.** If it finds an existing PostgreSQL **15+** (a container, service or WSL server), **reuse it**. That needs no installation. *(This is what happened on your PC: the existing PostgreSQL 17.12 container was reused.)*
2. Otherwise use **Option A (Docker)**. It is the simplest: Docker Desktop is already installed, its storage is already on D, it is one command, and it is cleanly removable. Stop the container (and Docker Desktop) when you're not working to free RAM.
3. If Docker Desktop makes your PC too slow, use **Option B (native portable)**. It uses the least RAM.
4. Option C is not recommended: it modifies your WSL distro and offers no advantage over A or B here.

**Nothing will be installed without your approval.** Tell me which option you choose.

#### Option A – Docker Desktop (recommended if no existing server)

```powershell
# 1. Choose a password without it being saved in PowerShell history
$secure = Read-Host "Choose a PostgreSQL password" -AsSecureString
$plain  = [System.Net.NetworkCredential]::new('', $secure).Password

# 2. Create and start the container (localhost-only port binding)
docker run -d --name sales-warehouse-pg `
  -e POSTGRES_PASSWORD=$plain `
  -p 127.0.0.1:5432:5432 `
  -v sales_warehouse_pgdata:/var/lib/postgresql `
  postgres:18-alpine

Remove-Variable plain, secure

# 3. Check it is running
docker ps --filter name=sales-warehouse-pg
docker exec sales-warehouse-pg psql -U postgres -c "SELECT version();"
```

- **Volume path:** from PostgreSQL 18, the official image expects the volume at `/var/lib/postgresql`, **not** `/var/lib/postgresql/data` as in older guides.
- **Daily use:** `docker start sales-warehouse-pg` / `docker stop sales-warehouse-pg`
- **Port already in use?** Use `-p 127.0.0.1:5433:5432` and set `DB_PORT=5433` in `.env`.
- The password is visible to anyone who can run `docker inspect` on your PC. That is acceptable for local development only.

#### Option B – Native portable PostgreSQL on D (lowest RAM)

1. Download the **Windows x86-64 binaries zip** for PostgreSQL 18 from EDB's "Download PostgreSQL Binaries" page (linked from <https://www.postgresql.org/download/windows/>).
2. Extract it so that `D:\PostgreSQL\18\pgsql\bin\postgres.exe` exists.
3. Initialise and start the server:

```powershell
$pg = "D:\PostgreSQL\18\pgsql\bin"
New-Item -ItemType Directory -Force D:\PostgreSQL\18\data, D:\PostgreSQL\18\logs | Out-Null

# Creates the data directory; asks you for the 'postgres' superuser password
& "$pg\initdb.exe" -D D:\PostgreSQL\18\data -U postgres -E UTF8 -A scram-sha-256 --pwprompt

# Start / stop (no Windows service is installed)
& "$pg\pg_ctl.exe" -D D:\PostgreSQL\18\data -l D:\PostgreSQL\18\logs\postgresql.log start
& "$pg\pg_ctl.exe" -D D:\PostgreSQL\18\data stop
```

By default the server listens on `localhost:5432` only.

#### Option C – WSL 2 Ubuntu (not recommended)

Inside Ubuntu: `sudo apt update && sudo apt install postgresql`, then set a password for the `postgres` role. WSL 2 forwards `localhost:5432` to Windows by default. This **modifies your WSL distro**, so it needs your explicit approval.

### 4. Python Environment

```powershell
cd D:\postgres-sales-data-warehouse

# Keep pip's download cache on D (current session only; nothing system-wide changes)
$env:PIP_CACHE_DIR = "D:\postgres-sales-data-warehouse\.pip-cache"

# Create the virtual environment inside the project
py -3.13 -m venv .venv

# Activate it. If scripts are blocked, allow them for THIS window only:
#   Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
pip install -r requirements.txt

# Verify
python --version            # expect 3.13.x
pip check                   # expect "No broken requirements found."
python -c "import psycopg, dotenv, pandas, pytest; print('imports OK, libpq', psycopg.pq.version())"
```

`.venv\` and `.pip-cache\` are git-ignored. Do **not** copy a virtual environment from another machine; always create it on this PC.

**Compatibility check done:** Windows `cp313-win_amd64` wheels exist for every pinned package (download test in the cloud), so no compiler is needed.

### 5. Environment Variables (`.env`)

```powershell
Copy-Item .env.example .env
notepad .env
```

Fill in the values for your server (Option A or B: `DB_USER=postgres` and the password you chose).

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `DB_HOST` | ✅ | – | Server host, e.g. `localhost` |
| `DB_PORT` | ✅ | – | Usually `5432` |
| `DB_NAME` | ✅ | – | `sales_warehouse` |
| `DB_USER` | ✅ | – | Login role |
| `DB_PASSWORD` | – | empty | Leave empty only for password-less setups |
| `DB_SSLMODE` | – | `prefer` | `disable` is fine for a localhost-only server |
| `DB_CONNECT_TIMEOUT` | – | `10` | Seconds to wait when connecting (1–300) |
| `DB_STATEMENT_TIMEOUT_MS` | – | `0` | Per-statement limit; `0` = none |
| `DB_APPLICATION_NAME` | – | `sales_warehouse` | Shown in `pg_stat_activity` |
| `DB_MAINTENANCE_DB` | – | `postgres` | Used only to create `DB_NAME` if it is missing |
| `LOG_LEVEL` | – | `INFO` | `DEBUG` / `INFO` / `WARNING` / `ERROR` / `CRITICAL` |
| `TEST_DB_*` | – | – | Same keys for the **test** database; `TEST_DB_NAME` must end with `_test` |

Rules: `.env` is git-ignored and `.env.example` is tracked. Real environment variables override `.env`. Missing required values stop the program with a message that lists every missing variable.

### 6. Database Creation, Schemas and Star Schema

Both methods are **safe to run repeatedly**. They create only what is missing and never drop, truncate or delete anything.

**Method 1 – Python (no psql needed, recommended):**

```powershell
python -m src.database.init_db
```

This creates the `sales_warehouse` database (UTF-8) if it is missing, runs `sql/setup/02_create_schemas.sql`, then (since Phase 3) every `sql/ddl/warehouse/NN_*.sql` script in order (star schema tables, Unknown members, date dimension and, since Phase 6, the view `warehouse.v_fact_sales_measures`), then (since Phase 4) the six audit and staging scripts in this fixed order: `audit/01_batch_log`, `staging/01_stg_sales_raw`, `staging/02_v_stg_sales_raw_fields`, `staging/03_stg_sales_clean`, `audit/02_rejected_rows`, `audit/03_dq_results`, and then (since Phase 5) the load scripts: `load/01_load_log`, `load/02_load_check_results`, `load/03_watermark`, `load/04_fact_sales_batch_fk` and (since Phase 7) `load/05_v_incremental_load_audit`. Upgrading an existing database only adds the new objects; existing tables and data are not changed. The foreign key on `fact_sales.batch_id` is added `NOT VALID` and then validated, which fails only if a fact references a batch that does not exist (none can, as nothing has loaded facts before Phase 5).

| Option | Effect |
|---|---|
| `--test` | Target the test database (`TEST_DB_*` settings) instead of `DB_*` |
| `--schemas-only` | Phase 2 behaviour: schemas only, no warehouse, staging or audit tables |
| `--skip-create-database` | Do not create the database (it must already exist) |

**Method 2 – psql** (for example, the `psql` inside the Docker container):

```powershell
# Option A container: pipe the scripts in through docker exec
Get-Content sql\setup\01_create_database.sql | docker exec -i sales-warehouse-pg psql -U postgres -d postgres -v ON_ERROR_STOP=1
Get-Content sql\setup\02_create_schemas.sql  | docker exec -i sales-warehouse-pg psql -U postgres -d sales_warehouse -v ON_ERROR_STOP=1

# Option B native: use the bundled psql
& D:\PostgreSQL\18\pgsql\bin\psql.exe -h localhost -U postgres -d postgres -v ON_ERROR_STOP=1 -f sql\setup\01_create_database.sql
& D:\PostgreSQL\18\pgsql\bin\psql.exe -h localhost -U postgres -d sales_warehouse -v ON_ERROR_STOP=1 -f sql\setup\02_create_schemas.sql

# Phase 3 warehouse DDL, in order (your container is sales-warehouse-db)
Get-ChildItem sql\ddl\warehouse\*.sql | Sort-Object Name | ForEach-Object {
  Get-Content $_.FullName | docker exec -i sales-warehouse-db psql -U postgres -d sales_warehouse -v ON_ERROR_STOP=1
}

# Phase 4 audit and staging DDL: this exact order (foreign keys depend on it)
'audit\01_batch_log.sql','staging\01_stg_sales_raw.sql','staging\02_v_stg_sales_raw_fields.sql',
'staging\03_stg_sales_clean.sql','audit\02_rejected_rows.sql','audit\03_dq_results.sql' | ForEach-Object {
  Get-Content "sql\ddl\$_" | docker exec -i sales-warehouse-db psql -U postgres -d sales_warehouse -v ON_ERROR_STOP=1
}

# Phase 5 load DDL, after the Phase 4 scripts, in this order
'load\01_load_log.sql','load\02_load_check_results.sql','load\03_watermark.sql','load\04_fact_sales_batch_fk.sql' | ForEach-Object {
  Get-Content "sql\ddl\$_" | docker exec -i sales-warehouse-db psql -U postgres -d sales_warehouse -v ON_ERROR_STOP=1
}
```

| Script | Creates | Re-run behaviour |
|---|---|---|
| `sql/setup/01_create_database.sql` | Database `sales_warehouse` (or `-v db_name=...`) | Skipped if it exists (`WHERE NOT EXISTS` + `\gexec`) |
| `sql/setup/02_create_schemas.sql` | Schemas `staging`, `warehouse`, `audit`, with descriptions | `CREATE SCHEMA IF NOT EXISTS`; comments are overwritten |
| `sql/ddl/warehouse/01_dim_date.sql` … `05_dim_ship_mode.sql` | The five dimension tables, constraints, comments | `CREATE TABLE IF NOT EXISTS` |
| `sql/ddl/warehouse/06_fact_sales.sql` | `fact_sales`, 6 foreign keys, checks, generated measures, 7 indexes | `CREATE TABLE` / `CREATE INDEX IF NOT EXISTS` |
| `sql/ddl/warehouse/07_seed_unknown_members.sql` | Key `-1` Unknown member in the four non-date dimensions | `ON CONFLICT DO NOTHING` |
| `sql/ddl/warehouse/08_populate_dim_date.sql` | 1,826 dates, 2014-01-01 → 2018-12-31 | `ON CONFLICT (date_key) DO NOTHING` |
| `sql/ddl/audit/*.sql`, `sql/ddl/staging/*.sql` (Phase 4) | `batch_log`, `rejected_rows`, `dq_results`, `stg_sales_raw`, `stg_sales_clean`, the typed view and 3 parse functions | `CREATE TABLE/INDEX IF NOT EXISTS`, `CREATE OR REPLACE VIEW/FUNCTION` |
| `sql/ddl/load/*.sql` (Phase 5) | `load_log`, `load_check_results`, `watermark`, FK `fk_fact_sales_batch` | `CREATE TABLE/INDEX IF NOT EXISTS`; the FK is added only if missing, then validated (no-op when valid) |

**Minimum PostgreSQL version from Phase 4: 15** (`UNIQUE NULLS NOT DISTINCT` on `audit.rejected_rows`). Your 17.12 qualifies.

#### 6.1 Extraction and staging (Phase 4)

```powershell
python -m src.etl.extract_stage --dry-run   # file checks F01-F07 only; no database access
python -m src.etl.extract_stage             # stage data\raw\superstore_raw.csv into sales_warehouse
python -m src.etl.extract_stage             # run again: SKIPPED (identical file already loaded), exit 0
python -m src.etl.extract_stage --test      # same, against sales_warehouse_test
```

| Option | Effect |
|---|---|
| `--file PATH` | Another CSV in the same 21-column format (default `data\raw\superstore_raw.csv`) |
| `--force` | Load a file again even if an identical one already succeeded (creates a new batch; old batches stay) |
| `--dry-run` | F01–F07 only, no database |
| `--test` | Use `TEST_DB_*` settings |
| `--log-file PATH` | Log file (default `logs\extract_stage.log`) |

| Exit code | Meaning |
|---|---|
| 0 | `SUCCESS`, or `SKIPPED` because the identical file already loaded |
| 1 | Configuration error (including an invalid `ETL_MAX_REJECT_PCT`) |
| 2 | Could not connect |
| 3 | A blocking check failed; the batch is `FAILED` and nothing was staged |
| 4 | Unexpected runtime or database error (also before a batch exists, e.g. audit tables missing). Nothing was staged; an existing batch is marked `FAILED` whenever it can still be updated (otherwise the next run marks it `FAILED` as abandoned). Set `LOG_LEVEL=DEBUG` to log the full traceback |
| 5 | Another extraction is running; nothing was written |

The source file is only read, never changed. Nothing is written to the `warehouse` schema. Results: `audit.batch_log`, `audit.dq_results`, `audit.rejected_rows`. `ETL_MAX_REJECT_PCT` (default 5) sets the B03 threshold. Since Phase 5, exit code 5 can also mean that a **warehouse load** is running (the loader holds the extraction key in shared mode); retry when it has finished.

#### 6.2 Warehouse load (Phase 5)

```powershell
python -m src.etl.load_warehouse --list                    # read-only: batches, their loads, the watermark
python -m src.etl.load_warehouse                           # load every pending SUCCESS batch, in batch order
python -m src.etl.load_warehouse                           # run again: nothing to load, exit 0
python -m src.etl.load_warehouse --batch-id 7              # load batch 7 only if it is the next one
python -m src.etl.load_warehouse --reprocess --batch-id 7  # re-apply the latest loaded batch (7)
python -m src.etl.load_warehouse --test                    # same, against sales_warehouse_test
```

| Option | Effect |
|---|---|
| `--batch-id N` | Load exactly batch N. Refused (exit 3) unless N is the lowest pending batch; exit 0 if it is already loaded |
| `--reprocess` | With `--batch-id N`: re-apply the latest loaded batch (N must equal the watermark batch). Repairs drifted facts; unchanged facts keep their lineage |
| `--list` | Read-only status; takes no locks; cannot be combined with the options above |
| `--test` | Use `TEST_DB_*` settings |
| `--log-file PATH` | Log file (default `logs\load_warehouse.log`) |

| Exit code | Meaning |
|---|---|
| 0 | Loaded, nothing to load, or the requested batch is already loaded |
| 1 | Configuration error (including an invalid `ETL_LOOKBACK_DAYS`, `--reprocess` without `--batch-id`, a bad `--batch-id`) |
| 2 | Could not connect |
| 3 | Refused (batch order, status, source, anomaly, orphaned `RUNNING` batch) or a blocking load check failed; the batch's changes were rolled back and the load is `FAILED` |
| 4 | Unexpected error (including a statement timeout); changes rolled back, the load is `FAILED` when it can still be updated |
| 5 | Retry later: another load or an extraction is running, or a lock timeout, deadlock or serialization failure |

Results: `warehouse.*` (dimensions and `fact_sales`), `audit.load_log`, `audit.load_check_results`, `audit.watermark`. `ETL_LOOKBACK_DAYS` (integer 0–3650, default 7) sets the late-arriving threshold (check L08, warning). Rules: [etl_strategy.md](etl_strategy.md) §5–§7 and §9.2.

**Expected result of the first load of the real file** (cloud): 9,994 facts inserted; 793 customers, 1,894 products, 632 locations and 4 ship modes added (794 / 1,895 / 633 / 5 rows with the Unknown members); sales 2,297,200.8603, profit 286,397.0217, quantity 37,873, 5,009 orders; all 10 checks `PASS`; watermark `last_order_date` 2017-12-30.

**Before the first production load: back up the main database to the D drive.** The load commits into `sales_warehouse`; a backup lets you return to the pre-load state.

```powershell
New-Item -ItemType Directory -Force D:\postgres-sales-data-warehouse\backups | Out-Null
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$name  = "sales_warehouse_pre_phase5_$stamp.dump"
docker exec sales-warehouse-db pg_dump -U postgres -d sales_warehouse -Fc -f /tmp/$name
docker exec sales-warehouse-db pg_restore --list /tmp/$name | Select-Object -First 15   # readable? (changes nothing)
docker cp sales-warehouse-db:/tmp/$name D:\postgres-sales-data-warehouse\backups\$name
docker exec sales-warehouse-db rm /tmp/$name                                            # the temporary copy only
Get-Item D:\postgres-sales-data-warehouse\backups\$name                                  # size > 0
```

The dump file stays on the D drive (`backups\`, git-ignored). Restoring it would replace the database contents, so treat a restore as a separate, deliberate decision.

#### 6.3 Full-history reconciliation (Phase 6)

Read-only: it writes nothing, takes no lock that a load or extraction uses, and can run at any time, also while a load is running (it then sees the state before that load commits).

```powershell
python -m src.etl.reconcile_warehouse                    # main database: all checks H01-H08
python -m src.etl.reconcile_warehouse --expect-baseline  # also H09: totals = business_requirements.md section 4
python -m src.etl.reconcile_warehouse --test             # same, against sales_warehouse_test
```

| Exit code | Meaning |
|---|---|
| 0 | All checks passed |
| 1 | Configuration error |
| 2 | Could not connect |
| 3 | A check failed (missing or extra facts, wrong values, wrong lineage, a stale fact, a broken reference, a broken identity or, with `--expect-baseline`, a baseline difference); see the details in the log |
| 4 | Unexpected error, for example the load tables are missing (run `init_db` first) |

**Expected result on your main database** (it holds exactly the full raw file): with `--expect-baseline`, H01–H09 all `PASS`; H08 shows 9,994 facts, 5,009 orders, sales 2,297,200.8603, profit 286,397.0217, quantity 37,873, gross 2,863,935.04, discount 566,734.1797, cost 2,010,803.8386, average order value 458.61. On the test database use it without `--expect-baseline`. Log file: `logs\reconcile_warehouse.log`. Checks: [etl_strategy.md](etl_strategy.md) §9.3.

Phase 6 also adds the view `warehouse.v_fact_sales_measures` (unit prices, nothing stored). `python -m src.database.init_db` creates it; existing tables and data are not changed.

#### 6.4 Incremental-load history (Phase 7)

Phase 7 adds the read-only view `audit.v_incremental_load_audit` (one row per batch and load attempt; columns in [data_model.md](data_model.md) §8.8). `python -m src.database.init_db` (or `--test`) creates it; existing tables and data are not changed and no audit row is rewritten. Query it from psql or any SQL client, for example:

```sql
SELECT batch_id, extraction_status, load_id, load_status, load_started_at, load_finished_at,
       facts_inserted, facts_updated, facts_unchanged, failed_check_codes, warning_check_codes,
       watermark_advanced, previous_watermark_batch_id, new_watermark_batch_id, new_last_order_date
FROM audit.v_incremental_load_audit
WHERE source_name = 'superstore'
ORDER BY batch_id, load_id;
```

On your main database the load of 2026-12-27 (load 1) was finalised before Phase 7, so its `load_finished_at` is empty (the stored value is earlier than `started_at`); every load after Phase 7 shows its completion time, and `started_at ≤ watermark.updated_at ≤ finished_at` holds for it. Change detection and its limits (deletions are not detected): [etl_strategy.md](etl_strategy.md) §7.3.

**Known limitation:** `CREATE TABLE IF NOT EXISTS` does not change an existing table whose definition differs. `verify_schema` (§7.1) detects such drift. Future structural changes will ship as new numbered `ALTER` scripts.

### 7. Connectivity Check

```powershell
python -m src.database.check_connection
```

It loads `.env`, connects, runs `SELECT version();` and `SELECT current_database();`, checks the three schemas, and closes the connection. The password is never printed.

| Exit code | Meaning |
|---|---|
| 0 | Connected; all schemas present (`Connection check PASSED`) |
| 1 | Configuration error (missing or invalid setting) |
| 2 | Could not connect (with a hint: server down, wrong password, missing database, …) |
| 3 | Connected, but schemas are missing. Run `init_db` |
| 4 | Unexpected database error during the checks |

`echo $LASTEXITCODE` shows the code after the command finishes.

#### 7.1 Schema verification (Phase 3, extended in Phases 4, 5, 6 and 7)

```powershell
python -m src.database.verify_schema          # main database
python -m src.database.verify_schema --test   # test database
```

Read-only. It compares the live `warehouse` schema with `src/database/schema_spec.py`:
- all 6 tables, and every column's type, nullability, identity, generated and default setting;
- the 37 primary/unique/check constraints, 6 foreign keys and 7 secondary indexes;
- (Phase 6) the view `warehouse.v_fact_sales_measures` and its columns (the warehouse line then ends with `1 view(s)`);
- exactly one Unknown member per non-date dimension;
- 1,826 contiguous `dim_date` rows;
- (Phase 4) the 5 audit/staging tables with 33 constraints, 4 foreign keys and their indexes, the view `staging.v_stg_sales_raw_fields` and the 3 parse functions (`ETL objects PASSED`);
- (Phase 5) the 3 load tables with 15 constraints, 5 foreign keys (including the validated `fk_fact_sales_batch`) and 2 indexes (`Load objects PASSED`);
- (Phase 7) the view `audit.v_incremental_load_audit` and its columns (the load line then ends with `1 view(s)`).

It then prints the row count per table.

| Exit code | Meaning |
|---|---|
| 0 | `Schema verification PASSED` |
| 1 | Configuration error |
| 2 | Could not connect |
| 3 | Differences found (each logged as `MISMATCH: …`) |
| 4 | Unexpected database error |

### 8. Testing

```powershell
# Unit tests only: no database needed
pytest -m "not integration"

# Full suite: first add a dedicated TEST database to .env
#   TEST_DB_HOST=localhost
#   TEST_DB_PORT=5432
#   TEST_DB_NAME=sales_warehouse_test
#   TEST_DB_USER=postgres
#   TEST_DB_PASSWORD=<your password>
pytest -v
```

- Integration tests are **skipped** unless `TEST_DB_NAME` is set.
- They **refuse to run** if `TEST_DB_NAME` does not end in `_test`, so they can never touch `sales_warehouse`.
- They create the test database, schemas, warehouse, staging and audit tables if missing, and never drop anything.
- Row-level tests (constraint and generated-column behaviour) run inside transactions that are **rolled back**, so the test database keeps only the seed data.
- Phase 4 extraction tests must commit. Every batch they create is recorded the moment its `RUNNING` row exists, and at the end of the session `tests/integration/cleanup.py` removes **only those batches** (and, since Phase 5, their load rows and facts first), after three checks: the configured name ends with `_test`, it is not `DB_NAME`, and the live `current_database()` ends with `_test`. This is the only code in the project that removes rows; it is never used by `src/`.
- Phase 7 test T7 splits the real raw file into 14 batch files inside the test's own temporary folder (only read from `data\raw\`; nothing is added to the repository).
- Phase 5 load tests use a unique source name per test (`t5_…`) and, behind the same three checks, remove after each test the loads, facts and test-source watermarks they created, plus dimension rows created during the test that no fact references (never the Unknown members). Concurrency tests use threads and `pg_terminate_backend` on their own connections.
- Temporary test files go to `.pytest_tmp\` inside the project (git-ignored), not to the C drive.
- The full extraction tests need `data\raw\superstore_raw.csv`; without it those tests are skipped.

**Expected counts (Phase 7; cloud verification on 2026-12-28):**

| Command | Expected result |
|---|---|
| `pytest -m "not integration"` | 517 passed, 197 deselected |
| `pytest -v` without `TEST_DB_NAME` | 518 passed, 196 skipped (one integration-folder test needs no database) |
| `pytest -v` with `TEST_DB_NAME=sales_warehouse_test` | **714 passed** (1–4 minutes in the cloud; expect longer on your PC) |

On your PC (reported on 2026-12-28) the full suite gave **713 passed**, and `test_view_watermark_matches_the_real_watermark_after_every_attempt`, run separately, gave **1 passed**. The full 714-test suite has not been run locally in one go.

### 9. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `py -3.13` not found | Python launcher missing a version | `py -0p` to list versions; install 3.13 only with approval |
| `Activate.ps1 cannot be loaded because running scripts is disabled` | PowerShell execution policy | `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` (this window only), or call `.\.venv\Scripts\python.exe` directly |
| `Missing required database setting(s): …` | `.env` missing or incomplete | `Copy-Item .env.example .env` and fill it in |
| `Connection refused` / `Is the server running` | Server not started or wrong port | `docker start sales-warehouse-pg` or `pg_ctl … start`; check `DB_PORT` |
| `password authentication failed` | Wrong `DB_USER` or `DB_PASSWORD` | Correct `.env` |
| `database "sales_warehouse" does not exist` | Not created yet | `python -m src.database.init_db` |
| `timeout expired` | Host unreachable or firewall | Check `DB_HOST`; raise `DB_CONNECT_TIMEOUT` |
| SSL errors | Server without SSL plus a strict `DB_SSLMODE` | Use `DB_SSLMODE=prefer` or `disable` for localhost |
| Port 5432 already in use | Another PostgreSQL is running | Reuse it, or map Docker to 5433 and set `DB_PORT=5433` |
| Docker volume error mentioning `/var/lib/postgresql/data` | PostgreSQL 18 image layout change | Mount the volume at `/var/lib/postgresql` |
| `Workspace unavailable … needs up to 17 GB` (Claude's local shell) | Low free disk space for Claude's desktop shell | Not needed: you run Part B yourself and share the output |
| Integration tests all skipped | `TEST_DB_NAME` not set | Add the `TEST_DB_*` lines to `.env` |
| `Refusing to run integration tests` | `TEST_DB_NAME` doesn't end in `_test` | Use `sales_warehouse_test` |
| `verify_schema` reports `missing table warehouse.…` | Phase 3 DDL not applied yet | `python -m src.database.init_db` (or `--test` for the test database) |
| `verify_schema` reports `missing table audit.…` / `staging.…` | Phase 4 DDL not applied yet | `python -m src.database.init_db` (or `--test`) |
| `extract_stage` exits 3 with `F02 …` | `superstore_raw.csv.sha256` does not match the file (file changed or wrong copy) | Restore the original file; never edit the raw CSV |
| `extract_stage` exits 3 with `F01 … cannot be read` | The CSV may be locked by another program (for example open in Excel) | Close it **without saving**, then re-run |
| `extract_stage` exits 5 | Another extraction is running, **or a warehouse load is running** (Phase 5), or a session still holds the lock | Wait for it to finish; the lock is released when its connection closes |
| `load_warehouse` exits 5 | Another load or an extraction is running, or a lock timed out | Wait and re-run; nothing was committed for the batch in progress |
| `load_warehouse` exits 3 with `is still RUNNING … orphaned` | An extraction ended without finishing its batch | Run `python -m src.etl.extract_stage` (it marks abandoned batches `FAILED`; an identical file is then `SKIPPED`), then re-run the load |
| `load_warehouse` exits 3 with `is not next` | `--batch-id` named a batch that is not the lowest pending one | Load the earlier batch first, or run without `--batch-id` |
| `load_warehouse` exits 3 with `Blocking load check(s) failed: L0x …` | The batch failed a load check; nothing was committed | Inspect `audit.load_check_results` for that load (`details` has examples), fix the cause, re-run |
| `load_warehouse` exits 1 with `ETL_LOOKBACK_DAYS …` | Not a whole number from 0 to 3650 | Fix `.env` |
| `reconcile_warehouse` exits 3 | A reconciliation check failed | Read the `FAIL` line in `logs\reconcile_warehouse.log` (counts and example Row IDs); nothing was changed |
| `reconcile_warehouse --expect-baseline` fails only H09 on the test database | The test database does not hold the full raw file | Expected: use `--expect-baseline` only on a warehouse that holds exactly the full file |
| `reconcile_warehouse` exits 4 with `UndefinedTable` | Phase 5 DDL not applied | `python -m src.database.init_db` (or `--test`) |
| `verify_schema` reports `missing view warehouse.v_fact_sales_measures` | Phase 6 DDL not applied yet | `python -m src.database.init_db` (or `--test`) |
| `verify_schema` reports `missing view audit.v_incremental_load_audit` | Phase 7 DDL not applied yet | `python -m src.database.init_db` (or `--test`) |
| `load_finished_at` is empty in `audit.v_incremental_load_audit` for an old successful load | The load was finalised before Phase 7, when the stored completion time was the transaction start | Expected; the raw value stays in `audit.load_log`. New loads show their completion time |
| `verify_schema` reports `missing table audit.load_log` / `watermark` | Phase 5 DDL not applied yet | `python -m src.database.init_db` (or `--test`) |
| `extract_stage` exits 4 with `UndefinedTable … audit.batch_log` | Phase 4 DDL not applied to this database | `python -m src.database.init_db` (or `--test`), then `verify_schema` |
| `verify_schema` reports a type or constraint `MISMATCH` on an existing table | Table was created earlier with a different definition (`IF NOT EXISTS` doesn't alter it) | Report the output; a numbered `ALTER` script is the fix, never a manual drop |
| `cannot insert a non-DEFAULT value into column …` | Writing to an identity key or a generated measure | Omit that column; PostgreSQL fills it |

### 10. What to Send Back After Running Part B

1. The Step 0 discovery output
2. The output of `pip check` and the import check
3. The output of `python -m src.database.check_connection` and its exit code
4. The `pytest -v` summary line

Only after that will local results be recorded as passed in `PROJECT_PROGRESS.md`.
