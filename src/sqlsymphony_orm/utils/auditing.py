"""Change auditing with an observer and pluggable storage."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from loguru import logger


class ChangeObserver(ABC):
    """Observer notified about every audit entry."""

    @abstractmethod
    def on_change(self, audit_entry: AuditEntry) -> None:
        raise NotImplementedError


class BasicChangeObserver(ChangeObserver):
    """Write audit entries to the library logger."""

    def on_change(self, audit_entry: AuditEntry) -> None:
        logger.debug(
            f"{audit_entry.timestamp} "
            f"[{audit_entry.model_name} {audit_entry.table_name} {audit_entry.object_id}] "
            f"{audit_entry.field_name}: {audit_entry.old_value} -> {audit_entry.new_value}"
        )


@dataclass(slots=True)
class AuditEntry:
    """One recorded field change."""

    model_name: str
    table_name: str
    object_id: str | int
    field_name: str
    old_value: Any
    new_value: Any
    timestamp: datetime


class AuditSubject(ABC):
    """Subject side of the observer pattern."""

    @abstractmethod
    def attach(self, observer: ChangeObserver) -> None:
        raise NotImplementedError

    @abstractmethod
    def detach(self, observer: ChangeObserver) -> None:
        raise NotImplementedError

    @abstractmethod
    def notify_observers(self, audit_entry: AuditEntry) -> None:
        raise NotImplementedError


class AuditStorage(ABC):
    """Persistence contract for audit entries."""

    @abstractmethod
    def save_audit_entry(self, audit_entry: AuditEntry) -> None:
        raise NotImplementedError

    @abstractmethod
    def get_audit_history(
        self,
        model_name: str,
        table_name: str,
        object_id: str | int,
    ) -> list[AuditEntry]:
        raise NotImplementedError

    @abstractmethod
    def revert_changes(
        self,
        model_name: str,
        table_name: str,
        object_id: str | int,
        field_name: str,
        timestamp: datetime,
    ) -> tuple[Any, Any]:
        raise NotImplementedError


class InMemoryAuditStorage(AuditStorage):
    """List-backed audit storage, ideal for tests and short-lived processes."""

    def __init__(self) -> None:
        self.audit_entries: list[AuditEntry] = []

    def save_audit_entry(self, audit_entry: AuditEntry) -> None:
        self.audit_entries.append(audit_entry)

    def get_audit_history(
        self,
        model_name: str,
        table_name: str,
        object_id: str | int,
    ) -> list[AuditEntry]:
        return [
            entry
            for entry in self.audit_entries
            if entry.model_name == model_name
            and entry.object_id == object_id
            and entry.table_name == table_name
        ]

    def revert_changes(
        self,
        model_name: str,
        table_name: str,
        object_id: str | int,
        field_name: str,
        timestamp: datetime,
    ) -> tuple[Any, Any]:
        relevant = [
            entry
            for entry in self.audit_entries
            if entry.model_name == model_name
            and entry.table_name == table_name
            and entry.object_id == object_id
            and entry.field_name == field_name
            and entry.timestamp <= timestamp
        ]
        if not relevant:
            return None, None
        latest = max(relevant, key=lambda entry: entry.timestamp)
        return latest.old_value, latest.new_value

    def clear(self) -> None:
        self.audit_entries.clear()


class AuditManager(AuditSubject):
    """Coordinates storage and observers."""

    def __init__(self, audit_storage: AuditStorage) -> None:
        self.audit_storage = audit_storage
        self.observers: list[ChangeObserver] = []

    def attach(self, observer: ChangeObserver) -> None:
        self.observers.append(observer)

    def detach(self, observer: ChangeObserver) -> None:
        self.observers.remove(observer)

    def notify_observers(self, audit_entry: AuditEntry) -> None:
        for observer in self.observers:
            observer.on_change(audit_entry)

    def track_changes(
        self,
        model_name: str,
        table_name: str,
        object_id: str | int,
        field_name: str,
        old_value: Any,
        new_value: Any,
    ) -> AuditEntry:
        entry = AuditEntry(
            model_name=model_name,
            table_name=table_name,
            object_id=object_id,
            field_name=field_name,
            old_value=old_value,
            new_value=new_value,
            timestamp=datetime.now(tz=UTC),
        )
        self.audit_storage.save_audit_entry(entry)
        self.notify_observers(entry)
        return entry

    def get_audit_history(
        self,
        model_name: str,
        table_name: str,
        object_id: str | int,
    ) -> list[AuditEntry]:
        return self.audit_storage.get_audit_history(model_name, table_name, object_id)

    def revert_changes(
        self,
        model_name: str,
        table_name: str,
        object_id: str | int,
        field_name: str,
        timestamp: datetime,
    ) -> tuple[Any, Any]:
        old_value, new_value = self.audit_storage.revert_changes(
            model_name, table_name, object_id, field_name, timestamp
        )
        self.track_changes(
            model_name,
            table_name,
            object_id,
            field_name,
            new_value,
            f"<REVERTED {old_value}>",
        )
        return old_value, new_value


__all__ = [
    "AuditEntry",
    "AuditManager",
    "AuditStorage",
    "AuditSubject",
    "BasicChangeObserver",
    "ChangeObserver",
    "InMemoryAuditStorage",
]
