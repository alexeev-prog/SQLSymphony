"""SQLite backup, restore and integrity checks.

These helpers wrap the SQLite ``VACUUM INTO`` / ``PRAGMA integrity_check``
machinery and also work as generic file backup for file-based SQLite
databases.  For WAL mode see :func:`enable_wal` and :func:`wal_checkpoint`.
"""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path

from sqlsymphony_orm.database.engine import Engine
from sqlsymphony_orm.exceptions import ConfigurationError


def _sqlite_file(engine: Engine) -> Path | None:
    if engine.parsed.scheme != "sqlite":
        return None
    database = engine.parsed.database
    if database == ":memory:" or database.startswith("file:"):
        return None
    return Path(database)


def backup_sqlite(engine: Engine, destination: str | Path | None = None) -> Path:
    """Create a consistent backup of a SQLite database.

    Uses ``VACUUM INTO`` when possible (SQLite 3.27+), otherwise falls back to a
    plain file copy.  Returns the backup path.
    """
    database_file = _sqlite_file(engine)
    if database_file is None:
        raise ConfigurationError(
            "backup_sqlite requires a file-backed SQLite database (not :memory: or URI)"
        )
    if destination is None:
        timestamp = datetime.now(tz=UTC).strftime("%Y%m%d_%H%M%S_%f")
        destination = database_file.with_name(f"{database_file.stem}_{timestamp}.bak")
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        engine.execute(f"VACUUM INTO {engine.dialect.literal(str(destination))}")
    except Exception:
        # Older SQLite or a locked DB: copy the file.
        engine.close()
        shutil.copyfile(database_file, destination)
    return destination


def restore_sqlite(engine: Engine, backup: str | Path) -> None:
    """Restore a SQLite database from a backup file.

    The engine is closed and its file replaced by the backup.  The caller must
    recreate tables/state afterwards (or re-connect).
    """
    backup_path = Path(backup)
    if not backup_path.exists():
        raise ConfigurationError(f"Backup file does not exist: {backup_path}")
    database_file = _sqlite_file(engine)
    if database_file is None:
        raise ConfigurationError("restore_sqlite requires a file-backed SQLite database")
    engine.close()
    shutil.copyfile(backup_path, database_file)


def integrity_check(engine: Engine) -> list[str]:
    """Run ``PRAGMA integrity_check`` and return any reported problems."""
    cursor = engine.execute("PRAGMA integrity_check")
    rows = [row[0] for row in cursor.fetchall()]
    return [row for row in rows if row.lower() != "ok"]


def quick_check(engine: Engine) -> bool:
    """Return ``True`` when the database passes the quick integrity check."""
    return not integrity_check(engine)


def enable_wal(engine: Engine, *, synchronous: str = "NORMAL") -> None:
    """Enable WAL journal mode and set ``synchronous`` for durability/crash safety."""
    if engine.parsed.scheme != "sqlite":
        raise ConfigurationError("enable_wal is only supported for SQLite")
    engine.execute("PRAGMA journal_mode = WAL")
    engine.execute(f"PRAGMA synchronous = {synchronous}")


def wal_checkpoint(engine: Engine, *, truncate: bool = True) -> tuple[int, int, int]:
    """Run a WAL checkpoint; returns ``(busy, log, checkpointed)``."""
    mode = "TRUNCATE" if truncate else "PASSIVE"
    cursor = engine.execute(f"PRAGMA wal_checkpoint({mode})")
    row = cursor.fetchone()
    return (int(row[0]), int(row[1]), int(row[2])) if row else (0, 0, 0)


def database_size(engine: Engine) -> int | None:
    """Return the file size in bytes for a file-backed SQLite database."""
    database_file = _sqlite_file(engine)
    if database_file is None or not database_file.exists():
        return None
    return database_file.stat().st_size


__all__ = [
    "backup_sqlite",
    "database_size",
    "enable_wal",
    "integrity_check",
    "quick_check",
    "restore_sqlite",
    "wal_checkpoint",
]
