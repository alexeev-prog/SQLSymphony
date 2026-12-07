"""SQLSymphony ORM public API."""

from __future__ import annotations

import logging
from typing import Any

from loguru import logger
from rich.console import Console
from rich.table import Table

from sqlsymphony_orm.ai import (
    AgentHarness,
    Answer,
    CachedEmbeddingClient,
    EmbeddingClient,
    HashingEmbeddingClient,
    LocalEmbeddingClient,
    OpenAIEmbeddingClient,
    Retrieved,
    chunk_text,
)
from sqlsymphony_orm.async_orm import AsyncEngine
from sqlsymphony_orm.backup import (
    backup_sqlite,
    enable_wal,
    integrity_check,
    restore_sqlite,
)
from sqlsymphony_orm.database.engine import (
    DatabaseURL,
    Engine,
    configure,
    dispose_engines,
    get_default_engine,
    get_engine,
    normalize_url,
    parse_database_url,
)
from sqlsymphony_orm.database.schema import SchemaBuilder
from sqlsymphony_orm.datatypes.fields import (
    BaseDataType,
    BigIntegerField,
    BinaryField,
    BlobField,
    BooleanField,
    CharField,
    DateField,
    DateTimeField,
    DecimalField,
    Field,
    FloatField,
    ForeignKey,
    IntegerField,
    JSONField,
    ManyToManyField,
    OneToOneField,
    RealField,
    SlugField,
    SmallIntegerField,
    TextField,
    TimeField,
    UUIDField,
)
from sqlsymphony_orm.datatypes.indexes import (
    CheckConstraint,
    Index,
    TableOptions,
    UniqueConstraint,
)
from sqlsymphony_orm.exceptions import (
    ConfigurationError,
    DatabaseError,
    DriverNotInstalledError,
    FieldNamingError,
    FieldValidationError,
    IntegrityError,
    MigrationError,
    ModelDoesNotExist,
    ModelHookError,
    MultipleObjectsReturned,
    NullableFieldError,
    PrimaryKeyError,
    QueryError,
    RelationError,
    SQLSymphonyError,
    SQLSymphonyException,
    UniqueConstraintError,
)
from sqlsymphony_orm.exporters import to_arrow_table, to_pandas, to_polars
from sqlsymphony_orm.integration import model_to_pydantic
from sqlsymphony_orm.migrations.autogenerate import AutogenMigrations, diff_model, reflect_table
from sqlsymphony_orm.models.orm_models import (
    Manager,
    Model,
    ModelOptions,
    ModelRegistry,
    QuerySet,
    RelatedManager,
    snake_case,
)
from sqlsymphony_orm.models.session_models import (
    MetaSessionModel,
    Session,
    SessionModel,
    SQLiteSession,
)
from sqlsymphony_orm.performance.n1 import N1Detector, N1Warning
from sqlsymphony_orm.pool import ConnectionPool
from sqlsymphony_orm.queries import Q, QueryBuilder
from sqlsymphony_orm.search import FTS5Index
from sqlsymphony_orm.security.crypto import Cipher, CipherSpec, KeyManager
from sqlsymphony_orm.security.fields import EncryptedBinaryField, EncryptedField, EncryptedTextField
from sqlsymphony_orm.security.passwords import hash_password, verify_password
from sqlsymphony_orm.sync import SyncEngine, SyncError
from sqlsymphony_orm.tracing import SQLSymphonyTracer
from sqlsymphony_orm.utils.slugger import slugify
from sqlsymphony_orm.utils.uuid7 import is_uuid7, uuid7
from sqlsymphony_orm.vectors import VectorIndex, cosine_similarity, euclidean_distance

logger.disable("sqlsymphony_orm")

__version__ = "1.0.0"
__author__ = "alexeev-prog"
__license__ = "GNU GPL v3"
__language__ = "Python 3.12+"
__pypi_pkg__ = "sqlsymphony_orm"


def introduction() -> None:
    """Print a short banner with package metadata."""
    table = Table(title="SQLSymphony ORM", expand=True)
    table.add_column("Key", style="blue")
    table.add_column("Value", style="green")
    table.add_column("Description", style="magenta")
    table.add_row("Version", __version__, "Stable")
    table.add_row("Author", __author__, "Maintainer & developer")
    table.add_row("License", __license__, "License of the library")
    table.add_row("Language", __language__, "Minimum runtime")
    table.add_row("PyPI package", __pypi_pkg__, "Package name")
    Console().print(table)


class InterceptHandler(logging.Handler):
    """Forward standard-library log records to loguru."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level: str | int = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        frame: Any = logging.currentframe()
        depth = 2
        while frame is not None and frame.f_code.co_filename == logging.__file__:
            frame = frame.f_back
            depth += 1
        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


def setup_logger(
    level: str | int = "DEBUG",
    ignored: list[str] | None = None,
    logfile: str | None = "sqlsymphony_orm.log",
) -> None:
    """Configure loguru and optional file logging."""
    logger.enable("sqlsymphony_orm")
    logging.basicConfig(handlers=[InterceptHandler()], level=logging.getLevelName(level))
    for ignored_name in ignored or ():
        logger.disable(ignored_name)
    if logfile:
        logger.add(logfile)
    logger.info("Logging is successfully configured")


__all__ = [
    "AgentHarness",
    "Answer",
    "AsyncEngine",
    "AutogenMigrations",
    "BaseDataType",
    "BigIntegerField",
    "BinaryField",
    "BlobField",
    "BooleanField",
    "CachedEmbeddingClient",
    "CharField",
    "CheckConstraint",
    "Cipher",
    "CipherSpec",
    "ConfigurationError",
    "ConnectionPool",
    "DatabaseError",
    "DatabaseURL",
    "DateField",
    "DateTimeField",
    "DecimalField",
    "DriverNotInstalledError",
    "EmbeddingClient",
    "EncryptedBinaryField",
    "EncryptedField",
    "EncryptedTextField",
    "Engine",
    "FTS5Index",
    "Field",
    "FieldNamingError",
    "FieldValidationError",
    "FloatField",
    "ForeignKey",
    "HashingEmbeddingClient",
    "Index",
    "IntegerField",
    "IntegrityError",
    "JSONField",
    "KeyManager",
    "LocalEmbeddingClient",
    "Manager",
    "ManyToManyField",
    "MetaSessionModel",
    "MigrationError",
    "Model",
    "ModelDoesNotExist",
    "ModelHookError",
    "ModelOptions",
    "ModelRegistry",
    "MultipleObjectsReturned",
    "N1Detector",
    "N1Warning",
    "NullableFieldError",
    "OneToOneField",
    "OpenAIEmbeddingClient",
    "PrimaryKeyError",
    "Q",
    "QueryBuilder",
    "QueryError",
    "QuerySet",
    "RealField",
    "RelatedManager",
    "RelationError",
    "Retrieved",
    "SQLSymphonyError",
    "SQLSymphonyException",
    "SQLSymphonyTracer",
    "SQLiteSession",
    "SchemaBuilder",
    "Session",
    "SessionModel",
    "SlugField",
    "SmallIntegerField",
    "SyncEngine",
    "SyncError",
    "TableOptions",
    "TextField",
    "TimeField",
    "UUIDField",
    "UniqueConstraint",
    "UniqueConstraintError",
    "VectorIndex",
    "backup_sqlite",
    "chunk_text",
    "configure",
    "cosine_similarity",
    "diff_model",
    "dispose_engines",
    "enable_wal",
    "euclidean_distance",
    "get_default_engine",
    "get_engine",
    "hash_password",
    "integrity_check",
    "introduction",
    "is_uuid7",
    "model_to_pydantic",
    "normalize_url",
    "parse_database_url",
    "reflect_table",
    "restore_sqlite",
    "setup_logger",
    "slugify",
    "snake_case",
    "to_arrow_table",
    "to_pandas",
    "to_polars",
    "uuid7",
    "verify_password",
]
