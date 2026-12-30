"""Read a table's columns and primary key from the catalog, using the queries of its dialect profile."""

import pandas as pd

from helper.reporting.console import log
from helper.table import InvalidError


def _is_listed(col, names):
    """Case-insensitive membership (config names are written in either case)."""
    return col.lower() in names or col.upper() in names


#===========================================================================================================
# Column Schema Info with Datatype Mapping (dialect profile `type_categories`)
#-----------------------------------------------------------------------------------------------------------
# Get column Datatype mapping according to the dialect profile
def _classify_columns(cols_df, profile, ignored_cols, mismatch_cols):
    """{column: {otype, dtype (category), nullable, ignored, mismatch}}"""
    # Reset index to Column Name
    # Checking uniqueness of columns in index mode using to_dict as it errors out
    cols_info = cols_df.set_index("COLUMN_NAME").to_dict(orient="index")  # errors on duplicate column names
    all_case_list = [c.lower() for c in cols_info] + [c.upper() for c in cols_info]  # Case Insenstive
    # Checking missing ignored columns
    missing_ignored_cols = [col for col in ignored_cols if col not in all_case_list]
    if missing_ignored_cols:
        log(f"[WARNING] [{profile.name}] Ignored Columns {missing_ignored_cols} not found in Columns")
    result = {}
    for col, info in cols_info.items():
        otype = info["DATA_TYPE"].upper()
        result[col] = {
            "otype": otype,
            "dtype": profile.category(otype),
            "nullable": bool(info["NULLABLE"]),
            "ignored": _is_listed(col, ignored_cols),  # Case Insenstive
            "mismatch": _is_listed(col, mismatch_cols),  # Case Insenstive
        }
    return result


# Get Column Schem Information
def get_column_schema_info(db_info, keys_override, ignored_cols, mismatch_cols):
    """Columns (see _classify_columns) and key columns of db_info["table"]; keys_override replaces the PK."""
    profile = db_info["profile"]
    results = db_info["engine"].query(profile.query("columns", table=db_info["table"]))
    cols_df = pd.DataFrame(results.rows, columns=[c.upper() for c in results.columns])
    if cols_df.empty:
        raise InvalidError(f"[ERROR]: {db_info['dialect']} Table {db_info['table']} does not exist")
    # Override Keys if available
    if keys_override:
        pk_cols = [profile.case(c) for c in keys_override]
        log(f"[PARAM] [{db_info['dialect']}] Overidden Primary Keys: {pk_cols}")
    # Get the Actual Primary keys
    else:
        pk_cols = [row[0] for row in db_info["engine"].query(profile.query("primary_key", table=db_info["table"]))]
    return _classify_columns(cols_df, profile, ignored_cols, mismatch_cols), pk_cols
