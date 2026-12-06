"""Offline-first sync: track local writes, push changes, pull remote edits."""

from __future__ import annotations

import tempfile
from pathlib import Path

from sqlsymphony_orm import CharField, IntegerField, Model, SyncEngine, configure
from sqlsymphony_orm.database.engine import Engine


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        configure(f"sqlite:///{root / 'device-a.db'}")

        class Note(Model):
            title = CharField(max_length=120, null=False)
            revisions = IntegerField(default=0)

        Note.create_table()

        sync = SyncEngine(configure(f"sqlite:///{root / 'device-a.db'}"), client_id="device-a")

        # 1. Record local mutations.
        first = Note.objects.create(title="buy milk")
        sync.track(Note, first, "insert")
        first.title = "buy oat milk"
        first.save()
        sync.track(Note, first, "update")

        # 2. Changes waiting to be pushed to the server.
        pending = sync.push_changes()
        print("pending changes:", [(change["row_id"], change["op"]) for change in pending])

        # 3. Export them for transport.
        payload = root / "mutations.json"
        print("exported:", sync.export_mutations(payload))

        # 4. Apply a remote, newer edit (last-write-wins by default).
        remote = [
            {
                "table": Note.table_name,
                "row_id": str(first.pk),
                "op": "update",
                "version": 5,
                "data": {"title": "buy soy milk", "revisions": 1},
            }
        ]
        conflicts = sync.pull(remote, {Note.table_name: Note})
        print("conflicts:", conflicts)
        print("after pull:", Note.objects.get(pk=first.pk).title)

        # 5. Keep-local policy reports the disagreement instead of overwriting.
        keep_local_sync = SyncEngine(
            Engine(f"sqlite:///{root / 'device-b.db'}"),
            client_id="device-b",
            conflict_handler=SyncEngine.keep_local,
        )
        print("policy:", keep_local_sync.conflict_handler.__name__)

        # 6. Deletions propagate the same way.
        deleted = Note.objects.create(title="temp")
        sync.track(Note, deleted, "insert")
        sync.pull(
            [
                {
                    "table": Note.table_name,
                    "row_id": str(deleted.pk),
                    "op": "delete",
                    "version": 99,
                }
            ],
            {Note.table_name: Note},
        )
        print("temp rows left:", Note.objects.filter(pk=deleted.pk).count())


if __name__ == "__main__":
    main()
