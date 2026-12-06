from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time
from decimal import Decimal
from types import SimpleNamespace

import pytest

from sqlsymphony_orm import (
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
    Model,
    OneToOneField,
    RealField,
    RelationError,
    SlugField,
    SmallIntegerField,
    TextField,
    TimeField,
    UUIDField,
)
from sqlsymphony_orm.exceptions import FieldValidationError, NullableFieldError


def test_base_field_contract() -> None:
    field = Field()
    assert field.clean(None) is None
    assert field.to_python("x") == "x"
    assert field.to_python(None) is None
    assert field.to_db_value(1) == 1
    assert field.from_db_value(1) == 1
    assert field.to_sql_type() == "TEXT"
    assert field.validate("x") is True
    assert field.validate(None) is True
    assert BaseDataType is Field
    field.__set_name__(object, "value")
    assert field.name == "value"
    assert str(field) == "<Field value>"
    assert "Field(" in repr(field)

    namespace = SimpleNamespace()
    field.__set__(namespace, "abc")
    assert field.__get__(namespace) == "abc"
    assert field.__get__(None) is field
    field.name = "value"
    assert field.value_from_instance(namespace) == "abc"


def test_field_validation_and_defaults() -> None:
    with pytest.raises(NullableFieldError):
        Field(null=False).clean(None)

    assert Field(default="fallback", null=False).clean(None) == "fallback"
    assert Field(default=lambda: "made", null=False).clean(None) == "made"
    assert Field(choices=["a"]).clean("a") == "a"
    assert Field(choices=["a"]).validate("b") is False
    assert Field(validators=[lambda value: value > 0]).clean(1) == 1
    with pytest.raises(FieldValidationError):
        Field(validators=[lambda value: value > 0]).clean(-1)
    with pytest.raises(FieldValidationError):
        Field(validators=[lambda _value: 1 / 0]).clean(1)
    assert Field(primary_key=True).clean(None) is None
    assert Field(default="x").has_default is True
    assert Field().has_default is False


def test_field_conversion_errors() -> None:
    field = Field()
    field.python_type = int
    assert field.to_python("5") == 5
    with pytest.raises(FieldValidationError):
        field.clean("nope")


def test_integer_field() -> None:
    field = IntegerField(min_value=0, max_value=10, default=2)
    assert field.to_python("3") == 3
    assert field.to_python(None) is None
    with pytest.raises(ValueError):
        field.to_python(True)
    assert field.validate(None)
    assert field.validate(5)
    assert not field.validate(-1)
    assert not field.validate(11)
    assert not field.validate("5")
    assert field.validate(True) is False
    assert field.clean(None) is None
    assert IntegerField(default=2, null=False).clean(None) == 2
    assert field.to_sql_type() == "INTEGER"

    with pytest.raises(ValueError):
        IntegerField(primary_key=True, default=1)
    with pytest.raises(ValueError):
        IntegerField(auto_increment=True)
    pk = IntegerField(primary_key=True)
    assert pk.auto_increment is True
    assert pk.null is False
    assert BigIntegerField().to_sql_type() == "BIGINT"
    assert SmallIntegerField().to_sql_type() == "SMALLINT"
    assert IntegerField(choices=[1]).validate(2) is False


def test_float_and_real_field() -> None:
    field = FloatField(min_value=0.0, max_value=10.0, default=1.5)
    assert field.to_python(2) == 2.0
    assert field.to_python(None) is None
    with pytest.raises(ValueError):
        field.to_python(True)
    assert field.validate(None)
    assert field.validate(1.0)
    assert not field.validate(-1.0)
    assert not field.validate(11.0)
    assert not field.validate(1)
    assert field.validate(2.5) is True
    assert FloatField(choices=[1.0]).validate(2.0) is False
    assert field.clean(None) is None
    assert FloatField(default=1.5, null=False).clean(None) == 1.5
    assert RealField().to_sql_type() == "REAL"
    with pytest.raises(FieldValidationError):
        field.clean(99.0)


def test_decimal_field() -> None:
    field = DecimalField(max_digits=5, decimal_places=2)
    assert field.to_python("1.234") == Decimal("1.23")
    assert field.to_sql_type() == "DECIMAL(5, 2)"
    assert field.to_python(None) is None
    assert field.validate(Decimal("1.23"))
    assert not field.validate(1.23)
    assert field.validate(None)
    assert DecimalField(choices=[Decimal("1.00")]).validate(Decimal("2.00")) is False
    with pytest.raises(ValueError):
        field.to_python("not a number")
    with pytest.raises(ValueError):
        DecimalField(max_digits=0)
    with pytest.raises(ValueError):
        DecimalField(max_digits=2, decimal_places=3)
    with pytest.raises(FieldValidationError):
        DecimalField(max_digits=2).clean("123.45")
    assert DecimalField(default="1.00", null=False).clean(None) == Decimal("1.00")


def test_char_and_text_fields() -> None:
    char = CharField(max_length=3, default="abc")
    assert char.to_python(12) == "12"
    assert char.to_python(None) is None
    assert char.validate("abc")
    assert not char.validate("abcd")
    assert not char.validate(1)
    assert char.validate(None)
    assert char.validate(True) is False
    assert CharField(choices=["a"]).validate("b") is False
    with pytest.raises(ValueError):
        CharField(max_length=0)
    with pytest.raises(FieldValidationError):
        char.clean("abcd")
    assert char.clean(None) is None
    assert CharField(default="abc", null=False).clean(None) == "abc"
    assert CharField(primary_key=True).validate(None)
    assert char.to_sql_type() == "VARCHAR(3)"

    text = TextField(max_length=4)
    assert text.to_python(5) == "5"
    assert text.to_python(None) is None
    assert text.validate("abcd")
    assert not text.validate("abcde")
    assert not text.validate(1)
    assert text.validate(None)
    assert TextField(choices=["a"]).validate("b") is False
    with pytest.raises(ValueError):
        TextField(max_length=0)
    assert TextField(primary_key=True).validate(None)
    assert text.to_sql_type() == "TEXT"


def test_slug_boolean_datetime_fields() -> None:
    slug = SlugField(max_length=20)
    assert slug.to_python("Hello World") == "hello-world"
    assert slug.to_python(None) is None
    assert slug.to_sql_type() == "VARCHAR(20)"

    boolean = BooleanField()
    for value in ("1", "true", "YES", "on", "y", 1, True):
        assert boolean.to_python(value) is True
    for value in ("0", "false", "NO", "off", "n", 0, False):
        assert boolean.to_python(value) is False
    assert boolean.to_python(None) is None
    with pytest.raises(ValueError):
        boolean.to_python("maybe")
    with pytest.raises(ValueError):
        boolean.to_python(object())
    assert boolean.to_sql_type() == "BOOLEAN"

    dt = DateTimeField(auto_now_add=True, auto_now=True)
    now = datetime.now(tz=UTC)
    assert dt.to_python(now) is now
    assert dt.to_python(now.date()) == datetime.combine(now.date(), time.min)
    assert dt.to_python(now.timestamp()).year == now.year
    assert dt.to_python(now.isoformat()).tzinfo is not None
    assert dt.to_python(now.isoformat().replace("+00:00", "Z")).tzinfo is not None
    assert dt.to_python(str(now.timestamp())).year == now.year
    assert dt.to_python(None) is None
    with pytest.raises(ValueError):
        dt.to_python(object())
    assert dt.to_sql_type() == "DATETIME"

    date_field = DateField()
    assert date_field.to_python(datetime(2024, 1, 2, 3)) == date(2024, 1, 2)
    assert date_field.to_python(date(2024, 1, 2)) == date(2024, 1, 2)
    assert date_field.to_python("2024-01-02") == date(2024, 1, 2)
    assert date_field.to_python(None) is None
    with pytest.raises(ValueError):
        date_field.to_python(1)
    assert date_field.to_sql_type() == "DATE"

    time_field = TimeField()
    assert time_field.to_python(time(1, 2)) == time(1, 2)
    assert time_field.to_python("01:02:00") == time(1, 2)
    assert time_field.to_python(None) is None
    with pytest.raises(ValueError):
        time_field.to_python(1)
    assert time_field.to_sql_type() == "TIME"


def test_json_binary_uuid_fields() -> None:
    json_field = JSONField()
    assert json_field.to_python('{"a": 1}') == {"a": 1}
    assert json_field.to_python(b"[1, 2]") == [1, 2]
    assert json_field.to_python({"a": 1}) == {"a": 1}
    assert json_field.to_python(1) == 1
    assert json_field.to_python(None) is None
    with pytest.raises(ValueError):
        json_field.to_python("{bad")
    with pytest.raises(ValueError):
        json_field.to_python(object())
    assert json_field.validate({"a": 1})
    assert not json_field.validate({"a": object()})
    assert json_field.validate(None)
    assert json_field.to_sql_type() == "JSON"

    binary = BinaryField(max_length=3)
    assert binary.to_python(b"abc") == b"abc"
    assert binary.to_python(bytearray(b"ab")) == b"ab"
    assert binary.to_python(memoryview(b"ab")) == b"ab"
    assert binary.to_python("ab") == b"ab"
    assert binary.to_python(None) is None
    with pytest.raises(ValueError):
        binary.to_python(1)
    assert binary.validate(b"abc")
    assert not binary.validate(b"abcd")
    assert not binary.validate("abc")
    assert binary.validate(None)
    assert binary.to_sql_type() == "BLOB"
    blob = BlobField(max_size_in_bytes=2)
    assert blob.max_size_in_bytes == 2
    assert blob.max_length == 2

    uuid_field = UUIDField()
    value = uuid.uuid4()
    assert uuid_field.to_python(value) is value
    assert uuid_field.to_python(str(value)) == value
    assert uuid_field.to_python(None) is None
    with pytest.raises(ValueError):
        uuid_field.to_python("bad")
    assert uuid_field.to_db_value(value) is value
    assert uuid_field.to_sql_type() == "UUID"


def test_foreign_key_field_and_relations(sqlite_engine) -> None:
    class Author(Model):
        name = CharField(max_length=20, null=False)

    class Book(Model):
        title = CharField(max_length=20, null=False)
        author = ForeignKey(Author, related_name="books")
        editor = OneToOneField(Author, null=True, related_name="edited_book")

    class Profile(Model):
        author = OneToOneField(Author, related_name="profile")
        website = CharField(max_length=50, null=True)

    author_field = Book._original_fields["author"]
    assert author_field.db_column == "author_id"
    assert author_field.target_field is Author._original_fields["id"]
    assert author_field.target_column() == "id"
    assert author_field.to_sql_type() == "INTEGER"
    assert author_field.on_delete == "CASCADE"
    assert Book._original_fields["editor"].unique is True
    assert Author._original_fields["id"].primary_key

    author = Author(name="A")
    author.save()
    book = Book(title="T", author=author)
    book.save()
    assert book.author is author
    assert author.books.count() == 1
    assert author.books.first() == book
    assert author.books.get() == book
    assert author.books.exists()
    assert list(author.books) == [book]
    assert len(author.books) == 1
    assert "RelatedManager" in repr(author.books)
    assert author.books.filter(title="T").count() == 1
    assert author.books.exclude(title="X").count() == 1
    assert author.edited_book is None
    assert author.edited_book is None
    profile = Profile(author=author, website="https://example.com")
    profile.save()
    assert author.profile.website == "https://example.com"
    assert author.profile is author.profile
    assert Author.__dict__["profile"].__get__(None, Author) is Author.__dict__["profile"]
    assert Author.__dict__["profile"].__get__(None, Author) is not None
    new_book = author.books.create(title="Created")
    assert new_book.author == author
    other = Book(title="Other", author=author)
    author.books.add(other)
    assert other.author == author
    assert Book.__dict__["author"].__get__(None) is Book.__dict__["author"]

    fetched = Book.objects.filter(title="T").first()
    assert fetched is not None
    first_access = fetched.author
    assert first_access == author
    assert fetched.author is first_access
    fetched.author = author.pk
    assert fetched.author == author
    fetched.author = None
    assert fetched.author is None
    assert Book.__dict__["author"].__get__(None) is Book.__dict__["author"]

    assert author_field.validate(author)
    assert author_field.validate(author.pk)
    assert author_field.validate(None)
    assert author_field.to_python(author.pk) == author.pk
    assert author_field.to_python(None) is None
    assert author_field.to_db_value(author) == author.pk
    assert author_field.to_db_value(None) is None
    assert author_field.to_db_value(author.pk) == author.pk
    assert author_field.from_db_value(author.pk) == author.pk
    raw_book = Book(title="Raw", author=author.pk)
    assert raw_book.author == author
    raw_book.__dict__["author"] = author.pk
    assert author_field.value_from_instance(raw_book) == author.pk
    author_field.install_reverse(Author)
    assert author_field.target_column() == "id"
    assert author_field.to_sql_type() == "INTEGER"
    assert author_field.value_from_instance(book) == author.pk

    with pytest.raises(ValueError):
        ForeignKey(Author, on_delete="EXPLODE")


def test_foreign_key_unresolved_and_conflict(sqlite_engine) -> None:
    class Missing(Model):
        target = ForeignKey("NoSuchModel", null=True)

    field = Missing._original_fields["target"]
    assert field.try_get_target_model() is None
    with pytest.raises(RelationError):
        field.get_target_model()
    assert field.validate(None)
    assert not field.validate(1)
    assert field.from_db_value(1) == 1
    with pytest.raises(RelationError):
        field.to_db_value(1)
    assert field.to_sql_type() == "INTEGER"
    assert field.related_name is None

    class Target(Model):
        name = CharField(max_length=20)

    with pytest.raises(RelationError):

        class Conflict(Model):
            owner = ForeignKey(Target, related_name="name")


def test_field_clean_validation_error_message() -> None:
    field = IntegerField()
    with pytest.raises(FieldValidationError, match="invalid value"):
        field.clean("nope")
