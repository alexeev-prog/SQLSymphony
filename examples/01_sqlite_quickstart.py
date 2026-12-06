"""SQLite quickstart: models, indexes, CRUD, queries and transactions."""

from __future__ import annotations

import tempfile
from pathlib import Path

from sqlsymphony_orm import (
    CharField,
    CheckConstraint,
    DateTimeField,
    Index,
    IntegerField,
    Model,
    configure,
)


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        database = Path(directory) / "quickstart.db"
        engine = configure(f"sqlite:///{database}")

        class User(Model):
            name = CharField(max_length=80, null=False, index=True)
            email = CharField(max_length=120, null=False, unique=True)
            age = IntegerField(default=0)
            created_at = DateTimeField(auto_now_add=True)

            class Meta:
                ordering = ("name",)
                indexes = (Index(fields=("age",)),)
                constraints = (CheckConstraint("age >= 0", name="user_age_non_negative"),)

        User.create_table()

        alice = User.objects.create(name="Alice", email="alice@example.com", age=31)
        bob = User.objects.create(name="Bob", email="bob@example.com", age=24)
        User.objects.bulk_create(
            [
                User(name="Carol", email="carol@example.com", age=41),
                User(name="Dave", email="dave@example.com", age=19),
            ]
        )

        print("created:", User.objects.count())
        print(
            "adults:",
            User.objects.filter(age__gte=18).order_by("-age").values_list("name", flat=True),
        )
        print(
            "search:",
            User.objects.filter(name__icontains="a").values_list("name", flat=True),
        )
        print("first:", User.objects.get(email="alice@example.com"))

        alice.update(age=32)
        alice.refresh()
        print("updated age:", alice.age)

        try:
            with engine.transaction():
                User.objects.create(name="Rolled back", email="rollback@example.com")
                raise RuntimeError("demonstrate rollback")
        except RuntimeError:
            pass
        print("after rollback:", User.objects.count())

        bob.delete()
        print("after delete:", User.objects.count())
        print("database file exists:", database.exists())

        engine.close()


if __name__ == "__main__":
    main()
