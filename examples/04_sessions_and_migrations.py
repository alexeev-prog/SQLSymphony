"""Legacy session API plus an additive schema migration."""

from __future__ import annotations

import tempfile
from pathlib import Path

from sqlsymphony_orm import CharField, FloatField
from sqlsymphony_orm.migrations import SQLiteMigrationManager
from sqlsymphony_orm.models.session_models import SessionModel, SQLiteSession


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        session = SQLiteSession(root / "session.db")

        class UserV1(SessionModel):
            __tablename__ = "users"
            name = CharField(max_length=80, null=False)

        class UserV2(SessionModel):
            __tablename__ = "users"
            name = CharField(max_length=80, null=False)
            score = FloatField(null=False, default=0.0)

        session.add(UserV1(name="Alice"))
        session.add(UserV1(name="Bob"))
        session.commit()
        print("session rows:", [user.name for user in session.get_all_by_model(UserV1)])

        manager = SQLiteMigrationManager(session, root / "migrations")
        print("before migration:", manager.get_current_table_columns("users"))
        manager.migrate_from_model(UserV1, UserV2, "users")
        print("after migration:", manager.get_current_table_columns("users"))
        print("new field:", session.get_all_by_model(UserV2)[0].score)

        manager.revert_migration()
        print("after revert:", manager.get_current_table_columns("users"))
        session.close()


if __name__ == "__main__":
    main()
