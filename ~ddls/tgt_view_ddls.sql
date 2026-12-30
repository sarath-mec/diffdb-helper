--======================================================================================
SET client_encoding TO 'UTF8';
SET ROLE TO wms_admin;
SET search_path TO "report";
--======================================================================================
-- Run Status View
----------------------------------------------------------------------------------------
DROP VIEW IF EXISTS "report".run_summary;
--
CREATE OR REPLACE VIEW "report".run_summary AS
WITH exploded AS
(
SELECT
  r.username,
  r.run_id,
  r.src_conn, r.tgt_conn,
  r.src_table, r.tgt_table,
  (r.status -> 'counts' ->> 'src_total')::int AS src_total_rows,
  (r.status -> 'counts' ->> 'tgt_total')::int AS tgt_total_rows,
  (r.status -> 'counts' ->> 'unchanged')::int AS unchanged_rows,
  (r.status -> 'counts' ->> 'different')::int AS different_rows,
  (r.status -> 'counts' ->> 'src_extra')::int AS src_extra_rows,
  (r.status -> 'counts' ->> 'tgt_extra')::int AS tgt_extra_rows,
  (r.status ->> 'status')::varchar AS status,
  (r.status ->> 'comments')::varchar AS comments,
  ROUND(r.duration) AS duration,
  r.run_time
FROM report.table_run_log AS r
)
SELECT
  r.username,
  r.run_id,
  CASE WHEN p.flag = 'S' THEN r.src_conn ELSE r.tgt_conn END AS conn,
  CASE WHEN p.flag = 'S' THEN r.src_table ELSE r.tgt_table END AS table_name,
  r.status, r.comments,
  r.unchanged_rows, r.different_rows,
  CASE WHEN p.flag = 'S' THEN r.src_extra_rows ELSE r.tgt_extra_rows END AS extra_rows,
  CASE WHEN p.flag = 'S' THEN r.src_total_rows ELSE r.tgt_total_rows END AS total_rows,
  r.duration,
  r.run_time
FROM exploded r,
     (SELECT 'S' flag UNION SELECT 'T' AS flag) AS p
ORDER BY 1,2,3;
--======================================================================================
-- Column Details View
----------------------------------------------------------------------------------------
DROP VIEW IF EXISTS "report".column_details;
--
CREATE OR REPLACE VIEW "report".column_details AS
SELECT
  r.username, r.run_id,
  r.src_conn, r.tgt_conn, r.src_table, r.tgt_table,
  ordered.tgt_lookup_col,
  schema_info.src_tgt_config ->> 'src_rule' AS src_col_rule,
  schema_info.src_tgt_config ->> 'tgt_rule' AS tgt_col_rule,
  schema_info.src_tgt_config ->> 'sdtype' AS src_dtype,
  schema_info.src_tgt_config ->> 'tdtype' AS tgt_dtype,
  CASE WHEN (schema_info.src_tgt_config ->> 'key')::bool THEN TRUE ELSE FALSE END AS key_col,
  CASE WHEN (schema_info.src_tgt_config ->> 'bisection')::bool THEN TRUE ELSE FALSE END AS bisection_col,
  r.run_time
FROM report.table_run_log AS r
     JOIN LATERAL jsonb_array_elements_text(r.config #> '{tgt_cols_order}') WITH ORDINALITY AS ordered(tgt_lookup_col, idx) ON TRUE
     JOIN LATERAL jsonb_array_elements(r.config #> '{src_tgt_config}') WITH ORDINALITY AS schema_info(src_tgt_config, idx) ON ordered.idx = schema_info.idx;
--======================================================================================
-- Run Diff at Column View
----------------------------------------------------------------------------------------
DROP VIEW IF EXISTS "report".column_diffs;
--
CREATE OR REPLACE VIEW "report".column_diffs AS
WITH run_log AS
(
SELECT
  r.username, r.run_id, r.run_time,
  r.src_conn, r.tgt_conn, r.src_table, r.tgt_table,
  r.config, r.result
FROM report.table_run_log AS r
),
table_columns AS
(
SELECT
  r.username, r.run_id,
  ordered.tgt_lookup_col,
  schema_info.src_tgt_config ->> 'src_rule' AS src_col_rule,
  schema_info.src_tgt_config ->> 'tgt_rule' AS tgt_col_rule,
  schema_info.src_tgt_config ->> 'sdtype' AS src_dtype,
  schema_info.src_tgt_config ->> 'tdtype' AS tgt_dtype,
  CASE WHEN (schema_info.src_tgt_config ->> 'key')::bool THEN TRUE ELSE FALSE END AS key_col
FROM run_log r
     JOIN LATERAL jsonb_array_elements_text(r.config #> '{tgt_cols_order}') WITH ORDINALITY AS ordered(tgt_lookup_col, idx) ON TRUE
     JOIN LATERAL jsonb_array_elements(r.config #> '{src_tgt_config}') WITH ORDINALITY AS schema_info(src_tgt_config, idx) ON ordered.idx = schema_info.idx
),
diff_results AS
(
SELECT
  r.username, r.run_id, diff.idx,
  diff.row ->> 'match_flag' AS diff_flag,
  diff.row -> 'keys' AS diff_keys,
  diff.row -> 'diff' AS diff_rows
FROM run_log AS r
     JOIN LATERAL jsonb_array_elements(r.result) WITH ORDINALITY AS diff(row, idx) ON TRUE
),
diff_row_keys AS
(
SELECT
  r.username, r.run_id, r.idx, r.diff_flag,
  string_agg( col.src_col_rule || ' = ' || quote_literal(diff.key ->> 1), (CHR(10) || 'AND ') ORDER BY diff.idx) AS src_key_clause,
  string_agg( col.tgt_col_rule || ' = ' || quote_literal(diff.key ->> 1), (CHR(10) || 'AND ') ORDER BY diff.idx) AS tgt_key_clause
FROM diff_results r
     JOIN LATERAL jsonb_array_elements(diff_keys) WITH ORDINALITY AS diff(key, idx) ON TRUE
     JOIN table_columns AS col ON col.username = r.username AND col.run_id = r.run_id AND col.tgt_lookup_col = (diff.key ->> 0) -- AND col.key_col commenting to add bisection cols as well
WHERE r.diff_flag <> 'SAME'
GROUP BY
  r.username, r.run_id, r.idx, r.diff_flag
),
diff_row_columns AS
(
SELECT
  r.username, r.run_id, r.idx, diff_column,
  col.src_col_rule, col.src_dtype, col.tgt_col_rule, col.tgt_dtype,
  diff_values ->> 0 AS src_value,
  diff_values ->> 1 AS tgt_value
FROM diff_results r
     JOIN LATERAL jsonb_each(diff_rows) AS kv(diff_column, diff_values) ON TRUE
     LEFT JOIN table_columns AS col ON col.username = r.username AND col.run_id = r.run_id AND col.tgt_lookup_col = diff_column
)
SELECT
  rl.username, rl.run_id,
  rl.src_conn, rl.tgt_conn,
  rl.src_table, rl.tgt_table,
  rk.idx AS diff_idx, rk.diff_flag,
  rc.diff_column, rc.src_value, rc.tgt_value,
  'SELECT ' || COALESCE(rc.src_col_rule , '*') || CHR(10) || 'FROM ' || rl.src_table || CHR(10) || 'WHERE ' || rk.src_key_clause AS src_query,
  'SELECT ' || COALESCE(rc.tgt_col_rule , '*') || CHR(10) || 'FROM ' || rl.tgt_table || CHR(10) || 'WHERE ' || rk.tgt_key_clause AS tgt_query,
  rc.src_dtype, rc.tgt_dtype,
  rl.run_time
FROM run_log rl
     JOIN diff_row_keys rk ON rk.username = rl.username AND rk.run_id = rl.run_id
     LEFT JOIN diff_row_columns rc ON rc.username = rk.username AND rc.run_id = rk.run_id AND rc.idx = rk.idx
ORDER BY 1,2;
--======================================================================================
COMMIT;
RESET ROLE;
--======================================================================================
