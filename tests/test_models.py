from __future__ import annotations

import pytest

from sqlsymphony_orm import (
    CharField,
    DateTimeField,
    FieldNamingError,
    IntegerField,
    Model,
    ModelDoesNotExist,
    ModelHookError,
    ModelRegistry,
    MultipleObjectsReturned,
    PrimaryKeyError,
    QueryError,
    SlugField,
    get_engine,
)
from sqlsymphony_orm.database.engine import dispose_engines
from sqlsymphony_orm.exceptions import ConfigurationError, FieldValidationError, NullableFieldError


def test_model_metadata(sqlite_engine) -> None:
    class UserProfile(Model):
        name = CharField(max_length=20)

        class Meta:
            ordering = ("-name",)
            unique_together = (("name",),)
            table_options = {"mysql_engine": "InnoDB"}

    assert UserProfile.table_name == "user_profile"
    assert UserProfile._model_name == "userprofile"
    assert UserProfile._meta.ordering == ("-name",)
    assert UserProfile._meta.unique_constraints[0].fields == ("name",)
    assert UserProfile.get_pk_field().name == "id"
    assert UserProfile._pk_name == "id"
    assert UserProfile.__tablename__ == "user_profile"

    class Explicit(Model):
        __tablename__ = "custom_table"
        code = CharField(max_length=10, primary_key=True)

    assert Explicit.table_name == "custom_table"
    assert Explicit.get_pk_field().name == "code"
    assert Explicit.objects.model is Explicit

    class MetaTable(Model):
        name = CharField(max_length=10)

        class Meta:
            table_name = "meta_table"
            ordering = "-name"

    assert MetaTable._meta.ordering == ("-name",)

    class SingleUnique(Model):
        name = CharField(max_length=10)
        code = CharField(max_length=10)

        class Meta:
            unique_together = ("name", "code")

    assert SingleUnique._meta.unique_constraints[0].fields == ("name", "code")

    class StringUnique(Model):
        name = CharField(max_length=10)

        class Meta:
            unique_together = "name"

    assert StringUnique._meta.unique_constraints[0].fields == ("name",)

    assert MetaTable.table_name == "meta_table"

    with pytest.raises(PrimaryKeyError):

        class TwoPk(Model):
            a = IntegerField(primary_key=True)
            b = IntegerField(primary_key=True)

    with pytest.raises(PrimaryKeyError):

        class NoPk(Model):
            id = 5
            name = CharField(max_length=10)

    with pytest.raises(FieldNamingError):

        class BadName(Model):
            fields = CharField(max_length=10)


def test_field_inheritance() -> None:
    class Base(Model):
        __abstract__ = True
        name = CharField(max_length=20)

    class Child(Base):
        value = IntegerField(default=1)

    assert list(Child._original_fields) == ["name", "value", "id"]
    assert Child._original_fields["name"] is not Base._original_fields["name"]
    assert Base._original_fields["name"].model is Base
    assert Child._original_fields["name"].model is Child


def test_model_init_and_values(sqlite_engine) -> None:
    class Item(Model):
        name = CharField(max_length=20, null=False)
        count = IntegerField(default=2)
        slug = SlugField(populate_from="name")
        created = DateTimeField(auto_now_add=True)

    item = Item(name="Hello World")
    assert item.count == 2
    assert item.slug == "hello-world"
    assert item.created is not None
    assert item.pk is None
    assert item._primary_key["field_name"] == "id"
    assert item.fields["name"] == "Hello World"
    assert item.to_dict()["name"] == "Hello World"
    assert "Item" in repr(item)
    assert "Item" in str(item)
    assert item.unique_id
    assert item.get_audit_history() == []

    class Slugged(Model):
        title = CharField(max_length=20, null=False)
        slug = SlugField(max_length=40, null=False, populate_from="title")

    slugged = Slugged(title="Hello World")
    assert slugged.slug == "hello-world"

    with pytest.raises(NullableFieldError):
        Item()
    with pytest.raises(TypeError):
        Item(name="x", unknown=1)
    assert Item(name=123).name == "123"
    with pytest.raises(FieldValidationError):
        Item(name="x" * 21)
    with pytest.raises(FieldValidationError):
        Item(name="x", count="bad")


def test_model_equality_hashing() -> None:
    class Simple(Model):
        name = CharField(max_length=10)

    first = Simple(name="a")
    first.__dict__["id"] = 1
    second = Simple(name="b")
    second.__dict__["id"] = 1
    third = Simple(name="c")
    third.__dict__["id"] = 2
    assert first == second
    assert first != third
    assert first != object()
    assert hash(first) == hash(second)
    assert len({first, second}) == 1
    empty_first = Simple(name="x")
    empty_second = Simple(name="x")
    assert empty_first == empty_first
    assert empty_first != empty_second
    assert hash(empty_first) != hash(empty_second)


def test_model_crud_and_audit(sqlite_engine) -> None:
    class Item(Model):
        name = CharField(max_length=20, null=False)
        count = IntegerField(default=0)

    Item.create_table()
    item = Item(name="a")
    item.save()
    assert item.pk == 1
    assert item._persisted
    assert Item.objects.count() == 1

    item.update(name="b", count=1)
    assert item.name == "b"
    assert item.count == 1
    history = item.get_audit_history()
    assert len(history) == 2

    item.refresh()
    assert item.name == "b"
    assert item.count == 1

    item.update()
    with pytest.raises(QueryError):
        item.update(pk=2)
    with pytest.raises(QueryError):
        item.update(missing=1)

    item.delete()
    assert Item.objects.count() == 0
    assert not item._persisted
    assert item.get_audit_history()[-1].new_value == "<DELETED>"
    item.rollback_last_action()
    assert Item.objects.count() == 1
    assert item.pk == 1
    item.rollback_last_action()

    item.commit()


def test_model_save_update_without_persist_and_delete_by_field(sqlite_engine) -> None:
    class Item(Model):
        name = CharField(max_length=20, null=False)

    item = Item(name="a")
    item.update(name="b")
    assert item.pk == 1
    assert item.name == "b"

    item.delete("name", "b")
    assert Item.objects.count() == 0

    item = Item(name="c")
    item.save()
    item.delete(field_name="name", field_value="c")
    assert Item.objects.count() == 0


def test_model_ignore_and_timestamps(sqlite_engine) -> None:
    class Item(Model):
        name = CharField(max_length=20, null=False, unique=True)
        updated = DateTimeField(auto_now=True)

    first = Item(name="x")
    first.save()
    assert first.updated is not None
    duplicate = Item(name="x")
    duplicate.save(True)
    assert Item.objects.count() == 1
    first.update(name="y")
    assert first.updated is not None


def test_model_hooks(sqlite_engine) -> None:
    class Item(Model):
        name = CharField(max_length=20)

    events: list[str] = []
    item = Item(name="a")
    assert item.hooks is item._hooks
    item.add_hook("save", lambda: events.append("before"))
    item.add_hook("after_save", lambda: events.append("after"))
    item.add_hook("update", lambda: events.append("before_update"))
    item.add_hook("after_update", lambda: events.append("after_update"))
    item.add_hook("delete", lambda: events.append("before_delete"))
    item.add_hook("after_delete", lambda: events.append("after_delete"))
    item.save()
    item.update(name="b")
    item.delete()
    assert events == [
        "before",
        "after",
        "before_update",
        "after_update",
        "before_delete",
        "after_delete",
    ]

    with pytest.raises(ModelHookError):
        item.add_hook("nope", lambda: None)

    item = Item(name="c")
    item.add_hook("save", lambda: 1 / 0)
    with pytest.raises(ModelHookError):
        item.save()


def test_model_engine_resolution(sqlite_engine, tmp_path) -> None:
    class Default(Model):
        name = CharField(max_length=10)

    assert Default.get_engine() is sqlite_engine
    assert Default.get_engine(sqlite_engine) is sqlite_engine

    class Bound(Model):
        __database__ = sqlite_engine
        name = CharField(max_length=10)

    assert Bound.get_engine() is sqlite_engine

    class PathBound(Model):
        __database__ = str(tmp_path / "path.db")
        name = CharField(max_length=10)

    assert PathBound.get_engine().parsed.database == str(tmp_path / "path.db")

    dispose_engines()
    with pytest.raises(ConfigurationError):
        Default.get_engine()
    get_engine("sqlite:///:memory:")


def test_non_auto_primary_key_required(sqlite_engine) -> None:
    class Code(Model):
        code = CharField(max_length=10, primary_key=True)

    with pytest.raises(PrimaryKeyError):
        Code().save()


def test_model_table_helpers(sqlite_engine) -> None:
    class Item(Model):
        name = CharField(max_length=10)

    assert not Item.table_exists()
    Item.create_table()
    assert Item.table_exists()
    item = Item(name="x")
    assert item.get_formatted_sql_fields()["id"] == "INTEGER PRIMARY KEY"
    assert "id" not in item.get_formatted_sql_fields(skip_primary_key=True)
    assert Item._class_get_formatted_sql_fields()["name"] == "VARCHAR(10)"
    assert "id" not in Item._class_get_formatted_sql_fields(skip_primary_key=True)
    item.view_table_info()
    Item.drop_table()
    assert not Item.table_exists()

    class Abstract(Model):
        __abstract__ = True

    Abstract.create_table()
    Abstract.drop_table()
    with pytest.raises(PrimaryKeyError):
        Abstract.get_pk_field()


def test_model_refresh_errors(sqlite_engine) -> None:
    class Item(Model):
        name = CharField(max_length=10)

    item = Item(name="a")
    with pytest.raises(ConfigurationError):
        item.refresh()
    item.save()
    item.delete()
    with pytest.raises(ModelDoesNotExist):
        item.refresh()


def test_manager_queryset_api(sqlite_engine) -> None:
    class Item(Model):
        name = CharField(max_length=20, null=False)
        count = IntegerField(default=0)

    Item.objects.create(name="a", count=1)
    Item.objects.create(name="b", count=2)
    Item.objects.create(name="b", count=3)
    assert len(Item.objects.all()) == 3
    assert Item.objects.filter(name="b").count() == 2
    assert Item.objects.filter(name="missing").first() is None
    assert Item.objects.filter(name="a", first=True).count == 1
    assert Item.objects.filter(True, name="a").count == 1
    assert Item.objects.exclude(name="a").count() == 2
    assert Item.objects.get(name="a").count == 1
    assert Item.objects.first().name == "a"
    assert Item.objects.last().name == "b"
    assert Item.objects.order_by("-count").first().count == 3
    assert Item.objects.exists()
    assert len(Item.objects.fetch()) == 3
    assert Item.objects.values("name")[0]["name"] == "a"
    assert Item.objects.values_list("name", flat=True)[0] == "a"
    assert Item.objects.all().values("pk")[0]["pk"] == 1
    with pytest.raises(QueryError):
        Item.objects.values("missing")
    with pytest.raises(QueryError):
        Item.objects.values_list("name", "count", flat=True)

    queryset = Item.objects.filter(name="b")
    assert queryset.limit(1).count() == 1
    assert queryset.offset(1).count() == 1
    assert queryset.using(sqlite_engine).count() == 2
    assert bool(queryset)
    assert len(queryset) == 2
    assert list(queryset)[0].name == "b"
    assert queryset[0].name == "b"
    assert isinstance(queryset[0:1], list)

    with pytest.raises(ModelDoesNotExist):
        Item.objects.get(name="missing")
    with pytest.raises(MultipleObjectsReturned):
        Item.objects.get(name="b")

    assert Item.objects.update(count=10) == 3
    assert Item.objects.filter(name="a").update(count=1) == 1
    assert Item.objects.update() == 0
    with pytest.raises(QueryError):
        Item.objects.update(pk=1)
    with pytest.raises(QueryError):
        Item.objects.update(missing=1)
    assert Item.objects.delete() == 3
    assert Item.objects.count() == 0


def test_manager_legacy_facade(sqlite_engine) -> None:
    class Item(Model):
        name = CharField(max_length=20, null=False)

    Item.objects.create_table("legacy", {"id": "INTEGER PRIMARY KEY", "name": "TEXT"})
    Item.objects.insert(
        "legacy",
        {"id": "INTEGER PRIMARY KEY", "name": "TEXT"},
        1,
        Item(name="a"),
    )
    rows = Item.objects.execute("SELECT name FROM legacy")
    assert rows == [("a",)]
    cursor, fetched = Item.objects.execute("SELECT name FROM legacy", get_cursor=True)
    assert fetched == [("a",)]
    assert cursor.description
    Item.objects.update("legacy", "name", "a", "b")
    assert Item.objects.execute("SELECT name FROM legacy") == [("b",)]
    Item.objects.delete("legacy", "name", "b")
    assert Item.objects.execute("SELECT name FROM legacy") == []
    Item.objects.drop_table("legacy")
    Item.objects.commit()
    Item.objects.close_connection()

    Item.create_table()
    Item.objects.create(name="x")
    Item.objects.close_connection()


def test_model_registry(sqlite_engine) -> None:
    class A(Model):
        name = CharField(max_length=10)

    class B(Model):
        name = CharField(max_length=10)

    assert ModelRegistry.get("A") is A
    assert ModelRegistry.get("a") is A
    assert ModelRegistry.get("missing") is None
    assert set(ModelRegistry.all()) == {A, B}
    ModelRegistry.clear()
    assert ModelRegistry.all() == ()
