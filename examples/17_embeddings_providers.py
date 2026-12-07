"""Embedding providers: offline hashing, caching, OpenAI and local models.

Constructing the hosted/local clients is lazy: nothing is imported, downloaded
or sent until the first ``embed`` call.
"""

from __future__ import annotations

from sqlsymphony_orm.ai import (
    CachedEmbeddingClient,
    EmbeddingClient,
    HashingEmbeddingClient,
    LocalEmbeddingClient,
    OpenAIEmbeddingClient,
    l2_normalize,
)


class LengthEmbedder(EmbeddingClient):
    """Tiny custom provider: demonstrates the two-method interface."""

    dimensions = 3

    def embed(self, text: str) -> list[float]:
        return [float(len(text)), float(text.count(" ")), 1.0]

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        return [self.embed(text) for text in texts]


def main() -> None:
    # 1. Offline and deterministic: good for tests, demos and CI.
    hashing = HashingEmbeddingClient(dimensions=128)
    print("hashing dims:", hashing.dimensions)
    print("hashing vector length:", len(hashing.embed("refund policy")))
    print("normalized:", l2_normalize([3.0, 4.0]))

    # 2. Cache repeated texts; re-indexing unchanged documents is free.
    cached = CachedEmbeddingClient(hashing, max_size=256, ttl=3600)
    cached.embed("refund policy")
    cached.embed("refund policy")
    cached.embed_many(["refund policy", "shipping"])
    print("cache stats:", cached.stats())

    # 3. OpenAI (or a compatible endpoint). Requires the ``ai`` extra.
    #    The client is lazy, so this line works without the package installed.
    openai_client = OpenAIEmbeddingClient(
        "text-embedding-3-small",
        dimensions=512,
        batch_size=64,
        max_retries=2,
    )
    print("openai model:", openai_client.model, "batch:", openai_client.batch_size)

    # 4. Local model via sentence-transformers or llama-cpp-python.
    local = LocalEmbeddingClient(
        "sentence-transformers/all-MiniLM-L6-v2",
        backend="sentencetransformers",
        dimensions=384,
        normalize=True,
        batch_size=32,
    )
    print("local backend:", local.backend, "dims:", local.dimensions)

    # 5. Any class implementing embed/embed_many works with the harness.
    custom = LengthEmbedder()
    print("custom vector:", custom.embed("hello world"))
    print("custom batch:", custom.embed_many(["a", "bbb"]))


if __name__ == "__main__":
    main()
