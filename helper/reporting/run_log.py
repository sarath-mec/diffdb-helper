"""Run identity (run id, username, timestamp) and the DBLogger writing run results and diffdb query logs
to the logging PostgreSQL DB (LOG_DB / LOG_SCHEMA)."""

import getpass
import json
from contextlib import closing
from datetime import UTC, datetime
from inspect import cleandoc

import psycopg2

from helper.config.settings import LOG_DB, LOG_SCHEMA
from helper.reporting.console import log
from helper.reporting.results import show_final_summary
from helper.workspace import conn_config


#===========================================================================================================
# Other Helper Functions & Classes
#-----------------------------------------------------------------------------------------------------------
def get_username():
    return getpass.getuser()


def get_run_id():
    return int(datetime.now(UTC).strftime("%Y%m%d%H%M%S%f")[:17])


def get_timestamp():
    return datetime.now(UTC)


#===========================================================================================================
# DBLogger methods to store run information and log data to the logging DB (LOG_DB)
#-----------------------------------------------------------------------------------------------------------
class DBLogger:
    # Init with the logging DB (LOG_DB / LOG_SCHEMA) for output
    def __init__(self):
        self.reset()

    def reset(self):
        """Forget the cached past runs, so the next check_prev_run_to_skip() reads them again."""
        self.past_runs = {}
        self.fetched_runs = set()  # (src_conn, tgt_conn, skip_interval) already loaded into past_runs

    def _get_conn(self):
        """A new connection to the logging DB; use it with closing() (psycopg2's `with conn` only ends the transaction)."""
        log_conn = conn_config()[LOG_DB]
        return psycopg2.connect(
            dbname=log_conn["database"],
            user=log_conn["user"],
            password=log_conn.get("password"),
            host=log_conn["host"],
            port=log_conn["port"]
        )

    def _insert(self, table, columns, rows):
        """Insert rows (tuples in `columns` order) into LOG_SCHEMA.table and commit."""
        insert_sql = f"INSERT INTO {LOG_SCHEMA}.{table} ({', '.join(columns)}) VALUES ({', '.join(['%s'] * len(columns))})"
        with closing(self._get_conn()) as conn, conn, conn.cursor() as cur:
            cur.executemany(insert_sql, rows)

    def _fetch_past_runs(self, src_conn, tgt_conn, skip_interval):
        # Load once per source/target connection pair (and interval), not once per session
        fetch_key = (src_conn, tgt_conn, skip_interval)
        if fetch_key in self.fetched_runs:
            return
        check_sql = cleandoc(f"""
            WITH results AS
            (
            SELECT
                src_table, tgt_table,
                (config -> 'params' ->> 'where_clause')::VARCHAR AS where_clause,
                run_id, status, duration
            FROM {LOG_SCHEMA}.table_run_log
            WHERE src_conn = %s
            AND tgt_conn = %s
            AND run_time >= NOW() - %s::INTERVAL
            ),
            ranked AS
            (
            SELECT
                r.*,
                RANK() OVER(PARTITION BY src_table, tgt_table, where_clause ORDER BY run_id DESC) AS rrank
            FROM results r
            )
            SELECT src_table, tgt_table, where_clause, run_id, status, duration FROM ranked
            WHERE rrank = 1""")
        with closing(self._get_conn()) as conn, conn, conn.cursor() as cur:
            cur.execute(check_sql, (src_conn, tgt_conn, skip_interval))
            results = cur.fetchall()
        for src_table, tgt_table, where_clause, run_id, status, duration in results:
            lkp_key = f"{src_conn}:{src_table}-{tgt_conn}{tgt_table}|{where_clause}"
            self.past_runs[lkp_key] = {"run_id": run_id, "status": status, "duration": duration}
        self.fetched_runs.add(fetch_key)

    # Check if there is a previous run and skip according to skip interval
    def check_prev_run_to_skip(self, src_conn, tgt_conn, src_table, tgt_table, where_clause, skip_interval, tool_run_mode='DATA_DIFF'):
        if tool_run_mode != 'SCHEMA_VALIDATION':
            # Get the Past Runs at start of this load
            self._fetch_past_runs(src_conn, tgt_conn, skip_interval)
            recent_run = self.past_runs.get(f"{src_conn}:{src_table}-{tgt_conn}{tgt_table}|{where_clause}")
            if recent_run:
                recent_run_id, status, duration = recent_run["run_id"], recent_run["status"], recent_run["duration"]
                log(f"[INFO] Recent Run: {recent_run_id} | {src_table} : {tgt_table} | {status['status']} | {int(duration)} seconds")
                return recent_run_id, status, duration
        # Default Return
        return None, {}, None

    # Save Thread Run Query Logs
    def save_thread_logs(self, thread_logs, run_info):
        """Save diffdb's query log; False when a segment was below the bisection threshold (no batched diff)."""
        log("[INFO] Parsing & Saving Thread Logs", True)
        batched_diff_flag = True
        rows = []
        for tlog in thread_logs:
            min_key = [str(k) for k in tlog["min_key"]]
            max_key = [str(k) for k in tlog["max_key"]]
            if "<below-threshold>" in min_key:
                batched_diff_flag = False
            rows.append((
                run_info["username"], run_info["run_id"], tlog["method"], tlog["database"], tlog["table_name"],
                json.dumps(min_key), json.dumps(max_key), tlog["row_count"], str(tlog["checksum"]), tlog["query"], tlog["duration"],
            ))
        columns = ["username", "run_id", "method", "database", "table_name", "min_key", "max_key", "row_count", "checksum", "query", "duration"]
        self._insert("table_thread_log", columns, rows)
        log(f"SELECT * FROM {LOG_SCHEMA}.table_thread_log WHERE run_id = {run_info['run_id']}; | {len(thread_logs)} Rows", True)
        return batched_diff_flag

    @staticmethod
    def _get_safe_db_conf(info):
        return {k: v for k, v in info["engine"].db_conf.items() if k not in ("pass", "password")}

    # Save Run Log & Show Final Summary
    def save_run_log(self, config, result, status, run_info, src_info, tgt_info):
        log("[INFO] Parsing & Saving Run Logs", True)
        src_conn, tgt_conn = src_info["conn"], tgt_info["conn"]
        src_table, tgt_table = src_info["table"], tgt_info["table"]
        # Add Source and Target DSN Connection Information to Log
        config_with_conn = config | {"src_db_conf": self._get_safe_db_conf(src_info), "tgt_db_conf": self._get_safe_db_conf(tgt_info)}
        row = (run_info["username"], run_info["run_id"], src_conn, tgt_conn, src_table, tgt_table,
               json.dumps(status), json.dumps(result), json.dumps(config_with_conn), run_info["duration"])
        columns = ["username", "run_id", "src_conn", "tgt_conn", "src_table", "tgt_table", "status", "result", "config", "duration"]
        self._insert("table_run_log", columns, [row])
        # Print the Final Summary
        show_final_summary(run_info["run_id"], src_conn, tgt_conn, src_table, tgt_table, status)


#===========================================================================================================
# Shared by the runner and the notebooks
db_logger = DBLogger()
