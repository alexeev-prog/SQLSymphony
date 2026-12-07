# AI, embeddings and retrieval

SQLSymphony ships a small, dependency-light AI layer that turns model rows into
searchable vectors and builds retrieval-augmented prompts.  There is no hosted
service in the default path: embeddings come from a client you choose, and the
LLM is any callable you pass.

The stack has four pieces:

| Piece | Module | Purpose |
| --- | --- | --- |
| Embedding clients | `sqlsymphony_orm.ai` | Turn text into `list[float]` |
| Vector search | `sqlsymphony_orm.vectors` | Store vectors and find nearest rows |
| RAG harness | `sqlsymphony_orm.ai.AgentHarness` | Index rows, retrieve context, build prompts |
| Chunking | `sqlsymphony_orm.ai.chunk_text` | Split long documents into retrievable pieces |

## Installation

```bash
# Hosted OpenAI embeddings
pip install "sqlsymphony-orm[ai]"

# Local sentence-transformers embeddings (downloads torch)
pip install "sqlsymphony-orm[ai-local]"

# Optional sqlite-vec extension for SQLite
pip install "sqlsymphony-orm[vectors]"

# Everything from the Python side
pip install "sqlsymphony-orm[all]"
```

Nothing is imported eagerly.  Constructing `OpenAIEmbeddingClient` or
`LocalEmbeddingClient` does not import `openai`, `llama_cpp` or
`sentence_transformers` until the first embedding call, so the ORM keeps
working without the extras.

## Choosing an embedding client

| Client | Network | Semantic | When to use |
| --- | --- | --- | --- |
| `HashingEmbeddingClient` | no | no | Tests, offline demos, keyword-like search |
| `OpenAIEmbeddingClient` | yes | yes | Production quality with minimal setup |
| `LocalEmbeddingClient` | no (after download) | yes | Privacy, offline servers, no per-call cost |
| custom `EmbeddingClient` | depends | depends | Your own model or an internal service |

### The interface

Every client implements two methods and may advertise its vector size:

```python
from sqlsymphony_orm.ai import EmbeddingClient


class EmbeddingClient(ABC):
    dimensions: int | None = None

    def embed(self, text: str) -> list[float]: ...
    def embed_many(self, texts: list[str]) -> list[list[float]]: ...
```

`dimensions` lets `AgentHarness` infer the vector size.  If a client leaves it
as `None`, pass `dimensions=` to the harness explicitly.

### Offline hashing embeddings

```python
from sqlsymphony_orm.ai import HashingEmbeddingClient

embedder = HashingEmbeddingClient(dimensions=256)
vector = embedder.embed("refund policy")
print(len(vector), embedder.dimensions)
```

`HashingEmbeddingClient` uses signed feature hashing (BLAKE2b) and
L2-normalisation.  It is reproducible across processes, has no dependencies and
is a good default for tests and tutorials.  It is **not** semantic: two texts
are close only when they share tokens.

### OpenAI embeddings

```python
from sqlsymphony_orm.ai import OpenAIEmbeddingClient

embedder = OpenAIEmbeddingClient(
    "text-embedding-3-small",
    dimensions=512,      # optional truncation for text-embedding-3-*
    batch_size=64,       # split large embed_many calls
    normalize=True,      # store unit vectors
    timeout=30.0,
    max_retries=2,       # retry transient failures with backoff
    retry_delay=0.1,
)
print(embedder.embed_many(["first", "second"]))
```

Use `api_key=`/`api_base=` for OpenAI-compatible endpoints.  Empty batches
return `[]` without a request.  A response that misses an item raises
`ValueError` instead of silently returning `None`.

### Local embeddings

```python
from sqlsymphony_orm.ai import LocalEmbeddingClient

sentence = LocalEmbeddingClient(
    "sentence-transformers/all-MiniLM-L6-v2",
    backend="sentencetransformers",
    dimensions=384,
    normalize=True,
    batch_size=32,
)

llama = LocalEmbeddingClient(
    "models/nomic-embed-text.gguf",
    backend="llama",
    dimensions=768,
    n_ctx=2048,
)
```

`dimensions`, `normalize` and `batch_size` are consumed by the client and are
not forwarded to the underlying model.  `sentence-transformers` honours
`normalize` and `batch_size`; llama-cpp encodes one text at a time.

### Caching embeddings

Re-indexing unchanged rows should not hit the network again:

```python
from sqlsymphony_orm.ai import CachedEmbeddingClient, HashingEmbeddingClient

embedder = CachedEmbeddingClient(
    HashingEmbeddingClient(256),
    max_size=4096,
    ttl=3600,       # seconds; 0 disables expiry
)
embedder.embed("refund policy")
embedder.embed("refund policy")
print(embedder.stats())   # {'hits': 1, 'misses': 1, 'size': 1}
```

`embed_many` only sends the missing texts and de-duplicates repeated strings in
one batch.  The cache is an LRU map with a per-entry TTL.

### Normalisation helper

```python
from sqlsymphony_orm.ai import l2_normalize

print(l2_normalize([3.0, 4.0]))   # [0.6, 0.8]
print(l2_normalize([0.0, 0.0]))   # [0.0, 0.0]
```

Unit vectors make cosine distance cheaper and keep L2 and cosine rankings
consistent.

## Storing vectors

Vectors live in an ordinary text column as JSON:

```python
from sqlsymphony_orm import CharField, Model, TextField

class Doc(Model):
    title = CharField(max_length=120, null=False)
    embedding = TextField(null=True)
```

On SQLite the JSON array is stored as text.  On PostgreSQL the literal
`[1.0,2.0]` is written, which is what pgvector expects; for the native operator
path the column itself must be a `vector` column created by a migration or raw
SQL (the ORM has no dedicated vector field type).

## Vector search

```python
from sqlsymphony_orm import VectorIndex

index = VectorIndex(Doc, "embedding", dimensions=256, metric="l2")
index.add_many(docs)
hits = index.knn(query_vector, k=5)
for doc, distance in hits:
    print(doc.title, distance)
```

### Metrics

`metric="l2"` (default) returns Euclidean distance.  `metric="cosine"` returns
`1 - cosine_similarity`, so 0 means identical direction and 2 means opposite.
In both cases the closest row comes first.

```python
from sqlsymphony_orm.vectors import cosine_distance, cosine_similarity, euclidean_distance

cosine_similarity([1.0, 0.0], [0.0, 1.0])   # 0.0
cosine_distance([1.0, 0.0], [1.0, 0.0])     # 0.0
euclidean_distance([0.0, 0.0], [3.0, 4.0])  # 5.0
```

### Backends

`index.backend` reports the active path:

| Backend | How it is selected |
| --- | --- |
| `pgvector` | PostgreSQL engine; uses `<->` or `<=>` in `ORDER BY` |
| `sqlite-vec` | SQLite and the `sqlite_vec` package loaded successfully |
| `scan` | Everything else, including SQLite without the extension |

The SQLite path scores rows in Python in both cases; loading `sqlite-vec`
currently records availability (`backend == "sqlite-vec"`) rather than using a
native ANN index.  The scan path is exact and fine for thousands of rows; for
millions, use PostgreSQL with pgvector and an index.

Wrap the extension setup explicitly when needed:

```python
index.create_extension()   # loads sqlite-vec or runs CREATE EXTENSION vector
```

### Maintenance

```python
index.add(instance)          # encode and save one vector
index.add_many(instances)    # batch encode and save
index.remove(instance)       # clear the vector, keep the row
```

`add`/`add_many` restore the instance attributes after saving, so your model
objects keep the values you set.

Query validation is eager: a query with the wrong number of dimensions raises
`ValueError` even when the table is empty.  Rows whose stored vector length does
not match `dimensions` are skipped.

## The RAG harness

```python
from sqlsymphony_orm import AgentHarness
from sqlsymphony_orm.ai import HashingEmbeddingClient

harness = AgentHarness(
    Doc,
    "embedding",
    HashingEmbeddingClient(256),
    top_k=3,
    metric="cosine",
    context_columns=["title", "body"],
    max_context_chars=2000,
)
harness.index_documents()
```

### Indexing

```python
harness.index_documents()                    # every row
harness.index_documents(only_missing=True)   # only rows without a vector
harness.index_documents([doc], columns=["body"])
```

The harness joins the selected columns with newlines, calls
`embed_many` once for all rows and writes the vectors with a single
`bulk_update`.  If the client returns a different number of vectors than texts,
it raises `ValueError` instead of misaligning data.

### Retrieval

```python
for hit in harness.retrieve("what is the refund policy?"):
    print(hit.score, hit.text)
    print(hit.instance.pk)
```

`Retrieved` carries the model instance, the distance and the rendered text.
`similar()` remains available and returns `(instance, distance)` tuples.

### Prompts with citations

```python
def my_llm(prompt: str) -> str:
    ...

answer = harness.answer_with_sources("what is the refund policy?", llm=my_llm)
print(answer.text)
print(answer.prompt)          # includes numbered [1] [2] context
print([source.instance.pk for source in answer.sources])
```

The default template is:

```text
Answer the question using only the context below.
If the context does not contain the answer, say that you do not know.

CONTEXT:
[1] ...
[2] ...

QUESTION: <query>
```

Customise it with the `{context}` and `{question}` placeholders:

```python
harness = AgentHarness(
    Doc,
    "embedding",
    embedder,
    prompt_template="Use the notes below.\n\n{context}\n\nUser: {question}\nAssistant:",
)
```

`max_context_chars` truncates whole sources (adding `...`) and stops once the
budget is exhausted.  When nothing is retrieved the context becomes
`(no relevant context found)`, which keeps the prompt shape stable.

`answer()` is a thin wrapper returning only `answer_with_sources(...).text`.

## Chunking long documents

A single vector per document loses detail.  Split the text and store one row
per chunk:

```python
from sqlsymphony_orm import CharField, IntegerField, Model, TextField
from sqlsymphony_orm.ai import AgentHarness, HashingEmbeddingClient, chunk_text

class Chunk(Model):
    source = CharField(max_length=80, null=False)
    position = IntegerField(default=0)
    text = TextField(null=False)
    embedding = TextField(null=True)

Chunk.create_table()
rows = [
    Chunk(source="manual", position=i, text=piece)
    for i, piece in enumerate(chunk_text(long_text, chunk_size=800, overlap=120))
]
Chunk.objects.bulk_create(rows)

harness = AgentHarness(
    Chunk,
    "embedding",
    HashingEmbeddingClient(256),
    context_columns=["source", "text"],
)
harness.index_documents()
```

`chunk_text(text, chunk_size=1000, overlap=100)` splits on word boundaries and
keeps up to `overlap` characters of whole words between neighbouring chunks.
`overlap` must be smaller than `chunk_size`.  Empty text returns `[]`.

Choose the chunk size relative to your embedding model's context window and the
granularity you want to cite.  A common starting point is 500–1000 characters
with 10–20% overlap.

## Costs, latency and privacy

- **Batching** — `OpenAIEmbeddingClient` sends at most `batch_size` texts per
  request.  Larger batches reduce round trips but increase latency per call and
  the size of a failed request.
- **Caching** — `CachedEmbeddingClient` turns re-indexing into a no-op and makes
  repeated queries free.  Size the cache to the number of distinct texts.
- **Dimensions** — `dimensions=256` stores four times less than 1024 and often
  keeps most of the quality for retrieval; test on your data.
- **Privacy** — `HashingEmbeddingClient` and local models never leave the
  machine.  `OpenAIEmbeddingClient` sends the indexed text and each query to the
  configured endpoint.  Do not index data you are not allowed to send.
- **Costs** — with a hosted provider, cost scales with indexed text and query
  volume.  Index once, re-index only changed rows (`only_missing=True` plus
  your own dirty flag), and cache queries when they repeat.

## Testing your pipeline

Use `HashingEmbeddingClient` in unit tests so they are fast, deterministic and
offline:

```python
def test_retrieval():
    harness = AgentHarness(Doc, "embedding", HashingEmbeddingClient(64), top_k=1)
    harness.index_documents()
    assert harness.similar("refund")[0][0].title == "refunds"
```

For an end-to-end check of a real provider, keep a small golden set of queries
and assert that the expected document is in the top *k*, not at a fixed score.

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `ImportError: ... requires openai` | Install the extra: `pip install "sqlsymphony-orm[ai]"` |
| `ImportError: ... requires sentence-transformers` | Install `sqlsymphony-orm[ai-local]` |
| `ValueError: dimensions is required` | The client has `dimensions = None`; pass `dimensions=` |
| `ValueError: Unknown vector column` | The column name is not a model field |
| `ValueError: Query vector has N dimensions` | The query embedding size differs from the index |
| All cosine distances are 1.0 | Stored vectors are zero (empty text) or a different token space |
| Slow queries on SQLite | The scan path is exact; add `sqlite-vec` or move to pgvector |
| pgvector operator error | The column must be a real `vector` column, not `text` |

## See also

- [RAG knowledge-base tutorial](tutorials/rag-knowledge-base.md) — build a
  complete Q&A system step by step.
- [Embedding providers tutorial](tutorials/embeddings-providers.md) — choose,
  batch, cache and migrate between providers.
- Run `examples/13_ai_harness.py`, `examples/17_embeddings_providers.py`,
  `examples/18_rag_chunking.py` and `examples/19_semantic_search.py`.
