-- =============================================================================
-- 02_create_schemas.sql
-- Creates the three warehouse schemas inside the sales_warehouse database.
--
-- Safe to run repeatedly (CREATE SCHEMA IF NOT EXISTS; COMMENT ON overwrites).
-- Plain SQL only (no psql meta-commands), so it runs from psql or from Python
-- (python -m src.database.init_db).
--
-- Run while connected to the warehouse database:
--   psql -h localhost -U postgres -d sales_warehouse -v ON_ERROR_STOP=1 -f sql/setup/02_create_schemas.sql
--
-- Phase 2 scope: schemas only. No tables are created here.
-- =============================================================================

BEGIN;

CREATE SCHEMA IF NOT EXISTS staging;
CREATE SCHEMA IF NOT EXISTS warehouse;
CREATE SCHEMA IF NOT EXISTS audit;

COMMENT ON SCHEMA staging IS
    'Raw source data as received and intermediate cleansing tables.';
COMMENT ON SCHEMA warehouse IS
    'Dimensional data warehouse: star schema fact and dimension tables.';
COMMENT ON SCHEMA audit IS
    'ETL control: batch tracking, watermarks, rejected rows and data quality results.';

COMMIT;
