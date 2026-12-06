"""A small, optional connection pool with retry for synchronous engines."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from sqlsymphony_orm.database.connection import Connection
from sqlsymphony_orm.exceptions import DatabaseError

if TYPE_CHECKING:
    from sqlsymphony_orm.database.engine import Engine

_MISSING = object()


class ConnectionPool:
    """Lazily opens up to ``max_size`` connections and reuses free ones.

    ``Engine`` keeps exactly one connection for simplicity; wrap any engine in a
    pool when you need concurrency. Each thread gets at most one checked-out
    connection thanks to a thread-local override.
    """

    def __init__(self, engine: Engine, max_size: int = 5, *, timeout: float = 5.0) -> None:
        if max_size < 1:
            raise ValueError("max_size must be positive")
        self.engine = engine
        self.max_size = max_size
        self.timeout = timeout
        self._free: deque[Connection] = deque()
        self._active: set[Connection] = set()
        self._lock = threading.RLock()
        self._closed = False
        self._local = threading.local()

    @property
    def size(self) -> int:
        with self._lock:
            return len(self._free) + len(self._active)

    def acquire(self) -> Connection:
        if self._closed:
            raise DatabaseError("Connection pool is closed")
        bound = getattr(self._local, "connection", None)
        if isinstance(bound, Connection) and not bound.closed:
            return bound

        with self._lock:
            if self._free:
                connection = self._free.popleft()
            elif self.size < self.max_size:
                connection = self.engine.connect()
            else:
                deadline = time.monotonic() + self.timeout
                while True:
                    if self._free:
                        connection = self._free.popleft()
                        break
                    if self.size < self.max_size:
                        connection = self.engine.connect()
                        break
                    if time.monotonic() >= deadline:
                        raise DatabaseError("Connection pool exhausted")
                    self._lock.release()
                    time.sleep(0.01)
                    self._lock.acquire()
        self._active.add(connection)
        self._local.connection = connection
        return connection

    def release(self, connection: Connection) -> None:
        with self._lock:
            if connection in self._active:
                self._active.discard(connection)
            if not connection.closed and not self._closed:
                self._free.append(connection)
            else:  # pragma: no cover - closed/broken conns are dropped
                pass
        bound = getattr(self._local, "connection", None)
        if bound is connection:
            self._local.connection = None

    @contextmanager
    def context(self) -> Iterator[Connection]:
        connection = self.acquire()
        try:
            yield connection
        finally:
            self.release(connection)

    def close(self) -> None:
        with self._lock:
            for connection in self._free:
                connection.close()
            for connection in self._active:  # pragma: no cover - defensive
                connection.close()
            self._free.clear()
            self._active.clear()
            self._closed = True

    def __enter__(self) -> ConnectionPool:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


def bind_pool(engine: Engine, **options: Any) -> ConnectionPool:
    """Return the pool attached to ``engine.pool`` or create and cache one."""
    pool = getattr(engine, "pool", None)
    if pool is None:
        pool = ConnectionPool(engine, **options)
        engine.pool = pool  # type: ignore[attr-defined]
    return pool


__all__ = ["ConnectionPool", "bind_pool"]
