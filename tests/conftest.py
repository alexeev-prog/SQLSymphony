from __future__ import annotations

import sys

import pytest
from loguru import logger

from sqlsymphony_orm.database.engine import configure, dispose_engines
from sqlsymphony_orm.models.orm_models import ModelRegistry
from sqlsymphony_orm.performance.cache import SingletonCache

logger.remove()
logger.add(sys.stderr, level="CRITICAL")


@pytest.fixture(autouse=True)
def clean_state() -> None:
    dispose_engines()
    ModelRegistry.clear()
    SingletonCache.reset()
    yield
    dispose_engines()
    ModelRegistry.clear()
    SingletonCache.reset()


@pytest.fixture
def sqlite_engine():
    return configure("sqlite:///:memory:")


@pytest.fixture
def temp_engine(tmp_path):
    return configure(f"sqlite:///{tmp_path / 'test.db'}")
