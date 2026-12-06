"""Embedding clients (remote OpenAI and local models)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class EmbeddingClient(ABC):
    """Abstract embedding provider.

    Implementations must return a list of floats with a fixed dimensionality
    from :meth:`embed` (a single text) or :meth:`embed_many`.
    """

    @abstractmethod
    def embed(self, text: str) -> list[float]:
        raise NotImplementedError

    @abstractmethod
    def embed_many(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError


class OpenAIEmbeddingClient(EmbeddingClient):
    """Embeddings through the OpenAI API (or a compatible endpoint).

    The ``openai`` package is imported lazily; the client pings either
    ``api_base`` or the default endpoint.
    """

    def __init__(
        self,
        model: str = "text-embedding-3-small",
        *,
        api_key: str | None = None,
        api_base: str | None = None,
        dimensions: int | None = None,
    ) -> None:
        self.model = model
        self.api_key = api_key
        self.api_base = api_base
        self.dimensions = dimensions
        self._client: Any | None = None

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            from openai import OpenAI
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise ImportError(
                "OpenAIEmbeddingClient requires openai. Install sqlsymphony-orm[ai]"
            ) from exc
        kwargs: dict[str, Any] = {}
        if self.api_key:
            kwargs["api_key"] = self.api_key
        if self.api_base:
            kwargs["base_url"] = self.api_base
        self._client = OpenAI(**kwargs)
        return self._client

    def embed(self, text: str) -> list[float]:
        client = self._get_client()
        extra = {"dimensions": self.dimensions} if self.dimensions else {}
        response = client.embeddings.create(model=self.model, input=text, **extra)
        return [float(value) for value in response.data[0].embedding]

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        client = self._get_client()
        extra = {"dimensions": self.dimensions} if self.dimensions else {}
        response = client.embeddings.create(model=self.model, input=texts, **extra)
        result: list[list[float]] = [None] * len(texts)  # type: ignore[list-item]
        for item in response.data:
            result[item.index] = [float(value) for value in item.embedding]
        return result


class LocalEmbeddingClient(EmbeddingClient):
    """Embeddings from a local model via llama-cpp-python or sentence-transformers.

    ``backend`` selects the implementation:

    * ``"llama"`` — uses ``llama_cpp.Llama.create_embedding``.
    * ``"sentencetransformers"`` — uses ``sentence_transformers.SentenceTransformer``.
    """

    def __init__(
        self,
        model: str,
        *,
        backend: str = "sentencetransformers",
        **kwargs: Any,
    ) -> None:
        self.model = model
        self.backend = backend.lower()
        self.kwargs = kwargs
        self._model: Any | None = None
        self._dimensions: int | None = kwargs.get("dimensions")

    def _load(self) -> Any:
        if self._model is not None:
            return self._model
        if self.backend == "llama":
            try:
                from llama_cpp import Llama
            except ImportError as exc:  # pragma: no cover - optional dependency
                raise ImportError("LocalEmbeddingClient(llama) requires llama-cpp-python") from exc
            self._model = Llama(model_path=self.model, embedding=True, **self.kwargs)
            return self._model
        if self.backend in {"sentencetransformers", "st"}:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:  # pragma: no cover - optional dependency
                raise ImportError(
                    "LocalEmbeddingClient(st) requires sentence-transformers"
                ) from exc
            keys = {key for key in self.kwargs if key != "dimensions"}
            options = {key: self.kwargs[key] for key in keys}
            self._model = SentenceTransformer(self.model, **options)
            return self._model
        raise ValueError(f"Unknown local embedding backend: {self.backend}")

    def embed(self, text: str) -> list[float]:
        return self.embed_many([text])[0]

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        model = self._load()
        if self.backend == "llama":
            result: list[list[float]] = []
            for text in texts:
                output = model.create_embedding(text)
                embedding = output["data"][0]["embedding"]
                result.append([float(value) for value in embedding])
            return result
        embeddings = model.encode(texts, normalize_embeddings=True)
        return [[float(value) for value in row] for row in embeddings]


__all__ = ["EmbeddingClient", "LocalEmbeddingClient", "OpenAIEmbeddingClient"]
