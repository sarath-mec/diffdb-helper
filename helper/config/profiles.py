"""YAML profiles holding everything database-specific in the helper wrapper.

- ``dialects/<driver>.yaml``: one per database type (catalog queries, type categories, SQL literals).
  ``<driver>`` is the connection's ``driver`` in connections.py, lower case.
- ``migrations/<src>-to-<tgt>.yaml``: one per source/target pair (automatic transform rules). The compared
  datatypes are not configured: diffdb-core takes the types the databases report.

Profiles are validated on load: an unknown key, category, regex or placeholder raises
``ProfileError`` naming the file and the problem. See helper/config/README.md.
"""

import functools
import re
import string
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

CONFIG_DIR = Path(__file__).parent
DIALECTS_DIR = CONFIG_DIR / "dialects"
MIGRATIONS_DIR = CONFIG_DIR / "migrations"

# Normalized type vocabulary the dialects map catalog types to and the migration rules match on
CATEGORIES = frozenset({"STRING", "TEXT", "INTEGER", "NUMBER", "TIMESTAMP", "TIMESTAMPTZ", "DATE", "BOOLEAN", "BYTES", "XML"})

class ProfileError(ValueError):
    """Raised when a helper profile YAML is missing or malformed."""


#===========================================================================================================
# Small validation helpers
#-----------------------------------------------------------------------------------------------------------
def _placeholders(template: str) -> set[str]:
    return {f for _, f, _, _ in string.Formatter().parse(template) if f is not None}


class _Checker:
    def __init__(self, path: Path):
        self.path = path
        self.errors: list[str] = []

    def keys(self, where: str, data: Any, allowed: set[str], required: set[str] = frozenset()) -> dict:
        if not isinstance(data, dict):
            self.errors.append(f"`{where}` must be a mapping")
            return {}
        for k in data.keys() - allowed:
            self.errors.append(f"`{where}`: unknown key `{k}`; allowed: {sorted(allowed)}")
        for k in required - data.keys():
            self.errors.append(f"`{where}`: missing key `{k}`")
        return data

    def template(self, where: str, tmpl: Any, allowed: set[str]) -> None:
        if not isinstance(tmpl, str):
            self.errors.append(f"`{where}` must be a string")
            return
        try:
            unknown = {p.split(".")[0].split("[")[0] for p in _placeholders(tmpl)} - allowed
        except ValueError as ex:
            self.errors.append(f"`{where}`: bad template ({ex})")
            return
        if unknown:
            self.errors.append(f"`{where}`: unknown placeholder(s) {sorted(unknown)}; allowed: {sorted(allowed)}")

    def regex(self, where: str, pattern: Any) -> re.Pattern | None:
        try:
            return re.compile(pattern, re.DOTALL)
        except (re.error, TypeError) as ex:
            self.errors.append(f"`{where}`: invalid regex {pattern!r} ({ex})")
            return None

    def category(self, where: str, value: Any) -> tuple[str, ...]:
        values = tuple(value) if isinstance(value, list) else (value,)
        for v in values:
            if v not in CATEGORIES:
                self.errors.append(f"`{where}`: unknown category `{v}`; known: {sorted(CATEGORIES)}")
        return values

    def raise_if_errors(self) -> None:
        if self.errors:
            raise ProfileError(f"Invalid helper profile {self.path}:\n  - " + "\n  - ".join(self.errors))


def _read_yaml(path: Path) -> dict:
    if not path.is_file():
        raise ProfileError(f"Helper profile not found: {path}")
    with open(path, encoding="utf-8") as f:
        return yaml.load(f, Loader=_UniqueKeyLoader) or {}


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that rejects a key repeated in one mapping (PyYAML otherwise keeps the last one silently)."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise ProfileError(f"Duplicate key `{key}` {key_node.start_mark}")
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


#===========================================================================================================
# Dialect profile
#-----------------------------------------------------------------------------------------------------------
_QUERY_PLACEHOLDERS = {
    "columns": {"table"},
    "primary_key": {"table"},
    "schema_objects": {"schema"},
    "auto_key_boundary": {"table", "key_columns", "key_columns_desc", "offset"},
}


@dataclass(frozen=True)
class DialectProfile:
    name: str
    identifier_case: str
    queries: dict[str, str]
    type_categories: tuple[tuple[re.Pattern, str], ...]  # (regex, category) in match order
    literals: dict[str, str]
    clean_key_condition: str

    def query(self, name: str, **kwargs) -> str:
        """Catalog/helper query `name` with its placeholders filled, on one line."""
        return self.queries[name].format(**kwargs).strip().replace("\n", " ")

    def case(self, identifier: str) -> str:
        return identifier.upper() if self.identifier_case == "upper" else identifier.lower()

    def category(self, catalog_type: str) -> str:
        """Normalized category of an (upper-case) catalog type; the type itself when no regex matches."""
        return next((cat for regex, cat in self.type_categories if regex.match(catalog_type)), catalog_type)

    def literal(self, category: str, value) -> str | None:
        """SQL literal for a value; quotes inside strings are doubled (standard SQL escaping)."""
        tmpl = self.literals.get(category)
        if isinstance(value, str):
            value = value.replace("'", "''")
        return tmpl.format(value=value) if tmpl else None


def _build_dialect_profile(path: Path, cfg: dict) -> DialectProfile:
    chk = _Checker(path)
    top_keys = {"name", "identifier_case", "queries", "type_categories", "literals", "clean_key_condition"}
    chk.keys("<top>", cfg, top_keys, top_keys)
    if cfg.get("identifier_case") not in ("upper", "lower"):
        chk.errors.append("`identifier_case` must be `upper` or `lower`")
    queries = chk.keys("queries", cfg.get("queries", {}), set(_QUERY_PLACEHOLDERS), set(_QUERY_PLACEHOLDERS))
    for name, tmpl in queries.items():
        if name in _QUERY_PLACEHOLDERS:
            chk.template(f"queries.{name}", tmpl, _QUERY_PLACEHOLDERS[name])
    categories = []  # (regex, category) in file order: first match wins
    type_categories = cfg.get("type_categories") or {}
    if not isinstance(type_categories, dict):
        chk.errors.append("`type_categories` must map CATEGORY: [regex, ...]")
        type_categories = {}
    for cat, regexes in type_categories.items():
        chk.category(f"type_categories.{cat}", cat)
        if isinstance(regexes, str):
            regexes = [regexes]
        if not (isinstance(regexes, list) and regexes):
            chk.errors.append(f"`type_categories.{cat}` must be a non-empty list of regexes")
            continue
        for regex in (chk.regex(f"type_categories.{cat}", r) for r in regexes):
            if regex:
                categories.append((regex, cat))
    literals = chk.keys("literals", cfg.get("literals", {}), set(CATEGORIES))
    for cat, tmpl in literals.items():
        chk.template(f"literals.{cat}", tmpl, {"value"})
    chk.template("clean_key_condition", cfg.get("clean_key_condition"), {"col"})
    chk.raise_if_errors()
    return DialectProfile(
        name=cfg["name"],
        identifier_case=cfg["identifier_case"],
        queries=dict(queries),
        type_categories=tuple(categories),
        literals=dict(literals),
        clean_key_condition=cfg["clean_key_condition"],
    )


@functools.cache
def load_dialect_profile(driver: str) -> DialectProfile:
    """Profile for a connection driver (e.g. 'oracle', 'postgresql')."""
    path = DIALECTS_DIR / f"{driver.lower()}.yaml"
    return _build_dialect_profile(path, _read_yaml(path))


#===========================================================================================================
# Migration profile (source -> target pair)
#-----------------------------------------------------------------------------------------------------------
_WHEN_KEYS = {"src", "tgt", "src_native", "tgt_native", "bisection", "src_tz"}
_RULE_PLACEHOLDERS = {"col", "tz", "src_native", "tgt_native"}


@dataclass(frozen=True)
class ColumnFacts:
    """What a transform rule's `when` can test about a source/target column pair."""

    src: str           # source category
    tgt: str           # target category
    src_native: str    # source catalog type (upper case)
    tgt_native: str    # target catalog type (upper case)
    bisection: bool
    src_tz: bool


@dataclass(frozen=True)
class TransformRule:
    when: dict[str, Any]
    src: str | None = None
    tgt: str | None = None
    warning: str | None = None

    def matches(self, facts: ColumnFacts) -> bool:
        for key, expected in self.when.items():
            actual = getattr(facts, key)
            if key in ("src", "tgt"):
                if actual not in expected:
                    return False
            elif key in ("src_native", "tgt_native"):
                if not expected.match(actual):
                    return False
            elif bool(actual) != expected:
                return False
        return True


@dataclass(frozen=True)
class MigrationProfile:
    name: str
    transform_rules: tuple[TransformRule, ...] = ()

    def auto_rule(self, facts: ColumnFacts) -> TransformRule | None:
        """First automatic transform rule matching the column pair."""
        return next((r for r in self.transform_rules if r.matches(facts)), None)


def _build_migration_profile(path: Path, cfg: dict) -> MigrationProfile:
    chk = _Checker(path)
    chk.keys("<top>", cfg, {"transform_rules"})
    rules = []
    for i, raw in enumerate(cfg.get("transform_rules") or []):
        where = f"transform_rules[{i}]"
        raw = chk.keys(where, raw, {"when", "src", "tgt", "warning"}, {"when"})
        when = {}
        for key, value in chk.keys(f"{where}.when", raw.get("when", {}), _WHEN_KEYS).items():
            if key in ("src", "tgt"):
                when[key] = chk.category(f"{where}.when.{key}", value)
            elif key in ("src_native", "tgt_native"):
                when[key] = chk.regex(f"{where}.when.{key}", value)
            elif isinstance(value, bool):
                when[key] = value
            else:
                chk.errors.append(f"`{where}.when.{key}` must be true or false")
        if not (raw.get("src") or raw.get("tgt")):
            chk.errors.append(f"`{where}` needs `src` and/or `tgt`")
        for side in ("src", "tgt"):
            if raw.get(side) is not None:
                chk.template(f"{where}.{side}", raw[side], _RULE_PLACEHOLDERS)
        if raw.get("warning") is not None:
            chk.template(f"{where}.warning", raw["warning"], {"src_col", "tgt_col"})
        rules.append(TransformRule(when=when, src=raw.get("src"), tgt=raw.get("tgt"), warning=raw.get("warning")))
    chk.raise_if_errors()
    return MigrationProfile(name=path.stem, transform_rules=tuple(rules))


@functools.cache
def load_migration_profile(src_driver: str, tgt_driver: str) -> MigrationProfile:
    """Rules for a source -> target driver pair, e.g. ('oracle', 'postgresql')."""
    path = MIGRATIONS_DIR / f"{src_driver.lower()}-to-{tgt_driver.lower()}.yaml"
    return _build_migration_profile(path, _read_yaml(path))
