"""Thread-pool based async engine wrapping the synchronous :class:`Engine`."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING, Any, cast

from sqlsymphony_orm.database.engine import Engine

if TYPE_CHECKING:
    pass


def _run[T](fn: Callable[..., T], *args: Any, **kwargs: Any) -> asyncio.Future[T]:
    """Run a blocking call inside the default thread pool executor."""
    loop = asyncio.get_running_loop()
    return cast("asyncio.Future[T]", loop.run_in_executor(None, _call, fn, args, kwargs))


def _call(fn: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    if callable(fn):
        return fn(*args, **kwargs)
    return fn


class AsyncConnection:
    """Awaitable proxy around a synchronous :class:`Connection`."""

    def __init__(self, engine: AsyncEngine, connection: Any) -> None:
        self._engine = engine
        self._conn = connection

    async def execute(self, sql: str, params: Any = ()) -> Any:
        return await _run(self._conn.execute, sql, params)

    async def executemany(self, sql: str, params: Any) -> Any:
        return await _run(self._conn.executemany, sql, params)

    async def fetchall(self, cursor: Any) -> list[Any]:
        return await _run(self._conn.fetchall, cursor)

    async def fetchone(self, cursor: Any) -> Any:
        return await _run(self._conn.fetchone, cursor)

    async def commit(self) -> None:
        await _run(self._conn.commit)

    async def rollback(self) -> None:
        await _run(self._conn.rollback)

    @contextlib.asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncConnection]:
        async with self._engine._lock:
            cm = self._conn.transaction()
            await _run(cm.__enter__)
            try:
                yield self
            finally:
                await _run(cm.__exit__, *sys_exc_info())
        return

    @property
    def raw(self) -> Any:
        return self._conn.raw


def sys_exc_info() -> tuple[Any, Any, Any]:
    import sys

    return sys.exc_info()


class AsyncEngine:
    """Async facade that owns a sync engine and serializes writes.

    Read operations are executed in a shared thread pool; write operations
    (``execute``/``executemany`` on write statements) are additionally guarded by
    an asyncio lock so concurrent coroutines cannot interleave a transaction.
    This is deliberately simple: SQLite in particular is single-writer, so the
    lock matches reality.
    """

    def __init__(self, sync_engine: Engine) -> None:
        self._engine = sync_engine
        self._lock = asyncio.Lock()
        self._closed = False

    @classmethod
    async def create(cls, url: str, **options: Any) -> AsyncEngine:
        engine = Engine(url, **options)
        return cls(engine)

    @property
    def sync(self) -> Engine:
        return self._engine

    @property
    def dialect(self) -> Any:
        return self._engine.dialect

    @property
    def name(self) -> str:
        return self._engine.name

    def connection(self) -> AsyncConnection:
        return AsyncConnection(self, self._engine.connect())

    async def execute(self, sql: str, params: Any = ()) -> Any:
        if _is_write(sql):
            async with self._lock:
                return await _run(self._engine.execute, sql, params)
        return await _run(self._engine.execute, sql, params)

    async def executemany(self, sql: str, params: Any) -> Any:
        async with self._lock:
            return await _run(self._engine.executemany, sql, params)

    async def fetchall(self, sql: str, params: Any = ()) -> list[Any]:
        return await _run(self._engine.fetchall, sql, params)

    async def fetchone(self, sql: str, params: Any = ()) -> Any:
        return await _run(self._engine.fetchone, sql, params)

    async def commit(self) -> None:
        await _run(self._engine.commit)

    async def rollback(self) -> None:
        await _run(self._engine.rollback)

    async def close(self) -> None:
        if not self._closed:
            await _run(self._engine.close)
            self._closed = True

    async def _run_sync[T](self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        """Run a synchronous bound method via the executor."""
        return await _run(fn, *args, **kwargs)

    async def dispose(self) -> None:
        await self.close()
        await _run(self._engine.dispose)

    async def execute_sql(self, sql: str, params: Any = ()) -> Any:
        """Alias for :meth:`execute` (explicit for raw SQL)."""
        return await self.execute(sql, params)

    async def table_exists(self, table_name: str) -> bool:
        return await _run(self._engine.table_exists, table_name)

    async def create_all(self, *models: type[Any]) -> None:
        await _run(self._engine.create_all, *models)

    async def drop_all(self, *models: type[Any]) -> None:
        await _run(self._engine.drop_all, *models)

    async def __aenter__(self) -> AsyncEngine:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()


def _is_write(sql: str) -> bool:
    keyword = sql.lstrip().split(" ", 1)[0].upper()
    return keyword in {"INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER"}


__all__ = ["AsyncConnection", "AsyncEngine"]
