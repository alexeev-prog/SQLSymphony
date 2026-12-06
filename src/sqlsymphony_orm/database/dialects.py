"""SQL dialects for SQLite, PostgreSQL and MySQL/MariaDB."""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import TYPE_CHECKING, Any, ClassVar, Final

from sqlsymphony_orm.datatypes.indexes import Index, TableOptions
from sqlsymphony_orm.exceptions import ConfigurationError

if TYPE_CHECKING:
    from sqlsymphony_orm.datatypes.fields import Field


def _string_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


class Dialect:
    """Base dialect implementing ANSI-ish SQL generation."""

    name: ClassVar[str] = "generic"
    placeholder: ClassVar[str] = "?"
    quote_char: ClassVar[str] = '"'
    supports_returning: ClassVar[bool] = False
    supports_index_if_not_exists: ClassVar[bool] = True
    supports_inline_indexes: ClassVar[bool] = False
    supports_lob_default: ClassVar[bool] = True
    boolean_literals: ClassVar[tuple[str, str]] = ("FALSE", "TRUE")

    types: ClassVar[dict[str, str]] = {
        "INTEGER": "INTEGER",
        "BIGINT": "BIGINT",
        "SMALLINT": "SMALLINT",
        "REAL": "REAL",
        "DECIMAL": "DECIMAL",
        "VARCHAR": "VARCHAR",
        "TEXT": "TEXT",
        "BOOLEAN": "BOOLEAN",
        "DATETIME": "TIMESTAMP",
        "DATE": "DATE",
        "TIME": "TIME",
        "JSON": "JSON",
        "UUID": "CHAR(36)",
        "BLOB": "BLOB",
    }

    # --- identifiers -----------------------------------------------------
    def quote(self, identifier: str) -> str:
        """Quote a single SQL identifier."""
        escaped = identifier.replace(self.quote_char, self.quote_char * 2)
        return f"{self.quote_char}{escaped}{self.quote_char}"

    def quote_qualified(self, identifier: str) -> str:
        """Quote ``schema.table`` while leaving ``*`` untouched."""
        if identifier == "*":
            return "*"
        return ".".join(part if part == "*" else self.quote(part) for part in identifier.split("."))

    # --- values ----------------------------------------------------------
    def literal(self, value: Any) -> str:
        """Render a value as a SQL literal (used for DDL defaults and ``str()``)."""
        if value is None:
            return "NULL"
        if isinstance(value, bool):
            return self.boolean_literals[1] if value else self.boolean_literals[0]
        if isinstance(value, (int, float, Decimal)):
            return str(value)
        if isinstance(value, datetime):
            return _string_literal(value.isoformat(sep=" "))
        if isinstance(value, (date, time)):
            return _string_literal(value.isoformat())
        if isinstance(value, (bytes, bytearray, memoryview)):
            return self.binary_literal(bytes(value))
        if isinstance(value, uuid.UUID):
            return _string_literal(str(value))
        if isinstance(value, (dict, list, tuple)):
            return _string_literal(json.dumps(value, ensure_ascii=False, default=str))
        return _string_literal(str(value))

    def binary_literal(self, value: bytes) -> str:
        return "X'" + value.hex() + "'"

    def adapt(self, value: Any) -> Any:
        """Adapt a Python value for the driver's parameter binding."""
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False, default=str)
        if isinstance(value, uuid.UUID):
            return str(value)
        return value

    def adapt_params(self, params: Any) -> Any:
        if isinstance(params, dict):
            return {key: self.adapt(value) for key, value in params.items()}
        if isinstance(params, (list, tuple)):
            return tuple(self.adapt(value) for value in params)
        return self.adapt(params)

    # --- types -----------------------------------------------------------
    def type_for(self, field: Field) -> str:
        """Return the SQL column type for a field."""
        from sqlsymphony_orm.datatypes.fields import ForeignKey

        if isinstance(field, ForeignKey):
            return self.type_for(field.target_field)

        if field.primary_key and field.auto_increment:
            return self.auto_increment_type(field)

        sql_type = field.sql_type.upper()
        base = self.types.get(sql_type, sql_type)
        if sql_type == "VARCHAR":
            length = getattr(field, "max_length", None) or 255
            return f"VARCHAR({length})"
        if sql_type == "DECIMAL":
            if self.name == "sqlite":
                return base
            max_digits = getattr(field, "max_digits", 10)
            decimal_places = getattr(field, "decimal_places", 2)
            return f"{base}({max_digits}, {decimal_places})"
        return base

    def auto_increment_type(self, field: Field) -> str:
        return self.types.get(field.sql_type.upper(), field.sql_type.upper())

    def auto_increment_clause(self, field: Field) -> str:
        return ""

    # --- columns / tables ------------------------------------------------
    def column_sql(self, field: Field) -> str:
        """Build a column definition for ``CREATE TABLE``."""
        parts = [self.quote(field.db_column or field.name), self.type_for(field)]
        if field.primary_key:
            clause = self.auto_increment_clause(field) if field.auto_increment else ""
            if clause:
                parts.append(clause)
            if "PRIMARY KEY" not in clause:
                parts.append("PRIMARY KEY")
        else:
            if not field.null:
                parts.append("NOT NULL")
            if field.unique:
                parts.append("UNIQUE")
            if field.has_default and (
                self.supports_lob_default or field.sql_type.upper() not in {"TEXT", "BLOB"}
            ):
                parts.append(f"DEFAULT {self.literal(field.get_default())}")
        return " ".join(parts)

    def create_index_sql(self, table_name: str, index: Index, columns: list[str]) -> str:
        unique = "UNIQUE " if index.unique else ""
        if_not_exists = "IF NOT EXISTS " if self.supports_index_if_not_exists else ""
        quoted_columns = ", ".join(self.quote(column) for column in columns)
        return (
            f"CREATE {unique}INDEX {if_not_exists}"
            f"{self.quote(index.resolve_name(table_name))} "
            f"ON {self.quote(table_name)} ({quoted_columns})"
        )

    def inline_index_clause(self, table_name: str, index: Index, columns: list[str]) -> str:
        raise NotImplementedError

    def table_options_sql(self, options: TableOptions) -> str:
        return ""

    # --- DML -------------------------------------------------------------
    def insert_sql(self, table_name: str, columns: list[str], *, ignore: bool = False) -> str:
        quoted_columns = ", ".join(self.quote(column) for column in columns)
        placeholders = ", ".join(self.placeholder for _ in columns)
        prefix = "INSERT"
        if ignore:
            prefix += " OR IGNORE"
        return f"{prefix} INTO {self.quote(table_name)} ({quoted_columns}) VALUES ({placeholders})"

    def returning_clause(self, column: str) -> str:
        return f" RETURNING {self.quote(column)}" if self.supports_returning else ""

    def limit_offset_sql(self, limit: int | None, offset: int | None) -> str:
        sql = ""
        if limit is not None:
            if limit < 0:
                raise ValueError("limit cannot be negative")
            sql += f" LIMIT {int(limit)}"
        if offset is not None:
            if offset < 0:
                raise ValueError("offset cannot be negative")
            if limit is None:
                sql += " LIMIT -1"
            sql += f" OFFSET {int(offset)}"
        return sql

    def begin_sql(self) -> str:
        return "BEGIN"

    def savepoint_sql(self, name: str) -> str:
        return f"SAVEPOINT {name}"

    def release_savepoint_sql(self, name: str) -> str:
        return f"RELEASE SAVEPOINT {name}"

    def rollback_to_savepoint_sql(self, name: str) -> str:
        return f"ROLLBACK TO SAVEPOINT {name}"


class SQLiteDialect(Dialect):
    """Dialect for the standard-library ``sqlite3`` driver."""

    name = "sqlite"
    placeholder = "?"
    quote_char = '"'
    supports_returning = True
    supports_index_if_not_exists = True
    boolean_literals = ("0", "1")
    types: ClassVar[dict[str, str]] = {
        "INTEGER": "INTEGER",
        "BIGINT": "BIGINT",
        "SMALLINT": "SMALLINT",
        "REAL": "REAL",
        "DECIMAL": "NUMERIC",
        "VARCHAR": "VARCHAR",
        "TEXT": "TEXT",
        "BOOLEAN": "INTEGER",
        "DATETIME": "TEXT",
        "DATE": "TEXT",
        "TIME": "TEXT",
        "JSON": "TEXT",
        "UUID": "CHAR(32)",
        "BLOB": "BLOB",
    }

    def binary_literal(self, value: bytes) -> str:
        return "X'" + value.hex() + "'"

    def adapt(self, value: Any) -> Any:
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, datetime):
            return value.isoformat(sep=" ")
        if isinstance(value, (date, time)):
            return value.isoformat()
        if isinstance(value, Decimal):
            return str(value)
        if isinstance(value, uuid.UUID):
            return value.hex
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False, default=str)
        return value

    def auto_increment_type(self, field: Field) -> str:
        return "INTEGER"

    def auto_increment_clause(self, field: Field) -> str:
        return "PRIMARY KEY AUTOINCREMENT"

    def table_options_sql(self, options: TableOptions) -> str:
        return "WITHOUT ROWID" if options.without_rowid else ""


class PostgresDialect(Dialect):
    """Dialect for PostgreSQL (``psycopg``/``psycopg2``)."""

    name = "postgresql"
    placeholder = "%s"
    quote_char = '"'
    supports_returning = True
    supports_index_if_not_exists = True
    boolean_literals = ("FALSE", "TRUE")
    types: ClassVar[dict[str, str]] = {
        "INTEGER": "INTEGER",
        "BIGINT": "BIGINT",
        "SMALLINT": "SMALLINT",
        "REAL": "REAL",
        "DECIMAL": "NUMERIC",
        "VARCHAR": "VARCHAR",
        "TEXT": "TEXT",
        "BOOLEAN": "BOOLEAN",
        "DATETIME": "TIMESTAMP",
        "DATE": "DATE",
        "TIME": "TIME",
        "JSON": "JSONB",
        "UUID": "UUID",
        "BLOB": "BYTEA",
    }

    def insert_sql(self, table_name: str, columns: list[str], *, ignore: bool = False) -> str:
        quoted_columns = ", ".join(self.quote(column) for column in columns)
        placeholders = ", ".join(self.placeholder for _ in columns)
        sql = f"INSERT INTO {self.quote(table_name)} ({quoted_columns}) VALUES ({placeholders})"
        return sql + (" ON CONFLICT DO NOTHING" if ignore else "")

    def auto_increment_type(self, field: Field) -> str:
        return {
            "SMALLINT": "SMALLSERIAL",
            "BIGINT": "BIGSERIAL",
        }.get(field.sql_type.upper(), "SERIAL")

    def table_options_sql(self, options: TableOptions) -> str:
        return ""

    def limit_offset_sql(self, limit: int | None, offset: int | None) -> str:
        if offset is not None and limit is None:
            if offset < 0:
                raise ValueError("offset cannot be negative")
            return f" OFFSET {int(offset)}"
        return super().limit_offset_sql(limit, offset)


class MySQLDialect(Dialect):
    """Dialect for MySQL/MariaDB (``pymysql``)."""

    name = "mysql"
    placeholder = "%s"
    quote_char = "`"
    supports_returning = False
    supports_index_if_not_exists = False
    supports_inline_indexes = True
    supports_lob_default = False
    boolean_literals = ("0", "1")
    types: ClassVar[dict[str, str]] = {
        "INTEGER": "INT",
        "BIGINT": "BIGINT",
        "SMALLINT": "SMALLINT",
        "REAL": "DOUBLE",
        "DECIMAL": "DECIMAL",
        "VARCHAR": "VARCHAR",
        "TEXT": "TEXT",
        "BOOLEAN": "TINYINT(1)",
        "DATETIME": "DATETIME",
        "DATE": "DATE",
        "TIME": "TIME",
        "JSON": "JSON",
        "UUID": "CHAR(36)",
        "BLOB": "BLOB",
    }

    def adapt(self, value: Any) -> Any:
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, uuid.UUID):
            return str(value)
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False, default=str)
        return value

    def insert_sql(self, table_name: str, columns: list[str], *, ignore: bool = False) -> str:
        quoted_columns = ", ".join(self.quote(column) for column in columns)
        placeholders = ", ".join(self.placeholder for _ in columns)
        prefix = "INSERT IGNORE" if ignore else "INSERT"
        return f"{prefix} INTO {self.quote(table_name)} ({quoted_columns}) VALUES ({placeholders})"

    def auto_increment_type(self, field: Field) -> str:
        return {
            "SMALLINT": "SMALLINT",
            "BIGINT": "BIGINT",
        }.get(field.sql_type.upper(), "INT")

    def auto_increment_clause(self, field: Field) -> str:
        return "AUTO_INCREMENT"

    def inline_index_clause(self, table_name: str, index: Index, columns: list[str]) -> str:
        unique = "UNIQUE " if index.unique else ""
        quoted_columns = ", ".join(self.quote(column) for column in columns)
        return f"{unique}KEY {self.quote(index.resolve_name(table_name))} ({quoted_columns})"

    def limit_offset_sql(self, limit: int | None, offset: int | None) -> str:
        if offset is not None and limit is None:
            limit = 18446744073709551615
        return super().limit_offset_sql(limit, offset)

    def table_options_sql(self, options: TableOptions) -> str:
        parts = [f"ENGINE={options.mysql_engine}", f"DEFAULT CHARSET={options.mysql_charset}"]
        parts.extend(f"{key}={value}" for key, value in options.extra.items())
        return " ".join(parts)


_DIALECTS: Final[dict[str, Dialect]] = {
    "sqlite": SQLiteDialect(),
    "postgres": PostgresDialect(),
    "postgresql": PostgresDialect(),
    "mysql": MySQLDialect(),
    "mariadb": MySQLDialect(),
}


def get_dialect(scheme: str) -> Dialect:
    """Return a dialect instance for a database URL scheme."""
    try:
        return _DIALECTS[scheme.lower()]
    except KeyError as exc:
        raise ConfigurationError(f"Unsupported database scheme: {scheme}") from exc


__all__ = [
    "Dialect",
    "MySQLDialect",
    "PostgresDialect",
    "SQLiteDialect",
    "get_dialect",
]
