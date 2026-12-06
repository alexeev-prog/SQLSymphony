from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from sqlsymphony_orm.database.connection import (
    Connection,
    DBConnector,
    MySQLConnector,
    PostgresConnection,
    PostgresConnector,
    SQLiteConnector,
    SQLiteDBConnector,
    _is_write,
    _json_wrapper,
)
from sqlsymphony_orm.database.dialects import Dialect, MySQLDialect, PostgresDialect
from sqlsymphony_orm.exceptions import (
    DatabaseError,
    DriverNotInstalledError,
    IntegrityError,
    UniqueConstraintError,
)


class FakeCursor:
    def __init__(
        self,
        rows: list[tuple] | None = None,
        error: Exception | None = None,
        lastrowid: int | None = 7,
        rowcount: int = 2,
    ) -> None:
        self.rows = rows or []
        self.error = error
        self.lastrowid = lastrowid
        self.rowcount = rowcount
        self.executed: list[tuple[str, object]] = []
        self.description = [("id",)]

    def execute(self, sql: str, params: object = ()) -> FakeCursor:
        self.executed.append((sql, params))
        if self.error:
            raise self.error
        return self

    def executemany(self, sql: str, params: object) -> FakeCursor:
        self.executed.append((sql, params))
        if self.error:
            raise self.error
        return self

    def fetchall(self) -> list[tuple]:
        return self.rows

    def fetchone(self) -> tuple | None:
        return self.rows[0] if self.rows else None


class FakeRaw:
    def __init__(self, cursor: FakeCursor | None = None) -> None:
        self.fake_cursor = cursor or FakeCursor()
        self.commits = 0
        self.rollbacks = 0
        self.closed = False
        self.autocommit = False
        self.cursors: list[FakeCursor] = []

    def cursor(self) -> FakeCursor:
        self.cursors.append(self.fake_cursor)
        return self.fake_cursor

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        self.closed = True


def test_connection_execute_and_fetch() -> None:
    cursor = FakeCursor(rows=[(1,), (2,)])
    raw = FakeRaw(cursor)
    connection = Connection(raw, Dialect(), echo=True)
    result = connection.execute("SELECT * FROM t", (1,))
    assert result is cursor
    assert cursor.executed[-1] == ("SELECT * FROM t", (1,))
    assert raw.commits == 0
    assert connection.fetchall(cursor) == [(1,), (2,)]
    assert connection.fetchone(cursor) == (1,)
    assert connection.lastrowid == 7
    assert connection.rowcount == 2
    assert connection.cursor() is cursor

    connection.execute("INSERT INTO t VALUES (?)", (1,))
    assert raw.commits == 1
    connection.commit()
    assert raw.commits == 2
    connection.rollback()
    assert raw.rollbacks == 1
    connection.close()
    assert raw.closed is True
    connection.close()
    assert connection.closed is True
    with pytest.raises(DatabaseError, match="closed"):
        connection.execute("SELECT 1")
    with pytest.raises(DatabaseError, match="closed"):
        connection.cursor()
    with pytest.raises(DatabaseError, match="closed"):
        connection.commit()
    with pytest.raises(DatabaseError, match="closed"):
        connection.rollback()
    with pytest.raises(DatabaseError, match="closed"):
        connection.transaction().__enter__()


def test_connection_without_autocommit_and_executemany() -> None:
    cursor = FakeCursor()
    raw = FakeRaw(cursor)
    connection = Connection(raw, Dialect(), autocommit=False)
    connection.execute("INSERT INTO t VALUES (?)", (1,))
    assert raw.commits == 0
    connection.executemany("INSERT INTO t VALUES (?)", [(1,), (2,)])
    assert raw.commits == 0
    assert cursor.executed[-1] == ("INSERT INTO t VALUES (?)", [(1,), (2,)])
    connection.executemany("UPDATE t SET a = ?", [{"a": 1}])
    assert connection.rowcount == 2


def test_connection_error_translation() -> None:
    for exc, expected in [
        (RuntimeError("unique constraint"), UniqueConstraintError),
        (RuntimeError("integrity failure"), IntegrityError),
        (RuntimeError("boom"), DatabaseError),
    ]:
        connection = Connection(FakeRaw(FakeCursor(error=exc)), Dialect())
        with pytest.raises(expected):
            connection.execute("INSERT INTO t VALUES (1)")

    class UniqueViolation(Exception):
        pass

    connection = Connection(FakeRaw(FakeCursor(error=UniqueViolation("x"))), Dialect())
    with pytest.raises(UniqueConstraintError):
        connection.executemany("INSERT INTO t VALUES (1)", [()])


def test_connection_transactions() -> None:
    raw = FakeRaw()
    connection = Connection(raw, Dialect())
    with connection.transaction() as active:
        assert active is connection
        connection.execute("INSERT INTO t VALUES (1)")
    assert raw.commits == 1
    assert raw.rollbacks == 0

    with pytest.raises(RuntimeError), connection.transaction():
        connection.execute("INSERT INTO t VALUES (1)")
        raise RuntimeError("rollback")
    assert raw.rollbacks == 1

    with connection.transaction(), connection.transaction():
        connection.execute("INSERT INTO t VALUES (1)")
    assert raw.commits == 2
    assert any("SAVEPOINT" in sql for sql, _ in raw.fake_cursor.executed)
    assert any("RELEASE SAVEPOINT" in sql for sql, _ in raw.fake_cursor.executed)

    with pytest.raises(RuntimeError), connection.transaction(), connection.transaction():
        raise RuntimeError("nested rollback")
    assert any("ROLLBACK TO SAVEPOINT" in sql for sql, _ in raw.fake_cursor.executed)


def test_is_write() -> None:
    assert _is_write("SELECT 1") is False
    assert _is_write("  insert into t values (1)") is True
    assert _is_write("CREATE TABLE t (id int)") is True


def test_sqlite_connector(tmp_path) -> None:
    connector = SQLiteConnector(":memory:")
    connection = connector.connect()
    cursor = connection.execute("SELECT 1")
    assert connection.fetchone(cursor) == (1,)
    connection.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT)")
    connection.execute("INSERT INTO t (name) VALUES (?)", ("x",))
    assert connection.lastrowid == 1
    assert connection.fetchall(connection.execute("SELECT name FROM t")) == [("x",)]
    connection.close()
    assert connection.closed is True


def test_legacy_connector_api() -> None:
    assert DBConnector is not None
    connector = SQLiteDBConnector()
    connector.connect(":memory:")
    assert connector.fetch("SELECT 1") == [(1,)]
    cursor, rows = connector.fetch("SELECT 1", get_cursor=True)
    assert rows == [(1,)]
    assert cursor.description
    connector.commit()
    connector.close_connection()
    connector.close_connection()


def test_sqlite_connector_file(tmp_path) -> None:
    database = tmp_path / "conn.db"
    connector = SQLiteConnector(str(database), echo=True, timeout=1.0)
    connection = connector.connect()
    connection.execute("CREATE TABLE t (id INTEGER)")
    connection.close()
    assert database.exists()


def test_postgres_connector_psycopg3(monkeypatch) -> None:
    raw = FakeRaw()
    calls: dict[str, object] = {}

    def connect(dsn: str, autocommit: bool = False, **kwargs: object) -> FakeRaw:
        calls["dsn"] = dsn
        calls["autocommit"] = autocommit
        calls["kwargs"] = kwargs
        return raw

    fake_psycopg = SimpleNamespace(connect=connect)
    monkeypatch.setitem(sys.modules, "psycopg", fake_psycopg)
    connector = PostgresConnector("postgresql://u:p@localhost/db", autocommit=False)
    connection = connector.connect()
    assert isinstance(connection, PostgresConnection)
    assert calls == {
        "dsn": "postgresql://u:p@localhost/db",
        "autocommit": False,
        "kwargs": {},
    }
    assert connection.closed is False


def test_postgres_connector_psycopg2_fallback(monkeypatch) -> None:
    raw = FakeRaw()
    calls: dict[str, object] = {}

    def connect(dsn: str, **kwargs: object) -> FakeRaw:
        calls["dsn"] = dsn
        calls["kwargs"] = kwargs
        return raw

    fake_psycopg2 = SimpleNamespace(connect=connect)
    monkeypatch.setitem(sys.modules, "psycopg", None)
    monkeypatch.setitem(sys.modules, "psycopg2", fake_psycopg2)
    connector = PostgresConnector("postgresql://localhost/db", autocommit=True)
    connection = connector.connect()
    assert calls["dsn"] == "postgresql://localhost/db"
    assert raw.autocommit is True
    assert connection.closed is False


def test_postgres_connector_missing_driver(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "psycopg", None)
    monkeypatch.setitem(sys.modules, "psycopg2", None)
    with pytest.raises(DriverNotInstalledError, match="psycopg"):
        PostgresConnector("postgresql://localhost/db").connect()


def test_postgres_connection_json_adaptation(monkeypatch) -> None:
    connection = PostgresConnection(FakeRaw(), PostgresDialect())
    monkeypatch.setattr(
        "sqlsymphony_orm.database.connection._json_wrapper",
        lambda value: ("json", value),
    )
    connection.execute(
        "INSERT INTO t VALUES (%s, %s)",
        ({"a": 1}, [1, 2]),
    )
    assert connection.raw.fake_cursor.executed[-1] == (
        "INSERT INTO t VALUES (%s, %s)",
        (("json", {"a": 1}), ("json", [1, 2])),
    )
    connection.execute("INSERT INTO t VALUES (%s)", {"payload": {"a": 1}})
    assert connection.raw.fake_cursor.executed[-1][1] == {"payload": ("json", {"a": 1})}


def test_json_wrapper_fallback(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "psycopg", None)
    monkeypatch.setitem(sys.modules, "psycopg2", None)
    value = {"a": 1}
    assert _json_wrapper(value) is value


def test_mysql_connector(monkeypatch) -> None:
    raw = FakeRaw()
    calls: dict[str, object] = {}

    def connect(**kwargs: object) -> FakeRaw:
        calls.update(kwargs)
        return raw

    fake_pymysql = SimpleNamespace(connect=connect)
    monkeypatch.setitem(sys.modules, "pymysql", fake_pymysql)
    connector = MySQLConnector(
        host="db",
        user="u",
        password="p",
        database="app",
        port=3307,
        charset="utf8",
        autocommit=False,
        options={"connect_timeout": 1},
    )
    connection = connector.connect()
    assert calls == {
        "host": "db",
        "user": "u",
        "password": "p",
        "database": "app",
        "port": 3307,
        "charset": "utf8",
        "autocommit": False,
        "connect_timeout": 1,
    }
    assert connection.dialect is connector.dialect
    assert isinstance(connection.dialect, MySQLDialect)


def test_mysql_connector_missing_driver(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "pymysql", None)
    with pytest.raises(DriverNotInstalledError, match="pymysql"):
        MySQLConnector().connect()
