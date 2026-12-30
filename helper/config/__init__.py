"""Advanced helper configuration (see README.md here). Connections and passwords are in the workspace's connections.py.

settings.py        logging DB, run defaults, thresholds
dialects/*.yaml    per database type: catalog queries, type categories, literals
migrations/*.yaml  per source -> target pair: automatic transform rules
profiles.py        loads and validates the YAML profiles
"""
