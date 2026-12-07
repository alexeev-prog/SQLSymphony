# Changelog

## 0.6.0

- Added `AsyncEngine`, `AsyncManager` and `AsyncQuerySet`: `await`-able CRUD over
  the existing synchronous drivers via a thread pool.
- Added `ConnectionPool` with blocking acquire, timeouts and `bind_pool`.
- Added `ManyToManyField` with an auto-generated join table and a reverse manager.
- Added `select_related()` eager loading (including nested paths) and `QuerySet.iter()`/`rolling()` batch iteration.
- Added `bulk_create`/`bulk_update` bulk helpers and a query `explain()` method.
- Added schema autogeneration (`AutogenMigrations`, `diff_model`, `reflect_table`)
  and a CLI (`init`, `makemigrations`, `migrate`, `shell`, `inspect`).
- Added transparent field encryption (`EncryptedField`, `EncryptedTextField`,
  `EncryptedBinaryField`), AES-GCM/Fernet ciphers, `KeyManager` key rotation and
  Argon2id/PBKDF2 password hashing.
- Added SQLite online backups, restore, integrity/quick checks, WAL mode and
  checkpoint helpers.
- Added FTS5 full-text search and vector KNN search (`sqlite-vec`/pgvector with a
  Python scan fallback).
- Added N+1 detection, an LRU/TTL cache and OpenTelemetry tracing.
- Added Pydantic v2 schema generation, data validation and pandas/polars/pyarrow export.
- Added the `AgentHarness` retrieval-augmented prompt helper with OpenAI and local embedders.
- Added `HashingEmbeddingClient` (deterministic offline embeddings) and
  `CachedEmbeddingClient` (LRU/TTL cache with hit/miss statistics).
- OpenAI embeddings now support request batching, optional retries with
  exponential backoff, `timeout`, `dimensions` and L2 normalisation; empty
  batches are no-ops and short responses raise `ValueError`.
- Local embeddings now strip client-only options before constructing the model,
  support `normalize`/`batch_size` for sentence-transformers and skip model
  loading for empty batches.
- Vector search gained `l2`/`cosine` metrics, batched `add_many()`, `remove()`,
  a `backend` property and eager query-dimension validation.
- The harness gained `Retrieved`/`Answer` objects, `retrieve()` and
  `answer_with_sources()` (numbered citations), `chunk_text()`,
  `context_columns`, `prompt_template`, `max_context_chars`,
  `index_documents(only_missing=True)` and embedder-length validation.
- Added `ai-local` and `vectors` extras, `docs/en/ai.md`, `docs/ru/ai.md`,
  RAG and embedding-provider tutorials in both languages, and examples 17–19.
- Added `SyncEngine` for offline-first replication with conflict policies.
- Added `AsyncEngine.create()` classmethod, `to_arrow_batches()` and new examples.
- Kept 100% test coverage and `mypy`-clean sources; added `security`, `ml`, `ai`
  and `all` extras.

## 0.5.0

- Migrated packaging and development workflow to **uv** (`pyproject.toml` + `uv.lock`).
- Restructured the repository to a `src/` layout.
- Rebuilt the ORM around a typed `Engine`/`Connection`/`Dialect` architecture.
- Added PostgreSQL (`psycopg`/`psycopg2`) and MySQL/MariaDB (`pymysql`) backends.
- Added `ForeignKey` + reverse managers, `OneToOneField`, indexes, unique and check constraints.
- Added parameterized `Q`/`QuerySet` queries, ordering, limits, `values`, `bulk_create`.
- Added transactions with nested savepoints, safer schema generation and auto-created tables.
- Reworked migrations, hashing verification, caching, auditing and slug generation.
- Added Python 3.12+ typing (`py.typed`, `mypy` clean) and 100% test coverage.
- Fixed SQL injection, stale query caching, primary-key handling, delete/reconnect and session bugs.
- Rewrote README and examples.

## 0.4.17

- Last release of the SQLite-only prototype.
