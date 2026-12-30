"""Turn a table config into diffdb TableSegment inputs.

catalog.py     read columns & primary key from the catalog (dialect profile queries)
mapping.py     match source/target columns, keys and bisection columns (SchemaCompare)
transforms.py  per-column transform rules (table config, else migration profile rules)
datatypes.py   diffdb `columns` (rule per column; a scale for unscaled numbers) and the datatype log
where.py       where clauses (#AUTO_KEY-N, #CLEAN_KEY, column-name translation)
"""


# InvalidError Wrapper
class InvalidError(Exception):
    """A table can't be compared as configured (schema, keys, types, ...)."""
