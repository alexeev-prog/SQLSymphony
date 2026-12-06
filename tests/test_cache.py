from __future__ import annotations

import time

import pytest

from sqlsymphony_orm.performance.cache import (
    CacheBase,
    CacheFactory,
    InMemoryCache,
    SingletonCache,
    cached,
)


def test_in_memory_cache() -> None:
    cache = InMemoryCache(max_size=2, ttl=1)
    assert cache.get("missing") is None
    assert cache.has("missing") is False
    cache.set("a", 1)
    assert cache.get("a") == 1
    assert cache.has("a") is True
    assert len(cache) == 1
    cache.set("b", 2)
    cache.get("a")
    cache.set("c", 3)
    assert cache.get("b") is None
    assert cache.has("b") is False
    assert cache.get("a") == 1
    cache.clear()
    assert len(cache) == 0

    assert InMemoryCache(ttl=0).get("x") is None
    expired = InMemoryCache(ttl=1)
    expired.set("x", 1, timestamp=time.time() - 10)
    assert expired.get("x") is None
    assert expired.has("x") is False
    expired_again = InMemoryCache(ttl=1)
    expired_again.set("x", 1, timestamp=time.time() - 10)
    assert expired_again.has("x") is False

    with pytest.raises(ValueError):
        InMemoryCache(max_size=0)
    with pytest.raises(ValueError):
        InMemoryCache(ttl=-1)


def test_cache_base_and_factory() -> None:
    base = CacheBase()
    with pytest.raises(NotImplementedError):
        base.get("x")
    with pytest.raises(NotImplementedError):
        base.has("x")
    with pytest.raises(NotImplementedError):
        base.set("x", 1, 1.0)
    with pytest.raises(NotImplementedError):
        base.clear()
    created = CacheFactory.create_cache(InMemoryCache, max_size=2, ttl=0)
    assert isinstance(created, InMemoryCache)


class LegacyCache(CacheBase):
    def __init__(self) -> None:
        self.values: dict[str, object] = {}

    def get(self, key: str) -> object:
        return self.values.get(key)

    def set(self, key: str, value: object, timestamp: float | None = None) -> None:
        self.values[key] = value

    def clear(self) -> None:
        self.values.clear()


def test_cache_base_has_fallback() -> None:
    cache = LegacyCache()
    cache.set("a", 1)
    assert cache.has("a") is True
    assert cache.has("missing") is False


def test_singleton_cache() -> None:
    SingletonCache.reset()
    first = SingletonCache(InMemoryCache, max_size=2, ttl=0)
    second = SingletonCache(InMemoryCache, max_size=3, ttl=10)
    assert first is second
    first.set("a", 1)
    assert second.get("a") == 1
    assert second.has("a") is True
    first.clear()
    assert second.get("a") is None
    assert second.has("a") is False
    SingletonCache.reset()
    third = SingletonCache(InMemoryCache, max_size=3)
    assert third is not first


def test_cached_decorator() -> None:
    cache = InMemoryCache()
    calls = 0

    @cached(cache)
    def add(a: int, b: int = 1) -> int:
        nonlocal calls
        calls += 1
        return a + b

    assert add(1) == 2
    assert add(1) == 2
    assert calls == 1
    assert add(1, b=2) == 3
    assert calls == 2

    @cached(cache, key_func=lambda value: f"key-{value}")
    def identity(value: int) -> int:
        return value

    assert identity(1) == 1
    assert identity(1) == 1

    none_calls = 0

    @cached(cache)
    def returns_none() -> None:
        nonlocal none_calls
        none_calls += 1

    returns_none()
    returns_none()
    assert none_calls == 1


def test_cached_method() -> None:
    cache = InMemoryCache()

    class Service:
        def __init__(self) -> None:
            self.calls = 0

        @cached(cache)
        def value(self, number: int) -> int:
            self.calls += 1
            return number * 2

    service = Service()
    assert service.value(2) == 4
    assert service.value(2) == 4
    assert service.calls == 1
