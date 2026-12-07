# Tutorial: choose and tune embedding providers

Embeddings decide how well retrieval works and how much it costs.  This guide
compares the three built-in providers, shows how to batch and cache them, and
explains what to change when you migrate.

## Decision guide

| Requirement | Recommended client |
| --- | --- |
| Tests, CI, offline demo | `HashingEmbeddingClient` |
| Best quality with minimal ops | `OpenAIEmbeddingClient` |
| Data must not leave the machine | `LocalEmbeddingClient` |
| CPU-only server, small footprint | `LocalEmbeddingClient` (sentence-transformers) |
| Existing GGUF models | `LocalEmbeddingClient` (`backend="llama"`) |
| Internal embedding service | custom `EmbeddingClient` |

All clients share the same interface, so the harness and vector index do not
change when you switch.

## Offline: hashing embeddings

```python
from sqlsymphony_orm.ai import HashingEmbeddingClient

embedder = HashingEmbeddingClient(dimensions=256, normalize=True)
embedder.embed("refund policy")
```

- deterministic and dependency-free;
- reproducible across processes and machines;
- matches shared tokens only — no synonyms, no semantics.

Use it for unit tests, wiring a pipeline before choosing a model, and demos
that must run without network access.

## Hosted: OpenAI embeddings

### Setup

```bash
pip install "sqlsymphony-orm[ai]"
export OPENAI_API_KEY="sk-..."
```

```python
import os

from sqlsymphony_orm.ai import OpenAIEmbeddingClient

embedder = OpenAIEmbeddingClient(
    "text-embedding-3-small",
    api_key=os.environ["OPENAI_API_KEY"],
    dimensions=512,
    batch_size=64,
    normalize=True,
    timeout=30.0,
    max_retries=2,
)
```

### What each option does

| Option | Effect |
| --- | --- |
| `model` | Embedding model name; pin it and store it with your data |
| `dimensions` | Truncate `text-embedding-3-*` vectors (smaller index, lower cost) |
| `batch_size` | Max texts per request; large batches reduce round trips |
| `normalize` | L2-normalise returned vectors |
| `timeout` | Request timeout passed to the OpenAI client |
| `max_retries` | Retry attempts for transient failures (0 disables) |
| `retry_delay` | Base delay; the client backs off exponentially |

`embed_many([])` returns `[]` without a request.

### Batch size trade-off

- small batches: more requests, lower latency per request, smaller blast radius
  on failure;
- large batches: fewer round trips, better throughput, but one failure retries
  the whole batch.

Start at 64 and measure.  The client validates that every requested item came
back; a short response raises `ValueError` instead of producing holes.

### Cost and storage

Cost grows with indexed text and query volume.  Two knobs matter most:

- `dimensions` — a 512-dim vector takes half the space of 1024 and often loses
  little retrieval quality;
- `only_missing=True` — avoids re-embedding unchanged rows.

A rough planning formula:

```text
cost ≈ (indexed_tokens + query_tokens) × price_per_token
storage ≈ rows × dimensions × 4 bytes
```

Put your provider's current prices into the formula; do not hard-code numbers
from a blog post.

## Local: sentence-transformers

```bash
pip install "sqlsymphony-orm[ai-local]"
```

```python
from sqlsymphony_orm.ai import LocalEmbeddingClient

embedder = LocalEmbeddingClient(
    "sentence-transformers/all-MiniLM-L6-v2",
    backend="sentencetransformers",
    dimensions=384,
    normalize=True,
    batch_size=32,
)
```

- the model is downloaded once on first use;
- inference runs on CPU or GPU depending on the installed torch build;
- `normalize=True` makes cosine distance equal to dot-product ranking;
- `batch_size` is forwarded to `SentenceTransformer.encode`.

Pick a model by language and size.  Multilingual corpora need a multilingual
model; domain jargon may need fine-tuning.

## Local: llama-cpp (GGUF)

```bash
pip install "sqlsymphony-orm[ai]"
```

```python
from sqlsymphony_orm.ai import LocalEmbeddingClient

embedder = LocalEmbeddingClient(
    "models/nomic-embed-text.gguf",
    backend="llama",
    dimensions=768,
    n_ctx=2048,
)
```

llama-cpp encodes one text at a time; the client loops over `embed_many`.
Extra keyword arguments (like `n_ctx`) go to the `Llama` constructor.

## Cache everything hot

```python
from sqlsymphony_orm.ai import CachedEmbeddingClient, HashingEmbeddingClient

embedder = CachedEmbeddingClient(
    HashingEmbeddingClient(256),
    max_size=8192,
    ttl=24 * 3600,
)

embedder.embed_many(["refund policy", "refund policy", "shipping"])
print(embedder.stats())   # misses counted per text occurrence, hits for repeats
```

`embed_many` sends only unique missing texts.  Size the cache to the number of
distinct documents plus the working set of queries.  `ttl=0` disables expiry.

For a production service, consider wrapping the cache in your own persistence
so restarts do not lose it.

## Custom provider

Any class with `embed`, `embed_many` and (optionally) `dimensions` works:

```python
from sqlsymphony_orm.ai import EmbeddingClient


class InternalClient(EmbeddingClient):
    dimensions = 768

    def __init__(self, url: str) -> None:
        self.url = url

    def embed(self, text: str) -> list[float]:
        return self.embed_many([text])[0]

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        ...  # call your service, return one vector per text
```

If `embed_many` can return fewer vectors than texts, the harness raises
`ValueError` — that is intentional, misaligned vectors corrupt the index.

## Migrating between providers

Vector spaces are not interchangeable.  When you change the model, the
dimensions or the normalisation:

1. stop indexing;
2. clear stored vectors (`Chunk.objects.filter(...).update(embedding=None)` or
   a full-table update);
3. rebuild the index with the new client;
4. re-run your evaluation set.

Mixing vectors from two models in one column silently produces nonsense
neighbours, so never do a partial migration.

## Measuring quality

Keep a golden set and measure recall@k, not a single score:

```python
CASES = [
    ("how long does delivery take", "shipping"),
    ("when are refunds issued", "refunds"),
]

def recall_at_k(harness, k: int = 3) -> float:
    hits = 0
    for question, expected in CASES:
        titles = [hit.instance.title.lower() for hit in harness.retrieve(question, k=k)]
        hits += int(expected in titles)
    return hits / len(CASES)
```

Compare providers on the same chunking and `k`.  A larger model is not
automatically better for short snippets.

## Troubleshooting

| Symptom | Cause |
| --- | --- |
| `ImportError: ... openai` | `pip install "sqlsymphony-orm[ai]"` |
| `ImportError: ... sentence-transformers` | `pip install "sqlsymphony-orm[ai-local]"` |
| `ValueError: batch_size must be positive` | Pass `batch_size >= 1` |
| Retries never happen | `max_retries=0`; set it above zero |
| Vectors look unnormalised | `normalize=False` (default for OpenAI) |
| Retrieval quality collapsed after a change | Re-embed all rows; do not mix models |
| Slow first call | Local model download/load; warm it up at startup |

## Next steps

- [RAG knowledge-base tutorial](rag-knowledge-base.md) — use these providers in
  a complete pipeline.
- [AI and retrieval guide](../ai.md) — API reference and troubleshooting.
- `examples/17_embeddings_providers.py` — runnable comparison.
