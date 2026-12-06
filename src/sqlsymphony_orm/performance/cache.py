"""Small in-memory cache and a caching decorator."""

from __future__ import annotations

import time
from collections import OrderedDict
from functools import wraps
from threading import RLock
from typing import Any, TypeVar

from sqlsymphony_orm.patterns import Singleton

T = TypeVar("T")


class CacheBase:
    """Cache interface."""

    def get(self, key: str) -> Any:
        raise NotImplementedError

    def has(self, key: str) -> bool:
        return self.get(key) is not None

    def set(self, key: str, value: Any, timestamp: float | None = None) -> None:
        raise NotImplementedError

    def clear(self) -> None:
        raise NotImplementedError


class InMemoryCache(CacheBase):
    """LRU cache with a per-entry TTL."""

    def __init__(self, max_size: int = 1000, ttl: int = 60) -> None:
        if max_size <= 0:
            raise ValueError("max_size must be positive")
        if ttl < 0:
            raise ValueError("ttl cannot be negative")
        self.max_size = max_size
        self.ttl = ttl
        self.cache: OrderedDict[str, Any] = OrderedDict()
        self.timestamps: dict[str, float] = {}
        self._lock = RLock()

    def has(self, key: str) -> bool:
        with self._lock:
            if key not in self.cache:
                return False
            if self.ttl and time.time() - self.timestamps[key] > self.ttl:
                del self.cache[key]
                del self.timestamps[key]
                return False
            return True

    def get(self, key: str) -> Any:
        with self._lock:
            if key not in self.cache:
                return None
            if self.ttl and time.time() - self.timestamps[key] > self.ttl:
                del self.cache[key]
                del self.timestamps[key]
                return None
            self.cache.move_to_end(key)
            return self.cache[key]

    def set(self, key: str, value: Any, timestamp: float | None = None) -> None:
        with self._lock:
            if key not in self.cache and len(self.cache) >= self.max_size:
                oldest, _ = self.cache.popitem(last=False)
                self.timestamps.pop(oldest, None)
            self.cache[key] = value
            self.cache.move_to_end(key)
            self.timestamps[key] = time.time() if timestamp is None else timestamp

    def clear(self) -> None:
        with self._lock:
            self.cache.clear()
            self.timestamps.clear()

    def __len__(self) -> int:
        return len(self.cache)


class CacheFactory:
    """Factory for cache implementations."""

    @staticmethod
    def create_cache(cache_type: type[CacheBase], *args: Any, **kwargs: Any) -> CacheBase:
        return cache_type(*args, **kwargs)


class SingletonCache(CacheBase, metaclass=Singleton):
    """Process-wide cache delegating to a concrete implementation."""

    def __init__(
        self, cache_type: type[CacheBase] = InMemoryCache, *args: Any, **kwargs: Any
    ) -> None:
        self.cache = CacheFactory.create_cache(cache_type, *args, **kwargs)

    def get(self, key: str) -> Any:
        return self.cache.get(key)

    def has(self, key: str) -> bool:
        return self.cache.has(key)

    def set(self, key: str, value: Any, timestamp: float | None = None) -> None:
        self.cache.set(key, value, timestamp)

    def clear(self) -> None:
        self.cache.clear()

    @classmethod
    def reset(cls) -> None:
        Singleton.clear_instance(cls)


def cached(
    cache: CacheBase,
    key_func: Any = None,
) -> Any:
    """Cache a function result in ``cache``.

    The generated key includes the function identity to prevent collisions
    between different decorated callables.
    """

    def default_key(func: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> str:
        return f"{func.__module__}.{func.__qualname__}:{args!r}:{kwargs!r}"

    def decorator(func: Any) -> Any:
        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            key = (
                key_func(*args, **kwargs)
                if key_func is not None
                else default_key(func, args, kwargs)
            )
            if cache.has(key):
                return cache.get(key)
            result = func(*args, **kwargs)
            cache.set(key, result, time.time())
            return result

        return wrapper

    return decorator


__all__ = [
    "CacheBase",
    "CacheFactory",
    "InMemoryCache",
    "SingletonCache",
    "cached",
]
