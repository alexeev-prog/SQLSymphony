"""Small hashing helpers with constant-time verification."""

from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from collections import Counter
from enum import StrEnum
from hmac import compare_digest
from typing import Any, ClassVar, cast


def distribute(
    items: Any,
    num_containers: int,
    hash_function: Any = hash,
) -> Counter[int]:
    """Count items distributed across ``num_containers`` buckets."""
    return Counter(hash_function(item) % num_containers for item in items)


def plot(histogram: Counter[int] | dict[int, int]) -> None:
    """Print a tiny ASCII histogram."""
    maximum = max(histogram.values(), default=0)
    for key in sorted(histogram):
        count = histogram[key]
        padding = (maximum - count) * " "
        print(f"{key:3} {'■' * count}{padding} ({count})")


def hash_function(key: str) -> int:
    """A simple deterministic string hash used by the distribution example."""
    return sum(index * ord(character) for index, character in enumerate(repr(key).lstrip("'"), 1))


class HashAlgorithm(StrEnum):
    """Supported digest algorithms."""

    SHA256 = "sha256"
    SHA512 = "sha512"
    MD5 = "md5"
    BLAKE2B = "blake2b"
    BLAKE2S = "blake2s"


class HashingBase(ABC):
    """Abstract hashing interface."""

    @abstractmethod
    def hash(self, data: bytes | str, hexdigest: bool = False) -> bytes | str:
        raise NotImplementedError

    @abstractmethod
    def verify(self, data: bytes | str, hashed_data: bytes | str) -> bool:
        raise NotImplementedError


def _to_bytes(data: bytes | str) -> bytes:
    return data.encode("utf-8") if isinstance(data, str) else bytes(data)


def _digest_bytes(hashed_data: bytes | str, digest_size: int) -> bytes:
    normalized = hashed_data.strip()
    if isinstance(normalized, bytes):
        if len(normalized) == digest_size * 2:
            try:
                return bytes.fromhex(normalized.decode("ascii"))
            except (UnicodeDecodeError, ValueError):
                pass
        return normalized
    if len(normalized) == digest_size * 2:
        try:
            return bytes.fromhex(normalized)
        except ValueError:
            pass
    return normalized.encode("utf-8")


class PlainHasher(HashingBase):
    """Hash data with a selected digest algorithm."""

    _HASHERS: ClassVar[dict[HashAlgorithm, Any]] = {
        HashAlgorithm.SHA256: hashlib.sha256,
        HashAlgorithm.SHA512: hashlib.sha512,
        HashAlgorithm.MD5: hashlib.md5,
        HashAlgorithm.BLAKE2B: hashlib.blake2b,
        HashAlgorithm.BLAKE2S: hashlib.blake2s,
    }

    def __init__(self, algorithm: HashAlgorithm = HashAlgorithm.SHA256) -> None:
        self.algorithm = algorithm

    def get_hasher(self) -> Any:
        try:
            return self._HASHERS[self.algorithm]
        except KeyError as exc:
            raise ValueError(f"Unknown hash function type: {self.algorithm}") from exc

    def hash(self, data: bytes | str, hexdigest: bool = False) -> bytes | str:
        digest = self.get_hasher()(_to_bytes(data)).digest()
        return cast(bytes | str, digest.hex() if hexdigest else digest)

    def verify(self, data: bytes | str, hashed_data: bytes | str) -> bool:
        expected = self.hash(data)
        assert isinstance(expected, bytes)
        return compare_digest(expected, _digest_bytes(hashed_data, len(expected)))


class SaltedHasher(PlainHasher):
    """Hash ``salt + data`` to make rainbow tables less useful."""

    def __init__(
        self,
        algorithm: HashAlgorithm = HashAlgorithm.SHA256,
        salt: str | bytes = "SOMESALT",
    ) -> None:
        super().__init__(algorithm)
        self.salt = salt

    def hash(self, data: bytes | str, hexdigest: bool = False) -> bytes | str:
        value = _to_bytes(self.salt) + _to_bytes(data)
        digest = self.get_hasher()(value).digest()
        return cast(bytes | str, digest.hex() if hexdigest else digest)

    def verify(self, data: bytes | str, hashed_data: bytes | str) -> bool:
        expected = self.hash(data)
        assert isinstance(expected, bytes)
        return compare_digest(expected, _digest_bytes(hashed_data, len(expected)))


__all__ = [
    "HashAlgorithm",
    "HashingBase",
    "PlainHasher",
    "SaltedHasher",
    "distribute",
    "hash_function",
    "plot",
]
