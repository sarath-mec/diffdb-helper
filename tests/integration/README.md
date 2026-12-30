# Live tests: Oracle → PostgreSQL on real databases

These tests run the whole helper flow on Oracle Database Free and PostgreSQL in Docker: catalog, transform rules,
diffdb segments, the diff and the run log. They use the same `TableCompare` steps as `batch.diff_table_wrapper`,
but raise exceptions instead of recording them. There are 65 tests: 61 must pass and 4 are strict `xfail`s, which
record the known corner cases. Every test is skipped when the databases are not running.

```bash
docker compose -f tests/integration/compose.yaml up -d --wait   # first Oracle start takes a minute or two
uv run pytest tests/integration -v
uv run pytest tests/integration -k "type_pair and S_CHAR"       # one type pair, both modes
docker compose -f tests/integration/compose.yaml down           # no volumes: all data is gone
```

## Setup

| File | Purpose |
| :--- | :--- |
| `compose.yaml` | `gvenzl/oracle-free:latest` (service `FREEPDB1`, host port `51521`) and `postgres:latest` (host port `55432`) |
| `oracle-init/01_sales_user.sql` | Creates the `SALES` user, with `SELECT ANY DICTIONARY` for the catalog queries (`DBA_TAB_COLUMNS`, …) |
| `postgres-init/01_data_validation.sh` | Creates the `data_validation` logging DB and runs `~ddls/tgt_run_ddls.sql` and `tgt_view_ddls.sql` (as role `wms_admin`) |
| `workspace/connections.py` | The test workspace (`DIFFDB_WORKSPACE`): `ORCL-IT` (source), `PSQL-IT` (target, DB `sales`), `LOG_DB` (the logging DB `data_validation`). Test-only passwords |
| `conftest.py` | Creates the tables and inserts the rows with the raw drivers, has the `diff_mode` fixture and `run_compare()` (one table through `TableCompare`) |
| `test_oracle_to_postgresql.py` | The test cases below |

Every test drops and recreates its own tables: `SALES.<TABLE>` in Oracle and `public.<table>` in PostgreSQL. The
tables stay in place after the run, so you can inspect them.

### Diff modes (`diff_mode` fixture)

Tests marked *both modes* run twice:

- **download**: the default `BISECTION_THRESHOLD` (20,000). One checksum per side covers the whole table, and when
  the checksums differ every row is downloaded and compared in Python.
- **checksum**: `BISECTION_THRESHOLD = 8` with `bisection_factor` 4. The databases compute checksums of smaller
  and smaller key ranges, so the **hashing** of each type has to agree between Oracle and PostgreSQL. Only small
  differing ranges are downloaded.

## Type pairs (`test_type_pair`, both modes)

Each pair has its own table, `IT_T_<COL>` / `it_t_<col>`, with `ID NUMBER(10)` ↔ `id integer` as the primary key
and the one column. There are 300 rows; rows with `ID % 7 = 0` hold `NULL`.

**Target changes:** rows **30, 31 and 32** get a changed value, and row **35** goes from `NULL` to a value. The
test checks that exactly those keys are reported as `changed`, each in that column only, with no source-only or
target-only rows and 300 rows scanned. `X_XML` is `NOT NULL`, so it has no row 35.

| Column | Oracle | PostgreSQL | Values (row `i`) | Change | Compared as (automatic rule, or override) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `N_INT` | `NUMBER(18,0)` | `bigint` | ±`i`·1,000,000,007 | +1 | integer |
| `N_DEC` | `NUMBER(12,2)` | `numeric(12,2)` | ± up to 99,999.99 | +0.01 | decimal, 2 digits |
| `N_PLAIN` | `NUMBER` | `numeric` | `i`.`dddd` | +0.0001 | `CAST(... AS NUMBER/NUMERIC(38,10))` on both sides |
| `N_DOUBLE` | `BINARY_DOUBLE` | `double precision` | `i` + 0.25 | +0.5 | **override** `CAST(... AS NUMBER/NUMERIC(38,10))` ([corner case](#known-corner-cases-strict-xfail)) |
| `N_AS_STR` | `NUMBER(10)` | `varchar(20)` | `i`·11 / `'…'` | +1 | target `CAST(... AS NUMERIC)` |
| `N_BOOL` | `NUMBER(1)` | `boolean` | 0/1 ↔ false/true | flipped | 1/0 |
| `S_VAR` | `VARCHAR2(100)` | `varchar(100)` | `name-i ünïcödé 'q' € ` (unicode, quote, trailing space) | +`x` | string |
| `S_CHAR` | `CHAR(10)` | `char(10)` | `Ci` (blank-padded) | +`x` | **override** `TRIM` on both sides |
| `S_NVAR` | `NVARCHAR2(50)` | `varchar(50)` | `ñi✓` | +`x` | string |
| `S_AS_NUM` | `VARCHAR2(20)` | `numeric(12,2)` | `'i.50'` / `i.50` | +1 | target `CAST(... AS VARCHAR)` |
| `S_4000` | `VARCHAR2(4000)` | `varchar(4000)` | 1 to 3,900 `v`s | +`x` | `LENGTH()` on both sides |
| `C_CLOB` | `CLOB` | `text` | `clob-` repeated; row 5 has 9,000+ characters | +`x` | `LENGTH()` on both sides |
| `B_BLOB` | `BLOB` | `bytea` | 0 to 257 bytes | +1 byte | `LENGTH()` on both sides |
| `B_RAW` | `RAW(16)` | `bytea` | 16 bytes | +1 byte | **override** hex content: `RAWTOHEX` ↔ `UPPER(ENCODE(..., 'hex'))` ([corner case](#known-corner-cases-strict-xfail)) |
| `D_DATE` | `DATE` | `timestamp(0)` | date and time to the second | +1 s | timestamp, 0 digits |
| `D_DAY` | `DATE` (with a time) | `date` | 13:45 ↔ the date | +1 day | source `TRUNC()` |
| `T_TS` | `TIMESTAMP(6)` | `timestamp(6)` | µs steps | +1 µs | timestamp, 6 digits |
| `T_TS3` | `TIMESTAMP(3)` | `timestamp(3)` | ms steps | +1 ms | timestamp, 3 digits |
| `T_TSTZ` | `TIMESTAMP(6) WITH TIME ZONE` | `timestamptz` | offsets −05:00 to +06:30 | +1 s | **override** source `AT TIME ZONE 'UTC'` |
| `FLAG_CHAR` | `CHAR(1)` | `boolean` | `Y`/`N` | flipped | `CASE TRIM(...) WHEN 'Y' THEN 1 WHEN 'N' THEN 0 END` |
| `FLAG_VAR` | `VARCHAR2(1)` | `boolean` | `Y`/`N` | flipped | `CASE ... WHEN 'Y' THEN 1 WHEN 'N' THEN 0 END` |
| `X_XML` | `XMLTYPE` | `xml` | `<r><id>i</id><v>w…</v></r>` | extra `<e/>` | `LENGTH(XMLSerialize(...))` ↔ `LENGTH(...::TEXT)` |

Each run logs the datatype diffdb-core determined per column (table `diffdb Datatypes`, `*` = declared by the
helper); run with `-s` to see it. The overrides are the product-config `transform_rules` entries you would write for such a table. The main
`README.md` has them under *Overriding the Automatic Rules for a Table (Examples)*.

### Known corner cases (strict `xfail`)

`N_DOUBLE-default` and `B_RAW-default` run the same test with the shipped rules only. They are expected to fail
until the automatic rules are fixed (main `README.md`, limitation 9):

| Test | Fails because |
| :--- | :--- |
| `test_type_pair[*-N_DOUBLE-default]` | diffdb-core doesn't support `BINARY_DOUBLE`: `unsupported type 'BINARY_DOUBLE' reported by Oracle for "N_DOUBLE"` |
| `test_type_pair[*-B_RAW-default]` | Oracle `LENGTH(RAW)` counts hex digits (32), PostgreSQL `LENGTH(bytea)` counts bytes (16): every row differs |

Because the `xfail`s are strict, a fix makes these tests fail. Then remove `issue=` from the column in `COLUMNS`
(and the override, if it is no longer needed).

## Other test cases

| Test | Modes | Tables | Data | Checks |
| :--- | :--- | :--- | :--- | :--- |
| `test_all_types_rows` | both | `IT_ALL_TYPES` | All 22 columns in one table (the checksum concatenates every column), with every override; 300 source rows, row 3 missing in the target, row 301 only in the target | No changed rows; `source_only` = [3], `target_only` = [301]; status `[ERROR] Diff Count = 2` |
| `test_declared_datatypes` | both | `IT_DECLARED` | Plain `NUMBER` key ↔ `bigint`, plain `NUMBER` ↔ `numeric(12,2)`, `TIMESTAMP(0)` ↔ `timestamp(0)`, `TIMESTAMP(0) WITH TIME ZONE` ↔ `timestamptz(0)`; target changes in rows 40 (`amt`), 41 (`ts0`) and 42 (`tz0`) | The helper declares only the scales diffdb rejects as reported: `NUMERIC(38,0)` and `NUMERIC(38,2)` (the other side's scale). The `TIMESTAMP(0)` columns get no datatype: diffdb-core (>= 0.2.1) names them `TIMESTAMP(0)` / `TIMESTAMP(0) WITH TIME ZONE` itself. Exactly rows 40, 41 and 42 are found |
| `test_unscaled_number_scale` | both | `IT_UNSCALED` | Oracle `NUMBER` ↔ PostgreSQL `varchar` (the automatic rule makes the target `CAST(... AS NUMERIC)`, so neither side has a scale); row 10 holds 10³² (33 integer digits); target changes in row 40 (4th decimal) and row 41 (6th decimal) | Both sides declared `NUMERIC(38,5)` (`UNSCALED_NUMBER_SCALE`); only row 40 is found, because row 41's difference is rounded away |
| `test_unscaled_number_overflow` | download | `IT_UNSCALED_BIG` | As above, with 10³³ (34 integer digits) in row 10 | PostgreSQL stops the table with `numeric field overflow`: `NUMERIC(38,5)` holds at most 33 integer digits |
| `test_xml_empty_element` | download | `IT_XML_EMPTY` | 3 identical rows `<r><v></v><w a='i'></w></r>` | The shipped rule reports 3 false differences (Oracle writes `<v/>`, PostgreSQL `<v></v>`); with the override (rewrite PostgreSQL's empty elements as `<v/>`), 0 |
| `test_string_key_order` | both | `IT_STR_KEY` | `CODE VARCHAR2(20)` key made of diffdb's key characters (`a A b B _ - . 0 9 space z Z`); the middle key's `VAL` is changed | Exactly that key is found; the target key gets `COLLATE "C"`, so Oracle's byte order and PostgreSQL's ranges agree |
| `test_clean_key` | checksum (threshold 4) | `IT_CLEAN_KEY` | 7 keys, including `é4` (the highest key, changed), `e~5` and `F 6` | Without a filter, diffdb can't split the key range (`String_VaryingAlphanum` error); with `#CLEAN_KEY` those 3 keys are left out: 4 rows, no differences |
| `test_source_timezone_offset` | download | `IT_TZ` | Oracle local `TIMESTAMP` and `TIMESTAMP WITH TIME ZONE` (−05:00) ↔ `timestamptz` in UTC (+5 h) | With connection `ORCL-IT(+5 hours)`: rule `"TS" + INTERVAL '+5' HOUR`, `AT TIME ZONE 'UTC'` for the TZ column, no differences |
| `test_config_options` | download | `IT_ORDERS` | No primary keys; 100 orders × 3 lines; the source has an extra `LEGACY` column and `CUST_NAME` is `customer_name` in the target; target changes: `AMOUNT` of order 20 line 2, and `NOTE` (CLOB) text of order 80 line 1 at the same length | With `keys_override` [`ORDER_NO`, `LINE_NO`], `renamed_cols` and `ignored_cols`: only (20, 2) `amount` (the CLOB is compared by length, so the same-length change is not seen) |
| `test_custom_lob_rule` | download | `IT_ORDERS` | As above | With `transform_rules` `DBMS_LOB.SUBSTR("NOTE", 200, 1)` ↔ `SUBSTR("note", 1, 200)`: (20, 2) `amount` **and** (80, 1) `note` |
| `test_where_clause` | download | `IT_ORDERS` | As above | `"ORDER_NO > 50"` becomes `"ORDER_NO" > 50` / `"order_no" > 50`; 150 rows scanned; no differences. This is also the alternative to `#AUTO_KEY` for a composite key |
| `test_auto_key` | download | `IT_AUTO_KEY` | 300 identical rows, one-column key (`AUTO_KEY_MIN_ROWS` set to 0) | `#AUTO_KEY-3` becomes `"ID" >= 200`: 101 rows scanned on both sides |
| `test_run_log_written` | download | `IT_ORDERS` | As above | `report.table_run_log` has the run with the same status and 1 result, and `report.column_diffs` lists it |

## Adding a test case

- **A type pair:** add a `Col(...)` to `COLUMNS`: the name, Oracle and PostgreSQL types, a value for row `i`
  (one value, or an `(oracle, postgres)` tuple), and a change. Use `override=` when the pair needs a product-config
  rule, and `issue=` when the shipped rules get it wrong. The new column then also runs in `test_all_types_rows`.
- **A config option or another table shape:** create the tables with `dbs.create()`, `dbs.insert_ora()` and
  `dbs.insert_pg()`, then call `run_compare(table, <product-config keys>)`. `changed_columns(tc)` returns the
  changed keys with their columns, and the one-sided keys by kind.
- **Inserting into Oracle:** python-oracledb binds a `datetime` as `DATE` and a `str` as `VARCHAR2`, unless told
  otherwise. `_ORA_INPUT_SIZES` binds `TIMESTAMP`, `CLOB` and `BLOB` columns with their own types; without it, the
  fractional seconds are lost.
