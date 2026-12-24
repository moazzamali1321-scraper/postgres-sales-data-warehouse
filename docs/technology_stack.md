# Technology Stack

**Phase:** 1 (approved 2026-12-24); updated in Phase 2 with verified cloud and local versions. Dependencies are declared in [`requirements.txt`](../requirements.txt) (exact pins). Setup steps: [environment_setup.md](environment_setup.md).

---

## 1. Selected Technologies

| Technology | Role in this project | Why it is needed | Alternatives rejected |
|---|---|---|---|
| **PostgreSQL** | Warehouse engine: staging, warehouse and `audit` schemas | Mandated; supports `COPY`, `ON CONFLICT` UPSERT, CHECK/FK constraints, transactional DDL and `generate_series` for `dim_date` | – |
| **SQL** | All transformations, dimension/fact loads, DQ checks, analytics | Set-based processing inside the database is faster and lighter on RAM than row-by-row Python | dbt (unnecessary extra tool at this scale) |
| **Python 3.13** | Pipeline orchestration, file handling, configuration, logging | Glue between files and the database; testable with pytest | Shell scripts (poor Windows portability) |
| **pandas** | Source profiling, batch-file splitting, small test fixtures | Fast, familiar CSV handling. Used only where it adds value; **not** used to move data into PostgreSQL | Polars (another dependency with no gain at 2 MB) |
| **psycopg 3** (`psycopg[binary]`) | PostgreSQL driver | Parameterised queries, transactions, and a streaming `COPY` API, which is the memory-efficient way to load staging | psycopg2 (maintenance mode); SQLAlchemy (an ORM layer the project doesn't need) |
| **pytest** | Unit, integration and data-quality tests | Mandated; fixtures make it easy to create an isolated test database or schema | unittest (more boilerplate) |
| **Git** | Version control | Mandated; meaningful commit history for the portfolio | – |
| **GitHub** | Publication (later, **only with your approval**) | Portfolio visibility | – |
| **Mermaid** | Diagrams inside Markdown docs | Renders natively on GitHub; nothing to install | Image files (go stale, can't be diffed) |

### Approved Python dependencies (`requirements.txt`)

| Package | Pinned version | Purpose |
|---|---|---|
| `psycopg[binary]` | 3.3.11 | PostgreSQL driver. The `[binary]` extra bundles libpq, so **no PostgreSQL client install is needed on Windows** |
| `python-dotenv` | 1.2.4 | Loads database credentials and ETL settings from a git-ignored `.env` file, so nothing is hard-coded and no system environment variables need changing |
| `pandas` | 3.1.2 | Profiling and batch-file splitting |
| `pytest` | 9.2.0 | Test runner |

Windows wheels (`cp313-win_amd64`) were confirmed available for all four on 2026-12-24 by a download test in the cloud. Packages are **not yet installed** anywhere for this project. Cloud installation happens in Phase 2; local installation needs your go-ahead.

### Explicitly not used

Apache Airflow, Spark, Docker Compose stacks, Kafka, dbt, cloud warehouses and ORMs. None is needed at this data volume, and each would add RAM, disk and setup cost.

---

## 2. Version Strategy

| Component | Cloud dev (verified by Claude, Phase 2) | Local Windows 11 (verified and reported by you, 2026-12-24) | Project target |
|---|---|---|---|
| PostgreSQL server | 16.16 ✅ all tests pass | **17.12** ✅ in Docker container `sales-warehouse-db`; all tests pass | Code works on **14+**; use **15+** (14 is end-of-life); 18.x for new installs |
| Python | 3.13.18 ✅ (cloud venv) | **3.13.5** ✅ (project `.venv` on D) | **3.13** |
| psycopg / psycopg-binary | 3.3.11 ✅ (bundled libpq 18.7) | 3.3.11 ✅ (installed from exact pins; `pip check` passed) | **3.3.11** |
| python-dotenv | 1.2.4 ✅ | 1.2.4 ✅ (exact pin) | **1.2.4** |
| pandas | 3.1.2 ✅ (numpy 2.5.5 pulled in automatically) | 3.1.2 ✅ (exact pin) | **3.1.2** |
| pytest | 9.2.0 ✅ | 9.2.0 ✅ (exact pin) | **9.2.0** |
| Git | 2.43.0 ✅ | ✅ in use (repository initialised, commit `4bd43b9`); version not reported | any 2.x |
| Docker | client only, no daemon (Docker steps **not** testable in the cloud) | ✅ Docker Desktop running PostgreSQL 17.12; storage on D | Used locally for PostgreSQL |

**PostgreSQL support status** (postgresql.org, checked 2026-12-24): 19, 18, 17, 16 and 15 are supported. **14 left support on 12 Nov 2026.** 18.x is recommended for the local server because it is mature, current and supported until Nov 2030. 19.0 is too new for a stable portfolio setup.

**Compatibility rules applied in the design:**

- `INSERT … ON CONFLICT` instead of `MERGE`, which needs PostgreSQL 15+.
- `pg_input_is_valid` (16+) has a regex fallback for older versions.
- `GENERATED ALWAYS AS IDENTITY` needs 10+.

---

## 3. Local Windows 11 Setup

Full, step-by-step PowerShell instructions are in [environment_setup.md](environment_setup.md) Part B, including:

- the read-only discovery step;
- the three PostgreSQL options (Docker / native portable / WSL) with a recommendation;
- `.venv` creation with the pip cache on D, `.env`, schema initialisation, the connectivity check and tests.

**Nothing will be installed or changed on your computer without your approval.**

---

## 4. Estimated Footprint

| Item | Size |
|---|---|
| Raw dataset | 2.3 MB |
| Batch files (copy of the raw data, split) | ~2.3 MB |
| Python `.venv` (pandas, numpy, psycopg-binary, pytest, python-dotenv) | **148 MB measured** in the cloud (Linux); Windows should be similar. Downloads: ~14 MB of wheels excluding numpy |
| Warehouse data in PostgreSQL | well under 50 MB including indexes |
| Peak RAM for the pipeline | low: streaming `COPY` and SQL push-down; pandas only touches the 2.3 MB file |
