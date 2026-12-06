"""``CREATE TABLE`` and index generation for all supported dialects."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlsymphony_orm.datatypes.fields import ForeignKey, ManyToManyField
from sqlsymphony_orm.datatypes.indexes import CheckConstraint, Index, UniqueConstraint
from sqlsymphony_orm.exceptions import ConfigurationError, QueryError

if TYPE_CHECKING:
    from collections.abc import Iterable

    from sqlsymphony_orm.database.dialects import Dialect
    from sqlsymphony_orm.database.engine import Engine
    from sqlsymphony_orm.models.orm_models import Model


class SchemaBuilder:
    """Build and execute DDL for a model class."""

    def __init__(self, model: type[Model], dialect: Dialect) -> None:
        self.model = model
        self.dialect = dialect
        self.meta = model._meta

    # --- helpers ---------------------------------------------------------
    def _column_name(self, field_name: str) -> str:
        try:
            return self.model._original_fields[field_name].db_column or field_name
        except KeyError as exc:
            raise QueryError(
                f'Index/constraint references unknown field "{field_name}" '
                f"on model {self.model.__name__}"
            ) from exc

    def _index_columns(self, index: Index) -> list[str]:
        return [self._column_name(field_name) for field_name in index.field_names]

    # --- DDL -------------------------------------------------------------
    def create_table_sql(self) -> str:
        """Return the ``CREATE TABLE`` statement."""
        if not self.model._original_fields:
            raise ConfigurationError(f"Model {self.model.__name__} has no fields")
        if (
            self.dialect.name == "sqlite"
            and self.meta.table_options.without_rowid
            and any(
                field.primary_key and field.auto_increment
                for field in self.model._original_fields.values()
            )
        ):
            raise ConfigurationError(
                "SQLite WITHOUT ROWID tables cannot use an AUTOINCREMENT primary key"
            )

        definitions: list[str] = [
            self.dialect.column_sql(field) for field in self.model._original_fields.values()
        ]

        for field in self.model._original_fields.values():
            if isinstance(field, ForeignKey):
                definitions.append(self._foreign_key_sql(field))

        for constraint in self.meta.unique_constraints:
            columns = ", ".join(
                self.dialect.quote(self._column_name(name)) for name in constraint.field_names
            )
            definitions.append(
                f"CONSTRAINT {self.dialect.quote(constraint.resolve_name(self.model.table_name))} "
                f"UNIQUE ({columns})"
            )

        for check in self.meta.check_constraints:
            prefix = f"CONSTRAINT {self.dialect.quote(check.name)} " if check.name else ""
            definitions.append(f"{prefix}CHECK ({check.expression})")

        if self.dialect.supports_inline_indexes:
            for index in self.meta.indexes:
                definitions.append(
                    self.dialect.inline_index_clause(
                        self.model.table_name, index, self._index_columns(index)
                    )
                )

        body = ", ".join(definitions)
        options = self.dialect.table_options_sql(self.meta.table_options)
        suffix = f" {options}" if options else ""
        return (
            f"CREATE TABLE IF NOT EXISTS {self.dialect.quote(self.model.table_name)} "
            f"({body}){suffix}"
        )

    def _foreign_key_sql(self, field: ForeignKey) -> str:
        target = field.get_target_model()
        target_column = target.get_pk_field().db_column or target.get_pk_field().name
        constraint_name = f"fk_{self.model.table_name}_{field.db_column}"
        return (
            f"CONSTRAINT {self.dialect.quote(constraint_name)} "
            f"FOREIGN KEY ({self.dialect.quote(field.db_column or field.name)}) "
            f"REFERENCES {self.dialect.quote(target.table_name)} "
            f"({self.dialect.quote(target_column)}) ON DELETE {field.on_delete}"
        )

    def index_statements(self) -> list[str]:
        """Return standalone ``CREATE INDEX`` statements (not needed on MySQL)."""
        if self.dialect.supports_inline_indexes:
            return []
        return [
            self.dialect.create_index_sql(self.model.table_name, index, self._index_columns(index))
            for index in self.meta.indexes
        ]

    def statements(self) -> list[str]:
        """All statements required to create the table and its indexes."""
        statements = [self.create_table_sql(), *self.index_statements()]
        for field in self.model._original_fields.values():
            if isinstance(field, ManyToManyField):
                statements.extend(self._m2m_statements(field))
        return statements

    def _m2m_statements(self, field: ManyToManyField) -> list[str]:
        """Create the join table for a many-to-many relationship."""
        target = field.get_target_model()
        left = self.model.table_name
        right = target.table_name
        join = field.join_table_name
        left_col = f"{left}_id"
        right_col = f"{right}_id"
        left_fk = f"fk_{join}_{left_col}"
        right_fk = f"fk_{join}_{right_col}"
        definitions = [
            f"{self.dialect.quote(left_col)} INTEGER NOT NULL",
            f"{self.dialect.quote(right_col)} INTEGER NOT NULL",
            (
                f"CONSTRAINT {self.dialect.quote(left_fk)} "
                f"FOREIGN KEY ({self.dialect.quote(left_col)}) "
                f"REFERENCES {self.dialect.quote(left)} ({self.dialect.quote('id')}) "
                f"ON DELETE CASCADE"
            ),
            (
                f"CONSTRAINT {self.dialect.quote(right_fk)} "
                f"FOREIGN KEY ({self.dialect.quote(right_col)}) "
                f"REFERENCES {self.dialect.quote(right)} ({self.dialect.quote('id')}) "
                f"ON DELETE CASCADE"
            ),
            (
                f"CONSTRAINT {self.dialect.quote(f'u_{join}_{left_col}_{right_col}')} "
                f"UNIQUE ({self.dialect.quote(left_col)}, {self.dialect.quote(right_col)})"
            ),
        ]
        body = ", ".join(definitions)
        return [f"CREATE TABLE IF NOT EXISTS {self.dialect.quote(join)} ({body})"]

    def drop_table_sql(self) -> str:
        return f"DROP TABLE IF EXISTS {self.dialect.quote(self.model.table_name)}"

    def create(self, engine: Engine) -> None:
        for statement in self.statements():
            engine.execute(statement)

    def drop(self, engine: Engine) -> None:
        engine.execute(self.drop_table_sql())


def collect_field_indexes(model: type[Model]) -> tuple[Index, ...]:
    """Build indexes declared through ``index=True`` plus ``Meta.indexes``."""
    indexes: list[Index] = []
    seen: set[tuple[tuple[str, ...], bool]] = set()
    for name, field in model._original_fields.items():
        if field.index and not field.unique and not field.primary_key:
            index = Index(fields=(name,))
            key = (index.field_names, index.unique)
            if key not in seen:
                seen.add(key)
                indexes.append(index)
    for index in model._meta.indexes:
        key = (index.field_names, index.unique)
        if key not in seen:
            seen.add(key)
            indexes.append(index)
    return tuple(indexes)


def collect_constraints(
    model: type[Model],
    constraints: Iterable[Any] | None,
) -> tuple[tuple[UniqueConstraint, ...], tuple[CheckConstraint, ...]]:
    """Split declared constraints into unique and check groups."""
    unique: list[UniqueConstraint] = []
    checks: list[CheckConstraint] = []
    for constraint in constraints or ():
        if isinstance(constraint, UniqueConstraint):
            unique.append(constraint)
        elif isinstance(constraint, CheckConstraint):
            checks.append(constraint)
        elif isinstance(constraint, Index):
            continue
        else:
            raise ConfigurationError(
                f"Unsupported constraint type {type(constraint).__name__} on {model.__name__}"
            )
    return tuple(unique), tuple(checks)


__all__ = [
    "SchemaBuilder",
    "collect_constraints",
    "collect_field_indexes",
]
