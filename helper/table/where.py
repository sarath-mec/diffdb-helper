"""Source/target WHERE clauses from the table config's `where_clause` (incl. #AUTO_KEY-N and #CLEAN_KEY)."""

import re

from helper.reporting.console import log
from helper.table import InvalidError

AUTO_KEY = "#AUTO_KEY-"
CLEAN_KEY = "#CLEAN_KEY"


def _side_columns(scol, tcol, src_info, tgt_info):
    """Column (or its transform rule) on each side."""
    return src_info["transform_columns"].get(scol, f'"{scol}"'), tgt_info["transform_columns"].get(tcol, f'"{tcol}"')


def _auto_key_conditions(param_where_clause, diff_config, src_info, tgt_info, tgt_count, tgt_src_cols):
    """Key >= the first key of the last 1/N of the target table (found scanning the keys backwards)."""
    tgt_key_cols = tgt_info["key_cols"]
    batch_count = int(re.search(r'#AUTO_KEY-(\d+)', param_where_clause).group(1))
    # Faster: Scan Backwards (ORDER BY DESC)
    # We want the last batch, so we don't need to skip through 90% of the table from the beginning.
    offset = tgt_count // batch_count
    log(f"[🔰] Evaluating {param_where_clause} | Batch Key Offset: {offset}")
    boundary_query = tgt_info["profile"].query(
        "auto_key_boundary",
        table=tgt_info["table"],
        key_columns=", ".join(tgt_key_cols),
        key_columns_desc=", ".join(f"{c} DESC" for c in tgt_key_cols),
        offset=offset,
    )
    boundary = tgt_info["engine"].query(boundary_query)[0]
    src_conditions, tgt_conditions = [], []
    for i, tcol in enumerate(tgt_key_cols):
        scol = tgt_src_cols[tcol]
        category = diff_config["src_tgt_types"][scol]["src"]
        src_literal = src_info["profile"].literal(category, boundary[i])
        tgt_literal = tgt_info["profile"].literal(category, boundary[i])
        if src_literal is None or tgt_literal is None:
            raise InvalidError(f"[WHERE_CLAUSE] Unsupported Datatype for {scol}: {category} (no `literals` entry in its helper profile)")
        scol_sql, tcol_sql = _side_columns(scol, tcol, src_info, tgt_info)
        src_conditions.append(f"{scol_sql} >= {src_literal}")
        tgt_conditions.append(f"{tcol_sql} >= {tgt_literal}")
    # Append the Where Clause
    return " AND ".join(src_conditions), " AND ".join(tgt_conditions)


def _clean_key_conditions(diff_config, src_info, tgt_info, tgt_src_cols):
    """STRING key values made only of the allowed characters (profile `clean_key_condition`)."""
    src_conditions, tgt_conditions = [], []
    for tcol in tgt_info["key_cols"]:
        scol = tgt_src_cols[tcol]
        if diff_config["src_tgt_types"][scol]["src"] == "STRING":
            # Since key column it won't be NULL, Adding COALESCE to match NULL and string behavior across Oracle and PostgreSQL
            scol_sql, tcol_sql = _side_columns(scol, tcol, src_info, tgt_info)
            src_conditions.append(src_info["profile"].clean_key_condition.format(col=scol_sql))
            tgt_conditions.append(tgt_info["profile"].clean_key_condition.format(col=tcol_sql))
    # Append the Where Clause
    return " AND ".join(src_conditions), " AND ".join(tgt_conditions)


# Pieces of a where clause: a string literal (kept), a quoted identifier, or a word not inside another word or after a
# `.` (a qualified name) and not before a string literal (a typed literal such as DATE '2024-01-01')
_WHERE_TOKENS = re.compile(r"""'(?:[^']|'')*'|"(?P<quoted>[^"]+)"|(?<![\w$#.])(?P<word>[A-Za-z_][\w$#]*)(?!\s*')""")


def _translate_columns(param_where_clause, src_tgt_cols, src_info, tgt_info):
    """Same clause on both sides, with each source column name (any case, quoted or not, anywhere in the clause:
    `COL>5`, `TRUNC(COL)`) replaced by that side's column/transform rule. String literals are left alone."""
    def side_sql(side):
        def replace(match):
            name = match.group("quoted") or match.group("word")
            scol = next((c for c in (name, name.upper(), name.lower()) if c in src_tgt_cols), None) if name else None
            if scol is None:
                return match.group(0)
            return _side_columns(scol, src_tgt_cols[scol], src_info, tgt_info)[side]
        return replace
    return _WHERE_TOKENS.sub(side_sql(0), param_where_clause), _WHERE_TOKENS.sub(side_sql(1), param_where_clause)


# Build the Where Clause using Transform Columns or overidden with specific "src" or "tgt" where clause
def build_where_clause(param_where_clause, diff_config, src_info, tgt_info, tgt_count):
    """({name: source condition}, {name: target condition}); names: AUTO_KEYS, CLEAN_KEY or PARAMETER."""
    src_where, tgt_where = {}, {}
    if not param_where_clause:
        return src_where, tgt_where
    src_tgt_cols = diff_config["src_tgt_cols"]
    if isinstance(param_where_clause, dict):
        if "src" not in param_where_clause or "tgt" not in param_where_clause:
            raise InvalidError(f"[WHERE_CLAUSE] A where_clause dict needs `src` and `tgt`: {param_where_clause}")
        src_where["PARAMETER"], tgt_where["PARAMETER"] = param_where_clause["src"], param_where_clause["tgt"]
    # Auto Key or Clean Key Option
    elif AUTO_KEY in param_where_clause or CLEAN_KEY in param_where_clause:
        if not tgt_info["key_cols"]:
            raise InvalidError(f"[WHERE_CLAUSE] Target Key Columns Needed for #AUTO_KEY/#CLEAN_KEY - {tgt_info['table']}")
        tgt_src_cols = {v: k for k, v in src_tgt_cols.items()}
        if AUTO_KEY in param_where_clause:
            src_where["AUTO_KEYS"], tgt_where["AUTO_KEYS"] = _auto_key_conditions(
                param_where_clause, diff_config, src_info, tgt_info, tgt_count, tgt_src_cols)
        if CLEAN_KEY in param_where_clause:
            src_where["CLEAN_KEY"], tgt_where["CLEAN_KEY"] = _clean_key_conditions(diff_config, src_info, tgt_info, tgt_src_cols)
    else:
        src_where["PARAMETER"], tgt_where["PARAMETER"] = _translate_columns(param_where_clause, src_tgt_cols, src_info, tgt_info)
    log("[PARAM] Evaluated Source & Target Where Clauses:")
    # Loop and format with a custom delimiter
    for key, condition in src_where.items():
        log(f"  [🔰] {key} : {condition} | {tgt_where[key]}")
    return src_where, tgt_where
