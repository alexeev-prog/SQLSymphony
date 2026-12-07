"""Embedding clients (remote OpenAI, local models and an offline hashing client)."""

from __future__ import annotations

import hashlib
import math
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Iterator
from typing import Any

from sqlsymphony_orm.performance.cache import InMemoryCache

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


def l2_normalize(vector: list[float]) -> list[float]:
    """Return a unit-length copy of ``vector`` (zeros stay zeros)."""
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0.0:
        return [0.0 for _ in vector]
    return [value / norm for value in vector]


def _chunked(items: list[str], size: int) -> Iterator[list[str]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


class EmbeddingClient(ABC):
    """Abstract embedding provider.

    Implementations return a list of floats with a fixed dimensionality from
    :meth:`embed` (a single text) or :meth:`embed_many` (a batch).  The optional
    :attr:`dimensions` attribute lets :class:`~sqlsymphony_orm.ai.harness.AgentHarness`
    infer the vector size instead of receiving it as an argument.
    """

    dimensions: int | None = None

    @abstractmethod
    def embed(self, text: str) -> list[float]:
        raise NotImplementedError

    @abstractmethod
    def embed_many(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError


class HashingEmbeddingClient(EmbeddingClient):
    """Deterministic, offline embeddings via signed feature hashing.

    Each token is hashed with BLAKE2b into one of ``dimensions`` buckets, and
    the accumulated vector is L2-normalised.  The client is fast, has no
    dependencies and is reproducible across processes, which makes it suitable
    for tests, examples and fully offline demos.

    It is **not** a semantic model: texts are close only when they share
    tokens.  For real semantic search use :class:`OpenAIEmbeddingClient` or
    :class:`LocalEmbeddingClient`.
    """

    dimensions: int

    def __init__(self, dimensions: int = 256, *, normalize: bool = True) -> None:
        if dimensions <= 0:
            raise ValueError("dimensions must be positive")
        self.dimensions = dimensions
        self.normalize = normalize

    def _embed_text(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for token in _TOKEN_RE.findall(text.lower()):
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "little") % self.dimensions
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[index] += sign
        return l2_normalize(vector) if self.normalize else vector

    def embed(self, text: str) -> list[float]:
        return self._embed_text(text)

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_text(text) for text in texts]


class CachedEmbeddingClient(EmbeddingClient):
    """Cache embeddings in memory and only call the wrapped client on misses.

    The cache is an LRU map with a per-entry TTL (``ttl=0`` disables expiry).
    Re-indexing unchanged documents therefore costs nothing, and repeated
    queries reuse their vectors.
    """

    def __init__(
        self,
        client: EmbeddingClient,
        *,
        max_size: int = 1024,
        ttl: int = 3600,
    ) -> None:
        self.client = client
        self.dimensions = client.dimensions
        self._cache = InMemoryCache(max_size=max_size, ttl=ttl)
        self.hits = 0
        self.misses = 0

    def _cached(self, text: str) -> list[float] | None:
        if not self._cache.has(text):
            return None
        value = self._cache.get(text)
        return list(value)

    def embed(self, text: str) -> list[float]:
        cached = self._cached(text)
        if cached is not None:
            self.hits += 1
            return cached
        self.misses += 1
        vector = self.client.embed(text)
        self._cache.set(text, list(vector))
        return vector

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        results: list[list[float] | None] = [None] * len(texts)
        pending: dict[str, list[int]] = {}
        for index, text in enumerate(texts):
            cached = self._cached(text)
            if cached is not None:
                self.hits += 1
                results[index] = cached
            else:
                self.misses += 1
                pending.setdefault(text, []).append(index)
        if pending:
            unique = list(pending)
            vectors = self.client.embed_many(unique)
            if len(vectors) != len(unique):
                raise ValueError(
                    f"Embedding client returned {len(vectors)} vectors for {len(unique)} texts"
                )
            for text, vector in zip(unique, vectors, strict=True):
                stored = [float(value) for value in vector]
                self._cache.set(text, stored)
                for index in pending[text]:
                    results[index] = list(stored)
        output: list[list[float]] = []
        for item in results:
            if item is None:  # pragma: no cover - defensive
                raise RuntimeError("Embedding cache produced an empty result")
            output.append(item)
        return output

    def stats(self) -> dict[str, int]:
        """Return ``hits``, ``misses`` and the current cache ``size``."""
        return {"hits": self.hits, "misses": self.misses, "size": len(self._cache)}

    def clear(self) -> None:
        self._cache.clear()
        self.hits = 0
        self.misses = 0


class OpenAIEmbeddingClient(EmbeddingClient):
    """Embeddings through the OpenAI API (or a compatible endpoint).

    The ``openai`` package is imported lazily, so constructing the client costs
    nothing and works without the extra installed.  Large batches are split
    into ``batch_size`` chunks; transient failures can be retried with an
    exponential backoff via ``max_retries``.
    """

    def __init__(
        self,
        model: str = "text-embedding-3-small",
        *,
        api_key: str | None = None,
        api_base: str | None = None,
        dimensions: int | None = None,
        batch_size: int = 64,
        normalize: bool = False,
        timeout: float | None = None,
        max_retries: int = 0,
        retry_delay: float = 0.1,
    ) -> None:
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        if max_retries < 0:
            raise ValueError("max_retries cannot be negative")
        self.model = model
        self.api_key = api_key
        self.api_base = api_base
        self.dimensions = dimensions
        self.batch_size = batch_size
        self.normalize = normalize
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_delay = retry_delay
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
        if self.timeout is not None:
            kwargs["timeout"] = self.timeout
        self._client = OpenAI(**kwargs)
        return self._client

    def _create(self, inputs: Any) -> Any:
        client = self._get_client()
        extra = {"dimensions": self.dimensions} if self.dimensions else {}
        attempt = 0
        while True:
            try:
                return client.embeddings.create(model=self.model, input=inputs, **extra)
            except Exception:
                if attempt >= self.max_retries:
                    raise
                time.sleep(self.retry_delay * (2**attempt))
                attempt += 1

    def _vector(self, values: Any) -> list[float]:
        vector = [float(value) for value in values]
        return l2_normalize(vector) if self.normalize else vector

    def embed(self, text: str) -> list[float]:
        response = self._create(text)
        return self._vector(response.data[0].embedding)

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        results: list[list[float]] = []
        for batch in _chunked(texts, self.batch_size):
            response = self._create(batch)
            ordered: list[list[float] | None] = [None] * len(batch)
            for item in response.data:
                ordered[item.index] = [float(value) for value in item.embedding]
            for values in ordered:
                if values is None:
                    raise ValueError("Embedding response is missing an item")
                results.append(self._vector(values))
        return results


class LocalEmbeddingClient(EmbeddingClient):
    """Embeddings from a local model via llama-cpp-python or sentence-transformers.

    ``backend`` selects the implementation:

    * ``"llama"`` — uses ``llama_cpp.Llama.create_embedding``;
    * ``"sentencetransformers"`` (or ``"st"``) — uses
      ``sentence_transformers.SentenceTransformer``.
    """

    def __init__(
        self,
        model: str,
        *,
        backend: str = "sentencetransformers",
        dimensions: int | None = None,
        normalize: bool = True,
        batch_size: int | None = None,
        **kwargs: Any,
    ) -> None:
        self.model = model
        self.backend = backend.lower()
        self.dimensions = dimensions
        self.normalize = normalize
        self.batch_size = batch_size
        self.kwargs = kwargs
        self._model: Any | None = None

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
            self._model = SentenceTransformer(self.model, **self.kwargs)
            return self._model
        raise ValueError(f"Unknown local embedding backend: {self.backend}")

    def embed(self, text: str) -> list[float]:
        return self.embed_many([text])[0]

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self._load()
        if self.backend == "llama":
            result: list[list[float]] = []
            for text in texts:
                output = model.create_embedding(text)
                embedding = output["data"][0]["embedding"]
                result.append([float(value) for value in embedding])
            return result
        options: dict[str, Any] = {"normalize_embeddings": self.normalize}
        if self.batch_size is not None:
            options["batch_size"] = self.batch_size
        embeddings = model.encode(texts, **options)
        return [[float(value) for value in row] for row in embeddings]


__all__ = [
    "CachedEmbeddingClient",
    "EmbeddingClient",
    "HashingEmbeddingClient",
    "LocalEmbeddingClient",
    "OpenAIEmbeddingClient",
    "l2_normalize",
]
