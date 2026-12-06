"""Library-wide constants."""

from __future__ import annotations

from typing import Final

#: Names that cannot be used for model fields because they collide with the ORM API.
RESTRICTED_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "__new__",
        "__init__",
        "__str__",
        "__repr__",
        "__tablename__",
        "__database__",
        "_engine",
        "_fields",
        "_meta",
        "_model_name",
        "_original_fields",
        "_persisted",
        "_pk_field",
        "_primary_key",
        "_relation_cache",
        "add_hook",
        "audit_manager",
        "commit",
        "database_name",
        "delete",
        "fields",
        "hooks",
        "get_formatted_sql_fields",
        "objects",
        "pk",
        "refresh",
        "rollback_last_action",
        "save",
        "table_name",
        "to_dict",
        "unique_id",
        "update",
        "view_table_info",
    }
)

#: Historical misspelled alias kept for imports from older releases.
RESTRICTIED_FIELDS: Final[frozenset[str]] = RESTRICTED_FIELDS

AND: Final[str] = "AND"
OR: Final[str] = "OR"
NOT: Final[str] = "NOT"

LOOKUP_OPERATORS: Final[frozenset[str]] = frozenset(
    {
        "exact",
        "iexact",
        "ne",
        "gt",
        "gte",
        "lt",
        "lte",
        "in",
        "range",
        "contains",
        "icontains",
        "startswith",
        "istartswith",
        "endswith",
        "iendswith",
        "isnull",
    }
)

ON_DELETE_ACTIONS: Final[frozenset[str]] = frozenset(
    {"CASCADE", "SET NULL", "RESTRICT", "NO ACTION", "SET DEFAULT"}
)

BACKEND_SCHEMES: Final[frozenset[str]] = frozenset(
    {"sqlite", "postgres", "postgresql", "mysql", "mariadb"}
)

DEFAULT_MAX_LENGTH: Final[int] = 255
DEFAULT_SLUG_MAX_LENGTH: Final[int] = 512

__all__ = [
    "AND",
    "BACKEND_SCHEMES",
    "DEFAULT_MAX_LENGTH",
    "DEFAULT_SLUG_MAX_LENGTH",
    "LOOKUP_OPERATORS",
    "NOT",
    "ON_DELETE_ACTIONS",
    "OR",
    "RESTRICTED_FIELDS",
    "RESTRICTIED_FIELDS",
]
