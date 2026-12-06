"""Pydantic v2 and FastAPI integration helpers.

``model_to_pydantic`` builds a Pydantic model from an ORM model's fields;
``pydantic_to_model`` applies validated data back.  For FastAPI, use the
returned Pydantic class as your response model and pass the ORM instance
through a tiny adapter as documented in the examples.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlsymphony_orm.datatypes.fields import (
    BooleanField,
    DateField,
    DateTimeField,
    DecimalField,
    FloatField,
    ForeignKey,
    IntegerField,
    JSONField,
    UUIDField,
)

if TYPE_CHECKING:
    from pydantic import BaseModel

    from sqlsymphony_orm.models.orm_models import Model


def _pydantic_type(field: Any) -> Any:

    if isinstance(field, BooleanField):
        return bool
    if isinstance(field, FloatField):
        return float
    if isinstance(field, DecimalField):
        from decimal import Decimal

        return Decimal
    if isinstance(field, IntegerField):
        return int
    if isinstance(field, DateTimeField):
        from datetime import datetime

        return datetime
    if isinstance(field, DateField):
        from datetime import date

        return date
    if isinstance(field, UUIDField):
        from uuid import UUID

        return UUID
    if isinstance(field, JSONField):
        return list | dict | str | int | float | bool | None
    if isinstance(field, ForeignKey):
        target = field.get_target_model()
        pk_name = target.get_pk_field().name
        return _pydantic_type(target._original_fields[pk_name])
    return str


def model_to_pydantic(model: type[Model], *, name: str | None = None) -> type[BaseModel]:
    """Build a Pydantic v2 model class from an ORM model.

    ``model_config = {"from_attributes": True}`` is set so FastAPI can serialize
    ORM instances directly.
    """
    try:
        from pydantic import ConfigDict, create_model
        from pydantic import Field as PydanticField
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise ImportError("model_to_pydantic requires pydantic v2") from exc

    fields: dict[str, Any] = {}
    for field_name, field in model._original_fields.items():
        annotation: Any = _pydantic_type(field)
        if field.null:
            annotation = annotation | None
        default: Any = ...
        if field.has_default:
            default = field.get_default()
        elif field.null:
            default = None
        kwargs: dict[str, Any] = {}
        if field.unique:
            kwargs["description"] = "unique"
        if field.help_text:
            kwargs["description"] = field.help_text
        fields[field_name] = (annotation, PydanticField(default=default, **kwargs))
    return create_model(
        name or f"{model.__name__}Schema",
        __config__=ConfigDict(from_attributes=True),
        **fields,
    )


def dump_model(instance: Model) -> dict[str, Any]:
    """Return a dict serializable by Pydantic (all scalar values)."""
    return instance.to_dict()


def validate_model_data(model: type[Model], data: dict[str, Any]) -> dict[str, Any]:
    """Validate raw ``data`` against the Pydantic schema of ``model``."""
    schema = model_to_pydantic(model)
    return schema.model_validate(data).model_dump()


__all__ = ["dump_model", "model_to_pydantic", "validate_model_data"]
