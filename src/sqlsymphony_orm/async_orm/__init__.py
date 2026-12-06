"""Async facade over the synchronous core.

The implementation runs the blocking DB-API calls in a thread pool
(:class:`~sqlsymphony_orm.async_orm.engine.AsyncEngine`), so it works with the
existing SQLite/PostgreSQL/MySQL drivers without a native async driver.  The
public API mirrors the sync one with ``await``:

.. code-block:: python

    engine = await AsyncEngine.create("sqlite:///app.db")
    user = await User.objects.aget(id=1)
    await engine.close()
"""

from __future__ import annotations

from sqlsymphony_orm.async_orm.engine import AsyncConnection, AsyncEngine
from sqlsymphony_orm.async_orm.manager import (
    AsyncManager,
    AsyncQuerySet,
    install_async_managers,
    install_async_objects,
)

__all__ = [
    "AsyncConnection",
    "AsyncEngine",
    "AsyncManager",
    "AsyncQuerySet",
    "install_async_managers",
    "install_async_objects",
]
