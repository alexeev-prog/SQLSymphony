from __future__ import annotations

import uuid
from datetime import date, datetime, time
from decimal import Decimal

import pytest

from sqlsymphony_orm import (
    BigIntegerField,
    BinaryField,
    CharField,
    DateTimeField,
    DecimalField,
    ForeignKey,
    Model,
    SmallIntegerField,
)
from sqlsymphony_orm.database.dialects import (
    Dialect,
    MySQLDialect,
    PostgresDialect,
    SQLiteDialect,
    get_dialect,
)
from sqlsymphony_orm.datatypes.indexes import Index, TableOptions
from sqlsymphony_orm.exceptions import ConfigurationError


def test_quote_and_literal() -> None:
    dialect = Dialect()
    assert dialect.quote('a"b') == '"a""b"'
    assert dialect.quote_qualified("schema.table") == '"schema"."table"'
    assert dialect.quote_qualified("*") == "*"
    assert dialect.quote_qualified("schema.*") == '"schema".*'
    assert dialect.literal(None) == "NULL"
    assert dialect.literal(True) == "TRUE"
    assert dialect.literal(False) == "FALSE"
    assert dialect.literal(1) == "1"
    assert dialect.literal(1.5) == "1.5"
    assert dialect.literal(Decimal("1.20")) == "1.20"
    assert dialect.literal("O'Reilly") == "'O''Reilly'"
    assert dialect.literal(datetime(2024, 1, 2, 3, 4, 5)) == "'2024-01-02 03:04:05'"
    assert dialect.literal(date(2024, 1, 2)) == "'2024-01-02'"
    assert dialect.literal(time(3, 4, 5)) == "'03:04:05'"
    assert dialect.literal(b"\x01\x02") == "X'0102'"
    value = uuid.uuid4()
    assert dialect.literal(value) == f"'{value}'"
    assert dialect.literal({"a": 1}) == "'{\"a\": 1}'"
    assert dialect.literal({"a": object()}).startswith('\'{"a": "<object object at')
    assert dialect.literal(object()).startswith("'<object object at")

    assert SQLiteDialect().literal(True) == "1"
    assert SQLiteDialect().literal(False) == "0"
    assert MySQLDialect().literal(True) == "1"
    assert PostgresDialect().literal(True) == "TRUE"


def test_adapt_and_params() -> None:
    dialect = Dialect()
    assert dialect.adapt(True) == 1
    assert dialect.adapt({"a": 1}) == '{"a": 1}'
    assert dialect.adapt([1, 2]) == "[1, 2]"
    value = uuid.uuid4()
    assert dialect.adapt(value) == str(value)
    assert dialect.adapt("x") == "x"
    assert dialect.adapt_params({"a": True}) == {"a": 1}
    assert dialect.adapt_params([True, {"a": 1}]) == (1, '{"a": 1}')
    assert dialect.adapt_params(True) == 1

    sqlite = SQLiteDialect()
    now = datetime(2024, 1, 2, 3, 4, 5)
    assert sqlite.adapt(now) == "2024-01-02 03:04:05"
    assert sqlite.adapt(date(2024, 1, 2)) == "2024-01-02"
    assert sqlite.adapt(time(3, 4, 5)) == "03:04:05"
    assert sqlite.adapt(Decimal("1.20")) == "1.20"
    assert sqlite.adapt(value) == value.hex
    assert sqlite.adapt(True) == 1
    assert sqlite.adapt({"a": 1}) == '{"a": 1}'
    assert sqlite.adapt("x") == "x"

    mysql = MySQLDialect()
    assert mysql.adapt(True) == 1
    assert mysql.adapt(value) == str(value)
    assert mysql.adapt({"a": 1}) == '{"a": 1}'
    assert mysql.adapt(Decimal("1.2")) == Decimal("1.2")


def test_types_and_columns() -> None:
    class Author(Model):
        name = CharField(max_length=10)

    class Post(Model):
        title = CharField(max_length=20, null=False)
        amount = DecimalField(max_digits=8, decimal_places=3)
        author = ForeignKey(Author)
        created = DateTimeField(default=datetime(2024, 1, 2, 3, 4, 5))

    sqlite = SQLiteDialect()
    assert sqlite.type_for(Post._original_fields["title"]) == "VARCHAR(20)"
    assert sqlite.type_for(Post._original_fields["amount"]) == "NUMERIC"
    assert sqlite.type_for(Post._original_fields["author"]) == "INTEGER"
    assert sqlite.type_for(Post._original_fields["id"]) == "INTEGER"

    pg = PostgresDialect()
    assert pg.type_for(Post._original_fields["amount"]) == "NUMERIC(8, 3)"
    assert pg.type_for(Post._original_fields["id"]) == "SERIAL"
    assert PostgresDialect().type_for(BigIntegerField(primary_key=True)) == "BIGSERIAL"
    assert PostgresDialect().type_for(SmallIntegerField(primary_key=True)) == "SMALLSERIAL"

    mysql = MySQLDialect()
    assert mysql.type_for(Post._original_fields["amount"]) == "DECIMAL(8, 3)"
    assert mysql.type_for(Post._original_fields["id"]) == "INT"
    assert MySQLDialect().type_for(BigIntegerField(primary_key=True)) == "BIGINT"
    assert MySQLDialect().type_for(SmallIntegerField(primary_key=True)) == "SMALLINT"

    sqlite_col = sqlite.column_sql(Post._original_fields["id"])
    assert sqlite_col == '"id" INTEGER PRIMARY KEY AUTOINCREMENT'
    pg_col = pg.column_sql(Post._original_fields["id"])
    assert pg_col == '"id" SERIAL PRIMARY KEY'
    mysql_col = mysql.column_sql(Post._original_fields["id"])
    assert mysql_col == "`id` INT AUTO_INCREMENT PRIMARY KEY"
    assert sqlite.column_sql(Post._original_fields["title"]) == '"title" VARCHAR(20) NOT NULL'
    assert "DEFAULT '2024-01-02 03:04:05'" in sqlite.column_sql(Post._original_fields["created"])

    plain_pk = CharField(max_length=10, primary_key=True)
    assert sqlite.column_sql(plain_pk).endswith("PRIMARY KEY")

    from sqlsymphony_orm import TextField

    text_default = TextField(default="hello")
    assert "DEFAULT 'hello'" in sqlite.column_sql(text_default)
    assert "DEFAULT" not in mysql.column_sql(text_default)
    assert "DEFAULT" not in mysql.column_sql(BinaryField(default=b"x"))


def test_dml_and_limits() -> None:
    assert Dialect().insert_sql("t", ["a", "b"]) == 'INSERT INTO "t" ("a", "b") VALUES (?, ?)'
    assert Dialect().insert_sql("t", ["a"], ignore=True).startswith("INSERT OR IGNORE")
    assert SQLiteDialect().insert_sql("t", ["a"], ignore=True).startswith("INSERT OR IGNORE")
    assert MySQLDialect().insert_sql("t", ["a"], ignore=True).startswith("INSERT IGNORE")
    assert PostgresDialect().insert_sql("t", ["a"], ignore=True).startswith("INSERT INTO")
    assert PostgresDialect().returning_clause("id") == ' RETURNING "id"'
    assert MySQLDialect().returning_clause("id") == ""
    assert Dialect().returning_clause("id") == ""

    assert Dialect().limit_offset_sql(None, None) == ""
    assert Dialect().limit_offset_sql(10, None) == " LIMIT 10"
    assert Dialect().limit_offset_sql(None, 5) == " LIMIT -1 OFFSET 5"
    assert Dialect().limit_offset_sql(10, 5) == " LIMIT 10 OFFSET 5"
    assert MySQLDialect().limit_offset_sql(None, 5) == " LIMIT 18446744073709551615 OFFSET 5"
    assert PostgresDialect().limit_offset_sql(None, 5) == " OFFSET 5"
    assert PostgresDialect().limit_offset_sql(10, 5) == " LIMIT 10 OFFSET 5"
    with pytest.raises(ValueError):
        PostgresDialect().limit_offset_sql(None, -1)
    with pytest.raises(ValueError):
        Dialect().limit_offset_sql(-1, None)
    with pytest.raises(ValueError):
        Dialect().limit_offset_sql(None, -1)

    assert Dialect().begin_sql() == "BEGIN"
    assert Dialect().savepoint_sql("s") == "SAVEPOINT s"
    assert Dialect().release_savepoint_sql("s") == "RELEASE SAVEPOINT s"
    assert Dialect().rollback_to_savepoint_sql("s") == "ROLLBACK TO SAVEPOINT s"


def test_index_and_table_options() -> None:
    index = Index(fields=("a", "b"), unique=True)
    assert (
        SQLiteDialect().create_index_sql("t", index, ["a", "b"])
        == 'CREATE UNIQUE INDEX IF NOT EXISTS "uniq_t_a_b" ON "t" ("a", "b")'
    )
    assert (
        MySQLDialect().inline_index_clause("t", index, ["a", "b"])
        == "UNIQUE KEY `uniq_t_a_b` (`a`, `b`)"
    )
    with pytest.raises(NotImplementedError):
        Dialect().inline_index_clause("t", index, ["a"])
    assert SQLiteDialect().table_options_sql(TableOptions(without_rowid=True)) == "WITHOUT ROWID"
    assert SQLiteDialect().table_options_sql(TableOptions()) == ""
    assert PostgresDialect().table_options_sql(TableOptions()) == ""


def test_get_dialect() -> None:
    assert isinstance(get_dialect("sqlite"), SQLiteDialect)
    assert isinstance(get_dialect("postgres"), PostgresDialect)
    assert isinstance(get_dialect("postgresql"), PostgresDialect)
    assert isinstance(get_dialect("mysql"), MySQLDialect)
    assert isinstance(get_dialect("mariadb"), MySQLDialect)
    assert get_dialect("sqlite") is get_dialect("sqlite")
    with pytest.raises(ConfigurationError):
        get_dialect("oracle")


def test_binary_literals() -> None:
    assert Dialect().binary_literal(b"\x00\xff") == "X'00ff'"
    assert SQLiteDialect().binary_literal(b"\x01") == "X'01'"
