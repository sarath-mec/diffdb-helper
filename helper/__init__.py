"""Automation wrapper around diffdb, driven by the user workspace (repo root or $DIFFDB_WORKSPACE; template in ~example/).

    config/           advanced: settings and the YAML profiles
    table/            table config -> TableSegment inputs: catalog, column matching, transform rules, types, where
    reporting/        console log(), run-log results, run ids and the DBLogger writing them to the logging DB
    workspace.py      finds the workspace and loads its connections.py
    engines.py        connection names -> diffdb engines
    table_compare.py  TableCompare: one table (diffdb-debug.ipynb)
    batch.py          diff_table_wrapper / print_final_run_summary (diffdb-complete.ipynb)
"""
