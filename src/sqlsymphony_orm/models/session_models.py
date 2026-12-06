"""Session-oriented compatibility layer.

``SessionModel`` classes are ordinary models; ``SQLiteSession`` tracks instances
and executes CRUD through a shared engine.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self, cast

from loguru import logger

from sqlsymphony_orm.database.engine import Engine, get_engine
from sqlsymphony_orm.database.manager import SQLiteMultiManager
from sqlsymphony_orm.models.orm_models import Model, ModelMeta, ModelRegistry
from sqlsymphony_orm.queries import QueryBuilder
from sqlsymphony_orm.utils.auditing import (
    AuditManager,
    BasicChangeObserver,
    InMemoryAuditStorage,
)

if TYPE_CHECKING:
    from collections.abc import Iterator


class MetaSessionModel(ModelMeta):
    """Metaclass kept for backward compatibility."""


class SessionModel(Model, metaclass=MetaSessionModel):
    """Base model for the session API."""

    __abstract__ = True


class Session(ABC):
    """Abstract session contract."""

    @abstractmethod
    def reconnect(self, database_file: str | None = None) -> None:
        raise NotImplementedError

    @abstractmethod
    def get_all(self) -> list[SessionModel]:
        raise NotImplementedError

    @abstractmethod
    def get_all_by_model(self, needed_model: type[SessionModel]) -> list[SessionModel]:
        raise NotImplementedError

    @abstractmethod
    def drop_table(self, table_name: str) -> None:
        raise NotImplementedError

    @abstractmethod
    def filter(self, query: QueryBuilder | str, first: bool = False) -> Any:
        raise NotImplementedError

    @abstractmethod
    def update(self, model: SessionModel, **kwargs: Any) -> None:
        raise NotImplementedError

    @abstractmethod
    def add(self, model: SessionModel, ignore: bool = False) -> None:
        raise NotImplementedError

    @abstractmethod
    def delete(self, model: SessionModel) -> None:
        raise NotImplementedError

    @abstractmethod
    def commit(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def close(self) -> None:
        raise NotImplementedError


class SQLiteSession(Session):
    """Session bound to a SQLite file (or any URL supported by :class:`Engine`)."""

    def __init__(self, database_file: str | Path) -> None:
        raw_database = str(database_file)
        self.database_file: Path | str = (
            Path(raw_database) if "://" not in raw_database else raw_database
        )
        self.engine: Engine = get_engine(raw_database)
        self.models: dict[str, dict[str, SessionModel]] = {}
        self.manager = SQLiteMultiManager(raw_database, engine=self.engine)
        self._model_classes: dict[str, type[SessionModel]] = {}
        self.audit_manager = AuditManager(InMemoryAuditStorage())
        self.audit_manager.attach(BasicChangeObserver())

    # --- helpers ---------------------------------------------------------
    def _register_model_class(self, model: type[SessionModel]) -> None:
        self._model_classes[model.table_name] = model

    def _resolve_model(self, table_name: str | None) -> type[SessionModel] | None:
        if table_name is None:
            return None
        if table_name in self._model_classes:
            return self._model_classes[table_name]
        for model in ModelRegistry.all():
            if issubclass(model, SessionModel) and model.table_name == table_name:
                self._register_model_class(model)
                return model
        return None

    # --- session API -----------------------------------------------------
    def reconnect(self, database_file: str | Path | None = None) -> None:
        if database_file is not None:
            raw_database = str(database_file)
            self.engine.close()
            self.database_file = Path(raw_database) if "://" not in raw_database else raw_database
            self.engine = get_engine(raw_database)
            self.manager = SQLiteMultiManager(raw_database, engine=self.engine)
            self.models.clear()
            self._model_classes.clear()
        else:
            self.engine.close()
        logger.info(f"Session {self.database_file}: reconnect")

    def execute(
        self,
        raw_sql_query: str,
        values: tuple[Any, ...] = (),
        get_cursor: bool = False,
    ) -> Any:
        cursor = self.engine.execute(raw_sql_query, values)
        if get_cursor:
            return [cursor, cursor.fetchall()]
        return cursor.fetchall()

    def get_all(self) -> list[SessionModel]:
        return [entry["model"] for entry in self.models.values()]

    def get_all_by_model(self, needed_model: type[SessionModel]) -> list[SessionModel]:
        self._register_model_class(needed_model)
        if not self.engine.table_exists(needed_model.table_name):
            return []
        return cast(list[SessionModel], needed_model.objects.using(self.engine).all())

    def drop_table(self, table_name: str) -> None:
        logger.info(f"Session {self.database_file}: drop table {table_name}")
        self.manager.drop_table(table_name)
        self._model_classes.pop(table_name, None)
        for unique_id, entry in list(self.models.items()):
            if entry["model"].table_name == table_name:
                del self.models[unique_id]

    def filter(self, query: QueryBuilder | str, first: bool = False) -> Any:
        if isinstance(query, QueryBuilder):
            table_name = query._from[0] if query._from else None
            model_class = self._resolve_model(table_name)
            if model_class is not None:
                result = query.build(self.engine.dialect, model_class)
                rows = self.engine.fetchall(result.sql, result.params)
                instances = [model_class._from_row(row, self.engine) for row in rows]
                return instances[0] if first and instances else (None if first else instances)
            result = query.build(self.engine.dialect)
            rows = self.engine.fetchall(result.sql, result.params)
        else:
            rows = self.engine.fetchall(query)
        if first:
            return rows[0] if rows else None
        return rows

    def update(self, model: SessionModel, **kwargs: Any) -> None:
        if model.unique_id not in self.models:
            self.add(model)
        model.update(engine=self.engine, **kwargs)
        self.models[model.unique_id]["model"] = model
        logger.info(f"Session {self.database_file}: update model {model.unique_id}")

    def add(self, model: SessionModel, ignore: bool = False) -> None:
        if not isinstance(model, SessionModel):
            raise TypeError("Session.add() expects a SessionModel instance")
        if model.unique_id in self.models:
            logger.warning(f"Model {model.unique_id} already added")
            return
        self._register_model_class(type(model))
        model.save(engine=self.engine, ignore=ignore)
        self.models[model.unique_id] = {"model": model}
        self.audit_manager.track_changes(
            model._model_name,
            model.table_name,
            model.unique_id,
            "save",
            None,
            model._model_name,
        )

    def delete(self, model: SessionModel) -> None:
        if model.unique_id not in self.models:
            if model.pk is None:
                logger.error(f"Model {model.unique_id} does not exist")
                return
            model.delete(engine=self.engine)
            for unique_id, entry in list(self.models.items()):
                tracked = entry["model"]
                if tracked.table_name == model.table_name and tracked.pk == model.pk:
                    del self.models[unique_id]
            return
        model.delete(engine=self.engine)
        del self.models[model.unique_id]

    def commit(self) -> None:
        self.engine.commit()

    def close(self) -> None:
        self.engine.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if exc_type is not None:
            self.engine.rollback()
        self.close()

    def __iter__(self) -> Iterator[SessionModel]:
        return iter(self.get_all())

    def __len__(self) -> int:
        return len(self.models)


__all__ = [
    "MetaSessionModel",
    "SQLiteSession",
    "Session",
    "SessionModel",
]
