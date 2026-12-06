"""Export ORM data to dataframes (pandas / polars / pyarrow).

Each exporter accepts a list of model instances (or a queryset) and returns the
corresponding object.  DataFrame conversion is optional; importing this module
never fails when a backend library is missing — the specific exporter does.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sqlsymphony_orm.models.orm_models import Model


def _rows(instances: list[Model]) -> list[dict[str, Any]]:
    return [instance.to_dict() for instance in instances]


def to_pandas(instances: list[Model]) -> Any:
    """Convert model instances to a pandas DataFrame."""
    try:
        import pandas as pd
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise ImportError("to_pandas requires pandas. Install sqlsymphony-orm[ml]") from exc
    return pd.DataFrame(_rows(instances))


def to_polars(instances: list[Model]) -> Any:
    """Convert model instances to a polars DataFrame."""
    try:
        import polars as pl
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise ImportError("to_polars requires polars. Install sqlsymphony-orm[ml]") from exc
    rows = _rows(instances)
    if not rows:
        return pl.DataFrame({})
    return pl.DataFrame(rows)


def to_arrow_table(instances: list[Model]) -> Any:
    """Convert model instances to a pyarrow Table."""
    try:
        import pyarrow as pa
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise ImportError("to_arrow_table requires pyarrow. Install sqlsymphony-orm[ml]") from exc
    rows = _rows(instances)
    if not rows:
        return pa.table({})
    columns = {key: [row.get(key) for row in rows] for key in rows[0]}
    return pa.table(columns)


def to_arrow_batches(instances: list[Model], batch_size: int = 10_000) -> Any:
    """Yield pyarrow RecordBatches in chunks."""
    try:
        import pyarrow as pa
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise ImportError("to_arrow_batches requires pyarrow. Install sqlsymphony-orm[ml]") from exc
    rows = _rows(instances)
    if not rows:
        yield pa.record_batch({})
        return
    columns: dict[str, list[Any]] = {key: [] for key in rows[0]}
    for row in rows:
        for key, value in row.items():
            columns[key].append(value)
        if len(columns[rows_keys_first(columns)]) >= batch_size:
            yield pa.record_batch(columns)
            columns = {key: [] for key in columns}
    if columns and columns[rows_keys_first(columns)]:
        yield pa.record_batch(columns)


def rows_keys_first(columns: dict[str, list[Any]]) -> str:
    return next(iter(columns))


__all__ = ["to_arrow_batches", "to_arrow_table", "to_pandas", "to_polars"]
