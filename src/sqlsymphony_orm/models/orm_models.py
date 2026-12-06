"""Model metaclass, managers, query sets and relationships."""

from __future__ import annotations

import copy
import re
from collections import OrderedDict
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, ClassVar, Self, cast
from uuid import uuid4

from loguru import logger
from rich.console import Console
from rich.table import Table

from sqlsymphony_orm.constants import RESTRICTED_FIELDS
from sqlsymphony_orm.database.dialects import Dialect, SQLiteDialect
from sqlsymphony_orm.database.engine import Engine, get_default_engine, get_engine
from sqlsymphony_orm.database.schema import (
    SchemaBuilder,
    collect_constraints,
    collect_field_indexes,
)
from sqlsymphony_orm.datatypes.fields import (
    DateTimeField,
    Field,
    ForeignKey,
    IntegerField,
    ManyToManyField,
    SlugField,
)
from sqlsymphony_orm.datatypes.indexes import (
    CheckConstraint,
    Index,
    TableOptions,
    UniqueConstraint,
)
from sqlsymphony_orm.exceptions import (
    ConfigurationError,
    FieldNamingError,
    ModelDoesNotExist,
    ModelHookError,
    MultipleObjectsReturned,
    NullableFieldError,
    PrimaryKeyError,
    QueryError,
)
from sqlsymphony_orm.queries import Q, compile_q
from sqlsymphony_orm.utils.auditing import (
    AuditManager,
    BasicChangeObserver,
    InMemoryAuditStorage,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from typing import Any, Self

    from sqlsymphony_orm.async_orm.engine import AsyncEngine


class ModelManagerType(StrEnum):
    """Backend markers kept for compatibility with older releases."""

    SQLITE3 = "sqlite"
    POSTGRESQL = "postgresql"
    MYSQL = "mysql"


def snake_case(name: str) -> str:
    """Convert ``CamelCase`` to ``snake_case``."""
    first_pass = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", first_pass).lower()


@dataclass(frozen=True, slots=True)
class ModelOptions:
    """Resolved model metadata."""

    table_name: str
    database: str | Engine | None
    ordering: tuple[str, ...] = ()
    indexes: tuple[Index, ...] = ()
    unique_constraints: tuple[UniqueConstraint, ...] = ()
    check_constraints: tuple[CheckConstraint, ...] = ()
    table_options: TableOptions = dataclass_field(default_factory=TableOptions)
    abstract: bool = False


class ModelRegistry:
    """Global registry used to resolve string foreign keys and reverse relations."""

    _models: ClassVar[dict[str, type[Model]]] = {}

    @classmethod
    def register(cls, model: type[Model]) -> None:
        cls._models[model._model_name] = model
        cls._models[model.__name__] = model
        cls.resolve_relations()

    @classmethod
    def get(cls, name: str) -> type[Model] | None:
        return cls._models.get(name) or cls._models.get(name.lower())

    @classmethod
    def all(cls) -> tuple[type[Model], ...]:
        return tuple(dict.fromkeys(cls._models.values()))

    @classmethod
    def resolve_relations(cls) -> None:
        for model in cls.all():
            for field in model._original_fields.values():
                if isinstance(field, ForeignKey):
                    target = field.try_get_target_model()
                    if target is not None:
                        field.install_reverse(target)

    @classmethod
    def clear(cls) -> None:
        cls._models.clear()


class ModelMeta(type):
    """Collect fields, resolve metadata and create the default manager."""

    def __new__(
        mcls,
        name: str,
        bases: tuple[type[Any], ...],
        namespace: dict[str, Any],
        **kwargs: Any,
    ) -> type[Model]:
        abstract = bool(namespace.get("__abstract__", False))
        fields: OrderedDict[str, Field] = OrderedDict()

        for base in bases:
            for field_name, field in getattr(base, "_original_fields", {}).items():
                fields[field_name] = copy.deepcopy(field)

        for attribute_name, value in list(namespace.items()):
            if isinstance(value, Field):
                if attribute_name in RESTRICTED_FIELDS:
                    raise FieldNamingError(
                        f'Field name "{attribute_name}" is reserved by the ORM. '
                        f"Reserved names: {sorted(RESTRICTED_FIELDS)}"
                    )
                fields[attribute_name] = value

        primary_keys = [field_name for field_name, field in fields.items() if field.primary_key]
        if len(primary_keys) > 1:
            raise PrimaryKeyError(f"Model {name} declares multiple primary keys: {primary_keys}")
        if not abstract and not primary_keys:
            if "id" in namespace or "id" in fields:
                raise PrimaryKeyError(
                    f'Model {name} has no primary key and cannot auto-create "id"'
                )
            auto_field = IntegerField(primary_key=True)
            namespace["id"] = auto_field
            fields["id"] = auto_field
            primary_keys = ["id"]

        meta_class = namespace.get("Meta")
        inherited_database = next(
            (
                getattr(base, "__database__", None)
                for base in bases
                if getattr(base, "__database__", None)
            ),
            None,
        )
        database = namespace.get("__database__", inherited_database)
        table_name = (
            namespace.get("__tablename__")
            or getattr(meta_class, "table_name", None)
            or snake_case(name)
        )
        ordering = tuple(_as_list(getattr(meta_class, "ordering", ())))
        indexes = _as_list(getattr(meta_class, "indexes", ()))
        constraints = _as_list(getattr(meta_class, "constraints", ()))
        for constraint in constraints:
            if isinstance(constraint, Index):
                indexes.append(constraint)
        unique_together = getattr(meta_class, "unique_together", ()) or ()
        if isinstance(unique_together, str) or (
            isinstance(unique_together, tuple)
            and unique_together
            and isinstance(unique_together[0], str)
        ):
            unique_together = (unique_together,)
        for fields_tuple in unique_together:
            constraints.append(UniqueConstraint(fields=fields_tuple))

        unique_constraints, check_constraints = collect_constraints(
            cast(Any, _ModelPlaceholder(name)), constraints
        )
        table_options = _resolve_table_options(meta_class)

        new_class = cast("type[Model]", super().__new__(mcls, name, bases, namespace, **kwargs))
        new_class._original_fields = fields
        new_class._pk_field = fields[primary_keys[0]] if primary_keys else None
        new_class._pk_name = primary_keys[0] if primary_keys else None
        new_class._model_name = name.lower()
        new_class.table_name = table_name
        new_class.__tablename__ = table_name
        new_class.database_name = database if isinstance(database, str) else None
        new_class._engine = None
        new_class._table_ready = False
        new_class._meta = ModelOptions(
            table_name=table_name,
            database=database,
            ordering=ordering,
            indexes=tuple(indexes),
            unique_constraints=unique_constraints,
            check_constraints=check_constraints,
            table_options=table_options,
            abstract=abstract,
        )
        for field_name, field in fields.items():
            field.__set_name__(new_class, field_name)
            field.contribute_to_class(new_class, field_name)

        new_class._meta = replace(new_class._meta, indexes=collect_field_indexes(new_class))
        if not abstract:
            new_class.objects = Manager(new_class)
            ModelRegistry.register(new_class)
        return new_class


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (str, bytes)):
        return [value]
    try:
        return list(value)
    except TypeError:
        return [value]


class _ModelPlaceholder:
    """Tiny adapter used while validating constraints before the class exists."""

    def __init__(self, name: str) -> None:
        self.__name__ = name


def _resolve_table_options(meta_class: type[Any] | None) -> TableOptions:
    if meta_class is None:
        return TableOptions()
    options = getattr(meta_class, "table_options", None)
    if isinstance(options, TableOptions):
        return options
    if isinstance(options, dict):
        return TableOptions(**options)
    return TableOptions(without_rowid=bool(getattr(meta_class, "without_rowid", False)))


class QuerySet:
    """Immutable, chainable query over one model."""

    def __init__(
        self,
        model: type[Model],
        *,
        engine: Engine | None = None,
        filters: Q | None = None,
        excludes: tuple[Q, ...] = (),
        ordering: tuple[str, ...] = (),
        limit: int | None = None,
        offset: int | None = None,
        select_related: tuple[str, ...] = (),
    ) -> None:
        self.model = model
        self._engine_override = engine
        self._filters = filters
        self._excludes = excludes
        self._ordering = ordering
        self._limit = limit
        self._offset = offset
        self._select_related = select_related
        self._selected_fields: tuple[str, ...] | None = None

    # --- immutability ----------------------------------------------------
    def _clone(self, **changes: Any) -> QuerySet:
        values: dict[str, Any] = {
            "engine": self._engine_override,
            "filters": self._filters,
            "excludes": self._excludes,
            "ordering": self._ordering,
            "limit": self._limit,
            "offset": self._offset,
            "select_related": self._select_related,
        }
        values.update(changes)
        return QuerySet(self.model, **values)

    def using(self, engine: Engine) -> QuerySet:
        return self._clone(engine=engine)

    # --- composition -----------------------------------------------------
    def filter(self, *expressions: Q, **kwargs: Any) -> QuerySet:
        new_q = Q(*expressions, **kwargs) if expressions or kwargs else None
        if new_q is None or not new_q:
            return self._clone()
        combined = new_q if self._filters is None else self._filters & new_q
        return self._clone(filters=combined)

    def exclude(self, *expressions: Q, **kwargs: Any) -> QuerySet:
        new_q = Q(*expressions, **kwargs) if expressions or kwargs else None
        if new_q is None or not new_q:
            return self._clone()
        return self._clone(excludes=(*self._excludes, ~new_q))

    def order_by(self, *fields: str) -> QuerySet:
        return self._clone(ordering=tuple(fields))

    def limit(self, value: int) -> QuerySet:
        return self._clone(limit=value)

    def offset(self, value: int) -> QuerySet:
        return self._clone(offset=value)

    # --- eager loading ---------------------------------------------------
    def select_related(self, *fields: str) -> QuerySet:
        """Eagerly load forward foreign keys with one extra query per level."""
        normalized: list[str] = []
        for field_name in fields:
            current = self.model
            parts = field_name.split("__")
            for part in parts:
                field = current._original_fields.get(part)
                if field is None or not isinstance(field, ForeignKey):
                    raise QueryError(f'"{part}" is not a forward foreign key on {current.__name__}')
                current = field.get_target_model()
            normalized.append(field_name)
        combined = tuple(dict.fromkeys((*self._select_related, *normalized)))
        return self._clone(select_related=combined)

    def _eager_load(self, rows: list[Model]) -> list[Model]:
        if not self._select_related or not rows:
            return rows
        engine = self.engine
        for path in self._select_related:
            segments = path.split("__")
            current_rows: list[Model] = rows
            current_model = self.model
            for segment in segments:
                field = current_model._original_fields.get(segment)
                if field is None or not isinstance(
                    field, ForeignKey
                ):  # pragma: no cover - validated in select_related
                    msg = f'"{segment}" is not a forward foreign key on {current_model.__name__}'
                    raise QueryError(msg)
                target = field.get_target_model()
                ids: set[Any] = set()
                for instance in current_rows:
                    raw = instance.__dict__.get(segment)
                    if raw is not None:
                        ids.add(raw.pk if hasattr(raw, "pk") else raw)
                if not ids:
                    current_rows = []
                    break
                related = (
                    target.objects.using(engine)
                    .filter(**{target.get_pk_field().name + "__in": list(ids)})
                    .all()
                )
                by_pk = {obj.pk: obj for obj in related}
                for instance in current_rows:
                    raw = instance.__dict__.get(segment)
                    pk_value = getattr(raw, "pk", raw)
                    obj = by_pk.get(pk_value)
                    if obj is not None:
                        instance._relation_cache[segment] = obj
                current_model = target
                current_rows = [obj for obj in related]
        return rows

    def prefetch_related(self, *fields: str) -> QuerySet:
        """Alias kept for API compatibility; eager loading is used under the hood."""
        raise NotImplementedError(
            "prefetch_related is not implemented; use select_related for forward FKs"
        )

    # --- streaming -------------------------------------------------------
    def rolling(self, batch_size: int = 1000) -> Iterator[Model]:
        """Yield model instances in bounded batches (keyset pagination).

        Unlike ``all()`` this never materializes the whole result set.  Requires
        the query to be ordered by a unique key; falls back to ``pk`` ordering.
        """
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        ordering = self._ordering or self.model._meta.ordering or ("pk",)
        if not ordering:  # pragma: no cover - the fallback keeps it non-empty
            ordering = ("pk",)
        key_name = ordering[0].lstrip("+-")
        descending = ordering[0].startswith("-")
        where: Q | None = self._filters
        offset = self._offset or 0
        limit = self._limit
        seen = 0
        last: Any = None
        n_groups = 0
        while True:
            filters = where
            if last is not None:
                lookup = f"{key_name}__lt" if descending else f"{key_name}__gt"
                cursor_q = Q(**{lookup: last})
                filters = cursor_q if filters is None else filters & cursor_q
            batch_q = QuerySet(
                self.model,
                engine=self._engine_override,
                filters=filters,
                excludes=self._excludes,
                ordering=self._ordering or (key_name,),
                limit=batch_size,
                offset=offset if last is None else None,
            )
            batch = batch_q._fetch()
            if not batch:
                break
            n_groups += 1
            for instance in batch:
                if limit is not None and seen >= limit:
                    return
                yield instance
                last = getattr(instance, key_name) if hasattr(instance, key_name) else instance.pk
                seen += 1
            if len(batch) < batch_size:
                break
            offset = 0

    # --- diagnostics -----------------------------------------------------
    def explain(self, analyze: bool = False) -> str:
        """Return the query plan (``EXPLAIN``) text without executing the query."""
        sql, params = self._select_sql()
        if self.dialect.name == "sqlite":
            prefix = "EXPLAIN QUERY PLAN"
        else:
            prefix = "EXPLAIN ANALYZE" if analyze else "EXPLAIN"
        cursor = self.engine.execute(f"{prefix} {sql}", params)
        return "\n".join(" | ".join(str(cell) for cell in row) for row in cursor.fetchall())

    # --- bulk ------------------------------------------------------------
    @property
    def engine(self) -> Engine:
        return self._engine_override or self.model.get_engine()

    @property
    def dialect(self) -> Dialect:
        return self.engine.dialect

    def _field_column(self, field_name: str) -> str:
        field: Field | None
        if field_name == "pk":
            field = self.model.get_pk_field()
        else:
            field = self.model._original_fields.get(field_name)
            if field is None:
                if field_name in {"*"}:
                    return field_name
                raise QueryError(f'Unknown field "{field_name}" on model {self.model.__name__}')
        return field.db_column or field.name

    def _order_sql(self) -> str:
        ordering = self._ordering or self.model._meta.ordering
        if not ordering:
            ordering = ("pk",)
        parts: list[str] = []
        for item in ordering:
            descending = item.startswith("-")
            name = item.lstrip("+-")
            column = self._field_column(name)
            parts.append(f"{self.dialect.quote(column)} {'DESC' if descending else 'ASC'}")
        return ", ".join(parts)

    def _where_sql(self) -> tuple[str, tuple[Any, ...]]:
        filters = self._filters
        for exclusion in self._excludes:
            filters = exclusion if filters is None else filters & exclusion
        if filters is None or not filters:
            return "", ()
        return compile_q(filters, self.dialect, self.model)

    def _select_sql(self, columns: list[str] | None = None) -> tuple[str, tuple[Any, ...]]:
        if columns is None:
            columns = [
                field.db_column or field.name for field in self.model._original_fields.values()
            ]
        rendered = ", ".join(self.dialect.quote(column) for column in columns)
        sql = f"SELECT {rendered} FROM {self.dialect.quote(self.model.table_name)}"
        where, params = self._where_sql()
        if where:
            sql += f" WHERE {where}"
        sql += f" ORDER BY {self._order_sql()}"
        sql += self.dialect.limit_offset_sql(self._limit, self._offset)
        return sql, params

    def _count_sql(self) -> tuple[str, tuple[Any, ...]]:
        sql = f"SELECT COUNT(*) FROM {self.dialect.quote(self.model.table_name)}"
        where, params = self._where_sql()
        if where:
            sql += f" WHERE {where}"
        return sql, params

    def _fetch_rows(self) -> list[Any]:
        sql, params = self._select_sql()
        return list(self.engine.fetchall(sql, params))

    def _instantiate(self, row: Any) -> Model:
        return self.model._from_row(row, self.engine)

    def _fetch(self) -> list[Model]:
        rows = [self._instantiate(row) for row in self._fetch_rows()]
        return self._eager_load(rows)

    # --- terminal --------------------------------------------------------
    def all(self) -> list[Model]:
        return self._fetch()

    def first(self) -> Model | None:
        rows = self._clone(limit=1)._fetch()
        return rows[0] if rows else None

    def last(self) -> Model | None:
        ordering = self._ordering or self.model._meta.ordering or ("pk",)
        reversed_ordering = tuple(
            item[1:] if item.startswith("-") else f"-{item}" for item in ordering
        )
        rows = self._clone(ordering=reversed_ordering, limit=1)._fetch()
        return rows[0] if rows else None

    def get(self, *expressions: Q, **kwargs: Any) -> Model:
        rows = self.filter(*expressions, **kwargs)._clone(limit=2)._fetch()
        if not rows:
            raise ModelDoesNotExist(f"{self.model.__name__} matching query does not exist")
        if len(rows) > 1:
            raise MultipleObjectsReturned(f"get() returned more than one {self.model.__name__}")
        return rows[0]

    def count(self) -> int:
        if self._limit is not None or self._offset is not None:
            return len(self._fetch_rows())
        sql, params = self._count_sql()
        row = self.engine.fetchone(sql, params)
        return int(row[0]) if row else 0

    def exists(self) -> bool:
        rows = self._clone(limit=1)._fetch_rows()
        return bool(rows)

    def values(self, *fields: str) -> list[dict[str, Any]]:
        selected = fields or tuple(self.model._original_fields)
        for name in selected:
            if name != "pk" and name not in self.model._original_fields:
                raise QueryError(f'Unknown field "{name}"')
        result: list[dict[str, Any]] = []
        for instance in self._fetch():
            data = instance.to_dict()
            result.append(
                {name: (instance.pk if name == "pk" else data[name]) for name in selected}
            )
        return result

    def values_list(self, *fields: str, flat: bool = False) -> list[Any]:
        if flat and len(fields) != 1:
            raise QueryError("flat=True requires exactly one field")
        rows = self.values(*fields)
        if flat:
            return [row[fields[0]] for row in rows]
        return [tuple(row[name] for name in fields or row) for row in rows]

    def update(self, **kwargs: Any) -> int:
        if not kwargs:
            return 0
        assignments: list[str] = []
        params: list[Any] = []
        for name, value in kwargs.items():
            if name == "pk":
                raise QueryError("Primary key cannot be updated")
            field = self.model._original_fields.get(name)
            if field is None:
                raise QueryError(f'Unknown field "{name}"')
            cleaned = field.clean(value)
            assignments.append(
                f"{self.dialect.quote(field.db_column or name)} = {self.dialect.placeholder}"
            )
            params.append(field.to_db_value(cleaned))
        where, where_params = self._where_sql()
        sql = f"UPDATE {self.dialect.quote(self.model.table_name)} SET {', '.join(assignments)}"
        if where:
            sql += f" WHERE {where}"
            params.extend(where_params)
        cursor = self.engine.execute(sql, tuple(params))
        return max(int(cursor.rowcount), 0)

    def delete(self) -> int:
        sql = f"DELETE FROM {self.dialect.quote(self.model.table_name)}"
        where, params = self._where_sql()
        if where:
            sql += f" WHERE {where}"
        cursor = self.engine.execute(sql, params)
        return max(int(cursor.rowcount), 0)

    def create(self, **kwargs: Any) -> Model:
        instance = self.model(**kwargs)
        instance.save(engine=self.engine)
        return instance

    def bulk_create(self, instances: list[Model]) -> list[Model]:
        """Insert many instances efficiently using one ``executemany`` statement.

        Auto-increment primary keys are not written back (the driver API makes
        that unreliable across backends); callers should use UUID/v7 keys or
        re-query afterwards.
        """
        if not instances:
            return []
        engine = self.engine
        self.model._ensure_table(engine)
        pk_field = self.model.get_pk_field()
        fields = list(self.model._original_fields.values())
        columns: list[str] = []
        value_fields: list[Any] = []
        for field in fields:
            if field.primary_key and field.auto_increment:
                continue
            columns.append(field.db_column or field.name)
            value_fields.append(field)
        if not columns:
            raise QueryError(f"Model {self.model.__name__} has no insertable columns")
        rows: list[tuple[Any, ...]] = []
        for instance in instances:
            values = tuple(field.value_from_instance(instance) for field in value_fields)
            rows.append(values)
        sql = engine.dialect.insert_sql(self.model.table_name, columns)
        # executemany cannot consume a RETURNING result set (sqlite3 raises
        # "bad parameter"); auto-increment ids are recovered from lastrowid.
        cursor = engine.executemany(sql, rows)
        if pk_field.auto_increment:
            lastrowid = getattr(cursor, "lastrowid", None)
            if lastrowid is None and engine.parsed.scheme == "sqlite":
                row = engine.fetchone("SELECT last_insert_rowid()")
                lastrowid = row[0] if row else None
            if lastrowid is not None:
                start = int(lastrowid) - len(instances) + 1
                for index, instance in enumerate(instances):
                    setattr(instance, pk_field.name, start + index)
        for instance in instances:
            instance._persisted = True
        return instances

    def bulk_update(self, instances: list[Model], fields: list[str]) -> int:
        """Update many instances by primary key using one ``executemany``."""
        if not instances:
            return 0
        if not fields:
            raise QueryError("bulk_update requires at least one field")
        engine = self.engine
        pk_field = self.model.get_pk_field()
        pk_column = pk_field.db_column or pk_field.name
        assignments: list[str] = []
        for name in fields:
            field = self.model._original_fields.get(name)
            if field is None:
                raise QueryError(f'Unknown field "{name}"')
            if field.primary_key:
                raise QueryError("Cannot update the primary key with bulk_update")
            assignments.append(
                f"{engine.dialect.quote(field.db_column or name)} = {engine.dialect.placeholder}"
            )
        sql = (
            f"UPDATE {engine.dialect.quote(self.model.table_name)} "
            f"SET {', '.join(assignments)} "
            f"WHERE {engine.dialect.quote(pk_column)} = {engine.dialect.placeholder}"
        )
        rows: list[tuple[Any, ...]] = []
        for instance in instances:
            values = []
            for name in fields:
                field = self.model._original_fields[name]
                values.append(field.value_from_instance(instance))
            values.append(instance.pk)
            rows.append(tuple(values))
        cursor = engine.executemany(sql, rows)
        return max(int(cursor.rowcount), 0) if cursor.rowcount is not None else len(instances)

    def get_or_create(
        self, defaults: dict[str, Any] | None = None, **kwargs: Any
    ) -> tuple[Model, bool]:
        """Return ``(instance, created)``, fetching or inserting as needed."""
        try:
            return self.get(**kwargs), False
        except ModelDoesNotExist:
            params = dict(kwargs)
            params.update(defaults or {})
            return self.create(**params), True

    def update_or_create(
        self, defaults: dict[str, Any] | None = None, **kwargs: Any
    ) -> tuple[Model, bool]:
        """Update the matching row or create it; returns ``(instance, created)``."""
        try:
            instance = self.get(**kwargs)
        except ModelDoesNotExist:
            params = dict(kwargs)
            params.update(defaults or {})
            return self.create(**params), True
        for name, value in (defaults or {}).items():
            setattr(instance, name, value)
        instance.save(engine=self.engine)
        return instance, False

    def iter(self, batch_size: int = 1000) -> Iterator[Model]:
        return self.rolling(batch_size=batch_size)

    # --- container protocol ---------------------------------------------
    def __iter__(self) -> Iterator[Model]:
        return iter(self._fetch())

    def __len__(self) -> int:
        return self.count()

    def __getitem__(self, index: int | slice) -> Any:
        return self._fetch()[index]

    def __bool__(self) -> bool:
        return self.exists()

    def __repr__(self) -> str:
        return f"<QuerySet {self.model.__name__}>"


class RelatedManager:
    """Manager exposed on the reverse side of a foreign key."""

    def __init__(self, instance: Model, field: ForeignKey) -> None:
        self.instance = instance
        self.field = field
        self.model = cast("type[Model]", field.model)

    def _queryset(self) -> QuerySet:
        return self.model.objects.using(self.instance._get_bound_engine()).filter(
            **{self.field.name: self.instance}
        )

    def all(self) -> list[Model]:
        return self._queryset().all()

    def filter(self, *expressions: Q, **kwargs: Any) -> QuerySet:
        return self._queryset().filter(*expressions, **kwargs)

    def exclude(self, *expressions: Q, **kwargs: Any) -> QuerySet:
        return self._queryset().exclude(*expressions, **kwargs)

    def get(self, **kwargs: Any) -> Model:
        return self._queryset().get(**kwargs)

    def first(self) -> Model | None:
        return self._queryset().first()

    def count(self) -> int:
        return self._queryset().count()

    def exists(self) -> bool:
        return self._queryset().exists()

    def create(self, **kwargs: Any) -> Model:
        kwargs[self.field.name] = self.instance
        return self._queryset().create(**kwargs)

    def add(self, instance: Model) -> Model:
        setattr(instance, self.field.name, self.instance)
        instance.save(engine=self.instance._get_bound_engine())
        return instance

    def __iter__(self) -> Iterator[Model]:
        return iter(self.all())

    def __len__(self) -> int:
        return self.count()

    def __repr__(self) -> str:
        return f"<RelatedManager {self.model.__name__}>"


class RelatedManagerDescriptor:
    """Descriptor that binds a :class:`RelatedManager` to an instance."""

    def __init__(self, field: ForeignKey) -> None:
        self.field = field

    def __get__(self, instance: Model | None, owner: type[Model] | None = None) -> Any:
        if instance is None:
            return self
        return RelatedManager(instance, self.field)


class SingleRelatedObjectDescriptor:
    """Descriptor for the reverse side of a unique foreign key."""

    def __init__(self, field: ForeignKey) -> None:
        self.field = field

    def __get__(self, instance: Model | None, owner: type[Model] | None = None) -> Any:
        if instance is None:
            return self
        cache_key = f"_related_{self.field.name}"
        if cache_key in instance.__dict__:
            return instance.__dict__[cache_key]
        model = cast("type[Model]", self.field.model)
        related = (
            model.objects.using(instance._get_bound_engine())
            .filter(**{self.field.name: instance})
            .first()
        )
        if related is not None:
            instance.__dict__[cache_key] = related
        return related


class ManyToManyManager:
    """Manager for the join table of a :class:`ManyToManyField`.

    Provides ``add``, ``remove``, ``clear``, ``set`` and the familiar
    ``all``/``filter``/``count``/``exists`` read methods against the related
    model.
    """

    def __init__(self, instance: Model, field: ManyToManyField) -> None:
        self.instance = instance
        self.field = field
        self.model = field.get_target_model()

    def _engine(self) -> Engine:
        return self.instance._get_bound_engine()

    @property
    def join_table(self) -> str:
        return self.field.join_table_name

    def _columns(self) -> tuple[str, str]:
        return (
            f"{snake_case(type(self.instance).__name__)}_id",
            f"{snake_case(self.model.__name__)}_id",
        )

    def _queryset(self) -> QuerySet:
        engine = self._engine()
        left_col, right_col = self._columns()
        target_pk = self.model.get_pk_field().db_column or self.model.get_pk_field().name
        sql = (
            f"SELECT {engine.dialect.quote(right_col)} FROM {engine.dialect.quote(self.join_table)} "
            f"WHERE {engine.dialect.quote(left_col)} = {engine.dialect.placeholder}"
        )
        cursor = engine.execute(sql, (self.instance.pk,))
        ids = [row[0] for row in cursor.fetchall()]
        if not ids:
            return QuerySet(self.model, engine=engine).filter(pk__in=[])
        return QuerySet(self.model, engine=engine).filter(**{target_pk + "__in": ids})

    def all(self) -> list[Model]:
        return self._queryset().all()

    def filter(self, *expressions: Q, **kwargs: Any) -> QuerySet:
        return self._queryset().filter(*expressions, **kwargs)

    def exclude(self, *expressions: Q, **kwargs: Any) -> QuerySet:
        return self._queryset().exclude(*expressions, **kwargs)

    def get(self, **kwargs: Any) -> Model:
        return self._queryset().get(**kwargs)

    def first(self) -> Model | None:
        return self._queryset().first()

    def count(self) -> int:
        return self._queryset().count()

    def exists(self) -> bool:
        return self._queryset().exists()

    def add(self, *instances: Model) -> None:
        """Insert rows into the join table (idempotent per pair)."""
        if not instances:
            return
        engine = self._engine()
        left_col, right_col = self._columns()
        existing_sql = (
            f"SELECT {engine.dialect.quote(right_col)} FROM {engine.dialect.quote(self.join_table)} "
            f"WHERE {engine.dialect.quote(left_col)} = {engine.dialect.placeholder}"
        )
        cursor = engine.execute(existing_sql, (self.instance.pk,))
        existing = {row[0] for row in cursor.fetchall()}
        rows: list[tuple[Any, ...]] = []
        for instance in instances:
            pk_value = getattr(instance, self.model.get_pk_field().name)
            if pk_value in existing:
                continue
            rows.append((self.instance.pk, pk_value))
            existing.add(pk_value)
        if not rows:
            return
        engine.executemany(
            f"INSERT OR IGNORE INTO {engine.dialect.quote(self.join_table)} "
            f"({engine.dialect.quote(left_col)}, {engine.dialect.quote(right_col)}) "
            f"VALUES ({engine.dialect.placeholder}, {engine.dialect.placeholder})",
            rows,
        )

    def remove(self, *instances: Model) -> None:
        if not instances:
            return
        engine = self._engine()
        left_col, right_col = self._columns()
        for instance in instances:
            pk_value = getattr(instance, self.model.get_pk_field().name)
            engine.execute(
                f"DELETE FROM {engine.dialect.quote(self.join_table)} "
                f"WHERE {engine.dialect.quote(left_col)} = {engine.dialect.placeholder} "
                f"AND {engine.dialect.quote(right_col)} = {engine.dialect.placeholder}",
                (self.instance.pk, pk_value),
            )

    def clear(self) -> None:
        engine = self._engine()
        left_col, _ = self._columns()
        engine.execute(
            f"DELETE FROM {engine.dialect.quote(self.join_table)} "
            f"WHERE {engine.dialect.quote(left_col)} = {engine.dialect.placeholder}",
            (self.instance.pk,),
        )

    def set(self, instances: list[Model]) -> None:
        self.clear()
        self.add(*instances)

    def __iter__(self) -> Iterator[Model]:
        return iter(self.all())

    def __len__(self) -> int:
        return self.count()

    def __repr__(self) -> str:
        return f"<ManyToManyManager {self.model.__name__}>"


class Manager:
    """Default model manager and backwards-compatible CRUD facade.

    The class also provides ``a*`` async helpers that wrap the underlying sync
    engine in a thread-pool based
    :class:`~sqlsymphony_orm.async_orm.engine.AsyncEngine` on first use.
    """

    def __init__(self, model: type[Model], engine: Engine | None = None) -> None:
        self.model = model
        self._engine_override = engine
        self._async_engine: AsyncEngine | None = None

    def __get__(self, instance: Model | None, owner: type[Model] | None = None) -> Manager:
        return self

    @property
    def engine(self) -> Engine:
        return self._engine_override or self.model.get_engine()

    def async_engine(self) -> AsyncEngine:
        """Return (and lazily create) the async wrapper around the sync engine."""
        if self._async_engine is None:
            from sqlsymphony_orm.async_orm.engine import AsyncEngine

            self._async_engine = AsyncEngine(self.engine)
        return self._async_engine

    # --- async facade ----------------------------------------------------
    async def all_async(self) -> list[Model]:
        return await self.async_engine()._run_sync(self.all().all)

    async def aget(self, *expressions: Q, **kwargs: Any) -> Model:
        return await self.async_engine()._run_sync(self.all().get, *expressions, **kwargs)

    async def afirst(self) -> Model | None:
        return await self.async_engine()._run_sync(self.all().first)

    async def acount(self) -> int:
        return await self.async_engine()._run_sync(self.all().count)

    async def aexists(self) -> bool:
        return await self.async_engine()._run_sync(self.all().exists)

    async def acreate(self, **kwargs: Any) -> Model:
        return await self.async_engine()._run_sync(self.all().create, **kwargs)

    async def abulk_create(self, instances: list[Model]) -> list[Model]:
        return await self.async_engine()._run_sync(self.all().bulk_create, instances)

    async def aupdate(self, **kwargs: Any) -> int:
        return await self.async_engine()._run_sync(self.all().update, **kwargs)

    async def adelete(self) -> int:
        return await self.async_engine()._run_sync(self.all().delete)

    def aq(self, *expressions: Q, **kwargs: Any) -> Any:
        """Return an async queryset mirroring this manager."""
        from sqlsymphony_orm.async_orm.manager import AsyncQuerySet

        return AsyncQuerySet(self.model, self.async_engine()).filter(*expressions, **kwargs)

    # --- sync facade -----------------------------------------------------

    def using(self, engine: Engine) -> QuerySet:
        return QuerySet(self.model, engine=engine)

    def all(self) -> QuerySet:
        return QuerySet(self.model, engine=self._engine_override)

    def filter(self, *expressions: Any, first: bool = False, **kwargs: Any) -> Any:
        if expressions and isinstance(expressions[0], bool):
            first = expressions[0]
            expressions = expressions[1:]
        queryset = self.all().filter(*expressions, **kwargs)
        return queryset.first() if first else queryset

    def exclude(self, *expressions: Q, **kwargs: Any) -> QuerySet:
        return self.all().exclude(*expressions, **kwargs)

    def get(self, *expressions: Q, **kwargs: Any) -> Model:
        return self.all().get(*expressions, **kwargs)

    def create(self, **kwargs: Any) -> Model:
        return self.all().create(**kwargs)

    def bulk_create(self, instances: list[Model]) -> list[Model]:
        return self.all().bulk_create(instances)

    def bulk_update(self, instances: list[Model], fields: list[str]) -> int:
        return self.all().bulk_update(instances, fields)

    def get_or_create(
        self, defaults: dict[str, Any] | None = None, **kwargs: Any
    ) -> tuple[Model, bool]:
        return self.all().get_or_create(defaults=defaults, **kwargs)

    def update_or_create(
        self, defaults: dict[str, Any] | None = None, **kwargs: Any
    ) -> tuple[Model, bool]:
        return self.all().update_or_create(defaults=defaults, **kwargs)

    def iter(self, batch_size: int = 1000) -> Iterator[Model]:
        return self.all().rolling(batch_size=batch_size)

    def rolling(self, batch_size: int = 1000) -> Iterator[Model]:
        return self.all().rolling(batch_size=batch_size)

    def select_related(self, *fields: str) -> QuerySet:
        return self.all().select_related(*fields)

    def update(
        self,
        table_name: str | None = None,
        key: str | None = None,
        orig_field: Any = None,
        new_value: Any = None,
        **kwargs: Any,
    ) -> int:
        if table_name is None:
            return self.all().update(**kwargs)
        if key is None:
            raise QueryError("Column name is required for a legacy update")
        engine = self.engine
        sql = (
            f"UPDATE {engine.dialect.quote(table_name)} "
            f"SET {engine.dialect.quote(key)} = {engine.dialect.placeholder} "
            f"WHERE {engine.dialect.quote(key)} = {engine.dialect.placeholder}"
        )
        cursor = engine.execute(sql, (new_value, orig_field))
        return max(int(cursor.rowcount), 0)

    def delete(
        self,
        table_name: str | None = None,
        field_name: str | None = None,
        field_value: Any = None,
    ) -> int:
        if table_name is None:
            return self.all().delete()
        if field_name is None:
            raise QueryError("Column name is required for a legacy delete")
        engine = self.engine
        sql = (
            f"DELETE FROM {engine.dialect.quote(table_name)} "
            f"WHERE {engine.dialect.quote(field_name)} = {engine.dialect.placeholder}"
        )
        cursor = engine.execute(sql, (field_value,))
        return max(int(cursor.rowcount), 0)

    def count(self) -> int:
        return self.all().count()

    def exists(self) -> bool:
        return self.all().exists()

    def fetch(self) -> list[Model]:
        return self.all().all()

    def order_by(self, *fields: str) -> QuerySet:
        return self.all().order_by(*fields)

    def first(self) -> Model | None:
        return self.all().first()

    def last(self) -> Model | None:
        return self.all().last()

    def values(self, *fields: str) -> list[dict[str, Any]]:
        return self.all().values(*fields)

    def values_list(self, *fields: str, flat: bool = False) -> list[Any]:
        return self.all().values_list(*fields, flat=flat)

    def limit(self, value: int) -> QuerySet:
        return self.all().limit(value)

    def offset(self, value: int) -> QuerySet:
        return self.all().offset(value)

    # --- internal CRUD ---------------------------------------------------
    def _insert_instance(self, instance: Model, *, ignore: bool = False) -> Any:
        engine = self.engine
        fields = list(self.model._original_fields.values())
        pk_field = self.model.get_pk_field()
        if not pk_field.auto_increment and instance.pk is None:
            raise PrimaryKeyError(
                f"Primary key {self.model.__name__}.{pk_field.name} is required before insert"
            )
        columns: list[str] = []
        values: list[Any] = []
        for field in fields:
            value = field.value_from_instance(instance)
            if field.primary_key and field.auto_increment and value is None:
                continue
            columns.append(field.db_column or field.name)
            values.append(value)
        if not columns:
            sql = self._empty_insert_sql(engine)
            if engine.parsed.scheme == "postgresql":
                sql += engine.dialect.returning_clause(pk_field.db_column or pk_field.name)
                cursor = engine.execute(sql)
                row = cursor.fetchone()
                if row is not None:
                    setattr(instance, pk_field.name, row[0])
                return cursor
            cursor = engine.execute(sql)
        else:
            sql = engine.dialect.insert_sql(self.model.table_name, columns, ignore=ignore)
            sql += engine.dialect.returning_clause(pk_field.db_column or pk_field.name)
            cursor = engine.execute(sql, tuple(values))
        if pk_field.auto_increment:
            if engine.dialect.supports_returning and columns:
                row = cursor.fetchone()
                if row is not None:
                    setattr(instance, pk_field.name, row[0])
            elif cursor.lastrowid:
                setattr(instance, pk_field.name, cursor.lastrowid)
        return cursor

    def _empty_insert_sql(self, engine: Engine) -> str:
        if engine.parsed.scheme == "sqlite":
            return f"INSERT INTO {engine.dialect.quote(self.model.table_name)} DEFAULT VALUES"
        if engine.parsed.scheme == "mysql":
            return f"INSERT INTO {engine.dialect.quote(self.model.table_name)} () VALUES ()"
        return f"INSERT INTO {engine.dialect.quote(self.model.table_name)} DEFAULT VALUES"

    def _update_instance(self, instance: Model, fields: list[str] | None = None) -> int:
        engine = self.engine
        pk_field = self.model.get_pk_field()
        pk_value = instance.pk
        if pk_value is None:
            raise ConfigurationError("Cannot update a model without a primary key value")
        names = fields or [
            name for name, field in self.model._original_fields.items() if not field.primary_key
        ]
        assignments: list[str] = []
        values: list[Any] = []
        for name in names:
            field = self.model._original_fields[name]
            if field.primary_key:
                continue
            assignments.append(
                f"{engine.dialect.quote(field.db_column or name)} = {engine.dialect.placeholder}"
            )
            values.append(field.value_from_instance(instance))
        if not assignments:
            return 0
        sql = (
            f"UPDATE {engine.dialect.quote(self.model.table_name)} "
            f"SET {', '.join(assignments)} "
            f"WHERE {engine.dialect.quote(pk_field.db_column or pk_field.name)} = "
            f"{engine.dialect.placeholder}"
        )
        values.append(pk_value)
        cursor = engine.execute(sql, tuple(values))
        return max(int(cursor.rowcount), 0)

    def _delete_instance(self, instance: Model) -> int:
        if instance.pk is None:
            raise ConfigurationError("Cannot delete a model without a primary key value")
        pk_field = self.model.get_pk_field()
        return self._delete_where(
            pk_field.db_column or pk_field.name,
            instance.pk,
        )

    def _delete_where(self, column: str, value: Any) -> int:
        engine = self.engine
        sql = (
            f"DELETE FROM {engine.dialect.quote(self.model.table_name)} "
            f"WHERE {engine.dialect.quote(column)} = {engine.dialect.placeholder}"
        )
        cursor = engine.execute(sql, (value,))
        return max(int(cursor.rowcount), 0)

    # --- legacy facade ---------------------------------------------------
    def create_table(
        self, table_name: str | None = None, fields: dict[str, str] | None = None
    ) -> None:
        if fields is None:
            self.model.create_table(engine=self.engine)
            return
        table = table_name or self.model.table_name
        columns = ", ".join(
            f"{self.engine.dialect.quote(name)} {value}" for name, value in fields.items()
        )
        self.engine.execute(
            f"CREATE TABLE IF NOT EXISTS {self.engine.dialect.quote(table)} ({columns})"
        )

    def drop_table(self, table_name: str | None = None) -> None:
        table = table_name or self.model.table_name
        self.engine.execute(f"DROP TABLE IF EXISTS {self.engine.dialect.quote(table)}")
        if table == self.model.table_name:
            self.model._table_ready = False

    def close_connection(self) -> None:
        self.engine.close()

    def commit(self) -> None:
        self.engine.commit()

    def insert(
        self,
        table_name: str,
        formatted_fields: dict[str, str],
        pk: Any,
        model_class: Any,
        ignore: bool = False,
    ) -> None:
        columns: list[str] = []
        values: list[Any] = []
        for name, definition in formatted_fields.items():
            columns.append(name)
            values.append(
                pk if "PRIMARY KEY" in definition.upper() else getattr(model_class, name, None)
            )
        sql = self.engine.dialect.insert_sql(table_name, columns, ignore=ignore)
        self.engine.execute(sql, tuple(values))

    def execute(self, sql: str, values: tuple[Any, ...] = (), get_cursor: bool = False) -> Any:
        cursor = self.engine.execute(sql, values)
        if get_cursor:
            return [cursor, cursor.fetchall()]
        return cursor.fetchall()


class Model(metaclass=ModelMeta):
    """Base class for ORM models."""

    __abstract__: ClassVar[bool] = True
    __tablename__: ClassVar[str | None] = None
    __database__: ClassVar[str | Engine | None] = None
    __type__: ClassVar[ModelManagerType] = ModelManagerType.SQLITE3
    table_name: ClassVar[str]
    database_name: ClassVar[str | None]
    _model_name: ClassVar[str]
    _original_fields: ClassVar[OrderedDict[str, Field]]
    _pk_field: ClassVar[Field | None]
    _pk_name: ClassVar[str | None]
    _meta: ClassVar[ModelOptions]
    _engine: Engine | None = None
    _table_ready: bool = False
    objects: ClassVar[Manager]

    def __init__(self, **kwargs: Any) -> None:
        self._persisted = False
        self._relation_cache: dict[str, Model | None] = {}
        self._hooks: dict[str, list[tuple[Callable[..., Any], tuple[Any, ...]]]] = {}
        self._last_action: dict[str, Any] = {}
        self._engine: Engine | None = None
        self.unique_id = str(uuid4())
        self.audit_manager = AuditManager(InMemoryAuditStorage())
        self.audit_manager.attach(BasicChangeObserver())

        unknown = set(kwargs) - set(self._original_fields)
        if unknown:
            raise TypeError(
                f"Unknown field(s) for {type(self).__name__}: {', '.join(sorted(unknown))}"
            )

        for field_name, field in self._original_fields.items():
            if isinstance(field, ManyToManyField):
                continue
            if field_name in kwargs:
                value = kwargs[field_name]
            elif isinstance(field, DateTimeField) and (field.auto_now_add or field.auto_now):
                value = datetime.now(tz=UTC)
            elif field.has_default:
                value = field.get_default()
            else:
                value = None
            populated_slug = isinstance(field, SlugField) and field.populate_from is not None
            if (
                value is None
                and not field.null
                and not field.primary_key
                and not field.has_default
                and not populated_slug
            ):
                raise NullableFieldError(
                    f'Field "{field_name}" is set to NOT NULL, but it is empty'
                )
            if populated_slug and value is None:
                setattr(self, field_name, None)
            else:
                setattr(self, field_name, field.clean(value))

        for field_name, field in self._original_fields.items():
            if (
                isinstance(field, SlugField)
                and field.populate_from
                and not getattr(self, field_name)
            ):
                source = getattr(self, field.populate_from, None)
                if source is not None:
                    setattr(self, field_name, field.clean(source))

    # --- metadata --------------------------------------------------------
    @classmethod
    def get_pk_field(cls) -> Field:
        if cls._pk_field is None:
            raise PrimaryKeyError(f"Model {cls.__name__} has no primary key")
        return cast(Field, cls._pk_field)

    @classmethod
    def get_engine(cls, engine: Engine | None = None) -> Engine:
        if engine is not None:
            return engine
        configured = cls.__dict__.get("_engine")
        if configured is not None:
            return cast(Engine, configured)
        database = cls.__database__
        if isinstance(database, Engine):
            return database
        if isinstance(database, str):
            return get_engine(database)
        return get_default_engine()

    def _get_bound_engine(self, engine: Engine | None = None) -> Engine:
        if engine is not None:
            return engine
        bound = self.__dict__.get("_engine")
        if bound is not None:
            return cast(Engine, bound)
        return type(self).get_engine()

    @classmethod
    def create_table(cls, engine: Engine | None = None) -> None:
        if cls._meta.abstract:
            return
        active = cls.get_engine(engine)
        SchemaBuilder(cls, active.dialect).create(active)
        cls._table_ready = True

    @classmethod
    def drop_table(cls, engine: Engine | None = None) -> None:
        if cls._meta.abstract:
            return
        active = cls.get_engine(engine)
        SchemaBuilder(cls, active.dialect).drop(active)
        cls._table_ready = False

    @classmethod
    def table_exists(cls, engine: Engine | None = None) -> bool:
        return cls.get_engine(engine).table_exists(cls.table_name)

    @classmethod
    def _ensure_table(cls, engine: Engine) -> None:
        if not cls.__dict__.get("_table_ready", False):
            cls.create_table(engine=engine)

    @classmethod
    def _from_row(cls, row: Any, engine: Engine | None = None) -> Model:
        instance = cast(Any, cls.__new__(cls))
        instance._persisted = True
        instance._relation_cache = {}
        instance._hooks = {}
        instance._last_action = {}
        instance._engine = engine
        instance.unique_id = str(uuid4())
        instance.audit_manager = AuditManager(InMemoryAuditStorage())
        instance.audit_manager.attach(BasicChangeObserver())
        for field, value in zip(cls._original_fields.values(), row, strict=False):
            instance.__dict__[field.name] = field.from_db_value(value)
        return cast(Model, instance)

    # --- values ----------------------------------------------------------
    @property
    def pk(self) -> Any:
        return self.__dict__.get(self.get_pk_field().name)

    @property
    def _primary_key(self) -> dict[str, Any]:
        field = self.get_pk_field()
        return {"field": field, "field_name": field.name, "value": self.pk}

    @property
    def fields(self) -> dict[str, Any]:
        return self.to_dict()

    @property
    def hooks(self) -> dict[str, list[tuple[Callable[..., Any], tuple[Any, ...]]]]:
        return self._hooks

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for name, field in self._original_fields.items():
            raw = self.__dict__.get(name)
            if isinstance(field, ForeignKey):
                if raw is not None and not isinstance(raw, (int, str)) and hasattr(raw, "pk"):
                    raw = raw.pk
                result[name] = raw
            else:
                result[name] = field.from_db_value(raw)
        return result

    # --- hooks -----------------------------------------------------------
    def add_hook(
        self,
        action: str,
        func: Callable[..., Any],
        func_args: tuple[Any, ...] = (),
    ) -> None:
        aliases = {
            "save": "before_save",
            "update": "before_update",
            "delete": "before_delete",
        }
        event = aliases.get(action.lower(), action.lower())
        supported = {
            "before_save",
            "after_save",
            "before_update",
            "after_update",
            "before_delete",
            "after_delete",
        }
        if event not in supported:
            raise ModelHookError(
                f"Unknown hook action: {action}. Supported actions: {sorted(supported)}"
            )
        self._hooks.setdefault(event, []).append((func, func_args))

    def _run_hooks(self, event: str) -> None:
        for func, args in self._hooks.get(event, ()):
            try:
                func(*args)
            except Exception as exc:
                raise ModelHookError(f"Hook {event} failed: {exc}") from exc

    # --- CRUD ------------------------------------------------------------
    def save(self, ignore: bool = False, engine: Engine | None = None) -> Self:
        active = self._get_bound_engine(engine)
        self._engine = active
        self._ensure_table(active)
        for field in self._original_fields.values():
            if isinstance(field, DateTimeField) and field.auto_now:
                setattr(self, field.name, datetime.now(tz=UTC))
        self._run_hooks("before_save")
        manager = Manager(type(self), active)
        if self._persisted:
            manager._update_instance(self)
        else:
            manager._insert_instance(self, ignore=ignore)
            self._persisted = True
        self._run_hooks("after_save")
        return self

    def update(self, engine: Engine | None = None, **kwargs: Any) -> Self:
        if not self._persisted:
            for name, value in kwargs.items():
                if name == "pk":
                    pk_field = self.get_pk_field()
                    setattr(self, pk_field.name, pk_field.clean(value))
                    continue
                field = self._original_fields.get(name)
                if field is None:
                    raise QueryError(f'Unknown field "{name}"')
                setattr(self, name, field.clean(value))
            return self.save(engine=engine)
        if not kwargs:
            return self
        active = self._get_bound_engine(engine)
        self._engine = active
        changed: list[str] = []
        for name, value in kwargs.items():
            if name == "pk":
                raise QueryError("Primary key cannot be updated")
            field = self._original_fields.get(name)
            if field is None:
                raise QueryError(f'Unknown field "{name}"')
            old_value = getattr(self, name)
            cleaned = field.clean(value)
            setattr(self, name, cleaned)
            changed.append(name)
            self.audit_manager.track_changes(
                self._model_name,
                self.table_name,
                self.pk,
                name,
                old_value,
                cleaned,
            )
        self._run_hooks("before_update")
        Manager(type(self), active)._update_instance(self, changed)
        self._run_hooks("after_update")
        return self

    def delete(
        self,
        field_name: str | None = None,
        field_value: Any = None,
        engine: Engine | None = None,
    ) -> None:
        active = self._get_bound_engine(engine)
        self._engine = active
        if field_name is not None and field_value is not None:
            manager = Manager(type(self), active)
            manager.delete(self.table_name, field_name, field_value)
            return
        if self.pk is None:
            raise ConfigurationError("Cannot delete a model without a primary key value")
        self._run_hooks("before_delete")
        Manager(type(self), active)._delete_instance(self)
        self._persisted = False
        self.audit_manager.track_changes(
            self._model_name,
            self.table_name,
            self.pk,
            self.table_name,
            self._model_name,
            "<DELETED>",
        )
        self._last_action = {"type": "DELETE", "timestamp": datetime.now(tz=UTC)}
        self._run_hooks("after_delete")

    def refresh(self, engine: Engine | None = None) -> Self:
        active = self._get_bound_engine(engine)
        if self.pk is None:
            raise ConfigurationError("Cannot refresh a model without a primary key")
        fresh = type(self).objects.using(active).get(**{"pk": self.pk})
        for name in self._original_fields:
            self.__dict__[name] = fresh.__dict__.get(name)
        self._relation_cache = {}
        self._persisted = True
        self._engine = active
        return self

    def rollback_last_action(self, engine: Engine | None = None) -> None:
        if self._last_action.get("type") != "DELETE":
            return
        logger.info(f"[{self.table_name}] Rollback last delete")
        self._persisted = False
        self.save(engine=engine, ignore=True)
        self._last_action = {}

    def commit(self) -> None:
        self._get_bound_engine().commit()

    def get_audit_history(self) -> list[Any]:
        return self.audit_manager.get_audit_history(self._model_name, self.table_name, self.pk)

    def view_table_info(self) -> None:
        table = Table(title=f"Model {self._model_name} (table {self.table_name})")
        table.add_column("Field name", style="blue")
        table.add_column("Field class", style="cyan")
        table.add_column("SQL Field", style="magenta")
        table.add_column("Value", style="green")
        for name, field in self._original_fields.items():
            table.add_row(
                name,
                type(field).__name__,
                field.to_sql_type(),
                str(getattr(self, name)),
            )
        Console().print(table)

    def get_formatted_sql_fields(self, skip_primary_key: bool = False) -> dict[str, str]:
        return {
            name: _legacy_field_sql(field)
            for name, field in self._original_fields.items()
            if not (skip_primary_key and field.primary_key)
        }

    @classmethod
    def _class_get_formatted_sql_fields(cls, skip_primary_key: bool = False) -> dict[str, str]:
        return {
            name: _legacy_field_sql(field)
            for name, field in cls._original_fields.items()
            if not (skip_primary_key and field.primary_key)
        }

    # --- dunder ----------------------------------------------------------
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, type(self)):
            return NotImplemented
        if self.pk is None or other.pk is None:
            return self is other
        return bool(self.pk == other.pk)

    def __hash__(self) -> int:
        return hash((type(self), self.pk)) if self.pk is not None else id(self)

    def __repr__(self) -> str:
        return f"<{type(self).__name__} pk={self.pk!r}>"

    def __str__(self) -> str:
        return f"{type(self).__name__}(pk={self.pk!r})"


def _legacy_field_sql(field: Field) -> str:
    """Render a field definition without its name (legacy helpers expect this)."""
    parts = [field.to_sql_type()]
    if field.primary_key:
        parts.append("PRIMARY KEY")
    else:
        if not field.null:
            parts.append("NOT NULL")
        if field.unique:
            parts.append("UNIQUE")
        if field.has_default:
            parts.append(f"DEFAULT {SQLiteDialect().literal(field.get_default())}")
    return " ".join(parts)


__all__ = [
    "Manager",
    "ManyToManyManager",
    "Model",
    "ModelManagerType",
    "ModelMeta",
    "ModelOptions",
    "ModelRegistry",
    "QuerySet",
    "RelatedManager",
    "RelatedManagerDescriptor",
    "SingleRelatedObjectDescriptor",
    "snake_case",
]
