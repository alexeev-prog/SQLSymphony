from __future__ import annotations

import pytest

from sqlsymphony_orm import (
    CharField,
    CheckConstraint,
    ForeignKey,
    Index,
    IntegerField,
    Model,
    TableOptions,
    UniqueConstraint,
)
from sqlsymphony_orm.database.dialects import MySQLDialect, PostgresDialect, SQLiteDialect
from sqlsymphony_orm.database.schema import (
    SchemaBuilder,
    collect_constraints,
    collect_field_indexes,
)
from sqlsymphony_orm.exceptions import ConfigurationError, QueryError


def test_index_and_constraint_objects() -> None:
    index = Index(fields="name")
    assert index.field_names == ("name",)
    assert index.resolve_name("users") == "idx_users_name"
    assert Index(fields=["a", "b"], unique=True).resolve_name("t") == "uniq_t_a_b"
    assert Index(fields=("a",), name="custom").resolve_name("t") == "custom"
    assert UniqueConstraint(fields="email").resolve_name("users") == "uniq_users_email"
    assert UniqueConstraint(fields=("a",), name="u").resolve_name("t") == "u"
    assert CheckConstraint("value > 0")
    with pytest.raises(ValueError):
        Index(fields=())
    with pytest.raises(ValueError):
        Index(fields=("a", ""))
    with pytest.raises(ValueError):
        UniqueConstraint(fields=())
    with pytest.raises(ValueError):
        CheckConstraint("   ")
    assert TableOptions().mysql_engine == "InnoDB"


def test_schema_sqlite_with_relations_and_indexes(sqlite_engine) -> None:
    class Author(Model):
        name = CharField(max_length=20, null=False, index=True)

        class Meta:
            unique_together = (("name",),)

    class Book(Model):
        title = CharField(max_length=30, null=False)
        author = ForeignKey(Author, related_name="books")

        class Meta:
            indexes = (Index(fields=("title",), unique=True),)
            constraints = (
                CheckConstraint("length(title) > 0", name="title_len"),
                UniqueConstraint(fields=("title",), name="uq_title"),
                Index(fields=("author", "title")),
            )
            ordering = ("title",)

    builder = SchemaBuilder(Book, SQLiteDialect())
    table_sql = builder.create_table_sql()
    assert 'CREATE TABLE IF NOT EXISTS "book"' in table_sql
    assert 'FOREIGN KEY ("author_id")' in table_sql
    assert "ON DELETE CASCADE" in table_sql
    assert 'CONSTRAINT "title_len" CHECK' in table_sql
    assert 'UNIQUE ("title")' in table_sql
    statements = builder.statements()
    assert any("CREATE UNIQUE INDEX" in statement for statement in statements)
    assert any("CREATE INDEX" in statement for statement in statements)
    assert builder.drop_table_sql() == 'DROP TABLE IF EXISTS "book"'

    builder.create(sqlite_engine)
    assert Book.table_exists(sqlite_engine)
    builder.drop(sqlite_engine)
    assert not Book.table_exists(sqlite_engine)


def test_schema_postgres_and_mysql() -> None:
    class Thing(Model):
        name = CharField(max_length=10, null=False)
        value = IntegerField(default=1)

    pg = SchemaBuilder(Thing, PostgresDialect()).create_table_sql()
    assert '"id" SERIAL PRIMARY KEY' in pg
    assert '"name" VARCHAR(10) NOT NULL' in pg
    assert '"value" INTEGER DEFAULT 1' in pg

    my = SchemaBuilder(Thing, MySQLDialect()).create_table_sql()
    assert "`id` INT AUTO_INCREMENT PRIMARY KEY" in my
    assert "ENGINE=InnoDB" in my
    assert "DEFAULT CHARSET=utf8mb4" in my


def test_schema_mysql_inline_indexes(sqlite_engine) -> None:
    class Tag(Model):
        name = CharField(max_length=20, index=True)

        class Meta:
            indexes = (Index(fields=("name",), unique=True),)

    builder = SchemaBuilder(Tag, MySQLDialect())
    sql = builder.create_table_sql()
    assert "KEY `idx_tag_name`" in sql
    assert "UNIQUE KEY `uniq_tag_name`" in sql
    assert builder.index_statements() == []


def test_schema_sqlite_without_rowid_error() -> None:
    class NoRowId(Model):
        name = CharField(max_length=10)

        class Meta:
            without_rowid = True

    with pytest.raises(ConfigurationError):
        SchemaBuilder(NoRowId, SQLiteDialect()).create_table_sql()


def test_schema_empty_model_error() -> None:
    class Empty(Model):
        __abstract__ = True

    with pytest.raises(ConfigurationError):
        SchemaBuilder(Empty, SQLiteDialect()).create_table_sql()


def test_schema_unknown_index_field_error() -> None:
    class BadIndex(Model):
        name = CharField(max_length=10)

        class Meta:
            indexes = (Index(fields=("missing",)),)

    with pytest.raises(QueryError):
        SchemaBuilder(BadIndex, SQLiteDialect()).statements()


def test_schema_unsupported_constraint() -> None:
    with pytest.raises(ConfigurationError):

        class Bad(Model):
            name = CharField(max_length=10)

            class Meta:
                constraints = (object(),)


def test_collect_helpers() -> None:
    class Item(Model):
        name = CharField(max_length=10, index=True)
        code = CharField(max_length=10, unique=True)
        other = CharField(max_length=10, index=True)

        class Meta:
            indexes = (Index(fields=("name",)),)

    indexes = collect_field_indexes(Item)
    assert {(index.field_names, index.unique) for index in indexes} == {
        (("name",), False),
        (("other",), False),
    }
    unique, checks = collect_constraints(
        Item,
        [UniqueConstraint(fields=("code",)), CheckConstraint("1=1"), Index(fields=("name",))],
    )
    assert len(unique) == 1
    assert len(checks) == 1


def test_table_options_extra() -> None:
    class Custom(Model):
        name = CharField(max_length=10)

        class Meta:
            table_options = {
                "mysql_engine": "MyISAM",
                "mysql_charset": "latin1",
                "extra": {"COMMENT": "'custom'"},
            }

    sql = SchemaBuilder(Custom, MySQLDialect()).create_table_sql()
    assert "ENGINE=MyISAM" in sql
    assert "DEFAULT CHARSET=latin1" in sql
    assert "COMMENT='custom'" in sql
