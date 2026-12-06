from __future__ import annotations

import pytest

from sqlsymphony_orm.utils.slugger import (
    SLUG_MAX_LENGTH,
    SlugGenerator,
    slugify,
    transliterate,
)


def test_slugify() -> None:
    assert slugify("Hello, World!") == "hello-world"
    assert slugify("Привет Мир") == "privet-mir"
    assert slugify("  a__b  ") == "a-b"
    assert slugify("---a---b---") == "a-b"
    assert slugify(None) == ""
    assert slugify("", max_length=10) == ""
    assert slugify("abcdefghij", max_length=5) == "abcde"
    assert slugify("café") == "cafe"
    assert slugify("Привет", allow_unicode=True) == "привет"
    assert slugify("a" * 10, max_length=3) == "aaa"
    assert slugify("a-b", max_length=2) == "a"
    with pytest.raises(ValueError):
        slugify("x", max_length=0)


def test_transliterate_and_generator() -> None:
    assert transliterate("Ёж") == "yozh"
    generator = SlugGenerator()
    assert generator.generate_slug("Hello World") == "hello-world"
    assert generator._convert_to_slug("Hello World") == "hello-world"
    assert generator._transliterate_cyrillic("Привет") == "privet"
    assert generator._remove_non_alphanumeric_chars("a!b") == "ab"
    assert generator._replace_spaces_with_hyphens("a b_c") == "a-b-c"
    assert generator._remove_consecutive_hyphens("a---b") == "a-b"
    assert generator._limit_length("a" * 600) == "a" * SLUG_MAX_LENGTH
