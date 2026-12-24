-- =============================================================================
-- 01_create_database.sql
-- Creates the warehouse database if it does not already exist.
--
-- Safe to run repeatedly: does nothing when the database exists.
-- Requires psql (uses \gexec), because CREATE DATABASE has no IF NOT EXISTS
-- clause and cannot run inside a transaction.
--
-- Run while connected to an existing database such as "postgres":
--   psql -h localhost -U postgres -d postgres -v ON_ERROR_STOP=1 -f sql/setup/01_create_database.sql
-- Optional: choose another name, e.g. for a test database:
--   psql ... -v db_name=sales_warehouse_test -f sql/setup/01_create_database.sql
--
-- Without psql, use the Python equivalent:  python -m src.database.init_db
-- =============================================================================

\set ON_ERROR_STOP on

\if :{?db_name}
\else
    \set db_name sales_warehouse
\endif

SELECT format(
           'CREATE DATABASE %I WITH ENCODING ''UTF8'' TEMPLATE template0',
           :'db_name'
       )
WHERE NOT EXISTS (
    SELECT 1 FROM pg_catalog.pg_database WHERE datname = :'db_name'
)
\gexec

SELECT datname AS database_name,
       pg_encoding_to_char(encoding) AS encoding
FROM pg_catalog.pg_database
WHERE datname = :'db_name';
