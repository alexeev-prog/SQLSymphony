"""Vector similarity search.

SQLite stores vectors as JSON arrays of floats in a normal table (the
``sqlite-vec`` extension can be loaded optionally for native
``vec_distance_L2``); PostgreSQL uses the ``vector`` extension.  Both paths are
exposed through a common :class:`VectorIndex` API so application code can switch
backends without changing the call site.
"""

from __future__ import annotations

import json
import math
from typing import TYPE_CHECKING, Any

from sqlsymphony_orm.database.engine import Engine

if TYPE_CHECKING:
    from sqlsymphony_orm.models.orm_models import Model


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        raise ValueError("Vectors must have the same dimensionality")
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def euclidean_distance(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        raise ValueError("Vectors must have the same dimensionality")
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b, strict=False)))


class VectorIndex:
    """Index vectors from ORM models.

    Parameters
    ----------
    model:
        The ORM model whose rows carry a vector column.
    vector_column:
        Name of the model field containing the vector (a ``list[float]`` or a
        JSON-encoded string).
    dimensions:
        Expected dimensionality; validated on insert.
    """

    def __init__(
        self,
        model: type[Model],
        vector_column: str,
        engine: Engine | None = None,
        *,
        dimensions: int,
    ) -> None:
        self.model = model
        self.vector_column = vector_column
        self.engine = engine or model.get_engine()
        self.dimensions = dimensions
        self._vec_loaded = self._try_load_vec()

    def _try_load_vec(self) -> bool:
        if self.engine.parsed.scheme != "sqlite":
            return False
        try:
            from sqlite_vec import loadable_path

            self.engine.connect().raw.enable_load_extension(True)
            self.engine.connect().raw.load_extension(loadable_path())
            return True
        except Exception:
            return False

    def _encode(self, vector: list[float]) -> Any:
        if len(vector) != self.dimensions:
            raise ValueError(f"Vector has {len(vector)} dimensions, expected {self.dimensions}")
        if self.engine.parsed.scheme == "postgresql":
            return "[" + ",".join(str(float(x)) for x in vector) + "]"
        return json.dumps([float(x) for x in vector])

    def _decode(self, value: Any) -> list[float]:
        if value is None:
            return []
        if isinstance(value, (list, tuple)):
            return [float(x) for x in value]
        if isinstance(value, str):
            return [float(x) for x in json.loads(value) if not isinstance(x, str)]
        return [float(x) for x in value]

    def create_extension(self) -> None:
        """Enable the backing extension (sqlite-vec or pgvector)."""
        if self.engine.parsed.scheme == "sqlite":
            self._try_load_vec()
        elif self.engine.parsed.scheme == "postgresql":
            self.engine.execute("CREATE EXTENSION IF NOT EXISTS vector")

    def add(self, instance: Model) -> None:
        vec = self._decode(getattr(instance, self.vector_column, None))
        if not vec:
            return
        setattr(instance, self.vector_column, self._encode(vec))
        instance.save(engine=self.engine)

    def knn(self, query: list[float], *, k: int = 10) -> list[tuple[Any, float]]:
        """Return ``(instance, distance)`` for the k nearest neighbors.

        Distance is Euclidean L2 in every backend so callers get a single
        interpretation (sqlite-vec and pgvector use L2 by default).
        """
        if k <= 0:
            raise ValueError("k must be positive")
        if self.engine.parsed.scheme == "sqlite" and self._vec_loaded:
            return self._knn_sqlite(query, k)
        if self.engine.parsed.scheme == "postgresql":
            return self._knn_pg(query, k)
        return self._knn_scan(query, k)

    def _knn_sqlite(self, query: list[float], k: int) -> list[tuple[Any, float]]:
        rows = self.model.objects.using(self.engine).all()
        scored: list[tuple[Any, float]] = []
        for instance in rows:
            vec = self._decode(getattr(instance, self.vector_column, None))
            if len(vec) != self.dimensions:
                continue
            distance = euclidean_distance(query, vec)
            scored.append((instance, distance))
        scored.sort(key=lambda item: item[1])
        return scored[:k]

    def _knn_pg(self, query: list[float], k: int) -> list[tuple[Any, float]]:
        column = self.engine.dialect.quote(self.vector_column)
        table = self.engine.dialect.quote(self.model.table_name)
        pk_column = self.engine.dialect.quote(
            self.model.get_pk_field().db_column or self.model.get_pk_field().name
        )
        sql = (
            f"SELECT {pk_column} FROM {table} "
            f"ORDER BY {column} <-> {self.engine.dialect.placeholder} LIMIT {int(k)}"
        )
        cursor = self.engine.execute(sql, (self._encode(query),))
        ids = [row[0] for row in cursor.fetchall()]
        if not ids:
            return []
        pk_name = self.model.get_pk_field().name
        by_pk = {
            obj.pk: obj
            for obj in self.model.objects.using(self.engine).filter(**{pk_name + "__in": ids}).all()
        }
        result: list[tuple[Any, float]] = []
        for pk_value in ids:
            obj = by_pk.get(pk_value)
            if obj is None:
                continue
            vec = self._decode(getattr(obj, self.vector_column, None))
            result.append((obj, euclidean_distance(query, vec)))
        return result

    def _knn_scan(self, query: list[float], k: int) -> list[tuple[Any, float]]:
        rows = self.model.objects.using(self.engine).all()
        scored: list[tuple[Any, float]] = []
        for instance in rows:
            vec = self._decode(getattr(instance, self.vector_column, None))
            if len(vec) != self.dimensions:
                continue
            scored.append((instance, euclidean_distance(query, vec)))
        scored.sort(key=lambda item: item[1])
        return scored[:k]


__all__ = ["VectorIndex", "cosine_similarity", "euclidean_distance"]
