"""Live tests against the Oracle Free + PostgreSQL containers of tests/integration/compose.yaml.

They run the whole helper flow (catalog -> transform rules -> diffdb segments -> diff -> run log) on real
databases, with tests/integration/workspace/ as the workspace. Every test is skipped when the databases are
not reachable:

    docker compose -f tests/integration/compose.yaml up -d --wait
    uv run pytest tests/integration -v
"""

import os
from pathlib import Path

import pytest

# The workspace (connections.py) must be chosen before anything reads it; conn_config() is cached
os.environ["DIFFDB_WORKSPACE"] = str(Path(__file__).parent / "workspace")

import oracledb
import psycopg2

from helper import (
    engines,
    table_compare,
    workspace,
)
from helper.reporting.run_log import db_logger

SRC_CONN, TGT_CONN = "ORCL-IT", "PSQL-IT"
SRC_SCHEMA, TGT_SCHEMA = "SALES", "public"


def _registry():
    workspace.conn_config.cache_clear()
    engines._get_db_info.cache_clear()
    return workspace.conn_config()


def _ora_connect():
    cfg = {k: v for k, v in _registry()[SRC_CONN].items() if k != "driver"}
    return oracledb.connect(**cfg, tcp_connect_timeout=3)


def _pg_connect():
    cfg = {k: v for k, v in _registry()[TGT_CONN].items() if k != "driver"}
    conn = psycopg2.connect(**cfg, connect_timeout=3)
    conn.autocommit = True
    return conn


class Databases:
    """Raw driver connections, to create the test tables (the helper opens its own diffdb engines)."""

    def __init__(self):
        self.ora = _ora_connect()
        self.pg = _pg_connect()

    def close(self):
        self.ora.close()
        self.pg.close()

    def create(self, table, ora_columns, pg_columns, ora_pk=None, pg_pk=None):
        """(Re)create SALES.<TABLE> and public.<table> from [(name, type), ...] lists."""
        ora_cols = [f'"{name}" {sql}' for name, sql in ora_columns] + ([f"PRIMARY KEY ({', '.join(ora_pk)})"] if ora_pk else [])
        pg_cols = [f'"{name}" {sql}' for name, sql in pg_columns] + ([f"PRIMARY KEY ({', '.join(pg_pk)})"] if pg_pk else [])
        with self.ora.cursor() as cur:
            cur.execute(f"BEGIN EXECUTE IMMEDIATE 'DROP TABLE {SRC_SCHEMA}.{table.upper()} PURGE'; "
                        "EXCEPTION WHEN OTHERS THEN IF SQLCODE != -942 THEN RAISE; END IF; END;")
            cur.execute(f"CREATE TABLE {SRC_SCHEMA}.{table.upper()} ({', '.join(ora_cols)})")
        with self.pg.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {TGT_SCHEMA}.{table.lower()}")
            cur.execute(f"CREATE TABLE {TGT_SCHEMA}.{table.lower()} ({', '.join(pg_cols)})")

    def insert_ora(self, table, columns, rows, binds=None, input_sizes=None):
        """rows: tuples in `columns` order; binds: {column: SQL around :name} for columns needing a conversion."""
        binds = binds or {}
        values = ", ".join(binds.get(c, "{c}").format(c=f":b{i}") for i, c in enumerate(columns))
        sql = f"INSERT INTO {SRC_SCHEMA}.{table.upper()} ({', '.join(f'"{c}"' for c in columns)}) VALUES ({values})"
        with self.ora.cursor() as cur:
            if input_sizes:
                cur.setinputsizes(**{f"b{columns.index(c)}": t for c, t in input_sizes.items()})
            cur.executemany(sql, [{f"b{i}": v for i, v in enumerate(row)} for row in rows])
        self.ora.commit()

    def insert_pg(self, table, columns, rows):
        sql = (f"INSERT INTO {TGT_SCHEMA}.{table.lower()} ({', '.join(f'"{c}"' for c in columns)}) "
               f"VALUES ({', '.join(['%s'] * len(columns))})")
        with self.pg.cursor() as cur:
            cur.executemany(sql, rows)


@pytest.fixture(scope="session")
def dbs():
    try:
        databases = Databases()
    except Exception as e:
        pytest.skip(f"Test databases not reachable ({type(e).__name__}: {e}); "
                    "start them with: docker compose -f tests/integration/compose.yaml up -d --wait")
    yield databases
    databases.close()
    engines.close_engines()


@pytest.fixture(params=["download", "checksum"])
def diff_mode(request, monkeypatch):
    """download: every segment is below the bisection threshold, so rows are compared in memory.
    checksum: a tiny threshold, so the databases compute and compare checksums (the hashing of every type)."""
    if request.param == "checksum":
        monkeypatch.setattr(table_compare, "BISECTION_THRESHOLD", 8)
    return request.param


def run_compare(table, *, src_table=None, tgt_table=None, src_conn=SRC_CONN, tgt_conn=TGT_CONN, where_clause=None,
                ignored_cols=None, renamed_cols=None, keys_override=None, bisection_cols=None, transform_rules=None,
                mismatch_cols=None, error_limit=1000, bisection_factor=4):
    """TableCompare.run() as batch.diff_table_wrapper calls it, raising instead of recording exceptions."""
    db_logger.reset()
    src_table = src_table or f"{SRC_SCHEMA}.{table.upper()}"
    tgt_table = tgt_table or f"{TGT_SCHEMA}.{table.lower()}"
    tc = table_compare.TableCompare(src_conn, tgt_conn, src_table, tgt_table, where_clause, 1)
    tc.run(ignored_cols, renamed_cols, keys_override, bisection_cols, transform_rules, mismatch_cols, error_limit, bisection_factor)
    return tc


def changed_columns(tc):
    """{key tuple: sorted target columns} of the changed rows, and the one-sided keys by kind."""
    changed, one_sided = {}, {}
    for kd in tc.diff_summary.key_diffs:
        if kd.kind == "changed":
            changed[kd.key] = sorted(cd.target_column for cd in kd.column_diffs)
        else:
            one_sided.setdefault(kd.kind, []).append(kd.key)
    return changed, one_sided
