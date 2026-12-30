"""Connection registry: connection name -> diffdb connection settings. See README.md.

`driver` picks the database; the other keys go straight to that driver's connect():
Oracle -> python-oracledb, PostgreSQL -> psycopg2. The password key is `password` for both.
"""

CONN_CONFIG = {
    "ORCL-SALESP": {
        "driver": "oracle",
        "user": "<user>",
        "password": "<password>",
        "dsn": "(DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST=<host>)(PORT=<port>))(CONNECT_DATA=(SERVICE_NAME=<service_name>)))",
    },
    "PSQL-sales": {
        "driver": "postgresql",
        "host": "<host>",
        "port": "<port>",
        "database": "<database>",
        "user": "<user>",
        "password": "<password>",
    },
    # Run results are logged here (LOG_DB in helper/config/settings.py)
    "PSQL-data_validation": {
        "driver": "postgresql",
        "host": "<host>",
        "port": "<port>",
        "database": "data_validation",
        "user": "<user>",
        "password": "<password>",
    },
}
