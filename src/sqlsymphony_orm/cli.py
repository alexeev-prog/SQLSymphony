"""Command-line interface: ``sqlsymphony``.

Commands
--------
init
    Create ``migrations/`` and a sample ``models.py``/``settings.py`` scaffold.
makemigrations
    Diff the imported models against the database and write migration files.
migrate
    Apply pending migrations from ``migrations/``.
shell
    Drop into a Python REPL with the configured engine and models available.
inspect
    Print the current schema of configured tables.

The CLI reads configuration from ``settings.py`` (``DATABASE_URL`` and
``MODELS``) in the current directory when present, otherwise falls back to
``DATABASE_URL`` in the environment.
"""

from __future__ import annotations

import argparse
import code
import os
import sys
from pathlib import Path
from typing import Any

from sqlsymphony_orm import __version__
from sqlsymphony_orm.database.engine import configure
from sqlsymphony_orm.exceptions import ConfigurationError, MigrationError
from sqlsymphony_orm.migrations.autogenerate import AutogenMigrations, reflect_table


def _load_settings() -> tuple[str, list[str]]:
    """Load ``DATABASE_URL`` and ``MODELS`` from settings.py/env."""
    url = os.environ.get("DATABASE_URL", "")
    models: list[str] = []
    settings_path = Path("settings.py")
    if settings_path.exists():
        namespace: dict[str, Any] = {}
        try:
            # settings.py is a regular module; exec it in a fresh namespace.
            exec(settings_path.read_text(encoding="utf-8"), namespace)
        except Exception as exc:  # pragma: no cover - user config may fail
            raise ConfigurationError(f"Could not load settings.py: {exc}") from exc
        url = url or str(namespace.get("DATABASE_URL", ""))
        models = list(namespace.get("MODELS", []))
    if not url:
        raise ConfigurationError(
            "No database configured. Set DATABASE_URL in settings.py or the environment."
        )
    return url, models


def _import_models(models: list[str]) -> list[Any]:
    result: list[Any] = []
    for item in models:
        if "." in item:
            module_name, _, attr = item.rpartition(".")
        else:
            module_name, attr = "models", item
        __import__(module_name)
        module = sys.modules[module_name]
        value = getattr(module, attr, None)
        if value is None:
            raise ConfigurationError(f"Model {item!r} not found")
        if isinstance(value, (list, tuple)):
            result.extend(value)
        else:
            result.append(value)
    return result


def _model_classes(models: list[Any]) -> list[type[Any]]:
    from sqlsymphony_orm.models.orm_models import Model

    return [m for m in models if isinstance(m, type) and issubclass(m, Model)]


def cmd_init(args: argparse.Namespace) -> int:
    migrations_dir = Path(args.directory)
    migrations_dir.mkdir(parents=True, exist_ok=True)
    settings = migrations_dir.parent / "settings.py" if args.project else Path("settings.py")
    if not settings.exists():
        url = args.database or os.environ.get("DATABASE_URL", "sqlite:///app.db")
        settings.write_text(
            f'DATABASE_URL = "{url}"\nMODELS = []\n',
            encoding="utf-8",
        )
        print(f"[init] wrote {settings}")
    if args.project:
        models_path = migrations_dir.parent / "models.py"
        if not models_path.exists():
            models_path.write_text(
                "from sqlsymphony_orm import *\n\n\n"
                "class Example(Model):\n"
                "    name = CharField()\n",
                encoding="utf-8",
            )
            print(f"[init] wrote {models_path}")
    print(f"[init] migrations directory ready at {migrations_dir}")
    return 0


def cmd_makemigrations(args: argparse.Namespace) -> int:
    sys.path.insert(0, os.getcwd())
    url, model_refs = _load_settings()
    models = _import_models(model_refs)
    model_classes = _model_classes(models)
    if not model_classes:
        print("[makemigrations] no models imported; add MODELS to settings.py")
        return 0
    engine = configure(url)
    autogen = AutogenMigrations(engine, migrations_dir=args.directory)
    written: list[Path] = []
    for model in model_classes:
        path = autogen.write(model)
        if path is not None:
            written.append(path)
    if not written:
        print("[makemigrations] no changes detected")
        return 0
    for path in written:
        print(f"[makemigrations] {path}")
    print(f"[makemigrations] wrote {len(written)} migration(s)")
    return 0


def cmd_migrate(args: argparse.Namespace) -> int:
    sys.path.insert(0, os.getcwd())
    url, _ = _load_settings()
    engine = configure(url)
    autogen = AutogenMigrations(engine, migrations_dir=args.directory)
    migrations_dir = Path(args.directory)
    files = sorted(migrations_dir.glob("*.json")) if migrations_dir.exists() else []
    applied = {f"{Path(item.get('name', '')).name}.json" for item in autogen.status()}
    pending = [f for f in files if f.name not in applied and f.name != "applied.json"]
    if not pending:
        print("[migrate] nothing to apply")
        return 0
    for path in pending:
        print(f"[migrate] applying {path.name}")
        try:
            autogen.apply(path.name)
        except MigrationError as exc:
            print(f"[migrate] failed: {exc}", file=sys.stderr)
            return 1
    print(f"[migrate] applied {len(pending)} migration(s)")
    return 0


def cmd_shell(args: argparse.Namespace) -> int:
    try:
        url, model_refs = _load_settings()
    except ConfigurationError:
        url, model_refs = os.environ.get("DATABASE_URL", ""), []
    banner_context: dict[str, Any] = {}
    if url:
        engine = configure(url)
        banner_context.update({"engine": engine, "db": engine})
    try:
        for item in model_refs:
            __import__(item.rpartition(".")[0] if "." in item else "models")
            module = sys.modules[item.rpartition(".")[0] if "." in item else "models"]
            name = item.rpartition(".")[2] if "." in item else item
            banner_context[name] = getattr(module, name, None)
    except Exception:  # pragma: no cover - REPL resilience
        pass
    banner = (
        "SQLSymphony shell. Available: " + ", ".join(sorted(banner_context)) or "SQLSymphony shell"
    )
    code.interact(local=banner_context, banner=banner)
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    url, _ = _load_settings()
    engine = configure(url)
    tables = args.tables or None
    if tables is None:
        cursor = engine.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name"
        )
        tables = [row[0] for row in cursor.fetchall()]
    for table in tables:
        columns = reflect_table(engine, table)
        print(f"table {table}")
        if columns:
            for column in columns:
                extra = " PK" if column.primary_key else ""
                extra += " NOT NULL" if column.not_null else ""
                print(f"  {column.name}: {column.type}{extra}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sqlsymphony",
        description="SQLSymphony ORM command-line tools",
    )
    parser.add_argument("--version", action="version", version=f"sqlsymphony {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="create migrations dir and settings scaffold")
    p_init.add_argument("--database", default="", help="database URL")
    p_init.add_argument("--directory", default="migrations", help="migrations directory")
    p_init.add_argument("--project", action="store_true", help="also create models.py")
    p_init.set_defaults(func=cmd_init)

    p_make = sub.add_parser("makemigrations", help="generate migrations from model diffs")
    p_make.add_argument("--directory", default="migrations", help="migrations directory")
    p_make.set_defaults(func=cmd_makemigrations)

    p_migrate = sub.add_parser("migrate", help="apply pending migrations")
    p_migrate.add_argument("--directory", default="migrations", help="migrations directory")
    p_migrate.set_defaults(func=cmd_migrate)

    p_shell = sub.add_parser("shell", help="open an interactive REPL with the engine")
    p_shell.set_defaults(func=cmd_shell)

    p_inspect = sub.add_parser("inspect", help="inspect the database schema")
    p_inspect.add_argument("tables", nargs="*", help="tables to inspect (default: all)")
    p_inspect.set_defaults(func=cmd_inspect)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ConfigurationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:  # pragma: no cover
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
