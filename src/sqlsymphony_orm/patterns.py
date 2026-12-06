"""Reusable design-pattern helpers."""

from __future__ import annotations

from typing import Any, ClassVar


class Singleton(type):
    """Metaclass that creates exactly one instance per class.

    Arguments passed to the first construction are reused; later calls return the
    cached instance. ``clear_instance`` is useful in tests and long-running tools.
    """

    _instances: ClassVar[dict[type, Any]] = {}

    def __call__(cls, *args: Any, **kwargs: Any) -> Any:
        if cls not in cls._instances:
            cls._instances[cls] = super().__call__(*args, **kwargs)
        return cls._instances[cls]

    @classmethod
    def clear_instance(mcls, target: type) -> None:
        """Drop the cached instance for ``target`` if it exists."""
        mcls._instances.pop(target, None)


__all__ = ["Singleton"]
