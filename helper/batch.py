"""Batch runs over a product config (diffdb-complete.ipynb): one diff per table, then a final summary."""

import traceback

from tabulate import tabulate

from helper.config.profiles import load_dialect_profile
from helper.config.settings import (
    DEFAULT_BISECTION_FACTOR,
    DEFAULT_ERROR_LIMIT,
    DEFAULT_SKIP_INTERVAL,
    DEFAULT_THREAD_COUNT,
)
from helper.engines import init_src_tgt_db_engines, src_db_engine
from helper.reporting.console import log
from helper.reporting.run_log import db_logger
from helper.table_compare import TableCompare, comparison_runs

TOOL_RUN_MODES = ("DATA_DIFF", "SCHEMA_VALIDATION")

# Table config entries passed to TableCompare.run() as they are
_TABLE_OPTIONS = ("ignored_cols", "renamed_cols", "keys_override", "bisection_cols", "transform_rules")

# Final summary status per run-log status prefix
_STATUS_LABELS = {
    "[SUCCESS]": "✅ [SUCCESS]",
    "[EXCEPTION]": "❌ [EXCEPTION]",
    "[ERROR]": "❌ [ERROR]",
    "[CRITICAL]": "❌ [CRITICAL]",
    "[WARNING]": "⚠️ [WARNING]",
}


#===========================================================================================================
#===========================================================================================================
#===========================================================================================================
# Object used in diffdb Complete Looped compare to ensure all objects are validated
def _get_in_scope_src_schema_objects(src_conn, src_schema):
    """{table or view name: {"src_conn": ...}} for every object of the source schema."""
    # Re-Initialize the Source DB Connection Alone with thread_count 1
    init_src_tgt_db_engines(src_conn, None, 1, reset_engine=False)
    # Get the Objects based on Source Dialect
    profile = load_dialect_profile(src_db_engine["dialect"])
    # Get the results from Source DB Connections
    results = src_db_engine["engine"].query(profile.query("schema_objects", schema=profile.case(src_schema)))
    return {row[0]: {"src_conn": src_conn} for row in results}


def _build_tbl_run_dict(tgt_conn, tgt_table, run_id, status, duration, skip_flag=False):
    return {
        "run_id": run_id,
        "tgt_conn": tgt_conn,
        "tgt_table": tgt_table,
        "status": f"{'[SKIP]' if skip_flag else ''}{status['status']}",
        "duration": duration,
        "comments": status["comments"],
    }


def _final_status(log_status, src_schema_table, ignored_tables):
    """(status label, detail, run_id override or None)"""
    if not log_status:
        if src_schema_table in ignored_tables:
            return "ℹ️ [IGNORE]", ignored_tables[src_schema_table], 0
        return "🛑 [NOT_SCANNED]", "Source table not scanned", -1
    for prefix, label in _STATUS_LABELS.items():
        if log_status.startswith(prefix):
            return label, log_status.removeprefix(prefix), None
    return "❌ LOG-CRITICAL", log_status, None


def print_final_run_summary(final_run_summary, ignored_tables, check_run_id, tablefmt="psql"):
    """Print one row per source object; successful/ignored runs older than check_run_id are left out."""
    final_status = []
    for src_schema, src_tbl_name_info in final_run_summary.items():
        for src_tbl_name, info in src_tbl_name_info.items():
            src_schema_table = f"{src_schema}.{src_tbl_name}"
            status, detail, run_id = _final_status(info.get("status", "").removeprefix("[SKIP]"), src_schema_table, ignored_tables)
            run_id = info.get("run_id", -999) if run_id is None else run_id
            if ("[SUCCESS]" in status or "[IGNORE]" in status) and run_id < check_run_id:
                continue  # Ignore the Last Runs in Final Status
            final_status.append({
                "run_id": run_id,
                "status": status,
                "detail": detail,
                "src_conn": info["src_conn"],
                "src_table": src_schema_table,
                "tgt_conn": info.get("tgt_conn"),
                "tgt_table": info.get("tgt_table"),
                "comments": info.get("comments"),
                "duration": int(info.get("duration", -1)),
            })
    # Print Final Summary
    final_status.sort(key=lambda x: x["src_table"])
    print(tabulate([{"sno": i, **row} for i, row in enumerate(final_status, start=1)], headers="keys", tablefmt=tablefmt))


# Complete Diff Wrapper moved from the diffdb Complete Notebook
def diff_table_wrapper(src_conn_base, tgt_conn_base, tgt_table, config, final_run_summary, skip_interval=DEFAULT_SKIP_INTERVAL, mismatch_ok=False, tool_run_mode="DATA_DIFF"):
    """Diff one table of a product config and record its outcome in final_run_summary (never raises)."""
    # Validate Tool Run Mode
    if tool_run_mode not in TOOL_RUN_MODES:
        raise ValueError(f"[CRITICAL] Invalid TOOL_RUN_MODE={tool_run_mode}")
    # Connection names may contain {schema}
    # Format Target Schema Connection if Dynamic
    tgt_conn = tgt_conn_base.format(schema=tgt_table.split(".")[0])
    # Format Source Schema Connection if Dynamic
    src_table = config["src_table"]
    src_schema, src_tbl_name = src_table.split(".")
    src_conn = src_conn_base.format(schema=src_schema)
    where_clause = config.get("where_clause")
    data_diff = tool_run_mode == "DATA_DIFF"
    # Get the Source Schema Table and Views. Do only once per schema
    if src_schema not in final_run_summary:
        final_run_summary[src_schema] = _get_in_scope_src_schema_objects(src_conn, src_schema)
    table_summary = final_run_summary[src_schema].setdefault(src_tbl_name, {"src_conn": src_conn})
    try:
        # Check if previous run exists
        recent_run_id, recent_status, recent_duration = db_logger.check_prev_run_to_skip(
            src_conn, tgt_conn, src_table, tgt_table, where_clause, skip_interval, tool_run_mode)
        # Skip if recent run exists
        if recent_run_id:
            # Increment the Skip Counter
            comparison_runs["skip"] += 1
            # Mark the Table as passed through the loop
            table_summary.update(_build_tbl_run_dict(tgt_conn, tgt_table, recent_run_id, recent_status, recent_duration, True))
            return
        # No recent run: compare the table (SCHEMA_VALIDATION stops after the schema check and transform rules)
        table_compare = TableCompare(src_conn, tgt_conn, src_table, tgt_table, where_clause,
                                     config.get("thread_count", DEFAULT_THREAD_COUNT), tool_run_mode)
        table_compare.run(
            **{opt: config.get(opt) for opt in _TABLE_OPTIONS},
            mismatch_cols=config.get("mismatch_cols") if mismatch_ok else None,
            error_limit=config.get("error_limit", DEFAULT_ERROR_LIMIT),
            bisection_factor=config.get("bisection_factor", DEFAULT_BISECTION_FACTOR),
            diff=data_diff,
        )
        comparison_runs["diff" if data_diff else "skip"] += 1
        if data_diff:
            run_info = table_compare.run_info
            table_summary.update(_build_tbl_run_dict(tgt_conn, tgt_table, run_info["run_id"], table_compare.status, run_info["duration"]))
    except Exception as ex:
        log(traceback.format_exc())
        # Mark the Table as passed through the loop
        ex_status = {"status": "[EXCEPTION] Occurred", "comments": f"{ex}"}
        table_summary.update(_build_tbl_run_dict(tgt_conn, tgt_table, -1, ex_status, 0))
