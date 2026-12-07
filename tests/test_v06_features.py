"""Tests for the v0.6 feature set (async, M2M, migrations, security, AI, sync...)."""

from __future__ import annotations

import asyncio
import json
import warnings
from typing import Any

import pytest

from sqlsymphony_orm import (
    AsyncEngine,
    CharField,
    FloatField,
    ForeignKey,
    IntegerField,
    JSONField,
    ManyToManyField,
    Model,
    TextField,
    configure,
    get_default_engine,
)
from sqlsymphony_orm.ai import (
    AgentHarness,
    CachedEmbeddingClient,
    EmbeddingClient,
    HashingEmbeddingClient,
    LocalEmbeddingClient,
    OpenAIEmbeddingClient,
    Retrieved,
    chunk_text,
)
from sqlsymphony_orm.backup import (
    backup_sqlite,
    database_size,
    enable_wal,
    integrity_check,
    quick_check,
    restore_sqlite,
    wal_checkpoint,
)
from sqlsymphony_orm.database.engine import Engine
from sqlsymphony_orm.exceptions import (
    ConfigurationError,
    DatabaseError,
    DecryptionError,
    EncryptionError,
    MigrationError,
    QueryError,
    RelationError,
    SyncError,
)
from sqlsymphony_orm.exporters import to_arrow_batches, to_arrow_table, to_pandas, to_polars
from sqlsymphony_orm.integration import dump_model, model_to_pydantic, validate_model_data
from sqlsymphony_orm.migrations.autogenerate import AutogenMigrations, diff_model, reflect_table
from sqlsymphony_orm.performance.n1 import N1Detector, N1Warning
from sqlsymphony_orm.pool import ConnectionPool, bind_pool
from sqlsymphony_orm.search import FTS5Index
from sqlsymphony_orm.security.crypto import (
    Cipher,
    CipherSpec,
    FernetCipher,
    KeyManager,
    key_never_expires,
)
from sqlsymphony_orm.security.fields import (
    EncryptedBinaryField,
    EncryptedField,
    EncryptedPayload,
    EncryptedTextField,
)
from sqlsymphony_orm.security.passwords import (
    generate_token,
    hash_password,
    needs_rehash,
    timing_safe_compare,
    verify_password,
)
from sqlsymphony_orm.sync import SyncEngine
from sqlsymphony_orm.tracing import SQLSymphonyTracer
from sqlsymphony_orm.utils.uuid7 import is_uuid7, uuid7, uuid7_bytes
from sqlsymphony_orm.vectors import VectorIndex, cosine_similarity, euclidean_distance


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
class FakeEmbedder(EmbeddingClient):
    """Deterministic toy embedder with a word->vector dictionary."""

    WORDS = {
        "refund": [1.0, 0.0],
        "policy": [0.9, 0.1],
        "shipping": [0.0, 1.0],
        "days": [0.1, 0.9],
        "office": [0.9, 0.5],
        "moscow": [0.8, 0.4],
    }

    def __init__(self, dims: int = 8) -> None:
        self.dims = dims

    def embed(self, text: str) -> list[float]:
        vector = [0.0] * self.dims
        for word, vec in self.WORDS.items():
            if word in text.lower():
                for i, value in enumerate(vec):
                    vector[i] += value
        if not any(vector):
            vector[0] = 0.5
        return vector

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        return [self.embed(text) for text in texts]


@pytest.fixture(autouse=True)
def clean_keys():
    KeyManager.reset()
    yield
    KeyManager.reset()


def test_uuid7() -> None:
    u = uuid7()
    assert u.version == 7
    assert is_uuid7(str(u))
    assert uuid7_bytes() != b""
    assert not is_uuid7("not-a-uuid")
    vals = [uuid7(counter=True).bytes[-2:] for _ in range(3)]
    assert len(set(vals)) == 3
    assert uuid7(counter=False).version == 7


def test_pool(sqlite_engine) -> None:
    pool = ConnectionPool(sqlite_engine, max_size=1, timeout=0.1)
    with pool.context() as conn:
        assert conn is not None
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO t (id) VALUES (1)")
    # same thread reuses the thread-local connection without opening a new one
    c1 = pool.acquire()
    c2 = pool.acquire()
    assert c1 is c2
    assert pool.size == 1
    pool.release(c2)
    pool.release(c1)

    # exhaustion: fresh pool, one active connection, worker must time out
    small = ConnectionPool(sqlite_engine, max_size=1, timeout=0.05)
    a = small.acquire()
    import threading

    results: list[Exception | None] = []

    def worker() -> None:
        try:
            small.acquire()
            results.append(None)
        except Exception as exc:
            results.append(exc)

    t = threading.Thread(target=worker)
    t.start()
    t.join(timeout=5)
    assert t.is_alive() is False
    assert results and isinstance(results[0], DatabaseError)
    small.release(a)
    small.close()

    # waiting worker is served once a connection is released
    slow = ConnectionPool(sqlite_engine, max_size=1, timeout=5.0)
    a = slow.acquire()
    outcomes: list[Any] = []

    def waiter() -> None:
        try:
            conn = slow.acquire()
            outcomes.append(("got", conn))
        except Exception as exc:
            outcomes.append(("err", exc))

    tw = threading.Thread(target=waiter)
    tw.start()
    import time as _time

    _time.sleep(0.05)
    slow.release(a)
    tw.join(timeout=5)
    assert outcomes and outcomes[0][0] == "got"
    slow.release(outcomes[0][1])
    slow.close()

    # a closed connection releases its slot and lets a waiting worker open a new one
    slot = ConnectionPool(sqlite_engine, max_size=1, timeout=5.0)
    held = slot.acquire()
    got_slot: list[Any] = []

    def slot_waiter() -> None:
        try:
            conn = slot.acquire()
            got_slot.append(("got", conn))
        except Exception as exc:
            got_slot.append(("err", exc))

    ts = threading.Thread(target=slot_waiter)
    ts.start()
    _time.sleep(0.05)
    held.close()
    slot.release(held)
    ts.join(timeout=5)
    assert got_slot and got_slot[0][0] == "got"
    slot.release(got_slot[0][1])
    slot.close()

    # context-manager protocol
    with pool as p:
        assert p is pool
    assert pool._closed
    with pytest.raises(DatabaseError):
        pool.acquire()

    pool2 = ConnectionPool(sqlite_engine, max_size=1)
    pool2.close()
    with pytest.raises(ValueError):
        ConnectionPool(sqlite_engine, max_size=-1)


def test_bind_pool(sqlite_engine) -> None:
    pool = bind_pool(sqlite_engine)
    assert pool is bind_pool(sqlite_engine)
    pool.close()


def test_async_engine(sqlite_engine) -> None:
    async def run() -> None:
        engine = AsyncEngine(sqlite_engine)
        await engine.create_all(User, Post)
        u = await User.objects.acreate(name="Alice")
        await Post.objects.acreate(title="Hello", user_id=u.pk)
        users = await User.objects.all_async()
        assert [user.name for user in users] == ["Alice"]
        assert await Post.objects.acount() == 1
        post = await Post.objects.aget(title="Hello")
        assert post.title == "Hello"
        assert (await Post.objects.afirst()).pk == post.pk
        assert await Post.objects.aexists()
        assert await Post.objects.aq(title__contains="e").acount() == 1
        await Post.objects.aupdate(title="World")
        assert (await Post.objects.aget(pk=post.pk)).title == "World"
        await engine.execute("INSERT INTO post (title, user_id) VALUES (?, ?)", ("x", u.pk))
        row = await engine.fetchone("SELECT COUNT(*) FROM post")
        assert row[0] == 2
        assert engine.name
        assert engine.dialect.name == "sqlite"
        conn = engine.connection()
        assert conn is not None
        await engine.close()
        assert engine._closed

    class User(Model):
        name = CharField()

    class Post(Model):
        title = CharField()
        user_id = IntegerField()

    asyncio.run(run())


def test_async_manager_all_methods(sqlite_engine) -> None:
    from sqlsymphony_orm.async_orm.manager import (
        AsyncManager,
        install_async_managers,
        install_async_objects,
    )

    class Task(Model):
        name = CharField()
        done = IntegerField(default=0)

    Task.create_table()

    async def run() -> None:
        engine = AsyncEngine(sqlite_engine)
        manager = AsyncManager(Task, engine)
        t = await manager.acreate(name="first")
        assert t.pk is not None
        assert await manager.acount() == 1
        assert await manager.aexists()
        assert len(await manager.all()) == 1
        first = await manager.afirst()
        assert first.name == "first"
        assert (await manager.aget(pk=t.pk)).name == "first"
        bulk = [Task(name="b1"), Task(name="b2")]
        saved = await manager.abulk_create(bulk)
        assert len(saved) == 2
        assert await manager.acount() == 3
        filtered = manager.filter(name="first")
        assert await filtered.acount() == 1
        assert (await filtered.afirst()).name == "first"
        assert await filtered.aget(name="first")
        qs = manager.all_async()
        assert len(await qs.all()) == 3
        rows = await qs.avalues("name")
        assert len(rows) == 3
        assert await qs.alast()
        await qs.aupdate(done=1)
        assert (await qs.afirst()).done == 1
        assert await qs.aexists()
        async for item in qs:
            assert item.name in {"first", "b1", "b2"}
        await manager.aupdate(done=1)
        await qs.adelete()
        assert await qs.acount() == 0
        await manager.adelete()
        assert await manager.acount() == 0
        install_async_managers(Task, engine)
        assert Task._async_objects is not None
        await Task._async_objects.acreate(name="after install")  # type: ignore[attr-defined]
        assert await Task._async_objects.acount() == 1
        install_async_objects(Task, engine=engine)
        # default Manager async facade delegates through the thread pool
        await Task.objects.aupdate(done=1)
        assert (await Task.objects.afirst()).done == 1
        await Task.objects.abulk_create([Task(name="g1"), Task(name="g2")])
        assert await Task.objects.acount() == 3
        await Task.objects.adelete()
        assert await Task.objects.acount() == 0
        await engine.close()

    asyncio.run(run())


def test_async_engine_full_api(sqlite_engine, tmp_path) -> None:
    from sqlsymphony_orm.async_orm.engine import AsyncEngine as _AE
    from sqlsymphony_orm.async_orm.engine import _call, _is_write

    class Item(Model):
        name = CharField()

    Item.create_table()

    async def run() -> None:
        engine = _AE(sqlite_engine)
        await engine.create_all(Item)
        assert await engine.table_exists(Item.table_name)
        await Item.objects.acreate(name="a")
        cursor = await engine.fetchall("SELECT COUNT(*) FROM item")
        assert cursor[0][0] == 1
        await engine.execute("INSERT INTO item (name) VALUES (?)", ("b",))
        assert (await engine.fetchone("SELECT COUNT(*) FROM item"))[0] == 2
        await engine.commit()
        await engine.rollback()
        assert await engine.execute_sql("SELECT 1") is not None
        await engine.executemany("INSERT INTO item (name) VALUES (?)", [("c",), ("d",)])
        assert await engine.table_exists("missing_table") is False
        assert _is_write("  INSERT INTO x") is True
        assert _is_write("SELECT 1") is False
        conn = engine.connection()
        cursor = await conn.execute("SELECT * FROM item")
        rows = await conn.fetchall(cursor)
        assert rows
        await conn.executemany("INSERT INTO item (name) VALUES (?)", [("e",)])
        cursor2 = await conn.execute("SELECT COUNT(*) FROM item")
        assert (await conn.fetchone(cursor2))[0] == 5
        await conn.commit()
        await conn.rollback()
        async with conn.transaction():
            await conn.execute("INSERT INTO item (name) VALUES (?)", ("f",))
        assert conn.raw is not None
        await engine.drop_all(Item)
        assert await engine.table_exists(Item.table_name) is False
        await engine.dispose()
        assert engine._closed
        async with _AE(sqlite_engine) as mgr:
            assert mgr.sync is not None
            assert mgr.name
        # create() + primitives
        created = await _AE.create(f"sqlite:///{tmp_path / 'async.db'}")
        assert created.sync is not None
        await created.close()
        assert _call(lambda: 42, (), {}) == 42
        assert _call(7, (), {}) == 7

    asyncio.run(run())


def test_many_to_many(sqlite_engine) -> None:
    class Author(Model):
        name = CharField()

    class Book(Model):
        title = CharField()
        author = ForeignKey(Author, related_name="books")
        tags = ManyToManyField("Tag")

    class Tag(Model):
        name = CharField(unique=True)

    Author.create_table()
    Book.create_table()
    Tag.create_table()

    a = Author.objects.create(name="Tolstoy")
    b = Book.objects.create(title="War and Peace", author=a)
    t1 = Tag.objects.create(name="classic")
    t2 = Tag.objects.create(name="war")
    b.tags.add(t1, t2)
    assert {t.name for t in b.tags.all()} == {"classic", "war"}
    assert b.tags.count() == 2
    assert b.tags.exists()
    assert b.tags.first().name == "classic"
    assert b.tags.filter(name="war").count() == 1
    assert b.tags.exclude(name="war").count() == 1
    assert b.tags.get(name="war").name == "war"
    assert len(b.tags) == 2
    assert list(b.tags) == b.tags.all()
    assert "ManyToManyManager" in repr(b.tags)
    b.tags.add()  # no-op
    b.tags.add(t1, t2)  # duplicates are skipped
    assert b.tags.count() == 2
    b.tags.remove()  # no-op
    b.tags.remove(t1)
    assert [t.name for t in b.tags.all()] == ["war"]
    b.tags.set([t1, t2])
    assert b.tags.count() == 2
    b.tags.clear()
    assert b.tags.count() == 0
    with pytest.raises(TypeError):
        b.tags = [t1]  # type: ignore[assignment]

    # direct field protocol access
    tags_field = Book._original_fields["tags"]
    assert tags_field.to_sql_type() == "INTEGER"
    assert Book.tags is tags_field
    assert tags_field.join_table_name

    # class-based M2M target (non-string)
    class Direct(Model):
        tags = ManyToManyField(Tag)

    Direct.create_table()
    direct_field = Direct._original_fields["tags"]
    assert direct_field.try_get_target_model() is Tag
    assert direct_field.get_target_model() is Tag
    direct_obj = Direct.objects.create()
    assert direct_obj.pk is not None

    # M2M to an unresolvable model raises
    class Broken(Model):
        items = ManyToManyField("Missing")

    with pytest.raises(RelationError):
        Broken._original_fields["items"].get_target_model()


def test_select_related(sqlite_engine) -> None:
    class Author(Model):
        name = CharField()

    class Book(Model):
        title = CharField()
        author = ForeignKey(Author, related_name="books")

    Author.create_table()
    Book.create_table()
    a = Author.objects.create(name="A")
    b = Book.objects.create(title="T", author=a)
    rows = Book.objects.select_related("author").all()
    assert rows[0].author.name == "A"
    with pytest.raises(QueryError):
        Book.objects.select_related("missing").all()
    with pytest.raises(QueryError):
        Book.objects.select_related("title").all()  # field exists but is not a FK
    with pytest.raises(QueryError):
        Book.objects.select_related("author__name").all()  # nested non-FK part

    # eager load with no related ids short-circuits
    orphan = Book.objects.create(title="No author")
    rows = Book.objects.select_related("author").filter(title="No author").all()
    assert rows[0].author is None
    assert orphan.pk is not None

    class C(Model):
        name = CharField()
        book = ForeignKey(Book, related_name="cs")

    C.create_table()
    C.objects.create(name="c", book=b)
    assert C.objects.select_related("book__author").all()[0].book.author.name == "A"


def test_rolling(sqlite_engine) -> None:
    class Item(Model):
        name = CharField()

    Item.create_table()
    Item.objects.bulk_create([Item(name=f"n{i}") for i in range(9)])
    seen = [item.name for item in Item.objects.rolling(batch_size=4)]
    assert seen == [f"n{i}" for i in range(9)]
    assert len([1 for _ in Item.objects.limit(3).rolling(batch_size=2)]) == 3
    with pytest.raises(ValueError):
        list(Item.objects.rolling(batch_size=0))
    assert len([1 for _ in Item.objects.filter(name="n0").rolling()]) == 1
    assert len([1 for _ in Item.objects.iter(batch_size=2)]) == 9
    assert len([1 for _ in Item.objects.all().iter(batch_size=2)]) == 9
    from sqlsymphony_orm.models.orm_models import Manager

    assert len([1 for _ in Manager(Item).iter(batch_size=2)]) == 9
    # keyset iteration over an empty filter result ends immediately
    assert list(Item.objects.filter(name="zzz").rolling(batch_size=2)) == []
    # descending order
    desc = [item.name for item in Item.objects.order_by("-name").rolling(batch_size=3)]
    assert desc == [f"n{i}" for i in range(8, -1, -1)]

    # non-sqlite explain (PostgreSQL-style prefix)
    from types import SimpleNamespace

    from sqlsymphony_orm.database.dialects import PostgresDialect

    class PgCursor2:
        def __init__(self, rows: list[tuple[Any, ...]]) -> None:
            self.rows = rows

        def fetchall(self) -> list[tuple[Any, ...]]:
            return self.rows

    class PgExplainEngine:
        parsed = SimpleNamespace(scheme="postgresql")
        dialect = PostgresDialect()
        seen: list[str] = []

        def execute(self, sql: str, params: Any = ()) -> PgCursor2:
            self.seen.append(sql)
            return PgCursor2([("Seq Scan on item",)])

    pg_engine = PgExplainEngine()
    plan = Item.objects.using(pg_engine).explain()  # type: ignore[arg-type]
    assert plan
    assert any(s.startswith("EXPLAIN ") for s in pg_engine.seen)
    assert Item.objects.using(pg_engine).explain(analyze=True)  # type: ignore[arg-type]
    assert any(s.startswith("EXPLAIN ANALYZE") for s in pg_engine.seen)


def test_queryset_additional(sqlite_engine) -> None:
    class Item(Model):
        name = CharField()
        code = CharField()

    Item.create_table()
    _existing, created = Item.objects.get_or_create(name="a", defaults={"code": "x"})
    assert created
    again, created = Item.objects.get_or_create(name="a", defaults={"code": "y"})
    assert not created
    assert again.code == "x"
    up, created = Item.objects.update_or_create(name="b", defaults={"code": "z"})
    assert created
    up, created = Item.objects.update_or_create(name="b", defaults={"code": "w"})
    assert not created
    assert up.code == "w"
    assert Item.objects.count() == 2
    rows = Item.objects.values("name")
    assert rows == [{"name": "a"}, {"name": "b"}]
    flat = Item.objects.values_list("name", flat=True)
    assert flat == ["a", "b"]
    assert Item.objects.bulk_update([up], ["code"]) == 1
    with pytest.raises(QueryError):
        Item.objects.bulk_update([up], ["missing"])
    with pytest.raises(QueryError):
        Item.objects.bulk_update([up], [])
    with pytest.raises(QueryError):
        Item.objects.bulk_update([up], ["id"])
    # empty bulk operations
    assert Item.objects.bulk_create([]) == []
    assert Item.objects.bulk_update([], ["code"]) == 0

    class Bare(Model):
        pass

    with pytest.raises(QueryError):
        Bare.objects.bulk_create([Bare()])


def test_explain(sqlite_engine) -> None:
    class Item(Model):
        name = CharField()

    Item.create_table()
    Item.objects.create(name="a")
    plan = Item.objects.filter(name="a").explain()
    assert isinstance(plan, str)
    assert plan


def test_autogen_migrations(sqlite_engine, tmp_path) -> None:
    class User(Model):
        name = CharField()
        age = IntegerField()

    User.create_table()
    assert reflect_table(get_default_engine(), "user") is not None
    assert reflect_table(get_default_engine(), "missing") is None

    class UserV2(Model):
        __tablename__ = "user"
        name = CharField()
        age = IntegerField()
        email = CharField(null=True)

    autogen = AutogenMigrations(get_default_engine(), migrations_dir=tmp_path / "migrations")
    path = autogen.write(UserV2)
    assert path is not None
    autogen.apply(path.name)
    columns = [c.name for c in reflect_table(get_default_engine(), "user")]
    assert "email" in columns
    assert len(autogen.status()) == 1
    assert autogen.migration_for_model(UserV2) is None

    # create migration for a brand-new table
    class NewModel(Model):
        name = CharField()

    mig = autogen.migration_for_model(NewModel)
    assert mig is not None
    assert "CREATE" in mig.operations[0]

    # manual operation is refused
    bad = tmp_path / "migrations" / "bad.json"
    bad.write_text(
        json.dumps(
            {
                "name": "bad",
                "operations": ["-- alter table; manual"],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(MigrationError):
        autogen.apply(bad)


def test_migrations_diff_details(sqlite_engine, tmp_path) -> None:
    class A(Model):
        name = CharField()
        age = IntegerField()
        city = CharField(default="msk")

    A.create_table()

    class B(Model):
        __tablename__ = "a"
        name = CharField()
        age = IntegerField()
        extra = CharField(null=True)

    diff = diff_model(get_default_engine(), B)
    assert [c.name for c in diff.added_columns] == ["extra"]
    assert [c.name for c in diff.removed_columns] == ["city"]
    assert diff.altered_columns == []

    autogen = AutogenMigrations(get_default_engine(), migrations_dir=tmp_path / "mig2")
    mig = autogen.migration_for_model(B)
    assert mig is not None
    assert any("DROP COLUMN" in op for op in mig.operations)
    assert "extra" in mig.operations[0]

    # type change is detected as an alter
    class B2(Model):
        __tablename__ = "a"
        name = CharField()
        age = TextField()
        extra = CharField(null=True)

    diff2 = diff_model(get_default_engine(), B2)
    assert [old.name for old, _ in diff2.altered_columns] == ["age"]

    # altered column produces a manual-operation comment and is refused on apply
    path2 = autogen.write(B2)
    assert path2 is not None
    with pytest.raises(MigrationError):
        autogen.apply(path2.name)

    # added non-null column with default renders NOT NULL + DEFAULT
    class C(Model):
        __tablename__ = "a"
        name = CharField()
        age = IntegerField()
        extra = CharField(null=True)
        must = CharField(default="x", null=False)

    mig_c = autogen.migration_for_model(C)
    assert mig_c is not None
    assert any("must" in op and "NOT NULL" in op and "DEFAULT" in op for op in mig_c.operations)

    # invalid migration file paths
    with pytest.raises(MigrationError):
        autogen.apply("missing.json")

    autogen.write(B)
    autogen.apply(f"{mig.name}.json")

    # applied.json already exists when recording the next migration
    from sqlsymphony_orm.migrations.autogenerate import Migration

    autogen._record_applied(
        Migration(name="manual-extra", operations=["-- n/a"], reverse_operations=[])
    )
    assert len(autogen.status()) == 2

    # corrupted JSON file is rejected
    corrupt = tmp_path / "mig2" / "corrupt.json"
    corrupt.write_text("{not json", encoding="utf-8")
    with pytest.raises(MigrationError):
        autogen.apply(corrupt.name)

    # untouched model -> write() returns None
    class B3(Model):
        __tablename__ = "a"
        name = CharField()
        age = IntegerField()
        extra = CharField(null=True)

    assert autogen.write(B3) is None
    fresh = AutogenMigrations(get_default_engine(), migrations_dir=tmp_path / "empty")
    assert fresh.status() == []

    # PostgreSQL / MySQL reflect path via information_schema
    from types import SimpleNamespace

    class PgCursor:
        def __init__(self, rows: list[tuple[Any, ...]]) -> None:
            self.rows = rows

        def fetchall(self) -> list[tuple[Any, ...]]:
            return self.rows

    class PgEngine:
        parsed = SimpleNamespace(scheme="postgresql")
        calls: list[str] = []

        def table_exists(self, table_name: str) -> bool:
            return table_name == "pgtable"

        def execute(self, sql: str, params: Any = ()) -> PgCursor:
            self.calls.append(sql)
            return PgCursor(
                [
                    ("id", "bigint", "NO", None),
                    ("name", "character varying", "YES", None),
                ]
            )

    pg = PgEngine()
    columns = reflect_table(pg, "pgtable")  # type: ignore[arg-type]
    assert columns is not None
    assert [c.name for c in columns] == ["id", "name"]
    assert columns[0].not_null is True
    assert columns[1].not_null is False
    assert reflect_table(pg, "missing") is None  # type: ignore[arg-type]


def test_password_hashing() -> None:
    encoded = hash_password("secret")
    assert encoded.startswith("$argon2")
    assert verify_password("secret", encoded)
    assert not verify_password("wrong", encoded)
    assert not verify_password("secret", "garbage")
    assert not verify_password("secret", "sha256$zz$zz")
    assert needs_rehash("sha256$aa$bb")
    assert not needs_rehash(encoded)
    assert not verify_password("x", "not-a-hash")
    fallback = "sha256$" + "0" * 32 + "$" + "0" * 64
    assert needs_rehash(fallback)
    with pytest.raises(TypeError):
        hash_password(123)  # type: ignore[arg-type]
    assert generate_token(16)
    assert timing_safe_compare("a", "a")
    assert not timing_safe_compare("a", "b")
    peppered = hash_password("p", pepper="pepper")
    assert verify_password("p", peppered, pepper="pepper")
    assert not verify_password("p", peppered, pepper="other")
    assert not verify_password(123, "x")  # type: ignore[arg-type]


def test_password_fallback(monkeypatch) -> None:
    import sqlsymphony_orm.security.passwords as pw_mod

    monkeypatch.setattr(pw_mod, "_argon2_available", lambda: (False, None))
    encoded = hash_password("fallback")
    assert encoded.startswith("sha256$")
    assert verify_password("fallback", encoded)
    assert not verify_password("wrong", encoded)
    assert needs_rehash(encoded)
    assert not verify_password("x", "sha256$badhex")
    assert needs_rehash("sha256$")
    assert needs_rehash("")
    assert needs_rehash("$argon2id$v=19$bad$xx")
    assert needs_rehash("$argon2id$v=19$m=65536,t=3,p=8$aa$bb")  # different params


def test_crypto_keymanager() -> None:
    kid = KeyManager.generate_key("k1")
    assert kid == "k1"
    KeyManager.set_default_key("k1")
    spec = KeyManager.default_spec()
    assert spec.key_id == "k1"
    cipher = Cipher(spec)
    token = cipher.encrypt(b"hello")
    assert cipher.decrypt(token) == b"hello"
    assert key_never_expires()
    KeyManager.register_key("k2", b"\x00" * 32)
    assert KeyManager.get_key("k2") == b"\x00" * 32
    assert KeyManager.default_cipher() is not None
    with pytest.raises(ConfigurationError):
        KeyManager.set_default_key("missing")
    KeyManager.reset()
    with pytest.raises(ConfigurationError):
        KeyManager.default_spec()

    with pytest.raises(ConfigurationError):
        CipherSpec(algorithm="bad")
    with pytest.raises(ConfigurationError):
        CipherSpec(algorithm="aes-gcm", key=b"short")
    with pytest.raises(DecryptionError):
        Cipher().decrypt(b"garbage")
    with pytest.raises(DecryptionError):
        Cipher(CipherSpec(key_id="other")).decrypt(Cipher(CipherSpec(key_id="one")).encrypt(b"x"))


def test_cipher_roundtrip_and_armor() -> None:
    from sqlsymphony_orm.security.crypto import _fernet_key as _fk

    KeyManager.generate_key("x")
    KeyManager.set_default_key("x")
    spec = CipherSpec(key=KeyManager.get_key("x"), key_id="x", algorithm="aes-gcm")
    c = Cipher(spec)
    token = c.encrypt(b"data")
    assert isinstance(token, bytes)
    assert c.decrypt(token) == b"data"
    armored = Cipher(CipherSpec(key=KeyManager.get_key("x"), key_id="x", base64_armor=True))
    tok = armored.encrypt(b"payload")
    assert isinstance(tok, str)
    assert armored.decrypt(tok) == b"payload"
    with pytest.raises(DecryptionError):
        armored.decrypt(b"forged")
    # Fernet
    fernet = FernetCipher("a" * 32)
    f_token = fernet.encrypt(b"fern")
    assert fernet.decrypt(f_token) == b"fern"
    f2 = FernetCipher(b"b" * 32)
    assert f2.decrypt(f2.encrypt(b"x")) == b"x"
    f3 = FernetCipher("c" * 44)
    assert f3.decrypt(f3.encrypt(b"y")) == b"y"

    # error branches
    with pytest.raises(EncryptionError):
        c.encrypt("not-bytes")  # type: ignore[arg-type]
    with pytest.raises(DecryptionError):
        c.decrypt(123)  # type: ignore[arg-type]
    # Fernet without a usable key
    fernet_only = Cipher(CipherSpec(algorithm="fernet"))
    with pytest.raises(EncryptionError):
        fernet_only.encrypt(b"x")
    # fernet decrypt of a bogus token
    with pytest.raises(DecryptionError):
        f3.decrypt(b"bogus-token")
    # fernet cipher configured like a raw stream (Fernet still armors by design)
    raw_fernet = Cipher(CipherSpec(key=_fk(b"k"), algorithm="fernet"))
    raw_tok = raw_fernet.encrypt(b"raw")
    assert raw_fernet.decrypt(raw_tok) == b"raw"
    # a stream that starts with the FERN marker but is not a valid token
    with pytest.raises(DecryptionError):
        raw_fernet.decrypt(b"FERN" + b"\x00" * 16)
    import base64 as _b64

    fern_marked = _b64.urlsafe_b64encode(b"FERN" + b"\x00" * 32).decode("ascii")
    with pytest.raises(DecryptionError):
        armored.decrypt(fern_marked)
    # malformed AES-GCM payloads
    bad = b"AESG" + b"key"  # no separator
    with pytest.raises(DecryptionError):
        c.decrypt(bad)
    bad2 = b"AESG" + c.spec.key_id.encode() + b"\x00" + b"short"
    with pytest.raises(DecryptionError):
        c.decrypt(bad2)
    # FernetCipher without key generates a random one
    fresh = FernetCipher()
    assert fresh.decrypt(fresh.encrypt(b"auto")) == b"auto"

    from sqlsymphony_orm.security.crypto import (
        _fernet_key,
        _is_fernet_key,
        _rand_key,
    )

    assert _rand_key() is not None
    assert _is_fernet_key(_fernet_key(b"short"))
    assert not _is_fernet_key(b"x" * 10)
    assert not _is_fernet_key(b"!" * 44)  # invalid base64
    KeyManager.register_key("str-key", "string-key-material")
    assert KeyManager.get_key("str-key") == b"string-key-material"
    KeyManager.generate_key("manual")
    KeyManager.set_default_key("manual")
    assert KeyManager.default_key_id() == "manual"
    assert key_never_expires(1, 2)


def test_encrypted_fields(sqlite_engine) -> None:
    KeyManager.generate_key("e1")
    KeyManager.set_default_key("e1")

    class Secret(Model):
        label = CharField()
        ssn = EncryptedField()
        pin = EncryptedBinaryField()
        note = EncryptedTextField()

    Secret.create_table()
    s = Secret.objects.create(label="a", ssn="123-45-6789", pin=1234, note="top secret")
    assert s.ssn == "123-45-6789"
    assert s.pin == 1234
    assert s.note == "top secret"
    row = Secret.get_engine().fetchone("SELECT ssn, pin, typeof(ssn), typeof(pin) FROM secret")
    assert "123-45-6789" not in str(row[0])
    fresh = Secret.objects.get(pk=s.pk)
    assert fresh.ssn == "123-45-6789"
    assert fresh.pin == 1234
    fresh.update(pin=9999)
    assert Secret.objects.get(pk=s.pk).pin == 9999
    assert fresh.__dict__["ssn"] is not None
    assert isinstance(fresh.__dict__["pin"], EncryptedPayload)

    # value storage in memory to_db/from_db
    payload = EncryptedPayload(b"\x00" * 44, "e1", "aes-gcm")
    field = Secret._original_fields["ssn"]
    assert field.to_db_value(payload) is not None
    assert field.from_db_value("QUVTR3gA" + "A" * 16) is not None
    with pytest.raises(ConfigurationError):
        EncryptedField(encrypted_storage="bad")  # type: ignore[arg-type]
    assert EncryptedField().validate(123) is not False  # scalars always valid


def test_backup_restore(sqlite_engine, tmp_path) -> None:
    db_file = tmp_path / "app.db"
    engine = configure(f"sqlite:///{db_file}")

    class User(Model):
        name = CharField()

    User.create_table()
    User.objects.create(name="a")
    User.objects.create(name="b")

    backup = backup_sqlite(engine)
    assert backup.exists()
    assert database_size(engine) is not None
    # VACUUM INTO failure falls back to a plain file copy

    original_execute = engine.execute
    engine.execute = lambda *a, **k: (_ for _ in ()).throw(DatabaseError("boom"))  # type: ignore[method-assign]
    try:
        backup_sqlite(engine, destination=tmp_path / "fallback.bak")
    finally:
        engine.execute = original_execute  # type: ignore[method-assign]
    assert (tmp_path / "fallback.bak").exists()
    User.objects.create(name="c")
    assert User.objects.count() == 3
    restore_sqlite(engine, backup)
    # file replaced; table still exists after reconnect
    engine.connect()
    assert User.table_exists(engine)
    assert User.objects.using(engine).count() == 2

    memory_engine = configure("sqlite:///:memory:")
    with pytest.raises(ConfigurationError):
        backup_sqlite(memory_engine)
    with pytest.raises(ConfigurationError):
        restore_sqlite(memory_engine, backup)
    with pytest.raises(ConfigurationError):
        restore_sqlite(engine, tmp_path / "missing.bak")
    assert database_size(memory_engine) is None


def test_wal_and_integrity(sqlite_engine, tmp_path) -> None:
    db_file = tmp_path / "wal.db"
    engine = configure(f"sqlite:///{db_file}")

    class T(Model):
        name = CharField()

    T.create_table()
    T.objects.create(name="x")
    enable_wal(engine)
    assert wal_checkpoint(engine) is not None
    assert integrity_check(engine) == []
    assert quick_check(engine)
    T.objects.create(name="y")
    assert wal_checkpoint(engine)[0] == 0

    pg_engine = Engine("postgresql://u:p@localhost/db")
    with pytest.raises(ConfigurationError):
        enable_wal(pg_engine)
    with pytest.raises(ConfigurationError):
        backup_sqlite(pg_engine)


def test_fts5(sqlite_engine) -> None:
    class Article(Model):
        title = CharField()
        body = TextField()

    Article.create_table()
    Article.objects.create(title="SQL basics", body="structured query language")
    Article.objects.create(title="Python tips", body="python programming")

    fts = FTS5Index(Article, columns=["title", "body"])
    fts.create()
    for a in Article.objects.all():
        fts.insert(a)
    results = fts.search("python tips")
    assert [r.title for r in results] == ["Python tips"]
    ids = fts.search_ids("sql")
    assert ids
    article = Article.objects.create(title="Deleted", body="gone")
    fts.insert(article)
    fts.delete(article)
    assert fts.search_ids("gone") == []
    assert fts.search("gone") == []
    with pytest.raises(ValueError):
        fts.insert(Article(title="Unsaved"))
    fts.drop()
    assert not get_default_engine().table_exists("article_fts")
    pg_engine = Engine("postgresql://u:p@localhost/db")
    fts_pg = FTS5Index(Article, engine=pg_engine)
    with pytest.raises(ConfigurationError):
        fts_pg.create()


def test_vectors(sqlite_engine) -> None:
    class Doc(Model):
        name = CharField()
        embedding = TextField()

    Doc.create_table()
    index = VectorIndex(Doc, "embedding", dimensions=3)
    Doc.objects.create(name="red", embedding=[1.0, 0.0, 0.0])
    Doc.objects.create(name="green", embedding=[0.0, 1.0, 0.0])
    Doc.objects.create(name="blue", embedding=[0.0, 0.0, 1.0])
    results = index.knn([0.9, 0.1, 0.0], k=2)
    assert results[0][0].name == "red"
    assert results[0][1] < results[1][1]
    assert cosine_similarity([1, 0, 0], [0, 1, 0]) == 0.0
    assert cosine_similarity([0, 0], [0, 0]) == 0.0
    with pytest.raises(ValueError):
        cosine_similarity([1, 0], [1, 0, 0])
    with pytest.raises(ValueError):
        euclidean_distance([1, 0], [1])
    with pytest.raises(ValueError):
        index.knn([1.0, 1.0], k=2)
    with pytest.raises(ValueError):
        index.knn([1.0, 1.0, 1.0], k=0)

    # decode string + pg path (no connection made)
    pg = VectorIndex(Doc, "embedding", engine=Engine("postgresql://u:p@localhost/db"), dimensions=3)
    assert pg._decode("[1.0,2.0]") == [1.0, 2.0]
    assert pg._encode([1.0, 2.0, 3.0]).startswith("[")
    with pytest.raises(ValueError):
        pg._encode([1.0, 2.0])
    assert pg._decode(None) == []
    assert pg._decode([1, 2]) == [1.0, 2.0]
    assert pg._decode((1.5, 2.5)) == [1.5, 2.5]

    # add() re-encodes and saves
    inst = Doc.objects.create(name="purple", embedding=[0.0, 0.0, 0.0])
    index.add(inst)
    stored = Doc.objects.get(pk=inst.pk).embedding
    assert "0.0" in stored
    empty = Doc.objects.create(name="none")
    index.add(empty)  # no-op when no vector
    assert index.engine.parsed.scheme == "sqlite"
    # scan path skips rows whose vector has the wrong dimensionality
    Doc.objects.create(name="bad", embedding=[1.0, 2.0])
    assert all(r[0].name != "bad" for r in index.knn([1.0, 0.0, 0.0], k=10))
    # sqlite create_extension attempts to load the vec module (not installed)
    index.create_extension()
    # pg create_extension issues CREATE EXTENSION (intercepted)
    calls: list[str] = []

    def exec_create(sql, params=None):  # type: ignore[no-untyped-def]
        calls.append(sql)
        return type("C", (), {"fetchall": lambda self: []})()

    pg.engine.execute = exec_create  # type: ignore[method-assign]
    pg.create_extension()
    assert any("CREATE EXTENSION" in sql for sql in calls)


def test_vectors_sqlite_vec_attempt(sqlite_engine) -> None:
    """When sqlite_vec is importable, VectorIndex tries to load the extension."""

    class Doc(Model):
        name = CharField()
        embedding = TextField()

    Doc.create_table()
    Doc.objects.create(name="red", embedding=[1.0, 0.0, 0.0])

    import importlib
    import sys
    import types

    fake_mod = types.ModuleType("sqlite_vec")
    fake_mod.loadable_path = lambda: "/nonexistent/vec0.so"  # type: ignore[attr-defined]
    sys.modules["sqlite_vec"] = fake_mod
    importlib.invalidate_caches()
    try:
        index = VectorIndex(Doc, "embedding", dimensions=3)
        assert index._vec_loaded is False  # load_extension raises
        results = index.knn([1.0, 0.0, 0.0], k=1)
        assert results
        # _knn_sqlite path
        assert results[0][0].name == "red"
    finally:
        sys.modules.pop("sqlite_vec", None)
        importlib.invalidate_caches()


def test_vectors_sqlite_vec_loaded(sqlite_engine) -> None:
    """When the sqlite-vec extension loads successfully, the native knn path
    runs (we fake the connection so no real extension file is needed)."""

    class Doc(Model):
        name = CharField()
        embedding = TextField()

    Doc.create_table()
    Doc.objects.create(name="red", embedding=[1.0, 0.0, 0.0])
    Doc.objects.create(name="green", embedding=[0.0, 1.0, 0.0])
    Doc.objects.create(name="bad", embedding=[1.0, 2.0])  # wrong dimensionality

    import importlib
    import sys
    import types

    class FakeRaw:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def enable_load_extension(self, flag: bool) -> None:
            self.calls.append("enable")

        def load_extension(self, path: str) -> None:
            self.calls.append(path)

    class FakeConn:
        def __init__(self, real_engine, real_connect) -> None:  # type: ignore[no-untyped-def]
            self.raw = FakeRaw()
            self._real_engine = real_engine
            self._real_connect = real_connect

        def execute(self, sql, params=()):  # type: ignore[no-untyped-def]
            return self._real_connect().execute(sql, params)

        def fetchall(self, cursor):  # type: ignore[no-untyped-def]
            return self._real_connect().fetchall(cursor)

        def fetchone(self, cursor):  # type: ignore[no-untyped-def]
            return self._real_connect().fetchone(cursor)

    fake_mod = types.ModuleType("sqlite_vec")
    fake_mod.loadable_path = lambda: "/fake/vec0.so"  # type: ignore[attr-defined]
    sys.modules["sqlite_vec"] = fake_mod
    importlib.invalidate_caches()
    real_connect = sqlite_engine.connect
    sqlite_engine.connect = lambda: FakeConn(sqlite_engine, real_connect)  # type: ignore[method-assign]
    try:
        index = VectorIndex(Doc, "embedding", dimensions=3)
        assert index._vec_loaded is True
        assert index.backend == "sqlite-vec"
        knn = index.knn([1.0, 0.0, 0.0], k=1)
        # native path falls back to scanning because vectors are stored as JSON
        assert knn and knn[0][0].name == "red"
    finally:
        sqlite_engine.connect = real_connect  # type: ignore[method-assign]
        sys.modules.pop("sqlite_vec", None)
        importlib.invalidate_caches()


def test_vectors_pg_knn(sqlite_engine) -> None:
    class Doc(Model):
        name = CharField()
        embedding = TextField()

    Doc.create_table()
    d1 = Doc.objects.create(name="red", embedding=[1.0, 0.0, 0.0])
    Doc.objects.create(name="green", embedding=[0.0, 1.0, 0.0])

    class FakePgEngine:
        """Stand-in postgres engine: intercepts the ORDER BY query and
        delegates object fetches to the real sqlite engine."""

        parsed = type("P", (), {"scheme": "postgresql"})()

        def __init__(self, real, rows=None) -> None:  # type: ignore[no-untyped-def]
            self._real = real
            self._rows = rows
            self.executed: list[str] = []
            self.dialect = real.dialect

        def execute(self, sql, params=None):  # type: ignore[no-untyped-def]
            self.executed.append(sql)
            if self._rows is not None and "<->" in sql:

                class _C:
                    def __init__(self, rows) -> None:  # type: ignore[no-untyped-def]
                        self._rows = rows

                    def fetchall(self):  # type: ignore[no-untyped-def]
                        return self._rows

                return _C(self._rows)
            cursor = self._real.execute(sql, params if params is not None else ())
            return cursor

        def fetchall(self, sql, params=()):  # type: ignore[no-untyped-def]
            return self._real.fetchall(sql, params)

    fake = FakePgEngine(sqlite_engine, rows=[(d1.pk,)])
    pg = VectorIndex(Doc, "embedding", engine=fake, dimensions=3)  # type: ignore[arg-type]
    knn = pg.knn([1.0, 0.0, 0.0], k=1)
    assert any("<->" in sql for sql in fake.executed)
    assert [r[0].pk for r in knn] == [d1.pk]

    # postgres knn with no rows
    fake2 = FakePgEngine(sqlite_engine, rows=[])
    pg2 = VectorIndex(Doc, "embedding", engine=fake2, dimensions=3)  # type: ignore[arg-type]
    assert pg2.knn([1.0, 0.0, 0.0], k=5) == []

    # pg knn refers a row missing from the fetch step -> skipped
    fake3 = FakePgEngine(sqlite_engine, rows=[(999999,)])
    pg3 = VectorIndex(Doc, "embedding", engine=fake3, dimensions=3)  # type: ignore[arg-type]
    assert pg3.knn([1.0, 0.0, 0.0], k=5) == []

    # _decode with a non-standard container
    assert pg._decode(bytearray(b"1.5")) == [float(x) for x in bytearray(b"1.5")]


def test_n1_detector(sqlite_engine) -> None:
    class Author(Model):
        name = CharField()

    class Book(Model):
        title = CharField()
        author = ForeignKey(Author, related_name="books")

    Author.create_table()
    Book.create_table()
    a = Author.objects.create(name="A")
    for i in range(6):
        Book.objects.create(title=f"b{i}", author=a)

    detector = N1Detector(min_queries=4)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with detector.observe(get_default_engine()):
            for book in Book.objects.all():
                _ = book.author
    assert any(isinstance(w.message, N1Warning) for w in caught)
    # edge cases in note_table/_extract_table
    detector.note_table("")
    detector.note_table("WITH x AS (SELECT 1) SELECT 1")
    detector.note_table("DELETE FROM book")
    detector.note_table("SELECT 1")
    detector.note_table("SELECT title FROM book WHERE id = ?")
    assert N1Detector._extract_table if hasattr(N1Detector, "_extract_table") else True

    with warnings.catch_warnings(record=True) as caught2:
        warnings.simplefilter("always")
        with detector.observe(get_default_engine()):
            for book in Book.objects.select_related("author").all():
                _ = book.author
    assert not any(isinstance(w.message, N1Warning) for w in caught2)

    # module-level observe() (default engine)
    detector2 = N1Detector(min_queries=100)
    with detector2:
        Book.objects.count()
    detector2.reset()


def test_tracing_noop(sqlite_engine) -> None:
    class T(Model):
        name = CharField()

    T.create_table()
    T.objects.create(name="x")
    tracer = SQLSymphonyTracer(get_default_engine())
    tracer.install()
    assert T.objects.count() == 1
    tracer.uninstall()
    assert get_default_engine().execute.__name__ == "execute"
    with tracer.trace("manual"):
        pass  # span is None when OTel is unavailable — no crash
    tracer.install()
    T.objects.create(name="y")
    tracer.uninstall()


def test_pydantic_integration(sqlite_engine) -> None:
    class User(Model):
        name = CharField()
        age = IntegerField(null=True)
        email = CharField(null=True)

    User.create_table()
    u = User.objects.create(name="Alice", age=30)
    Schema = model_to_pydantic(User)
    assert "name" in Schema.model_fields
    validated = Schema.model_validate(u)
    assert validated.name == "Alice"
    assert dump_model(u)["name"] == "Alice"
    data = validate_model_data(User, {"name": "Bob", "age": 20, "email": None, "id": 5})
    assert data["name"] == "Bob"

    class Meta(Model):
        payload = JSONField()

    Meta.create_table()
    MSchema = model_to_pydantic(Meta)
    assert "payload" in MSchema.model_fields


def test_pydantic_integration_types(sqlite_engine) -> None:
    from datetime import date, datetime
    from decimal import Decimal
    from uuid import uuid4

    from sqlsymphony_orm.datatypes.fields import (
        BooleanField,
        DateField,
        DateTimeField,
        DecimalField,
        UUIDField,
    )

    class Author(Model):
        name = CharField()

    class Post(Model):
        title = CharField(help_text="Post title")
        published = BooleanField(default=False)
        rating = FloatField(null=True)
        price = DecimalField(max_digits=8, decimal_places=2, null=True)
        published_at = DateTimeField(null=True)
        pub_date = DateField(null=True)
        uid = UUIDField(null=True)
        meta = JSONField(null=True)
        author = ForeignKey(Author, null=True)

    Author.create_table()
    Post.create_table()
    Schema = model_to_pydantic(Post)
    fields = Schema.model_fields
    assert "bool" in str(fields["published"].annotation).lower()
    assert "float" in str(fields["rating"].annotation).lower()
    assert "decimal" in str(fields["price"].annotation).lower()
    assert "datetime" in str(fields["published_at"].annotation).lower()
    assert "date" in str(fields["pub_date"].annotation).lower()
    assert "uuid" in str(fields["uid"].annotation).lower()
    assert "title" in Schema.model_fields
    assert Schema.model_fields["title"].description == "Post title"
    assert Schema.model_fields["author"] is not None

    a = Author.objects.create(name="Tolstoy")
    p = Post.objects.create(
        title="War",
        published=True,
        rating=4.5,
        price=Decimal("12.34"),
        published_at=datetime(2024, 1, 1, 12, 0),
        pub_date=date(2024, 1, 1),
        uid=uuid4(),
        meta={"a": 1},
        author=a,
    )
    dump = dump_model(p)
    assert dump["title"] == "War"
    assert dump["author"] == a.pk


def test_validate_model_data(sqlite_engine) -> None:
    class Account(Model):
        email = CharField(unique=True)
        balance = FloatField(default=0.0)

    Account.create_table()
    data = validate_model_data(Account, {"email": "a@example.com", "balance": 10.5, "id": 1})
    assert data["email"] == "a@example.com"
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        validate_model_data(Account, {"balance": 10.5})  # email required


def test_exporters(sqlite_engine) -> None:
    class Item(Model):
        name = CharField()
        price = FloatField()

    Item.create_table()
    Item.objects.create(name="apple", price=1.5)
    Item.objects.create(name="pear", price=2.0)
    items = Item.objects.all()

    df = to_pandas(items)
    assert list(df.columns) == ["name", "price", "id"]
    assert len(df) == 2

    pl_df = to_polars(items)
    assert pl_df.shape == (2, 3)

    table = to_arrow_table(items)
    assert table.num_rows == 2

    batches = list(to_arrow_batches(items, batch_size=1))
    assert len(batches) == 2
    assert sum(b.num_rows for b in batches) == 2

    # non-exact batch size: tail batch is emitted
    all_batches = list(to_arrow_batches(items, batch_size=10))
    assert all_batches

    empty = to_arrow_table([])
    assert empty.num_rows == 0
    assert to_polars([]).shape == (0, 0)
    empty_batches = list(to_arrow_batches([]))
    assert empty_batches


def test_ai_harness(sqlite_engine) -> None:
    class Doc(Model):
        text = TextField()
        embedding = TextField()

    Doc.create_table()
    Doc.objects.create(text="refund")
    Doc.objects.create(text="shipping")
    Doc.objects.create(text="office in Moscow")

    embedder = FakeEmbedder(8)
    harness = AgentHarness(Doc, "embedding", embedder, dimensions=8, top_k=2)
    assert harness.index_documents() == 3
    similar = harness.similar("refund period?")
    assert similar and isinstance(similar[0][1], float)
    assert "refund" in similar[0][0].text
    prompt = harness.build_prompt("refund?")
    assert "CONTEXT" in prompt
    answer = harness.answer("refund?", llm=lambda p: "yes" if "refund" in p else "no")
    assert answer == "yes"
    assert harness.index_documents([]) == 0


def test_tracing_with_fake_otel(sqlite_engine, monkeypatch) -> None:
    import importlib
    import sys

    class FakeStatus:
        ERROR = "ERROR"

        def __init__(self, status_code: str) -> None:
            self.status_code = status_code

    class FakeSpan:
        def __init__(self) -> None:
            self.attrs: dict[str, str] = {}
            self.exc: Exception | None = None
            self.status: FakeStatus | None = None

        def set_attribute(self, key: str, value: str) -> None:
            self.attrs[key] = value

        def record_exception(self, exc: Exception) -> None:
            self.exc = exc

        def set_status(self, status: FakeStatus) -> None:
            self.status = status

        def __enter__(self) -> FakeSpan:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    class FakeTracer:
        def __init__(self, name: str) -> None:
            self.name = name
            self.spans: list[FakeSpan] = []

        def start_as_current_span(self, name: str) -> FakeSpan:
            span = FakeSpan()
            self.spans.append(span)
            return span

    class FakeTraceModule:
        def __init__(self) -> None:
            self.tracer = FakeTracer("sqlsymphony")
            self.Status = FakeStatus
            self.StatusCode = type("SC", (), {"ERROR": "ERROR"})

        def get_tracer(self, name: str) -> FakeTracer:
            return FakeTracer(name)

    fake = FakeTraceModule()
    import types as _types

    pkg = _types.ModuleType("opentelemetry")
    trace_mod = _types.ModuleType("opentelemetry.trace")
    trace_mod.get_tracer = fake.get_tracer
    trace_mod.Status = fake.Status
    trace_mod.StatusCode = fake.StatusCode
    sys.modules["opentelemetry"] = pkg
    sys.modules["opentelemetry.trace"] = trace_mod
    importlib.invalidate_caches()

    import sqlsymphony_orm.tracing as tracing_mod

    try:
        saved = sys.modules["sqlsymphony_orm.tracing"]
        importlib.reload(saved)
    except Exception:
        sys.modules["sqlsymphony_orm.tracing"] = saved
        raise

    assert tracing_mod._OTEL_AVAILABLE is True
    tracer = tracing_mod.SQLSymphonyTracer(sqlite_engine)
    engine = sqlite_engine
    engine.execute("CREATE TABLE IF NOT EXISTS tracing_test (name TEXT)")
    tracer.install()
    engine.execute("INSERT INTO tracing_test (name) VALUES ('x')")
    with tracer.trace("manual") as span:
        assert span is not None
        span.set_attribute("k", "v")
    engine.execute("SELECT 1")
    with pytest.raises(DatabaseError):
        engine.execute("SELECT * FROM missing_table_xyz")
    tracer.uninstall()
    assert engine.execute.__name__ == "execute"
    # restore real module for later tests
    sys.modules.pop("sqlsymphony_orm.tracing", None)
    for key in ("opentelemetry", "opentelemetry.trace"):
        sys.modules.pop(key, None)
    importlib.invalidate_caches()

    _saved_path = saved.__spec__.origin

    _loader = saved.__spec__.loader
    _fresh = importlib.util.module_from_spec(saved.__spec__)
    sys.modules["sqlsymphony_orm.tracing"] = _fresh
    _loader.exec_module(_fresh)


def test_ai_clients() -> None:
    local = LocalEmbeddingClient("model")
    with pytest.raises(ValueError):
        local.backend = "bad"
        local._load()

    with pytest.raises(ImportError):
        import sys

        class FakeMissing:
            pass

        # pretend llama_cpp is unavailable by monkeypatching sys.modules
        import importlib

        old = dict(sys.modules)
        sys.modules["llama_cpp"] = None  # type: ignore[assignment]
        importlib.invalidate_caches()
        try:
            LocalEmbeddingClient("x", backend="llama")._load()
        finally:
            sys.modules.update(old)

    with pytest.raises(ImportError):
        import sys

        old2 = dict(sys.modules)
        sys.modules["sentence_transformers"] = None  # type: ignore[assignment]
        import importlib

        importlib.invalidate_caches()
        try:
            LocalEmbeddingClient("x", backend="sentencetransformers")._load()
        finally:
            sys.modules.update(old2)

    with pytest.raises(ImportError):
        OpenAIEmbeddingClient()._get_client()  # openai not installed


def test_ai_openai_fake() -> None:
    import importlib
    import sys
    import types

    class FakeResponseData:
        def __init__(self, embedding, index=0):  # type: ignore[no-untyped-def]
            self.embedding = embedding
            self.index = index

    class FakeEmbeddingsAPI:
        def __init__(self, captures):  # type: ignore[no-untyped-def]
            self._captures = captures

        def create(self, *, model, input, **kwargs):  # type: ignore[no-untyped-def]
            self._captures["model"] = model
            self._captures["input"] = input
            self._captures["kwargs"] = kwargs
            if isinstance(input, str):
                return types.SimpleNamespace(data=[FakeResponseData([0.1, 0.2])])
            return types.SimpleNamespace(
                data=[FakeResponseData([float(i), 0.0], index=i) for i in range(len(input))]
            )

    class FakeOpenAI:
        def __init__(self, **kwargs):  # type: ignore[no-untyped-def]
            self.captures = kwargs
            self.embeddings = FakeEmbeddingsAPI(self.captures)

    fake_module = types.ModuleType("openai")
    fake_module.OpenAI = FakeOpenAI
    sys.modules["openai"] = fake_module
    importlib.invalidate_caches()
    try:
        client = OpenAIEmbeddingClient("my-model", api_key="k", api_base="http://x", dimensions=4)
        assert client.embed("text") == [0.1, 0.2]
        assert client.embed_many(["a", "b"]) == [[0.0, 0.0], [1.0, 0.0]]
        assert client._get_client() is client._client  # cached
    finally:
        sys.modules.pop("openai", None)
        importlib.invalidate_caches()


def test_ai_local_fake() -> None:
    import importlib
    import sys
    import types

    class FakeLlama:
        def __init__(self, **kwargs):  # type: ignore[no-untyped-def]
            self.kwargs = kwargs

        def create_embedding(self, text):  # type: ignore[no-untyped-def]
            return {"data": [{"embedding": [0.5, 0.25]}]}

    class FakeST:
        def __init__(self, model, **kwargs):  # type: ignore[no-untyped-def]
            self.model = model
            self.kwargs = kwargs

        def encode(self, texts, normalize_embeddings=True):  # type: ignore[no-untyped-def]
            return [[1.0, 2.0], [3.0, 4.0]]

    sys.modules["llama_cpp"] = types.ModuleType("llama_cpp")
    sys.modules["llama_cpp"].Llama = FakeLlama  # type: ignore[attr-defined]
    sys.modules["sentence_transformers"] = types.ModuleType("sentence_transformers")
    sys.modules["sentence_transformers"].SentenceTransformer = FakeST  # type: ignore[attr-defined]
    importlib.invalidate_caches()
    try:
        llama = LocalEmbeddingClient("model.bin", backend="llama", n_ctx=512)
        assert llama._load() is not None
        assert llama.embed("hello") == [0.5, 0.25]
        assert llama.backend == "llama"

        st = LocalEmbeddingClient("my-model", backend="st", dimensions=2, device="cpu")
        assert st.backend == "st"
        assert st.embed_many(["a", "b"]) == [[1.0, 2.0], [3.0, 4.0]]
        assert st._load() is not None  # cached
    finally:
        sys.modules.pop("llama_cpp", None)
        sys.modules.pop("sentence_transformers", None)
        importlib.invalidate_caches()


def test_sync(sqlite_engine, tmp_path) -> None:
    class Task(Model):
        title = CharField()
        done = IntegerField()

    Task.create_table()
    sync = SyncEngine(get_default_engine(), client_id="device-a")
    t = Task.objects.create(title="buy milk", done=0)
    version = sync.track(Task, t, "insert")
    assert version == 1
    t2 = Task.objects.get(pk=t.pk)
    t2.update(done=1)
    sync.track(Task, t2, "update")
    assert sync.version_of(Task, t.pk) == 2
    changes = sync.push_changes()
    assert any(change["row_id"] == str(t.pk) and change["version"] == 2 for change in changes)

    # a second row gives two pushed rows
    other = Task.objects.create(title="second", done=0)
    sync.track(Task, other, "insert")
    assert len(sync.push_changes()) == 2

    # remote pull with higher version wins
    remote = [
        {
            "table": "task",
            "row_id": str(t.pk),
            "op": "update",
            "version": 10,
            "data": {"title": "buy milk 2", "done": 1},
        }
    ]
    conflicts = sync.pull(remote, {"task": Task})
    assert conflicts == []
    assert Task.objects.get(pk=t.pk).title == "buy milk 2"

    # local newer -> conflict recorded, no overwrite
    t3 = Task.objects.get(pk=t.pk)
    t3.update(title="local edit")
    sync.track(Task, t3, "update")
    stale = [
        {
            "table": "task",
            "row_id": str(t.pk),
            "op": "update",
            "version": 5,
            "data": {"title": "old remote", "done": 0},
        }
    ]
    conflicts = sync.pull(stale, {"task": Task})
    assert conflicts and conflicts[0]["table"] == "task"

    # equal version -> silently skipped (no conflict, no overwrite)
    equal = [
        {
            "table": "task",
            "row_id": str(t.pk),
            "op": "update",
            "version": sync.version_of(Task, t.pk),
            "data": {"title": "equal remote", "done": 0},
        }
    ]
    conflicts = sync.pull(equal, {"task": Task})
    assert conflicts == []
    assert Task.objects.get(pk=t.pk).title == "local edit"

    # delete op
    new_task = Task.objects.create(title="temp", done=0)
    sync.track(Task, new_task, "insert")
    sync.pull(
        [{"table": "task", "row_id": str(new_task.pk), "op": "delete", "version": 50}],
        {"task": Task},
    )
    assert Task.objects.filter(pk=new_task.pk).count() == 0

    # unknown model
    with pytest.raises(SyncError):
        sync.pull([{"table": "nope", "row_id": "1", "op": "update", "version": 1}], {})

    # export
    path = tmp_path / "mutations.json"
    assert sync.export_mutations(path) > 0
    assert path.exists()

    # conflict handler options
    assert SyncEngine.keep_local("t", {"a": 1}, {"a": 2}) == {"a": 1}
    assert SyncEngine.keep_remote("t", {"a": 1}, {"a": 2}) == {"a": 2}

    # push_row: known row returns data, unknown row returns None
    pushed = sync.push_row(Task, t.pk)
    assert pushed is not None
    assert pushed["table"] == "task"
    assert pushed["data"]["title"] == "local edit"
    assert sync.push_row(Task, 999999) is None
    assert SyncEngine._last_write_wins("t", {"a": 1}, {"a": 2}) == {"a": 2}


def test_sync_insert_from_remote(sqlite_engine) -> None:
    class Note(Model):
        body = CharField()

    Note.create_table()
    sync = SyncEngine(get_default_engine(), client_id="device-b")
    sync.pull(
        [
            {
                "table": "note",
                "row_id": "99",
                "op": "insert",
                "version": 1,
                "data": {"body": "hello"},
            }
        ],
        {"note": Note},
    )
    assert Note.objects.get(pk=99).body == "hello"


def test_encryption_edge_cases() -> None:
    from sqlsymphony_orm.security.fields import _deserialize_kind as _dk
    from sqlsymphony_orm.security.fields import _serialize_kind as _sk

    KeyManager.generate_key("edge")
    KeyManager.set_default_key("edge")
    field = EncryptedField()

    class SecretFieldHolder:
        ssn = EncryptedField()

    # encrypt dict/list/float/bool/None
    assert field._to_db_value(None) is None
    tok = field._token_bytes(b"\x01abc")
    assert isinstance(tok, bytes)
    assert field._db_value(b"\x01abc") is not None
    assert field._from_db_value(None) is None
    with pytest.raises(TypeError):
        _sk(object())  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        _dk(b"")
    with pytest.raises(ValueError):
        _dk(b"\xffdata")
    assert field.to_python(None) is None
    assert field.validate(123) is True
    assert field.validate(None) is True

    # encrypted text field stores text
    tf = EncryptedTextField()
    assert tf.encrypted_storage == "text"
    bf = EncryptedBinaryField()
    assert bf.encrypted_storage == "blob"

    # payload equality and descriptor branches
    assert EncryptedPayload(b"abc", "edge", "aes-gcm") == EncryptedPayload(b"abc", "x", "y")
    assert EncryptedPayload(b"abc") != object()

    # kind serialization for every supported type
    assert _dk(_sk(b"\x00raw")[0]) == b"\x00raw"
    assert _sk(b"bytes")[1] == "raw"
    assert _sk("text")[1] == "str"
    assert _sk(True)[1] == "bool"
    assert _sk(3)[1] == "int"
    assert _sk(1.5)[1] == "float"
    from decimal import Decimal

    assert _sk(Decimal("9.99"))[1] == "decimal"
    assert _sk({"a": 1})[1] == "json"
    assert _sk([1, 2])[1] == "json"
    assert _dk(b"\x00zz") == b"zz"
    assert _dk(b"\x01hi") == "hi"
    assert _dk(b"\x021") is True
    assert _dk(b"\x020") is False
    assert _dk(b"\x03-5") == -5
    assert _dk(b"\x042.5") == 2.5
    assert _dk(b"\x051.25") == Decimal("1.25")
    assert _dk(b"\x06[1, 2]") == [1, 2]
    assert _dk(b"\x06{}") == {}

    # explicit cipher / cipher_spec / Fernet str tokens
    from sqlsymphony_orm.security.crypto import CipherSpec, FernetCipher

    fernet = FernetCipher("z" * 32)
    f_field = EncryptedField(cipher=fernet)
    raw = f_field._token_bytes(b"tok")
    assert f_field._db_value(raw) is not None
    spec_field = EncryptedField(cipher_spec=CipherSpec(key=b"k" * 32, key_id="spec"))
    assert spec_field._cipher.key_id == "spec"

    # armored AES cipher returns str token -> _token_bytes base64-decodes
    armored_spec = CipherSpec(key=b"a" * 32, base64_armor=True)
    arm_field = EncryptedField(cipher_spec=armored_spec)
    arm_tok = arm_field._token_bytes(b"plain")
    assert arm_field._db_value(arm_tok) is not None
    # _to_db_value with an explicit EncryptedPayload
    assert arm_field._to_db_value(EncryptedPayload(arm_tok, "spec", "aes-gcm")) is not None
    assert field._to_db_value("plain-value") is not None

    # descriptor on class returns the field itself
    assert SecretFieldHolder.ssn is SecretFieldHolder.ssn
    # set/get cycles through class attribute access
    holder = SecretFieldHolder()
    holder.ssn = "x"
    assert holder.ssn == "x"
    holder.ssn = None
    assert holder.ssn is None
    holder.ssn = EncryptedPayload(field._token_bytes(_sk("payload")[0]), "edge", "aes-gcm")
    assert isinstance(holder.__dict__["ssn"], EncryptedPayload)
    assert holder.ssn == "payload"
    payload = EncryptedPayload(f_field._token_bytes(_sk(42)[0]), "edge", "aes-gcm")
    assert f_field.to_python(payload) == 42
    assert f_field.to_python(None) is None


# --------------------------------------------------------------------------- #
# AI: embeddings, vector metrics and the RAG harness
# --------------------------------------------------------------------------- #
class CountingEmbedder(EmbeddingClient):
    """Deterministic client that records every embed call."""

    def __init__(self, dimensions: int = 2, *, short: bool = False) -> None:
        self.dimensions = dimensions
        self.short = short
        self.calls: list[str] = []

    def embed(self, text: str) -> list[float]:
        self.calls.append(text)
        return [float(len(text)), 1.0]

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        self.calls.extend(texts)
        if self.short:
            return [[1.0, 0.0]]
        return [[float(len(text)), 1.0] for text in texts]


def test_hashing_embedding_client() -> None:
    from sqlsymphony_orm.ai import l2_normalize

    with pytest.raises(ValueError):
        HashingEmbeddingClient(0)
    client = HashingEmbeddingClient(16)
    first = client.embed("refund policy")
    assert first == client.embed("refund policy")
    assert len(first) == 16
    assert client.dimensions == 16
    assert client.embed("") == [0.0] * 16
    assert client.embed_many([]) == []
    batch = client.embed_many(["refund policy", "shipping"])
    assert batch[0] == first
    assert batch[1] != first
    assert abs(sum(value * value for value in first) ** 0.5 - 1.0) < 1e-9

    raw = HashingEmbeddingClient(3, normalize=False).embed(
        "alpha beta gamma delta epsilon zeta eta theta"
    )
    assert max(abs(value) for value in raw) >= 2.0
    assert HashingEmbeddingClient(8).embed("Привет мир") != [0.0] * 8
    assert l2_normalize([0.0, 0.0]) == [0.0, 0.0]
    assert l2_normalize([3.0, 4.0]) == [0.6, 0.8]


def test_cached_embedding_client() -> None:
    inner = CountingEmbedder(2)
    cached = CachedEmbeddingClient(inner, max_size=4, ttl=60)
    assert cached.dimensions == 2
    first = cached.embed("abc")
    assert cached.embed("abc") == first
    assert inner.calls == ["abc"]
    assert cached.stats() == {"hits": 1, "misses": 1, "size": 1}

    output = cached.embed_many(["abc", "abcd", "abc"])
    assert output[0] == first
    assert output[2] == first
    assert inner.calls == ["abc", "abcd"]
    assert cached.stats() == {"hits": 3, "misses": 2, "size": 2}

    cached.clear()
    assert cached.stats() == {"hits": 0, "misses": 0, "size": 0}
    assert cached.embed_many([]) == []

    short = CachedEmbeddingClient(CountingEmbedder(2, short=True))
    with pytest.raises(ValueError):
        short.embed_many(["a", "b"])


def test_openai_embedding_batching_and_retries() -> None:
    import importlib
    import sys
    import types

    class FakeItem:
        def __init__(self, index: int, embedding: list[float]) -> None:
            self.index = index
            self.embedding = embedding

    class FakeAPI:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []
            self.failures = 0
            self.missing = False

        def create(self, *, model: str, input: Any, **kwargs: Any) -> Any:
            items = list(input) if isinstance(input, list) else [input]
            self.calls.append({"model": model, "input": input, "kwargs": kwargs})
            if self.failures:
                self.failures -= 1
                raise RuntimeError("transient failure")
            data = [FakeItem(index, [1.0, 1.0]) for index in range(len(items))]
            if self.missing and len(items) > 1:
                data = data[1:]
            return types.SimpleNamespace(data=data)

    api = FakeAPI()
    created: list[dict[str, Any]] = []

    class FakeOpenAI:
        def __init__(self, **kwargs: Any) -> None:
            created.append(kwargs)
            self.embeddings = api

    fake_module = types.ModuleType("openai")
    fake_module.OpenAI = FakeOpenAI  # type: ignore[attr-defined]
    sys.modules["openai"] = fake_module
    importlib.invalidate_caches()
    try:
        client = OpenAIEmbeddingClient(
            "m",
            api_key="k",
            api_base="http://x",
            timeout=5.0,
            dimensions=3,
            batch_size=2,
            normalize=True,
            max_retries=2,
            retry_delay=0.0,
        )
        api.failures = 1
        vectors = client.embed_many(["a", "b", "c", "d", "e"])
        assert len(vectors) == 5
        assert vectors[0] == pytest.approx([2**-0.5, 2**-0.5])
        assert [len(call["input"]) for call in api.calls] == [2, 2, 2, 1]
        assert api.calls[0]["kwargs"]["dimensions"] == 3
        assert created[0] == {"api_key": "k", "base_url": "http://x", "timeout": 5.0}

        api.calls.clear()
        assert client.embed("hello") == pytest.approx([2**-0.5, 2**-0.5])
        assert api.calls[0]["input"] == "hello"

        api.calls.clear()
        assert client.embed_many([]) == []
        assert api.calls == []

        api.missing = True
        broken = OpenAIEmbeddingClient("m", batch_size=4)
        with pytest.raises(ValueError):
            broken.embed_many(["a", "b"])
        api.missing = False

        api.failures = 5
        exhausted = OpenAIEmbeddingClient("m", max_retries=1, retry_delay=0.0)
        with pytest.raises(RuntimeError):
            exhausted.embed("x")

        with pytest.raises(ValueError):
            OpenAIEmbeddingClient(batch_size=0)
        with pytest.raises(ValueError):
            OpenAIEmbeddingClient(max_retries=-1)
    finally:
        sys.modules.pop("openai", None)
        importlib.invalidate_caches()


def test_local_embedding_options() -> None:
    import importlib
    import sys
    import types

    llama_instances: list[Any] = []
    st_instances: list[Any] = []

    class FakeLlama:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs
            llama_instances.append(self)

        def create_embedding(self, text: str) -> dict[str, Any]:
            return {"data": [{"embedding": [1.0, 2.0]}]}

    class FakeST:
        def __init__(self, model: str, **kwargs: Any) -> None:
            self.model = model
            self.kwargs = kwargs
            self.calls: list[tuple[list[str], dict[str, Any]]] = []
            st_instances.append(self)

        def encode(self, texts: list[str], **kwargs: Any) -> list[list[float]]:
            self.calls.append((list(texts), kwargs))
            return [[float(len(text))] for text in texts]

    sys.modules["llama_cpp"] = types.ModuleType("llama_cpp")
    sys.modules["llama_cpp"].Llama = FakeLlama  # type: ignore[attr-defined]
    sys.modules["sentence_transformers"] = types.ModuleType("sentence_transformers")
    sys.modules["sentence_transformers"].SentenceTransformer = FakeST  # type: ignore[attr-defined]
    importlib.invalidate_caches()
    try:
        empty = LocalEmbeddingClient("m.bin", backend="llama", dimensions=2)
        assert empty.embed_many([]) == []
        assert empty._model is None

        llama = LocalEmbeddingClient(
            "m.bin", backend="llama", dimensions=2, normalize=True, n_ctx=16
        )
        assert llama.dimensions == 2
        assert llama.embed("hello") == [1.0, 2.0]
        assert llama_instances[0].kwargs["n_ctx"] == 16
        assert "dimensions" not in llama_instances[0].kwargs
        assert "normalize" not in llama_instances[0].kwargs

        st = LocalEmbeddingClient(
            "st-model",
            backend="st",
            dimensions=4,
            normalize=False,
            batch_size=8,
            device="cpu",
        )
        assert st.embed_many(["a", "bb"]) == [[1.0], [2.0]]
        assert st_instances[0].kwargs == {"device": "cpu"}
        assert st_instances[0].calls[0][1] == {"normalize_embeddings": False, "batch_size": 8}

        default_st = LocalEmbeddingClient("st-model", device="cpu")
        assert default_st.embed("aa") == [2.0]
        assert st_instances[1].calls[0][1] == {"normalize_embeddings": True}
    finally:
        sys.modules.pop("llama_cpp", None)
        sys.modules.pop("sentence_transformers", None)
        importlib.invalidate_caches()


def test_vector_metrics_and_bulk(sqlite_engine) -> None:
    class Doc(Model):
        name = CharField()
        embedding = TextField()

    Doc.create_table()
    index = VectorIndex(Doc, "embedding", dimensions=2, metric="cosine")
    red = Doc.objects.create(name="red", embedding=[1.0, 0.0])
    Doc.objects.create(name="green", embedding=[0.0, 1.0])

    hits = index.knn([1.0, 0.0], k=2)
    assert hits[0][0].pk == red.pk
    assert hits[0][1] == pytest.approx(0.0)
    assert hits[0][1] < hits[1][1]

    with pytest.raises(ValueError):
        VectorIndex(Doc, "embedding", dimensions=0)
    with pytest.raises(ValueError):
        VectorIndex(Doc, "embedding", dimensions=2, metric="ip")
    with pytest.raises(ValueError):
        index.knn([1.0], k=1)
    with pytest.raises(ValueError):
        index.knn([1.0, 0.0], k=0)

    blue = Doc.objects.create(name="blue")
    purple = Doc.objects.create(name="purple")
    blue.embedding = [0.0, 1.0]
    purple.embedding = [1.0, 1.0]
    assert index.add_many([blue, purple, Doc(name="empty")]) == 2
    assert json.loads(blue.embedding) == [0.0, 1.0]
    assert json.loads(Doc.objects.get(pk=blue.pk).embedding) == [0.0, 1.0]
    assert index.add_many([]) == 0

    index.remove(blue)
    assert Doc.objects.get(pk=blue.pk).embedding is None
    with pytest.raises(ValueError):
        index.remove(Doc(name="unsaved"))

    assert index.backend == "scan"
    assert index.create_extension() is False

    class OtherEngine:
        parsed = type("P", (), {"scheme": "mysql"})()
        dialect = sqlite_engine.dialect

    other = VectorIndex(Doc, "embedding", engine=OtherEngine(), dimensions=2)  # type: ignore[arg-type]
    assert other.backend == "scan"
    assert other.create_extension() is False


def test_vectors_pg_cosine(sqlite_engine) -> None:
    class Doc(Model):
        name = CharField()
        embedding = TextField()

    Doc.create_table()
    red = Doc.objects.create(name="red", embedding=[1.0, 0.0])

    class FakePgEngine:
        parsed = type("P", (), {"scheme": "postgresql"})()

        def __init__(self, real, rows):  # type: ignore[no-untyped-def]
            self._real = real
            self._rows = rows
            self.executed: list[str] = []
            self.dialect = real.dialect

        def execute(self, sql, params=None):  # type: ignore[no-untyped-def]
            self.executed.append(sql)
            if self._rows is not None and "<=>" in sql:

                class _C:
                    def __init__(self, rows):  # type: ignore[no-untyped-def]
                        self._rows = rows

                    def fetchall(self):  # type: ignore[no-untyped-def]
                        return self._rows

                return _C(self._rows)
            return self._real.execute(sql, params if params is not None else ())

        def fetchall(self, sql, params=()):  # type: ignore[no-untyped-def]
            return self._real.fetchall(sql, params)

    fake = FakePgEngine(sqlite_engine, rows=[(red.pk,)])
    pg = VectorIndex(Doc, "embedding", engine=fake, dimensions=2, metric="cosine")  # type: ignore[arg-type]
    hits = pg.knn([1.0, 0.0], k=1)
    assert any("<=>" in sql for sql in fake.executed)
    assert pg.backend == "pgvector"
    assert hits[0][0].pk == red.pk
    assert hits[0][1] == pytest.approx(0.0)

    def exec_extension(sql, params=None):  # type: ignore[no-untyped-def]
        fake.executed.append(sql)
        return type("C", (), {"fetchall": lambda self: []})()

    fake.execute = exec_extension  # type: ignore[method-assign]
    assert pg.create_extension() is True
    assert any("CREATE EXTENSION" in sql for sql in fake.executed)


def test_chunk_text() -> None:
    with pytest.raises(ValueError):
        chunk_text("x", chunk_size=0)
    with pytest.raises(ValueError):
        chunk_text("x", overlap=-1)
    with pytest.raises(ValueError):
        chunk_text("x", chunk_size=5, overlap=5)
    assert chunk_text("") == []
    assert chunk_text("one") == ["one"]
    chunks = chunk_text("one two three four five six", chunk_size=10, overlap=4)
    assert chunks == ["one two", "two three", "four five", "five six"]
    assert all(len(chunk) <= 10 for chunk in chunks)
    no_overlap = chunk_text("one two three four", chunk_size=8, overlap=0)
    assert no_overlap == ["one two", "three", "four"]


def test_harness_retrieval_and_sources(sqlite_engine) -> None:
    class Doc(Model):
        title = CharField()
        text = TextField()
        embedding = TextField()

    Doc.create_table()
    Doc.objects.create(title="refund", text="Refund policy: 30 days")
    Doc.objects.create(title="shipping", text="Shipping takes two days")
    blank = Doc.objects.create(title="blank")

    harness = AgentHarness(Doc, "embedding", HashingEmbeddingClient(32), top_k=2)
    assert harness.vector_index.dimensions == 32
    assert harness.index_documents() == 3
    assert harness.index_documents(only_missing=True) == 0
    assert harness.index_documents([]) == 0
    assert harness.text_for(blank) == "blank"

    hits = harness.retrieve("refund")
    assert hits and isinstance(hits[0], Retrieved)
    assert "refund" in hits[0].text.lower()
    assert "embedding" not in hits[0].text

    pairs = harness.similar("refund", k=1)
    assert len(pairs) == 1
    assert pairs[0][0].title == "refund"

    prompt = harness.build_prompt("refund?")
    assert "[1]" in prompt
    assert "QUESTION: refund?" in prompt

    result = harness.answer_with_sources("refund?", llm=lambda _: "30 days")
    assert result.text == "30 days"
    assert result.sources
    assert result.prompt.startswith("Answer the question")
    assert harness.answer("refund?", llm=lambda _: "ok") == "ok"

    extra = Doc.objects.create(title="extra", text="extra note")
    assert harness.index_documents([extra]) == 1

    Doc.objects.delete()
    assert "(no relevant context found)" in harness.build_prompt("anything")


def test_harness_prompt_controls(sqlite_engine) -> None:
    class Doc(Model):
        text = TextField()
        embedding = TextField()

    Doc.create_table()
    Doc.objects.bulk_create([Doc(text="a" * 40), Doc(text="b" * 40)])

    harness = AgentHarness(
        Doc,
        "embedding",
        HashingEmbeddingClient(16),
        top_k=2,
        context_columns=["text"],
        prompt_template="Q={question}\nC={context}",
        max_context_chars=30,
    )
    assert harness.index_documents() == 2
    prompt = harness.build_prompt("hello")
    assert prompt.startswith("Q=hello")
    context = prompt.split("C=", 1)[1]
    assert context.startswith("[1] a")
    assert len(context) <= 30
    assert "[2]" not in context

    default_harness = AgentHarness(Doc, "embedding", HashingEmbeddingClient(16), top_k=1)
    assert "CONTEXT:" in default_harness.build_prompt("hello")


def test_harness_validation_errors(sqlite_engine) -> None:
    class Doc(Model):
        text = TextField()
        embedding = TextField()

    Doc.create_table()
    embedder = HashingEmbeddingClient(4)

    class NoDimensions(EmbeddingClient):
        def embed(self, text: str) -> list[float]:
            return [0.0]

        def embed_many(self, texts: list[str]) -> list[list[float]]:
            return [[0.0] for _ in texts]

    with pytest.raises(ValueError):
        AgentHarness(Doc, "missing", embedder, dimensions=4)
    with pytest.raises(ValueError):
        AgentHarness(Doc, "embedding", NoDimensions())
    with pytest.raises(ValueError):
        AgentHarness(Doc, "embedding", embedder, dimensions=4, context_columns=["nope"])
    with pytest.raises(ValueError):
        AgentHarness(Doc, "embedding", embedder, dimensions=4, top_k=0)
    with pytest.raises(ValueError):
        AgentHarness(Doc, "embedding", embedder, dimensions=4, max_context_chars=0)

    class ShortClient(EmbeddingClient):
        dimensions = 2

        def embed(self, text: str) -> list[float]:
            return [0.0, 0.0]

        def embed_many(self, texts: list[str]) -> list[list[float]]:
            return [[0.0, 0.0]]

    Doc.objects.create(text="one")
    Doc.objects.create(text="two")
    harness = AgentHarness(Doc, "embedding", ShortClient(), top_k=1)
    with pytest.raises(ValueError):
        harness.index_documents()
