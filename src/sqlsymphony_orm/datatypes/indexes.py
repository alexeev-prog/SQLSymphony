"""Indexes and table constraints declared in model metadata."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import cast


def _normalize_fields(fields: str | Iterable[str]) -> tuple[str, ...]:
    normalized: tuple[str, ...] = (fields,) if isinstance(fields, str) else tuple(fields)
    if not normalized:
        raise ValueError("At least one field is required")
    if any(not isinstance(name, str) or not name for name in normalized):
        raise ValueError("Field names must be non-empty strings")
    return normalized


@dataclass(frozen=True, slots=True)
class Index:
    """A (composite) index on one or more model fields."""

    fields: str | Iterable[str]
    name: str | None = None
    unique: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "fields", _normalize_fields(self.fields))

    @property
    def field_names(self) -> tuple[str, ...]:
        return cast(tuple[str, ...], self.fields)

    def resolve_name(self, table_name: str) -> str:
        """Return an explicit name or a deterministic generated one."""
        if self.name:
            return self.name
        prefix = "uniq" if self.unique else "idx"
        suffix = "_".join(self.field_names)
        return f"{prefix}_{table_name}_{suffix}"


@dataclass(frozen=True, slots=True)
class UniqueConstraint:
    """A named composite ``UNIQUE`` constraint."""

    fields: str | Iterable[str]
    name: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "fields", _normalize_fields(self.fields))

    @property
    def field_names(self) -> tuple[str, ...]:
        return cast(tuple[str, ...], self.fields)

    def resolve_name(self, table_name: str) -> str:
        """Return an explicit name or a deterministic generated one."""
        if self.name:
            return self.name
        return f"uniq_{table_name}_{'_'.join(self.field_names)}"


@dataclass(frozen=True, slots=True)
class CheckConstraint:
    """A raw SQL ``CHECK`` constraint attached to a table."""

    expression: str
    name: str | None = None

    def __post_init__(self) -> None:
        if not self.expression.strip():
            raise ValueError("Check constraint expression cannot be empty")


@dataclass(frozen=True, slots=True)
class TableOptions:
    """Backend-specific table options (engine, charset, ``WITHOUT ROWID``...)."""

    without_rowid: bool = False
    mysql_engine: str = "InnoDB"
    mysql_charset: str = "utf8mb4"
    extra: dict[str, str] = field(default_factory=dict)


__all__ = ["CheckConstraint", "Index", "TableOptions", "UniqueConstraint"]
