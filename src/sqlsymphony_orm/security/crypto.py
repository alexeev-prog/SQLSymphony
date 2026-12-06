"""Cryptographic primitives for SQLSymphony.

Includes:

* :class:`CipherSpec` / :class:`Cipher` — AES-256-GCM envelope encryption
  (deterministic when ``associated_data`` is empty, random per message by
  default).
* :class:`FernetCipher` — Fernet tokens for simple deployment.
* :class:`KeyManager` — in-process key registry with a default key.

The envelope layout for AES-GCM is ``algorithm(4) || key_id(?) || nonce(12) ||
ciphertext || tag(16)``; the Fernet token is the standard base64url string.
"""

from __future__ import annotations

import base64
import hashlib
import os
from dataclasses import dataclass
from typing import Any, ClassVar, cast

from sqlsymphony_orm.exceptions import ConfigurationError, DecryptionError, EncryptionError

_ALGORITHM_PREFIXES = {
    "aes-gcm": b"AESG",
    "fernet": b"FERN",
}


@dataclass(frozen=True, slots=True)
class CipherSpec:
    """Configuration for a cipher."""

    key: bytes | None = None
    key_id: str = ""
    algorithm: str = "aes-gcm"
    base64_armor: bool = False
    associated_data: bytes | None = None

    def __post_init__(self) -> None:
        if self.algorithm not in _ALGORITHM_PREFIXES:
            raise ConfigurationError(f"Unsupported cipher algorithm: {self.algorithm!r}")
        if (
            self.key is not None
            and self.algorithm == "aes-gcm"
            and len(self.key) not in {16, 24, 32}
        ):
            raise ConfigurationError("AES keys must be 16, 24 or 32 bytes")


class Cipher:
    """A tiny envelope cipher with key-id tagging (AES-GCM preferred)."""

    def __init__(self, spec: CipherSpec | None = None) -> None:
        if spec is None:
            spec = CipherSpec()
        self.spec = spec
        self.key_id = spec.key_id
        self.base64_armor = spec.base64_armor or (spec.algorithm == "fernet")
        if spec.algorithm == "fernet":
            self._fernet = _import_fernet(self.spec.key)
        else:
            self._fernet = None

    @property
    def algorithm_name(self) -> str:
        return self.spec.algorithm

    def encrypt(self, plaintext: bytes) -> bytes | str:
        if not isinstance(plaintext, bytes):
            raise EncryptionError("Cipher.encrypt expects bytes")
        if self._fernet is not None:
            if not self.spec.key:
                raise EncryptionError("Fernet cipher requires a key")
            token = cast("bytes", self._fernet.encrypt(plaintext))
            return token.decode("ascii") if self.base64_armor else token  # pragma: no cover
        key = self.spec.key or _rand_key()
        nonce = os.urandom(12)
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        except ImportError as exc:  # pragma: no cover - cryptography is required
            raise EncryptionError("cryptography is required for AES-GCM encryption") from exc
        try:
            ciphertext = AESGCM(key).encrypt(nonce, plaintext, self.spec.associated_data or None)
        except Exception as exc:  # pragma: no cover - low-level failure
            raise EncryptionError(f"Encryption failed: {exc}") from exc
        payload: bytes = (
            _ALGORITHM_PREFIXES["aes-gcm"]
            + self.key_id.encode("utf-8")
            + b"\x00"
            + nonce
            + ciphertext
        )
        if self.base64_armor:
            return base64.urlsafe_b64encode(payload).decode("ascii")
        return payload

    def decrypt(self, token: bytes | str) -> bytes:
        if isinstance(token, str):
            token = token.encode("ascii")
        if not isinstance(token, bytes):
            raise DecryptionError("Cipher.decrypt expects bytes or an ASCII string")
        if self._fernet is not None:
            try:
                return cast("bytes", self._fernet.decrypt(token))
            except Exception as exc:
                raise DecryptionError("Fernet token is invalid") from exc
        if self.base64_armor and not token.startswith(_ALGORITHM_PREFIXES["aes-gcm"]):
            try:
                token = base64.urlsafe_b64decode(token.lstrip(b"b'").rstrip(b"'").strip())
            except Exception as exc:  # pragma: no cover - invalid base64
                raise DecryptionError("Invalid armored ciphertext") from exc
        if token.startswith(_ALGORITHM_PREFIXES["fernet"]):  # pragma: no cover - defensive
            try:
                from cryptography.fernet import Fernet
            except ImportError as exc:  # pragma: no cover
                raise DecryptionError("cryptography is required for Fernet") from exc
            try:
                return Fernet(self.spec.key or _rand_key()).decrypt(token)  # pragma: no cover
            except Exception as exc:  # pragma: no cover
                raise DecryptionError("Fernet token is invalid") from exc
        if not token.startswith(_ALGORITHM_PREFIXES["aes-gcm"]):
            raise DecryptionError("Unknown or unsupported ciphertext prefix")
        body = token[len(_ALGORITHM_PREFIXES["aes-gcm"]) :]
        key_id, sep, rest = body.partition(b"\x00")
        if not sep:
            raise DecryptionError("Malformed AES-GCM payload")
        if key_id.decode("utf-8", "replace") != self.spec.key_id:
            raise DecryptionError("Ciphertext key id does not match")
        nonce = rest[:12]
        ciphertext = rest[12:]
        if len(nonce) != 12 or len(ciphertext) < 16:
            raise DecryptionError("Malformed AES-GCM payload")
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        except ImportError as exc:  # pragma: no cover
            raise DecryptionError("cryptography is required for AES-GCM decryption") from exc
        try:
            return AESGCM(self.spec.key or _rand_key()).decrypt(
                nonce, ciphertext, self.spec.associated_data or None
            )
        except Exception as exc:  # pragma: no cover - invalid tag
            raise DecryptionError("Decryption failed (wrong key or corrupted ciphertext)") from exc


class FernetCipher(Cipher):
    """A Fernet-token cipher with a base64 key."""

    algorithm_name = "fernet"

    def __init__(self, key: bytes | str | None = None) -> None:
        if key is None:
            key = os.urandom(32)
        elif isinstance(key, str):
            key = key.encode("ascii")
        if not _is_fernet_key(key):
            key = _fernet_key(key)
        super().__init__(CipherSpec(key=key, algorithm="fernet", base64_armor=True))


def _fernet_key(raw: bytes) -> bytes:
    digest = hashlib.sha256(raw).digest()
    return base64.urlsafe_b64encode(digest)


def _is_fernet_key(key: bytes) -> bool:
    """A Fernet key is 44 ASCII chars of urlsafe base64 decoding to 32 bytes."""
    try:
        return len(key) == 44 and len(base64.urlsafe_b64decode(key)) == 32
    except Exception:  # pragma: no cover - binary garbage never reaches b64decode
        return False


def _import_fernet(key: bytes | None = None) -> Any:
    try:
        from cryptography.fernet import Fernet
    except ImportError as exc:  # pragma: no cover - cryptography is required
        raise EncryptionError("cryptography is required for Fernet encryption") from exc
    return Fernet(key or _fernet_key(_rand_key()))


def _rand_key() -> bytes:
    return os.urandom(32)


def key_never_expires(*args: Any, **kwargs: Any) -> bool:
    """A key-expiry callback that always returns ``True``."""
    return True


class KeyManager:
    """In-process registry for encryption keys.

    Usage::

        kid = KeyManager.generate_key()          # register a random key
        KeyManager.set_default_key(kid)          # make it the default
        spec = KeyManager.default_spec            # CipherSpec for new fields

    The registry is process-local; production deployments should load keys from
    environment variables or a vault.
    """

    _keys: ClassVar[dict[str, bytes]] = {}
    _default: ClassVar[str] = ""

    @classmethod
    def generate_key(cls, key_id: str | None = None, *, size: int = 32) -> str:
        kid = key_id or f"key-{len(cls._keys) + 1}"
        cls._keys[kid] = os.urandom(size)
        return kid

    @classmethod
    def register_key(cls, key_id: str, key: bytes | str) -> None:
        if isinstance(key, str):
            key = key.encode("utf-8")
        cls._keys[key_id] = key

    @classmethod
    def get_key(cls, key_id: str) -> bytes | None:
        return cls._keys.get(key_id)

    @classmethod
    def set_default_key(cls, key_id: str) -> None:
        if key_id not in cls._keys:
            raise ConfigurationError(f"Unknown key id: {key_id}")
        cls._default = key_id

    @classmethod
    def default_key_id(cls) -> str:
        return cls._default

    @classmethod
    def default_spec(cls) -> CipherSpec:
        if not cls._default:
            raise ConfigurationError(
                "No default encryption key. Call KeyManager.generate_key() and "
                "KeyManager.set_default_key() first, or pass an explicit cipher_spec."
            )
        return CipherSpec(key=cls._keys[cls._default], key_id=cls._default, algorithm="aes-gcm")

    @classmethod
    def default_cipher(cls) -> Cipher:
        return Cipher(cls.default_spec())

    @classmethod
    def reset(cls) -> None:
        cls._keys.clear()
        cls._default = ""


__all__ = [
    "Cipher",
    "CipherSpec",
    "FernetCipher",
    "KeyManager",
    "key_never_expires",
]
