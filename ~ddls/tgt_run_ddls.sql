--======================================================================================
SET client_encoding TO 'UTF8';
SET ROLE TO wms_admin;
SET search_path TO report;
--======================================================================================
-- Drop All Tables
----------------------------------------------------------------------------------------
CREATE SCHEMA IF NOT EXISTS report;
DROP VIEW IF EXISTS report.run_summary;
DROP VIEW IF EXISTS report.column_details;
DROP VIEW IF EXISTS report.column_diffs;
DROP TABLE IF EXISTS report.table_run_log;
DROP TABLE IF EXISTS report.table_thread_log;
--======================================================================================
-- Table Run Log
----------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS report.table_run_log(
    username VARCHAR(100) NOT NULL,
    run_id BIGINT NOT NULL,
    src_conn VARCHAR(30) NOT NULL,
    tgt_conn VARCHAR(30) NOT NULL,
    src_table VARCHAR(100) NOT NULL,
    tgt_table VARCHAR(100) NOT NULL,
    status JSONB NOT NULL,
    result JSONB,
    config JSONB NOT NULL,
    duration NUMERIC NOT NULL,
    run_time TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT table_run_log_pk PRIMARY KEY (run_id,username)
);
CREATE INDEX IF NOT EXISTS table_run_log_ix1 ON table_run_log(src_table,tgt_table);
--======================================================================================
-- Table Thread Log
----------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS report.table_thread_log(
    username VARCHAR(100) NOT NULL,
    run_id BIGINT NOT NULL,
    method VARCHAR(50) NOT NULL,
    database VARCHAR(30) NOT NULL,
    table_name VARCHAR(100) NOT NULL,
    min_key JSONB NOT NULL,
    max_key JSONB NOT NULL,
    query TEXT NOT NULL,
    row_count INTEGER NOT NULL,
    checksum VARCHAR(1000),
    duration NUMERIC NOT NULL,
    run_time TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS table_thread_log_ix1 ON table_thread_log(run_id);
CREATE INDEX IF NOT EXISTS table_thread_log_ix2 ON table_thread_log(table_name);
--======================================================================================
COMMIT;
RESET ROLE;
--======================================================================================

