"""Async CRUD over the thread-pool engine and a reusable connection pool."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from sqlsymphony_orm import CharField, ConnectionPool, IntegerField, Model, configure
from sqlsymphony_orm.async_orm import AsyncEngine, AsyncManager


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        engine = configure(f"sqlite:///{Path(directory) / 'async.db'}")

        class Task(Model):
            title = CharField(max_length=80, null=False)
            done = IntegerField(default=0)

        Task.create_table()

        async def run() -> None:
            async_engine = AsyncEngine(engine)
            manager = AsyncManager(Task, async_engine)
            await manager.acreate(title="write docs")
            await manager.acreate(title="ship release")
            await manager.abulk_create([Task(title="answer issues")])
            print("async count:", await manager.acount())

            pending = manager.filter(done=0)
            print("await filter count:", await pending.acount())
            print("first:", (await pending.afirst()).title)

            async for task in manager.all_async():
                print("async row:", task.title)
            await async_engine.close()

        asyncio.run(run())

        with ConnectionPool(engine, max_size=3) as pool:
            with pool.context() as connection:
                row = connection.execute("SELECT COUNT(*) FROM task").fetchone()
                print("pooled count:", row[0])
            print("pool size:", pool.size)

        from sqlsymphony_orm.async_orm import install_async_managers

        install_async_managers(Task, AsyncEngine(engine))

        async def via_model() -> None:
            print("model async:", [task.title for task in await Task.objects.all_async()])  # type: ignore[attr-defined]

        asyncio.run(via_model())


if __name__ == "__main__":
    main()
