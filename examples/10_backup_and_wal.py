"""SQLite backups, integrity checks and WAL mode."""

from __future__ import annotations

import tempfile
from pathlib import Path

from sqlsymphony_orm import (
    CharField,
    Model,
    backup_sqlite,
    configure,
    enable_wal,
    integrity_check,
    restore_sqlite,
)
from sqlsymphony_orm.backup import database_size, quick_check, wal_checkpoint


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        engine = configure(f"sqlite:///{root / 'app.db'}")

        class Note(Model):
            title = CharField(max_length=120, null=False)

        Note.create_table()
        Note.objects.bulk_create([Note(title=f"note {index}") for index in range(5)])

        # WAL improves concurrent read/write behaviour on SQLite.
        enable_wal(engine)
        print("journal mode:", engine.execute("PRAGMA journal_mode").fetchone()[0])
        print("checkpoint:", wal_checkpoint(engine))
        print("size (bytes):", database_size(engine))

        # A consistent online backup via VACUUM INTO.
        backup_path = backup_sqlite(engine, root / "app.bak")
        print("backup exists:", backup_path.exists())
        print("integrity:", integrity_check(engine))
        print("quick check:", quick_check(engine))

        # Mutate, then restore the snapshot.
        Note.objects.create(title="after backup")
        print("before restore:", Note.objects.count())
        restore_sqlite(engine, backup_path)
        print("after restore:", Note.objects.count())


if __name__ == "__main__":
    main()
