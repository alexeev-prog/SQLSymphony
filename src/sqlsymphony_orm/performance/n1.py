"""N+1 query detection.

The detector wraps an engine's ``fetchall``/``fetchone`` and watches for
repeated single-row queries against the same table within one "unit of work"
(a context manager or an explicit window).  When the pattern is detected it
emits an :class:`N1Warning` and suggests ``select_related``.
"""

from __future__ import annotations

import threading
import time
import warnings
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, cast

from sqlsymphony_orm.database.engine import Engine


class N1Warning(UserWarning):
    """Emitted when repeated single-row queries are detected."""


@dataclass
class N1Event:
    table: str
    count: int = 0
    first_seen: float = field(default_factory=time.monotonic)
    last_seen: float = field(default_factory=time.monotonic)


class N1Detector:
    """Track per-table query counts and emit warnings on N+1 patterns.

    Usage::

        detector = N1Detector()
        with detector.observe(engine):
            for user in User.objects.all():
                print(user.profile.bio)   # repeated single-row fetch

    Warnings fire only after ``min_queries`` repeated lookups on the same
    table within one window.
    """

    def __init__(self, *, min_queries: int = 5, window_seconds: float = 5.0) -> None:
        self.min_queries = min_queries
        self.window_seconds = window_seconds
        self._stats: defaultdict[str, N1Event] = defaultdict(lambda: N1Event(table=""))
        self._lock = threading.Lock()
        self._active = 0
        self._original: tuple[Any, ...] | None = None
        self._engine: Engine | None = None

    # --- observation -----------------------------------------------------
    def __enter__(self) -> N1Detector:
        self.reset()
        self._active += 1
        if self._active == 1:
            self._engine = _default_engine()
            self._patch(self._engine)
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self._active -= 1
        if self._active == 0:
            if self._engine is not None:
                self._unpatch(self._engine)
            self._engine = None
            self._report()
        return None

    def observe(self, engine: Engine) -> _Observe:
        """Context manager that observes a specific engine."""
        return _Observe(self, engine)

    def reset(self) -> None:
        with self._lock:
            self._stats.clear()

    # --- bookkeeping -----------------------------------------------------
    def note_table(self, sql: str) -> None:
        if not sql:
            return
        table = _extract_table(sql)
        if table is None:
            return
        now = time.monotonic()
        with self._lock:
            event = self._stats[table]
            event.count += 1
            event.last_seen = now

    def _report(self) -> None:
        with self._lock:
            items = [(table, event.count) for table, event in self._stats.items()]
        for table, count in items:
            if count >= self.min_queries:
                warnings.warn(
                    f"N+1 detected: {count} SELECTs against table "
                    f"'{table}'. Consider select_related()/prefetch.",
                    N1Warning,
                    stacklevel=2,
                )

    # --- engine patching ------------------------------------------------
    def _patch(self, engine: Engine) -> None:
        original_fetchall = engine.fetchall
        original_fetchone = engine.fetchone
        self._original = (original_fetchall, original_fetchone)
        engine.fetchall = self._wrap_fetchall(original_fetchall)  # type: ignore[method-assign]
        engine.fetchone = self._wrap_fetchone(original_fetchone)  # type: ignore[method-assign]

    def _unpatch(self, engine: Engine) -> None:
        if self._original is not None:
            engine.fetchall, engine.fetchone = self._original  # type: ignore[method-assign]

    def _wrap_fetchall(self, original: Any) -> Any:
        def wrapper(sql: str, params: Any = ()) -> list[Any]:
            self.note_table(sql)
            return cast("list[Any]", original(sql, params))

        return wrapper

    def _wrap_fetchone(self, original: Any) -> Any:
        def wrapper(sql: str, params: Any = ()) -> Any:
            self.note_table(sql)
            return original(sql, params)

        return wrapper


class _Observe:
    """Context manager returned by :meth:`N1Detector.observe`."""

    def __init__(self, detector: N1Detector, engine: Engine) -> None:
        self.detector = detector
        self.engine = engine

    def __enter__(self) -> N1Detector:
        self.detector.reset()
        self.detector._active += 1
        if self.detector._active == 1:
            self.detector._engine = self.engine
            self.detector._patch(self.engine)
        return self.detector

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.detector._active -= 1
        if self.detector._active == 0:
            if self.detector._engine is not None:
                self.detector._unpatch(self.detector._engine)
            self.detector._engine = None
            self.detector._report()
        return None


def _default_engine() -> Engine:
    from sqlsymphony_orm.database.engine import get_default_engine

    return get_default_engine()


def _extract_table(sql: str) -> str | None:
    """Heuristically extract the FROM table from a SELECT statement."""
    upper = sql.lstrip().upper()
    if not upper.startswith("SELECT"):
        return None
    import re

    match = re.search(r"\bFROM\s+[\"\w\.]+", upper)
    if not match:
        return None
    table = match.group(0).split()[-1]
    return table.strip('"`')


__all__ = ["N1Detector", "N1Warning"]
