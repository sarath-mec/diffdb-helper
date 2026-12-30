"""The user workspace: connection registry, product table configs and notebooks (template: ~example/).

Found at $DIFFDB_WORKSPACE, else the repository root. connections.py is loaded by path, never imported as a package,
so the tool doesn't depend on it and local passwords can't end up in a built package. See ~example/README.md.
"""

import functools
import os
import runpy
from pathlib import Path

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
