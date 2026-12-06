"""Typed model fields, descriptors and relationship fields."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any, ClassVar, cast

from sqlsymphony_orm.constants import ON_DELETE_ACTIONS
from sqlsymphony_orm.exceptions import (
    FieldValidationError,
    NullableFieldError,
    RelationError,
)
from sqlsymphony_orm.utils.slugger import slugify

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from sqlsymphony_orm.models.orm_models import Model


JSONValue = dict[str, Any] | list[Any] | str | int | float | bool | None


class Field:
    """Base descriptor for a typed database column.

    Fields both describe SQL (through ``sql_type`` and attributes used by the
    dialect/schema builder) and act as data descriptors storing Python values in
    ``instance.__dict__``.
    """

    sql_type: ClassVar[str] = "TEXT"
    python_type: ClassVar[type[Any] | tuple[type[Any], ...]] = object

    def __init__(
        self,
        *,
        primary_key: bool = False,
        unique: bool = False,
        null: bool = True,
        default: Any = None,
        index: bool = False,
        db_column: str | None = None,
        validators: Sequence[Callable[[Any], bool]] = (),
        choices: Iterable[Any] | None = None,
        help_text: str = "",
        auto_increment: bool = False,
        editable: bool = True,
        insert_ignore: bool = False,
    ) -> None:
        self.primary_key = primary_key
        self.unique = unique
        self.null = False if primary_key else null
        self.default = default
        self.index = index
        self.db_column = db_column
        self.validators = tuple(validators)
        self.choices = tuple(choices) if choices is not None else None
        self.help_text = help_text
        self.auto_increment = auto_increment
        self.editable = editable
        self.insert_ignore = insert_ignore
        self.name: str = ""
        self.model: type[Model] | None = None

    def __set_name__(self, owner: type[Any], name: str) -> None:
        if not self.name:
            self.name = name

    def contribute_to_class(self, model: type[Model], name: str) -> None:
        """Attach the field to a model class."""
        self.name = name
        self.model = model
        if self.db_column is None:
            self.db_column = name

    @property
    def has_default(self) -> bool:
        return self.default is not None

    def get_default(self) -> Any:
        if callable(self.default):
            return self.default()
        return self.default

    def __get__(self, instance: Any, owner: type[Any] | None = None) -> Any:
        if instance is None:
            return self
        return instance.__dict__.get(self.name)

    def __set__(self, instance: Any, value: Any) -> None:
        instance.__dict__[self.name] = self.to_python(value)

    def to_python(self, value: Any) -> Any:
        """Convert a database/user value to the field's Python type."""
        if value is None:
            return None
        if self.python_type is object or isinstance(value, self.python_type):
            return value
        python_type = cast(type[Any], self.python_type)
        return python_type(value)

    def to_db_value(self, value: Any) -> Any:
        """Convert a Python value to a driver-friendly value."""
        return self.to_python(value)

    def from_db_value(self, value: Any) -> Any:
        """Convert a value returned by the database."""
        return self.to_python(value)

    def validate(self, value: Any) -> bool:
        """Return ``True`` when ``value`` is valid for this field."""
        if value is None:
            return self.null
        if self.choices is not None and value not in self.choices:
            return False
        if self.python_type is object:
            return True
        return isinstance(value, self.python_type)

    def clean(self, value: Any) -> Any:
        """Validate and convert ``value`` or raise a descriptive exception."""
        if value is None:
            if self.primary_key:
                return None
            if self.null:
                return None
            if self.has_default:
                return self.to_python(self.get_default())
            raise NullableFieldError(f'Field "{self.name}" is set to NOT NULL, but it is empty')
        try:
            converted = self.to_python(value)
        except (TypeError, ValueError, InvalidOperation) as exc:
            raise FieldValidationError(
                f'Field "{self.name}" received an invalid value: {value!r}'
            ) from exc
        if not self.validate(converted):
            raise FieldValidationError(f'Field "{self.name}" received an invalid value: {value!r}')
        for validator in self.validators:
            try:
                is_valid = validator(converted)
            except Exception as exc:
                raise FieldValidationError(
                    f'Validator for field "{self.name}" failed: {exc}'
                ) from exc
            if not is_valid:
                raise FieldValidationError(
                    f'Validator for field "{self.name}" rejected value {converted!r}'
                )
        return converted

    def to_sql_type(self) -> str:
        """Return the generic SQL type (dialects may refine it)."""
        return self.sql_type

    def value_from_instance(self, instance: Model) -> Any:
        """Return the raw Python value that should be sent to the database."""
        return self.to_db_value(instance.__dict__.get(self.name))

    def __str__(self) -> str:
        return f"<{type(self).__name__} {self.name or '?'}>"

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(primary_key={self.primary_key}, unique={self.unique}, "
            f"null={self.null}, default={self.default!r})"
        )


class IntegerField(Field):
    """Integer column, optionally an auto-incrementing primary key."""

    sql_type = "INTEGER"
    python_type = int

    def __init__(
        self,
        max_value: int | None = None,
        min_value: int | None = None,
        primary_key: bool = False,
        unique: bool = False,
        null: bool = True,
        default: int | None = None,
        *,
        index: bool = False,
        db_column: str | None = None,
        auto_increment: bool | None = None,
        validators: Sequence[Callable[[Any], bool]] = (),
        choices: Iterable[Any] | None = None,
        help_text: str = "",
    ) -> None:
        if primary_key and default is not None:
            raise ValueError('The parameter "default" is not used for PrimaryKey')
        if auto_increment is None:
            auto_increment = primary_key
        if auto_increment and not primary_key:
            raise ValueError("auto_increment is only supported on a primary key")
        super().__init__(
            primary_key=primary_key,
            unique=unique,
            null=null,
            default=default,
            index=index,
            db_column=db_column,
            validators=validators,
            choices=choices,
            help_text=help_text,
            auto_increment=auto_increment,
        )
        self.max_value = max_value
        self.min_value = min_value

    def to_python(self, value: Any) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool):
            raise ValueError("Boolean values are not valid integers")
        return int(value)

    def validate(self, value: Any) -> bool:
        if value is None:
            return self.null or self.primary_key
        if not isinstance(value, int) or isinstance(value, bool):
            return False
        if self.min_value is not None and value < self.min_value:
            return False
        if self.max_value is not None and value > self.max_value:
            return False
        return not (self.choices is not None and value not in self.choices)


class BigIntegerField(IntegerField):
    """64-bit integer column."""

    sql_type = "BIGINT"


class SmallIntegerField(IntegerField):
    """Small integer column."""

    sql_type = "SMALLINT"


class FloatField(Field):
    """Floating point column."""

    sql_type = "REAL"
    python_type = float

    def __init__(
        self,
        min_value: float | None = None,
        max_value: float | None = None,
        unique: bool = False,
        null: bool = True,
        default: float | None = None,
        *,
        index: bool = False,
        db_column: str | None = None,
        validators: Sequence[Callable[[Any], bool]] = (),
        choices: Iterable[Any] | None = None,
        help_text: str = "",
    ) -> None:
        super().__init__(
            unique=unique,
            null=null,
            default=default,
            index=index,
            db_column=db_column,
            validators=validators,
            choices=choices,
            help_text=help_text,
        )
        self.min_value = min_value
        self.max_value = max_value

    def to_python(self, value: Any) -> float | None:
        if value is None:
            return None
        if isinstance(value, bool):
            raise ValueError("Boolean values are not valid floats")
        return float(value)

    def validate(self, value: Any) -> bool:
        if value is None:
            return self.null
        if not isinstance(value, float):
            return False
        if self.min_value is not None and value < self.min_value:
            return False
        if self.max_value is not None and value > self.max_value:
            return False
        return not (self.choices is not None and value not in self.choices)


class RealField(FloatField):
    """Historical alias for :class:`FloatField`."""


class DecimalField(Field):
    """Fixed-precision decimal column."""

    sql_type = "DECIMAL"
    python_type = Decimal

    def __init__(
        self,
        max_digits: int = 10,
        decimal_places: int = 2,
        unique: bool = False,
        null: bool = True,
        default: Decimal | str | int | None = None,
        *,
        index: bool = False,
        db_column: str | None = None,
        validators: Sequence[Callable[[Any], bool]] = (),
        choices: Iterable[Any] | None = None,
        help_text: str = "",
    ) -> None:
        if max_digits <= 0:
            raise ValueError("max_digits must be positive")
        if decimal_places < 0 or decimal_places > max_digits:
            raise ValueError("decimal_places must be between 0 and max_digits")
        super().__init__(
            unique=unique,
            null=null,
            default=default,
            index=index,
            db_column=db_column,
            validators=validators,
            choices=choices,
            help_text=help_text,
        )
        self.max_digits = max_digits
        self.decimal_places = decimal_places
        self.quantum = Decimal(1).scaleb(-decimal_places)

    def to_sql_type(self) -> str:
        return f"DECIMAL({self.max_digits}, {self.decimal_places})"

    def to_python(self, value: Any) -> Decimal | None:
        if value is None:
            return None
        try:
            decimal_value = Decimal(str(value)).quantize(self.quantum)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid decimal value: {value!r}") from exc
        digits = decimal_value.as_tuple().digits
        if len(digits) > self.max_digits:
            raise ValueError(f"Value {value!r} exceeds max_digits={self.max_digits}")
        return decimal_value

    def validate(self, value: Any) -> bool:
        if value is None:
            return self.null
        if not isinstance(value, Decimal):
            return False
        if self.choices is not None and value not in self.choices:
            return False
        return len(value.as_tuple().digits) <= self.max_digits


class CharField(Field):
    """Variable-length string column."""

    sql_type = "VARCHAR"
    python_type = str

    def __init__(
        self,
        max_length: int = 64,
        unique: bool = False,
        null: bool = True,
        default: str | None = None,
        *,
        primary_key: bool = False,
        index: bool = False,
        db_column: str | None = None,
        validators: Sequence[Callable[[Any], bool]] = (),
        choices: Iterable[Any] | None = None,
        help_text: str = "",
    ) -> None:
        if max_length <= 0:
            raise ValueError("max_length must be positive")
        super().__init__(
            primary_key=primary_key,
            unique=unique,
            null=null,
            default=default,
            index=index,
            db_column=db_column,
            validators=validators,
            choices=choices,
            help_text=help_text,
        )
        self.max_length = max_length

    def to_sql_type(self) -> str:
        return f"VARCHAR({self.max_length})"

    def to_python(self, value: Any) -> str | None:
        if value is None:
            return None
        return value if isinstance(value, str) else str(value)

    def validate(self, value: Any) -> bool:
        if value is None:
            return self.null or self.primary_key
        if not isinstance(value, str):
            return False
        if len(value) > self.max_length:
            return False
        return not (self.choices is not None and value not in self.choices)


class TextField(Field):
    """Unlimited (or explicitly limited) text column."""

    sql_type = "TEXT"
    python_type = str

    def __init__(
        self,
        unique: bool = False,
        null: bool = True,
        default: str | None = None,
        *,
        max_length: int | None = None,
        primary_key: bool = False,
        index: bool = False,
        db_column: str | None = None,
        validators: Sequence[Callable[[Any], bool]] = (),
        choices: Iterable[Any] | None = None,
        help_text: str = "",
    ) -> None:
        if max_length is not None and max_length <= 0:
            raise ValueError("max_length must be positive")
        super().__init__(
            primary_key=primary_key,
            unique=unique,
            null=null,
            default=default,
            index=index,
            db_column=db_column,
            validators=validators,
            choices=choices,
            help_text=help_text,
        )
        self.max_length = max_length

    def to_python(self, value: Any) -> str | None:
        if value is None:
            return None
        return value if isinstance(value, str) else str(value)

    def validate(self, value: Any) -> bool:
        if value is None:
            return self.null or self.primary_key
        if not isinstance(value, str):
            return False
        if self.max_length is not None and len(value) > self.max_length:
            return False
        return not (self.choices is not None and value not in self.choices)


class SlugField(CharField):
    """URL-friendly string generated from the supplied value."""

    def __init__(
        self,
        max_length: int = 64,
        primary_key: bool = False,
        unique: bool = False,
        null: bool = True,
        default: str | None = None,
        *,
        index: bool = False,
        db_column: str | None = None,
        populate_from: str | None = None,
        validators: Sequence[Callable[[Any], bool]] = (),
        help_text: str = "",
    ) -> None:
        super().__init__(
            max_length=max_length,
            unique=unique,
            null=null,
            default=default,
            primary_key=primary_key,
            index=index,
            db_column=db_column,
            validators=validators,
            help_text=help_text,
        )
        self.populate_from = populate_from

    def to_python(self, value: Any) -> str | None:
        if value is None:
            return None
        return slugify(str(value), max_length=self.max_length)


class BooleanField(Field):
    """Boolean column stored natively where possible."""

    sql_type = "BOOLEAN"
    python_type = bool

    def __init__(
        self,
        unique: bool = False,
        null: bool = True,
        default: bool | None = None,
        *,
        index: bool = False,
        db_column: str | None = None,
        validators: Sequence[Callable[[Any], bool]] = (),
        choices: Iterable[Any] | None = None,
        help_text: str = "",
    ) -> None:
        super().__init__(
            unique=unique,
            null=null,
            default=default,
            index=index,
            db_column=db_column,
            validators=validators,
            choices=choices,
            help_text=help_text,
        )

    def to_python(self, value: Any) -> bool | None:
        if value is None:
            return None
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"1", "true", "yes", "on", "y"}:
                return True
            if normalized in {"0", "false", "no", "off", "n"}:
                return False
            raise ValueError(f"Invalid boolean value: {value!r}")
        if isinstance(value, int):
            return bool(value)
        raise ValueError(f"Invalid boolean value: {value!r}")


class DateTimeField(Field):
    """Date and time column with optional auto-update behaviour."""

    sql_type = "DATETIME"
    python_type = datetime

    def __init__(
        self,
        unique: bool = False,
        null: bool = True,
        default: datetime | None = None,
        *,
        auto_now_add: bool = False,
        auto_now: bool = False,
        index: bool = False,
        db_column: str | None = None,
        validators: Sequence[Callable[[Any], bool]] = (),
        help_text: str = "",
    ) -> None:
        super().__init__(
            unique=unique,
            null=null,
            default=default,
            index=index,
            db_column=db_column,
            validators=validators,
            help_text=help_text,
        )
        self.auto_now_add = auto_now_add
        self.auto_now = auto_now

    def to_python(self, value: Any) -> datetime | None:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value
        if isinstance(value, date):
            return datetime.combine(value, time.min)
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, tz=UTC)
        if isinstance(value, str):
            normalized = value.strip().replace("Z", "+00:00")
            try:
                return datetime.fromisoformat(normalized)
            except ValueError:
                return datetime.fromtimestamp(float(normalized), tz=UTC)
        raise ValueError(f"Invalid datetime value: {value!r}")


class DateField(Field):
    """Calendar date column."""

    sql_type = "DATE"
    python_type = date

    def to_python(self, value: Any) -> date | None:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            return date.fromisoformat(value.strip())
        raise ValueError(f"Invalid date value: {value!r}")


class TimeField(Field):
    """Time-of-day column."""

    sql_type = "TIME"
    python_type = time

    def to_python(self, value: Any) -> time | None:
        if value is None:
            return None
        if isinstance(value, time):
            return value
        if isinstance(value, str):
            return time.fromisoformat(value.strip())
        raise ValueError(f"Invalid time value: {value!r}")


class JSONField(Field):
    """JSON column mapped to Python ``dict``/``list`` values."""

    sql_type = "JSON"
    python_type = object

    def __init__(
        self,
        unique: bool = False,
        null: bool = True,
        default: JSONValue = None,
        *,
        index: bool = False,
        db_column: str | None = None,
        validators: Sequence[Callable[[Any], bool]] = (),
        help_text: str = "",
    ) -> None:
        super().__init__(
            unique=unique,
            null=null,
            default=default,
            index=index,
            db_column=db_column,
            validators=validators,
            help_text=help_text,
        )

    def to_python(self, value: Any) -> JSONValue:
        if isinstance(value, (str, bytes, bytearray)):
            try:
                return cast(JSONValue, json.loads(value))
            except (TypeError, json.JSONDecodeError) as exc:
                raise ValueError(f"Invalid JSON value: {value!r}") from exc
        if isinstance(value, (dict, list, int, float, bool)) or value is None:
            return value
        raise ValueError(f"Invalid JSON value: {value!r}")

    def validate(self, value: Any) -> bool:
        if value is None:
            return self.null
        try:
            json.dumps(value)
        except (TypeError, ValueError):
            return False
        return True


class BinaryField(Field):
    """Binary blob column."""

    sql_type = "BLOB"
    python_type = bytes

    def __init__(
        self,
        max_length: int | None = None,
        unique: bool = False,
        null: bool = True,
        default: bytes | None = None,
        *,
        index: bool = False,
        db_column: str | None = None,
        validators: Sequence[Callable[[Any], bool]] = (),
        help_text: str = "",
    ) -> None:
        super().__init__(
            unique=unique,
            null=null,
            default=default,
            index=index,
            db_column=db_column,
            validators=validators,
            help_text=help_text,
        )
        self.max_length = max_length

    def to_python(self, value: Any) -> bytes | None:
        if value is None:
            return None
        if isinstance(value, bytes):
            return value
        if isinstance(value, (bytearray, memoryview)):
            return bytes(value)
        if isinstance(value, str):
            return value.encode("utf-8")
        raise ValueError(f"Invalid binary value: {value!r}")

    def validate(self, value: Any) -> bool:
        if value is None:
            return self.null
        if not isinstance(value, bytes):
            return False
        return not (self.max_length is not None and len(value) > self.max_length)


class BlobField(BinaryField):
    """Historical alias accepting ``max_size_in_bytes``."""

    def __init__(
        self,
        max_size_in_bytes: int | None = None,
        unique: bool = False,
        null: bool = True,
        default: bytes | None = None,
        *,
        index: bool = False,
        db_column: str | None = None,
        validators: Sequence[Callable[[Any], bool]] = (),
        help_text: str = "",
    ) -> None:
        super().__init__(
            max_length=max_size_in_bytes,
            unique=unique,
            null=null,
            default=default,
            index=index,
            db_column=db_column,
            validators=validators,
            help_text=help_text,
        )
        self.max_size_in_bytes = max_size_in_bytes


class UUIDField(Field):
    """UUID column stored natively or as a 32/36-character string."""

    sql_type = "UUID"
    python_type = uuid.UUID

    def __init__(
        self,
        unique: bool = False,
        null: bool = True,
        default: uuid.UUID | str | None = None,
        *,
        primary_key: bool = False,
        index: bool = False,
        db_column: str | None = None,
        validators: Sequence[Callable[[Any], bool]] = (),
        help_text: str = "",
    ) -> None:
        super().__init__(
            primary_key=primary_key,
            unique=unique,
            null=null,
            default=default,
            index=index,
            db_column=db_column,
            validators=validators,
            help_text=help_text,
        )

    def to_python(self, value: Any) -> uuid.UUID | None:
        if value is None:
            return None
        if isinstance(value, uuid.UUID):
            return value
        return uuid.UUID(str(value))

    def to_db_value(self, value: Any) -> uuid.UUID | None:
        return self.to_python(value)


class ForeignKey(Field):
    """Many-to-one relationship to another model."""

    sql_type = "INTEGER"

    def __init__(
        self,
        to: type[Model] | str,
        on_delete: str = "CASCADE",
        null: bool = True,
        unique: bool = False,
        related_name: str | None = None,
        db_column: str | None = None,
        default: Any = None,
        *,
        primary_key: bool = False,
        index: bool = True,
        validators: Sequence[Callable[[Any], bool]] = (),
        help_text: str = "",
    ) -> None:
        normalized_action = on_delete.upper()
        if normalized_action not in ON_DELETE_ACTIONS:
            raise ValueError(
                f"Unknown on_delete action {on_delete!r}; expected one of {sorted(ON_DELETE_ACTIONS)}"
            )
        super().__init__(
            primary_key=primary_key,
            unique=unique,
            null=null,
            default=default,
            index=index,
            db_column=db_column,
            validators=validators,
            help_text=help_text,
        )
        self.to = to
        self.on_delete = normalized_action
        self.related_name = related_name

    def contribute_to_class(self, model: type[Model], name: str) -> None:
        if self.db_column is None:
            self.db_column = f"{name}_id"
        super().contribute_to_class(model, name)

    def try_get_target_model(self) -> type[Model] | None:
        if isinstance(self.to, str):
            from sqlsymphony_orm.models.orm_models import ModelRegistry

            return ModelRegistry.get(self.to)
        return self.to

    def get_target_model(self) -> type[Model]:
        target = self.try_get_target_model()
        if target is None:
            raise RelationError(f'Cannot resolve related model "{self.to}" for field "{self.name}"')
        return target

    @property
    def target_field(self) -> Field:
        target = self.get_target_model()
        return target.get_pk_field()

    def target_column(self) -> str:
        field = self.target_field
        return cast(str, field.db_column or field.name)

    def to_sql_type(self) -> str:
        try:
            return cast(str, self.target_field.to_sql_type())
        except RelationError:
            return self.sql_type

    def to_python(self, value: Any) -> Any:
        if value is None:
            return None
        target = self.get_target_model()
        if isinstance(value, target):
            return value
        pk_field = target.get_pk_field()
        return pk_field.to_python(value)

    def validate(self, value: Any) -> bool:
        if value is None:
            return self.null
        target = self.try_get_target_model()
        if target is not None and isinstance(value, target):
            return True
        try:
            pk_field = self.target_field
        except RelationError:
            return False
        return cast(bool, pk_field.validate(pk_field.to_python(value)))

    def to_db_value(self, value: Any) -> Any:
        if value is None:
            return None
        target = self.get_target_model()
        if isinstance(value, target):
            return value.pk
        return self.target_field.to_db_value(value)

    def from_db_value(self, value: Any) -> Any:
        if value is None:
            return None
        try:
            return self.target_field.from_db_value(value)
        except RelationError:
            return value

    def value_from_instance(self, instance: Model) -> Any:
        raw = instance.__dict__.get(self.name)
        if raw is None:
            return None
        target = self.try_get_target_model()
        if target is not None and isinstance(raw, target):
            return raw.pk
        return self.target_field.to_db_value(raw)

    def __get__(self, instance: Any, owner: type[Any] | None = None) -> Any:
        if instance is None:
            return self
        raw = instance.__dict__.get(self.name)
        if raw is None:
            return None
        target = self.get_target_model()
        if isinstance(raw, target):
            return raw
        cache: dict[str, Model | None] = instance.__dict__.setdefault("_relation_cache", {})
        if self.name in cache:
            return cache[self.name]
        engine = instance._get_bound_engine()
        related = target.objects.using(engine).filter(**{target.get_pk_field().name: raw}).first()
        if related is not None:
            cache[self.name] = related
        return related

    def __set__(self, instance: Any, value: Any) -> None:
        if value is None:
            instance.__dict__.setdefault("_relation_cache", {})[self.name] = None
            instance.__dict__[self.name] = None
            return
        target = self.get_target_model()
        cache = instance.__dict__.setdefault("_relation_cache", {})
        if not isinstance(value, target):
            value = target.get_pk_field().to_python(value)
            cache.pop(self.name, None)
        else:
            cache[self.name] = value
        instance.__dict__[self.name] = value

    def install_reverse(self, target: type[Model]) -> None:
        """Install a related-manager descriptor on the target model."""
        from sqlsymphony_orm.models.orm_models import (
            RelatedManagerDescriptor,
            SingleRelatedObjectDescriptor,
        )

        if getattr(self, "secondary", False):  # pragma: no cover - defensive
            return

        descriptor_type = SingleRelatedObjectDescriptor if self.unique else RelatedManagerDescriptor
        related_name = self.related_name or f"{self.model._model_name}_set"  # type: ignore[union-attr]
        existing = getattr(target, related_name, None)
        if isinstance(existing, (RelatedManagerDescriptor, SingleRelatedObjectDescriptor)):
            return
        if self.related_name is not None and existing is not None:
            raise RelationError(
                f'Related name "{related_name}" is already used on {target.__name__}'
            )
        if existing is None:
            setattr(target, related_name, descriptor_type(self))


class OneToOneField(ForeignKey):
    """Unique many-to-one relationship."""

    def __init__(self, to: type[Model] | str, *args: Any, **kwargs: Any) -> None:
        kwargs["unique"] = True
        super().__init__(to, *args, **kwargs)


class ManyToManyField(Field):
    """Many-to-many relationship backed by an automatically created join table.

    The join table uses the pattern ``<left_table>_<right_table>`` with two
    foreign keys.  It is created by :meth:`~sqlsymphony_orm.database.schema.SchemaBuilder.create`
    when the model table is created, and exposed on the source model as
    :class:`~sqlsymphony_orm.models.orm_models.ManyToManyManager`.
    """

    def __init__(
        self,
        to: type[Model] | str,
        *,
        related_name: str | None = None,
        through: str | None = None,
        db_column: str | None = None,
        help_text: str = "",
    ) -> None:
        super().__init__(null=True, default=None, db_column=db_column, help_text=help_text)
        self.to = to
        self.related_name = related_name
        self.through = through
        self._join_table_name: str = ""

    def contribute_to_class(self, model: type[Model], name: str) -> None:
        if self.db_column is None:
            self.db_column = name
        super().contribute_to_class(model, name)
        from sqlsymphony_orm.models.orm_models import snake_case

        self._join_table_name = self.through or (
            f"{snake_case(model.__name__)}_{snake_case(self._target_name())}"
        )

    def _target_name(self) -> str:
        if isinstance(self.to, str):
            return self.to.lower()
        return self.to.__name__.lower()

    def try_get_target_model(self) -> type[Model] | None:
        if isinstance(self.to, str):
            from sqlsymphony_orm.models.orm_models import ModelRegistry

            return ModelRegistry.get(self.to)
        return self.to

    def get_target_model(self) -> type[Model]:
        target = self.try_get_target_model()
        if target is None:
            raise RelationError(f'Cannot resolve related model "{self.to}" for field "{self.name}"')
        return target

    @property
    def join_table_name(self) -> str:
        return self._join_table_name

    def to_sql_type(self) -> str:
        return "INTEGER"

    def __get__(self, instance: Any, owner: type[Any] | None = None) -> Any:
        if instance is None:
            return self
        from sqlsymphony_orm.models.orm_models import ManyToManyManager

        return ManyToManyManager(instance, self)

    def __set__(self, instance: Any, value: Any) -> None:
        raise TypeError(
            f"ManyToManyField {self.name!r} cannot be assigned directly; use the manager"
        )


__all__ = [
    "BaseDataType",
    "BigIntegerField",
    "BinaryField",
    "BlobField",
    "BooleanField",
    "CharField",
    "DateField",
    "DateTimeField",
    "DecimalField",
    "Field",
    "FloatField",
    "ForeignKey",
    "IntegerField",
    "JSONField",
    "ManyToManyField",
    "OneToOneField",
    "RealField",
    "SlugField",
    "SmallIntegerField",
    "TextField",
    "TimeField",
    "UUIDField",
]

# Historical names kept for imports from older releases.
BaseDataType = Field


class FieldMeta(type):
    """Deprecated placeholder for the old field metaclass."""
