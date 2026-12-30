"""diffdb `columns` definitions: each column's transform rule. diffdb-core finds the datatypes itself, from the
types the database reports for the column or its rule; the helper only gives a scale to unscaled numbers."""

from diffdb import types as sql_types
from tabulate import tabulate

from helper.config.settings import UNSCALED_NUMBER_SCALE
from helper.reporting.console import log

# Declared for a number the database reports without a scale (Oracle LENGTH(), CASE ... THEN 1, plain NUMBER;
# PostgreSQL plain numeric): diffdb rejects those. Both dialects parse NUMERIC(p,s) as a decimal.
_SCALED_NUMBER = "NUMERIC(38,{scale})"


def _column_sql(col, rule):
    return rule or f'"{col}"'


def _reported_types(info, columns):
    """{column: native type name or None} the database reports for each column (or its rule), as diffdb-core does:
    from the result metadata of a query returning no rows."""
    exprs = ", ".join(_column_sql(col, rule) for col, rule in columns.items())
    types = info["engine"].describe(f"SELECT {exprs} FROM {info['table']} WHERE 1=0")
    return dict(zip(columns, types, strict=True))


def _unscaled(coltype):
    return isinstance(coltype, sql_types.Decimal) and coltype.precision is None


def _scale_of(coltype):
    """Fractional digits of a scaled number type (a boolean is hashed as 1/0), else None."""
    if isinstance(coltype, sql_types.Integer | sql_types.Boolean):
        return 0
    if isinstance(coltype, sql_types.Decimal):
        return coltype.precision
    return None


def _declared_scale(side, col, other_type):
    """Scale for an unscaled number: the other side's, else UNSCALED_NUMBER_SCALE (with a warning)."""
    scale = _scale_of(other_type)
    if scale is not None:
        log(f"[INFO] [{side}] {col} has no scale: compared with {scale} fractional digits, as the other side")
        return scale
    log(f"[WARNING] [{side}] {col} has no scale: compared with {UNSCALED_NUMBER_SCALE} fractional digits "
        f"(UNSCALED_NUMBER_SCALE){', as a whole number' if UNSCALED_NUMBER_SCALE == 0 else ''}")
    return UNSCALED_NUMBER_SCALE


def build_segment_columns(diff_config, src_info, tgt_info):
    """diffdb `columns` dicts {name: {"transform_rule": ...}} for source and target, in the same order.

    No datatype is given, so diffdb-core takes the type the database reports, except for numbers reported without
    a scale (which diffdb rejects): they get one, see _declared_scale.
    """
    pairs = list(diff_config["src_tgt_cols"].items())
    src_rules = {scol: src_info["transform_columns"].get(scol) for scol, _ in pairs}
    tgt_rules = {tcol: tgt_info["transform_columns"].get(tcol) for _, tcol in pairs}
    src_reported = _reported_types(src_info, src_rules)
    tgt_reported = _reported_types(tgt_info, tgt_rules)
    src_columns, tgt_columns = {}, {}
    for scol, tcol in pairs:
        stype = src_info["engine"].dialect.parse_type(src_reported[scol]) if src_reported[scol] else None
        ttype = tgt_info["engine"].dialect.parse_type(tgt_reported[tcol]) if tgt_reported[tcol] else None
        for side, col, rule, coltype, other, columns in (
            ("Source", scol, src_rules[scol], stype, ttype, src_columns),
            ("Target", tcol, tgt_rules[tcol], ttype, stype, tgt_columns),
        ):
            spec = {"transform_rule": rule} if rule else {}
            if _unscaled(coltype):
                spec["datatype"] = _SCALED_NUMBER.format(scale=_declared_scale(side, col, other))
            columns[col] = spec
    return src_columns, tgt_columns


def _diffdb_type(segment, col):
    """'<native type> -> <diffdb type>' as diffdb-core determined it for a segment column."""
    datatype = segment.datatypes[col]
    coltype = segment.database.dialect.parse_type(datatype)
    if isinstance(coltype, sql_types.Text):
        coltype = sql_types.String_VaryingAlphanum()  # diffdb hashes text as a plain string
    name = type(coltype).__name__.replace("String_VaryingAlphanum", "String")
    precision = getattr(coltype, "precision", None)
    return f"{datatype} -> {name}" + (f"({precision})" if precision is not None and name != "Integer" else "")


def log_segment_datatypes(diff_config, src_segment, tgt_segment):
    """Log each column pair's rule and the datatype diffdb-core determined for it (reported or declared)."""
    summary = []
    for scol, tcol in diff_config["src_tgt_cols"].items():
        src_spec, tgt_spec = src_segment.columns[scol], tgt_segment.columns[tcol]
        summary.append({
            "Source": src_spec.get("transform_rule") or scol,
            "Source diffdb Datatype": _diffdb_type(src_segment, scol) + (" *" if "datatype" in src_spec else ""),
            "Target": tgt_spec.get("transform_rule") or tcol,
            "Target diffdb Datatype": _diffdb_type(tgt_segment, tcol) + (" *" if "datatype" in tgt_spec else ""),
        })
    log("########## diffdb Datatypes (reported by the database; * declared by the helper)")
    log(tabulate(summary, headers="keys", tablefmt="psql"))
