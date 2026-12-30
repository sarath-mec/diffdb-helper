# Advanced helper configuration (`helper/config/`)

**For advanced users.** Normal runs need no changes here: connections, passwords, product table configs and
the notebooks are in the workspace (see [`~example/`](../../~example/README.md)). This folder holds how the tool compares:
settings and the Oracle/PostgreSQL rules. The Python code elsewhere in `helper/` holds none of them.

| File | Holds |
| :--- | :--- |
| [`settings.py`](settings.py) | logging DB, per-table defaults, thresholds |
| [`dialects/<driver>.yaml`](dialects/) | per database type: catalog queries, type categories, literals |
| [`migrations/<src>-to-<tgt>.yaml`](migrations/) | per source → target pair: automatic transform rules |
| [`profiles.py`](profiles.py) | loads and validates the YAML profiles |

Per-table options (keys, bisection columns, `where_clause`, `transform_rules`, …) are in the product JSON configs
in `product_configs/`.

## `settings.py`

| Setting | Default | Meaning |
| :--- | :--- | :--- |
| `LOG_DB` | `PSQL-data_validation` (env `DIFFDB_LOG_DB`) | connection name (in `connections.py`) of the logging PostgreSQL DB |
| `LOG_SCHEMA` | `report` (env `DIFFDB_LOG_SCHEMA`) | schema holding `table_run_log`, `table_thread_log` and the views (`~ddls/`) |
| `DEFAULT_ERROR_LIMIT` | `1000` | stop after this many differing keys (`-1`: no limit); JSON `error_limit` overrides |
| `DEFAULT_BISECTION_FACTOR` | `32` | segments per bisection step; JSON `bisection_factor` overrides |
| `DEFAULT_THREAD_COUNT` | `1` | worker threads per DB connection; JSON `thread_count` overrides |
| `DEFAULT_SKIP_INTERVAL` | `1 DAY` | batch runs skip tables with a run in this PostgreSQL interval |
| `BISECTION_THRESHOLD` | `20000` | segments with fewer rows are downloaded and diffed in memory |
| `AUTO_KEY_MIN_ROWS` | `300000` | `#AUTO_KEY-N` is dropped for tables with fewer source rows |
| `UNSCALED_NUMBER_SCALE` | `5` | fractional digits compared for a number the database reports without a scale (plain `NUMBER` / `numeric`, Oracle `LENGTH()` / `CASE … THEN 1`), which diffdb rejects, when the other side has no scale either (otherwise it takes the other side's scale). Declared as `NUMERIC(38,5)`: differences beyond 5 decimals are rounded away, and a value with more than 33 integer digits makes PostgreSQL raise `numeric field overflow` (override that column with a cast). `0` compares whole numbers, as diffdb-core 0.1 did |
| `MAX_ASSUMED_KEYS` | `5` | integer columns assumed as keys when neither side has a primary key |

## YAML profiles

Profiles are validated when loaded: an unknown key, category, regex or `{placeholder}` raises
`ProfileError` naming the file and the problem. `tests/test_helper_profiles.py` loads every shipped profile.

| File | Selected by | Holds |
| :--- | :--- | :--- |
| `dialects/<driver>.yaml` | the connection's `driver` in `connections.py` (lower case) | catalog queries, type categories, SQL literals |
| `migrations/<src>-to-<tgt>.yaml` | the source and target drivers | automatic transform rules |

### Dialect profile (`dialects/<driver>.yaml`)

| Key | Meaning |
| :--- | :--- |
| `name` | Name used in logs (`ORACLE`, `POSTGRESQL`). |
| `identifier_case` | `upper` / `lower`: casing applied to `keys_override` columns and to `{schema}` in `queries.schema_objects`. |
| `queries.columns` | `{table}` → rows `COLUMN_NAME, NULLABLE (0/1), DATA_TYPE` in column order. |
| `queries.primary_key` | `{table}` → PK column names in key order. |
| `queries.schema_objects` | `{schema}` → table/view names (batch notebook: objects not scanned). |
| `queries.auto_key_boundary` | `{table}`, `{key_columns}`, `{key_columns_desc}`, `{offset}` → one key row (for `#AUTO_KEY-N`; run on the target). |
| `type_categories` | `CATEGORY: [regex, ...]`, regexes matched at the start of the upper-case catalog type. Categories are tried in file order and the first matching regex wins, so list a narrower category before a broader one (`TEXT` before `STRING`, `INTEGER` before `NUMBER`, `TIMESTAMPTZ` before `TIMESTAMP`); an unmatched type keeps its catalog name. A category may appear only once. Categories: `STRING TEXT INTEGER NUMBER TIMESTAMP TIMESTAMPTZ DATE BOOLEAN BYTES XML`. |
| `literals` | Category → SQL literal for `#AUTO_KEY` boundary values (`{value}`, e.g. `{value:%Y-%m-%d}`). |
| `clean_key_condition` | `#CLEAN_KEY` condition per string key column (`{col}`). |

### Migration profile (`migrations/<src>-to-<tgt>.yaml`)

**`transform_rules`**: ordered list; for each column pair without a `transform_rules` entry in the table's JSON config, the
**first** rule whose `when` matches is applied.

```yaml
- when: {tgt: DATE, src: [TIMESTAMP, TIMESTAMPTZ]}   # all conditions must hold
  src: 'TRUNC("{col}")'                               # source side SQL (wrapped in parentheses)
  tgt: ...                                            # target side SQL (optional)
  warning: '...{src_col}...{tgt_col}...'              # optional log line
```

`when` keys: `src` / `tgt` (category or list), `src_native` / `tgt_native` (regex matched at the start of the
upper-case catalog type, e.g. `'^CHAR\('`, `'^NUMBER$'`), `bisection` (true/false), `src_tz` (true/false: the source
connection has a `(+N hours)` / `(-N hours)` offset). SQL placeholders: `{col}`, `{tz}` (that side's offset, e.g. `+4` or `-2`), `{src_native}`, `{tgt_native}`.

**Compared datatypes** are not configured: diffdb-core takes the type the database reports for each column or rule
(e.g. Oracle `LENGTH()` → `NUMBER`, PostgreSQL `LENGTH()` → `integer`). The helper declares a datatype only for a
number reported without a scale, which diffdb rejects: `NUMERIC(38,s)` with the other side's scale (an integer or
boolean counts as 0), else `UNSCALED_NUMBER_SCALE`. Each run logs the table `diffdb Datatypes` with the type diffdb
determined per column (`*` = declared by the helper). A type diffdb doesn't support (e.g. Oracle `BINARY_DOUBLE`,
a LOB without a rule) stops the table with an error naming the column: add a rule that reduces it to a basic type.

## Adding a database type (e.g. SQL Server → PostgreSQL)

1. The engine side: [`diffdb-core`](https://github.com/sarath-mec/diffdb-core) must support it (a driver class + dialect YAML there; SQL Server would need adding first). Add its driver extra to the `diffdb-core[...]` dependency in `pyproject.toml`, e.g. `diffdb-core[postgresql,oracle,mysql]`.
2. `connections.py`: an entry per database whose `driver` is the diffdb scheme (e.g. `mssql`), with the driver's own connect keys (and a placeholder entry in `~example/connections.py`).
3. `dialects/mssql.yaml`: copy `oracle.yaml` and rewrite each query and mapping for the new catalog.
4. `migrations/mssql-to-postgresql.yaml`: copy `oracle-to-postgresql.yaml` and keep only the rules that apply.

No Python changes are needed unless the new pair needs a kind of rule the profiles can't express.
