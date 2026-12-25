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

**Daily use with this setup:**

```powershell
cd D:\postgres-sales-data-warehouse
docker start sales-warehouse-db          # if it is not already running
.\.venv\Scripts\Activate.ps1
python -m src.database.check_connection  # expect: Connection check PASSED
python -m src.database.verify_schema     # expect: Schema verification PASSED (after Phase 3)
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

This creates the `sales_warehouse` database (UTF-8) if it is missing, runs `sql/setup/02_create_schemas.sql`, and then (since Phase 3) runs every `sql/ddl/warehouse/NN_*.sql` script in order: the star schema tables, Unknown members and the date dimension.

| Option | Effect |
|---|---|
| `--test` | Target the test database (`TEST_DB_*` settings) instead of `DB_*` |
| `--schemas-only` | Phase 2 behaviour: schemas only, no warehouse tables |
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
```

| Script | Creates | Re-run behaviour |
|---|---|---|
| `sql/setup/01_create_database.sql` | Database `sales_warehouse` (or `-v db_name=...`) | Skipped if it exists (`WHERE NOT EXISTS` + `\gexec`) |
| `sql/setup/02_create_schemas.sql` | Schemas `staging`, `warehouse`, `audit`, with descriptions | `CREATE SCHEMA IF NOT EXISTS`; comments are overwritten |
| `sql/ddl/warehouse/01_dim_date.sql` … `05_dim_ship_mode.sql` | The five dimension tables, constraints, comments | `CREATE TABLE IF NOT EXISTS` |
| `sql/ddl/warehouse/06_fact_sales.sql` | `fact_sales`, 6 foreign keys, checks, generated measures, 7 indexes | `CREATE TABLE` / `CREATE INDEX IF NOT EXISTS` |
| `sql/ddl/warehouse/07_seed_unknown_members.sql` | Key `-1` Unknown member in the four non-date dimensions | `ON CONFLICT DO NOTHING` |
| `sql/ddl/warehouse/08_populate_dim_date.sql` | 1,826 dates, 2014-01-01 → 2018-12-31 | `ON CONFLICT (date_key) DO NOTHING` |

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

#### 7.1 Schema verification (Phase 3)

```powershell
python -m src.database.verify_schema          # main database
python -m src.database.verify_schema --test   # test database
```

Read-only. It compares the live `warehouse` schema with `src/database/schema_spec.py`:
- all 6 tables, and every column's type, nullability, identity, generated and default setting;
- the 37 primary/unique/check constraints, 6 foreign keys and 7 secondary indexes;
- exactly one Unknown member per non-date dimension;
- 1,826 contiguous `dim_date` rows.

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
- They create the test database, schemas and warehouse tables if missing, and never drop anything.
- Row-level tests (constraint and generated-column behaviour) run inside transactions that are **rolled back**, so the test database keeps only the seed data.

**Expected counts (Phase 3, as of cloud verification):**

| Command | Expected result |
|---|---|
| `pytest -m "not integration"` | 101 passed, 72 deselected |
| `pytest -v` without `TEST_DB_NAME` | 101 passed, 72 skipped |
| `pytest -v` with `TEST_DB_NAME=sales_warehouse_test` | **173 passed** |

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
| `verify_schema` reports a type or constraint `MISMATCH` on an existing table | Table was created earlier with a different definition (`IF NOT EXISTS` doesn't alter it) | Report the output; a numbered `ALTER` script is the fix, never a manual drop |
| `cannot insert a non-DEFAULT value into column …` | Writing to an identity key or a generated measure | Omit that column; PostgreSQL fills it |

### 10. What to Send Back After Running Part B

1. The Step 0 discovery output
2. The output of `pip check` and the import check
3. The output of `python -m src.database.check_connection` and its exit code
4. The `pytest -v` summary line

Only after that will local results be recorded as passed in `PROJECT_PROGRESS.md`.
