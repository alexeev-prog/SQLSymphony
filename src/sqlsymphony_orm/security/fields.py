"""Field-level encryption for SQLSymphony models.

`EncryptedField` stores a ciphertext envelope instead of the raw value.  The
database only ever sees opaque bytes (or a base64 string), and reads decrypt
transparently through the field descriptor.

Value types supported: ``bytes``, ``str``, ``int``, ``float``, ``Decimal``,
``bool``, ``None`` and JSON-serializable ``dict``/``list``.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import TYPE_CHECKING, Any, ClassVar

from sqlsymphony_orm.datatypes.fields import Field
from sqlsymphony_orm.exceptions import ConfigurationError
from sqlsymphony_orm.security.crypto import (
    Cipher,
    CipherSpec,
    KeyManager,
)

if TYPE_CHECKING:
    pass


class EncryptedPayload:
    """A ciphertext token together with its metadata (key id, algorithm)."""

    __slots__ = ("algorithm", "ciphertext", "key_id")

    def __init__(self, ciphertext: bytes, key_id: str = "", algorithm: str = "aes-gcm") -> None:
        self.ciphertext = ciphertext
        self.key_id = key_id
        self.algorithm = algorithm

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, EncryptedPayload):
            return NotImplemented
        return self.ciphertext == other.ciphertext

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return f"<EncryptedPayload {len(self.ciphertext)} bytes, key={self.key_id!r}>"


def _serialize_kind(value: Any) -> tuple[bytes, str]:
    """Return ``(kind_marker + plaintext, kind)`` for encryption."""
    if isinstance(value, bytes):
        return b"\x00" + value, "raw"
    if isinstance(value, str):
        return b"\x01" + value.encode("utf-8"), "str"
    if isinstance(value, bool):
        return b"\x02" + (b"1" if value else b"0"), "bool"
    if isinstance(value, int):
        return b"\x03" + str(value).encode("utf-8"), "int"
    if isinstance(value, float):
        return b"\x04" + repr(value).encode("utf-8"), "float"
    if isinstance(value, Decimal):
        return b"\x05" + str(value).encode("utf-8"), "decimal"
    if isinstance(value, (dict, list)):
        return (
            b"\x06" + json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"),
            "json",
        )
    raise TypeError(f"Cannot encrypt value of type {type(value).__name__}")


def _deserialize_kind(payload: bytes) -> Any:
    if not payload:
        raise ValueError("Empty encrypted payload")
    kind = payload[0]
    body = payload[1:]
    if kind == 0:
        return body
    if kind == 1:
        return body.decode("utf-8")
    if kind == 2:
        return body == b"1"
    if kind == 3:
        return int(body)
    if kind == 4:
        return float(body)
    if kind == 5:
        return Decimal(body.decode("utf-8"))
    if kind == 6:
        return json.loads(body.decode("utf-8"))
    raise ValueError(f"Unknown encrypted payload kind byte: {kind}")


class EncryptedField(Field):
    """A field that transparently encrypts its value on the Python side.

    Parameters
    ----------
    encrypted_storage:
        ``"text"`` stores the ciphertext as a string (use a cipher with
        ``base64_armor=True``), ``"blob"`` stores raw bytes.
    cipher / cipher_spec:
        Optional pre-built :class:`Cipher`/:class:`CipherSpec`.  When omitted
        the default key from :class:`KeyManager` is used.
    """

    _storage_string: ClassVar[bool] = True

    def __init__(
        self,
        *,
        encrypted_storage: str = "text",
        cipher: Cipher | None = None,
        cipher_spec: CipherSpec | None = None,
        **kwargs: Any,
    ) -> None:
        if encrypted_storage not in {"text", "blob"}:
            raise ConfigurationError("encrypted_storage must be 'text' or 'blob'")
        kwargs.setdefault("default", None)
        kwargs.setdefault("null", True)
        super().__init__(**kwargs)
        self.encrypted_storage = encrypted_storage
        if encrypted_storage == "blob":
            object.__setattr__(self, "sql_type", "BLOB")
        if cipher is not None:
            self._cipher = cipher
        elif cipher_spec is not None:
            self._cipher = Cipher(cipher_spec)
        else:
            self._cipher = KeyManager.default_cipher()
        self._key_id = getattr(self._cipher, "key_id", "")
        self._armor = bool(self._cipher.base64_armor) or encrypted_storage == "text"

    # --- conversion helpers ---------------------------------------------
    def _token_bytes(self, plaintext: bytes) -> bytes:
        token = self._cipher.encrypt(plaintext)
        if isinstance(token, str):
            if self._cipher.algorithm_name == "fernet":
                return token.encode("ascii")
            import base64

            return base64.urlsafe_b64decode(token.encode("ascii") + b"==")
        return token

    def _db_value(self, token: bytes) -> Any:
        if self._armor:
            import base64

            return base64.urlsafe_b64encode(token).decode("ascii")
        return token

    def _to_db_value(self, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, EncryptedPayload):
            return self._db_value(value.ciphertext)
        return self._db_value(self._token_bytes(_serialize_kind(value)[0]))

    def _from_db_value(self, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, str):
            import base64

            token = base64.urlsafe_b64decode(value.encode("ascii") + b"==")
        else:
            token = bytes(value)
        return EncryptedPayload(token, self._key_id, self._cipher.algorithm_name)

    # --- Field protocol --------------------------------------------------
    def to_db_value(self, value: Any) -> Any:
        return self._to_db_value(value)

    def from_db_value(self, value: Any) -> Any:
        return self._from_db_value(value)

    def __get__(self, instance: Any, owner: type[Any] | None = None) -> Any:
        if instance is None:
            return self
        raw = instance.__dict__.get(self.name)
        if isinstance(raw, EncryptedPayload):
            return _deserialize_kind(self._cipher.decrypt(raw.ciphertext))
        return raw

    def __set__(self, instance: Any, value: Any) -> None:
        if value is None:
            instance.__dict__[self.name] = None
            return
        if isinstance(value, EncryptedPayload):
            instance.__dict__[self.name] = value
            return
        encoded, _ = _serialize_kind(value)
        instance.__dict__[self.name] = EncryptedPayload(
            self._token_bytes(encoded), self._key_id, self._cipher.algorithm_name
        )

    def to_python(self, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, EncryptedPayload):
            return _deserialize_kind(self._cipher.decrypt(value.ciphertext))
        return value

    def validate(self, value: Any) -> bool:
        if value is None:
            return self.null
        return True


class EncryptedTextField(EncryptedField):
    """Encrypted field stored in a text column (requires an armored cipher)."""

    _storage_string = True

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("encrypted_storage", "text")
        super().__init__(*args, **kwargs)


class EncryptedBinaryField(EncryptedField):
    """Encrypted field stored in a binary (BLOB) column."""

    _storage_string = False

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("encrypted_storage", "blob")
        super().__init__(*args, **kwargs)


__all__ = [
    "EncryptedBinaryField",
    "EncryptedField",
    "EncryptedPayload",
    "EncryptedTextField",
]
