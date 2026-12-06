"""Slug generation with Cyrillic transliteration."""

from __future__ import annotations

import re
import unicodedata

CYRILLIC_TO_LATIN: dict[str, str] = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "g",
    "д": "d",
    "е": "e",
    "ё": "yo",
    "ж": "zh",
    "з": "z",
    "и": "i",
    "й": "y",
    "к": "k",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ф": "f",
    "х": "h",
    "ц": "ts",
    "ч": "ch",
    "ш": "sh",
    "щ": "shch",
    "ъ": "",
    "ы": "y",
    "ь": "",
    "э": "e",
    "ю": "yu",
    "я": "ya",
}

SLUG_MAX_LENGTH = 512
_NON_WORD = re.compile(r"[^\w\s-]", flags=re.UNICODE)
_SPACES = re.compile(r"[\s_]+", flags=re.UNICODE)
_MULTIPLE_HYPHENS = re.compile(r"-{2,}")


def transliterate(text: str) -> str:
    """Transliterate Cyrillic characters to Latin, leaving other characters intact."""
    return "".join(CYRILLIC_TO_LATIN.get(char.lower(), char) for char in text)


def slugify(
    phrase: str | None,
    *,
    max_length: int = SLUG_MAX_LENGTH,
    allow_unicode: bool = False,
) -> str:
    """Return a URL-safe slug for ``phrase``.

    Spaces and underscores become hyphens, punctuation is removed, repeated
    hyphens collapse and leading/trailing hyphens are stripped.
    """
    if phrase is None:
        return ""
    if max_length <= 0:
        raise ValueError("max_length must be positive")

    normalized = unicodedata.normalize("NFKD", str(phrase)).lower()
    if not allow_unicode:
        normalized = transliterate(normalized)
        normalized = normalized.encode("ascii", "ignore").decode("ascii")
    else:
        normalized = "".join(char for char in normalized if not unicodedata.combining(char))

    normalized = _NON_WORD.sub("", normalized)
    normalized = _SPACES.sub("-", normalized)
    normalized = _MULTIPLE_HYPHENS.sub("-", normalized).strip("-")
    return normalized[:max_length].strip("-")


class SlugGenerator:
    """Backwards-compatible class facade around :func:`slugify`."""

    def generate_slug(self, phrase: str | None) -> str:
        """Generate a slug for ``phrase``."""
        return slugify(phrase)

    def _convert_to_slug(self, phrase: str | None) -> str:
        return slugify(phrase)

    def _transliterate_cyrillic(self, text: str) -> str:
        return transliterate(text)

    def _remove_non_alphanumeric_chars(self, text: str) -> str:
        return _NON_WORD.sub("", text)

    def _replace_spaces_with_hyphens(self, text: str) -> str:
        return _SPACES.sub("-", text)

    def _remove_consecutive_hyphens(self, text: str) -> str:
        return _MULTIPLE_HYPHENS.sub("-", text)

    def _limit_length(self, slug: str) -> str:
        return slug[:SLUG_MAX_LENGTH]


__all__ = [
    "CYRILLIC_TO_LATIN",
    "SLUG_MAX_LENGTH",
    "SlugGenerator",
    "slugify",
    "transliterate",
]
