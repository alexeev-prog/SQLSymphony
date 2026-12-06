from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from sqlsymphony_orm.utils.auditing import (
    AuditEntry,
    AuditManager,
    BasicChangeObserver,
    ChangeObserver,
    InMemoryAuditStorage,
)


class RecordingObserver(ChangeObserver):
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def on_change(self, audit_entry: AuditEntry) -> None:
        self.entries.append(audit_entry)


def test_storage() -> None:
    storage = InMemoryAuditStorage()
    first = AuditEntry("m", "t", 1, "name", "a", "b", datetime.now(tz=UTC))
    second = AuditEntry("m", "t", 1, "name", "b", "c", first.timestamp + timedelta(seconds=1))
    storage.save_audit_entry(first)
    storage.save_audit_entry(second)
    assert storage.get_audit_history("m", "t", 1) == [first, second]
    assert storage.get_audit_history("m", "t", 2) == []
    assert storage.revert_changes("m", "t", 1, "name", first.timestamp) == ("a", "b")
    assert storage.revert_changes("m", "t", 1, "name", second.timestamp) == ("b", "c")
    assert storage.revert_changes("m", "t", 1, "missing", second.timestamp) == (None, None)
    storage.clear()
    assert storage.audit_entries == []


def test_manager_and_observers() -> None:
    storage = InMemoryAuditStorage()
    manager = AuditManager(storage)
    observer = RecordingObserver()
    manager.attach(observer)
    manager.attach(BasicChangeObserver())
    entry = manager.track_changes("m", "t", 1, "name", "a", "b")
    assert entry.timestamp.tzinfo is not None
    assert observer.entries == [entry]
    assert manager.get_audit_history("m", "t", 1) == [entry]

    old, new = manager.revert_changes("m", "t", 1, "name", entry.timestamp)
    assert (old, new) == ("a", "b")
    assert len(manager.get_audit_history("m", "t", 1)) == 2

    manager.detach(observer)
    manager.track_changes("m", "t", 1, "name", "b", "c")
    assert len(observer.entries) == 2


def test_observer_abstract() -> None:
    with pytest.raises(TypeError):
        ChangeObserver()  # type: ignore[abstract]
