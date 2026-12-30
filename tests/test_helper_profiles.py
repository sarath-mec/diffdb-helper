"""helper/config YAML profiles (loading, validation, the rules they drive) and the helper's text parsing: connection
name suffixes and where-clause translation. No database needed."""

import datetime
import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from helper.config.profiles import (
    DIALECTS_DIR,
    MIGRATIONS_DIR,
    ColumnFacts,
    ProfileError,
    _build_dialect_profile,
    _build_migration_profile,
    _read_yaml,
    load_dialect_profile,
    load_migration_profile,
)
from helper.engines import parse_conn_name
from helper.table import InvalidError
from helper.table.datatypes import build_segment_columns
from helper.table.where import _translate_columns


def _facts(src, tgt, src_native="", tgt_native="", bisection=False, src_tz=False):
    return ColumnFacts(src=src, tgt=tgt, src_native=src_native, tgt_native=tgt_native, bisection=bisection, src_tz=src_tz)


class TestShippedProfiles(unittest.TestCase):
    def test_all_shipped_profiles_load(self):
        for path in DIALECTS_DIR.glob("*.yaml"):
            load_dialect_profile(path.stem)
        for path in MIGRATIONS_DIR.glob("*-to-*.yaml"):
            load_migration_profile(*path.stem.split("-to-"))

    def test_categories(self):
        ora, pg = load_dialect_profile("oracle"), load_dialect_profile("postgresql")
        self.assertEqual(ora.category("NUMBER(10,0)"), "INTEGER")
        self.assertEqual(ora.category("NUMBER(12,2)"), "NUMBER")
        self.assertEqual(ora.category("VARCHAR2(4000)"), "TEXT")
        self.assertEqual(ora.category("XMLTYPE"), "XML")
        self.assertEqual(pg.category("XML"), "XML")
        self.assertEqual(ora.category("SDO_GEOMETRY"), "SDO_GEOMETRY")  # unmatched: catalog type itself
        self.assertEqual(pg.category("TIMESTAMPTZ(3)"), "TIMESTAMPTZ")
        self.assertEqual(pg.category("DATE"), "DATE")

    def test_identifier_case_and_literals(self):
        ora, pg = load_dialect_profile("oracle"), load_dialect_profile("postgresql")
        self.assertIn("OWNER = 'SALES'", ora.query("schema_objects", schema=ora.case("sales")))
        self.assertIn("table_schema = 'sales'", pg.query("schema_objects", schema=pg.case("SALES")))
        self.assertEqual(pg.literal("TIMESTAMP", datetime.date(2024, 5, 6)), "TO_DATE('2024-05-06', 'YYYY-MM-DD')")
        self.assertEqual(pg.literal("STRING", "x"), "'x'")
        self.assertIsNone(pg.literal("BYTES", "x"))
        self.assertEqual(pg.literal("STRING", "O'BRIEN"), "'O''BRIEN'")  # quotes escaped
        self.assertEqual(ora.literal("INTEGER", 42), "42")

    def test_clean_key_allows_every_letter(self):
        import string
        for name in ("oracle", "postgresql"):
            cond = load_dialect_profile(name).clean_key_condition
            allowed = cond.split("UPPER({col}), '")[1].split("'")[0]
            self.assertTrue(set(string.ascii_uppercase + string.digits) <= set(allowed), name)


class TestOracleToPostgresRules(unittest.TestCase):
    def setUp(self):
        self.mig = load_migration_profile("oracle", "postgresql")

    def rule(self, facts):
        rule = self.mig.auto_rule(facts)
        return (rule.src, rule.tgt) if rule else None

    def test_first_match_wins(self):
        # A CHAR bisection column gets the collation, not the CHAR trim
        self.assertEqual(self.rule(_facts("STRING", "STRING", "CHAR(1)", "BPCHAR", bisection=True)),
                         (None, '"{col}" COLLATE "C" /*PSQL*/ '))
        self.assertEqual(self.rule(_facts("STRING", "STRING", "CHAR(1)", "BPCHAR")), ('TRIM("{col}")', None))

    def test_yn_boolean_on_nvarchar2(self):
        src = self.rule(_facts("STRING", "BOOLEAN", "NVARCHAR2(1)", "BOOLEAN"))[0]
        self.assertIn("CAST('Y' AS {src_native})", src)
        self.assertNotIn("CAST(", self.rule(_facts("STRING", "BOOLEAN", "VARCHAR2(1)", "BOOLEAN"))[0])

    def test_timezone_only_with_offset(self):
        self.assertEqual(self.rule(_facts("TIMESTAMP", "TIMESTAMPTZ", src_tz=True))[0], "\"{col}\" + INTERVAL '{tz}' HOUR")
        self.assertIsNone(self.rule(_facts("TIMESTAMP", "TIMESTAMPTZ")))

    def test_xml_as_length(self):
        self.assertEqual(self.rule(_facts("XML", "XML", "XMLTYPE", "XML")),
                         ('LENGTH(XMLSerialize(DOCUMENT "{col}" NO INDENT))', 'LENGTH("{col}"::TEXT)'))

    def test_unscaled_number(self):
        self.assertEqual(self.rule(_facts("NUMBER", "NUMBER", "NUMBER", "NUMERIC"))[1], 'CAST("{col}" AS NUMERIC(38,10))')
        self.assertIsNone(self.rule(_facts("NUMBER", "NUMBER", "NUMBER(12,2)", "NUMERIC(12,2)")))



class TestSegmentColumns(unittest.TestCase):
    """diffdb `columns`: transform rules only; a datatype just for numbers reported without a scale."""

    def columns(self, pairs, src_rules=None, tgt_rules=None):
        """[(src reported type, tgt reported type)] -> (src columns, tgt columns), with fake engines whose
        describe() returns those types (no database needed)."""
        from types import SimpleNamespace

        from diffdb.databases.oracle import Oracle
        from diffdb.databases.postgresql import PostgreSQL

        cols = {f"C{i}": f"c{i}" for i in range(len(pairs))}
        config = {"src_tgt_cols": cols}
        infos = [{"engine": SimpleNamespace(dialect=db.dialect, describe=lambda sql, side=side: [p[side] for p in pairs]),
                  "table": "S.T", "transform_columns": rules or {}}
                 for side, db, rules in ((0, Oracle, src_rules), (1, PostgreSQL, tgt_rules))]
        with redirect_stdout(io.StringIO()):
            return build_segment_columns(config, *infos)

    def test_reported_types_not_declared(self):
        src, tgt = self.columns([("NUMBER(10,0)", "bigint"), ("VARCHAR2", "text")], tgt_rules={"c1": '(TRIM("c1"))'})
        self.assertEqual(src, {"C0": {}, "C1": {}})
        self.assertEqual(tgt, {"c0": {}, "c1": {"transform_rule": '(TRIM("c1"))'}})

    def test_unscaled_number_gets_a_scale(self):
        # the other side's scale; a boolean or integer counts as 0; else UNSCALED_NUMBER_SCALE (5)
        src, tgt = self.columns([("NUMBER", "numeric(12,2)"), ("NUMBER", "boolean"), ("NUMBER", "integer"),
                                 ("NUMBER(12,3)", "numeric"), ("NUMBER", "character varying")])
        self.assertEqual([c.get("datatype") for c in src.values()],
                         ["NUMERIC(38,2)", "NUMERIC(38,0)", "NUMERIC(38,0)", None, "NUMERIC(38,5)"])
        self.assertEqual([c.get("datatype") for c in tgt.values()], [None, None, None, "NUMERIC(38,3)", None])


class TestValidation(unittest.TestCase):
    def assert_error(self, build, cfg, *fragments):
        with self.assertRaises(ProfileError) as ctx:
            build(Path("x.yaml"), cfg)
        for fragment in fragments:
            self.assertIn(fragment, str(ctx.exception))

    def test_dialect_errors(self):
        import yaml
        cfg = yaml.safe_load((DIALECTS_DIR / "oracle.yaml").read_text())
        cfg["bogus"] = 1
        cfg["type_categories"]["NOPE"] = ["^X"]
        cfg["queries"]["columns"] += " {nope}"
        self.assert_error(_build_dialect_profile, cfg, "unknown key `bogus`", "unknown category `NOPE`",
                          "unknown placeholder(s) ['nope']")

    def test_type_categories_format(self):
        import yaml
        cfg = yaml.safe_load((DIALECTS_DIR / "oracle.yaml").read_text())
        cfg["type_categories"] = [["^X", "STRING"]]
        self.assert_error(_build_dialect_profile, cfg, "`type_categories` must map CATEGORY: [regex, ...]")
        cfg["type_categories"] = {"STRING": [], "TEXT": ["("]}
        self.assert_error(_build_dialect_profile, cfg, "`type_categories.STRING` must be a non-empty list",
                          "`type_categories.TEXT`: invalid regex")

    def test_duplicate_yaml_key(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "dup.yaml")
            path.write_text("type_categories:\n  TEXT: ['^A']\n  TEXT: ['^B']\n")
            with self.assertRaisesRegex(ProfileError, "Duplicate key `TEXT`"):
                _read_yaml(path)

    def test_migration_errors(self):
        cfg = {
            "transform_rules": [{"when": {"tgt": "STRNG", "colour": 1, "src_native": "("}, "src": "{column}"},
                                {"when": {}}],
            "rule_types": [],
        }
        self.assert_error(_build_migration_profile, cfg, "unknown category `STRNG`", "unknown key `colour`",
                          "['column']", "needs `src` and/or `tgt`", "invalid regex", "unknown key `rule_types`")

    def test_missing_profile(self):
        with TemporaryDirectory() as tmp, self.assertRaises(ProfileError):
            from helper.config.profiles import _read_yaml
            _read_yaml(Path(tmp) / "nope.yaml")


if __name__ == "__main__":
    unittest.main()


class TestConnectionNames(unittest.TestCase):
    def test_timezone_suffix(self):
        for name, expected in [
            ("ORCL-SALESP", ("ORCL-SALESP", None)),
            ("ORCL-SALESP(+4 hours)", ("ORCL-SALESP", "+4")),
            ("ORCL-SALESP(+10 hours)", ("ORCL-SALESP", "+10")),
            ("ORCL-SALESP(-5 hours)", ("ORCL-SALESP", "-5")),
            (" ORCL-SALESP ( +1 Hour ) ", ("ORCL-SALESP", "+1")),
            ("PSQL-{schema}", ("PSQL-{schema}", None)),
        ]:
            self.assertEqual(parse_conn_name(name), expected, name)

    def test_bad_timezone_suffix(self):
        for name in ("ORCL-SALESP(4 hours)", "ORCL-SALESP(+5:30 hours)", "ORCL-SALESP(+100 hours)", "ORCL-SALESP(+4h hours)"):
            with self.assertRaises(InvalidError, msg=name):
                parse_conn_name(name)


_WHERE_COLS = {"UPDATED_AT": "updated_at", "OLD_ID": "new_id", "STATUS": "status", "TIMESTAMP": "timestamp"}
_WHERE_SRC = {"transform_columns": {"UPDATED_AT": "(\"UPDATED_AT\" + INTERVAL '+4' HOUR)"}}
_WHERE_TGT = {"transform_columns": {}}


class TestWhereTranslation(unittest.TestCase):
    """Free-text where_clause: source column names -> each side's column or transform rule."""

    def translate(self, clause):
        return _translate_columns(clause, _WHERE_COLS, _WHERE_SRC, _WHERE_TGT)

    def test_columns_anywhere(self):
        src, tgt = self.translate("UPDATED_AT>=DATE '2024-01-01' AND TRUNC(updated_at) < SYSDATE AND \"OLD_ID\"<>5")
        self.assertEqual(src, "(\"UPDATED_AT\" + INTERVAL '+4' HOUR)>=DATE '2024-01-01' AND "
                              "TRUNC((\"UPDATED_AT\" + INTERVAL '+4' HOUR)) < SYSDATE AND \"OLD_ID\"<>5")
        self.assertEqual(tgt, "\"updated_at\">=DATE '2024-01-01' AND TRUNC(\"updated_at\") < SYSDATE AND \"new_id\"<>5")

    def test_literals_and_other_words_untouched(self):
        clause = "STATUS IN ('STATUS', 'it''s OLD_ID') AND t.OLD_ID = 1 AND X_OLD_ID = 2 AND 1e5 > 0"
        src, tgt = self.translate(clause)
        self.assertEqual(src, clause.replace("STATUS IN", '"STATUS" IN'))
        self.assertEqual(tgt, clause.replace("STATUS IN", '"status" IN'))

    def test_typed_literal_keyword_not_a_column(self):
        # TIMESTAMP is a column here, but `TIMESTAMP '...'` is a literal
        src, tgt = self.translate("TIMESTAMP >= TIMESTAMP '2024-01-01 00:00:00'")
        self.assertEqual(src, "\"TIMESTAMP\" >= TIMESTAMP '2024-01-01 00:00:00'")
        self.assertEqual(tgt, "\"timestamp\" >= TIMESTAMP '2024-01-01 00:00:00'")

    def test_spacing_kept(self):
        self.assertEqual(self.translate("STATUS  =\n  'A'")[1], "\"status\"  =\n  'A'")
