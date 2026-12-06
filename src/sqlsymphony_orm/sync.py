"""Offline-first sync: change tracking, push/pull and conflict resolution.

The design assumes a local SQLite database with a ``sync_log`` metadata table::

    CREATE TABLE sync_log (
        id INTEGER PRIMARY KEY,
        table_name TEXT NOT NULL,
        row_id TEXT NOT NULL,
        op TEXT NOT NULL,            -- 'insert' | 'update' | 'delete'
        version INTEGER NOT NULL,    -- local per-row version
        updated_at TEXT NOT NULL,
        client_id TEXT NOT NULL
    );

Every mutation calls :meth:`SyncEngine.track` which bumps the row version and
appends a log entry.  :meth:`SyncEngine.pull` applies remote changes and
records conflicts in a callback; :meth:`SyncEngine.push` exports local changes
since a remote cursor.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlsymphony_orm.database.engine import Engine
from sqlsymphony_orm.exceptions import SyncError

if TYPE_CHECKING:
    from sqlsymphony_orm.models.orm_models import Model

ConflictHandler = Callable[[str, Any, Any], Any]


def _now() -> str:
    return datetime.now(tz=UTC).isoformat()


class SyncEngine:
    """Bind a local engine to a remote store implementing the ``sync_log`` layout."""

    def __init__(
        self,
        engine: Engine,
        *,
        client_id: str,
        conflict_handler: ConflictHandler | None = None,
    ) -> None:
        self.engine = engine
        self.client_id = client_id
        self.conflict_handler = conflict_handler or self._last_write_wins
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        self.engine.execute(
            "CREATE TABLE IF NOT EXISTS sync_log ("
            "id INTEGER PRIMARY KEY,"
            "table_name TEXT NOT NULL,"
            "row_id TEXT NOT NULL,"
            "op TEXT NOT NULL,"
            "version INTEGER NOT NULL,"
            "updated_at TEXT NOT NULL,"
            "client_id TEXT NOT NULL,"
            "UNIQUE(table_name, row_id)"
            ")"
        )
        self.engine.execute(
            "CREATE INDEX IF NOT EXISTS idx_sync_log_table_row ON sync_log(table_name, row_id)"
        )

    # --- local tracking --------------------------------------------------
    def track(self, model: type[Model], instance: Model, op: str) -> int:
        """Record a local mutation and return the new version."""
        table = model.table_name
        row_id = str(instance.pk)
        existing = self.engine.fetchone(
            "SELECT version FROM sync_log WHERE table_name = ? AND row_id = ?",
            (table, row_id),
        )
        version = (existing[0] if existing else 0) + 1
        self.engine.execute(
            "INSERT INTO sync_log (table_name, row_id, op, version, updated_at, client_id) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(table_name, row_id) DO UPDATE SET "
            "op = excluded.op, version = excluded.version, "
            "updated_at = excluded.updated_at, client_id = excluded.client_id",
            (table, row_id, op, version, _now(), self.client_id),
        )
        return version

    def version_of(self, model: type[Model], pk: Any) -> int:
        row = self.engine.fetchone(
            "SELECT version FROM sync_log WHERE table_name = ? AND row_id = ?",
            (model.table_name, str(pk)),
        )
        return row[0] if row else 0

    # --- push ------------------------------------------------------------
    def push_changes(self, after_version: int = 0) -> list[dict[str, Any]]:
        """Return local mutations newer than ``after_version`` as change dicts."""
        cursor = self.engine.execute(
            "SELECT table_name, row_id, op, version, updated_at, client_id "
            "FROM sync_log WHERE version > ? ORDER BY version",
            (after_version,),
        )
        result = []
        for row in cursor.fetchall():
            result.append(
                {
                    "table": row[0],
                    "row_id": row[1],
                    "op": row[2],
                    "version": row[3],
                    "updated_at": row[4],
                    "client_id": row[5],
                }
            )
        return result

    def push_row(self, model: type[Model], pk: Any) -> dict[str, Any] | None:
        row = self.engine.fetchone(
            "SELECT version, op FROM sync_log WHERE table_name = ? AND row_id = ?",
            (model.table_name, str(pk)),
        )
        if row is None:
            return None
        instance = model.objects.using(self.engine).get(pk=pk)
        return {
            "table": model.table_name,
            "row_id": str(pk),
            "op": row[1],
            "version": row[0],
            "data": instance.to_dict(),
        }

    # --- pull ------------------------------------------------------------
    def pull(
        self, changes: list[dict[str, Any]], models: dict[str, type[Model]]
    ) -> list[dict[str, Any]]:
        """Apply remote ``changes``; return list of detected conflicts.

        Each change must contain ``table``, ``row_id``, ``op``, ``version`` and
        (for insert/update) ``data``.  Conflicts are resolved by the configured
        handler and reported as dicts with ``table``, ``row_id`` and ``ours``/
        ``theirs``.
        """
        conflicts: list[dict[str, Any]] = []
        for change in sorted(changes, key=lambda item: item.get("version", 0)):
            table = change["table"]
            row_id = change["row_id"]
            model = models.get(table)
            if model is None:
                raise SyncError(f"No model registered for table {table!r}")
            local_version = self.version_of(model, row_id)
            remote_version = int(change.get("version", 0))
            op = change.get("op", "update")
            if local_version >= remote_version:
                if local_version > remote_version:
                    conflicts.append(
                        {
                            "table": table,
                            "row_id": row_id,
                            "ours": local_version,
                            "theirs": remote_version,
                        }
                    )
                continue
            if op == "delete":
                model.objects.using(self.engine).filter(pk=row_id).delete()
            else:
                data = change.get("data", {})
                existing = None
                try:
                    existing = model.objects.using(self.engine).get(pk=row_id)
                except Exception:
                    existing = None
                if existing is not None:
                    resolved = self.conflict_handler(table, existing.to_dict(), data)
                    if resolved is not None:
                        for key, value in resolved.items():
                            setattr(existing, key, value)
                        existing.save(engine=self.engine)
                else:
                    kwargs = {key: value for key, value in data.items()}
                    pk_field = model.get_pk_field()
                    kwargs.setdefault(pk_field.name, row_id)
                    model.objects.using(self.engine).create(**kwargs)
            self.engine.execute(
                "INSERT INTO sync_log (table_name, row_id, op, version, updated_at, client_id) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(table_name, row_id) DO UPDATE SET "
                "op = excluded.op, version = excluded.version, "
                "updated_at = excluded.updated_at, client_id = excluded.client_id",
                (
                    table,
                    row_id,
                    f"remote-{op}",
                    remote_version,
                    _now(),
                    change.get("client_id", "remote"),
                ),
            )
        return conflicts

    # --- conflict policies ----------------------------------------------
    @staticmethod
    def _last_write_wins(table: str, ours: Any, theirs: Any) -> Any:
        # Local copy only; real deployments should compare updated_at.
        return theirs

    @staticmethod
    def keep_local(table: str, ours: Any, theirs: Any) -> Any:
        return ours

    @staticmethod
    def keep_remote(table: str, ours: Any, theirs: Any) -> Any:
        return theirs

    # --- export ----------------------------------------------------------
    def export_mutations(self, path: str | Path) -> int:
        """Write all pending changes to a JSON file (useful for transport)."""
        changes = self.push_changes(after_version=0)
        Path(path).write_text(json.dumps(changes, ensure_ascii=False, indent=2), encoding="utf-8")
        return len(changes)


__all__ = ["SyncEngine", "SyncError"]
