"""TableCompare: schema check -> transform rules -> diffdb segments -> diff -> run log, for one table."""

import time

from diffdb import TableSegment, diff_tables

from helper.config.profiles import load_dialect_profile, load_migration_profile
from helper.config.settings import (
    AUTO_KEY_MIN_ROWS,
    BISECTION_THRESHOLD,
    DEFAULT_BISECTION_FACTOR,
    DEFAULT_ERROR_LIMIT,
)
from helper.engines import (
    get_config_tz,
    init_src_tgt_db_engines,
    src_db_engine,
    tgt_db_engine,
)
from helper.reporting.console import log
from helper.reporting.results import (
    build_run_result,
    build_status_dict,
    get_ordered_db_config,
)
from helper.reporting.run_log import db_logger, get_run_id, get_timestamp, get_username
from helper.table.datatypes import build_segment_columns, log_segment_datatypes
from helper.table.mapping import SchemaCompare
from helper.table.transforms import build_transform_columns
from helper.table.where import AUTO_KEY, build_where_clause

# Tables skipped (recent run) / diffed in this session, shown in the engine log line
comparison_runs = {"skip": 0, "diff": 0}


def _new_db_info(conn, table):
    return {
        "conn": conn,
        "table": table,
        "tz": get_config_tz(conn),
        "engine": None,           # set in validate_schema_wrapper()
        "dialect": None,          # set in validate_schema_wrapper()
        "profile": None,          # set in validate_schema_wrapper()
        "key_cols": [],           # set in validate_schema_wrapper()
        "bisection_cols": [],     # set in validate_schema_wrapper()
        "transform_columns": {},  # set in get_transform_columns()
        "where_clause": None,     # set in get_table_segments()
    }


#===========================================================================================================
# Main TableCompare class which calls the helper.table and helper.reporting functions
#-----------------------------------------------------------------------------------------------------------
class TableCompare:
    # Initialize the Variables used in the process
    def __init__(self, src_conn, tgt_conn, src_table, tgt_table, where_clause, thread_count, tool_run_mode='DATA_DIFF'):
        log(f">>>>>> [START] {src_conn} : {tgt_conn} | {src_table} : {tgt_table}")
        # Re-Initialize the DB Connections for new Diffs
        runs = f"[RUN-{comparison_runs['skip'] + comparison_runs['diff']}][DIFF-{comparison_runs['diff']}]"
        init_src_tgt_db_engines(src_conn, tgt_conn, thread_count, reset_engine=(tool_run_mode == 'DATA_DIFF'), label=runs)
        # Assigning Variables
        self.run_info = {
            "username": get_username(),
            "run_id": get_run_id(),
            "start_time": time.monotonic(),
            "start_timestamp": get_timestamp(),
        }
        self.src_info = _new_db_info(src_conn, src_table)
        self.tgt_info = _new_db_info(tgt_conn, tgt_table)
        self.params = {
            "ignored_cols": [],       # set in validate_schema_wrapper()
            "mismatch_cols": [],
            "renamed_cols": {},
            "keys_override": [],
            "bisection_cols": [],
            "transform_rules": {},
            "where_clause": where_clause,
            "error_limit": None,      # set in diff_tables()
            "bisection_factor": None,
        }
        # Assigned after validate_schema()
        self.config = {"src_tgt_cols": {}, "src_tgt_types": {}}  # {scol: tcol}, {scol: {src, tgt, src_native, tgt_native}}
        self.migration = None  # migration profile, set in validate_schema_wrapper()

    def run(self, ignored_cols=None, renamed_cols=None, keys_override=None, bisection_cols=None, transform_rules=None,
            mismatch_cols=None, error_limit=DEFAULT_ERROR_LIMIT, bisection_factor=DEFAULT_BISECTION_FACTOR, diff=True):
        """Every step for the table (the debug notebook runs them one by one): schema check and transform rules,
        then with diff=True the segments, the diff and the run log."""
        self.validate_schema_wrapper(ignored_cols, renamed_cols, keys_override, bisection_cols, transform_rules, mismatch_cols)
        self.get_transform_columns()
        if diff:
            self.diff_tables(*self.get_table_segments(), error_limit, bisection_factor)

    # Validate Schema using SchemaCompare
    def validate_schema_wrapper(self, ignored_cols, renamed_cols, keys_override, bisection_cols, transform_rules, mismatch_cols):
        self.params.update(
            ignored_cols=ignored_cols or [],
            mismatch_cols=mismatch_cols or [],
            renamed_cols=renamed_cols or {},
            keys_override=keys_override or [],
            bisection_cols=bisection_cols or [],
            transform_rules=transform_rules or {},
        )
        # Get the Initiated Source & Target DB Connections
        for flag, info, holder in (("Source", self.src_info, src_db_engine), ("Target", self.tgt_info, tgt_db_engine)):
            if holder["engine"] is None:
                raise RuntimeError(f"[{flag}] Connection Engine not initialized")
            info.update(engine=holder["engine"], dialect=holder["dialect"], profile=load_dialect_profile(holder["dialect"]))
        self.migration = load_migration_profile(self.src_info["dialect"], self.tgt_info["dialect"])
        log(f"[PARAM] Helper profile: {self.migration.name}")
        for key, value in self.params.items():
            if value:
                log(f"[PARAM] `{key}`: {value}")
        # Final Validate the Schema
        SchemaCompare(self.src_info, self.tgt_info).validate_schema(self.params, self.config)

    # Get the Transform Columns Param & Automatic
    def get_transform_columns(self):
        self.src_info["transform_columns"], self.tgt_info["transform_columns"] = build_transform_columns(
            self.params["transform_rules"], self.config, self.src_info, self.tgt_info, self.migration
        )

    # Get the Where Clause
    def get_where_clause(self, src_count, tgt_count):
        # Final Where Clause Building after checking count
        param_where_clause = self.params["where_clause"]
        if not param_where_clause:
            return
        # Get Whereclause ad dict which will be converted to string
        src_where, tgt_where = build_where_clause(param_where_clause, self.config, self.src_info, self.tgt_info, tgt_count)
        # If where_clause is Auto, do not use it if the count < AUTO_KEY_MIN_ROWS records
        if AUTO_KEY in param_where_clause and src_count < AUTO_KEY_MIN_ROWS:
            log(f"[🔰] ⛔ `{param_where_clause}` & Row Count < {AUTO_KEY_MIN_ROWS} | Removing Auto Key Filtering")
            src_where.pop("AUTO_KEYS", None)
            tgt_where.pop("AUTO_KEYS", None)
        self.src_info["where_clause"] = " AND ".join(src_where.values())
        self.tgt_info["where_clause"] = " AND ".join(tgt_where.values())
        log(f"[🔰][SOURCE] where_clause: {self.src_info['where_clause']}")
        log(f"[🔰][TARGET] where_clause: {self.tgt_info['where_clause']}")

    def _get_key_columns(self):
        """Columns pairing rows in the diff summary: keys + any other bisection columns (target names mapped to source)."""
        tgt_key_cols = self.tgt_info["key_cols"] + [c for c in self.tgt_info["bisection_cols"] if c not in self.tgt_info["key_cols"]]
        tgt_src_cols = {tcol: scol for scol, tcol in self.config["src_tgt_cols"].items()}
        return [tgt_src_cols[c] for c in tgt_key_cols], tgt_key_cols

    def _init_table_segments(self, with_where=True):
        """ Init based on where clause"""
        key_cols = dict(zip(("src", "tgt"), self._get_key_columns(), strict=True))
        return tuple(
            TableSegment(
                database=info["engine"],
                table_path=tuple(info["table"].split(".")),
                bisection_columns=tuple(info["bisection_cols"]),
                key_columns=tuple(key_cols[side]),
                columns=info["columns"],
                where=(info["where_clause"] or None) if with_where else None,
            )
            for side, info in (("src", self.src_info), ("tgt", self.tgt_info))
        )

    # Build the diffdb Source and Target Segments
    def get_table_segments(self):
        """Source and target TableSegments; also checks the row counts and builds the where clauses."""
        # diffdb column definitions (transform rules; diffdb-core finds the datatypes)
        self.src_info["columns"], self.tgt_info["columns"] = build_segment_columns(self.config, self.src_info, self.tgt_info)
        # Do an overall count check using Base Table Segment without where clause
        src_tbl_segment, tgt_tbl_segment = self._init_table_segments(with_where=False)
        log_segment_datatypes(self.config, src_tbl_segment, tgt_tbl_segment)
        src_count = src_tbl_segment.count()
        tgt_count = tgt_tbl_segment.count()
        if src_count != tgt_count:
            log(f"[ERROR] Row Count Mismatch Between Source & Target | src_count={src_count} tgt_count={tgt_count}")
        else:
            log(f"[🔰] Row Count Equal Between Source & Target | src_count={src_count} tgt_count={tgt_count}")
        # Get the Where Clause
        self.get_where_clause(src_count, tgt_count)
        # Save the Row Counts before Load
        self.src_info["row_counts"] = src_count
        self.tgt_info["row_counts"] = tgt_count
        # Set the Where Clause After doing an Overall count validation
        return self._init_table_segments(with_where=True)

    # Diff the Tables and Stored the Results
    def diff_tables(self, src_tbl_segment, tgt_tbl_segment, error_limit=DEFAULT_ERROR_LIMIT, bisection_factor=DEFAULT_BISECTION_FACTOR):
        log("######### Starting Diff Comparison", True, True)
        self.params["error_limit"] = error_limit
        self.params["bisection_factor"] = bisection_factor
        log("[INFO] User Name: {username} | run_id: {run_id} | Start: {start_timestamp}".format(**self.run_info))
        log("[PARAM] error_limit: {error_limit} | bisection_factor: {bisection_factor}".format(**self.params))
        # Get any differences if any
        diff_result = diff_tables(
            src_tbl_segment,
            tgt_tbl_segment,
            skip_sort_results=False,
            allow_empty_tables=True,
            bisection_factor=bisection_factor,
            bisection_threshold=BISECTION_THRESHOLD,
            threaded=False,
        )
        # Summarize the Resuls
        try:
            self.summarize_results(diff_result)
        finally:
            diff_result.close()

    def summarize_results(self, diff_result):
        # Pair Source & Target rows by key inside diffdb; stops the diff once error_limit keys differ
        summary = diff_result.summarize(limit=self.params["error_limit"])
        # [DEBUG] Save Result for Debugging Purposes
        self.diff_result = diff_result  # kept for debugging in the notebook
        self.diff_summary = summary
        # Get the Total Duration for run
        self.run_info["duration"] = time.monotonic() - self.run_info["start_time"]
        log(f"[INFO] Diff Run Duration: {self.run_info['duration']:.0f} seconds", True, True)
        # Save the Thread Logs from diff_result & Enrich with details and return batched_diff flag
        batched_diff_flag = db_logger.save_thread_logs(diff_result.get_queries_and_checksums(), self.run_info)
        # Get the DB Config
        ordered_config = get_ordered_db_config(self.config, self.params, self.src_info, self.tgt_info)
        # Summarize the DB Result
        result, status_counts = build_run_result(summary)
        status_counts["src_row_counts"] = self.src_info["row_counts"]
        status_counts["tgt_row_counts"] = self.tgt_info["row_counts"]
        # Build the comments based on all all flags
        self.status = build_status_dict(summary, diff_result.stats, status_counts, self.params, batched_diff_flag)
        # Save the Run Log with Differences & Status
        db_logger.save_run_log(ordered_config, result, self.status, self.run_info, self.src_info, self.tgt_info)
