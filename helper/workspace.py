"""The user workspace: connection registry, product table configs and notebooks (template: ~example/).

Found at $DIFFDB_WORKSPACE, else the repository root. connections.py is loaded by path, never imported as a package,
so the tool doesn't depend on it and local passwords can't end up in a built package. See ~example/README.md.
"""

import functools
import os
import runpy
from pathlib import Path

from helper.config.settings import DEFAULT_LOG_SCHEMA

DEFAULT_WORKSPACE = Path(__file__).resolve().parent.parent


def workspace_dir() -> Path:
    return Path(os.environ.get("DIFFDB_WORKSPACE", DEFAULT_WORKSPACE)).expanduser().resolve()


@functools.cache
def conn_config() -> dict:
    """CONN_CONFIG from <workspace>/connections.py: connection name -> diffdb connection settings."""
    path = workspace_dir() / "connections.py"
    if not path.is_file():
        raise FileNotFoundError(f"Connection registry not found: {path} (copy ~example/connections.py there, or set DIFFDB_WORKSPACE)")
    return runpy.run_path(str(path))["CONN_CONFIG"]


LOG_DB = "LOG_DB"  # CONN_CONFIG entry of the logging PostgreSQL DB


def log_db_connect_kwargs() -> dict:
    """psycopg2.connect() kwargs of the logging DB: CONN_CONFIG["LOG_DB"] without `driver` and `schema`."""
    return {k: v for k, v in _log_db_entry().items() if k not in ("driver", "schema")}


def log_schema() -> str:
    """Schema of the run-log tables and views: CONN_CONFIG["LOG_DB"]["schema"], else DEFAULT_LOG_SCHEMA."""
    return _log_db_entry().get("schema", DEFAULT_LOG_SCHEMA)


def _log_db_entry() -> dict:
    entry = conn_config().get(LOG_DB)
    if entry is None:
        raise KeyError(f'No "{LOG_DB}" entry in {workspace_dir() / "connections.py"}: add the logging PostgreSQL DB '
                       f'(see ~example/connections.py)')
    if entry.get("driver") != "postgresql":
        raise ValueError(f'CONN_CONFIG["{LOG_DB}"] must be a PostgreSQL connection (driver "postgresql")')
    return entry
