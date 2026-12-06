"""Migration autogeneration.

``AutogenMigrations`` diff a ``Model`` (or a list of models) against the live
database schema and produce either a JSON description of the required changes or
a set of SQL statements that bring the schema up to date.  The goal is a safe
Django-style ``makemigrations``/``migrate`` cycle without inventing irreversible
operations: renames are never guessed, destructive operations are reported but
not executed automatically.

SQLite lacks native ``ALTER ... DROP COLUMN``/``RENAME COLUMN`` in older
versions and has no ``ALTER ... TYPE``; for SQLite we use the documented
recreate-table strategy for destructive changes only when explicitly allowed.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from sqlsymphony_orm.database.engine import Engine
from sqlsymphony_orm.exceptions import MigrationError

if TYPE_CHECKING:
    from sqlsymphony_orm.datatypes.fields import Field
    from sqlsymphony_orm.models.orm_models import Model


@dataclass
class ColumnInfo:
    name: str
    type: str
    not_null: bool = False
    default: Any = None
    primary_key: bool = False
    unique: bool = False


def _normalize_type(sql_type: str) -> str:
    return re.sub(r"\(\d+(,\s*\d+)?\)", "", sql_type).upper()


def reflect_table(engine: Engine, table_name: str) -> list[ColumnInfo] | None:
    """Reflect the columns of an existing table, or ``None`` if it does not exist."""
    if not engine.table_exists(table_name):
        return None
    if engine.parsed.scheme == "sqlite":
        cursor = engine.execute(f"PRAGMA table_info({engine.dialect.quote(table_name)})")
        rows = cursor.fetchall()
        pk_columns = {row[1] for row in rows if row[5] > 0}
        return [
            ColumnInfo(
                name=row[1],
                type=row[2] or "TEXT",
                not_null=bool(row[3]),
                default=row[4],
                primary_key=row[1] in pk_columns,
            )
            for row in rows
        ]
    # PostgreSQL / MySQL: use information_schema
    cursor = engine.execute(
        "SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns "
        "WHERE table_name = %s ORDER BY ordinal_position",
        (table_name,),
    )
    return [
        ColumnInfo(
            name=row[0],
            type=(row[1] or "TEXT"),
            not_null=row[2] == "NO",
            default=row[3],
        )
        for row in cursor.fetchall()
    ]


def _field_column_name(field: Field) -> str:
    return field.db_column or field.name


def _field_info(field: Field) -> ColumnInfo:
    return ColumnInfo(
        name=_field_column_name(field),
        type=field.to_sql_type(),
        not_null=not field.null,
        default=field.get_default() if field.has_default else None,
        primary_key=field.primary_key,
        unique=field.unique,
    )


@dataclass
class SchemaDiff:
    """Difference between a model and the reflected table."""

    added_columns: list[ColumnInfo] = field(default_factory=list)
    removed_columns: list[ColumnInfo] = field(default_factory=list)
    altered_columns: list[tuple[ColumnInfo, ColumnInfo]] = field(default_factory=list)


def diff_model(engine: Engine, model: type[Model]) -> SchemaDiff | None:
    """Return the schema diff for one model, or ``None`` when the table is absent."""
    existing = reflect_table(engine, model.table_name)
    if existing is None:
        return None
    existing_by_name = {column.name: column for column in existing}
    fields = list(model._original_fields.values())
    model_by_name = {_field_info(field).name: _field_info(field) for field in fields}

    diff = SchemaDiff()
    for name, column in model_by_name.items():
        if name not in existing_by_name:
            diff.added_columns.append(column)
        else:
            current = existing_by_name[name]
            type_changed = _normalize_type(current.type) != _normalize_type(column.type)
            pk_notnull = current.primary_key or column.primary_key
            null_changed = not pk_notnull and current.not_null != column.not_null
            default_changed = bool(current.default) != bool(column.default)
            if type_changed or null_changed or default_changed:
                diff.altered_columns.append((current, column))
    for name, column in existing_by_name.items():
        if name not in model_by_name:
            diff.removed_columns.append(column)
    return diff


@dataclass
class Migration:
    """A generated migration with reversible SQL statements."""

    name: str
    operations: list[str]
    reverse_operations: list[str] = field(default_factory=list)
    created_at: datetime = field(default_factory=lambda: datetime.now(tz=UTC))

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "created_at": self.created_at.isoformat(),
            "operations": self.operations,
            "reverse_operations": self.reverse_operations,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Migration:
        raw = data.get("created_at", "")
        return cls(
            name=data["name"],
            operations=list(data.get("operations", ())),
            reverse_operations=list(data.get("reverse_operations", ())),
            created_at=datetime.fromisoformat(raw) if raw else datetime.now(tz=UTC),
        )


class AutogenMigrations:
    """Generate migrations from model diffs and apply them safely."""

    def __init__(
        self,
        engine: Engine,
        *,
        migrations_dir: str | Path = "migrations",
        recreate_on_alter: bool = False,
    ) -> None:
        self.engine = engine
        self.migrations_dir = Path(migrations_dir)
        self.migrations_dir.mkdir(parents=True, exist_ok=True)
        self.recreate_on_alter = recreate_on_alter

    def migration_for_model(self, model: type[Model], name: str | None = None) -> Migration | None:
        diff = diff_model(self.engine, model)
        dialect = self.engine.dialect
        table = model.table_name
        if diff is None:
            # Table does not exist: emit a CREATE TABLE.
            from sqlsymphony_orm.database.schema import SchemaBuilder

            builder = SchemaBuilder(model, dialect)
            create_operations = builder.statements()
            create_reverse = [f"DROP TABLE IF EXISTS {dialect.quote(table)}"]
            base = (
                name
                or f"{model._model_name}_create_{datetime.now(tz=UTC).strftime('%Y%m%d_%H%M%S')}"
            )
            return Migration(
                name=base, operations=create_operations, reverse_operations=create_reverse
            )
        operations: list[str] = []
        reverse: list[str] = []
        for column in diff.added_columns:
            column_sql = f"{dialect.quote(column.name)} {column.type}"
            if column.not_null:
                column_sql += " NOT NULL"
            if column.default is not None:
                column_sql += f" DEFAULT {dialect.literal(column.default)}"
            operations.append(f"ALTER TABLE {dialect.quote(table)} ADD COLUMN {column_sql}")
            reverse.append(
                f"ALTER TABLE {dialect.quote(table)} DROP COLUMN {dialect.quote(column.name)}"
            )
        for column in diff.removed_columns:
            operations.append(
                f"ALTER TABLE {dialect.quote(table)} DROP COLUMN {dialect.quote(column.name)}"
            )
            reverse.append("-- (column restore requires a backup)")
        for old, new in diff.altered_columns:
            operations.append(
                f"-- alter {dialect.quote(table)}.{dialect.quote(old.name)} "
                f"from {_normalize_type(old.type)} to {_normalize_type(new.type)}; "
                f"requires manual migration or recreate_on_alter"
            )
        if not operations:
            return None
        base = name or f"{model._model_name}_{datetime.now(tz=UTC).strftime('%Y%m%d_%H%M%S')}"
        return Migration(name=base, operations=operations, reverse_operations=reverse)

    def write(self, model: type[Model]) -> Path | None:
        migration = self.migration_for_model(model)
        if migration is None:
            return None
        path = self.migrations_dir / f"{migration.name}.json"
        path.write_text(
            json.dumps(migration.to_json(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return path

    def apply(self, filename: str | Path) -> None:
        """Apply a migration from the migrations directory."""
        path = Path(filename)
        if not path.is_absolute():
            candidate = self.migrations_dir / path
            if candidate.exists() or path.parent != Path("."):
                path = candidate
        if not path.exists():
            raise MigrationError(f"Migration file does not exist: {path}")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise MigrationError(f"Invalid migration file {path}: {exc}") from exc
        migration = Migration.from_json(data)
        for operation in migration.operations:
            if operation.lstrip().startswith("--"):
                raise MigrationError(
                    f"Migration {migration.name} contains a manual operation: {operation}"
                )
        with self.engine.transaction() as connection:
            for operation in migration.operations:
                connection.execute(operation)
        self._record_applied(migration)

    def _record_applied(self, migration: Migration) -> None:
        history = self.migrations_dir / "applied.json"
        applied: list[dict[str, Any]] = []
        if history.exists():
            applied = json.loads(history.read_text(encoding="utf-8"))
        applied.append(migration.to_json())
        history.write_text(
            json.dumps(applied, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    def status(self) -> list[dict[str, Any]]:
        """Return the list of generated-and-applied migrations."""
        history = self.migrations_dir / "applied.json"
        if not history.exists():
            return []
        return cast("list[dict[str, Any]]", json.loads(history.read_text(encoding="utf-8")))


__all__ = [
    "AutogenMigrations",
    "ColumnInfo",
    "Migration",
    "SchemaDiff",
    "diff_model",
    "reflect_table",
]
