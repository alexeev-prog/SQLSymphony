# Contributing

Please read [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) first.

## Development setup

The project uses [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/alexeev-prog/SQLSymphony.git
cd SQLSymphony
uv sync
```

## Checks

Before opening a pull request run:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest --cov=sqlsymphony_orm --cov-report=term-missing
```

The coverage gate is 100%; new source lines need tests. Add examples for new
public features and keep `README.md`, `CHANGELOG.md` and docstrings in sync.

## Pull requests

- Keep changes focused and describe the motivation.
- Do not commit generated databases, `.venv`, coverage files or editor caches.
- Do not add secrets or credentials to tests, examples or documentation.
- Prefer bound query parameters over string interpolation.
