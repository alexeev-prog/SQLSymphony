"""CLI tests: init, makemigrations, migrate, shell, inspect, main."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from sqlsymphony_orm.exceptions import ConfigurationError


def _write_project(tmp_path: Path) -> None:
    (tmp_path / "settings.py").write_text(
        'DATABASE_URL = "sqlite:///app.db"\nMODELS = ["project_models.Item"]\n',
        encoding="utf-8",
    )
    (tmp_path / "project_models.py").write_text(
        "from sqlsymphony_orm import *\n\n\n"
        "class Item(Model):\n"
        "    name = CharField()\n"
        "    qty = IntegerField(default=0)\n",
        encoding="utf-8",
    )


def test_cli_init(tmp_path, monkeypatch) -> None:
    from sqlsymphony_orm import cli

    monkeypatch.chdir(tmp_path)
    args = cli.build_parser().parse_args(["init", "--project", "--database", "sqlite:///x.db"])
    assert cli.cmd_init(args) == 0
    assert (tmp_path / "migrations").is_dir()
    assert (tmp_path / "settings.py").exists()
    assert (tmp_path / "models.py").exists()

    # second run is a no-op
    assert cli.cmd_init(args) == 0
    assert cli.cmd_init(cli.build_parser().parse_args(["init"])) == 0


def test_cli_load_settings(tmp_path, monkeypatch) -> None:
    from sqlsymphony_orm import cli

    monkeypatch.chdir(tmp_path)
    (tmp_path / "settings.py").write_text(
        'DATABASE_URL = "sqlite:///env.db"\nMODELS = ["m"]\n', encoding="utf-8"
    )
    url, models = cli._load_settings()
    assert url == "sqlite:///env.db"
    assert models == ["m"]

    monkeypatch.chdir(tmp_path / "..")
    os.environ["DATABASE_URL"] = "sqlite:///from-env.db"
    url, models = cli._load_settings()
    assert url == "sqlite:///from-env.db"
    assert models == []

    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(ConfigurationError):
        cli._load_settings()


def test_cli_makemigrations_and_migrate(tmp_path, monkeypatch) -> None:
    from sqlsymphony_orm import cli

    monkeypatch.chdir(tmp_path)
    _write_project(tmp_path)

    def parse(*argv: str):
        return cli.build_parser().parse_args(["makemigrations", *argv])

    assert cli.cmd_makemigrations(parse()) == 0
    files = sorted((tmp_path / "migrations").glob("*.json"))
    assert any("item" in f.name for f in files)

    # re-run detects no changes
    assert cli.cmd_makemigrations(parse()) == 0

    # apply the migrations
    assert cli.cmd_migrate(cli.build_parser().parse_args(["migrate"])) == 0
    # second apply is idempotent
    assert cli.cmd_migrate(cli.build_parser().parse_args(["migrate"])) == 0

    # inspect the applied schema
    assert cli.cmd_inspect(cli.build_parser().parse_args(["inspect"])) == 0
    assert cli.cmd_inspect(cli.build_parser().parse_args(["inspect", "item"])) == 0
    assert cli.cmd_inspect(cli.build_parser().parse_args(["inspect", "missing_table"])) == 0


def test_cli_makemigrations_no_models(tmp_path, monkeypatch) -> None:
    from sqlsymphony_orm import cli

    monkeypatch.chdir(tmp_path)
    (tmp_path / "settings.py").write_text(
        'DATABASE_URL = "sqlite:///app.db"\nMODELS = []\n', encoding="utf-8"
    )
    assert cli.cmd_makemigrations(cli.build_parser().parse_args(["makemigrations"])) == 0


def test_cli_makemigrations_no_changes(tmp_path, monkeypatch) -> None:
    from sqlsymphony_orm import cli

    monkeypatch.chdir(tmp_path)
    db_url = f"sqlite:///{tmp_path}/nochanges.db"
    mod = f"nochange_models_{abs(hash(str(tmp_path))) % 100000}"
    (tmp_path / "settings.py").write_text(
        f'DATABASE_URL = "{db_url}"\nMODELS = ["{mod}.Item"]\n', encoding="utf-8"
    )
    (tmp_path / f"{mod}.py").write_text(
        "from sqlsymphony_orm import *\n\nclass Item(Model):\n    name = CharField()\n",
        encoding="utf-8",
    )
    assert cli.cmd_makemigrations(cli.build_parser().parse_args(["makemigrations"])) == 0
    # apply, then re-run: no changes detected (nothing to write)
    assert cli.cmd_migrate(cli.build_parser().parse_args(["migrate"])) == 0
    assert cli.cmd_makemigrations(cli.build_parser().parse_args(["makemigrations"])) == 0


def test_cli_import_models_variants(tmp_path, monkeypatch) -> None:
    from sqlsymphony_orm import cli

    monkeypatch.chdir(tmp_path)
    sys.path.insert(0, str(tmp_path))
    try:
        (tmp_path / "project_models.py").write_text(
            "from sqlsymphony_orm import *\n\nclass Item(Model):\n    name = CharField()\n",
            encoding="utf-8",
        )
        items = cli._import_models(["project_models.Item"])
        assert cli._model_classes(items)
        with pytest.raises(ConfigurationError):
            cli._import_models(["project_models.Missing"])
        # bare attribute name falls back to the local "models" module
        (tmp_path / "models.py").write_text(
            "from sqlsymphony_orm import *\n\nclass Bare(Model):\n    name = CharField()\n",
            encoding="utf-8",
        )
        bare = cli._import_models(["Bare"])
        assert cli._model_classes(bare)
        assert bare[0].__name__ == "Bare"
        # list-valued attribute (fresh module name to bypass import caching)
        mod2 = f"allmod_{abs(hash(str(tmp_path))) % 100000}"
        (tmp_path / f"{mod2}.py").write_text(
            "from sqlsymphony_orm import *\n\nclass Item(Model):\n    name = CharField()\n\nALL = [Item]\n",
            encoding="utf-8",
        )
        got = cli._import_models([f"{mod2}.ALL"])
        assert all(isinstance(m, type) for m in got)
    finally:
        sys.path.remove(str(tmp_path))


def test_cli_migrate_failure(tmp_path, monkeypatch) -> None:
    from sqlsymphony_orm import cli

    monkeypatch.chdir(tmp_path)
    _write_project(tmp_path)
    # generate and apply once, then corrupt a pending migration file
    cli.cmd_makemigrations(cli.build_parser().parse_args(["makemigrations"]))
    cli.cmd_migrate(cli.build_parser().parse_args(["migrate"]))
    migrations_dir = tmp_path / "migrations"
    (migrations_dir / "zz_corrupt.json").write_text("{ not json", encoding="utf-8")
    assert cli.cmd_migrate(cli.build_parser().parse_args(["migrate"])) == 1


def test_cli_shell_fallback(tmp_path, monkeypatch) -> None:
    from sqlsymphony_orm import cli

    calls: list[dict] = []

    def fake_interact(local=None, banner=None):  # type: ignore[no-untyped-def]
        calls.append({"local": local})

    monkeypatch.setattr(cli.code, "interact", fake_interact)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert cli.cmd_shell(cli.build_parser().parse_args(["shell"])) == 0
    assert calls


def test_cli_shell(tmp_path, monkeypatch) -> None:
    from sqlsymphony_orm import cli

    calls: list[dict] = []

    def fake_interact(local=None, banner=None):  # type: ignore[no-untyped-def]
        calls.append({"local": local, "banner": banner})

    monkeypatch.setattr(cli.code, "interact", fake_interact)
    monkeypatch.chdir(tmp_path)
    assert cli.cmd_shell(cli.build_parser().parse_args(["shell"])) == 0
    assert calls


def test_cli_shell_with_models(tmp_path, monkeypatch) -> None:
    from sqlsymphony_orm import cli

    calls: list[dict] = []

    def fake_interact(local=None, banner=None):  # type: ignore[no-untyped-def]
        calls.append({"local": local})

    monkeypatch.setattr(cli.code, "interact", fake_interact)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "settings.py").write_text(
        'DATABASE_URL = "sqlite:///app.db"\nMODELS = ["project_models.Item"]\n', encoding="utf-8"
    )
    (tmp_path / "project_models.py").write_text(
        "from sqlsymphony_orm import *\n\nclass Item(Model):\n    name = CharField()\n",
        encoding="utf-8",
    )
    assert cli.cmd_shell(cli.build_parser().parse_args(["shell"])) == 0
    assert calls
    assert "Item" in calls[0]["local"]
    assert "engine" in calls[0]["local"]


def test_cli_main(tmp_path, monkeypatch, capsys) -> None:
    from sqlsymphony_orm import cli

    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "sqlsymphony" in out

    # invalid subcommand -> argparse exits with code 2
    with pytest.raises(SystemExit) as exc:
        cli.main(["nonexistent-command-xyz"])
    assert exc.value.code == 2

    # ConfigurationError from a command is caught and printed to stderr
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert cli.main(["inspect"]) == 2
    err = capsys.readouterr().err
    assert "error:" in err
