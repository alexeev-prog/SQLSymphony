from __future__ import annotations

import pytest

from sqlsymphony_orm import CharField, ForeignKey, Model, queries
from sqlsymphony_orm.database.dialects import SQLiteDialect
from sqlsymphony_orm.exceptions import QueryError
from sqlsymphony_orm.queries import (
    BuildResult,
    Q,
    QueryBuilder,
    QueryExecutor,
    compile_lookup,
    compile_q,
    raw_sql_query,
)


class FakeEngine:
    dialect = SQLiteDialect()

    def __init__(self) -> None:
        self.executed: list[tuple[str, tuple]] = []
        self.rows = [(1,)]
        self.connected_to: str | None = None

    def execute(self, sql: str, params: tuple = ()):
        self.executed.append((sql, params))
        return self

    def fetchall(self, cursor):
        return self.rows

    def fetchone(self, cursor):
        return self.rows[0]

    def fetch(self, sql: str):
        self.executed.append((sql, ()))
        return self.rows

    def connect(self, database: str) -> None:
        self.connected_to = database


class LegacyEngine:
    def __init__(self) -> None:
        self.sql: str | None = None

    def fetch(self, sql: str, values: tuple = ()):
        self.sql = sql
        return ["row"]


def test_q_tree() -> None:
    empty = Q()
    assert not empty
    assert empty.children == ()
    assert "Q(AND" in repr(empty)

    q = Q(name="x")
    assert q
    assert q.connector == "AND"
    assert q.children == (("name", "x"),)
    assert str(q) == "\"name\" = 'x'"

    q_or = Q("OR", name="x", age=1)
    assert q_or.connector == "OR"
    assert len(q_or.children) == 2
    q_kw = Q(exp_type="or", name="x")
    assert q_kw.connector == "OR"
    with pytest.raises(QueryError):
        Q("XOR")
    with pytest.raises(QueryError):
        Q(object())

    combined = Q(a=1) & Q(b=2)
    assert combined.connector == "AND"
    assert len(combined.children) == 2
    assert (Q(a=1) | Q(b=2)).connector == "OR"
    assert (~Q(a=1)).negated is True
    assert (~(~Q(a=1))).negated is False
    with pytest.raises(TypeError):
        Q(a=1) & 1
    with pytest.raises(TypeError):
        Q(a=1) | 1


def test_compile_lookup_operators() -> None:
    dialect = SQLiteDialect()
    assert compile_lookup(None, "name", "x", dialect) == ('"name" = ?', ["x"])
    assert compile_lookup(None, "name__ne", "x", dialect) == ('"name" <> ?', ["x"])
    for op, sql_op in [("gt", ">"), ("gte", ">="), ("lt", "<"), ("lte", "<=")]:
        assert compile_lookup(None, f"name__{op}", 1, dialect) == (
            f'"name" {sql_op} ?',
            [1],
        )
    assert compile_lookup(None, "name__in", [1, 2], dialect) == (
        '"name" IN (?, ?)',
        [1, 2],
    )
    assert compile_lookup(None, "name__in", [], dialect) == ("1 = 0", [])
    assert compile_lookup(None, "name__range", [1, 2], dialect) == (
        '"name" BETWEEN ? AND ?',
        [1, 2],
    )
    assert compile_lookup(None, "name__isnull", True, dialect) == ('"name" IS NULL', [])
    assert compile_lookup(None, "name__isnull", False, dialect) == (
        '"name" IS NOT NULL',
        [],
    )
    assert compile_lookup(None, "name", None, dialect) == ('"name" IS NULL', [])
    assert compile_lookup(None, "name__ne", None, dialect) == ('"name" IS NOT NULL', [])
    assert compile_lookup(None, "name__contains", "a", dialect) == (
        "\"name\" LIKE ? ESCAPE '\\'",
        ["%a%"],
    )
    assert compile_lookup(None, "name__icontains", "a", dialect) == (
        "LOWER(\"name\") LIKE LOWER(?) ESCAPE '\\'",
        ["%a%"],
    )
    assert compile_lookup(None, "name__startswith", "a", dialect) == (
        "\"name\" LIKE ? ESCAPE '\\'",
        ["a%"],
    )
    assert compile_lookup(None, "name__istartswith", "a", dialect) == (
        "LOWER(\"name\") LIKE LOWER(?) ESCAPE '\\'",
        ["a%"],
    )
    assert compile_lookup(None, "name__endswith", "a", dialect) == (
        "\"name\" LIKE ? ESCAPE '\\'",
        ["%a"],
    )
    assert compile_lookup(None, "name__iendswith", "a", dialect) == (
        "LOWER(\"name\") LIKE LOWER(?) ESCAPE '\\'",
        ["%a"],
    )
    assert compile_lookup(None, "name__iexact", "A", dialect) == (
        'LOWER("name") = LOWER(?)',
        ["A"],
    )
    assert compile_lookup(None, "name__contains", "a_b%", dialect) == (
        "\"name\" LIKE ? ESCAPE '\\'",
        ["%a\\_b\\%%"],
    )


def test_compile_lookup_errors() -> None:
    dialect = SQLiteDialect()
    with pytest.raises(QueryError):
        compile_lookup(None, "name__in", "abc", dialect)
    with pytest.raises(QueryError):
        compile_lookup(None, "name__range", [1], dialect)
    with pytest.raises(QueryError):
        compile_lookup(None, "name__range", "12", dialect)
    with pytest.raises(QueryError):
        compile_lookup(None, "name__isnull", 1, dialect)
    with pytest.raises(QueryError):
        compile_lookup(None, "name__gt", None, dialect)
    with pytest.raises(QueryError):
        compile_lookup(None, "user__name", "x", dialect)
    with pytest.raises(QueryError):
        compile_lookup(None, "name__weird", "x", dialect)

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(queries, "LOOKUP_OPERATORS", frozenset({"weird"}))
    with pytest.raises(QueryError, match="Unsupported"):
        compile_lookup(None, "name__weird", "x", dialect)
    monkeypatch.undo()


def test_compile_lookup_with_model(sqlite_engine) -> None:
    class Author(Model):
        name = CharField(max_length=20)

    class Post(Model):
        title = CharField(max_length=20, db_column="post_title")
        author = ForeignKey(Author)

    dialect = SQLiteDialect()
    author = Author(name="A")
    author.save()
    assert compile_lookup(Post, "title", "T", dialect) == ('"post_title" = ?', ["T"])
    assert compile_lookup(Post, "post_title", "T", dialect) == (
        '"post_title" = ?',
        ["T"],
    )
    assert compile_lookup(Post, "pk", 1, dialect) == ('"id" = ?', [1])
    assert compile_lookup(Post, "author", author, dialect) == (
        '"author_id" = ?',
        [author.pk],
    )
    assert compile_lookup(Post, "author__in", [author], dialect) == (
        '"author_id" IN (?)',
        [author.pk],
    )
    with pytest.raises(QueryError):
        compile_lookup(Post, "missing", 1, dialect)
    assert compile_q(Q(title="T"), dialect, Post) == ('"post_title" = ?', ("T",))
    assert compile_q(Q(), dialect, Post) == ("", ())


def test_compile_q_nested_and_negated() -> None:
    dialect = SQLiteDialect()
    q = Q(Q(a=1) | Q(b=2)) & ~Q(c=3)
    sql, params = compile_q(q, dialect)
    assert "AND" in sql
    assert "OR" in sql
    assert "NOT" in sql
    assert params == (1, 2, 3)
    assert compile_q(Q(Q()), dialect) == ("", ())
    with pytest.raises(QueryError):
        compile_lookup(None, "a__gt", None, dialect)


def test_query_builder() -> None:
    builder = QueryBuilder()
    assert str(builder) == "SELECT *"
    builder.SELECT("users.id", "COUNT(*)").FROM("users", "public.other")
    builder.WHERE(name="x", age__gte=18)
    builder.ORDER_BY("name", "-age", "random()")
    builder.LIMIT(10).OFFSET(5).DISTINCT()
    result = builder.build()
    assert result.sql.startswith("SELECT DISTINCT")
    assert '"users"."id"' in result.sql
    assert "COUNT(*)" in result.sql
    assert '"public"."other"' in result.sql
    assert '"name" = ?' in result.sql
    assert '"age" >= ?' in result.sql
    assert '"name" ASC' in result.sql
    assert '"age" DESC' in result.sql
    assert "random()" in result.sql
    assert result.params == ("x", 18)
    assert "LIMIT 10 OFFSET 5" in result.sql
    assert str(builder) == result.render()

    builder = QueryBuilder().SELECT("*").FROM("t")
    builder.WHERE(Q(a=1) | Q(b=2))
    assert "OR" in builder.build().sql
    builder.WHERE(exp_type="OR", c=3, d=4)
    assert "OR" in builder.build().sql

    assert QueryBuilder().SELECT("*").FROM("t").WHERE().build().sql == 'SELECT * FROM "t"'
    assert QueryBuilder().SELECT("t.*").FROM("t u").build().sql == 'SELECT "t".* FROM t u'
    assert QueryBuilder().build(SQLiteDialect(), None).sql == "SELECT *"
    builder = QueryBuilder().SELECT("*").FROM("t")
    builder.view_table_info()


def test_build_result_render_mismatch() -> None:
    assert BuildResult("SELECT ?", ()).render() == "SELECT ?"
    assert BuildResult("SELECT ?", (1,)).render() == "SELECT 1"


def test_raw_sql_query(capsys) -> None:
    @raw_sql_query()
    def query() -> str:
        return "SELECT 1"

    assert query() == "SELECT 1"
    assert "SELECT 1" in capsys.readouterr().out

    engine = FakeEngine()

    @raw_sql_query(engine, (1,))
    def execute() -> str:
        return "SELECT 1"

    assert execute() == "SELECT 1"
    assert engine.executed == [("SELECT 1", (1,))]

    legacy = LegacyEngine()

    @raw_sql_query(legacy, ())
    def legacy_execute() -> str:
        return "SELECT 2"

    assert legacy_execute() == "SELECT 2"
    assert legacy.sql == "SELECT 2"


def test_query_executor() -> None:
    engine = FakeEngine()
    executor = QueryExecutor(engine)
    assert executor.execute(QueryBuilder().SELECT("*").FROM("t")) == [(1,)]
    assert "FROM" in engine.executed[-1][0]

    class CursorEngine(FakeEngine):
        fetchall = None  # type: ignore[assignment]

    cursor_engine = CursorEngine()
    cursor_engine.execute = lambda sql, params=(): cursor_engine  # type: ignore[method-assign]
    cursor_engine.fetchall = lambda cursor: [(2,)]  # type: ignore[method-assign]
    assert QueryExecutor(cursor_engine).execute(QueryBuilder().SELECT("*")) == [(2,)]

    legacy = LegacyEngine()
    assert QueryExecutor(legacy).execute(QueryBuilder().SELECT("*")) == ["row"]
    assert legacy.sql is not None

    connected = FakeEngine()
    QueryExecutor(connected, "db.sqlite")
    assert connected.connected_to == "db.sqlite"
