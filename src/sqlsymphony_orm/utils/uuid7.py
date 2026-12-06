"""UUIDv7 generation (time-ordered UUIDs).

UUIDv7 encodes a 48-bit Unix millisecond timestamp followed by random bits.
The bytes are time-ordered, which makes them excellent primary keys for
offline-synced databases (roughly append-only, locality-friendly indexes).
"""

from __future__ import annotations

import os
import time
import uuid

_V7_VERSION = 0x70
_V7_VARIANT = 0x80

_last_timestamp: int = 0
_last_rand: bytes = b""
_counter: int = 0


def uuid7(*, counter: bool = False) -> uuid.UUID:
    """Return a new UUIDv7.

    When ``counter`` is ``False`` (default) the remaining 74 bits are random;
    with ``counter=True`` the last two bytes are a per-timestamp monotonic
    counter (useful for deterministic test ordering).
    """
    global _last_timestamp, _last_rand, _counter
    timestamp = int(time.time() * 1000)
    if timestamp == _last_timestamp:
        _counter += 1
    else:
        _counter = 0
        _last_timestamp = timestamp
    rand = os.urandom(10)
    _last_rand = rand
    # bytes layout: 6 timestamp | 2 (version 7 + random) | 8 random (variant 8 in high nibble)
    raw = bytearray(16)
    raw[0:6] = timestamp.to_bytes(6, "big")
    raw[6] = 0x70 | (rand[0] & 0x0F)
    raw[7] = rand[1]
    raw[8] = 0x80 | (rand[2] & 0x3F)
    raw[9:16] = rand[3:10]
    if counter:
        raw[14:16] = (_counter & 0xFFFF).to_bytes(2, "big")
    return uuid.UUID(bytes=bytes(raw))


def uuid7_bytes() -> bytes:
    """Return a UUIDv7 as raw 16 bytes."""
    return uuid7().bytes


def is_uuid7(value: str) -> bool:
    """Return ``True`` when ``value`` parses as a UUIDv7."""
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        return False
    return bool(parsed.version == 7)


__all__ = ["is_uuid7", "uuid7", "uuid7_bytes"]
