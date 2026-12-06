"""Compatibility managers built on top of the engine and model manager."""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import TYPE_CHECKING, Any, cast

from loguru import logger

from sqlsymphony_orm.database.connection import Connector
from sqlsymphony_orm.database.engine import Engine, get_engine
from sqlsymphony_orm.models.orm_models import Manager, Model
from sqlsymphony_orm.queries import QueryBuilder

if TYPE_CHECKING:
    pass


class DatabaseSession(AbstractContextManager[Connector]):
    """Context manager around a connector (legacy API)."""

    def __init__(self, connector: Connector, commit: bool = False) -> None:
        self.connector = connector
        self.commit_on_exit = commit
        self._connection: Any = None

    def __enter__(self) -> Connector:
        self._connection = self.connector.connect()
        return self.connector

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._connection is not None:
            if exc_type is None and self.commit_on_exit:
                self._connection.commit()
            elif exc_type is not None:
                self._connection.rollback()
            self._connection.close()


class SQLiteDatabaseSession(DatabaseSession):
    """Legacy SQLite database session."""


class SQLiteModelManager(Manager):
    """Legacy manager accepting a SQLite database name instead of an engine."""

    def __init__(
        self,
        model_class: type[Model],
        database_name: str | None = None,
        engine: Engine | None = None,
    ) -> None:
        if engine is None:
            database = database_name or "database.db"
            engine = get_engine(database)
        super().__init__(model_class, engine)


ModelManager = Manager


class MultiModelManager:
    """Registry of model managers for one database (legacy API)."""

    def __init__(self, database_name: str = "database.db", engine: Engine | None = None) -> None:
        self.database_name = database_name
        self.engine = engine or get_engine(database_name)
        self.models: dict[str, dict[str, Any]] = {}

    def add_model(self, model: type[Model] | Model) -> None:
        model_class = model if isinstance(model, type) else type(model)
        logger.info(f"[MultiModelManager] New model added: {model_class._model_name}")
        self.models[model_class._model_name] = {
            "model": model_class,
            "manager": SQLiteModelManager(model_class, engine=self.engine),
        }

    def remove_model_by_name(self, model_name: str) -> None:
        try:
            del self.models[model_name]
        except KeyError:
            logger.error(f'Not found model "{model_name}"')

    def model_manager(self, model_name: str) -> Manager | None:
        entry = self.models.get(model_name)
        if entry is None:
            logger.error(f'Not found model "{model_name}"')
            return None
        return cast("Manager", entry["manager"])

    def model(self, model_name: str) -> type[Model] | None:
        entry = self.models.get(model_name)
        if entry is None:
            logger.error(f'Not found model "{model_name}"')
            return None
        return cast("type[Model]", entry["model"])


class SQLiteMultiModelManager(MultiModelManager):
    """Legacy SQLite registry."""


class MultiManager:
    """Raw SQL multi-manager (legacy API)."""

    def __init__(self, database_name: str = "database.db", engine: Engine | None = None) -> None:
        self.database_name = database_name
        self.engine = engine or get_engine(database_name)

    def execute(
        self, raw_sql_query: str, values: tuple[Any, ...] = (), get_cursor: bool = False
    ) -> Any:
        cursor = self.engine.execute(raw_sql_query, values)
        if get_cursor:
            return [cursor, cursor.fetchall()]
        return cursor.fetchall()

    def reconnect(self, database_file: str | None = None) -> None:
        if database_file is not None:
            self.engine.close()
            self.database_name = database_file
            self.engine = get_engine(database_file)
        else:
            self.engine.connect()

    def drop_table(self, table_name: str) -> None:
        logger.warning(f"Drop table: {table_name}")
        self.engine.execute(f"DROP TABLE IF EXISTS {self.engine.dialect.quote(table_name)}")

    def close_connection(self) -> None:
        self.engine.close()

    def insert(
        self,
        table_name: str,
        formatted_fields: dict[str, str],
        pk: Any,
        model_class: Any,
        ignore: bool = False,
    ) -> None:
        columns: list[str] = []
        values: list[Any] = []
        for name, definition in formatted_fields.items():
            columns.append(name)
            values.append(
                pk if "PRIMARY KEY" in definition.upper() else getattr(model_class, name, None)
            )
        sql = self.engine.dialect.insert_sql(table_name, columns, ignore=ignore)
        self.engine.execute(sql, tuple(values))

    def update(self, table_name: str, key: str, orig_field: Any, new_value: Any) -> None:
        sql = (
            f"UPDATE {self.engine.dialect.quote(table_name)} "
            f"SET {self.engine.dialect.quote(key)} = {self.engine.dialect.placeholder} "
            f"WHERE {self.engine.dialect.quote(key)} = {self.engine.dialect.placeholder}"
        )
        self.engine.execute(sql, (new_value, orig_field))

    def filter(self, query: QueryBuilder | str) -> list[Any]:
        if isinstance(query, QueryBuilder):
            result = query.build(self.engine.dialect)
            return list(self.engine.fetchall(result.sql, result.params))
        return list(self.engine.fetchall(query))

    def commit(self) -> None:
        self.engine.commit()

    def create_table(self, table_name: str, fields: dict[str, str]) -> None:
        columns = ", ".join(
            f"{self.engine.dialect.quote(name)} {value}" for name, value in fields.items()
        )
        self.engine.execute(
            f"CREATE TABLE IF NOT EXISTS {self.engine.dialect.quote(table_name)} ({columns})"
        )

    def delete(self, table_name: str, field_name: str, field_value: Any) -> None:
        sql = (
            f"DELETE FROM {self.engine.dialect.quote(table_name)} "
            f"WHERE {self.engine.dialect.quote(field_name)} = {self.engine.dialect.placeholder}"
        )
        self.engine.execute(sql, (field_value,))


class SQLiteMultiManager(MultiManager):
    """Legacy SQLite raw manager."""


__all__ = [
    "DatabaseSession",
    "ModelManager",
    "MultiManager",
    "MultiModelManager",
    "SQLiteDatabaseSession",
    "SQLiteModelManager",
    "SQLiteMultiManager",
    "SQLiteMultiModelManager",
]
