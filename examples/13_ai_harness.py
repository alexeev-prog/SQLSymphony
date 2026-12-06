"""Retrieval-augmented answering over stored vectors.

The example uses a tiny deterministic embedder so it runs offline.  In a real
application pass ``OpenAIEmbeddingClient`` or ``LocalEmbeddingClient`` and any
``prompt -> answer`` callable as the LLM.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import ClassVar

from sqlsymphony_orm import AgentHarness, EmbeddingClient, Model, TextField, configure


class ToyEmbedder(EmbeddingClient):
    """Map keywords to a small hand-written vector space."""

    WORDS: ClassVar[dict[str, list[float]]] = {
        "refund": [1.0, 0.0, 0.0],
        "policy": [0.9, 0.1, 0.0],
        "shipping": [0.0, 1.0, 0.0],
        "delivery": [0.1, 0.9, 0.0],
        "office": [0.0, 0.0, 1.0],
    }

    def __init__(self, dims: int = 3) -> None:
        self.dims = dims

    def embed(self, text: str) -> list[float]:
        vector = [0.0] * self.dims
        for word, vec in self.WORDS.items():
            if word in text.lower():
                for index, value in enumerate(vec):
                    vector[index] += value
        return vector or [0.01] * self.dims

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        return [self.embed(text) for text in texts]


def fake_llm(prompt: str) -> str:
    """Stand-in for a real completion call."""
    return "Refunds are accepted within 30 days." if "refund" in prompt else "No context."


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

        harness = AgentHarness(Doc, "embedding", ToyEmbedder(3), dimensions=3, top_k=2)
        print("indexed:", harness.index_documents())

        for doc, distance in harness.similar("refund policy?"):
            print("similar:", doc.text, round(distance, 3))

        print("answer:", harness.answer("What is the refund policy?", llm=fake_llm))


if __name__ == "__main__":
    main()
