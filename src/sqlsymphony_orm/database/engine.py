"""Database URL parsing and the engine facade."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, unquote, urlsplit

from loguru import logger

from sqlsymphony_orm.database.connection import (
    Connection,
    Connector,
    MySQLConnector,
    PostgresConnector,
    SQLiteConnector,
)
from sqlsymphony_orm.database.dialects import Dialect, get_dialect
from sqlsymphony_orm.exceptions import ConfigurationError

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlsymphony_orm.models.orm_models import Model


@dataclass(frozen=True, slots=True)
class DatabaseURL:
    """Parsed database URL."""

    raw: str
    scheme: str
    driver: str | None
    username: str | None
    password: str | None
    host: str | None
    port: int | None
    database: str
    query: dict[str, str]


def normalize_url(url: str) -> str:
    """Accept both database URLs and legacy SQLite file paths."""
    if "://" in url:
        return url
    return f"sqlite:///{url}"


def parse_database_url(url: str) -> DatabaseURL:
    """Parse ``sqlite:///file.db``, ``postgresql://...`` and ``mysql://...`` URLs."""
    normalized = normalize_url(url)
    parts = urlsplit(normalized)
    scheme_part = parts.scheme.lower()
    if not scheme_part:
        raise ConfigurationError(f"Invalid database URL: {url!r}")

    if "+" in scheme_part:
        scheme, driver = scheme_part.split("+", 1)
    else:
        scheme, driver = scheme_part, None

    aliases = {"postgres": "postgresql", "mariadb": "mysql"}
    scheme = aliases.get(scheme, scheme)
    if scheme not in {"sqlite", "postgresql", "mysql"}:
        raise ConfigurationError(f"Unsupported database scheme: {scheme_part}")

    query = {key: values[-1] for key, values in parse_qs(parts.query).items()}

    if scheme == "sqlite":
        path = parts.path
        if path in {"", "/"}:
            database = ":memory:"
        elif path.startswith("//"):
            database = unquote(path[1:])
        else:
            database = unquote(path[1:]) if path.startswith("/") else unquote(path)
        return DatabaseURL(
            raw=normalized,
            scheme=scheme,
            driver=driver,
            username=None,
            password=None,
            host=None,
            port=None,
            database=database,
            query=query,
        )

    username = unquote(parts.username) if parts.username else None
    password = unquote(parts.password) if parts.password else None
    host = parts.hostname
    try:
        port = parts.port
    except ValueError as exc:
        raise ConfigurationError(f"Invalid port in database URL: {url!r}") from exc
    database = unquote(parts.path.lstrip("/"))
    if not database:
        raise ConfigurationError("Database name is required in the URL")
    return DatabaseURL(
        raw=normalized,
        scheme=scheme,
        driver=driver,
        username=username,
        password=password,
        host=host,
        port=port,
        database=database,
        query=query,
    )


def build_connector(
    parsed: DatabaseURL,
    *,
    autocommit: bool,
    echo: bool,
    options: dict[str, Any] | None = None,
) -> Connector:
    """Create a connector for a parsed URL."""
    options = options or {}
    if parsed.scheme == "sqlite":
        sqlite_options = dict(options)
        for key in ("timeout", "check_same_thread", "uri"):
            if key in parsed.query:
                value: Any = parsed.query[key]
                if key == "timeout":
                    value = float(value)
                elif key in {"check_same_thread", "uri"}:
                    value = value.lower() in {"1", "true", "yes"}
                sqlite_options[key] = value
        return SQLiteConnector(
            parsed.database,
            autocommit=autocommit,
            echo=echo,
            **sqlite_options,
        )
    if parsed.scheme == "postgresql":
        return PostgresConnector(
            _postgres_dsn(parsed),
            autocommit=autocommit,
            echo=echo,
            options=options,
        )
    if parsed.scheme == "mysql":
        mysql_options = dict(options)
        charset = parsed.query.get("charset", "utf8mb4")
        return MySQLConnector(
            host=parsed.host or "localhost",
            user=parsed.username,
            password=parsed.password,
            database=parsed.database,
            port=parsed.port or 3306,
            charset=charset,
            autocommit=autocommit,
            echo=echo,
            options=mysql_options,
        )
    raise ConfigurationError(f"Unsupported database scheme: {parsed.scheme}")


def _postgres_dsn(parsed: DatabaseURL) -> str:
    """Rebuild a driver-free libpq DSN from parsed components."""
    from urllib.parse import quote

    auth = ""
    if parsed.username:
        auth = quote(parsed.username, safe="")
        if parsed.password:
            auth += f":{quote(parsed.password, safe='')}"
        auth += "@"
    host = parsed.host or "localhost"
    port = f":{parsed.port}" if parsed.port else ""
    query = ""
    if parsed.query:
        from urllib.parse import urlencode

        query = "?" + urlencode(parsed.query)
    return f"postgresql://{auth}{host}{port}/{quote(parsed.database, safe='')}{query}"


class Engine:
    """Owns a dialect, a connector and a lazily opened connection."""

    def __init__(
        self,
        url: str,
        *,
        autocommit: bool = True,
        echo: bool = False,
        connector: Connector | None = None,
        **options: Any,
    ) -> None:
        self.url = normalize_url(url)
        self.parsed = parse_database_url(self.url)
        self.autocommit = autocommit
        self.echo = echo
        self.dialect: Dialect = get_dialect(self.parsed.scheme)
        self.connector = connector or build_connector(
            self.parsed,
            autocommit=autocommit,
            echo=echo,
            options=options,
        )
        self._connection: Connection | None = None

    @property
    def name(self) -> str:
        return f"{self.parsed.scheme}:{self.parsed.database}"

    @property
    def connection(self) -> Connection:
        return self.connect()

    def connect(self) -> Connection:
        """Return the open connection, opening it on first use."""
        if self._connection is None or self._connection.closed:
            logger.debug(f"[Engine:{self.name}] Connecting")
            self._connection = self.connector.connect()
        return self._connection

    def execute(self, sql: str, params: Any = ()) -> Any:
        return self.connect().execute(sql, params)

    def executemany(self, sql: str, params: Any) -> Any:
        return self.connect().executemany(sql, params)

    def fetchall(self, sql: str, params: Any = ()) -> list[Any]:
        cursor = self.execute(sql, params)
        return self.connect().fetchall(cursor)

    def fetchone(self, sql: str, params: Any = ()) -> Any:
        cursor = self.execute(sql, params)
        return self.connect().fetchone(cursor)

    def commit(self) -> None:
        if self._connection is not None and not self._connection.closed:
            self._connection.commit()

    def rollback(self) -> None:
        if self._connection is not None and not self._connection.closed:
            self._connection.rollback()

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def dispose(self) -> None:
        """Close the connection and remove the engine from the global registry."""
        global _DEFAULT_ENGINE
        self.close()
        for key, engine in list(_ENGINES.items()):
            if engine is self:
                del _ENGINES[key]
        if _DEFAULT_ENGINE is self:
            _DEFAULT_ENGINE = None

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        with self.connect().transaction() as connection:
            yield connection

    @contextmanager
    def connection_context(self) -> Iterator[Connection]:
        connection = self.connect()
        try:
            yield connection
        finally:
            self.close()

    def __enter__(self) -> Connection:
        return self.connect()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if exc_type is not None:
            self.rollback()
        elif not self.autocommit:
            self.commit()
        self.close()

    def table_exists(self, table_name: str) -> bool:
        if self.parsed.scheme == "sqlite":
            row = self.fetchone(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table_name,),
            )
        elif self.parsed.scheme == "postgresql":
            row = self.fetchone(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = current_schema() AND table_name = %s",
                (table_name,),
            )
        else:
            row = self.fetchone(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = DATABASE() AND table_name = %s",
                (table_name,),
            )
        return row is not None

    def create_all(self, *models: type[Model]) -> None:
        for model in _order_models(models):
            model.create_table(engine=self)

    def drop_all(self, *models: type[Model]) -> None:
        for model in reversed(_order_models(models)):
            model.drop_table(engine=self)


def _order_models(models: tuple[type[Model], ...]) -> list[type[Model]]:
    """Order models so foreign-key targets are created before dependants."""
    from sqlsymphony_orm.datatypes.fields import ForeignKey

    remaining = list(dict.fromkeys(models))
    ordered: list[type[Model]] = []
    while remaining:
        progress = False
        for model in list(remaining):
            dependencies = {
                target
                for field in model._original_fields.values()
                if isinstance(field, ForeignKey)
                if (target := field.try_get_target_model()) is not None
                and target is not model
                and target in remaining
            }
            if not dependencies:
                ordered.append(model)
                remaining.remove(model)
                progress = True
        if not progress:
            ordered.extend(remaining)
            break
    return ordered


_ENGINES: dict[str, Engine] = {}
_DEFAULT_ENGINE: Engine | None = None


def get_engine(url: str, **options: Any) -> Engine:
    """Return a cached engine for ``url``."""
    normalized = normalize_url(url)
    engine = _ENGINES.get(normalized)
    if engine is None:
        engine = Engine(normalized, **options)
        _ENGINES[normalized] = engine
    return engine


def configure(url: str, **options: Any) -> Engine:
    """Create/register an engine and make it the default for models without ``__database__``."""
    global _DEFAULT_ENGINE
    _DEFAULT_ENGINE = get_engine(url, **options)
    return _DEFAULT_ENGINE


def get_default_engine() -> Engine:
    """Return the engine configured with :func:`configure`."""
    if _DEFAULT_ENGINE is None:
        raise ConfigurationError(
            "No default database is configured. Call sqlsymphony.configure('sqlite:///app.db') "
            "or set __database__ on the model."
        )
    return _DEFAULT_ENGINE


def dispose_engines() -> None:
    """Close every cached engine (useful in tests)."""
    global _DEFAULT_ENGINE
    for engine in list(_ENGINES.values()):
        engine.close()
    _ENGINES.clear()
    _DEFAULT_ENGINE = None


__all__ = [
    "DatabaseURL",
    "Engine",
    "build_connector",
    "configure",
    "dispose_engines",
    "get_default_engine",
    "get_engine",
    "normalize_url",
    "parse_database_url",
]
