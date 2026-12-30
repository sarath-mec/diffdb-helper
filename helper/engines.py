"""Connection names (the workspace's connections.py) -> diffdb engines, and the source/target engines reused between runs."""

import functools
import re

from diffdb import connect

from helper.reporting.console import log
from helper.table import InvalidError
from helper.workspace import conn_config, workspace_dir

#===========================================================================================================
# Connection Info, Timezone & SQL Engine
#-----------------------------------------------------------------------------------------------------------
# "(+N hours)" / "(-N hours)": hours added to the source's local time to get UTC (+4 for UTC-4)
_TZ_SUFFIX = re.compile(r"^\s*(.*?)\s*\(\s*([+-]\d{1,2})\s+hours?\s*\)\s*$", re.IGNORECASE)


def parse_conn_name(conn_base):
    """(connection name, hour offset such as '+4' / '-5' or None) for 'ORCL-SALESP(+4 hours)' or 'ORCL-SALESP'."""
    match = _TZ_SUFFIX.match(conn_base)
    if match:
        return match.group(1), match.group(2)
    if re.search(r"\(.*hour", conn_base, re.IGNORECASE):
        raise InvalidError(f"[EXCEPTION] Bad timezone suffix in `{conn_base}`: expected e.g. `(+4 hours)` or `(-5 hours)`: "
                           "whole hours added to the source's local time to get UTC")
    return conn_base, None


@functools.cache
def _get_db_info(conn_base):
    """Registry entry for a connection name such as 'ORCL-SALESP(+4 hours)' (the TZ suffix is optional)."""
    parsed_conn, param_db_tz = parse_conn_name(conn_base)
    registry = conn_config()
    if parsed_conn not in registry:
        raise InvalidError(f"[EXCEPTION] Connection `{parsed_conn}` not found in {workspace_dir() / 'connections.py'}")
    db_info = dict(registry[parsed_conn])  # Shallow copy
    # Replace the db_tz from param value
    db_info["config"] = {"tz": param_db_tz}
    log("[🔰]" + " | ".join([f"{k.upper()}: {v}" for k, v in db_info.items() if not k.startswith('pass')]))
    return db_info


def get_config_tz(conn):
    """Hour offset ('+4', '-5') from the connection's '(+N hours)' suffix, or None."""
    return _get_db_info(conn)["config"]["tz"]


# Get SQL Engine using diffdb connect
def get_sql_engine(conn, thread_count=1):
    """diffdb engine and dialect name ('ORACLE', 'POSTGRESQL', ... = driver upper case) for a connection name."""
    db_conf = {k: v for k, v in _get_db_info(conn).items() if k != "config"}
    engine = connect(db_conf=db_conf, thread_count=thread_count)  # DB thread Count
    return engine, db_conf["driver"].upper()


#===========================================================================================================
# Source & Target engines, reused between runs of the batch notebook
#-----------------------------------------------------------------------------------------------------------
src_db_engine = {"engine": None, "dialect": None, "conn": None}
tgt_db_engine = {"engine": None, "dialect": None, "conn": None}


def _open(holder, conn, thread_count):
    key = (conn, thread_count)
    if holder["engine"] is not None and holder["conn"] == key:
        return  # same connection already open
    _close(holder)
    holder["engine"], holder["dialect"] = get_sql_engine(conn, thread_count)
    holder["conn"] = key


def _close(holder):
    if holder["engine"] is not None:
        holder["engine"].close()
    holder.update(engine=None, conn=None)


def init_src_tgt_db_engines(src_conn, tgt_conn, thread_count=1, reset_engine=True, label=""):
    """Connect the source and/or target engine. reset_engine=True always reconnects; otherwise an open
    engine on the same connection (and thread count) is reused."""
    # Close the current Connection
    if reset_engine:
        close_engines()
    # Reset Source & Target connection
    if src_conn:
        _open(src_db_engine, src_conn, thread_count)
    if tgt_conn:
        _open(tgt_db_engine, tgt_conn, thread_count)
    log(f"[🔰]{label} {'⚠️ Reinitialized DB Engines' if reset_engine else '💠 Reusing DB Engines'}", True, False)


def close_engines():
    _close(src_db_engine)
    _close(tgt_db_engine)
