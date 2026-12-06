"""Password hashing with Argon2id (and a pure-Python fallback).

:func:`hash_password` / :func:`verify_password` prefer ``argon2-cffi`` when it
is installed; otherwise they fall back to salted SHA-256 (clearly non-constant
time and unsuitable for production).  The stored format is:

* Argon2: ``$argon2id$v=19$m=65536,t=3,p=4$<salt>$<hash>``
* Fallback: ``sha256$<salt_hex>$<digest_hex>``

Use :func:`needs_rehash` to detect passwords hashed with the fallback or with
older parameters.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from typing import Any

from sqlsymphony_orm.exceptions import EncryptionError

_ARGON2_PARAMS = {"time_cost": 3, "memory_cost": 65536, "parallelism": 4}


def _argon2_available() -> tuple[bool, Any]:
    try:
        from argon2 import PasswordHasher, exceptions
    except ImportError:  # pragma: no cover - optional dependency
        return False, None
    return True, (PasswordHasher, exceptions)


def hash_password(password: str, *, pepper: bytes | str | None = None) -> str:
    """Hash a password with Argon2id (or the documented fallback).

    ``pepper`` is an optional server-side secret mixed into the input before
    hashing; it must be supplied again on verification.
    """
    if not isinstance(password, str):
        raise TypeError("password must be a string")
    raw = password.encode("utf-8")
    if pepper is not None:
        raw = _pepper_bytes(pepper) + raw
    available, _ = _argon2_available()
    if available:
        from argon2 import PasswordHasher

        try:
            return PasswordHasher(
                time_cost=_ARGON2_PARAMS["time_cost"],
                memory_cost=_ARGON2_PARAMS["memory_cost"],
                parallelism=_ARGON2_PARAMS["parallelism"],
            ).hash(raw)
        except Exception as exc:  # pragma: no cover - low-level failure
            raise EncryptionError(f"Argon2 hashing failed: {exc}") from exc
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", raw, salt, 200_000)
    return f"sha256${salt.hex()}${digest.hex()}"


def verify_password(
    password: str,
    encoded: str,
    *,
    pepper: bytes | str | None = None,
) -> bool:
    """Verify ``password`` against a hash produced by :func:`hash_password`."""
    if not isinstance(password, str) or not isinstance(encoded, str):
        return False
    raw = password.encode("utf-8")
    if pepper is not None:
        raw = _pepper_bytes(pepper) + raw
    if encoded.startswith("$argon2"):
        from argon2 import PasswordHasher, exceptions

        try:
            PasswordHasher().verify(encoded, raw)
            return True
        except exceptions.VerifyMismatchError:
            return False
        except Exception:  # pragma: no cover - malformed hash
            return False
    if encoded.startswith("sha256$"):
        try:
            _, salt_hex, digest_hex = encoded.split("$")
            salt = bytes.fromhex(salt_hex)
            expected = bytes.fromhex(digest_hex)
        except (ValueError, TypeError):
            return False
        actual = hashlib.pbkdf2_hmac("sha256", raw, salt, 200_000)
        return hmac.compare_digest(actual, expected)
    return False


def needs_rehash(encoded: str, *, params: dict[str, Any] | None = None) -> bool:
    """Return ``True`` when the hash should be refreshed.

    Currently flags every hash that does not start with the current Argon2id
    parameter block (i.e. fallback hashes) and Argon2 hashes with different
    parameters.
    """
    if not isinstance(encoded, str) or not encoded.startswith("$argon2id"):
        return True
    try:
        parts = encoded.split("$")
        # parts: ['', 'argon2id', 'v=19', 'm=...,t=...,p=...', salt, hash]
        params_str = parts[3]
        values = dict(item.split("=", 1) for item in params_str.split(","))
    except (IndexError, ValueError):
        return True
    expected = params or _ARGON2_PARAMS
    return (
        int(values.get("m", -1)) != int(expected.get("memory_cost", -1))
        or int(values.get("t", -1)) != int(expected.get("time_cost", -1))
        or int(values.get("p", -1)) != int(expected.get("parallelism", -1))
    )


def _pepper_bytes(pepper: bytes | str) -> bytes:
    return pepper if isinstance(pepper, bytes) else pepper.encode("utf-8")


def generate_token(bytes_count: int = 32) -> str:
    """Return a cryptographically random hex token."""
    return secrets.token_hex(bytes_count)


def timing_safe_compare(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


__all__ = [
    "generate_token",
    "hash_password",
    "needs_rehash",
    "timing_safe_compare",
    "verify_password",
]
