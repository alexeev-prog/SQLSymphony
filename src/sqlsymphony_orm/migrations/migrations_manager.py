"""Lightweight file-backed schema migrations for SQLite sessions."""

from __future__ import annotations

import json
import shutil
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from loguru import logger

from sqlsymphony_orm.database.dialects import SQLiteDialect
from sqlsymphony_orm.exceptions import MigrationError

if TYPE_CHECKING:
    from sqlsymphony_orm.datatypes.fields import Field
    from sqlsymphony_orm.models.orm_models import Model
    from sqlsymphony_orm.models.session_models import SQLiteSession


class MigrationManager(ABC):
    """Migration manager contract."""

    @abstractmethod
    def get_current_table_columns(self, table_name: str) -> list[str]:
        raise NotImplementedError

    @abstractmethod
    def get_table_columns_from_model(self, model: type[Model]) -> list[str]:
        raise NotImplementedError

    @abstractmethod
    def migrate_from_model(
        self,
        old_model: type[Model],
        new_model: type[Model],
        original_table_name: str,
        new_table_name: str | None = None,
    ) -> str:
        raise NotImplementedError

    @abstractmethod
    def revert_migration(self, index_key: int = -1) -> dict[str, Any]:
        raise NotImplementedError


class SQLiteMigrationManager(MigrationManager):
    """Apply additive schema changes and keep a JSON history plus SQLite backups."""

    def __init__(
        self,
        session: SQLiteSession,
        migrations_dir: str | Path = "migrations",
    ) -> None:
        self.session = session
        self.migrations_dir = Path(migrations_dir)
        self.migrations_dir.mkdir(parents=True, exist_ok=True)
        self.migrations_file = self.migrations_dir / "sqlsymphony_migrates.json"
        self.migrations: dict[str, dict[str, Any]] = {}

    # --- history ---------------------------------------------------------
    def upload_migrations_file(self) -> None:
        if not self.migrations_file.exists():
            self.migrations = {}
            return
        logger.debug(f"Load JSON migrations history file: {self.migrations_file}")
        with self.migrations_file.open("r", encoding="utf-8") as read_file:
            self.migrations = json.load(read_file)

    def update_migrations_file(self) -> None:
        logger.debug(f"Update JSON migrations history file: {self.migrations_file}")
        with self.migrations_file.open("w", encoding="utf-8") as write_file:
            json.dump(self.migrations, write_file, indent=4, ensure_ascii=False)

    # --- introspection ---------------------------------------------------
    def get_current_table_columns(self, table_name: str) -> list[str]:
        if not self.session.engine.table_exists(table_name):
            return []
        quoted = self.session.engine.dialect.quote(table_name)
        cursor = self.session.engine.execute(f"SELECT * FROM {quoted} LIMIT 0")
        return [description[0] for description in cursor.description]

    def get_table_columns_from_model(self, model: type[Model]) -> list[str]:
        return [name for name in model._original_fields]

    # --- SQL -------------------------------------------------------------
    @staticmethod
    def _field_sql(field: Field) -> str:
        parts = [field.to_sql_type()]
        if field.primary_key:
            parts.append("PRIMARY KEY")
        else:
            if not field.null:
                parts.append("NOT NULL")
            if field.unique:
                parts.append("UNIQUE")
            if field.has_default:
                parts.append(f"DEFAULT {SQLiteDialect().literal(field.get_default())}")
        return " ".join(parts)

    def _schema(self, model: type[Model]) -> dict[str, str]:
        return {name: self._field_sql(field) for name, field in model._original_fields.items()}

    # --- migration -------------------------------------------------------
    def migrate_from_model(
        self,
        old_model: type[Model],
        new_model: type[Model],
        original_table_name: str,
        new_table_name: str | None = None,
    ) -> str:
        logger.info("Start database migrating")
        self.upload_migrations_file()
        old_schema = self._schema(old_model)
        new_schema = self._schema(new_model)
        added = [name for name in new_schema if name not in old_schema]
        dropped = [name for name in old_schema if name not in new_schema]
        table_name = original_table_name
        queries: list[str] = []

        if new_table_name is not None and new_table_name != original_table_name:
            dialect = self.session.engine.dialect
            queries.append(
                f"ALTER TABLE {dialect.quote(original_table_name)} "
                f"RENAME TO {dialect.quote(new_table_name)}"
            )
            table_name = new_table_name
            new_model.table_name = new_table_name

        dialect = self.session.engine.dialect
        for name in added:
            definition = new_schema[name]
            field = new_model._original_fields[name]
            if "NOT NULL" in definition and "DEFAULT" not in definition and not field.has_default:
                raise MigrationError(f'Cannot add NOT NULL field "{name}" without a default value')
            if field.primary_key:
                raise MigrationError(f'Cannot add primary key field "{name}" with ALTER TABLE')
            logger.debug(f"[Migration] Add column {name} to {table_name}")
            queries.append(
                f"ALTER TABLE {dialect.quote(table_name)} "
                f"ADD COLUMN {dialect.quote(name)} {definition}"
            )

        for name in dropped:
            logger.debug(f"[Migration] Drop column {name} from {table_name}")
            queries.append(
                f"ALTER TABLE {dialect.quote(table_name)} DROP COLUMN {dialect.quote(name)}"
            )

        backup = self._backup_database()
        next_key = max((int(existing) for existing in self.migrations), default=0) + 1
        key = str(next_key)
        self.migrations[key] = {
            "migrationfile": str(backup) if backup else None,
            "tablename": table_name,
            "description": f"from {old_model._model_name} to {new_model._model_name}",
            "sql_queries": queries,
            "fields": {
                "new": list(new_schema),
                "old": list(old_schema),
                "added": added,
                "dropped": dropped,
            },
        }
        self.update_migrations_file()

        try:
            for query in queries:
                logger.debug(f"[Migration] Execute sql query: {query}")
                self.session.engine.execute(query)
        except Exception as exc:
            if backup is not None and isinstance(self.session.database_file, Path):
                self.session.engine.close()
                shutil.copyfile(backup, self.session.database_file)
            self.migrations.pop(key, None)
            self.update_migrations_file()
            raise MigrationError(f"Migration failed: {exc}") from exc
        return key

    def _backup_database(self) -> Path | None:
        database_file = self.session.database_file
        if not isinstance(database_file, Path) or not database_file.exists():
            return None
        timestamp = datetime.now(tz=UTC).strftime("%Y%m%d%H%M%S%f")
        backup = self.migrations_dir / f"backup_{timestamp}_{database_file.name}"
        shutil.copyfile(database_file, backup)
        logger.debug(f"Create migration backup: {backup}")
        return backup

    def revert_migration(self, index_key: int = -1) -> dict[str, Any]:
        self.upload_migrations_file()
        if not self.migrations:
            raise MigrationError("No migrations to revert")
        keys = sorted(self.migrations, key=int)
        key = keys[-1] if index_key == -1 else str(index_key)
        if key not in self.migrations:
            raise MigrationError(f"Migration {index_key} does not exist")
        migration = self.migrations[key]
        backup = migration.get("migrationfile")
        database_file = self.session.database_file
        if not backup or not isinstance(database_file, Path):
            raise MigrationError("Cannot revert a migration without a database backup")
        backup_path = Path(backup)
        if not backup_path.exists():
            raise MigrationError(f"Backup file does not exist: {backup_path}")
        logger.info("[Migration] Rollback database from new to old")
        self.session.engine.close()
        shutil.copyfile(backup_path, database_file)
        self.migrations.pop(key, None)
        self.update_migrations_file()
        return migration


__all__ = ["MigrationManager", "SQLiteMigrationManager"]
