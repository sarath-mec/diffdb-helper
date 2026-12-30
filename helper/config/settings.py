"""Helper settings: logging DB, run defaults and thresholds. See helper/config/README.md.

Values here apply to every table; a product JSON config overrides the per-table ones
(`error_limit`, `bisection_factor`, `thread_count`) for its own tables.
"""

import os

# ----------------------------------------------------------------------------------------------------------
# Logging database (run results, query logs, recent-run skip check). DDLs in ~ddls/.
# ----------------------------------------------------------------------------------------------------------
LOG_DB = os.environ.get("DIFFDB_LOG_DB", "PSQL-data_validation")  # connection name in connections.py
LOG_SCHEMA = os.environ.get("DIFFDB_LOG_SCHEMA", "report")

# ----------------------------------------------------------------------------------------------------------
# Per-table defaults (overridable in the product JSON config)
# ----------------------------------------------------------------------------------------------------------
DEFAULT_ERROR_LIMIT = 1000      # stop after this many differing keys (-1: no limit)
DEFAULT_BISECTION_FACTOR = 32   # segments per bisection step
DEFAULT_THREAD_COUNT = 1        # worker threads per database connection

# ----------------------------------------------------------------------------------------------------------
# Batch runs (diffdb-complete.ipynb)
# ----------------------------------------------------------------------------------------------------------
DEFAULT_SKIP_INTERVAL = "1 DAY"  # skip tables with a run in this PostgreSQL interval

# ----------------------------------------------------------------------------------------------------------
# Diff tuning
# ----------------------------------------------------------------------------------------------------------
BISECTION_THRESHOLD = 20_000    # segments with fewer rows are downloaded and diffed in memory
AUTO_KEY_MIN_ROWS = 300_000     # #AUTO_KEY-N is dropped for tables with fewer source rows
UNSCALED_NUMBER_SCALE = 5       # fractional digits compared for a number reported without a scale (plain NUMBER /
                                # numeric, Oracle LENGTH() / CASE) when the other side has none either (else it takes
                                # the other side's scale). Differences beyond 5 decimals are rounded away, and values
                                # need at most 33 integer digits (NUMERIC(38,5)). 0 compares whole numbers

# ----------------------------------------------------------------------------------------------------------
# Schema matching
# ----------------------------------------------------------------------------------------------------------
MAX_ASSUMED_KEYS = 5            # integer columns assumed as keys when neither side has a primary key
