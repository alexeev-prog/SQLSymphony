"""OpenTelemetry tracing for engine queries.

``SQLSymphonyTracer`` instruments an :class:`Engine` by wrapping its
``execute``/``executemany``/``fetchall`` methods and emitting span events through
the ``opentelemetry-api`` when it is installed.  Without the OTel packages (or
without a configured provider) the tracer is a no-op so importing the library
never fails.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

try:
    from opentelemetry import trace as _otel_trace

    _OTEL_AVAILABLE = True
except ImportError:  # pragma: no cover - optional dependency
    _otel_trace = None
    _OTEL_AVAILABLE = False

from sqlsymphony_orm.database.engine import Engine

if TYPE_CHECKING:
    pass


class SQLSymphonyTracer:
    """Attach OTel tracing spans around engine calls.

    Usage::

        tracer = SQLSymphonyTracer(engine)
        tracer.install()
        # ... engine calls are now traced ...
        tracer.uninstall()
    """

    def __init__(self, engine: Engine, *, tracer_name: str = "sqlsymphony") -> None:
        self.engine = engine
        self.tracer_name = tracer_name
        self._tracer = _otel_trace.get_tracer(tracer_name) if _otel_trace else None
        self._patched: list[tuple[str, Any]] = []

    def install(self) -> None:
        if not self._tracer:
            return
        methods: list[tuple[str, Any]] = [
            ("execute", self.engine.execute),
            ("executemany", self.engine.executemany),
            ("fetchall", self.engine.fetchall),
            ("fetchone", self.engine.fetchone),
        ]
        self._patched = [(name, original) for name, original in methods]
        self.engine.execute = self._wrap("execute", self.engine.execute)  # type: ignore[method-assign]
        self.engine.executemany = self._wrap("executemany", self.engine.executemany)  # type: ignore[method-assign]
        self.engine.fetchall = self._wrap("fetchall", self.engine.fetchall)  # type: ignore[method-assign]
        self.engine.fetchone = self._wrap("fetchone", self.engine.fetchone)  # type: ignore[method-assign]

    def uninstall(self) -> None:
        for name, original in self._patched:
            setattr(self.engine, name, original)
        self._patched.clear()

    def _wrap(self, name: str, func: Any) -> Any:
        tracer = self._tracer
        if tracer is None:  # pragma: no cover - install() guards this
            return func

        def wrapper(*args: Any, **kwargs: Any) -> Any:
            sql = args[0] if args and isinstance(args[0], str) else ""
            with tracer.start_as_current_span(f"sqlsymphony.{name}") as span:
                span.set_attribute("db.system", self.engine.parsed.scheme)
                if sql:
                    span.set_attribute("db.statement", sql[:2000])
                span.set_attribute("db.name", self.engine.parsed.database)
                try:
                    return func(*args, **kwargs)
                except Exception as exc:
                    span.record_exception(exc)
                    span.set_status(_otel_trace.Status(_otel_trace.StatusCode.ERROR))
                    raise
                finally:
                    if func.__name__ in {"execute", "executemany"} and _is_write(sql):
                        span.set_attribute("db.operation", "write")

        wrapper.__name__ = f"traced_{name}"
        return wrapper

    @contextlib.contextmanager
    def trace(self, operation: str = "query") -> Iterator[Any]:
        """Simple context manager that creates a span outside engine patching."""
        if not self._tracer:
            yield None
            return
        with self._tracer.start_as_current_span(f"sqlsymphony.{operation}") as span:
            yield span


def _is_write(sql: str) -> bool:
    keyword = sql.lstrip().split(" ", 1)[0].upper()
    return keyword in {"INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER"}


__all__ = ["SQLSymphonyTracer"]
