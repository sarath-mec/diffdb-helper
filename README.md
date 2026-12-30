# diffdb: Data Validation for Database Migrations

A high-performance database table comparison and data validation framework designed for large-scale database replatforming and migrations. The comparison engine is [`diffdb-core`](https://github.com/sarath-mec/diffdb-core) ([PyPI](https://pypi.org/project/diffdb-core/)), installed as a dependency; it compares any pair of its 12 supported databases. This repository holds the `helper/` automation built on it, which ships with Oracle → PostgreSQL profiles and is extended with YAML, and an example workspace ([`~example/`](~example/README.md)) to run validations from.

---

## Table of Contents

- [Where Do I Change…?](#where-do-i-change)
- [Environment Setup with `uv`](#environment-setup-with-uv)
- [Repository Folder Structure](#repository-folder-structure)
- [How `diffdb` Works: Efficient Data Comparison](#how-diffdb-works-efficient-data-comparison)
- [Database Configuration](#database-configuration)
- [Configuration JSON Reference](#configuration-json-reference)
- [Data Validation Workflow](#data-validation-workflow)
- [Automatic Custom Transformation Rules](#automatic-custom-transformation-rules)
  - [Overriding the Automatic Rules for a Table (Examples)](#overriding-the-automatic-rules-for-a-table-examples)
- [Known Limitations, Open Issues & Architectural Findings](#known-limitations-open-issues--architectural-findings)
  - [1. String Collation Divergence (`COLLATE "C"`) vs. PostgreSQL B-Tree Index Usage](#1-string-collation-divergence-collate-c-vs-postgresql-b-tree-index-usage)
  - [2. Alphanumeric Key Whitelist Limitation in Bisection (`ArithAlphanumeric`)](#2-alphanumeric-key-whitelist-limitation-in-bisection-arithalphanumeric)
  - [3. Oracle SQL: 4000-Byte String Concatenation Limit (`ORA-01489`)](#3-oracle-sql-4000-byte-string-concatenation-limit-ora-01489)
  - [4. BLOB & CLOB Large Object Columns](#4-blob--clob-large-object-columns)
  - [5. DATE and Timestamp Columns in Compound Primary Keys](#5-date-and-timestamp-columns-in-compound-primary-keys)
  - [6. Data Replication Lag & In-Flight Transactions](#6-data-replication-lag--in-flight-transactions)
  - [7. Special Characters in Data Columns (Character Encoding Drift)](#7-special-characters-in-data-columns-character-encoding-drift)
  - [8. Ultra-Large Tables (> 1 Billion Rows) & Partitioning Strategies](#8-ultra-large-tables--1-billion-rows--partitioning-strategies)
  - [9. Known Corner Cases of the Automatic Rules (To Be Fixed)](#9-known-corner-cases-of-the-automatic-rules-to-be-fixed)

---

## Where Do I Change…?

There are three layers: the **`diffdb`** engine (the [`diffdb-core`](https://github.com/sarath-mec/diffdb-core) package, not in this repository), the
**`helper/`** tool built on it, and your **workspace**: the repository root, set up by copying [`~example/`](~example/README.md).
Normal runs only touch the workspace.

| I want to… | Change | Who |
| :--- | :--- | :--- |
| Add or fix a database connection, incl. its password | `connections.py` (copy [`~example/connections.py`](~example/connections.py); gitignored) | everyone |
| Add a product or table, keys, filters, per-table `transform_rules` | `product_configs/*.json` (start from [`~example/table-config.json`](~example/table-config.json)) | everyone |
| Run a product or debug one table | `diffdb-complete.ipynb` / `diffdb-debug.ipynb` (copy from [`~example/`](~example/)) | everyone |
| Log to another database / schema | the `"LOG_DB"` entry (and its `"schema"`) in `connections.py` | everyone |
| Change defaults and thresholds (error limit, bisection threshold, …) | [`helper/config/settings.py`](helper/config/settings.py) | advanced |
| Change automatic Oracle → PostgreSQL rules or catalog queries | [`helper/config/`](helper/config/README.md) YAML profiles | advanced |
| Support a new database pair | [`helper/config/`](helper/config/README.md) YAML profiles (+ a dialect in [`diffdb-core`](https://github.com/sarath-mec/diffdb-core) if the DB is new) | advanced |

---

## Environment Setup with `uv`

We use [`uv`](https://docs.astral.sh/uv/) — the fast Python package and project manager — with Python `3.13` (or `>=3.12`).

### 1. Install `uv`

If `uv` is not already installed on your system:

```bash
# Linux / macOS:
curl -LsSf https://astral.sh/uv/install.sh | sh
```

### 2. Clone the Repository

```bash
git clone <your fork URL> compare
cd compare
```

### 3. Create Virtual Environment and Install Dependencies

`pyproject.toml` installs the `helper` package and its dependencies, including the engine from PyPI with the Oracle and PostgreSQL drivers (`diffdb-core[postgresql,oracle]`):

```bash
# Create virtual environment with Python (uses .python-version: 3.13)
uv venv --python 3.13

# Activate virtual environment
source .venv/bin/activate

# Install helper (editable), diffdb-core and the development dependencies (pytest, ruff, ipykernel)
uv pip install -e ".[dev]"
```

Alternatively, you can synchronize using `uv sync`:

```bash
uv sync --extra dev
```

To use only the engine elsewhere, install it on its own: `pip install "diffdb-core[postgresql,oracle]"` (other
extras: `mysql`, `snowflake`, `bigquery`, `duckdb`, … see the [`diffdb-core` README](https://github.com/sarath-mec/diffdb-core)).

### 4. Running the Tests

```bash
# Run the helper profile tests (no external database needed; the engine's own tests live in diffdb-core)
uv run pytest tests/

# Run code linter
uv run ruff check .
```

The live tests in `tests/integration/` run the whole helper flow (catalog, transform rules, diff, run log) against
Oracle Database Free and PostgreSQL (latest) in Docker. They are skipped when those databases are not running:

```bash
docker compose -f tests/integration/compose.yaml up -d --wait   # first Oracle start takes a minute or two
uv run pytest tests/integration -v
docker compose -f tests/integration/compose.yaml down
```

Each Oracle → PostgreSQL type pair gets its own table, diffed twice: rows downloaded and compared in memory, and
checksums computed by the databases, with the product-config overrides of
[the examples](#overriding-the-automatic-rules-for-a-table-examples). The
[known corner cases](#9-known-corner-cases-of-the-automatic-rules-to-be-fixed) are also run without their override,
as strict `xfail`s. The tables and test cases are summarized in [`tests/integration/README.md`](tests/integration/README.md).

`diffdb` has no command-line tool: validations run through the notebooks and the `helper/` wrapper, or the Python API (see `ARCHITECTURE.md` in [`diffdb-core`](https://github.com/sarath-mec/diffdb-core)).

---

## Repository Folder Structure

Below is an overview of the directory structure of this repository and the role of each component:

```text
compare/
├── CLAUDE.md                      # Condensed architecture notes and conventions for contributors / Claude Code
├── ~example/                      # Template workspace: copy its files to the root (see ~example/README.md)
│   ├── connections.py             # Connection registry template: DSNs, hosts, ports, users, passwords
│   ├── table-config.json          # Table config template
│   ├── diffdb-complete.ipynb      # Batch validation across all tables in a product
│   └── diffdb-debug.ipynb         # Single-table debugging and deep-dive diffs
├── connections.py                 # YOUR connections, copied from ~example/ (gitignored)
├── product_configs/               # YOUR table configs: one JSON per product
├── diffdb-complete.ipynb          # YOUR notebooks, copied from ~example/ (run them from the root)
├── helper/                        # Automation wrapper around diffdb (Oracle -> PostgreSQL today)
│   ├── config/                    # ADVANCED: settings and comparison rules (see helper/config/README.md)
│   │   ├── settings.py            # Default log schema, per-table defaults, thresholds
│   │   ├── dialects/              # One YAML per DB type: catalog queries, type categories, literals
│   │   ├── migrations/            # One YAML per source-to-target pair: automatic transform rules
│   │   └── profiles.py            # Loads and validates the YAML profiles
│   ├── table/                     # Table config -> TableSegment inputs: catalog, column matching, transform rules, types, where clauses
│   ├── reporting/                 # Coloured log(), run IDs, run-log results and DBLogger writing them to PostgreSQL
│   ├── engines.py                 # Connection names -> diffdb engines
│   ├── workspace.py               # Finds the workspace ($DIFFDB_WORKSPACE or the repository root) and loads connections.py
│   ├── table_compare.py           # TableCompare: one table (debug notebook)
│   └── batch.py                   # diff_table_wrapper / print_final_run_summary (batch notebook)
├── ~ddls/                         # Database DDL scripts and diagnostic queries for validation logging
│   ├── queries.sql                # Handy SQL queries for reviewing validation results and diffs
│   ├── tgt_run_ddls.sql           # DDLs for logging tables (table_run_log, table_thread_log)
│   └── tgt_view_ddls.sql          # DDLs for reporting views (run_summary, column_diffs, column_details)
├── tests/                         # Helper YAML profile tests
├── pyproject.toml                 # Project tooling and dependencies (diffdb-core from PyPI, uv, Ruff)
└── README.md                      # Main project documentation, setup guide, and reference
```

### Folder & File Descriptions

| Directory / File | Description |
| :--- | :--- |
| **[`~example/`](~example/README.md)** | Template workspace: connection registry (`connections.py`), a table config (`table-config.json`) and the two notebooks. Copy them to the repository root (the default workspace) and keep one JSON per product in `product_configs/`. Table configs define source-to-target table mappings, primary keys (`keys_override`), bisection columns (`bisection_cols`), where clauses, column ignores/renames, and custom transform rules. |
| **`helper/`** | Automation wrapper bridging the migration workflow with `diffdb`. Its advanced configuration is in [`helper/config/`](helper/config/README.md), so the Python code has no thresholds or Oracle/PostgreSQL branches (connections are in the workspace):<ul><li>`config/settings.py`: logging DB, run defaults and thresholds.</li><li>`config/dialects/<driver>.yaml`: catalog column/PK/table-list queries, catalog type → category mapping, `#AUTO_KEY` / `#CLEAN_KEY` SQL.</li><li>`config/migrations/<src>-to-<tgt>.yaml`: automatic transform rules (timezone, `TRUNC`, Y/N → boolean, `COLLATE "C"`, LOB lengths, …).</li><li>`table/`: reads catalog metadata, matches source/target columns, keys and bisection columns (`SchemaCompare`), then builds each `TableSegment`'s transform rules, `columns` (diffdb-core finds the datatypes; unscaled numbers get a scale) and where clauses.</li><li>`table_compare.py`: `TableCompare` (one table, used by the debug notebook); `batch.py`: `diff_table_wrapper` / `print_final_run_summary` (batch notebook).</li><li>`reporting/`: console logging, run IDs, and the run log: turns the diffdb per-key summary into results and records them into `table_run_log` / `table_thread_log`.</li></ul> |
| **`~ddls/`** | SQL scripts to set up the validation reporting database schema:<ul><li>[`tgt_run_ddls.sql`](~ddls/tgt_run_ddls.sql): Creates `table_run_log` and `table_thread_log` tables.</li><li>[`tgt_view_ddls.sql`](~ddls/tgt_view_ddls.sql): Creates analytical views (`run_summary`, `column_details`, `column_diffs`).</li><li>[`queries.sql`](~ddls/queries.sql): Predefined diagnostic queries for analyzing run metrics and debugging discrepancies.</li></ul> |
| **[`diffdb-core`](https://github.com/sarath-mec/diffdb-core)** (dependency) | Standalone comparison engine, installed from PyPI and imported as `diffdb`: recursive hash-based bisection between heterogeneous databases, declarative YAML dialects, and a per-key result summary. Its repository has the architecture guide (`ARCHITECTURE.md`) and the engine tests. It reads no table metadata: the caller passes `bisection_columns`, `key_columns` and a `columns` dict with each column's native datatype and optional transform rule. Oracle and PostgreSQL have been used on production migrations; the other dialects (Snowflake, BigQuery, MySQL, DuckDB, …) are covered by SQL snapshot tests, DuckDB also end to end. |
| **[`~example/diffdb-complete.ipynb`](~example/diffdb-complete.ipynb)** | Primary validation Jupyter notebook used to run end-to-end data validation for all tables defined in a product's config JSON. |
| **[`~example/diffdb-debug.ipynb`](~example/diffdb-debug.ipynb)** | Debugging Jupyter notebook for testing single-table comparisons, isolating query performance, and analyzing checksum mismatches. |
| **`tests/`** | `unittest`-style tests run with pytest for the helper's YAML profiles (loading, validation, Oracle → PostgreSQL rules), no external database needed; `tests/integration/`: live tests on Oracle Free + PostgreSQL in Docker (`compose.yaml`, test workspace in `workspace/`). |
| **`pyproject.toml`** | Project configuration file defining build system, package metadata, dependencies, and Ruff settings. |

---

## How `diffdb` Works: Efficient Data Comparison

The core challenge in data validation is comparing potentially millions or billions of rows without transferring all the data across the network for a line-by-line comparison.

`diffdb` solves this problem by using a **"Divide and Conquer"** strategy powered by cryptographic hashing executed directly inside each database engine.

#### The Core Algorithm (Hash-Diff)

The process works in a recursive loop:

1. **Divide**: The tool logically splits the table into a number of smaller segments (default: 32, controlled by `bisection_factor`). This division is based on the ranges of the columns specified in `bisection_cols` (which defaults to the Primary Key). These columns don't have to be unique, but should be selective and indexed: they are what partitions the data into the same segments on both source and target.
2. **Compare Checksums**: For each segment, it asks both Oracle and PostgreSQL to calculate a **checksum** and a row count. This is a 60-bit integer fingerprint derived from the MD5 hash of all concatenated and normalized columns within that segment.
3. **Analyze and Recurse**:
   * If the checksums (and row counts) from both databases for a segment are **identical**, the tool assumes all rows within that segment are identical. It skips downloading any data and moves to the next segment.
   * If the checksums are **different**, the tool knows there is a discrepancy. It then takes that mismatched segment and **subdivides it** into smaller sub-segments, repeating the process.
   * This continues recursively until a segment holds fewer rows than the bisection threshold (16,384 by default; the wrapper uses 20,000). At this point, it fetches the actual row data from both databases for only that small segment.
4. **Summarize per key**: The rows found only in the source or only in the target are paired by the key columns (`keys_override` plus any extra bisection columns). One source and one target row with the same key become one *changed* row with the exact column-level differences; keys found on one side only are source-only / target-only rows. A key value that can't be split further (non-unique bisection columns) but holds more rows than the threshold is downloaded whole, with a warning.

### An Example in Action: The Checksum Query

The tool constructs pushdown queries for both Oracle and PostgreSQL, tailored to their specific SQL dialects:

The example below is what the code generates for a table bisected on `(ADDRESS_SK, ORACLE_COLUMN_NAME)`, with the wrapper's automatic rules applied: a `+5` hour timezone shift on the Oracle timestamp and `COLLATE "C"` on the PostgreSQL string bisection column.

#### Oracle Checksum Query:

The Oracle database here doesn't use AL32UTF8, so each row is converted to AL32UTF8 before hashing to match PostgreSQL's UTF-8 bytes (detected automatically from `NLS_CHARACTERSET`).

```sql
SELECT
  count(*),
  sum(to_number(substr(standard_hash(CONVERT((
        NVL(to_char("ADDRESS_SK", 'FM99999999999999999999999999999999999999'), '<null>')
    ||  '|'  ||  NVL("ORACLE_COLUMN_NAME", '<null>')
    ||  '|'  ||  NVL(to_char(cast(("UPDATE_TMSTMP" + INTERVAL '+5' HOUR) as timestamp(6)), 'YYYY-MM-DD HH24:MI:SS.FF6'), '<null>')
    ||  '|'  ||  NVL("UPDATE_USER_ID", '<null>')
    ||  '|'  ||  NVL("AUDIT_NEW_VALUE", '<null>')
  ), 'AL32UTF8'), 'MD5'), 18), 'xxxxxxxxxxxxxxx'))
FROM "SALES"."ADDRESS_AUDIT"
WHERE ("ADDRESS_SK" >= 1405) AND ("ORACLE_COLUMN_NAME" >= 'active_ind')
  AND ("ADDRESS_SK" < 2662) AND ("ORACLE_COLUMN_NAME" < 'dffkhzQ2yoa4QcQl')
```

#### PostgreSQL Checksum Query:

```sql
SELECT
  count(*),
  sum(('x' || substring(md5((
        coalesce("address_sk"::varchar, '<null>')
    ||  '|'  ||  coalesce(("oracle_column_name" COLLATE "C"), '<null>')
    ||  '|'  ||  coalesce(to_char("update_tmstmp"::timestamp(6), 'YYYY-mm-dd HH24:MI:SS.US'), '<null>')
    ||  '|'  ||  coalesce("update_user_id", '<null>')
    ||  '|'  ||  coalesce("audit_new_value", '<null>')
  )), 18))::bit(60)::bigint)
FROM "sales"."address_audit"
WHERE ("address_sk" >= 1405) AND (("oracle_column_name" COLLATE "C") >= 'active_ind')
  AND ("address_sk" < 2662) AND (("oracle_column_name" COLLATE "C") < 'dffkhzQ2yoa4QcQl')
```

Key steps in these queries:

1. **Data Normalization**: Each column is converted to a standardized string format according to its type: numbers with the same number of decimals on both sides, timestamps with matching precision, booleans as `1`/`0`, strings as-is. `NULL` becomes the marker `'<null>'`, and transform rules (like `COLLATE "C"`) are applied first.
2. **Concatenation**: All normalized column strings for a row are delimited with `'|'` into a single row representation.
3. **Hashing**: Cryptographic hashing (`MD5` / `standard_hash`) generates a deterministic hex digest (on Oracle, after converting the row to AL32UTF8 when the database uses another character set).
4. **Checksum Aggregation**: The lower 15 hex characters (60 bits) are cast to an integer and summed using `SUM()`.
5. **Segment Partitioning**: The `WHERE` clause slices the table space using `bisection_cols`.

---

## Database Configuration

Connections are configured in the workspace's `connections.py` (see [`~example/README.md`](~example/README.md)):

- **First-time setup**: `cp ~example/connections.py .` and fill in your databases. The root `connections.py` is gitignored, since it holds the passwords.
- **Registry**: `CONN_CONFIG` maps each connection name to its `driver` plus that driver's connection settings, passed as-is to the driver's connect function.
- **Another folder**: set `DIFFDB_WORKSPACE` to read `connections.py` from somewhere other than the repository root.
- **Logging DB**: the reserved `"LOG_DB"` entry, a PostgreSQL connection with an optional `"schema"` key (default `report`, from `DEFAULT_LOG_SCHEMA` in [`helper/config/settings.py`](helper/config/settings.py)).

### PostgreSQL Connection
- `driver: postgresql` entries are `psycopg2` connection settings: `host`, `port`, `database`, `user`, `password` (not `pass`, which psycopg2 rejects).

### Oracle Connection
- Oracle connections use native `python-oracledb` drivers with thick or thin client DSN connections (`driver: oracle`, `user`, `password`, `dsn`).

---

## Configuration JSON Reference

Table comparison runs are configured via JSON files, one per product, in `product_configs/` (see [`~example/table-config.json`](~example/table-config.json)).

### Schema Structure

The top-level JSON key is the target table identifier:
```json
"<target_schema>.<target_table>": {
    "src_table": "<source_schema>.<source_table>",
    "keys_override": ["KEY_COL_1", "KEY_COL_2"],
    "bisection_cols": ["KEY_COL_1"],
    "where_clause": "#AUTO_KEY-10",
    "ignored_cols": ["UPDATE_TMSTMP"],
    "mismatch_cols": ["AUDIT_FLAG"],
    "renamed_cols": {"SOURCE_NAME": "target_name"},
    "transform_rules": {
        "NOTE_TXT": "LENGTH(NOTE_TXT)"
    },
    "error_limit": 1000,
    "bisection_factor": 32
}
```

### Parameter Reference

| Parameter | Type | Case Sensitivity | Description & Usage |
| :--- | :--- | :--- | :--- |
| **`<target_schema>.<target_table>`** | `string` | **Case Sensitive** | The top-level dictionary key specifying the target database schema and table name. |
| **`src_table`** | `string` | **Case Sensitive** | The corresponding source database schema and table name (e.g., `"SALES.ORDER_LINE"`). |
| **`keys_override`** | `list[str]` | Case Insensitive | Key columns used to pair source and target rows in the result (a changed row is reported once, with its differing columns). **Mandatory** if the table lacks a database-defined primary key constraint. Need not be unique: repeated keys are reported as `*SOURCE[n]:TARGET[m]` groups. |
| **`bisection_cols`** | `list[str]` | Case Insensitive | Columns used to divide the search space during recursive bisection. Defaults to `keys_override`. Need not be unique, but should be selective and indexed. Numeric and alphanumeric string columns work best (see [Architectural Findings](#known-limitations-open-issues--architectural-findings)). |
| **`where_clause`** | `str` or `dict` | SQL Dialect Specific | Filter condition applied during the diff. Options:<ul><li>`"status = 'ACTIVE'"`: Applied to both source and target. Each source column name in it (any case, quoted or not, also next to an operator or inside a function: `UPDATED_AT>=…`, `TRUNC(updated_at)`) is replaced by that side's column name (`renamed_cols`) or transform rule; string literals and typed literals such as `DATE '2024-01-01'` are left alone.</li><li>`{"src": "status = 1", "tgt": "status = true"}`: Dialect-specific filters.</li><li>`"#AUTO_KEY-<N>"`: Automatically divides the table into *N* quantile batches by Primary Key and validates the latest batch (e.g., `#AUTO_KEY-10`).</li></ul> |
| **`ignored_cols`** | `list[str]` | Case Insensitive | List of columns completely excluded from checksum calculation and validation. |
| **`mismatch_cols`** | `list[str]` | Case Insensitive | Columns that exist on only one side or have known schema differences. Suppresses schema validation mismatch errors while preserving validation on common columns. |
| **`renamed_cols`** | `dict[str, str]` | Case Insensitive | Maps source column names to target column names when column names differ between databases: `{"SRC_COL": "tgt_col"}`. |
| **`transform_rules`** | `dict[str, str \| dict]` | Source Column: **Case Sensitive** | Custom SQL expressions applied to columns before hashing:<ul><li>`"COMMENT_TXT": "LENGTH(COMMENT_TXT)"`: Evaluated on both sides.</li><li>`"IS_ACTIVE": {"src": "CASE WHEN IND='Y' THEN 1 ELSE 0 END", "tgt": "CASE WHEN IND THEN 1 ELSE 0 END"}`</li></ul> |
| **`error_limit`** | `int` | N/A | Maximum number of differing keys before the diff is stopped (remaining queries are cancelled and the run is reported as `[CRITICAL] … !Limit Reached`, with partial counts). Default: `1000`. Set to `-1` to process all differences without stopping. |
| **`bisection_factor`** | `int` | N/A | Number of sub-ranges to bisect at each recursive level. Default: `32`. |
| **`#IGNORED_TABLES`** | `dict[str, str]` | Source table: **Case Sensitive** | Optional top-level entry (not a table): `{"<SRC_SCHEMA>.<SRC_TABLE>": "<reason>"}`. The batch notebook's final summary lists these source tables as ignored instead of not scanned. |

---

## Data Validation Workflow

### 1. Batch Product Validation (`diffdb-complete.ipynb`)
- Used to execute automated data comparisons across all tables defined in a product's configuration JSON.
- Loops through each table, initializes connection pools, applies schema introspections, runs `TableCompare`, and logs metrics to the centralized database.

### 2. Interactive Single-Table Debugging (`diffdb-debug.ipynb`)
- Used to isolate single-table comparisons, inspect the generated queries and checksums, debug checksum mismatches, and test custom `transform_rules`.

### 3. Centralized Validation Reporting (logging database)
Validation runs are recorded in a PostgreSQL logging database: the `"LOG_DB"` entry of `connections.py`, schema `"schema"` of that entry (default `report`). Create the tables and views once with [`~ddls/tgt_run_ddls.sql`](~ddls/tgt_run_ddls.sql) and [`~ddls/tgt_view_ddls.sql`](~ddls/tgt_view_ddls.sql) (they use the `report` schema; edit them if you choose another).

- **`report.table_run_log`**: Run summary per `run_id`, recording table names, elapsed runtimes, row counts, total discrepancies, and validation status (`[SUCCESS]`, `[ERROR]` when differences were found, `[CRITICAL]` when `error_limit` was reached, `[WARNING]` for scanned-row slips; `[EXCEPTION]` in the batch summary when a run failed).
- **`report.table_thread_log`**: Detailed audit trail recording every SQL query fired during bisection, execution durations, thread IDs, and segment checksums.
- **`report.run_summary`**: Two-row comparative view per `run_id` contrasting source and target metrics.
- **`report.column_diffs`**: Granular column-level mismatch breakdown for discrepancy analysis.

Diagnostic SQL queries are available in [`~ddls/queries.sql`](~ddls/queries.sql).

---

## Automatic Custom Transformation Rules

The `helper/` wrapper applies automatic column transformations to harmonize data types between Oracle and PostgreSQL. They are declared in [`helper/config/migrations/oracle-to-postgresql.yaml`](helper/config/migrations/oracle-to-postgresql.yaml) as an ordered list where the first matching rule wins. These are rules for **this** Oracle → PostgreSQL migration and its conventions, not `diffdb` core behaviour: the core only hashes what the wrapper hands it. Edit that YAML, add a `<src>-to-<tgt>.yaml` for another migration, or override a single table with `transform_rules` in its JSON config (see [`helper/config/README.md`](helper/config/README.md)).

1. **Timezone Offset Adjustments**:
   - Automatically adjusts Oracle `DATE` and `TIMESTAMP` columns by the source connection's `(+N hours)` offset, for sources that store local time when the target stores UTC.
2. **Timestamp Truncation**:
   - Truncates `TIMESTAMP` / `TIMESTAMPTZ` columns to pure dates when the target column is `DATE` (`TRUNC("{col}")`).
3. **Collation Alignment (`COLLATE "C"`)**:
   - Injects `COLLATE "C"` on PostgreSQL for string bisection columns to align PostgreSQL sort order with Oracle binary order.
4. **Number and String Coercion**:
   - Handles `NUMBER` to `STRING` and `VARCHAR` to `NUMERIC` casting where schema transformations occurred during migration.
5. **Y/N Flags to Booleans** (convention of this migration):
   - When the PostgreSQL column is `BOOLEAN` and the Oracle column is a character type, the Oracle side is rewritten as `CASE "{col}" WHEN 'Y' THEN 1 WHEN 'N' THEN 0 END` (`TRIM` for `CHAR`, `CAST` for `NVARCHAR2`), for migrations that turn `'Y'`/`'N'` flags into booleans; remove these rules if your data uses another convention. Other values become `NULL`. PostgreSQL booleans are hashed as `1`/`0`.
6. **Large Text, Binary and XML Columns as Lengths**:
   - The dialect profiles' `type_categories` classify Oracle `CLOB`/`NCLOB` and `VARCHAR2(4000)`, and PostgreSQL `text` and `VARCHAR(4000)`, as `TEXT`; Oracle `BLOB`/`RAW`/`LONG RAW` and PostgreSQL `bytea` as `BYTES`; Oracle `XMLTYPE` and PostgreSQL `xml` as `XML`.
   - When **both** sides are `TEXT` (or both `BYTES`), both are compared as `LENGTH("{col}")` instead of their content. This avoids LOB hashing errors and the 4000-byte concatenation limit (see Limitation 3). A `TEXT` column paired with an ordinary string column (e.g. `VARCHAR2(200)` ↔ `text`) gets no rule and is compared in full.
   - `XML` on both sides is compared as the length of the serialized document: `LENGTH(XMLSerialize(DOCUMENT "{col}" NO INDENT))` on Oracle, `LENGTH("{col}"::TEXT)` on PostgreSQL.

The compared datatypes are not configured: `diffdb-core` takes the type the database reports for each column or its rule, and reconciles the two sides (e.g. the lower timestamp precision). The helper (`helper/table/datatypes.py`) declares a datatype only for a number the database reports without a scale, which `diffdb` rejects (Oracle `LENGTH()`, `CASE … THEN 1` and plain `NUMBER`; PostgreSQL plain `numeric`): `NUMERIC(38,s)` with the other side's scale, else `UNSCALED_NUMBER_SCALE` (`5` decimals, with a warning). Each run logs the datatype `diffdb` determined per column in the table `diffdb Datatypes` (`*` = declared by the helper).

### Overriding the Automatic Rules for a Table (Examples)

The automatic rules cover the usual cases. When a table's data needs something else, add a `transform_rules` entry
(or a `where_clause`) to its product config instead of changing the shared rules. An entry replaces the automatic
rule of that column on **both** sides, so give the source side too when it had one (e.g. the `TRIM` of `CHAR`).
Each example below is exercised by the live tests in `tests/integration/`.

```json
"transform_rules": {
    "STATUS_CD": {"src": "TRIM(\"STATUS_CD\")", "tgt": "TRIM(\"status_cd\")"},
    "EVENT_TS":  {"src": "\"EVENT_TS\" AT TIME ZONE 'UTC'"},
    "PAYLOAD":   {"src": "LENGTH(XMLSerialize(DOCUMENT \"PAYLOAD\" NO INDENT))",
                  "tgt": "LENGTH(REGEXP_REPLACE(\"payload\"::TEXT, '<([A-Za-z_][\\w.-]*)([^<>]*)></\\1>', '<\\1\\2/>', 'g'))"}
}
```

| Case | Symptom | Override |
| :--- | :--- | :--- |
| Oracle `CHAR(n)` → PostgreSQL `char(n)` | Checksums match, but every row of a downloaded segment is reported as changed (`'C30'` vs `'C30      '`): only the Oracle side gets the automatic `TRIM` | `TRIM` on both sides (`STATUS_CD` above) |
| `TIMESTAMP WITH TIME ZONE` → `timestamptz`, values with offsets other than UTC | Every such row differs by its offset: Oracle hashes the local wall time, PostgreSQL UTC (the automatic `AT TIME ZONE 'UTC'` rule needs a `(+N hours)` connection suffix) | `AT TIME ZONE 'UTC'` on the source (`EVENT_TS` above). PostgreSQL converts `timestamptz` with the session `TimeZone`: check that it is `UTC` |
| `XMLTYPE` → `xml` with empty elements | Equal documents differ in length: Oracle writes `<v/>`, PostgreSQL `<v></v>` | Rewrite PostgreSQL's empty elements the Oracle way before `LENGTH` (`PAYLOAD` above) |
| `#AUTO_KEY-N` on a composite key | Fewer rows than the last 1/N: each key column is compared to the boundary on its own (`ORDER_NO >= 67 AND LINE_NO >= 2`) | An explicit `where_clause` on the leading key column, e.g. `"ORDER_NO >= 67"` |

---

## Known Limitations, Open Issues & Architectural Findings

### 1. String Collation Divergence (`COLLATE "C"`) vs. PostgreSQL B-Tree Index Usage

#### The Problem: Conflicting Sort Orders
Oracle and PostgreSQL sort strings in fundamentally different orders by default:
- **Oracle**: Uses `NLS_SORT = BINARY` (sorts by raw byte values: uppercase `'A-Z'` precede lowercase `'a-z'`).
- **PostgreSQL Default**: Uses linguistic UCA collation (e.g., `en_US.UTF-8`), where lowercase precedes uppercase (`'a'` < `'A'` < ... < `'f'` < `'F'`).

#### Empirical Proof
```sql
SELECT CASE WHEN 'nf' < 'nF' THEN 'TRUE' ELSE 'FALSE' END;
```
- **Oracle (`BINARY`)**: Returns `FALSE` (since `'F'` = 70 < `'f'` = 102, `'nF'` is strictly smaller).
- **PostgreSQL (`en_US.UTF-8`)**: Returns `TRUE` (lowercase `'f'` sorts before uppercase `'F'`).
- **PostgreSQL (`COLLATE "C"`)**: Returns `FALSE` (matches Oracle byte order).

#### Impact on Bisection
When `diffdb` calculates an interval between `'nF'` and `'nf'`:
```sql
WHERE key >= 'nF' AND key < 'nf'
```
- **Oracle**: Correctly matches all rows in that segment.
- **PostgreSQL (Default Collation)**: Because `'nf' < 'nF'`, the condition is an impossible contradiction and returns **0 rows**, completely corrupting the bisection tree and triggering false positives.
- **PostgreSQL (`COLLATE "C"`)**: Evaluates correctly and matches Oracle.

#### The Index Trade-Off
When `COLLATE "C"` is applied to a PostgreSQL column whose default index was built with `en_US.UTF-8`:
- PostgreSQL **cannot use the default B-Tree index**.
- The query optimizer falls back to a **Sequential Scan (Full Table Scan)**:
  ```text
  --- WITHOUT COLLATE "C" ---
  -> Index Only Scan using pk_department on department (cost=0.28..10.64)

  --- WITH COLLATE "C" ---
  -> Seq Scan on department (cost=0.00..85.58)
  ```
On large tables, this degrades bisection performance from milliseconds to seconds or minutes per step.

#### Recommended Mitigations
1. **Prioritize Numeric Bisection Keys**: Always specify an integer sequence, numeric ID, or surrogate key in `bisection_cols` (e.g., `ORDER_ID`). Numbers bypass collation and always use default B-Tree indexes.
2. **Dedicated `COLLATE "C"` Index on PostgreSQL**: For tables that must bisect on mixed-case string columns:
   ```sql
   CREATE INDEX idx_<table_name>_<col>_c ON <schema>.<table_name> (<col> COLLATE "C");
   ```
   PostgreSQL will immediately use this functional index for `COLLATE "C"` expressions.
3. **Bypass `COLLATE "C"` for Strict Single-Case Keys**: If keys are guaranteed to be purely uppercase numbers and letters with no punctuation (e.g., `'002AD'` to `'ZZZZZ'`), both Oracle and PostgreSQL sort identically (`'0'` < `'9'` < `'A'` < `'Z'`). `COLLATE "C"` can be safely bypassed for these columns.
4. **Use `#AUTO_KEY-N` Batching**: Use discrete quantile partitioning (`NTILE()`) rather than continuous lexicographical string slicing.

---

### 2. Alphanumeric Key Whitelist Limitation in Bisection (`ArithAlphanumeric`)

#### Overview
When a string column is selected as a primary key or bisection column (`bisection_cols`), `diffdb` relies on [`ArithAlphanumeric`](https://github.com/sarath-mec/diffdb-core/blob/main/src/geometry/arithmetic.py) to perform mathematical midpoint interpolation across the key space.

#### Hardcoded Character Whitelist
In [`diffdb/geometry/arithmetic.py`](https://github.com/sarath-mec/diffdb-core/blob/main/src/geometry/arithmetic.py), the character set is strictly limited to **66 characters**:
```python
alphanums = " -." + string.digits + string.ascii_uppercase + "_" + string.ascii_lowercase
```

#### Impact & Symptoms
- **Allowed**: Space `' '`, hyphen `'-'`, period `'.'`, digits `'0-9'`, uppercase `'A-Z'`, underscore `'_'`, lowercase `'a-z'`.
- **Disallowed**:
  - Punctuation & symbols: `@`, `#`, `$`, `%`, `&`, `*`, `+`, `/`, `\`, `|`, `(`, `)`, `:`, `;`, `<`, `>`, `?`, `!`, `,`, `'`, `"`, etc.
  - Non-ASCII / Latin-1 / UTF-8 accents: `é`, `ô`, `ñ`, `ü`, `—`, etc.
- **Failure Mode**: When initial bounds are calculated (`SELECT MIN(key), MAX(key)`):
  ```text
  ValueError: Unexpected character '@' in alphanum string
  Cannot apply [String_VaryingAlphanum()] to '{min_key_values}', '{max_key_values}'.
  ```

#### Mitigations & Considerations for Expanding to Printable ASCII (95 Characters)
- **Workaround**: Specify an alternative numeric surrogate column in `bisection_cols`, or use `#AUTO_KEY-N` partitioning.
- **Expansion Caveats**: If expanding `alphanums` to all printable ASCII (codes 32–126):
  1. *SQL Literal Escaping*: Printable ASCII contains single quotes `'` and backslashes `\`. Checkpoint literals must be properly escaped (`''`) in compiled SQL to prevent syntax errors.
  2. *Punctuation Collation Drift*: UCA collations treat punctuation marks as ignorable on the primary sort pass, whereas ASCII assigns them fixed ordinal positions.

---

### 3. Oracle SQL: 4000-Byte String Concatenation Limit (`ORA-01489`)

#### Problem
The hashdiff algorithm concatenates all column values for a row into a single string to generate the MD5 checksum. Oracle SQL enforces a hard limit of **4000 bytes** for SQL string concatenation expressions. On tables with dozens of columns or wide `VARCHAR2` columns (e.g., `VARCHAR2(2000)`), this query fails with:
```text
ORA-01489: result of string concatenation is too long
```

#### How to Identify Problematic Columns
In the validation notebook output, check the **`#### Source & Target Column Mapping`** table printed at run initialization. Identify non-LOB text columns with large defined lengths (such as `VARCHAR2(1000)` to `VARCHAR2(4000)`).

#### The Solution
Configure a `transform_rules` entry for the wide text column to compare `LENGTH(<column>)` instead of the full text content. This provides a reliable size proxy while avoiding string concatenation overflow:
```json
"sales.customer_note": {
    "src_table": "SALES.CUSTOMER_NOTE",
    "transform_rules": {
        "COMMENT_TXT": "LENGTH(COMMENT_TXT)"
    }
}
```

---

### 4. BLOB & CLOB Large Object Columns

- Direct cryptographic hash pushdown (`standard_hash` / `md5`) on raw `BLOB` or `CLOB` columns is not natively supported in Oracle SQL expressions.
- The wrapper automatically compares `CLOB`/`NCLOB` ↔ `text` and `BLOB`/`RAW` ↔ `bytea` columns as `LENGTH("{col}")` on both sides (see rule 6 under [Automatic Custom Transformation Rules](#automatic-custom-transformation-rules)); other combinations need a `transform_rules` entry.
- This verifies that data length matches exactly without transferring large multi-megabyte payloads across the network. It does not catch content changes that keep the same length; use a per-table `transform_rules` entry that both sides render identically where that matters.
- `diffdb` itself only compares basic types (numbers, strings, timestamps, booleans) and rejects LOB/binary datatypes, so any other large-object column needs a `transform_rules` entry that reduces it to one of these.

---

### 5. DATE and Timestamp Columns in Compound Primary Keys

- `diffdb` natively supports numeric and string interpolation for segment boundaries.
- When a table's primary key is compound and includes a `DATE` or `TIMESTAMP` column without an accompanying numeric sequence, date interval arithmetic can encounter precision divergence across database engines.
- **Workaround**: Use `bisection_cols` in the configuration JSON to point the bisection algorithm to a distinct integer or numeric sequence column, while leaving the full composite primary key in `keys_override` for row joining.

---

### 6. Data Replication Lag & In-Flight Transactions

- Validation queries run concurrently on source and target databases.
- On active production tables with live replication, in-flight transactions committed on the source after the target query began (or lagging replication) will appear as discrepancies.
- **Mitigation**:
  - Filter by a static boundary using `where_clause` (e.g., `"update_tmstmp < TRUNC(SYSDATE)"` or an equivalent timestamp boundary).
  - Use `#AUTO_KEY-<N>` to validate stable historical batches.

---

### 7. Special Characters in Data Columns (Character Encoding Drift)

- Character set encodings (e.g., Oracle `WE8MSWIN1252` vs. PostgreSQL `UTF-8`) store extended characters (e.g., smart quotes `’`, em dashes `—`, accented characters) as different bytes, which would give different hashes.
- To prevent this, Oracle rows are converted to `AL32UTF8` before hashing whenever the database's `NLS_CHARACTERSET` isn't already AL32UTF8 (detected automatically when connecting; can be forced with a `hash_charset` connection setting).
- If a segment still mismatches, `diffdb` bisects down to the rows and compares the downloaded values in Python. Both drivers decode to the same Unicode text, so identical characters don't show up as differences; only real differences (or characters the source charset can't represent) do, at the cost of extra row-level work.
- **Mitigation**: If a non-critical text column keeps causing row-level work, add it to `ignored_cols` during full table validation, and validate it separately with targeted sampling.

---

### 8. Ultra-Large Tables (> 1 Billion Rows) & Partitioning Strategies

- For very large tables (e.g., an invoice line table with > 1 billion rows), running a full-table count or unindexed query can take 15+ minutes on the database engine itself.
- **Mitigation**:
  - Use `where_clause` with `#AUTO_KEY-<N>` (e.g., `#AUTO_KEY-10` or `#AUTO_KEY-50`) to validate discrete key partitions independently.
  - Apply range-based `where_clause` filters corresponding to specific calendar periods or numeric ID windows.

### 9. Known Corner Cases of the Automatic Rules (To Be Fixed)

The live tests (`tests/integration/`) found these in the shipped Oracle → PostgreSQL rules. They are kept as strict
`xfail` tests (`*-default`), which start failing once the rule is fixed. Until then, override the column in the
product config:

| Columns | Problem | Override until fixed |
| :--- | :--- | :--- |
| `RAW` → `bytea` | The automatic `LENGTH()` rule counts hex digits on Oracle (2 per byte) and bytes on PostgreSQL, so every row differs | Compare the content as hex: `{"src": "RAWTOHEX(\"COL\")", "tgt": "CAST(UPPER(ENCODE(\"col\", 'hex')) AS VARCHAR)"}` (or the byte length: `{"src": "UTL_RAW.LENGTH(\"COL\")", "tgt": "LENGTH(\"col\")"}`) |
| `BINARY_DOUBLE` / `BINARY_FLOAT` → `double precision` | `diffdb-core` doesn't support Oracle's binary floating types: the table stops with `unsupported type 'BINARY_DOUBLE' reported by Oracle for "COL"` | Compare as a scaled number: `{"src": "CAST(\"COL\" AS NUMBER(38,10))", "tgt": "CAST(\"col\" AS NUMERIC(38,10))"}` |
