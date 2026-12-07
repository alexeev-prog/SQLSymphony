"""AI/LLM integration for SQLSymphony.

* :class:`EmbeddingClient` — common interface for remote (OpenAI), local
  (llama-cpp, sentence-transformers) and offline (hashing) embedding models.
* :class:`CachedEmbeddingClient` — LRU/TTL cache around any embedding client.
* :class:`AgentHarness` — a tiny RAG-style harness that generates embeddings
  for model rows, stores them in a :class:`~sqlsymphony_orm.vectors.VectorIndex`
  and answers prompts using the most similar rows as numbered context.

Everything is optional: importing this package does not require ``openai`` or
``llama-cpp-python``.
"""

from __future__ import annotations

from sqlsymphony_orm.ai.embeddings import (
    CachedEmbeddingClient,
    EmbeddingClient,
    HashingEmbeddingClient,
    LocalEmbeddingClient,
    OpenAIEmbeddingClient,
    l2_normalize,
)
from sqlsymphony_orm.ai.harness import (
    DEFAULT_PROMPT_TEMPLATE,
    AgentHarness,
    Answer,
    Retrieved,
    chunk_text,
)

__all__ = [
    "DEFAULT_PROMPT_TEMPLATE",
    "AgentHarness",
    "Answer",
    "CachedEmbeddingClient",
    "EmbeddingClient",
    "HashingEmbeddingClient",
    "LocalEmbeddingClient",
    "OpenAIEmbeddingClient",
    "Retrieved",
    "chunk_text",
    "l2_normalize",
]
