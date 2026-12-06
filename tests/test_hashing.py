from __future__ import annotations

import pytest

from sqlsymphony_orm.security.hashing import (
    HashAlgorithm,
    PlainHasher,
    SaltedHasher,
    distribute,
    hash_function,
    plot,
)


def test_plain_hasher_algorithms() -> None:
    for algorithm in HashAlgorithm:
        hasher = PlainHasher(algorithm)
        digest = hasher.hash("password")
        assert isinstance(digest, bytes)
        hexdigest = hasher.hash("password", hexdigest=True)
        assert isinstance(hexdigest, str)
        assert hasher.verify("password", digest)
        assert hasher.verify(b"password", digest)
        assert hasher.verify("password", hexdigest)
        assert hasher.verify("password", hexdigest.encode())
        assert not hasher.verify("wrong", digest)
        assert not hasher.verify("password", "not-hex-string")


def test_hasher_invalid_algorithm() -> None:
    hasher = PlainHasher()
    hasher.algorithm = "invalid"  # type: ignore[assignment]
    with pytest.raises(ValueError):
        hasher.get_hasher()
    with pytest.raises(ValueError):
        hasher.hash("x")


def test_salted_hasher() -> None:
    first = SaltedHasher(HashAlgorithm.SHA256, salt="salt")
    second = SaltedHasher(HashAlgorithm.SHA256, salt=b"salt")
    third = SaltedHasher(HashAlgorithm.SHA256, salt="other")
    digest = first.hash("password")
    assert isinstance(digest, bytes)
    assert first.verify("password", digest)
    assert first.verify("password", digest.hex())
    assert second.hash("password") == digest
    assert third.hash("password") != digest
    assert first.hash("password", hexdigest=True) == digest.hex()
    assert not first.verify("password", b"wrong")


def test_hash_helpers(capsys) -> None:
    assert hash_function("abc") > 0
    histogram = distribute(["a", "b", "c"], 2)
    assert sum(histogram.values()) == 3
    plot(histogram)
    output = capsys.readouterr().out
    assert "■" in output
