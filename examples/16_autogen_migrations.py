"""Schema autogeneration: diff a model against the database and migrate.

Equivalent CLI workflow::

    sqlsymphony init --database sqlite:///app.db --project
    sqlsymphony makemigrations models.py
    sqlsymphony migrate
    sqlsymphony inspect
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from sqlsymphony_orm import AutogenMigrations, CharField, IntegerField, Model, configure


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        engine = configure(f"sqlite:///{root / 'app.db'}")

        class User(Model):
            name = CharField(max_length=80, null=False)

        migrations = AutogenMigrations(engine, migrations_dir=root / "migrations")

        # 1. First pass creates the table and writes a migration file.
        path = migrations.write(User)
        print("migration file:", path.name if path else None)
        migrations.apply(path)
        print("rows after create:", User.objects.count())
        print("no-op second pass:", migrations.write(User))

        # 2. Evolve the model: a new nullable column is generated automatically.
        class UserV2(Model):
            __tablename__ = "user"
            name = CharField(max_length=80, null=False)
            score = IntegerField(null=True, default=0)

        path2 = migrations.write(UserV2)
        print("alter migration:", path2.name if path2 else None)
        migrations.apply(path2)
        print("applied migrations:", [item["name"] for item in migrations.status()])

        UserV2.objects.create(name="Alice", score=10)
        print("new column works:", UserV2.objects.get(name="Alice").score)


if __name__ == "__main__":
    main()
