"""Connection registry of the live tests: the databases of tests/integration/compose.yaml (test-only passwords)."""

CONN_CONFIG = {
    "ORCL-IT": {
        "driver": "oracle",
        "user": "sales",
        "password": "Sales_pw1",
        "dsn": "127.0.0.1:51521/FREEPDB1",
    },
    "PSQL-IT": {
        "driver": "postgresql",
        "host": "127.0.0.1",
        "port": 55432,
        "database": "sales",
        "user": "postgres",
        "password": "Postgres_pw1",
    },
    # Reserved name: run logs go to the compose PostgreSQL ("schema" defaults to "report")
    "LOG_DB": {
        "driver": "postgresql",
        "host": "127.0.0.1",
        "port": 55432,
        "database": "data_validation",
        "user": "postgres",
        "password": "Postgres_pw1",
    },
}
