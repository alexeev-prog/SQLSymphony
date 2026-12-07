"""Vector similarity search.

SQLite stores vectors as JSON arrays of floats in a normal table; when the
``sqlite-vec`` extension is available it is loaded for native distance helpers
(the current SQLite path still scores rows in Python, so the extension is
optional).  PostgreSQL uses the ``vector`` extension with the ``<->`` (L2) or
``<=>`` (cosine) operators.  A pure-Python scan keeps every backend working
without extensions.
"""

from __future__ import annotations

import json
import math
from typing import TYPE_CHECKING, Any

from sqlsymphony_orm.database.engine import Engine

if TYPE_CHECKING:
    from sqlsymphony_orm.models.orm_models import Model

METRICS = ("l2", "cosine")


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        raise ValueError("Vectors must have the same dimensionality")
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def cosine_distance(a: list[float], b: list[float]) -> float:
    """Return ``1 - cosine_similarity`` (0.0 = identical direction)."""
    return 1.0 - cosine_similarity(a, b)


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
        Expected dimensionality; validated on insert and on query.
    metric:
        ``"l2"`` (default, Euclidean) or ``"cosine"`` (``1 - cos``).  Smaller
        values mean more similar in both cases.
    """

    def __init__(
        self,
        model: type[Model],
        vector_column: str,
        engine: Engine | None = None,
        *,
        dimensions: int,
        metric: str = "l2",
    ) -> None:
        if dimensions <= 0:
            raise ValueError("dimensions must be positive")
        if metric not in METRICS:
            raise ValueError(f"Unknown metric {metric!r}; expected one of {METRICS}")
        self.model = model
        self.vector_column = vector_column
        self.engine = engine or model.get_engine()
        self.dimensions = dimensions
        self.metric = metric
        self._vec_loaded = self._try_load_vec()

    @property
    def backend(self) -> str:
        """Return the active search backend (``pgvector``/``sqlite-vec``/``scan``)."""
        scheme = self.engine.parsed.scheme
        if scheme == "postgresql":
            return "pgvector"
        if scheme == "sqlite" and self._vec_loaded:
            return "sqlite-vec"
        return "scan"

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

    def _distance(self, a: list[float], b: list[float]) -> float:
        if self.metric == "cosine":
            return cosine_distance(a, b)
        return euclidean_distance(a, b)

    def _validate_query(self, query: list[float]) -> None:
        if len(query) != self.dimensions:
            raise ValueError(
                f"Query vector has {len(query)} dimensions, expected {self.dimensions}"
            )

    def create_extension(self) -> bool:
        """Enable the backing extension (sqlite-vec or pgvector)."""
        if self.engine.parsed.scheme == "sqlite":
            self._vec_loaded = self._try_load_vec()
            return self._vec_loaded
        if self.engine.parsed.scheme == "postgresql":
            self.engine.execute("CREATE EXTENSION IF NOT EXISTS vector")
            return True
        return False

    def add(self, instance: Model) -> None:
        """Persist the instance's current vector in encoded form."""
        vector = self._decode(getattr(instance, self.vector_column, None))
        if not vector:
            return
        original = getattr(instance, self.vector_column)
        setattr(instance, self.vector_column, self._encode(vector))
        try:
            instance.save(engine=self.engine)
        finally:
            setattr(instance, self.vector_column, original)

    def add_many(self, instances: list[Model]) -> int:
        """Encode and persist vectors for several instances in one update."""
        prepared: list[Model] = []
        originals: list[Any] = []
        for instance in instances:
            vector = self._decode(getattr(instance, self.vector_column, None))
            if not vector:
                continue
            originals.append(getattr(instance, self.vector_column))
            setattr(instance, self.vector_column, self._encode(vector))
            prepared.append(instance)
        if not prepared:
            return 0
        try:
            self.model.objects.using(self.engine).bulk_update(prepared, [self.vector_column])
        finally:
            for instance, original in zip(prepared, originals, strict=True):
                setattr(instance, self.vector_column, original)
        return len(prepared)

    def remove(self, instance: Model) -> None:
        """Clear the stored vector for ``instance``."""
        if instance.pk is None:
            raise ValueError("Cannot remove a vector from an unsaved instance")
        setattr(instance, self.vector_column, None)
        instance.save(engine=self.engine)

    def knn(self, query: list[float], *, k: int = 10) -> list[tuple[Any, float]]:
        """Return ``(instance, distance)`` for the k nearest neighbors.

        Distances follow :attr:`metric`: Euclidean L2 or ``1 - cosine``.  In
        both cases the closest row comes first.
        """
        if k <= 0:
            raise ValueError("k must be positive")
        self._validate_query(query)
        if self.engine.parsed.scheme == "sqlite" and self._vec_loaded:
            return self._knn_sqlite(query, k)
        if self.engine.parsed.scheme == "postgresql":
            return self._knn_pg(query, k)
        return self._knn_scan(query, k)

    def _score_rows(self, query: list[float], k: int) -> list[tuple[Any, float]]:
        rows = self.model.objects.using(self.engine).all()
        scored: list[tuple[Any, float]] = []
        for instance in rows:
            vector = self._decode(getattr(instance, self.vector_column, None))
            if len(vector) != self.dimensions:
                continue
            scored.append((instance, self._distance(query, vector)))
        scored.sort(key=lambda item: item[1])
        return scored[:k]

    def _knn_sqlite(self, query: list[float], k: int) -> list[tuple[Any, float]]:
        return self._score_rows(query, k)

    def _knn_scan(self, query: list[float], k: int) -> list[tuple[Any, float]]:
        return self._score_rows(query, k)

    def _knn_pg(self, query: list[float], k: int) -> list[tuple[Any, float]]:
        column = self.engine.dialect.quote(self.vector_column)
        table = self.engine.dialect.quote(self.model.table_name)
        pk_column = self.engine.dialect.quote(
            self.model.get_pk_field().db_column or self.model.get_pk_field().name
        )
        operator = "<=>" if self.metric == "cosine" else "<->"
        sql = (
            f"SELECT {pk_column} FROM {table} "
            f"ORDER BY {column} {operator} {self.engine.dialect.placeholder} LIMIT {int(k)}"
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
            vector = self._decode(getattr(obj, self.vector_column, None))
            result.append((obj, self._distance(query, vector)))
        return result


__all__ = [
    "METRICS",
    "VectorIndex",
    "cosine_distance",
    "cosine_similarity",
    "euclidean_distance",
]
