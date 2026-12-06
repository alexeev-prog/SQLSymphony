"""Exception hierarchy used across SQLSymphony ORM."""

from __future__ import annotations

from typing import ClassVar


class SQLSymphonyException(Exception):
    """Base class for every error raised by the library.

    The class keeps the historical ``get_explanation()`` API while behaving like a
    normal exception: ``args`` is populated and ``str()`` has no logging side effects.
    """

    prefix: ClassVar[str] = "SQLSymphony ORM error"

    def __init__(self, message: str | None = None, *args: object) -> None:
        self.message = message
        if message is None:
            super().__init__(*args)
        else:
            super().__init__(message, *args)

    def get_explanation(self) -> str:
        """Return a human-readable explanation including the optional message."""
        suffix = f": {self.message}" if self.message else ""
        return f"{self.prefix}{suffix}"

    def __str__(self) -> str:
        return self.get_explanation()


# Historical alias kept for backward compatibility.
SQLSymphonyError = SQLSymphonyException


class ConfigurationError(SQLSymphonyException):
    """Invalid engine, model or project configuration."""

    prefix = "Configuration error"


class FieldNamingError(SQLSymphonyException):
    """A model field uses a name reserved by the ORM."""

    prefix = "Field naming error"


class NullableFieldError(SQLSymphonyException):
    """A ``NOT NULL`` field received ``None`` without a default value."""

    prefix = "Nullable field error"


class FieldValidationError(SQLSymphonyException):
    """A field value did not pass type, range or custom validation."""

    prefix = "Field validation error"


class PrimaryKeyError(SQLSymphonyException):
    """A model declares zero or multiple primary keys."""

    prefix = "Primary key error"


class UniqueConstraintError(SQLSymphonyException):
    """A database unique constraint was violated."""

    prefix = "Unique constraint error"


class ModelHookError(SQLSymphonyException):
    """A model hook failed or an unknown hook name was requested."""

    prefix = "Model hook error"


class MigrationError(SQLSymphonyException):
    """A schema migration could not be applied or reverted."""

    prefix = "Migration error"


class QueryError(SQLSymphonyException):
    """A query could not be compiled."""

    prefix = "Query error"


class DatabaseError(SQLSymphonyException):
    """A database driver raised an error while executing a statement."""

    prefix = "Database error"


class IntegrityError(DatabaseError):
    """A database integrity constraint was violated."""

    prefix = "Integrity error"


class DriverNotInstalledError(SQLSymphonyException):
    """An optional database driver is not installed."""

    prefix = "Database driver is not installed"


class RelationError(SQLSymphonyException):
    """A relationship is misconfigured or its target cannot be resolved."""

    prefix = "Relation error"


class ModelDoesNotExist(SQLSymphonyException):
    """No row matched a ``QuerySet.get()`` call."""

    prefix = "Model does not exist"


class MultipleObjectsReturned(SQLSymphonyException):
    """More than one row matched a ``QuerySet.get()`` call."""

    prefix = "Multiple objects returned"


class EncryptionError(SQLSymphonyException):
    """Encryption failed (missing key, unsupported algorithm, driver error)."""

    prefix = "Encryption error"


class DecryptionError(SQLSymphonyException):
    """Ciphertext could not be decrypted (wrong key or corrupted data)."""

    prefix = "Decryption error"


class SyncError(SQLSymphonyException):
    """An offline-sync operation failed or a conflict could not be resolved."""

    prefix = "Sync error"


__all__ = [
    "ConfigurationError",
    "DatabaseError",
    "DecryptionError",
    "DriverNotInstalledError",
    "EncryptionError",
    "FieldNamingError",
    "FieldValidationError",
    "IntegrityError",
    "MigrationError",
    "ModelDoesNotExist",
    "ModelHookError",
    "MultipleObjectsReturned",
    "NullableFieldError",
    "PrimaryKeyError",
    "QueryError",
    "RelationError",
    "SQLSymphonyError",
    "SQLSymphonyException",
    "SyncError",
    "UniqueConstraintError",
]
