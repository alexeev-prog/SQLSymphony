from __future__ import annotations

import pytest

from sqlsymphony_orm import CharField, ForeignKey, Model
from sqlsymphony_orm.database.engine import (
    DatabaseURL,
    Engine,
    build_connector,
    configure,
    dispose_engines,
    get_default_engine,
    get_engine,
    normalize_url,
    parse_database_url,
)
from sqlsymphony_orm.exceptions import ConfigurationError


def test_normalize_and_parse_urls() -> None:
    assert normalize_url("app.db") == "sqlite:///app.db"
    assert normalize_url("sqlite:///app.db") == "sqlite:///app.db"

    parsed = parse_database_url("app.db")
    assert parsed.scheme == "sqlite"
    assert parsed.database == "app.db"

    assert parse_database_url("sqlite://").database == ":memory:"
    assert parse_database_url("sqlite:///").database == ":memory:"
    assert parse_database_url("sqlite:///relative.db").database == "relative.db"
    assert parse_database_url("sqlite:////tmp/abs.db").database == "/tmp/abs.db"
    assert parse_database_url("sqlite:///:memory:").database == ":memory:"
    parsed = parse_database_url("sqlite:///file.db?timeout=1&check_same_thread=true")
    assert parsed.query == {"timeout": "1", "check_same_thread": "true"}

    parsed = parse_database_url("postgres://user:p%40ss@db.example:5433/app?sslmode=require")
    assert parsed.scheme == "postgresql"
    assert parsed.username == "user"
    assert parsed.password == "p@ss"
    assert parsed.host == "db.example"
    assert parsed.port == 5433
    assert parsed.database == "app"
    assert parsed.query == {"sslmode": "require"}

    parsed = parse_database_url("postgresql+psycopg://u:p@host/db")
    assert parsed.driver == "psycopg"
    assert parsed.scheme == "postgresql"

    parsed = parse_database_url("mariadb://u:p@host/db")
    assert parsed.scheme == "mysql"

    parsed = parse_database_url("mysql://u@host/db")
    assert parsed.username == "u"
    assert parsed.password is None

    with pytest.raises(ConfigurationError):
        parse_database_url("oracle://host/db")
    with pytest.raises(ConfigurationError):
        parse_database_url("postgresql://host")
    with pytest.raises(ConfigurationError):
        parse_database_url("postgresql://host:bad/db")


def test_build_connector_options() -> None:
    sqlite_url = parse_database_url("sqlite:///file.db?timeout=2.5&check_same_thread=true&uri=true")
    connector = build_connector(sqlite_url, autocommit=False, echo=True)
    assert connector.database == "file.db"
    assert connector.timeout == 2.5
    assert connector.check_same_thread is True
    assert connector.uri is True
    assert connector.autocommit is False
    assert connector.echo is True

    pg = parse_database_url("postgresql://user:secret@host:5432/db?sslmode=require")
    connector = build_connector(pg, autocommit=True, echo=False)
    assert connector.dsn == "postgresql://user:secret@host:5432/db?sslmode=require"

    mysql = parse_database_url("mysql://user:secret@host:3307/db?charset=latin1")
    connector = build_connector(mysql, autocommit=True, echo=False)
    assert connector.params["host"] == "host"
    assert connector.params["database"] == "db"
    assert connector.params["port"] == 3307
    assert connector.params["charset"] == "latin1"

    bogus = DatabaseURL("x", "bogus", None, None, None, None, None, "db", {})
    with pytest.raises(ConfigurationError):
        build_connector(bogus, autocommit=True, echo=False)


def test_engine_crud_and_context(sqlite_engine) -> None:
    engine = sqlite_engine
    assert engine.name == "sqlite::memory:"
    assert engine.connection is engine.connect()
    assert engine.execute("SELECT 1").fetchone() == (1,)
    assert engine.fetchone("SELECT 2") == (2,)
    assert engine.fetchall("SELECT 1 UNION SELECT 2") == [(1,), (2,)]
    engine.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT)")
    engine.executemany("INSERT INTO t (name) VALUES (?)", [("a",), ("b",)])
    assert engine.fetchone("SELECT COUNT(*) FROM t") == (2,)
    engine.commit()
    engine.rollback()
    assert engine.table_exists("t")
    assert not engine.table_exists("missing")
    with engine.transaction():
        engine.execute("INSERT INTO t (name) VALUES ('c')")
    assert engine.fetchone("SELECT COUNT(*) FROM t") == (3,)
    engine.close()
    engine.commit()
    engine.rollback()
    assert not engine.table_exists("t")
    with engine.connection_context() as connection:
        assert connection.execute("SELECT 1").fetchone() == (1,)
    engine.dispose()


def test_engine_context_manager(tmp_path) -> None:
    engine = Engine(f"sqlite:///{tmp_path / 'ctx.db'}", autocommit=False)
    with engine as connection:
        connection.execute("CREATE TABLE t (id INTEGER)")
        connection.execute("INSERT INTO t VALUES (1)")
    with engine.connection_context() as connection:
        assert connection.execute("SELECT COUNT(*) FROM t").fetchone() == (1,)
    engine.close()

    engine = Engine(f"sqlite:///{tmp_path / 'ctx2.db'}", autocommit=True)
    with pytest.raises(RuntimeError), engine:
        engine.execute("CREATE TABLE t (id INTEGER)")
        raise RuntimeError("boom")
    assert engine._connection is None


def test_engine_table_exists_other_dialects(monkeypatch) -> None:
    pg = Engine("postgresql://user:pass@localhost/db")
    monkeypatch.setattr(pg, "fetchone", lambda sql, params=(): (1,))
    assert pg.table_exists("t") is True
    monkeypatch.setattr(pg, "fetchone", lambda sql, params=(): None)
    assert pg.table_exists("t") is False

    mysql = Engine("mysql://user:pass@localhost/db")
    monkeypatch.setattr(mysql, "fetchone", lambda sql, params=(): (1,))
    assert mysql.table_exists("t") is True
    monkeypatch.setattr(mysql, "fetchone", lambda sql, params=(): None)
    assert mysql.table_exists("t") is False


def test_engine_create_and_drop_all(sqlite_engine) -> None:
    class A(Model):
        name = CharField(max_length=10)

    class B(Model):
        name = CharField(max_length=10)

    sqlite_engine.create_all(A, B)
    assert A.table_exists(sqlite_engine)
    assert B.table_exists(sqlite_engine)
    sqlite_engine.drop_all(A, B)
    assert not A.table_exists(sqlite_engine)
    assert not B.table_exists(sqlite_engine)


def test_engine_creates_models_in_dependency_order(sqlite_engine) -> None:
    from sqlsymphony_orm.database.engine import _order_models

    class Parent(Model):
        name = CharField(max_length=10)

    class Child(Model):
        parent = ForeignKey(Parent, null=True)

    assert _order_models((Child, Parent)) == [Parent, Child]
    sqlite_engine.create_all(Child, Parent)
    assert Child.table_exists()
    assert Parent.table_exists()
    sqlite_engine.drop_all(Child, Parent)

    class Node(Model):
        parent = ForeignKey("Node", null=True)

    assert _order_models((Node,)) == [Node]

    class CycleA(Model):
        b = ForeignKey("CycleB", null=True)

    class CycleB(Model):
        a = ForeignKey(CycleA, null=True)

    ordered = _order_models((CycleA, CycleB))
    assert set(ordered) == {CycleA, CycleB}

    class Missing(Model):
        target = ForeignKey("NeverDefined", null=True)

    assert _order_models((Missing,)) == [Missing]


def test_sqlite_autocommit_false_and_rollback(tmp_path) -> None:
    engine = Engine(f"sqlite:///{tmp_path / 'manual.db'}", autocommit=False)
    engine.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, value TEXT)")
    engine.commit()
    engine.execute("INSERT INTO t (value) VALUES ('one')")
    engine.rollback()
    assert engine.fetchone("SELECT COUNT(*) FROM t") == (0,)

    with engine.transaction():
        engine.execute("INSERT INTO t (value) VALUES ('two')")
    assert engine.fetchone("SELECT COUNT(*) FROM t") == (1,)

    with pytest.raises(RuntimeError), engine.transaction():
        engine.execute("INSERT INTO t (value) VALUES ('three')")
        raise RuntimeError("rollback")
    assert engine.fetchone("SELECT COUNT(*) FROM t") == (1,)

    engine.execute("INSERT INTO t (value) VALUES ('four')")
    with engine.transaction():
        engine.execute("INSERT INTO t (value) VALUES ('five')")
    assert engine.fetchone("SELECT COUNT(*) FROM t") == (3,)
    engine.close()


def test_engine_registry() -> None:
    dispose_engines()
    with pytest.raises(ConfigurationError):
        get_default_engine()
    engine = configure("sqlite:///:memory:")
    assert get_default_engine() is engine
    assert get_engine("sqlite:///:memory:") is engine
    assert get_engine("other.db").parsed.database == "other.db"
    dispose_engines()
    with pytest.raises(ConfigurationError):
        get_default_engine()
    assert get_engine("another.db") is not engine
