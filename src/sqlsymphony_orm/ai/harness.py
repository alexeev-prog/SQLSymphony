"""A minimal RAG/agent harness built on SQLSymphony vectors."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from sqlsymphony_orm.ai.embeddings import EmbeddingClient
from sqlsymphony_orm.vectors import VectorIndex

if TYPE_CHECKING:
    from sqlsymphony_orm.models.orm_models import Model


class AgentHarness:
    """Store embeddings for model rows and answer prompts with local context.

    ::

        harness = AgentHarness(Document, "embedding", embedder, dimensions=384)
        harness.index_documents()
        answer = harness.answer("What is the refund policy?", llm=my_completion_fn)

    ``llm`` is any callable ``prompt: str -> str`` (an OpenAI chat client, a
    local llama-cpp completion, ...).  The harness builds a prompt with the
    top-k similar documents and returns the LLM's answer.
    """

    def __init__(
        self,
        model: type[Model],
        vector_column: str,
        embedder: EmbeddingClient,
        *,
        dimensions: int,
        top_k: int = 3,
    ) -> None:
        self.model = model
        self.vector_column = vector_column
        self.embedder = embedder
        self.top_k = top_k
        self.vector_index = VectorIndex(model, vector_column, dimensions=dimensions)

    def index_documents(
        self, instances: list[Model] | None = None, columns: list[str] | None = None
    ) -> int:
        """Compute embeddings for model rows and persist them.

        ``columns`` defaults to all non-primary-key fields (joined by
        newline).  Returns the number of indexed rows.
        """
        instances = instances if instances is not None else list(self.model.objects.all())
        if not instances:
            return 0
        columns = columns or [
            name for name in self.model._original_fields if name != self.model.get_pk_field().name
        ]
        texts = []
        for instance in instances:
            parts = []
            for column in columns:
                value = getattr(instance, column, None)
                if value is not None:
                    parts.append(str(value))
            texts.append("\n".join(parts))
        embeddings = self.embedder.embed_many(texts)
        for instance, vector in zip(instances, embeddings, strict=False):
            setattr(instance, self.vector_column, vector)
        self.model.objects.bulk_update(instances, [self.vector_column])
        return len(instances)

    def similar(self, query: str, *, k: int | None = None) -> list[tuple[Any, float]]:
        """Return the top-``k`` model rows closest to ``query``."""
        vector = self.embedder.embed(query)
        return self.vector_index.knn(vector, k=k or self.top_k)

    def build_prompt(self, query: str, *, k: int | None = None) -> str:
        rows = self.similar(query, k=k)
        context = "\n\n".join(str(instance) for instance, _ in rows)
        return (
            "Answer the question using only the context below.\n\n"
            f"CONTEXT:\n{context}\n\nQUESTION: {query}"
        )

    def answer(self, query: str, llm: Callable[[str], str], *, k: int | None = None) -> str:
        """Run the LLM over a prompt built from similar rows."""
        prompt = self.build_prompt(query, k=k)
        return llm(prompt)


__all__ = ["AgentHarness"]
