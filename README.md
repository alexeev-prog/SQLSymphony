# SQLSymphony ORM

<p align="center">
  <strong>A small, typed, multi-backend SQL ORM for Python 3.12+</strong><br>
  SQLite · PostgreSQL · MySQL/MariaDB
</p>

<p align="center">
  <a href="https://github.com/alexeev-prog/SQLSymphony/actions/workflows/ci.yml"><img src="https://github.com/alexeev-prog/SQLSymphony/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://pypi.org/project/sqlsymphony-orm/"><img src="https://img.shields.io/pypi/v/sqlsymphony-orm.svg" alt="PyPI"></a>
  <a href="https://github.com/alexeev-prog/SQLSymphony/blob/main/LICENSE"><img src="https://img.shields.io/github/license/alexeev-prog/SQLSymphony.svg" alt="License"></a>
  <img src="https://img.shields.io/badge/python-3.12%20%7C%203.13-blue.svg" alt="Python 3.12 | 3.13">
</p>

SQLSymphony is a lightweight ORM with a Pythonic model API, safe bound
parameters, relationships, indexes, transactions and a small migration tool.
It is designed for small services, desktop applications, prototypes and
teaching: the whole runtime is auditable, typed and covered by tests.

```python
from sqlsymphony_orm import CharField, IntegerField, Model, configure

configure("sqlite:///app.db")


class User(Model):
    name = CharField(max_length=80, null=False, index=True)
    age = IntegerField(default=0)


User.create_table()
alice = User.objects.create(name="Alice", age=31)
print(User.objects.filter(age__gte=18).order_by("-age").values_list("name", flat=True))
```

## Why SQLSymphony

- **Typed and small.** The package ships `py.typed`, passes `mypy`, and uses
  Python 3.12+ features such as PEP 695 type aliases, `StrEnum` and `Self`.
- **Three real backends.** SQLite works out of the box; PostgreSQL and MySQL
  are optional extras with the same model/query API.
- **Safe by default.** Values are always sent as bound parameters; identifiers
  are quoted by the active dialect.
- **Batteries included.** Fields, foreign keys, one-to-one and many-to-many
  relations, indexes, unique/check constraints, transactions with nested
  savepoints, migrations, hashing, slug generation and change auditing.
- **Async without a rewrite.** `AsyncEngine`/`AsyncManager` wrap the same
  synchronous drivers in a thread pool, so every backend gets `await` support.
- **Operational tools.** Connection pooling, encrypted fields, password
  hashing, SQLite backups and WAL, integrity checks and a connection-free
  schema-diff migration autogenerator.
- **Search and AI helpers.** FTS5 full-text search, L2/cosine vector search,
  offline/OpenAI/local embeddings with caching, chunked retrieval-augmented
  prompts with citations, and dataframe export.
- **Observability.** `select_related` eager loading, N+1 detection,
  `EXPLAIN` plans, an LRU/TTL cache and OpenTelemetry tracing.
- **100% test coverage.** Every source line is exercised by the test suite,
  including both optional drivers (with fakes) and error paths.

## Installation

With [uv](https://docs.astral.sh/uv/) (recommended):

```bash
uv add sqlsymphony-orm

# PostgreSQL
uv add "sqlsymphony-orm[postgres]"

# MySQL / MariaDB
uv add "sqlsymphony-orm[mysql]"

# Both drivers
uv add "sqlsymphony-orm[all]"
```

With pip:

```bash
pip install sqlsymphony-orm
pip install "sqlsymphony-orm[postgres]"
```

Python **3.12** or **3.13** is required.

## Database URLs

```python
from sqlsymphony_orm import configure

configure("sqlite:///app.db")  # relative file
configure("sqlite:///:memory:")  # in-memory database
configure("postgresql://user:secret@localhost:5432/app?sslmode=require")
configure("mysql://user:secret@localhost:3306/app?charset=utf8mb4")
configure("mariadb://user:secret@localhost:3306/app")
```

`configure()` registers a default engine. A model can also select its own
database:

```python
from sqlsymphony_orm import Model, TextField


class AuditLog(Model):
    __database__ = "sqlite:///audit.db"
    message = TextField(null=False)
```

URL schemes are aliases for the same dialect: `postgres` / `postgresql`,
`mysql` / `mariadb`. Driver-specific schemes such as
`postgresql+psycopg://...` are accepted too.

An `Engine` owns one lazily opened connection. For concurrent workloads wrap it
in a `ConnectionPool` (see [Async and connection pooling](#async-and-connection-pooling)),
or use a separate engine per thread/process.

## Models and fields

A model class gets an auto-incrementing `id` primary key unless another field
is declared as `primary_key=True`.

```python
from sqlsymphony_orm import (
    BooleanField,
    CharField,
    DateField,
    DateTimeField,
    DecimalField,
    FloatField,
    IntegerField,
    JSONField,
    Model,
    SlugField,
    TextField,
    UUIDField,
)


class Article(Model):
    title = CharField(max_length=200, null=False, index=True)
    slug = SlugField(max_length=220, populate_from="title")
    body = TextField(null=True)
    rating = FloatField(default=0.0)
    price = DecimalField(max_digits=10, decimal_places=2, default="0.00")
    published = BooleanField(default=False)
    published_on = DateField(null=True)
    created_at = DateTimeField(auto_now_add=True)
    updated_at = DateTimeField(auto_now=True)
    metadata = JSONField(default=dict)
    external_id = UUIDField(null=True)


Article.create_table()
```

Field arguments shared by most fields:

| Argument | Meaning |
| --- | --- |
| `null` | Allow `NULL` (default `True`) |
| `default` | Python default; callables are supported |
| `unique` | Add a `UNIQUE` constraint |
| `index` | Create an index |
| `primary_key` | Mark the primary key |
| `db_column` | Override the database column name |
| `validators` | Extra callables returning `True`/`False` |
| `choices` | Allowed values tuple |
| `help_text` | Documentation only |

Validation happens on model construction and on `update()`/`QuerySet.update()`.
Invalid values raise `FieldValidationError`; missing non-null values raise
`NullableFieldError`.

## Relations

```python
from sqlsymphony_orm import CharField, ForeignKey, Model, OneToOneField, configure

engine = configure("sqlite:///relations.db")


class Author(Model):
    name = CharField(max_length=80, null=False)


class Book(Model):
    title = CharField(max_length=120, null=False)
    author = ForeignKey(Author, related_name="books", on_delete="CASCADE")


class Profile(Model):
    author = OneToOneField(Author, related_name="profile", on_delete="CASCADE")
    website = CharField(max_length=200, null=True)


engine.create_all(Author, Book, Profile)

author = Author.objects.create(name="Ursula K. Le Guin")
author.books.create(title="The Left Hand of Darkness")
Profile.objects.create(author=author)

print(author.books.count())  # reverse manager
print(author.profile.website)  # one-to-one reverse object (or None)
```

`ForeignKey` accepts a model class or a lazy string name. `on_delete` supports
`CASCADE`, `SET NULL`, `RESTRICT`, `NO ACTION` and `SET DEFAULT`. Foreign-key
columns are indexed by default and named `<field>_id` unless `db_column` is
given.

Many-to-many relations use a join table created alongside the model:

```python
from sqlsymphony_orm import CharField, ManyToManyField, Model


class Tag(Model):
    name = CharField(max_length=40, null=False)


class Book(Model):
    title = CharField(max_length=120, null=False)
    tags = ManyToManyField(Tag, related_name="books")


Book.create_table()
book = Book.objects.create(title="Dune")
book.tags.add(Tag.objects.create(name="sci-fi"))
print([tag.name for tag in book.tags.all()])
```

Load forward foreign keys in bulk with `select_related("author")` or nested
paths such as `select_related("book__author")`.

## Indexes and constraints

```python
from sqlsymphony_orm import (
    CharField,
    CheckConstraint,
    Index,
    IntegerField,
    Model,
    UniqueConstraint,
)


class Order(Model):
    user_id = IntegerField(null=False)
    status = CharField(max_length=20, default="new")
    total = IntegerField(default=0)

    class Meta:
        ordering = ("-id",)
        indexes = (
            Index(fields=("user_id", "status")),
            Index(fields=("status",), name="idx_order_status"),
        )
        constraints = (
            UniqueConstraint(fields=("user_id", "status"), name="uq_user_status"),
            CheckConstraint("total >= 0", name="order_total_non_negative"),
        )
```

The schema builder renders dialect-specific DDL:

- SQLite: `INTEGER PRIMARY KEY AUTOINCREMENT`, `WITHOUT ROWID` support;
- PostgreSQL: `SERIAL`/`BIGSERIAL`, `JSONB`, `UUID`, `BYTEA`, `RETURNING`;
- MySQL: `AUTO_INCREMENT`, inline `KEY`/`UNIQUE KEY`, `ENGINE=InnoDB`.

## Querying

```python
from sqlsymphony_orm import Q

User.objects.all()
User.objects.filter(age__gte=18).order_by("-age")
User.objects.exclude(name="spam")
User.objects.filter(Q(name="Alice") | Q(name="Bob"))
User.objects.filter(name__icontains="ali")
User.objects.get(email="alice@example.com")
User.objects.first()
User.objects.last()
User.objects.count()
User.objects.exists()

User.objects.filter(age__lt=18).values("name", "age")
User.objects.values_list("name", flat=True)
User.objects.filter(age__lt=18).update(age=18)
User.objects.filter(age__lt=0).delete()
```

Lookups: `exact`, `iexact`, `ne`, `gt`, `gte`, `lt`, `lte`, `in`, `range`,
`contains`, `icontains`, `startswith`, `istartswith`, `endswith`,
`iendswith`, `isnull`.

`QuerySet` objects are immutable and chainable. Terminating methods return
lists or model instances, so they are easy to use in scripts.

## Transactions

The engine uses explicit transactions for multi-statement work. Nested blocks
use savepoints.

```python
with engine.transaction():
    alice.balance -= 100
    bob.balance += 100
    alice.save()
    bob.save()

try:
    with engine.transaction():
        account.balance -= 50
        account.save()
        raise RuntimeError("rollback")
except RuntimeError:
    pass
```

`Engine(autocommit=True)` is the default; writes commit immediately. Inside a
transaction block all statements are held until commit/rollback.

## Sessions and migrations

The original session API remains available for small scripts:

```python
from sqlsymphony_orm import CharField
from sqlsymphony_orm.models.session_models import SessionModel, SQLiteSession

session = SQLiteSession("app.db")


class User(SessionModel):
    __tablename__ = "users"
    name = CharField(max_length=80, null=False)


session.add(User(name="Alice"))
session.commit()
print(session.get_all_by_model(User))
session.close()
```

Additive migrations keep a JSON history and a SQLite backup:

```python
from sqlsymphony_orm import FloatField
from sqlsymphony_orm.migrations import SQLiteMigrationManager


class UserV2(SessionModel):
    __tablename__ = "users"
    name = CharField(max_length=80, null=False)
    score = FloatField(default=0.0)


manager = SQLiteMigrationManager(session, "migrations")
manager.migrate_from_model(User, UserV2, "users")
manager.revert_migration()
```

Renames, added columns, dropped columns and `NOT NULL` validation are
supported. Reverting restores the backup created before the migration.

## Hashing, slugs and auditing

```python
from sqlsymphony_orm.security.hashing import HashAlgorithm, PlainHasher, SaltedHasher
from sqlsymphony_orm.utils.slugger import slugify

hasher = SaltedHasher(HashAlgorithm.SHA256, salt="app-salt")
digest = hasher.hash("password")
assert hasher.verify("password", digest)

slugify("Привет, мир!")  # "privet-mir"
slugify("Привет, мир!", allow_unicode=True)  # "привет-мир"
```

Model updates and deletes are recorded by the built-in audit manager:
`instance.get_audit_history()`. `instance.rollback_last_action()` restores the
last deleted row when a primary key is available.

## Async and connection pooling

`AsyncEngine` runs the synchronous drivers in a thread pool, so the async API
works on SQLite, PostgreSQL and MySQL without a separate driver:

```python
import asyncio

from sqlsymphony_orm import CharField, IntegerField, Model, configure
from sqlsymphony_orm.async_orm import AsyncEngine, AsyncManager

engine = configure("sqlite:///app.db")


class Task(Model):
    title = CharField(max_length=80, null=False)
    done = IntegerField(default=0)


Task.create_table()


async def main() -> None:
    async_engine = AsyncEngine(engine)
    manager = AsyncManager(Task, async_engine)
    await manager.acreate(title="write docs")
    print(await manager.acount())
    print((await manager.filter(done=0).afirst()).title)
    async for task in manager.all_async():
        print(task.title)
    await async_engine.close()


asyncio.run(main())
```

`AsyncManager` mirrors `Manager` (`aget`, `afirst`, `acount`, `aexists`,
`avalues`, `aupdate`, `adelete`, `abulk_create`); `AsyncQuerySet` accepts
`await`. Call `install_async_managers(Model, engine)` to attach
`Model._async_objects`. `Manager` also exposes the same `a*` helpers directly.

For concurrent workloads use `ConnectionPool`:

```python
from sqlsymphony_orm import ConnectionPool

with ConnectionPool(engine, max_size=5, timeout=5.0) as pool:
    with pool.context() as connection:
        connection.execute("SELECT COUNT(*) FROM task").fetchone()
```

## Encrypted fields and password hashing

```python
from sqlsymphony_orm import (
    CharField,
    EncryptedTextField,
    Model,
    configure,
    hash_password,
    verify_password,
)
from sqlsymphony_orm.security.crypto import KeyManager

KeyManager.generate_key("app-key")
KeyManager.set_default_key("app-key")

engine = configure("sqlite:///secure.db")


class Account(Model):
    name = CharField(max_length=80, null=False)
    api_secret = EncryptedTextField(null=True)


Account.create_table()
account = Account.objects.create(name="Alice", api_secret="sk-live-12345")
print(Account.objects.get(pk=account.pk).api_secret)  # decrypted in Python

digest = hash_password("correct horse", pepper="server-pepper")
assert verify_password("correct horse", digest, pepper="server-pepper")
```

`EncryptedField` uses AES-GCM by default and stores an envelope of
`algorithm || key id || nonce || ciphertext`; values are decrypted on load and
encrypted on save. `EncryptedTextField` stores base64-armored text,
`EncryptedBinaryField` stores raw bytes for `BLOB` columns. `KeyManager`
rotates keys by id, and `CipherSpec`/`FernetCipher` let you supply an explicit
cipher. Password hashing uses Argon2id when `argon2-cffi` is installed and
falls back to PBKDF2-SHA256 otherwise.

## Backups, integrity checks and WAL

```python
from sqlsymphony_orm import backup_sqlite, enable_wal, integrity_check, restore_sqlite
from sqlsymphony_orm.backup import database_size, quick_check, wal_checkpoint

enable_wal(engine)
backup = backup_sqlite(engine, "app.bak")  # VACUUM INTO with a file-copy fallback
print(integrity_check(engine), quick_check(engine))
print(wal_checkpoint(engine), database_size(engine))
restore_sqlite(engine, backup)
```

## Full-text and vector search

```python
from sqlsymphony_orm import CharField, Model, TextField, VectorIndex
from sqlsymphony_orm.search import FTS5Index


class Article(Model):
    title = CharField(max_length=120, null=False)
    body = TextField(null=False)


Article.create_table()
article = Article.objects.create(title="SQL indexes", body="B-tree query planning")

fts = FTS5Index(Article, columns=["title", "body"])
fts.create()
fts.insert(article)
print([hit.title for hit in fts.search("indexes")])


class Doc(Model):
    name = CharField(max_length=80, null=False)
    embedding = TextField(null=True)


Doc.create_table()
Doc.objects.create(name="cat", embedding=[1.0, 0.0, 0.0])
index = VectorIndex(Doc, "embedding", dimensions=3)
print([(doc.name, distance) for doc, distance in index.knn([1.0, 0.0, 0.0], k=3)])
```

FTS5 is SQLite-only. `VectorIndex` uses `sqlite-vec` on SQLite and pgvector on
PostgreSQL when available, and otherwise falls back to an in-Python scan with
Euclidean distance. `cosine_similarity` and `euclidean_distance` are exported
as helpers.

## Pydantic, FastAPI and dataframe export

```python
from sqlsymphony_orm import to_arrow_table, to_pandas, to_polars
from sqlsymphony_orm.integration import dump_model, model_to_pydantic, validate_model_data

Schema = model_to_pydantic(Account)  # pydantic v2 model with from_attributes=True
print(dump_model(account))
print(validate_model_data(Account, {"id": 1, "name": "Bob"}))

rows = Account.objects.all()
print(to_pandas(rows).shape, to_polars(rows).height, to_arrow_table(rows).num_rows)
```

`model_to_pydantic` maps ORM fields to Python annotations and can be used as a
FastAPI response model. Exporters require the `ml` extra (`pandas`, `polars`,
`pyarrow`) and import lazily.

## Retrieval-augmented AI pipeline

```python
from sqlsymphony_orm import AgentHarness, HashingEmbeddingClient, Model, TextField


class Doc(Model):
    text = TextField(null=False)
    embedding = TextField(null=True)


harness = AgentHarness(Doc, "embedding", HashingEmbeddingClient(256), top_k=3)
harness.index_documents()

result = harness.answer_with_sources("What is the refund policy?", llm=my_completion_fn)
print(result.text)
for number, source in enumerate(result.sources, start=1):
    print(f"[{number}] {source.text} (score={source.score:.3f})")
```

Embeddings come from any `EmbeddingClient`: `HashingEmbeddingClient`
(offline and deterministic), `OpenAIEmbeddingClient` (batches, retries,
optional dimensions) or `LocalEmbeddingClient` (sentence-transformers or
llama-cpp).  Wrap one in `CachedEmbeddingClient` to avoid recomputing
unchanged texts.  `chunk_text()` splits long documents for a per-chunk table,
`context_columns` selects what enters the prompt, and
`prompt_template`/`max_context_chars` control the token budget.
`VectorIndex` supports the `l2` and `cosine` metrics, batched `add_many()`,
`remove()` and reports its active `backend`.

Further reading:

- [AI and retrieval guide](docs/en/ai.md);
- [RAG knowledge-base tutorial](docs/en/tutorials/rag-knowledge-base.md);
- [Embedding providers tutorial](docs/en/tutorials/embeddings-providers.md).

## Offline-first sync

```python
from sqlsymphony_orm import SyncEngine

sync = SyncEngine(engine, client_id="device-a")
sync.track(Task, task, "insert")
changes = sync.push_changes()  # rows newer than a version cursor
sync.export_mutations("mutations.json")
conflicts = sync.pull(remote_changes, {"task": Task})
```

Each row gets a monotonically increasing version in a `sync_log` table.
`pull()` applies remote inserts/updates/deletes, records a conflict when the
local version is newer, and resolves simultaneous edits with `keep_local`,
`keep_remote` or the default last-write-wins handler.

## Performance and observability

```python
from sqlsymphony_orm import N1Detector, SQLSymphonyTracer
from sqlsymphony_orm.performance.cache import InMemoryCache

with N1Detector(min_queries=5).observe(engine):
    for book in Book.objects.select_related("author").all():
        print(book.author.name)  # one query instead of N+1

print(Book.objects.filter(author=author).explain())

cache = InMemoryCache(max_size=1000, ttl=60)
cache.set("authors", list(Author.objects.values_list("name", flat=True)))

tracer = SQLSymphonyTracer(engine)
tracer.install()  # spans via opentelemetry-api when configured
...
tracer.uninstall()
```

`select_related("author")` and nested paths like `"book__author"` load forward
foreign keys in batched queries. `N1Detector` warns on repeated single-row
lookups; `explain()` returns the SQLite/PG plan; the tracer is a no-op when
OpenTelemetry is absent.

## Schema autogeneration and the CLI

```python
from sqlsymphony_orm import AutogenMigrations

migrations = AutogenMigrations(engine, migrations_dir="migrations")
path = migrations.write(MyModel)  # None when the schema matches
migrations.apply(path)
print(migrations.status())
```

The CLI wraps the same flow:

```bash
sqlsymphony --version
sqlsymphony init --database sqlite:///app.db --project
sqlsymphony makemigrations models.py
sqlsymphony migrate
sqlsymphony shell --models models.py
sqlsymphony inspect user
```

`makemigrations` diffs models against the live schema (reflected from
`PRAGMA table_info` or `information_schema`) and writes JSON migration files;
`migrate` applies them in order and records them in `migrations/applied.json`.
Alterations that cannot be expressed safely (type changes) are emitted as
manual comments unless `recreate_on_alter=True`.

## Project layout

```
src/sqlsymphony_orm/
├── ai/              embedding clients and the retrieval harness
├── async_orm/       thread-pool async engine, manager and queryset
├── datatypes/       fields, indexes and constraints
├── database/        URLs, engines, connectors, dialects, schema builder, managers
├── models/          model metaclass, managers, query sets, relations, sessions
├── migrations/      JSON-backed additive migrations and schema autogeneration
├── performance/     LRU/TTL cache and N+1 detection
├── security/        cipher, encrypted fields, password hashing
├── utils/           auditing and slugs
├── backup.py        SQLite backups, integrity checks and WAL helpers
├── cli.py           init / makemigrations / migrate / shell / inspect
├── exporters.py     pandas, polars and pyarrow export
├── integration.py   pydantic schemas and validation
├── pool.py          connection pool
├── search.py        FTS5 full-text search
├── sync.py          offline-first replication log
├── tracing.py       OpenTelemetry spans
└── vectors.py       vector KNN search
```

Design notes:

- `Dialect` owns identifier quoting, placeholders, type mapping and DDL details;
- `Connection` translates driver errors and implements nested transactions;
- `Engine` parses URLs, lazily opens a connection and caches engines by URL;
- `AsyncEngine` delegates to the same `Engine` through a thread pool;
- `SchemaBuilder` turns model metadata into `CREATE TABLE`/index statements;
- `ModelMeta` collects fields, indexes, constraints and reverse relations;
- `Manager`/`QuerySet` compile parameterized SQL; values are never interpolated.

## Development

The project uses uv for environment and lockfile management:

```bash
uv sync
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest
```

Full test run with the coverage gate:

```bash
uv run pytest --cov=sqlsymphony_orm --cov-report=term-missing
```

The `pyproject.toml` enforces `fail_under = 100`; the suite covers the ORM,
both optional drivers (through fakes), migrations, hashing, caching, auditing,
slug generation and the public API.

Run the examples:

```bash
uv run python examples/01_sqlite_quickstart.py
uv run python examples/02_relations.py
uv run python examples/03_transactions.py
uv run python examples/04_sessions_and_migrations.py
uv run python examples/07_hashing_and_slugs.py
uv run python examples/08_async_and_pool.py
uv run python examples/09_security.py
uv run python examples/10_backup_and_wal.py
uv run python examples/11_search_and_vectors.py
uv run python examples/12_integration_and_export.py
uv run python examples/13_ai_harness.py
uv run python examples/14_offline_sync.py
uv run python examples/15_performance.py
uv run python examples/16_autogen_migrations.py
uv run python examples/17_embeddings_providers.py
uv run python examples/18_rag_chunking.py
uv run python examples/19_semantic_search.py
```

PostgreSQL/MySQL examples require a running server and a URL:

```bash
uv sync --extra all
export SQLSYMPHONY_POSTGRES_URL='postgresql://user:password@localhost:5432/app'
uv run python examples/05_postgresql.py
```

## Compatibility

- Python 3.12 and 3.13.
- SQLite via the standard library.
- PostgreSQL via `psycopg` (psycopg 3) or `psycopg2`.
- MySQL/MariaDB via `pymysql`.
- `SQLiteSession` and `SessionModel` are compatibility APIs; new code should
  prefer `Model` + `Engine`.
- The old `DatabaseSession`, `SQLiteModelManager`, `MultiManager` and
  `QueryBuilder` entry points remain importable.

## License

GNU GPL v3 or later. See [LICENSE](LICENSE).
