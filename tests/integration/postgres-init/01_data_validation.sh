#!/bin/bash
# Runs once, when the container's database is first created: the logging DB ("LOG_DB" in connections.py) with the run-log
# tables and views from ~ddls/, which run as role wms_admin.
set -euo pipefail

psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres <<'SQL'
CREATE ROLE wms_admin;
CREATE DATABASE data_validation OWNER wms_admin;
SQL
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d data_validation -f /ddls/tgt_run_ddls.sql
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d data_validation -f /ddls/tgt_view_ddls.sql
