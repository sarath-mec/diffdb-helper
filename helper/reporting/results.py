"""Run-log content built from a diffdb summary: column config, per-key result, status and console summary."""

from tabulate import tabulate

from helper.reporting.console import log
from helper.workspace import log_schema


#===========================================================================================================
# Get the Config in a useful way for Logging
#-----------------------------------------------------------------------------------------------------------
def get_ordered_db_config(config, params, src_info, tgt_info):
    src_tgt_config = []
    tgt_cols_order = []
    # Build the Target Column Order as Bisection Columns is first in result then followed by src_tgt_cols order
    src_tgt_cols_order = list(zip(src_info["bisection_cols"], tgt_info["bisection_cols"]))
    src_tgt_cols_order.extend([ (scol, tcol) for scol, tcol in config["src_tgt_cols"].items() if (scol, tcol) not in src_tgt_cols_order ])
    for (scol, tcol) in src_tgt_cols_order:
        row_dict = {}
        row_dict["src_rule"] = src_info["transform_columns"].get(scol, scol)
        row_dict["sdtype"] = config["src_tgt_types"][scol]["src"]
        row_dict["tgt_rule"] = tgt_info["transform_columns"].get(tcol, tcol)
        row_dict["tdtype"] = config["src_tgt_types"][scol]["tgt"]
        if scol in src_info["key_cols"]:
            row_dict["key"] = True
        if scol in src_info["bisection_cols"]:
            row_dict["bisection"] = True
        tgt_cols_order.append(tcol)
        src_tgt_config.append(row_dict)
    # Build the Config
    config = { "src_tgt_config": src_tgt_config, "tgt_cols_order": tgt_cols_order }
    config["params"] = {k: v for k, v in params.items() if v}
    return config

#===========================================================================================================
# Run Log Result from the diffdb summary (rows are paired by key inside diffdb)
#-----------------------------------------------------------------------------------------------------------
# diffdb summary kinds -> Run Log match_flag
def _match_flag(key_diff):
    src_count = len(key_diff.source_rows)
    tgt_count = len(key_diff.target_rows)
    if key_diff.kind == "changed":
        return "BOTH[1]"
    if key_diff.kind == "duplicate_key":
        return f"*SOURCE[{src_count}]:TARGET[{tgt_count}]"
    return f"SOURCE[{src_count}]" if src_count else f"TARGET[{tgt_count}]"

def build_run_result(summary):
    """Run Log `result` list and status counts from a diffdb DiffSummary (keys/columns use target names)."""
    tgt_key_cols = summary.target_key_columns
    result = []
    for key_diff in summary.key_diffs:
        keys = [(c, key_diff.key[i]) for i, c in enumerate(tgt_key_cols)]
        if key_diff.kind == "changed":
            diff = {cd.target_column: (cd.source_value, cd.target_value) for cd in key_diff.column_diffs}
        else:
            src_row_log = "\n".join([ f'{row}' for row in key_diff.source_rows ])
            tgt_row_log = "\n".join([ f'{row}' for row in key_diff.target_rows ])
            diff = {"#rows#": (src_row_log, tgt_row_log)}
        result.append({ "match_flag": _match_flag(key_diff), "keys": keys, "diff": diff })
    status_counts = {"different": summary.changed, "src_extra": summary.source_only, "tgt_extra": summary.target_only}
    return result, status_counts

#===========================================================================================================
# Build Final Status Dictionary to Log to Database
#-----------------------------------------------------------------------------------------------------------
def build_status_dict(summary, stats, status_counts, params, batched_diff_flag):
    # Final Counts Update
    status_counts["src_scanned"] = summary.source_scanned if summary.source_scanned is not None else -1
    status_counts["tgt_scanned"] = summary.target_scanned if summary.target_scanned is not None else -1
    status_counts["unchanged"] = status_counts["src_scanned"] - status_counts["src_extra"] - status_counts["different"]
    status_counts["total_diff"] = status_counts["different"] + status_counts["src_extra"] + status_counts["tgt_extra"]
    # Determine the Comments
    comments = "**Filtered**" if params["where_clause"] else "Full Table"
    comments += " & **Column Skip**" if params["ignored_cols"] else ""
    comments += " & **Mismatch OK**" if params["mismatch_cols"] else ""
    comments += "" if batched_diff_flag else " (No Batch)"
    many_to_many_msg = " [many-to-many]" if summary.duplicate_keys else ""
    comments += many_to_many_msg
    # Determine the Status
    tool_final_msg = f"# Rows = {status_counts['src_row_counts']} # Scanned = {status_counts['src_scanned']}"
    if status_counts["src_row_counts"] != status_counts["tgt_row_counts"]:
        tool_final_msg += f" ! Rows Slip : {status_counts['src_row_counts'] - status_counts['tgt_row_counts']}"
    if summary.raw_rows != status_counts["total_diff"]:
        tool_final_msg += f" ! Tool False Negatives : {summary.raw_rows}"
    # Print Final Log
    if summary.limit_reached:
        status = f"[CRITICAL] Diff Count = {status_counts['total_diff']} !Limit Reached{tool_final_msg}"
    elif status_counts["total_diff"]:
        status = f"[ERROR] Diff Count = {status_counts['total_diff']}{tool_final_msg}"
    elif status_counts["src_scanned"] == status_counts["tgt_scanned"]:
        status = f"[SUCCESS] All Matching{tool_final_msg}"
    else:
        status = f"[WARNING] Scanned Slip : {status_counts['src_scanned'] - status_counts['tgt_scanned']}{tool_final_msg}"
    # Summary status dict defintion
    final_status_dict = {
                            "stats": stats,
                            "counts": status_counts,
                            "comments": comments,
                            "status": status,
                        }
    return final_status_dict

#===========================================================================================================
# Console summary of a run
#-----------------------------------------------------------------------------------------------------------
# Show Final Summary Output
def show_final_summary(run_id, src_conn, tgt_conn, src_table, tgt_table, status):
    schema = log_schema()
    log(f"SELECT * FROM {schema}.run_summary WHERE run_id = {run_id};")
    log(f"SELECT * FROM {schema}.column_diffs WHERE run_id = {run_id};",True)
    log(f"{src_table} : {tgt_table} | {status['status']} | {status['comments']}")
    status_counts = status["counts"]
    counts = {
        "conn": [src_conn, tgt_conn],
        "unchanged_rows": [status_counts["unchanged"],status_counts["unchanged"]],
        "different_rows": [status_counts["different"],status_counts["different"]],
        "extra_rows": [status_counts["src_extra"],status_counts["tgt_extra"]],
        "total_scanned": [status_counts["src_scanned"],status_counts["tgt_scanned"]],
        "total_rows": [status_counts["src_row_counts"],status_counts["tgt_row_counts"]],
        }
    log(tabulate(counts, headers="keys", tablefmt="psql"))
