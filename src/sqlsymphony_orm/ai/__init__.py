"""AI/LLM integration for SQLSymphony.

* :class:`EmbeddingClient` — common interface for remote (OpenAI) and local
  (llama-cpp, sentence-transformers) embedding models.
* :class:`AgentHarness` — a tiny RAG-style harness that generates embeddings
  for model rows, stores them in a :class:`~sqlsymphony_orm.vectors.VectorIndex`
  and answers prompts using the most similar rows as context.

Everything is optional: importing this package does not require ``openai`` or
``llama-cpp-python``.
"""

from __future__ import annotations

from sqlsymphony_orm.ai.embeddings import (
    EmbeddingClient,
    LocalEmbeddingClient,
    OpenAIEmbeddingClient,
)
from sqlsymphony_orm.ai.harness import AgentHarness

__all__ = ["AgentHarness", "EmbeddingClient", "LocalEmbeddingClient", "OpenAIEmbeddingClient"]
