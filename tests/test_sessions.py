from __future__ import annotations

from pathlib import Path

import pytest

from sqlsymphony_orm import CharField, IntegerField, QueryBuilder
from sqlsymphony_orm.models.session_models import MetaSessionModel, SessionModel, SQLiteSession


def make_models():
    class User(SessionModel):
        __tablename__ = "Users"
        name = CharField(max_length=20, null=False)
        cash = IntegerField(default=0)

    class Comment(SessionModel):
        __tablename__ = "Comments"
        text = CharField(max_length=20, null=False)

    return User, Comment


def test_session_crud() -> None:
    session = SQLiteSession(":memory:")
    User, Comment = make_models()
    assert isinstance(User, MetaSessionModel)
    assert issubclass(User, SessionModel)

    user = User(name="John")
    other = User(name="Bob")
    session.add(user)
    session.add(other)
    assert user.pk == 1
    assert other.pk == 2
    assert session.get_all() == [user, other]
    assert len(session) == 2
    assert list(session) == [user, other]
    assert session.manager is not None

    found = session.filter(QueryBuilder().SELECT("*").FROM("Users").WHERE(name="Bob"))
    assert len(found) == 1
    assert found[0] == other
    assert (
        session.filter(QueryBuilder().SELECT("*").FROM("Users").WHERE(name="Bob"), first=True)
        == other
    )
    assert (
        session.filter(QueryBuilder().SELECT("*").FROM("Users").WHERE(name="Nobody"), first=True)
        is None
    )

    session.update(other, name="Anna")
    assert other.name == "Anna"
    assert session.filter(QueryBuilder().SELECT("*").FROM("Users").WHERE(name="Anna"))[0] == other

    session.delete(user)
    assert len(session.get_all()) == 1
    assert session.get_all_by_model(User) == [other]
    session.delete(user)

    comment = Comment(text="hello")
    session.add(comment)
    assert session.get_all_by_model(Comment) == [comment]

    raw = session.execute("SELECT name FROM Users")
    assert raw == [("Anna",)]
    cursor, rows = session.execute("SELECT name FROM Users", get_cursor=True)
    assert rows == [("Anna",)]
    assert cursor.description

    session.commit()
    session.close()
    assert session.execute("SELECT 1") == [(1,)]


def test_session_misc_paths() -> None:
    session = SQLiteSession(":memory:")
    User, _Comment = make_models()
    user = User(name="A")
    session.add(user)
    session.add(user)
    assert len(session.get_all()) == 1

    assert session.get_all_by_model(User) == [user]
    session.drop_table("Users")
    assert session.get_all_by_model(User) == []
    assert session.get_all() == []

    assert session.filter("SELECT 1") == [(1,)]
    assert session.filter("SELECT 1", first=True) == (1,)
    assert session.filter("SELECT 1 WHERE 0", first=True) is None

    class Unknown(SessionModel):
        __tablename__ = "unknown"
        name = CharField(max_length=5)

    session.add(Unknown(name="x"))
    assert session.filter(QueryBuilder().SELECT("*").FROM("unknown"))[0].name == "x"

    session.update(Unknown(name="y"))
    assert session.get_all_by_model(Unknown)[-1].name == "y"

    session.reconnect()
    session.reconnect(":memory:")
    assert session.get_all() == []
    session.commit()
    session.close()


def test_session_file_and_context(tmp_path) -> None:
    database = tmp_path / "session.db"
    session = SQLiteSession(database)
    User, _ = make_models()
    with session as active:
        assert active is session
        active.add(User(name="A"))
    assert database.exists()
    session = SQLiteSession(database)
    tracked = session.get_all_by_model(User)[0]
    session.add(tracked)
    fetched = session.get_all_by_model(User)[0]
    assert fetched.name == "A"
    session.delete(fetched)
    assert session.get_all() == []
    assert session.get_all_by_model(User) == []
    assert session.delete(fetched) is None
    session.delete(User(name="never-saved"))
    with pytest.raises(RuntimeError), session:
        session.add(User(name="B"))
        raise RuntimeError("boom")
    session.close()
    assert isinstance(session.database_file, Path)


def test_session_validation_and_engine_url() -> None:
    session = SQLiteSession(":memory:")
    with pytest.raises(TypeError):
        session.add(object())  # type: ignore[arg-type]
    session.close()
