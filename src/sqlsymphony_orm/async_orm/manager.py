"""Async manager and queryset over the thread-pool engine."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

from sqlsymphony_orm.async_orm.engine import AsyncEngine, _run
from sqlsymphony_orm.models.orm_models import Manager

if TYPE_CHECKING:
    from sqlsymphony_orm.models.orm_models import Model
    from sqlsymphony_orm.queries import Q


class AsyncQuerySet:
    """Awaitable mirror of :class:`~sqlsymphony_orm.models.orm_models.QuerySet`."""

    def __init__(self, model: type[Model], engine: AsyncEngine) -> None:
        self.model = model
        self._engine = engine
        self._queryset: Any | None = None

    def _sync(self) -> Any:
        if self._queryset is not None:
            return self._queryset
        return self.model.objects.using(self._engine.sync)

    async def all(self) -> list[Model]:
        return await _run(self._sync().all)

    async def aget(self, *expressions: Q, **kwargs: Any) -> Model:
        return await _run(self._sync().get, *expressions, **kwargs)

    async def afirst(self) -> Model | None:
        return await _run(self._sync().first)

    async def alast(self) -> Model | None:
        return await _run(self._sync().last)

    async def acount(self) -> int:
        return await _run(self._sync().count)

    async def aexists(self) -> bool:
        return await _run(self._sync().exists)

    async def avalues(self, *fields: str) -> list[dict[str, Any]]:
        return await _run(self._sync().values, *fields)

    async def aupdate(self, **kwargs: Any) -> int:
        return await _run(self._sync().update, **kwargs)

    async def adelete(self) -> int:
        return await _run(self._sync().delete)

    def filter(self, *expressions: Q, **kwargs: Any) -> AsyncQuerySet:
        return AsyncQuerySet(self.model, self._engine)._sync_from(
            self._sync().filter(*expressions, **kwargs)
        )

    def _sync_from(self, queryset: Any) -> AsyncQuerySet:
        clone = AsyncQuerySet(self.model, self._engine)
        clone._queryset = queryset
        return clone

    def __aiter__(self) -> AsyncIterator[Model]:
        async def generator() -> AsyncIterator[Model]:
            for instance in await self.all():
                yield instance

        return generator()


class AsyncManager:
    """Async manager attached to models: ``User.objects.aget(...)``.

    A ``model._async_objects`` attribute is installed automatically when
    :func:`install_async_managers` is called; you can also construct it directly
    as ``AsyncManager(model, engine)``.
    """

    def __init__(self, model: type[Model], engine: AsyncEngine) -> None:
        self.model = model
        self._engine = engine

    async def all(self) -> list[Model]:
        return await AsyncQuerySet(self.model, self._engine).all()

    async def aget(self, *expressions: Q, **kwargs: Any) -> Model:
        return await AsyncQuerySet(self.model, self._engine).aget(*expressions, **kwargs)

    async def acount(self) -> int:
        return await AsyncQuerySet(self.model, self._engine).acount()

    async def aexists(self) -> bool:
        return await AsyncQuerySet(self.model, self._engine).aexists()

    async def afirst(self) -> Model | None:
        return await AsyncQuerySet(self.model, self._engine).afirst()

    async def acreate(self, **kwargs: Any) -> Model:
        return await _run(Manager(self.model, self._engine.sync).create, **kwargs)

    async def abulk_create(self, instances: list[Model]) -> list[Model]:
        return await _run(Manager(self.model, self._engine.sync).bulk_create, instances)

    async def aupdate(self, **kwargs: Any) -> int:
        return await _run(Manager(self.model, self._engine.sync).update, **kwargs)

    async def adelete(self) -> int:
        return await _run(Manager(self.model, self._engine.sync).delete)

    def filter(self, *expressions: Q, **kwargs: Any) -> AsyncQuerySet:
        return AsyncQuerySet(self.model, self._engine).filter(*expressions, **kwargs)

    def all_async(self) -> AsyncQuerySet:
        return AsyncQuerySet(self.model, self._engine)


def install_async_managers(model: type[Model], engine: AsyncEngine) -> None:
    """Attach ``_async_objects`` to ``model`` pointing at ``engine``."""
    model._async_objects = AsyncManager(model, engine)  # type: ignore[attr-defined]


def install_async_objects(*models: type[Model], engine: AsyncEngine) -> None:
    """Attach async managers to every given model."""
    for model in models:
        install_async_managers(model, engine)


__all__ = ["AsyncManager", "AsyncQuerySet", "install_async_managers", "install_async_objects"]
