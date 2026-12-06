"""Composable query objects with bound parameters.

``Q`` implements AND/OR/NOT trees; ``QueryBuilder`` is a small, safe SELECT
builder kept for backward compatibility and ad-hoc reporting.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Self

from loguru import logger
from rich.console import Console
from rich.table import Table

from sqlsymphony_orm.constants import AND, LOOKUP_OPERATORS, OR
from sqlsymphony_orm.database.dialects import Dialect, SQLiteDialect
from sqlsymphony_orm.exceptions import QueryError

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlsymphony_orm.models.orm_models import Model

type SQLParams = tuple[Any, ...]
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?")
_ORDER_IDENTIFIER = re.compile(r"[+-]?[A-Za-z_][A-Za-z0-9_]*")


@dataclass(frozen=True, slots=True)
class BuildResult:
    """Compiled SQL and its bound parameters."""

    sql: str
    params: SQLParams

    def render(self, dialect: Dialect | None = None) -> str:
        """Inline parameters as literals for logs and legacy ``str()`` calls."""
        active = dialect or SQLiteDialect()
        parts = self.sql.split(active.placeholder)
        if len(parts) - 1 != len(self.params):
            return self.sql
        rendered = [parts[0]]
        for value, tail in zip(self.params, parts[1:], strict=False):
            rendered.append(active.literal(value))
            rendered.append(tail)
        return "".join(rendered)


class Q:
    """A boolean expression tree over model fields."""

    def __init__(
        self,
        *children: Q | tuple[str, Any],
        exp_type: str | None = None,
        _negated: bool = False,
        **kwargs: Any,
    ) -> None:
        connector = (exp_type or AND).upper()
        if children and isinstance(children[0], str):
            first = children[0].upper()
            if first in {AND, OR}:
                connector = first
                children = children[1:]
        if connector not in {AND, OR}:
            raise QueryError(f"Unknown boolean connector: {connector}")
        normalized: list[Q | tuple[str, Any]] = list(children) + list(kwargs.items())
        for child in normalized:
            if not isinstance(child, Q) and not (
                isinstance(child, tuple) and len(child) == 2 and isinstance(child[0], str)
            ):
                raise QueryError(f"Invalid Q child: {child!r}")
        self.connector = connector
        self.children = tuple(normalized)
        self.negated = _negated

    def __bool__(self) -> bool:
        return bool(self.children)

    def _clone(self, *, connector: str, children: tuple[Any, ...], negated: bool) -> Q:
        clone = object.__new__(Q)
        clone.connector = connector
        clone.children = children
        clone.negated = negated
        return clone

    def __and__(self, other: object) -> Q:
        if not isinstance(other, Q):
            return NotImplemented
        return self._clone(connector=AND, children=(self, other), negated=False)

    def __or__(self, other: object) -> Q:
        if not isinstance(other, Q):
            return NotImplemented
        return self._clone(connector=OR, children=(self, other), negated=False)

    def __invert__(self) -> Q:
        return self._clone(
            connector=self.connector, children=self.children, negated=not self.negated
        )

    def __str__(self) -> str:
        sql, params = compile_q(self, SQLiteDialect())
        return BuildResult(sql, params).render()

    def __repr__(self) -> str:
        return f"Q({self.connector}, children={self.children!r}, negated={self.negated})"


def _like_pattern(value: Any) -> str:
    escaped = str(value).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return escaped


def _field_column(model: type[Model] | None, field_name: str) -> tuple[str, Any]:
    """Return ``(python attribute name, Field | None)`` for a lookup field."""
    if model is None:
        return field_name, None
    if field_name == "pk":
        pk_field = model.get_pk_field()
        return pk_field.name, pk_field
    field = model._original_fields.get(field_name)
    if field is None:
        for candidate in model._original_fields.values():
            if candidate.db_column == field_name:
                return candidate.name, candidate
        raise QueryError(f'Unknown field "{field_name}" on model {model.__name__}')
    return field.name, field


def compile_lookup(
    model: type[Model] | None,
    key: str,
    value: Any,
    dialect: Dialect,
) -> tuple[str, list[Any]]:
    """Compile one ``field__operator=value`` expression."""
    parts = key.split("__")
    operator = "exact"
    if len(parts) > 1 and parts[-1] in LOOKUP_OPERATORS:
        operator = parts.pop()
    if len(parts) != 1:
        raise QueryError(
            f'Related lookup "{key}" is not supported; filter by the foreign key value instead'
        )
    field_name, field = _field_column(model, parts[0])
    column = field.db_column if field is not None else field_name
    quoted = dialect.quote(column or field_name)

    def db_value(item: Any) -> Any:
        if field is None or item is None:
            return item
        try:
            return field.to_db_value(item)
        except (TypeError, ValueError):
            return item

    if operator == "isnull":
        if not isinstance(value, bool):
            raise QueryError("__isnull expects a boolean value")
        return (f"{quoted} IS NULL" if value else f"{quoted} IS NOT NULL"), []

    if operator == "in":
        if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
            raise QueryError("__in expects a non-string sequence")
        if not value:
            return "1 = 0", []
        placeholders = ", ".join(dialect.placeholder for _ in value)
        return f"{quoted} IN ({placeholders})", [db_value(item) for item in value]

    if operator == "range":
        if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != 2:
            raise QueryError("__range expects a sequence of two values")
        return (
            f"{quoted} BETWEEN {dialect.placeholder} AND {dialect.placeholder}",
            [db_value(value[0]), db_value(value[1])],
        )

    if value is None:
        if operator in {"exact", "ne"}:
            return (f"{quoted} IS NULL" if operator == "exact" else f"{quoted} IS NOT NULL"), []
        raise QueryError(f"Operator __{operator} does not accept None")

    operators = {
        "exact": "=",
        "ne": "<>",
        "gt": ">",
        "gte": ">=",
        "lt": "<",
        "lte": "<=",
    }
    if operator in operators:
        return f"{quoted} {operators[operator]} {dialect.placeholder}", [db_value(value)]

    if operator in {
        "iexact",
        "contains",
        "icontains",
        "startswith",
        "istartswith",
        "endswith",
        "iendswith",
    }:
        pattern = _like_pattern(value)
        if operator in {"contains", "icontains"}:
            pattern = f"%{pattern}%"
        elif operator in {"startswith", "istartswith"}:
            pattern = f"{pattern}%"
        elif operator in {"endswith", "iendswith"}:
            pattern = f"%{pattern}"
        if operator == "iexact":
            return (
                f"LOWER({quoted}) = LOWER({dialect.placeholder})",
                [db_value(value)],
            )
        if operator.startswith("i"):
            return (
                f"LOWER({quoted}) LIKE LOWER({dialect.placeholder}) ESCAPE '\\'",
                [pattern],
            )
        return f"{quoted} LIKE {dialect.placeholder} ESCAPE '\\'", [pattern]

    raise QueryError(f"Unsupported lookup operator: __{operator}")


def compile_q(
    q: Q,
    dialect: Dialect,
    model: type[Model] | None = None,
) -> tuple[str, SQLParams]:
    """Compile a Q tree into SQL with bound parameters."""
    if not q:
        return "", ()
    fragments: list[str] = []
    params: list[Any] = []
    for child in q.children:
        if isinstance(child, Q):
            child_sql, child_params = compile_q(child, dialect, model)
        else:
            child_sql, lookup_params = compile_lookup(model, child[0], child[1], dialect)
            child_params = tuple(lookup_params)
        if child_sql:
            fragments.append(child_sql)
            params.extend(child_params)
    if not fragments:
        return "", ()
    joined = f" {q.connector} ".join(fragments)
    if len(fragments) > 1 or q.negated:
        joined = f"({joined})"
    if q.negated:
        joined = f"NOT {joined}"
    return joined, tuple(params)


class QueryBuilder:
    """Step-by-step SELECT builder (``SELECT ... FROM ... WHERE ...``)."""

    def __init__(self) -> None:
        self._select: list[str] = []
        self._from: list[str] = []
        self._where: Q | None = None
        self._order: list[str] = []
        self._limit: int | None = None
        self._offset: int | None = None
        self._distinct = False

    def SELECT(self, *columns: str) -> Self:
        self._select.extend(columns)
        return self

    def FROM(self, *tables: str) -> Self:
        self._from.extend(tables)
        return self

    def WHERE(self, *expressions: Q, exp_type: str = AND, **kwargs: Any) -> Self:
        new_q = Q(*expressions, exp_type=exp_type, **kwargs) if expressions or kwargs else None
        if new_q is not None and new_q:
            self._where = new_q if self._where is None else self._where & new_q
        return self

    def ORDER_BY(self, *fields: str) -> Self:
        self._order.extend(fields)
        return self

    def LIMIT(self, value: int) -> Self:
        self._limit = value
        return self

    def OFFSET(self, value: int) -> Self:
        self._offset = value
        return self

    def DISTINCT(self) -> Self:
        self._distinct = True
        return self

    def _render_column(self, dialect: Dialect, column: str) -> str:
        if column == "*":
            return column
        if column.endswith(".*") and _IDENTIFIER.fullmatch(column[:-2]):
            return f"{dialect.quote_qualified(column[:-2])}.*"
        if not _IDENTIFIER.fullmatch(column):
            return column
        return dialect.quote_qualified(column)

    def _render_table(self, dialect: Dialect, table: str) -> str:
        if _IDENTIFIER.fullmatch(table):
            return dialect.quote_qualified(table)
        return table

    def _render_order(self, dialect: Dialect, item: str) -> str:
        match = _ORDER_IDENTIFIER.fullmatch(item)
        if not match:
            return item
        descending = item.startswith("-")
        field = item.lstrip("+-")
        quoted = dialect.quote_qualified(field)
        return f"{quoted} {'DESC' if descending else 'ASC'}"

    def build(
        self,
        dialect: Dialect | None = None,
        model: type[Model] | None = None,
    ) -> BuildResult:
        active = dialect or SQLiteDialect()
        columns = ", ".join(self._render_column(active, column) for column in self._select) or "*"
        distinct = "DISTINCT " if self._distinct else ""
        sql = f"SELECT {distinct}{columns}"
        if self._from:
            tables = ", ".join(self._render_table(active, table) for table in self._from)
            sql += f" FROM {tables}"
        params: list[Any] = []
        if self._where is not None:
            where_sql, where_params = compile_q(self._where, active, model)
            if where_sql:
                sql += f" WHERE {where_sql}"
                params.extend(where_params)
        if self._order:
            sql += " ORDER BY " + ", ".join(
                self._render_order(active, item) for item in self._order
            )
        sql += active.limit_offset_sql(self._limit, self._offset)
        return BuildResult(sql, tuple(params))

    def __str__(self) -> str:
        return self.build().render()

    def view_table_info(self) -> None:
        table = Table(title="QueryBuilder")
        table.add_column("Clause", style="blue")
        table.add_column("Value", style="green")
        table.add_row("SELECT", ", ".join(self._select) or "*")
        table.add_row("FROM", ", ".join(self._from) or "-")
        table.add_row("WHERE", str(self._where) if self._where else "-")
        table.add_row("ORDER BY", ", ".join(self._order) or "-")
        table.add_row("LIMIT", str(self._limit) if self._limit is not None else "-")
        table.add_row("OFFSET", str(self._offset) if self._offset is not None else "-")
        Console().print(table)


def raw_sql_query(
    connector: Any = None,
    values: tuple[Any, ...] = (),
) -> Callable[[Callable[..., str]], Callable[..., str]]:
    """Decorator executing the returned SQL through ``connector`` when provided."""

    def decorator(func: Callable[..., str]) -> Callable[..., str]:
        def wrapper(*args: Any, **kwargs: Any) -> str:
            query = func(*args, **kwargs)
            if connector is None:
                print(query)
            else:
                logger.info(f"Execute raw SQL query: {query} ({values})")
                if hasattr(connector, "execute"):
                    connector.execute(query, values)
                else:
                    connector.fetch(query, values)
            return query

        return wrapper

    return decorator


class QueryExecutor:
    """Execute a :class:`QueryBuilder` against an engine or connection."""

    def __init__(self, engine: Any, database_file: str | None = None) -> None:
        self.engine = engine
        self.database_file = database_file
        if database_file is not None and hasattr(engine, "connect"):
            engine.connect(database_file)

    def execute(self, query: QueryBuilder) -> list[Any]:
        if not hasattr(self.engine, "dialect"):
            sql = str(query)
            return list(self.engine.fetch(sql))
        result = query.build(self.engine.dialect)
        cursor = self.engine.execute(result.sql, result.params)
        if hasattr(self.engine, "fetchall"):
            return list(self.engine.fetchall(cursor))
        return list(cursor.fetchall())


__all__ = [
    "BuildResult",
    "Q",
    "QueryBuilder",
    "QueryExecutor",
    "compile_lookup",
    "compile_q",
    "raw_sql_query",
]
