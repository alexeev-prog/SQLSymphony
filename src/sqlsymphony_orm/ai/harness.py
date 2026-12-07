"""A small RAG/agent harness built on SQLSymphony vectors.

The harness embeds model rows, searches them with :class:`~sqlsymphony_orm.vectors.VectorIndex`
and renders a prompt with numbered sources.  It does not depend on any hosted
provider: pass an :class:`~sqlsymphony_orm.ai.embeddings.EmbeddingClient` for
vectors and any ``prompt -> answer`` callable as the LLM.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from sqlsymphony_orm.ai.embeddings import EmbeddingClient
from sqlsymphony_orm.vectors import VectorIndex

if TYPE_CHECKING:
    from sqlsymphony_orm.models.orm_models import Model

DEFAULT_PROMPT_TEMPLATE = (
    "Answer the question using only the context below.\n"
    "If the context does not contain the answer, say that you do not know.\n\n"
    "CONTEXT:\n{context}\n\n"
    "QUESTION: {question}"
)


@dataclass(frozen=True)
class Retrieved:
    """A single retrieval hit: the model row, its distance and rendered text."""

    instance: Any
    score: float
    text: str


@dataclass(frozen=True)
class Answer:
    """An LLM answer together with the prompt and the sources used."""

    text: str
    sources: list[Retrieved] = field(default_factory=list)
    prompt: str = ""


def chunk_text(text: str, *, chunk_size: int = 1000, overlap: int = 100) -> list[str]:
    """Split ``text`` into word-aligned chunks of at most ``chunk_size`` chars.

    Consecutive chunks share up to ``overlap`` characters (whole words) so that
    sentences crossing a boundary stay retrievable.
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap must be non-negative and smaller than chunk_size")
    words = text.split()
    chunks: list[str] = []
    current: list[str] = []
    current_length = 0
    for word in words:
        addition = len(word) + (1 if current else 0)
        if current and current_length + addition > chunk_size:
            chunks.append(" ".join(current))
            if overlap:
                keep: list[str] = []
                keep_length = 0
                for previous in reversed(current):
                    extra = len(previous) + (1 if keep else 0)
                    if keep_length + extra > overlap:
                        break
                    keep.insert(0, previous)
                    keep_length += extra
                current = keep
                current_length = keep_length
            else:
                current = []
                current_length = 0
        current.append(word)
        current_length += len(word) + (1 if len(current) > 1 else 0)
    if current:
        chunks.append(" ".join(current))
    return chunks


class AgentHarness:
    """Store embeddings for model rows and answer prompts with local context.

    ::

        harness = AgentHarness(Document, "embedding", embedder, dimensions=384)
        harness.index_documents()
        result = harness.answer_with_sources("What is the refund policy?", llm=my_llm)
        print(result.text, result.sources)

    ``llm`` is any callable ``prompt: str -> str`` (an OpenAI chat client, a
    local llama-cpp completion, ...).  ``prompt_template`` must contain
    ``{context}`` and ``{question}`` placeholders; ``max_context_chars`` limits
    the assembled context.
    """

    def __init__(
        self,
        model: type[Model],
        vector_column: str,
        embedder: EmbeddingClient,
        *,
        dimensions: int | None = None,
        top_k: int = 3,
        metric: str = "l2",
        context_columns: list[str] | None = None,
        prompt_template: str | None = None,
        max_context_chars: int | None = None,
    ) -> None:
        resolved = dimensions if dimensions is not None else embedder.dimensions
        if resolved is None:
            raise ValueError(
                "dimensions is required when the embedding client does not define them"
            )
        fields = getattr(model, "_original_fields", {})
        if vector_column not in fields:
            raise ValueError(f'Unknown vector column "{vector_column}" on {model.__name__}')
        if context_columns is not None:
            unknown = [name for name in context_columns if name not in fields]
            if unknown:
                raise ValueError(f"Unknown context columns: {unknown}")
        if top_k <= 0:
            raise ValueError("top_k must be positive")
        if max_context_chars is not None and max_context_chars <= 0:
            raise ValueError("max_context_chars must be positive")
        self.model = model
        self.vector_column = vector_column
        self.embedder = embedder
        self.top_k = top_k
        self.context_columns = list(context_columns) if context_columns is not None else None
        self.prompt_template = prompt_template or DEFAULT_PROMPT_TEMPLATE
        self.max_context_chars = max_context_chars
        self.vector_index = VectorIndex(
            model,
            vector_column,
            dimensions=resolved,
            metric=metric,
        )

    def _columns(self) -> list[str]:
        if self.context_columns is not None:
            return self.context_columns
        pk_name = self.model.get_pk_field().name
        return [
            name
            for name in self.model._original_fields
            if name not in {pk_name, self.vector_column}
        ]

    def text_for(self, instance: Model) -> str:
        """Render the context columns of ``instance`` as plain text."""
        parts: list[str] = []
        for column in self._columns():
            value = getattr(instance, column, None)
            if value is None or value == "":
                continue
            parts.append(str(value))
        return "\n".join(parts)

    def _has_vector(self, instance: Model) -> bool:
        value = getattr(instance, self.vector_column, None)
        return value not in (None, "", "[]", [])

    def index_documents(
        self,
        instances: list[Model] | None = None,
        columns: list[str] | None = None,
        *,
        only_missing: bool = False,
    ) -> int:
        """Compute embeddings for model rows and persist them.

        ``columns`` defaults to the context columns (all non-primary-key,
        non-vector fields joined by newline).  With ``only_missing=True`` rows
        that already have a vector are skipped.  Returns the number of rows
        that were embedded.
        """
        rows = instances if instances is not None else list(self.model.objects.all())
        if only_missing:
            rows = [instance for instance in rows if not self._has_vector(instance)]
        if not rows:
            return 0
        fields = columns if columns is not None else self._columns()
        texts = []
        for instance in rows:
            parts = []
            for column in fields:
                value = getattr(instance, column, None)
                if value is not None and value != "":
                    parts.append(str(value))
            texts.append("\n".join(parts))
        embeddings = self.embedder.embed_many(texts)
        if len(embeddings) != len(rows):
            raise ValueError(
                f"Embedding client returned {len(embeddings)} vectors for {len(rows)} texts"
            )
        for instance, vector in zip(rows, embeddings, strict=True):
            setattr(instance, self.vector_column, vector)
        self.model.objects.using(self.vector_index.engine).bulk_update(rows, [self.vector_column])
        return len(rows)

    def retrieve(self, query: str, *, k: int | None = None) -> list[Retrieved]:
        """Return the top-``k`` rows closest to ``query`` with their text."""
        vector = self.embedder.embed(query)
        matches = self.vector_index.knn(vector, k=k or self.top_k)
        return [
            Retrieved(instance=instance, score=score, text=self.text_for(instance))
            for instance, score in matches
        ]

    def similar(self, query: str, *, k: int | None = None) -> list[tuple[Any, float]]:
        """Return ``(instance, distance)`` pairs (backwards-compatible helper)."""
        return [(item.instance, item.score) for item in self.retrieve(query, k=k)]

    def _render_context(self, sources: list[Retrieved]) -> str:
        if not sources:
            return "(no relevant context found)"
        blocks: list[str] = []
        total = 0
        for number, source in enumerate(sources, start=1):
            text = source.text.strip() or "(empty document)"
            prefix = f"[{number}] "
            if self.max_context_chars is not None:
                remaining = self.max_context_chars - total - len(prefix)
                if remaining <= 0:
                    break
                if len(text) > remaining:
                    text = text[: max(remaining - 3, 0)].rstrip() + "..."
            block = prefix + text
            blocks.append(block)
            total += len(block)
        return "\n\n".join(blocks)

    def _render_prompt(self, query: str, sources: list[Retrieved]) -> str:
        context = self._render_context(sources)
        return self.prompt_template.replace("{context}", context).replace("{question}", query)

    def build_prompt(self, query: str, *, k: int | None = None) -> str:
        """Build the prompt for ``query`` without calling the LLM."""
        sources = self.retrieve(query, k=k)
        return self._render_prompt(query, sources)

    def answer_with_sources(
        self, query: str, llm: Callable[[str], str], *, k: int | None = None
    ) -> Answer:
        """Run the LLM and return the answer, prompt and retrieved sources."""
        sources = self.retrieve(query, k=k)
        prompt = self._render_prompt(query, sources)
        return Answer(text=llm(prompt), sources=sources, prompt=prompt)

    def answer(self, query: str, llm: Callable[[str], str], *, k: int | None = None) -> str:
        """Run the LLM over a prompt built from similar rows."""
        return self.answer_with_sources(query, llm, k=k).text


__all__ = [
    "DEFAULT_PROMPT_TEMPLATE",
    "AgentHarness",
    "Answer",
    "Retrieved",
    "chunk_text",
]
