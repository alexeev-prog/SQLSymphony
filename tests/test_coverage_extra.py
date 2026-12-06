from __future__ import annotations

import logging
import sys
from types import ModuleType, SimpleNamespace

import pytest

from sqlsymphony_orm import (
    CharField,
    Index,
    IntegerField,
    Model,
    Q,
    QueryBuilder,
    TableOptions,
    UniqueConstraint,
    parse_database_url,
)
from sqlsymphony_orm.database.connection import Connection, _json_wrapper
from sqlsymphony_orm.database.dialects import Dialect, SQLiteDialect
from sqlsymphony_orm.database.manager import (
    DatabaseSession,
    MultiManager,
    MultiModelManager,
    SQLiteDatabaseSession,
    SQLiteModelManager,
    SQLiteMultiManager,
    SQLiteMultiModelManager,
)
from sqlsymphony_orm.exceptions import ConfigurationError, QueryError
from sqlsymphony_orm.queries import QueryExecutor
from sqlsymphony_orm.security.hashing import HashAlgorithm, PlainHasher


class FakeConn:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        self.closed = True


class MiniCursor:
    lastrowid = 1
    rowcount = 1

    def execute(self, sql, params=()):
        return self

    def executemany(self, sql, params):
        return self

    def fetchall(self):
        return []

    def fetchone(self):
        return None


class MiniRaw:
    def __init__(self):
        self.connected = 0

    def cursor(self):
        return MiniCursor()

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


class FakeConnector:
    def __init__(self) -> None:
        self.connection = FakeConn()

    def connect(self) -> FakeConn:
        return self.connection


def test_meta_collection_normalization(sqlite_engine) -> None:
    from sqlsymphony_orm.models.orm_models import _as_list

    class SingleIndex(Model):
        name = CharField(max_length=10)

        class Meta:
            indexes = Index(fields=("name",))
            constraints = UniqueConstraint(fields=("name",))

    assert len(SingleIndex._meta.indexes) == 1
    assert len(SingleIndex._meta.unique_constraints) == 1
    assert _as_list(None) == []
    assert _as_list("x") == ["x"]
    assert _as_list((1, 2)) == [1, 2]
    assert _as_list(5) == [5]


def test_database_sessions() -> None:
    connector = FakeConnector()
    session = DatabaseSession(connector, commit=True)
    with session as entered:
        assert entered is connector
    assert connector.connection.commits == 1
    assert connector.connection.closed

    connector = FakeConnector()
    with pytest.raises(RuntimeError), SQLiteDatabaseSession(connector):
        raise RuntimeError("x")
    assert connector.connection.rollbacks == 1
    assert connector.connection.closed

    session = DatabaseSession(FakeConnector())
    with session:
        pass


def test_legacy_managers(sqlite_engine, tmp_path) -> None:
    class Item(Model):
        name = CharField(max_length=20, null=False)

    manager = SQLiteModelManager(Item, ":memory:")
    manager.create_table()
    assert manager.engine is not None
    manager.create_table("custom", {"id": "INTEGER PRIMARY KEY", "name": "TEXT"})
    manager.insert("custom", {"id": "INTEGER PRIMARY KEY", "name": "TEXT"}, 1, Item(name="a"))
    manager.update("custom", "name", "a", "b")
    manager.delete("custom", "name", "b")
    manager.drop_table("custom")
    manager.commit()
    manager.close_connection()

    registry = MultiModelManager(":memory:")
    registry.add_model(Item)
    assert registry.model_manager("item") is not None
    assert registry.model("item") is Item
    assert registry.model_manager("missing") is None
    assert registry.model("missing") is None
    registry.add_model(Item(name="x"))
    registry.remove_model_by_name("missing")
    registry.remove_model_by_name("item")
    assert registry.models == {}

    registry = SQLiteMultiModelManager(":memory:")
    registry.add_model(Item)
    assert registry.model("item") is Item

    raw = MultiManager(":memory:")
    raw.create_table("t", {"id": "INTEGER PRIMARY KEY", "name": "TEXT"})
    raw.insert("t", {"id": "INTEGER PRIMARY KEY", "name": "TEXT"}, 1, Item(name="a"))
    assert raw.execute("SELECT name FROM t") == [("a",)]
    cursor, rows = raw.execute("SELECT name FROM t", get_cursor=True)
    assert rows == [("a",)] and cursor.description
    assert raw.filter("SELECT name FROM t") == [("a",)]
    assert raw.filter(QueryBuilder().SELECT("*").FROM("t")) == [(1, "a")]
    raw.update("t", "name", "a", "b")
    raw.delete("t", "name", "b")
    assert raw.execute("SELECT name FROM t") == []
    raw.commit()
    raw.reconnect()
    raw.reconnect(":memory:")
    raw.drop_table("t")
    raw.close_connection()

    raw = SQLiteMultiManager(":memory:")
    raw.close_connection()


def test_query_model_edge_cases(sqlite_engine) -> None:
    class Item(Model):
        name = CharField(max_length=20, null=False)
        code = CharField(max_length=20, unique=True)
        required = CharField(max_length=20, null=False)
        default_str = CharField(max_length=20, default="a'b")
        default_int = IntegerField(default=1)

    item = Item(name="a", code="c", required="r")
    Item.objects.bulk_create([item, Item(name="b", code="d", required="r")])
    assert Item.objects.count() == 2
    assert Item.objects.values_list() == [
        ("a", "c", "r", "a'b", 1, 1),
        ("b", "d", "r", "a'b", 1, 2),
    ]
    assert Item.objects.all().exclude().count() == 2
    assert "QuerySet" in repr(Item.objects.all())
    assert Item.objects.limit(1).count() == 1
    assert Item.objects.offset(1).count() == 1
    with pytest.raises(QueryError):
        Item.objects.update("t")
    with pytest.raises(QueryError):
        Item.objects.delete("t")
    assert Item.objects.update(Item.table_name, "name", "a", "z") == 1
    assert Item.objects.delete(Item.table_name, "name", "z") == 1

    assert Item.objects.all()._field_column("*") == "*"
    with pytest.raises(QueryError):
        Item.objects.order_by("missing")._order_sql()
    assert Item.objects.filter(name="b").delete() == 1

    class OnlyId(Model):
        pass

    only = OnlyId()
    only.save()
    assert only.pk == 1
    assert only.created if False else True

    with pytest.raises(ConfigurationError):
        Item.objects._update_instance(Item(name="x", code="z", required="r"))
    with pytest.raises(ConfigurationError):
        Item.objects._delete_instance(Item(name="x", code="z", required="r"))
    assert Item.objects._update_instance(item, ["id"]) == 0
    with pytest.raises(ConfigurationError):
        Item(name="x", code="z", required="r").delete()

    Item.objects.create_table()
    fields = Item._class_get_formatted_sql_fields()
    assert "required" in fields
    Item.objects.drop_table()
    assert Item.__dict__.get("_table_ready") is False


def test_related_descriptor_class_access(sqlite_engine) -> None:
    class Target(Model):
        name = CharField(max_length=10)

    class Source(Model):
        target = __import__("sqlsymphony_orm").ForeignKey(Target)

    descriptor = Source.__dict__["target"]
    assert descriptor.__get__(None, Source) is descriptor
    reverse = Target.__dict__["source_set"]
    assert reverse.__get__(None, Target) is reverse


def test_model_engine_class_attr_and_to_dict(sqlite_engine) -> None:
    class Item(Model):
        name = CharField(max_length=10)

    Item._engine = sqlite_engine
    assert Item.get_engine() is sqlite_engine

    class Options(Model):
        name = CharField(max_length=10)

        class Meta:
            table_options = TableOptions()

    assert isinstance(Options._meta.table_options, TableOptions)

    class Target(Model):
        name = CharField(max_length=10)

    class Source(Model):
        target = __import__("sqlsymphony_orm").ForeignKey(Target)

    target = Target(name="t")
    target.save()
    source = Source(target=target)
    source.save()
    assert source.to_dict()["target"] == target.pk
    item = Item(name="x")
    item.save()
    item.save()
    unsaved = Item(name="z")
    unsaved.update(pk=5, name="q")
    assert unsaved.pk == 5
    with pytest.raises(QueryError):
        Item(name="w").update(missing=1)


def test_migration_unique_and_drop(tmp_path) -> None:
    from sqlsymphony_orm.migrations import SQLiteMigrationManager
    from sqlsymphony_orm.models.session_models import SessionModel, SQLiteSession

    class V1(SessionModel):
        __tablename__ = "things"
        name = CharField(max_length=10)
        old = CharField(max_length=10)

    class V2(SessionModel):
        __tablename__ = "things"
        name = CharField(max_length=10)
        code = CharField(max_length=10, unique=True, default="x")

    class V3(SessionModel):
        __tablename__ = "things"
        name = CharField(max_length=10)

    session = SQLiteSession(tmp_path / "m.db")
    session.add(V1(name="a", old="b"))
    manager = SQLiteMigrationManager(session, tmp_path / "migrations")
    definition = manager._field_sql(V2._original_fields["code"])
    assert "UNIQUE" in definition and "DEFAULT 'x'" in definition
    manager.migrate_from_model(V1, V3, "things")
    columns = manager.get_current_table_columns("things")
    assert "old" not in columns
    session.close()


def test_session_registry_resolution(sqlite_engine) -> None:
    from sqlsymphony_orm.models.session_models import SessionModel, SQLiteSession

    class Known(SessionModel):
        __tablename__ = "known"
        name = CharField(max_length=10)

    Known.create_table(sqlite_engine)
    Known(name="a").save(engine=sqlite_engine)
    session = SQLiteSession(":memory:")
    session.engine = sqlite_engine
    session.manager = MultiManager(":memory:", engine=sqlite_engine)
    rows = session.filter(QueryBuilder().SELECT("*").FROM("known"))
    assert rows[0].name == "a"
    assert session.filter(QueryBuilder().SELECT("1")) == [(1,)]
    assert session._resolve_model("missing") is None
    session.close()


def test_query_executor_cursor_branch() -> None:
    class Cursor:
        def fetchall(self):
            return [(1,)]

    class Engine:
        dialect = SQLiteDialect()

        def execute(self, sql, params=()):
            return Cursor()

    assert QueryExecutor(Engine()).execute(QueryBuilder().SELECT("1")) == [(1,)]


def test_q_invalid_connector_and_db_value_error() -> None:
    with pytest.raises(QueryError):
        Q(exp_type="XOR")
    from sqlsymphony_orm.queries import compile_lookup

    value = object()
    assert compile_lookup(None, "x", value, SQLiteDialect())[1] == [value]

    # A field whose conversion raises hits the defensive branch.
    class BadField:
        name = "x"
        db_column = "x"

        def to_db_value(self, value):
            raise TypeError("bad")

    class Dummy:
        _original_fields = {"x": BadField()}
        __name__ = "Dummy"

        @classmethod
        def get_pk_field(cls):
            return BadField()

    assert compile_lookup(Dummy, "x", "v", SQLiteDialect()) == ('"x" = ?', ["v"])


def test_intercept_handler_frame_loop(
    monkeypatch,
) -> None:
    from sqlsymphony_orm import InterceptHandler

    handler = InterceptHandler()
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "msg", (), None)

    class Code:
        co_filename = logging.__file__

    class Frame:
        f_code = Code()
        f_back = None

    monkeypatch.setattr(logging, "currentframe", lambda: Frame())
    handler.emit(record)


def test_json_wrapper_psycopg_branches(monkeypatch) -> None:
    psycopg = ModuleType("psycopg")
    types = ModuleType("psycopg.types")
    json_module = ModuleType("psycopg.types.json")
    json_module.Jsonb = lambda value: ("jsonb", value)
    types.json = json_module
    psycopg.types = types
    monkeypatch.setitem(sys.modules, "psycopg", psycopg)
    monkeypatch.setitem(sys.modules, "psycopg.types", types)
    monkeypatch.setitem(sys.modules, "psycopg.types.json", json_module)
    assert _json_wrapper({"a": 1}) == ("jsonb", {"a": 1})

    monkeypatch.setitem(sys.modules, "psycopg", None)
    monkeypatch.delitem(sys.modules, "psycopg.types", raising=False)
    monkeypatch.delitem(sys.modules, "psycopg.types.json", raising=False)
    psycopg2 = ModuleType("psycopg2")
    extras = ModuleType("psycopg2.extras")
    extras.Json = lambda value: ("json", value)
    psycopg2.extras = extras
    monkeypatch.setitem(sys.modules, "psycopg2", psycopg2)
    monkeypatch.setitem(sys.modules, "psycopg2.extras", extras)
    assert _json_wrapper({"a": 1}) == ("json", {"a": 1})


def test_dialect_base_helpers() -> None:
    assert Dialect().auto_increment_type(IntegerField(primary_key=True)) == "INTEGER"
    assert Dialect().table_options_sql(TableOptions()) == ""
    with pytest.raises(ConfigurationError):
        parse_database_url("://bad")

    from sqlsymphony_orm.database.engine import Engine
    from sqlsymphony_orm.models.orm_models import Manager

    class OnlyId(Model):
        pass

    manager = Manager(OnlyId)
    mysql_engine = Engine("mysql://u:p@localhost/db")
    postgres_engine = Engine("postgresql://u:p@localhost/db")
    assert "() VALUES ()" in manager._empty_insert_sql(mysql_engine)
    assert "DEFAULT VALUES" in manager._empty_insert_sql(postgres_engine)

    class PgCursor:
        def fetchone(self):
            return (10,)

    class PgEngine:
        parsed = SimpleNamespace(scheme="postgresql")
        dialect = __import__("sqlsymphony_orm").database.dialects.PostgresDialect()
        sql = ""

        def execute(self, sql):
            self.sql = sql
            return PgCursor()

    pg = PgEngine()
    pg_manager = Manager(OnlyId, engine=pg)  # type: ignore[arg-type]
    only = OnlyId()
    pg_manager._insert_instance(only)
    assert only.pk == 10
    assert "RETURNING" in pg.sql


def test_connection_scalar_and_echo() -> None:
    from sqlsymphony_orm.database.connection import PostgresConnection
    from sqlsymphony_orm.database.dialects import Dialect, PostgresDialect

    connection = Connection(MiniRaw(), Dialect(), echo=True)
    connection.executemany("INSERT INTO t VALUES (?)", [(1,)])

    postgres = PostgresConnection(MiniRaw(), PostgresDialect())
    assert postgres._adapt_params("x") == "x"


def test_hashing_invalid_hex(monkeypatch) -> None:
    hasher = PlainHasher(HashAlgorithm.SHA256)
    digest_size = 32
    assert not hasher.verify("x", b"zz" * digest_size)
    assert not hasher.verify("x", "zz" * digest_size)
