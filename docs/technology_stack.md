# Technology Stack

**Phase:** 1 (approved 2026-12-24); updated in Phase 2 with the verified versions and in Phase 11 with the development tooling, scheduling, backup and CI. Dependencies: [`requirements.txt`](../requirements.txt) (runtime) and [`requirements-dev.txt`](../requirements-dev.txt) (development), both with exact pins. Setup steps: [environment_setup.md](environment_setup.md).

---

## 1. Selected Technologies

| Technology | Role in this project | Why it is needed | Alternatives rejected |
|---|---|---|---|
| **PostgreSQL** | Warehouse engine: `staging`, `warehouse` and `audit` schemas | `COPY`, `ON CONFLICT` UPSERT, CHECK/FK constraints, transactional DDL, `generate_series`, built-in `sha256()` | – |
| **SQL** | All transformations, dimension and fact loads, quality checks, reconciliation, analytics | Set-based processing inside the database is faster and lighter on memory than row-by-row Python | dbt (an extra tool with no benefit at this scale) |
| **Python 3.13** | Orchestration, file handling, configuration, logging, CLIs | Glue between files and the database; testable with pytest | Shell scripts (poor Windows portability) |
| **psycopg 3** (`psycopg[binary]`) | PostgreSQL driver | Parameterised queries, transactions and a streaming `COPY` API | psycopg2 (maintenance mode); SQLAlchemy (an ORM the project does not need) |
| **python-dotenv** | Configuration from a git-ignored `.env` | Nothing hard-coded; no system-wide environment variables | – |
| **pytest** | Unit, integration, data-quality and end-to-end tests | Fixtures isolate a dedicated `*_test` database | unittest (more boilerplate) |
| **pandas** | Independent reference calculations in the analytics tests; source profiling | Familiar, exact enough with `Decimal`; **not** used by the pipeline | Polars (another dependency with no gain at 2 MB) |
| **ruff** | Linting (`E,F,W,I,B,UP`, line length 120; `pyproject.toml`) | One fast tool for style, imports, bugbear and pyupgrade rules | flake8 + isort (several tools) |
| **Docker** | Runs the local PostgreSQL 17 server (container `sales-warehouse-db`); its client tools run `pg_dump`/`pg_restore` for backups | No local PostgreSQL install on Windows | Native install (also supported) |
| **PowerShell** | Windows wrappers for the pipeline, backup and restore verification; Task Scheduler entry point | Native on Windows 11; preserves exit codes | Batch files |
| **GitHub Actions** | CI: lint, unit and integration tests on a `postgres:17` service | Runs the same commands on every push without secrets | – |
| **Git** | Version control | Meaningful commit history | – |
| **Mermaid** | Diagrams inside the Markdown documentation | Renders on GitHub; nothing to install | Image files (go stale, cannot be diffed) |

### Python dependencies

| File | Package | Pinned version | Purpose |
|---|---|---|---|
| `requirements.txt` | `psycopg[binary]` | 3.3.11 | PostgreSQL driver; the `[binary]` extra bundles libpq, so no PostgreSQL client install is needed for the Python code |
| `requirements.txt` | `python-dotenv` | 1.2.4 | Loads settings from `.env` |
| `requirements-dev.txt` | `-r requirements.txt` | – | The runtime pins, without repeating them |
| `requirements-dev.txt` | `pytest` | 9.2.0 | Test runner |
| `requirements-dev.txt` | `pandas` | 3.1.2 | Reference calculations in the analytics tests |
| `requirements-dev.txt` | `ruff` | 0.17.8 | Linter |

Until Phase 10, pytest and pandas were listed in `requirements.txt`; Phase 11 moved them to `requirements-dev.txt` with the same pins, so a runtime install contains only what the pipeline imports. Windows wheels (`cp313-win_amd64`) were confirmed for the original packages on 2026-12-24.

### Explicitly not used

Apache Airflow, Spark, Kafka, Docker Compose stacks, dbt, cloud warehouses and ORMs. None is needed at this data volume; scheduling uses Windows Task Scheduler (or cron on Linux) around one pipeline command.

---

## 2. Version Strategy

| Component | Cloud development (Linux) | Local Windows 11 (reported by the project owner) | Project target |
|---|---|---|---|
| PostgreSQL server | 16.16 | **17.12** in Docker container `sales-warehouse-db` | Code works on **15+** (14 is end-of-life); CI uses 17 |
| PostgreSQL client tools (`pg_dump`, `pg_restore`) | 16.16 (for the restore tests) | 17, inside the Docker container (backup Docker mode) | Same major version as the server or newer |
| Python | 3.13.18 | **3.13.5** (project `.venv` on D) | **3.13** |
| psycopg / psycopg-binary | 3.3.11 | 3.3.11 | **3.3.11** |
| python-dotenv | 1.2.4 | 1.2.4 | **1.2.4** |
| pandas | 3.1.2 | 3.1.2 | **3.1.2** |
| pytest | 9.2.0 | 9.2.0 | **9.2.0** |
| ruff | 0.17.8 | in use (version not reported) | **0.17.8** |
| Git | 2.43.0 | in use | any 2.x |
| Docker | not available for PostgreSQL images in the cloud | Docker Desktop, storage on D | Local PostgreSQL server |
| PowerShell | not available in the cloud (scripts not executed there) | Windows PowerShell 5.1 is built into Windows 11; all three Phase 11 scripts passed local syntax checks. End-to-end execution of the wrappers has not yet been verified | 5.1 or 7 |

**PostgreSQL support status** (postgresql.org, checked 2026-12-24): 19, 18, 17, 16 and 15 are supported; 14 left support on 12 Nov 2026.

**Compatibility rules applied in the design:**

- `INSERT … ON CONFLICT` instead of `MERGE` (15+).
- `UNIQUE NULLS NOT DISTINCT` on `audit.rejected_rows` requires 15+.
- `GENERATED ALWAYS AS IDENTITY` needs 10+; `DROP DATABASE … WITH (FORCE)` (test scratch databases only) needs 13+.
- `pg_dump` refuses a newer server, so backups use the server container's own tools by default; the restore tests skip when the local client tools are older than the server.

---

## 3. Local Windows 11 Setup

Step-by-step PowerShell instructions: [environment_setup.md](environment_setup.md). Day-to-day operation, scheduling, backup and restore: [operations.md](operations.md).

---

## 4. Estimated Footprint

| Item | Size |
|---|---|
| Raw dataset | 2.3 MB |
| Python `.venv` (runtime + development packages) | about 150 MB (148 MB measured in the cloud before ruff was added) |
| Warehouse data in PostgreSQL | well under 50 MB including indexes |
| One backup (`pg_dump -Fc`, full history) | about 2 MB per backup in the cloud; 7 are kept |
| Peak memory for the pipeline | low: streaming `COPY` and SQL push-down |
