-- Handy queries on the logging database. The DDLs create the views in the `report` schema; change it here if
-- you set another "schema" on the "LOG_DB" entry of connections.py.

-- Runs that did not fully match
SELECT * FROM report.run_summary
WHERE run_id IN (
  SELECT run_id FROM report.run_summary
  WHERE status != '[SUCCESS] All Matching');

-- Runs between one source and one target connection (fill in the names from workspace/connections.py)
SELECT * FROM report.run_summary
WHERE run_id IN (
  SELECT run_id FROM report.table_run_log
  WHERE src_conn = '<source connection>'
  AND tgt_conn = '<target connection>');

-- Housekeeping: keep only the latest run per (user, connections, tables, where clause)
DELETE FROM report.table_run_log
WHERE run_id NOT IN (
   SELECT run_id FROM (
       SELECT username , src_conn, tgt_conn, src_table, tgt_table,
              (config -> 'params' ->> 'where_clause')::VARCHAR AS where_clause,
              MAX(run_id) AS run_id,
              COUNT(*)
       FROM report.table_run_log
       GROUP BY 1,2,3,4,5,6));

DELETE FROM report.table_thread_log
WHERE run_id NOT IN (SELECT run_id FROM report.table_run_log);

-- Slow target-side queries (over 1 second) for the runs of one target connection
SELECT * FROM report.table_thread_log tt
WHERE database = 'POSTGRESQL'
AND run_id IN (SELECT run_id FROM report.table_run_log trl WHERE trl.tgt_conn = '<target connection>')
AND duration > 1;
