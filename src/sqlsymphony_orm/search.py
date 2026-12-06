"""Full-text search (SQLite FTS5) helper.

``FTS5Index`` creates a virtual FTS5 table and maps results back to ORM models
by their primary key.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlsymphony_orm.database.engine import Engine
from sqlsymphony_orm.exceptions import ConfigurationError

if TYPE_CHECKING:
    from sqlsymphony_orm.models.orm_models import Model


class FTS5Index:
    """Manage an FTS5 virtual table over an ORM model."""

    def __init__(
        self,
        model: type[Model],
        engine: Engine | None = None,
        *,
        columns: list[str] | None = None,
        tokenizer: str = "unicode61",
    ) -> None:
        self.model = model
        self.engine = engine or model.get_engine()
        self.columns = columns or [
            name for name, field in model._original_fields.items() if not field.primary_key
        ]
        self.tokenizer = tokenizer
        self.table_name = f"{model.table_name}_fts"

    def create(self) -> None:
        if self.engine.parsed.scheme != "sqlite":
            raise ConfigurationError("FTS5 is only supported on SQLite")
        quoted = self.engine.dialect.quote
        col_defs = ", ".join(quoted(column) for column in self.columns)
        statement = (
            f"CREATE VIRTUAL TABLE IF NOT EXISTS {quoted(self.table_name)} "
            f"USING fts5({col_defs}, tokenize = {self.tokenizer!r})"
        )
        self.engine.execute(statement)

    def drop(self) -> None:
        self.engine.execute(f"DROP TABLE IF EXISTS {self.engine.dialect.quote(self.table_name)}")

    def insert(self, instance: Model) -> None:
        """Index one model instance."""
        pk = instance.pk
        if pk is None:
            raise ValueError("Cannot index an unsaved instance")
        quoted = self.engine.dialect.quote
        columns = [*self.columns, "rowid"]
        placeholders = ", ".join(self.engine.dialect.placeholder for _ in columns)
        values = [instance.__dict__.get(column) for column in self.columns] + [pk]
        self.engine.execute(
            f"INSERT OR REPLACE INTO {quoted(self.table_name)} "
            f"({', '.join(quoted(c) for c in columns)}) VALUES ({placeholders})",
            tuple(values),
        )

    def delete(self, instance: Model) -> None:
        quoted = self.engine.dialect.quote
        self.engine.execute(
            f"DELETE FROM {quoted(self.table_name)} WHERE rowid = {self.engine.dialect.placeholder}",
            (instance.pk,),
        )

    def search(self, query: str, *, limit: int = 20, offset: int = 0) -> list[Any]:
        """Return model instances matching ``query`` using FTS5 ranking."""
        quoted = self.engine.dialect.quote
        sql = (
            f"SELECT rowid FROM {quoted(self.table_name)} "
            f"WHERE {quoted(self.table_name)} MATCH {self.engine.dialect.placeholder} "
            f"ORDER BY rank LIMIT {int(limit)} OFFSET {int(offset)}"
        )
        cursor = self.engine.execute(sql, (query,))
        ids = [row[0] for row in cursor.fetchall()]
        if not ids:
            return []
        pk_field = self.model.get_pk_field()
        return self.model.objects.using(self.engine).filter(**{pk_field.name + "__in": ids}).all()

    def search_ids(self, query: str, *, limit: int = 20) -> list[Any]:
        quoted = self.engine.dialect.quote
        sql = (
            f"SELECT rowid FROM {quoted(self.table_name)} "
            f"WHERE {quoted(self.table_name)} MATCH {self.engine.dialect.placeholder} "
            f"ORDER BY rank LIMIT {int(limit)}"
        )
        cursor = self.engine.execute(sql, (query,))
        return [row[0] for row in cursor.fetchall()]


__all__ = ["FTS5Index"]
