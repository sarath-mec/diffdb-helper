"""Oracle -> PostgreSQL on real databases: every type pair of the migration profile, matching and changed data,
string-key ordering, timezone offsets and the table-config options."""
# Oracle TIMESTAMP / DATE and PostgreSQL timestamp hold no time zone: naive datetimes are intended
# ruff: noqa: DTZ001

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal

import oracledb
import psycopg2
import pytest
from conftest import TGT_SCHEMA, changed_columns, run_compare
from diffdb import TableSegment

from helper import engines

ROWS = 300
UTC = dt.UTC


@dataclass
class Col:
    """One compared column pair: Oracle and PostgreSQL types, the value of row i, and a changed value."""

    name: str
    ora: str
    pg: str
    value: callable           # i -> Python value (both sides) or (oracle value, postgres value)
    change: callable          # Python value -> a different one that the comparison must detect
    ora_bind: str | None = None  # SQL around the Oracle bind, e.g. XMLTYPE({c})
    nullable: bool = True
    override: dict | None = None  # the product config's `transform_rules` entry this pair is compared with
    issue: str | None = None      # known corner case of the shipped rules (to be fixed): without `override` the test
                                  # is a strict xfail, so a fix makes it fail until the marker is removed


def _tz(hours, minutes=0):
    return dt.timezone(dt.timedelta(hours=hours, minutes=minutes))


# Every row 7 is all NULLs (except the key) to compare NULL handling too
COLUMNS = [
    Col("N_INT", "NUMBER(18,0)", "bigint", lambda i: (-1) ** i * i * 1_000_000_007, lambda v: v + 1),
    Col("N_DEC", "NUMBER(12,2)", "numeric(12,2)", lambda i: Decimal((-1) ** i * (i * 13757 % 10_000_000)) / 100, lambda v: v + Decimal("0.01")),
    Col("N_PLAIN", "NUMBER", "numeric", lambda i: Decimal(f"{i}.{i * 7919 % 10000:04d}"), lambda v: v + Decimal("0.0001")),
    Col("N_DOUBLE", "BINARY_DOUBLE", "double precision", lambda i: i + 0.25, lambda v: v + 0.5,
        override={"src": 'CAST("N_DOUBLE" AS NUMBER(38,10))', "tgt": 'CAST("n_double" AS NUMERIC(38,10))'},
        issue="diffdb-core doesn't support BINARY_DOUBLE: unsupported type reported by Oracle for \"N_DOUBLE\""),
    Col("N_AS_STR", "NUMBER(10)", "varchar(20)", lambda i: (i * 11, str(i * 11)), lambda v: (v[0] + 1, str(v[0] + 1))),
    Col("N_BOOL", "NUMBER(1)", "boolean", lambda i: (i % 2, bool(i % 2)), lambda v: (1 - v[0], not v[1])),
    Col("S_VAR", "VARCHAR2(100)", "varchar(100)", lambda i: f"name-{i} ünïcödé 'q' € ", lambda v: v + "x"),
    # PostgreSQL char(n) is blank-padded too, but only Oracle CHAR gets the automatic TRIM: trim both sides
    Col("S_CHAR", "CHAR(10)", "char(10)", lambda i: f"C{i}", lambda v: v + "x",
        override={"src": 'TRIM("S_CHAR")', "tgt": 'TRIM("s_char")'}),
    Col("S_NVAR", "NVARCHAR2(50)", "varchar(50)", lambda i: f"ñ{i}✓", lambda v: v + "x"),
    Col("S_AS_NUM", "VARCHAR2(20)", "numeric(12,2)", lambda i: (f"{i}.50", Decimal(f"{i}.50")), lambda v: (f"{v[1] + 1}", v[1] + 1)),
    Col("S_4000", "VARCHAR2(4000)", "varchar(4000)", lambda i: "v" * (i * 13 % 3900 + 1), lambda v: v + "x"),
    Col("C_CLOB", "CLOB", "text", lambda i: "clob-" * (i % 40) + str(i) + ("Z" * 9000 if i == 5 else ""), lambda v: v + "x"),
    Col("B_BLOB", "BLOB", "bytea", lambda i: bytes(range(i % 256)) + i.to_bytes(2, "big"), lambda v: v + b"\x00"),
    Col("B_RAW", "RAW(16)", "bytea", lambda i: i.to_bytes(16, "big"), lambda v: v + b"\x01",
        override={"src": 'RAWTOHEX("B_RAW")', "tgt": 'CAST(UPPER(ENCODE("b_raw", \'hex\')) AS VARCHAR)'},
        issue="Oracle LENGTH(RAW) counts hex digits (2 per byte), PostgreSQL LENGTH(bytea) counts bytes"),
    Col("D_DATE", "DATE", "timestamp(0)", lambda i: dt.datetime(2024, 1, 1) + dt.timedelta(days=i, seconds=i * 37), lambda v: v + dt.timedelta(seconds=1)),
    Col("D_DAY", "DATE", "date", lambda i: (dt.datetime(2024, 5, 1, 13, 45) + dt.timedelta(days=i), (dt.datetime(2024, 5, 1) + dt.timedelta(days=i)).date()),
        lambda v: (v[0] + dt.timedelta(days=1), v[1] + dt.timedelta(days=1))),
    Col("T_TS", "TIMESTAMP(6)", "timestamp(6)", lambda i: dt.datetime(2024, 3, 1, 12) + dt.timedelta(microseconds=i * 123457), lambda v: v + dt.timedelta(microseconds=1)),
    Col("T_TS3", "TIMESTAMP(3)", "timestamp(3)", lambda i: dt.datetime(2024, 3, 1, 12) + dt.timedelta(milliseconds=i * 1237), lambda v: v + dt.timedelta(milliseconds=1)),
    Col("T_TSTZ", "TIMESTAMP(6) WITH TIME ZONE", "timestamptz",
        lambda i: dt.datetime(2024, 7, 1, 8, 30, tzinfo=_tz(i % 12 - 5, 30 if i % 3 else 0)) + dt.timedelta(minutes=i, microseconds=i),
        lambda v: v + dt.timedelta(seconds=1), ora_bind="TO_TIMESTAMP_TZ({c}, 'YYYY-MM-DD HH24:MI:SS.FF6 TZH:TZM')",
        # Mixed offsets: without a "(+N hours)" connection suffix Oracle hashes the local wall time, PostgreSQL UTC
        override={"src": "\"T_TSTZ\" AT TIME ZONE 'UTC'"}),
    Col("FLAG_CHAR", "CHAR(1)", "boolean", lambda i: ("Y" if i % 2 else "N", bool(i % 2)), lambda v: ("N" if v[1] else "Y", not v[1])),
    Col("FLAG_VAR", "VARCHAR2(1)", "boolean", lambda i: ("Y" if i % 3 else "N", bool(i % 3)), lambda v: ("N" if v[1] else "Y", not v[1])),
    Col("X_XML", "XMLTYPE", "xml", lambda i: f"<r><id>{i}</id><v>{'w' * (i % 20 + 1)}</v></r>", lambda v: v.replace("</r>", "<e/></r>"),
        ora_bind="XMLTYPE({c})", nullable=False),
]
COLUMN_NAMES = [c.name for c in COLUMNS]
OVERRIDES = {c.name: c.override for c in COLUMNS if c.override}
# Every pair as configured (with its override), and the known corner cases with the shipped rules only
COLUMN_PARAMS = [pytest.param(c, True, id=c.name) for c in COLUMNS] + [
    pytest.param(c, False, id=f"{c.name}-default", marks=pytest.mark.xfail(reason=c.issue, strict=True))
    for c in COLUMNS if c.issue
]


def _split(col, value):
    """(oracle value, postgres value) of a column value."""
    if isinstance(value, tuple):
        return value
    if col.name == "T_TSTZ" and value is not None:
        return value.strftime("%Y-%m-%d %H:%M:%S.%f ") + value.strftime("%z")[:3] + ":" + value.strftime("%z")[3:], value
    return value, value


def _row_values(i):
    return [None if (i % 7 == 0 and c.nullable) else c.value(i) for c in COLUMNS]


# python-oracledb binds str as VARCHAR2 and datetime as DATE (no fractional seconds) unless told otherwise
_ORA_INPUT_SIZES = {"CLOB": oracledb.DB_TYPE_CLOB, "BLOB": oracledb.DB_TYPE_BLOB, "TIMESTAMP": oracledb.DB_TYPE_TIMESTAMP}


def _create_table(dbs, table, cols, rows_src, rows_tgt):
    """ID + `cols` on both sides; rows: (id, [value per column])."""
    dbs.create(table, [("ID", "NUMBER(10) NOT NULL")] + [(c.name, c.ora) for c in cols],
               [("id", "integer NOT NULL")] + [(c.name.lower(), c.pg) for c in cols], ["ID"], ["id"])
    binds = {c.name: c.ora_bind for c in cols if c.ora_bind}
    sizes = {c.name: _ORA_INPUT_SIZES[c.ora.split("(")[0]] for c in cols if c.ora.split("(")[0] in _ORA_INPUT_SIZES}
    names = ["ID", *(c.name for c in cols)]
    dbs.insert_ora(table, names, [(i, *(_split(c, v)[0] for c, v in zip(cols, vals, strict=True))) for i, vals in rows_src],
                   binds, sizes)
    dbs.insert_pg(table, [n.lower() for n in names],
                  [(i, *(psycopg2.Binary(p) if isinstance(p, bytes) else p
                         for p in (_split(c, v)[1] for c, v in zip(cols, vals, strict=True)))) for i, vals in rows_tgt])


def _key(k):
    """Key values (diffdb returns them as text) with whole numbers as int."""
    return tuple(int(v) if str(v).lstrip("-").isdigit() else v for v in k)


# ----------------------------------------------------------------------------------------------------------
# Each type pair on its own table: identical rows match, the changed rows are found (in that column only)
# ----------------------------------------------------------------------------------------------------------
CHANGED_IDS = (30, 31, 32)  # rows i % 7 == 0 hold NULLs; 35 goes from NULL to a value


@pytest.mark.parametrize(("col", "with_override"), COLUMN_PARAMS)
def test_type_pair(dbs, diff_mode, col, with_override):
    table = f"it_t_{col.name}"
    src = [(i, _row_values(i)) for i in range(1, ROWS + 1)]
    k = COLUMNS.index(col)
    tgt = []
    for i, vals in src:
        if i in CHANGED_IDS:
            vals = vals[:k] + [col.change(vals[k])] + vals[k + 1:]
        elif i == 35 and col.nullable:
            vals = vals[:k] + [col.value(i)] + vals[k + 1:]
        tgt.append((i, vals))
    _create_table(dbs, table, [col], [(i, [v[k]]) for i, v in src], [(i, [v[k]]) for i, v in tgt])
    tc = run_compare(table, transform_rules={col.name: col.override} if with_override and col.override else None)
    changed, one_sided = changed_columns(tc)
    expected = {(i,): [col.name.lower()] for i in CHANGED_IDS + ((35,) if col.nullable else ())}
    assert {_key(k): v for k, v in changed.items()} == expected
    assert not one_sided
    assert tc.status["counts"]["src_scanned"] == ROWS


# ----------------------------------------------------------------------------------------------------------
# All type pairs in one table (the checksum concatenates every column): source-only / target-only rows
# ----------------------------------------------------------------------------------------------------------
def test_all_types_rows(dbs, diff_mode):
    src = [(i, _row_values(i)) for i in range(1, ROWS + 2)]
    tgt = [(i, v) for i, v in src if i != 3]
    src = src[:-1]  # row ROWS + 1: target only
    _create_table(dbs, "it_all_types", COLUMNS, src, tgt)
    tc = run_compare("it_all_types", transform_rules=OVERRIDES)
    changed, one_sided = changed_columns(tc)
    assert not changed
    assert [_key(k) for k in one_sided.get("source_only", [])] == [(3,)]
    assert [_key(k) for k in one_sided.get("target_only", [])] == [(ROWS + 1,)]
    assert tc.status["status"].startswith("[ERROR] Diff Count = 2"), tc.status["status"]


def test_xml_empty_element(dbs):
    """Oracle serializes an empty element as <v/>, PostgreSQL as <v></v>: the automatic length rule sees equal
    documents as different. Override: write PostgreSQL's empty elements the Oracle way before taking the length."""
    col = next(c for c in COLUMNS if c.name == "X_XML")
    rows = [(i, [f"<r><v></v><w a='{i}'></w></r>"]) for i in range(1, 4)]
    _create_table(dbs, "it_xml_empty", [col], rows, rows)
    assert run_compare("it_xml_empty").diff_summary.total_diff == 3  # shipped rule only
    override = {"src": 'LENGTH(XMLSerialize(DOCUMENT "X_XML" NO INDENT))',
                "tgt": "LENGTH(REGEXP_REPLACE(\"x_xml\"::TEXT, '<([A-Za-z_][\\w.-]*)([^<>]*)></\\1>', '<\\1\\2/>', 'g'))"}
    assert run_compare("it_xml_empty", transform_rules={"X_XML": override}).diff_summary.total_diff == 0


# ----------------------------------------------------------------------------------------------------------
# Unscaled numbers get a scale (diffdb rejects them); TIMESTAMP(0) is named by diffdb-core (>= 0.2.1) itself
# ----------------------------------------------------------------------------------------------------------
def test_declared_datatypes(dbs, diff_mode):
    """Plain NUMBER key (no scale) <-> bigint, plain NUMBER <-> numeric(12,2), TIMESTAMP(0) [WITH TIME ZONE]."""
    dbs.create("it_declared",
               [("ID", "NUMBER NOT NULL"), ("AMT", "NUMBER"), ("TS0", "TIMESTAMP(0)"), ("TZ0", "TIMESTAMP(0) WITH TIME ZONE")],
               [("id", "bigint NOT NULL"), ("amt", "numeric(12,2)"), ("ts0", "timestamp(0)"), ("tz0", "timestamptz(0)")],
               ["ID"], ["id"])
    rows = [(i, Decimal(i * 37) / 4, dt.datetime(2024, 1, 1) + dt.timedelta(seconds=i * 61)) for i in range(1, ROWS + 1)]
    dbs.insert_ora("it_declared", ["ID", "AMT", "TS0", "TZ0"],
                   [(i, a, t, t.strftime("%Y-%m-%d %H:%M:%S +00:00")) for i, a, t in rows],
                   {"TZ0": "TO_TIMESTAMP_TZ({c}, 'YYYY-MM-DD HH24:MI:SS TZH:TZM')"}, {"TS0": oracledb.DB_TYPE_TIMESTAMP})
    second = dt.timedelta(seconds=1)
    dbs.insert_pg("it_declared", ["id", "amt", "ts0", "tz0"],
                  [(i, a + Decimal("0.01") if i == 40 else a, t + second if i == 41 else t,
                    (t + second if i == 42 else t).replace(tzinfo=UTC)) for i, a, t in rows])
    tc = run_compare("it_declared")
    src_cols = tc.src_info["columns"]
    assert src_cols["ID"] == {"datatype": "NUMERIC(38,0)"}   # the other side's scale (bigint)
    assert src_cols["AMT"] == {"datatype": "NUMERIC(38,2)"}  # the other side's scale (numeric(12,2))
    assert src_cols["TS0"] == src_cols["TZ0"] == {}          # no datatype: diffdb-core names them
    reported = TableSegment(database=engines.src_db_engine["engine"], table_path=("SALES", "IT_DECLARED"),
                            bisection_columns=("ID",), columns=src_cols).datatypes
    assert (reported["TS0"], reported["TZ0"]) == ("TIMESTAMP(0)", "TIMESTAMP(0) WITH TIME ZONE")
    changed, one_sided = changed_columns(tc)
    assert {_key(k): v for k, v in changed.items()} == {(40,): ["amt"], (41,): ["ts0"], (42,): ["tz0"]}
    assert not one_sided


def _unscaled_tables(dbs, table, big):
    """Oracle NUMBER <-> PostgreSQL varchar: the automatic rule makes the target CAST(... AS NUMERIC), so neither side
    has a scale. Target changes: row 40 in the 4th decimal, row 41 in the 6th; row 10 holds `big`."""
    dbs.create(table, [("ID", "NUMBER(10) NOT NULL"), ("V", "NUMBER")], [("id", "integer NOT NULL"), ("v", "varchar(60)")],
               ["ID"], ["id"])
    src = [(i, big if i == 10 else Decimal(i) + Decimal("0.125")) for i in range(1, ROWS + 1)]
    dbs.insert_ora(table, ["ID", "V"], src)
    change = {40: Decimal("0.0001"), 41: Decimal("0.000001")}
    dbs.insert_pg(table, ["id", "v"], [(i, str(v + change.get(i, 0))) for i, v in src])


def test_unscaled_number_scale(dbs, diff_mode):
    """Neither side has a scale: both are compared with UNSCALED_NUMBER_SCALE (5) decimals."""
    _unscaled_tables(dbs, "it_unscaled", Decimal(10) ** 32)  # 33 integer digits: the most NUMERIC(38,5) holds
    tc = run_compare("it_unscaled")
    assert tc.src_info["columns"]["V"] == {"datatype": "NUMERIC(38,5)"}
    assert tc.tgt_info["columns"]["v"] == {"transform_rule": '(CAST("v" AS NUMERIC))', "datatype": "NUMERIC(38,5)"}
    changed, one_sided = changed_columns(tc)
    assert {_key(k): v for k, v in changed.items()} == {(40,): ["v"]}  # row 41 differs beyond 5 decimals: rounded away
    assert not one_sided


def test_unscaled_number_overflow(dbs):
    """A value with more than 33 integer digits doesn't fit NUMERIC(38,5): PostgreSQL stops the table."""
    _unscaled_tables(dbs, "it_unscaled_big", Decimal(10) ** 33)
    with pytest.raises(Exception, match="numeric field overflow"):
        run_compare("it_unscaled_big")


# ----------------------------------------------------------------------------------------------------------
# String keys: Oracle orders bytes, PostgreSQL its collation; the COLLATE "C" rule keeps bisection ranges equal
# ----------------------------------------------------------------------------------------------------------
def test_string_key_order(dbs, diff_mode):
    chars = ["a", "A", "b", "B", "_", "-", ".", "0", "9", " ", "z", "Z"]  # diffdb's string-key characters
    keys = sorted({f"{a}{b}{c}" for a in chars for b in chars[::3] for c in chars[::5]})
    dbs.create("it_str_key", [("CODE", "VARCHAR2(20) NOT NULL"), ("VAL", "NUMBER(10)")],
               [("code", "varchar(20) NOT NULL"), ("val", "integer")], ["CODE"], ["code"])
    rows = [(k, i) for i, k in enumerate(keys)]
    dbs.insert_ora("it_str_key", ["CODE", "VAL"], rows)
    changed_key = keys[len(keys) // 2]
    dbs.insert_pg("it_str_key", ["code", "val"], [(k, v + (1 if k == changed_key else 0)) for k, v in rows])
    tc = run_compare("it_str_key")
    changed, one_sided = changed_columns(tc)
    assert changed == {(changed_key,): ["val"]}
    assert not one_sided
    assert tc.tgt_info["transform_columns"]["code"].startswith('("code" COLLATE "C"')


def test_clean_key(dbs, monkeypatch):
    """Keys with other characters (é, ~, ...) can't be bisected by diffdb; #CLEAN_KEY leaves them out."""
    from helper import table_compare
    monkeypatch.setattr(table_compare, "BISECTION_THRESHOLD", 4)  # split the 7 keys into ranges
    keys = ["A-1", "b.2", "C_3", "é4", "e~5", "F 6", "g7"]
    dbs.create("it_clean_key", [("CODE", "VARCHAR2(20) NOT NULL"), ("VAL", "NUMBER(10)")],
               [("code", "varchar(20) NOT NULL"), ("val", "integer")], ["CODE"], ["code"])
    dbs.insert_ora("it_clean_key", ["CODE", "VAL"], [(k, i) for i, k in enumerate(keys)])
    dbs.insert_pg("it_clean_key", ["code", "val"], [(k, i + (k == "é4")) for i, k in enumerate(keys)])
    with pytest.raises(ValueError, match="String_VaryingAlphanum"):
        run_compare("it_clean_key", bisection_factor=2)
    tc = run_compare("it_clean_key", where_clause="#CLEAN_KEY", bisection_factor=2)
    assert tc.diff_summary.total_diff == 0  # é4 (changed), e~5 and "F 6" are filtered out
    assert tc.status["counts"]["src_scanned"] == 4


# ----------------------------------------------------------------------------------------------------------
# Timezone suffix: Oracle local TIMESTAMP + "(+N hours)" == PostgreSQL timestamptz in UTC
# ----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("offset", [5, -2, 11])
def test_source_timezone_offset(dbs, offset):
    """Source on UTC-offset: `(+5 hours)` for UTC-5, `(-2 hours)` for UTC+2, two digits for UTC-11."""
    dbs.create("it_tz", [("ID", "NUMBER(10) NOT NULL"), ("TS", "TIMESTAMP(6)"), ("TSTZ", "TIMESTAMP(6) WITH TIME ZONE")],
               [("id", "integer NOT NULL"), ("ts", "timestamptz"), ("tstz", "timestamptz")], ["ID"], ["id"])
    local = [dt.datetime(2024, 1, 1, 10) + dt.timedelta(hours=i, microseconds=i) for i in range(50)]
    dbs.insert_ora("it_tz", ["ID", "TS", "TSTZ"],
                   [(i, ts, ts.strftime("%Y-%m-%d %H:%M:%S.%f") + f" {-offset:+03d}:00") for i, ts in enumerate(local)],
                   {"TSTZ": "TO_TIMESTAMP_TZ({c}, 'YYYY-MM-DD HH24:MI:SS.FF6 TZH:TZM')"}, {"TS": oracledb.DB_TYPE_TIMESTAMP})
    utc = [(ts + dt.timedelta(hours=offset)).replace(tzinfo=UTC) for ts in local]
    dbs.insert_pg("it_tz", ["id", "ts", "tstz"], [(i, ts, ts) for i, ts in enumerate(utc)])
    tc = run_compare("it_tz", src_conn=f"ORCL-IT({offset:+d} hours)")
    assert tc.diff_summary.total_diff == 0, changed_columns(tc)
    assert tc.src_info["transform_columns"]["TS"] == f"(\"TS\" + INTERVAL '{offset:+d}' HOUR)"


# ----------------------------------------------------------------------------------------------------------
# Table-config options: keys_override, renamed_cols, ignored_cols, transform_rules, where_clause, #AUTO_KEY
# ----------------------------------------------------------------------------------------------------------
@pytest.fixture
def orders(dbs):
    """No primary keys; the source has an extra LEGACY column and CUST_NAME is customer_name in the target."""
    dbs.create("it_orders",
               [("ORDER_NO", "NUMBER(10)"), ("LINE_NO", "NUMBER(5)"), ("CUST_NAME", "VARCHAR2(50)"),
                ("LEGACY", "VARCHAR2(10)"), ("NOTE", "CLOB"), ("AMOUNT", "NUMBER(10,2)")],
               [("order_no", "integer"), ("line_no", "smallint"), ("customer_name", "varchar(50)"),
                ("note", "text"), ("amount", "numeric(10,2)")])
    src = [(o, ln, f"cust {o}", "old", f"note {o}-{ln} " + "n" * ln, Decimal(o * 10 + ln) / 4)
           for o in range(1, 101) for ln in range(1, 4)]
    dbs.insert_ora("it_orders", ["ORDER_NO", "LINE_NO", "CUST_NAME", "LEGACY", "NOTE", "AMOUNT"], src)
    tgt = [(o, ln, name, note, amt) for o, ln, name, _, note, amt in src]
    # Differences: amount of order 20 line 2, note of order 80 line 1 (same length, other text)
    tgt = [(o, ln, n, note, amt + 1 if (o, ln) == (20, 2) else amt) for o, ln, n, note, amt in tgt]
    tgt = [(o, ln, n, note.replace("note", "NOTE") if (o, ln) == (80, 1) else note, a) for o, ln, n, note, a in tgt]
    dbs.insert_pg("it_orders", ["order_no", "line_no", "customer_name", "note", "amount"], tgt)
    return {
        "keys_override": ["ORDER_NO", "LINE_NO"],
        "renamed_cols": {"CUST_NAME": "customer_name"},
        "ignored_cols": ["LEGACY"],
    }


def test_config_options(orders):
    tc = run_compare("it_orders", **orders)
    changed, one_sided = changed_columns(tc)
    # NOTE is compared by LENGTH() (CLOB <-> text): the same-length change is not seen
    assert {_key(k): v for k, v in changed.items()} == {(20, 2): ["amount"]}
    assert not one_sided


def test_custom_lob_rule(orders):
    rules = {"NOTE": {"src": 'DBMS_LOB.SUBSTR("NOTE", 200, 1)', "tgt": 'SUBSTR("note", 1, 200)'}}
    tc = run_compare("it_orders", transform_rules=rules, **orders)
    changed, _ = changed_columns(tc)
    assert {_key(k): v for k, v in changed.items()} == {(20, 2): ["amount"], (80, 1): ["note"]}


def test_where_clause(orders):
    tc = run_compare("it_orders", where_clause="ORDER_NO > 50", **orders)
    assert tc.src_info["where_clause"] == '"ORDER_NO" > 50'
    assert tc.tgt_info["where_clause"] == '"order_no" > 50'
    assert tc.diff_summary.total_diff == 0  # order 20 is filtered out; order 80's change is equal-length
    assert tc.status["counts"]["src_scanned"] == 150


def test_where_clause_columns_anywhere(orders):
    """Columns next to operators and inside functions are translated too, incl. the renamed CUST_NAME."""
    tc = run_compare("it_orders", where_clause="ORDER_NO>50 AND UPPER(CUST_NAME) LIKE 'CUST%'", **orders)
    assert tc.src_info["where_clause"] == '"ORDER_NO">50 AND UPPER("CUST_NAME") LIKE \'CUST%\''
    assert tc.tgt_info["where_clause"] == '"order_no">50 AND UPPER("customer_name") LIKE \'CUST%\''
    assert tc.status["counts"]["src_scanned"] == 150


def test_auto_key(dbs, monkeypatch):
    """#AUTO_KEY-3 on a one-column key: the last third of the table. For a composite key, #AUTO_KEY compares each
    key column on its own, so give an explicit where_clause instead (test_where_clause)."""
    from helper import table_compare
    monkeypatch.setattr(table_compare, "AUTO_KEY_MIN_ROWS", 0)
    col = next(c for c in COLUMNS if c.name == "N_INT")
    rows = [(i, [col.value(i)]) for i in range(1, ROWS + 1)]
    _create_table(dbs, "it_auto_key", [col], rows, rows)
    tc = run_compare("it_auto_key", where_clause="#AUTO_KEY-3")
    assert tc.src_info["where_clause"] == '"ID" >= 200'
    assert tc.status["counts"]["src_scanned"] == tc.status["counts"]["tgt_scanned"] == 101


# ----------------------------------------------------------------------------------------------------------
# Run log: the results are written to the logging DB
# ----------------------------------------------------------------------------------------------------------
def test_run_log_written(dbs, orders):
    tc = run_compare("it_orders", **orders)
    import psycopg2 as pg

    from helper.workspace import conn_config
    cfg = {k: v for k, v in conn_config()["PSQL-data_validation"].items() if k != "driver"}
    with pg.connect(**cfg) as conn, conn.cursor() as cur:
        cur.execute("SELECT status->>'status', jsonb_array_length(result) FROM report.table_run_log WHERE run_id = %s",
                    (tc.run_info["run_id"],))
        status, results = cur.fetchone()
        cur.execute("SELECT count(*) FROM report.column_diffs WHERE run_id = %s", (tc.run_info["run_id"],))
        column_diffs = cur.fetchone()[0]
    assert status == tc.status["status"]
    assert results == 1 and column_diffs >= 1
    assert TGT_SCHEMA  # tables live in the target's default schema
