from __future__ import annotations

import json
from pathlib import Path

import pytest

from sqlsymphony_orm import CharField, FloatField
from sqlsymphony_orm.exceptions import MigrationError
from sqlsymphony_orm.migrations import SQLiteMigrationManager
from sqlsymphony_orm.models.session_models import SessionModel, SQLiteSession


def make_v1() -> type[SessionModel]:
    class V1(SessionModel):
        __tablename__ = "items"
        name = CharField(max_length=20, null=False)

    return V1


def test_migration_add_and_revert(tmp_path) -> None:
    database = tmp_path / "app.db"
    session = SQLiteSession(database)
    V1 = make_v1()

    class V2(SessionModel):
        __tablename__ = "items"
        name = CharField(max_length=20, null=False)
        price = FloatField(null=False, default=0.0)

    session.add(V1(name="x"))
    manager = SQLiteMigrationManager(session, tmp_path / "migrations")
    assert manager.get_current_table_columns("items") == ["name", "id"]
    assert manager.get_current_table_columns("missing") == []
    assert manager.get_table_columns_from_model(V1) == ["name", "id"]

    key = manager.migrate_from_model(V1, V2, "items")
    assert key == "1"
    assert manager.get_current_table_columns("items") == ["name", "id", "price"]
    assert session.get_all_by_model(V2)[0].price == 0.0
    history = json.loads(manager.migrations_file.read_text())
    assert history["1"]["fields"]["added"] == ["price"]
    assert Path(history["1"]["migrationfile"]).exists()

    reverted = manager.revert_migration(-1)
    assert reverted["tablename"] == "items"
    assert manager.migrations == {}
    assert manager.get_current_table_columns("items") == ["name", "id"]
    assert session.get_all_by_model(V1)[0].name == "x"
    session.close()


def test_migration_rename_drop_and_no_changes(tmp_path) -> None:
    database = tmp_path / "app.db"
    session = SQLiteSession(database)
    V1 = make_v1()

    class V2(SessionModel):
        __tablename__ = "items"
        name = CharField(max_length=20, null=False)

    session.add(V1(name="x"))
    manager = SQLiteMigrationManager(session, tmp_path / "migrations")
    key = manager.migrate_from_model(V1, V2, "items", "renamed_items")
    assert key == "1"
    assert manager.get_current_table_columns("renamed_items") == ["name", "id"]
    assert V2.table_name == "renamed_items"

    class V3(SessionModel):
        __tablename__ = "renamed_items"
        name = CharField(max_length=20, null=False)

    key = manager.migrate_from_model(V2, V3, "renamed_items")
    assert key == "2"
    assert manager.get_current_table_columns("renamed_items") == ["name", "id"]

    manager.revert_migration(2)
    assert manager.migrations == {"1": manager.migrations["1"]}
    session.close()


def test_migration_errors(tmp_path) -> None:
    session = SQLiteSession(tmp_path / "app.db")
    V1 = make_v1()

    class NotNull(SessionModel):
        __tablename__ = "items"
        name = CharField(max_length=20, null=False)
        extra = CharField(max_length=20, null=False)

    class NewPk(SessionModel):
        __tablename__ = "items"
        code = CharField(max_length=20, primary_key=True)

    session.add(V1(name="x"))
    manager = SQLiteMigrationManager(session, tmp_path / "migrations")
    with pytest.raises(MigrationError, match="NOT NULL"):
        manager.migrate_from_model(V1, NotNull, "items")
    with pytest.raises(MigrationError, match="primary key"):
        manager.migrate_from_model(V1, NewPk, "items")

    with pytest.raises(MigrationError):
        manager.revert_migration()
    manager.migrations["1"] = {
        "migrationfile": None,
        "tablename": "items",
        "sql_queries": [],
        "fields": {},
    }
    manager.update_migrations_file()
    with pytest.raises(MigrationError):
        manager.revert_migration()
    session.close()


def test_migration_revert_errors_and_history(tmp_path) -> None:
    session = SQLiteSession(tmp_path / "app.db")
    V1 = make_v1()
    session.add(V1(name="x"))
    manager = SQLiteMigrationManager(session, tmp_path / "migrations")
    manager.upload_migrations_file()
    assert manager.migrations == {}
    manager.update_migrations_file()
    assert manager.migrations_file.exists()

    class V2(SessionModel):
        __tablename__ = "items"
        name = CharField(max_length=20, null=False)
        price = FloatField(default=1.0)

    manager.migrate_from_model(V1, V2, "items")
    with pytest.raises(MigrationError):
        manager.revert_migration(99)
    manager.migrations["1"]["migrationfile"] = str(tmp_path / "missing.db")
    manager.update_migrations_file()
    with pytest.raises(MigrationError):
        manager.revert_migration()
    session.close()


def test_migration_failure_restores_backup(tmp_path, monkeypatch) -> None:
    database = tmp_path / "app.db"
    session = SQLiteSession(database)
    V1 = make_v1()

    class V2(SessionModel):
        __tablename__ = "items"
        name = CharField(max_length=20, null=False)
        price = FloatField(default=1.0)

    session.add(V1(name="x"))
    manager = SQLiteMigrationManager(session, tmp_path / "migrations")

    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(session.engine, "execute", boom)
    with pytest.raises(MigrationError, match="boom"):
        manager.migrate_from_model(V1, V2, "items")
    assert manager.migrations == {}
    assert json.loads(manager.migrations_file.read_text()) == {}
    session.close()


def test_migration_in_memory_has_no_backup(tmp_path) -> None:
    session = SQLiteSession(":memory:")
    V1 = make_v1()

    class V2(SessionModel):
        __tablename__ = "items"
        name = CharField(max_length=20, null=False)
        price = FloatField(default=1.0)

    session.add(V1(name="x"))
    manager = SQLiteMigrationManager(session, tmp_path / "migrations")
    manager.migrate_from_model(V1, V2, "items")
    with pytest.raises(MigrationError):
        manager.revert_migration()
    session.close()
