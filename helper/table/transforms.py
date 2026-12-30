"""Per-column transform rules: the table config's `transform_rules`, else the migration profile's automatic rules."""

from tabulate import tabulate

from helper.config.profiles import ColumnFacts, MigrationProfile
from helper.reporting.console import log


#===========================================================================================================
# Build Column Transform Rules according to logic
#-----------------------------------------------------------------------------------------------------------
def _wrap(rule):
    return f"({rule})" if rule else None


# Get Column Transform Rules according Overriden Rules and Automatic Rules
def _column_rules(explicit, facts: ColumnFacts, migration: MigrationProfile):
    """(src_rule, tgt_rule, warning) templates for one column pair, before {col}/{tz} are filled."""
    if explicit:
        if isinstance(explicit, dict):
            return _wrap(explicit.get("src")), _wrap(explicit.get("tgt")), None
        return _wrap(explicit), _wrap(explicit), None
    rule = migration.auto_rule(facts)
    if rule is None:
        return None, None, None
    return _wrap(rule.src), _wrap(rule.tgt), rule.warning


# Get Column Transform Rules and add Bisection Column Collate Fix for ANSI PostgreSQL (migration profile rule)
def build_transform_columns(transform_rules, diff_config, src_info, tgt_info, migration: MigrationProfile):
    """{source column: SQL} and {target column: SQL} for the columns that need a transform."""
    src_tz = src_info["tz"]
    tgt_tz = tgt_info["tz"]
    src_transform_columns = {}
    tgt_transform_columns = {}
    summary = []
    for scol, tcol in diff_config["src_tgt_cols"].items():
        types = diff_config["src_tgt_types"][scol]
        facts = ColumnFacts(
            **types,
            bisection=scol in src_info["bisection_cols"],  # Bisection column issue with PostgreSQL ANSI Collation
            src_tz=bool(src_tz),
        )
        src_rule, tgt_rule, warning = _column_rules(transform_rules.get(scol), facts, migration)
        fill = {"src_native": types["src_native"], "tgt_native": types["tgt_native"]}
        if src_rule:
            src_transform_columns[scol] = src_rule.format(col=scol, tz=src_tz, **fill)
        if tgt_rule:
            tgt_transform_columns[tcol] = tgt_rule.format(col=tcol, tz=tgt_tz, **fill)
        if warning:
            log(f"[WARNING] {warning.format(src_col=scol, tgt_col=tcol)}")
        if src_rule or tgt_rule:
            summary.append({"Source Rule": src_transform_columns.get(scol, scol), "Target Rule": tgt_transform_columns.get(tcol, tcol)})
    if summary:
        log("########## Column Transformation Rules Summary")
        log(tabulate(summary, headers="keys", tablefmt="psql"))
    return src_transform_columns, tgt_transform_columns
