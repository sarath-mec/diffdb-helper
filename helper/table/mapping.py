"""Match source and target columns, keys and bisection columns (SchemaCompare)."""

from tabulate import tabulate

from helper.config.settings import MAX_ASSUMED_KEYS
from helper.reporting.console import log
from helper.table import InvalidError
from helper.table.catalog import get_column_schema_info


#===========================================================================================================
# Sub Functions used in SchemaCompare._match_src_tgt_schema
#-----------------------------------------------------------------------------------------------------------
# Get matching target column
def _find_matching_tgt_col(scol, tgt_cols_info, renamed_cols):
    """Target column for a source column (renamed_cols override, case-insensitive), or (None, {})."""
    # Target Details from Renamed Lookup Override
    lcol = renamed_cols.get(scol.lower(), "").lower() or renamed_cols.get(scol.upper(), scol).lower()
    # Get matching target column
    for tcol, tcol_info in tgt_cols_info.items():
        if tcol.lower() == lcol:
            return tcol, tcol_info
    return None, {}


# Build row_dict with Target Columns
def _build_row(scol, tcol, scol_info, tcol_info):
    row = {
        "Source Column": scol,
        "Target Column": tcol,
        "Column Info": None,
        "Comments": [],
        "Source DataType": scol_info["otype"],
        "Target DataType": tcol_info["otype"] if tcol else None,
        "Source Type": scol_info["dtype"],
        "Target Type": tcol_info["dtype"] if tcol else None,
    }
    if scol_info["ignored"]:
        row["Comments"].append("Skip:Ignored")
    if not tcol and scol_info["mismatch"]:
        row["Comments"].append("Skip:Mismatch")
    if tcol and tcol.lower() != scol.lower():
        row["Comments"].append("*Overridden*")
    return row


# Check if a column is a bisection column if param is passed
def _is_bisection_col(scol, src_key_cols, bisection_cols):
    if not bisection_cols:
        return scol in src_key_cols
    return any(b.lower() == scol.lower() for b in bisection_cols)


# Return the Column Info according to condition
def _get_col_info(scol, tcol, src_key_cols, tgt_key_cols, scol_info, tcol_info):
    s_null = scol_info.get("nullable")
    t_null = tcol_info.get("nullable")
    if scol in src_key_cols and tcol in tgt_key_cols:
        return "*Both*: Primary Key"
    if scol in src_key_cols:
        return "*Source*: Primary Key"
    if tcol in tgt_key_cols:
        return "*Target*: Primary Key"
    if s_null and t_null:
        return "Null Allowed"
    if s_null:
        return "*Source*: Null Allowed"
    if tcol and t_null:
        return "*Target*: Null Allowed"
    return None


# Assume Primary Keys based on Integer Columns, particularly for views
def _assume_src_keys_using_int_columns(src_cols_info, tgt_cols_info, valid_src_tgt_cols):
    """Integer columns as keys (e.g. for views): *_SK / *_ID columns first, at most MAX_ASSUMED_KEYS."""
    int_cols = [
        scol for scol, sinfo in src_cols_info.items()
        if sinfo["dtype"] == "INTEGER"
        or (scol in valid_src_tgt_cols and tgt_cols_info[valid_src_tgt_cols[scol]]["dtype"] == "INTEGER")
    ]
    if not int_cols:
        return []
    # Assume source keys from SK and ID columns and then go to other columns
    id_cols = [c for c in int_cols if c.lower().endswith(("_sk", "_id"))]
    src_key_cols = (id_cols + [c for c in int_cols if c not in id_cols])[:MAX_ASSUMED_KEYS]
    log(f"[WARNING] No Primay Keys Found. Assuming Integer Columns as Key | {src_key_cols}")
    return src_key_cols


#===========================================================================================================
# Schema Compare Class using DB Metadata to validate schema
#-----------------------------------------------------------------------------------------------------------
class SchemaCompare:
    """Fills config["src_tgt_cols"] / config["src_tgt_types"] and the key and bisection columns of src_info / tgt_info."""

    def __init__(self, src_info, tgt_info):
        self.src_info = src_info
        self.tgt_info = tgt_info

        # Other Config Params passed into validate_schema()
        self.params = {}
        self.config = {}

    # Match source & target columns; fills config["src_tgt_types"]
    def _match_src_tgt_schema(self, src_cols_info, tgt_cols_info, src_key_cols, tgt_key_cols):
        # Source Focussed Variables
        src_tgt_mapping = []
        valid_src_tgt_cols = {}
        src_bisection_cols = []
        for scol, scol_info in src_cols_info.items():
            # Find matching Target columns
            tcol, tcol_info = _find_matching_tgt_col(scol, tgt_cols_info, self.params["renamed_cols"])
            # Build Base Row Dict with Comments
            row = _build_row(scol, tcol, scol_info, tcol_info)
            # Check if bisection column
            if _is_bisection_col(scol, src_key_cols, self.params["bisection_cols"]):
                row["Comments"].append("#Bisection#")
                src_bisection_cols.append(scol)
            # Populate Column Information
            row["Column Info"] = _get_col_info(scol, tcol, src_key_cols, tgt_key_cols, scol_info, tcol_info)
            # Updating Comments
            if "Skip:Ignored" not in row["Comments"]:
                if tcol:
                    self.config["src_tgt_types"][scol] = {
                        "src": scol_info["dtype"], "tgt": tcol_info["dtype"],              # categories
                        "src_native": scol_info["otype"], "tgt_native": tcol_info["otype"],  # catalog types
                    }
                    valid_src_tgt_cols[scol] = tcol
                elif "Skip:Mismatch" not in row["Comments"]:  # Only add if it is ok to mimatch
                    row["Comments"].append("Skip:Extra-Source")
            src_tgt_mapping.append(row)
        # Remaining Columns: Target columns without a source column
        mapped_tgt_cols = {row["Target Column"] for row in src_tgt_mapping}
        for tcol, tcol_info in tgt_cols_info.items():
            if tcol not in mapped_tgt_cols:
                comment = "Skip:Ignored" if tcol_info["ignored"] else ("Skip:Mismatch" if tcol_info["mismatch"] else "Skip:Extra-Target")
                src_tgt_mapping.append({
                    "Comments": [comment], "Source Column": None, "Source DataType": None,
                    "Target Column": tcol, "Target DataType": tcol_info["dtype"],
                })
        # Final comments combine
        all_comments = {c for row in src_tgt_mapping for c in row["Comments"]}
        for row in src_tgt_mapping:
            row["Comments"] = " | ".join(row["Comments"])
        # Final Logging
        log("########## Source & Target Column Mapping")
        log(tabulate(src_tgt_mapping, headers="keys", tablefmt="psql"))
        if "Skip:Ignored" in all_comments:
            log("**Note: Ignored Columns would be excluded from validation")
        # Mismatched columns between source and target
        if "Skip:Extra-Source" in all_comments or "Skip:Extra-Target" in all_comments:
            raise InvalidError("[CRITCIAL] Mismatched Columns found between Source and Target")
        return valid_src_tgt_cols, src_bisection_cols

    # Main Wrapper to Validate Schema according to params and config
    def validate_schema(self, params, config):
        # Assigning the params
        self.params = params
        self.config = config
        # Get source and Target Schema with PK
        catalog_args = (params["keys_override"], params["ignored_cols"], params["mismatch_cols"])
        src_cols_info, src_key_cols = get_column_schema_info(self.src_info, *catalog_args)
        tgt_cols_info, tgt_key_cols = get_column_schema_info(self.tgt_info, *catalog_args)
        # Get the Valid Source Target Columns and Datatype Dictionary
        valid_src_tgt_cols, src_bisection_cols = self._match_src_tgt_schema(src_cols_info, tgt_cols_info, src_key_cols, tgt_key_cols)
        self.config["src_tgt_cols"] = valid_src_tgt_cols
        # Keys: from either side, else assumed from integer columns
        if not src_key_cols and not tgt_key_cols:
            log("[WARNING] No Primay Keys Found. Pass `keys_override` parameter | Required for final output summary")
            src_key_cols = _assume_src_keys_using_int_columns(src_cols_info, tgt_cols_info, valid_src_tgt_cols)
        if not src_key_cols:
            valid_tgt_src_cols = {tcol: scol for scol, tcol in valid_src_tgt_cols.items()}
            src_key_cols = [valid_tgt_src_cols[c] for c in tgt_key_cols]
            log("[WARNING] No Keys in Source. Overriding with Target Keys")
        elif not tgt_key_cols:
            tgt_key_cols = [valid_src_tgt_cols[c] for c in src_key_cols]
            log("[WARNING] No Keys in Target. Overriding with Source Keys")
        # Validate Primary Keys
        if not src_key_cols:
            raise InvalidError("[CRITICAL]: Empty Source Keys")  # Should not happen
        if len(src_key_cols) != len(tgt_key_cols):
            raise InvalidError(f"[ERROR]: Source and Target Keys do not match | {src_key_cols} != {tgt_key_cols}")
        # Assign the validated keys
        self.src_info["key_cols"] = src_key_cols
        self.tgt_info["key_cols"] = tgt_key_cols
        # Get the Bisection Columns, if present, else keys
        if self.params["bisection_cols"]:
            tgt_bisection_cols = [valid_src_tgt_cols[c] for c in src_bisection_cols]
            if len(tgt_bisection_cols) != len(self.params["bisection_cols"]):
                raise InvalidError(f"[ERROR]: Bisection Columns not found in Table | {src_bisection_cols} | {tgt_bisection_cols}")
        else:
            src_bisection_cols = src_key_cols
            tgt_bisection_cols = tgt_key_cols
        # Validate Bisection Columns
        if not src_bisection_cols:
            raise InvalidError("[ERROR]: No Bisection Columns Found | Override using `bisection_cols` parameter")
        if len(src_bisection_cols) != len(tgt_bisection_cols):
            raise InvalidError(f"[ERROR]: Source and Target Bisection columns do not match | {src_bisection_cols} != {tgt_bisection_cols}")
        self.src_info["bisection_cols"] = src_bisection_cols
        self.tgt_info["bisection_cols"] = tgt_bisection_cols
        if src_key_cols != src_bisection_cols:
            log(f"[PARAM] Key Index Column Order: {src_key_cols} | {tgt_key_cols}")
        log(f"[PARAM] Bisection Column Order: {src_bisection_cols} | {tgt_bisection_cols}")
