from __future__ import annotations

import logging

from sqlsymphony_orm import (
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
    introduction,
    setup_logger,
)
from sqlsymphony_orm.patterns import Singleton


def test_exceptions() -> None:
    exception_classes = [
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
        UniqueConstraintError,
    ]
    for exception_class in exception_classes:
        empty = exception_class()
        assert isinstance(empty, SQLSymphonyException)
        assert str(empty)
        with_message = exception_class("details")
        assert "details" in str(with_message)
        assert with_message.message == "details"
        assert with_message.args == ("details",)
        assert with_message.get_explanation()
    assert SQLSymphonyError is SQLSymphonyException
    assert SQLSymphonyException("a", "b").args == ("a", "b")
    assert "missing" not in str(SQLSymphonyException())


def test_singleton() -> None:
    class Example(metaclass=Singleton):
        def __init__(self, value: int = 1) -> None:
            self.value = value

    first = Example(1)
    second = Example(2)
    assert first is second
    assert second.value == 1
    Singleton.clear_instance(Example)
    third = Example(3)
    assert third is not first
    assert third.value == 3


def test_introduction(capsys) -> None:
    introduction()
    output = capsys.readouterr().out
    assert "SQLSymphony ORM" in output
    assert "1.0.0" in output


def test_setup_logger(tmp_path) -> None:
    logfile = tmp_path / "orm.log"
    setup_logger("DEBUG", ["ignored.module"], str(logfile))
    assert logfile.exists()
    setup_logger("INFO", logfile=None)


def test_intercept_handler() -> None:
    from sqlsymphony_orm import InterceptHandler

    handler = InterceptHandler()
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="hello",
        args=(),
        exc_info=None,
    )
    handler.emit(record)
    record.levelname = "UNKNOWN"
    handler.emit(record)
