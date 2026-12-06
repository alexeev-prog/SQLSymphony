"""Low-level database connections and optional driver adapters."""

from __future__ import annotations

import sqlite3
from abc import ABC, abstractmethod
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, ClassVar, NoReturn

from loguru import logger

from sqlsymphony_orm.database.dialects import (
    Dialect,
    MySQLDialect,
    PostgresDialect,
    SQLiteDialect,
)
from sqlsymphony_orm.exceptions import (
    DatabaseError,
    DriverNotInstalledError,
    IntegrityError,
    UniqueConstraintError,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence


class Connection:
    """Thin, driver-independent wrapper around a DB-API connection."""

    def __init__(
        self,
        raw: Any,
        dialect: Dialect,
        *,
        autocommit: bool = True,
        echo: bool = False,
        name: str = "",
    ) -> None:
        self.raw = raw
        self.dialect = dialect
        self.autocommit = autocommit
        self.echo = echo
        self.name = name
        self._closed = False
        self._in_transaction = False
        self._savepoint_counter = 0
        self.lastrowid: int | None = None
        self.rowcount: int = -1

    @property
    def closed(self) -> bool:
        return self._closed

    def _ensure_open(self) -> None:
        if self._closed:
            raise DatabaseError(f"Connection to {self.name or 'database'} is closed")

    def _adapt_params(self, params: Any) -> Any:
        return self.dialect.adapt_params(params)

    def cursor(self) -> Any:
        """Create a raw cursor (mostly useful for migrations)."""
        self._ensure_open()
        return self.raw.cursor()

    def execute(self, sql: str, params: Any = ()) -> Any:
        """Execute one statement and return the driver cursor."""
        self._ensure_open()
        cursor = self.raw.cursor()
        if self.echo:
            logger.info(f"[SQL:{self.name}] {sql} {params if params else ''}".strip())
        else:
            logger.debug(f"[SQL:{self.name}] {sql}")
        try:
            cursor.execute(sql, self._adapt_params(params))
        except Exception as exc:
            self._translate_and_raise(exc)
        self.lastrowid = getattr(cursor, "lastrowid", None)
        self.rowcount = getattr(cursor, "rowcount", -1)
        if self.autocommit and not self._in_transaction and _is_write(sql):
            self.raw.commit()
        return cursor

    def executemany(self, sql: str, params: Sequence[Any]) -> Any:
        """Execute one statement for many parameter sets."""
        self._ensure_open()
        cursor = self.raw.cursor()
        adapted = [self._adapt_params(item) for item in params]
        if self.echo:
            logger.info(f"[SQL:{self.name}] {sql} x{len(adapted)}")
        try:
            cursor.executemany(sql, adapted)
        except Exception as exc:
            self._translate_and_raise(exc)
        self.rowcount = getattr(cursor, "rowcount", -1)
        if self.autocommit and not self._in_transaction and _is_write(sql):
            self.raw.commit()
        return cursor

    def _translate_and_raise(self, exc: Exception) -> NoReturn:
        name = type(exc).__name__.lower()
        if "unique" in name or "unique" in str(exc).lower():
            raise UniqueConstraintError(str(exc)) from exc
        if "integrity" in name or "integrity" in str(exc).lower():
            raise IntegrityError(str(exc)) from exc
        raise DatabaseError(str(exc)) from exc

    def fetchall(self, cursor: Any) -> list[Any]:
        return list(cursor.fetchall())

    def fetchone(self, cursor: Any) -> Any:
        return cursor.fetchone()

    def commit(self) -> None:
        self._ensure_open()
        self.raw.commit()

    def rollback(self) -> None:
        self._ensure_open()
        self.raw.rollback()

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        """Run a block atomically, using savepoints for nested blocks."""
        self._ensure_open()
        nested = self._in_transaction
        savepoint = ""
        try:
            if nested:
                self._savepoint_counter += 1
                savepoint = f"sqlsymphony_sp_{self._savepoint_counter}"
                self.raw.cursor().execute(self.dialect.savepoint_sql(savepoint))
            else:
                # sqlite3 with isolation_level="" may already have an implicit
                # transaction; do not issue a second BEGIN in that case.
                if not getattr(self.raw, "in_transaction", False):
                    self.raw.cursor().execute(self.dialect.begin_sql())
                self._in_transaction = True
            yield self
        except BaseException:
            if nested:
                cursor = self.raw.cursor()
                cursor.execute(self.dialect.rollback_to_savepoint_sql(savepoint))
                cursor.execute(self.dialect.release_savepoint_sql(savepoint))
            else:
                self.raw.rollback()
                self._in_transaction = False
            raise
        else:
            if nested:
                self.raw.cursor().execute(self.dialect.release_savepoint_sql(savepoint))
            else:
                self.raw.commit()
                self._in_transaction = False

    def close(self) -> None:
        if not self._closed:
            self.raw.close()
            self._closed = True

    def __del__(self) -> None:  # pragma: no cover - interpreter shutdown guard
        try:
            if not self._closed:
                self.raw.close()
                self._closed = True
        except Exception:
            pass


def _is_write(sql: str) -> bool:
    keyword = sql.lstrip().split(" ", 1)[0].upper()
    return keyword in {"INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER"}


class PostgresConnection(Connection):
    """PostgreSQL connection with JSON adaptation."""

    def _adapt_params(self, params: Any) -> Any:
        if isinstance(params, dict):
            return {key: self._adapt_value(value) for key, value in params.items()}
        if isinstance(params, (list, tuple)):
            return tuple(self._adapt_value(value) for value in params)
        return self._adapt_value(params)

    def _adapt_value(self, value: Any) -> Any:
        if isinstance(value, (dict, list)):
            return _json_wrapper(value)
        return value


def _json_wrapper(value: Any) -> Any:
    try:
        from psycopg.types.json import Jsonb
    except ImportError:
        try:
            from psycopg2.extras import Json
        except ImportError:
            return value
        return Json(value)
    return Jsonb(value)


def _import_psycopg() -> tuple[Any, bool]:
    try:
        import psycopg
    except ImportError:
        try:
            import psycopg2
        except ImportError as exc:
            raise DriverNotInstalledError(
                "PostgreSQL support requires psycopg. Install it with "
                "`pip install sqlsymphony-orm[postgres]` or `uv add psycopg[binary]`."
            ) from exc
        return psycopg2, False
    return psycopg, True


def _import_pymysql() -> Any:
    try:
        import pymysql
    except ImportError as exc:
        raise DriverNotInstalledError(
            "MySQL support requires pymysql. Install it with "
            "`pip install sqlsymphony-orm[mysql]` or `uv add pymysql`."
        ) from exc
    return pymysql


class Connector(ABC):
    """Factory that opens a :class:`Connection`."""

    dialect: ClassVar[Dialect]

    def __init__(self, *, autocommit: bool = True, echo: bool = False) -> None:
        self.autocommit = autocommit
        self.echo = echo
        self._legacy_connection: Connection | None = None

    @abstractmethod
    def connect(self) -> Connection:
        """Open and return a connection."""
        raise NotImplementedError

    def _legacy_connect(self) -> Connection:
        if self._legacy_connection is None or self._legacy_connection.closed:
            self._legacy_connection = self.connect()
        return self._legacy_connection

    def fetch(self, query: str, values: tuple[Any, ...] = (), get_cursor: bool = False) -> Any:
        """Legacy facade: execute a query and return rows (or ``[cursor, rows]``)."""
        connection = self._legacy_connect()
        cursor = connection.execute(query, values)
        rows = connection.fetchall(cursor)
        return [cursor, rows] if get_cursor else rows

    def commit(self) -> None:
        """Legacy facade: commit the lazily opened connection."""
        self._legacy_connect().commit()

    def close_connection(self) -> None:
        """Legacy facade: close the lazily opened connection."""
        if self._legacy_connection is not None:
            self._legacy_connection.close()
            self._legacy_connection = None


class SQLiteConnector(Connector):
    """Connector for the standard-library ``sqlite3`` module."""

    dialect = SQLiteDialect()

    def __init__(
        self,
        database: str = ":memory:",
        *,
        timeout: float = 5.0,
        check_same_thread: bool = False,
        uri: bool = False,
        autocommit: bool = True,
        echo: bool = False,
    ) -> None:
        super().__init__(autocommit=autocommit, echo=echo)
        self.database = database
        self.timeout = timeout
        self.check_same_thread = check_same_thread
        self.uri = uri

    def connect(self, database_name: str | None = None) -> Connection:
        if database_name is not None:
            self.database = database_name
        raw = sqlite3.connect(
            self.database,
            timeout=self.timeout,
            isolation_level=None if self.autocommit else "DEFERRED",
            check_same_thread=self.check_same_thread,
            uri=self.uri,
        )
        raw.execute("PRAGMA foreign_keys = ON")
        return Connection(
            raw,
            self.dialect,
            autocommit=self.autocommit,
            echo=self.echo,
            name=self.database,
        )


class PostgresConnector(Connector):
    """Connector for PostgreSQL through psycopg 3 or psycopg2."""

    dialect = PostgresDialect()

    def __init__(
        self,
        dsn: str,
        *,
        autocommit: bool = True,
        echo: bool = False,
        options: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(autocommit=autocommit, echo=echo)
        self.dsn = dsn
        self.options = options or {}

    def connect(self) -> Connection:
        module, is_psycopg3 = _import_psycopg()
        if is_psycopg3:
            raw = module.connect(self.dsn, autocommit=self.autocommit, **self.options)
        else:
            raw = module.connect(self.dsn, **self.options)
            raw.autocommit = self.autocommit
        return PostgresConnection(
            raw,
            self.dialect,
            autocommit=self.autocommit,
            echo=self.echo,
            name="postgresql",
        )


class MySQLConnector(Connector):
    """Connector for MySQL/MariaDB through pymysql."""

    dialect = MySQLDialect()

    def __init__(
        self,
        *,
        host: str = "localhost",
        user: str | None = None,
        password: str | None = None,
        database: str | None = None,
        port: int = 3306,
        charset: str = "utf8mb4",
        autocommit: bool = True,
        echo: bool = False,
        options: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(autocommit=autocommit, echo=echo)
        self.params: dict[str, Any] = {
            "host": host,
            "user": user,
            "password": password,
            "database": database,
            "port": port,
            "charset": charset,
        }
        self.options = options or {}

    def connect(self) -> Connection:
        module = _import_pymysql()
        raw = module.connect(
            **self.params,
            autocommit=self.autocommit,
            **self.options,
        )
        return Connection(
            raw,
            self.dialect,
            autocommit=self.autocommit,
            echo=self.echo,
            name=self.params.get("database") or "mysql",
        )


DBConnector = Connector
SQLiteDBConnector = SQLiteConnector
PostgresDBConnector = PostgresConnector
MySQLDBConnector = MySQLConnector

__all__ = [
    "Connection",
    "Connector",
    "DBConnector",
    "MySQLConnector",
    "MySQLDBConnector",
    "PostgresConnection",
    "PostgresConnector",
    "PostgresDBConnector",
    "SQLiteConnector",
    "SQLiteDBConnector",
]
