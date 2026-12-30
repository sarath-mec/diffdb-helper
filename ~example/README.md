# Example workspace

A starting point for running validations. Copy these files to the repository root (the default workspace), fill in your
connections and tables, and open the notebooks from there.

| File | What it is |
| :--- | :--- |
| [`connections.py`](connections.py) | your databases: connection name → connection settings |
| [`table-config.json`](table-config.json) | the tables to compare and how |
| [`diffdb-complete.ipynb`](diffdb-complete.ipynb) | batch run: every table in `table-config.json` |
| [`diffdb-debug.ipynb`](diffdb-debug.ipynb) | one table, step by step |

## Connections

Each entry in `CONN_CONFIG` has a `driver` (`oracle` or `postgresql`). The other keys are passed as-is to that
driver's connect function, so they use the driver's own names:

| Driver | Library | Keys |
| :--- | :--- | :--- |
| `oracle` | python-oracledb | `user`, `password`, `dsn` (or `host`, `port`, `database`) |
| `postgresql` | psycopg2 | `host`, `port`, `database`, `user`, `password` |

The password key is `password` for both (`pass` is rejected by psycopg2).

A connection name may end in a timezone offset when the source stores local time and the target stores UTC: the whole
hours added to the source's time to get UTC, e.g. `ORCL-SALESP(+4 hours)` for a source on UTC-4 or `ORCL-SALESP(-2 hours)`
for one on UTC+2 (`hour` or `hours`, up to two digits).

Run results are written to the reserved `LOG_DB` connection, in its `schema` (default `report`; create its tables with [`~ddls/`](../~ddls/)).

## Tables

`table-config.json` maps `"<tgt_schema>.<tgt_table>"` to its settings, at minimum `src_table`. The optional
`"#IGNORED_TABLES"` entry lists source tables to skip, with a reason. Every other option (`keys_override`,
`where_clause`, `transform_rules`, …) is described in the main README's
[Configuration JSON Reference](../README.md#configuration-json-reference).

## Running

From the repository root:

```bash
cp ~example/connections.py ~example/*.ipynb .    # the root connections.py is gitignored: it holds your passwords
mkdir -p product_configs && cp ~example/table-config.json product_configs/<product>.json
```

Then set the table config file in the notebook and run it from the root. To keep your workspace somewhere else, copy
the files there and set `DIFFDB_WORKSPACE` to that folder.
