"""Retrieval-augmented answering over stored vectors (fully offline).

The example uses the built-in deterministic ``HashingEmbeddingClient`` so it
runs without an API key.  Swap it for ``OpenAIEmbeddingClient`` or
``LocalEmbeddingClient`` to get semantic embeddings.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from sqlsymphony_orm import AgentHarness, Model, TextField, configure
from sqlsymphony_orm.ai import CachedEmbeddingClient, HashingEmbeddingClient


def fake_llm(prompt: str) -> str:
    """Stand-in for a real completion call (it can see the retrieved context)."""
    if "refund" in prompt.lower():
        return "Refunds are accepted within 30 days of purchase."
    return "I do not know based on the provided context."


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        configure(f"sqlite:///{Path(directory) / 'ai.db'}")

        class Doc(Model):
            text = TextField(null=False)
            embedding = TextField(null=True)

        Doc.create_table()
        Doc.objects.bulk_create(
            [
                Doc(text="Refund policy: 30 days after purchase"),
                Doc(text="Shipping takes two business days"),
                Doc(text="Our office is open from 9 to 18"),
            ]
        )

        embedder = CachedEmbeddingClient(HashingEmbeddingClient(64), max_size=128, ttl=3600)
        harness = AgentHarness(Doc, "embedding", embedder, top_k=2)
        print("indexed:", harness.index_documents())

        print("-- retrieved sources --")
        for number, source in enumerate(harness.retrieve("refund policy?"), start=1):
            print(f"[{number}] score={source.score:.3f} {source.text}")

        result = harness.answer_with_sources("What is the refund policy?", llm=fake_llm)
        print("answer:", result.text)
        print("sources used:", len(result.sources))
        print("cache:", embedder.stats())


if __name__ == "__main__":
    main()
