# SQLSymphony ORM documentation

SQLSymphony is a typed, multi-backend SQL ORM for Python 3.12+ with support
for SQLite, PostgreSQL and MySQL/MariaDB.

## Start here

- [README](../../README.md) — installation, quickstart, querying, relations,
  indexes, transactions and migrations.
- [Examples](../../examples/README.md) — runnable SQLite, PostgreSQL, MySQL,
  transaction, session, security, search and AI examples.
- [AI and retrieval](ai.md) — embedding clients, vector search, the RAG
  harness, chunking and prompt control.
- [RAG knowledge-base tutorial](tutorials/rag-knowledge-base.md) — build a
  cited Q&A system step by step.
- [Embedding providers tutorial](tutorials/embeddings-providers.md) — offline,
  OpenAI and local models, batching, caching and migration.
- [Changelog](../../CHANGELOG.md) — release notes.

## Backends

| Backend | URL | Driver |
| --- | --- | --- |
| SQLite | `sqlite:///app.db` | standard library |
| PostgreSQL | `postgresql://user:pass@host:5432/app` | `psycopg[binary]` or `psycopg2` |
| MySQL/MariaDB | `mysql://user:pass@host:3306/app` | `pymysql` |

```python
from sqlsymphony_orm import CharField, Model, configure

configure("sqlite:///app.db")


class User(Model):
    name = CharField(max_length=80, null=False, index=True)


User.create_table()
User.objects.create(name="Alice")
```

## API overview

- `Model`, `Manager`, `QuerySet` — models and CRUD.
- `Q`, `QueryBuilder` — composable query expressions.
- `ForeignKey`, `OneToOneField` — relationships and reverse managers.
- `Index`, `UniqueConstraint`, `CheckConstraint` — schema metadata.
- `Engine.transaction()` — atomic blocks with nested savepoints.
- `SQLiteSession`, `SQLiteMigrationManager` — compatibility session and
  migrations.
- `AsyncEngine`, `AsyncManager`, `ConnectionPool` — async CRUD and pooling.
- `EncryptedField`, `hash_password` — encryption and password hashing.
- `FTS5Index`, `VectorIndex` — full-text and vector search.
- `EmbeddingClient`, `AgentHarness` — embeddings and retrieval-augmented prompts.
- `SyncEngine`, `AutogenMigrations`, `sqlsymphony` CLI — replication,
  schema diffs and command-line workflow.
