import os
import time
import uuid


def uuid7() -> uuid.UUID:
    """UUID v7 (RFC 9562): 48 бит времени в миллисекундах + случайная часть; сортируется по времени."""
    ts = time.time_ns() // 1_000_000
    rnd = os.urandom(10)
    raw = ts.to_bytes(6, "big") + bytes([0x70 | (rnd[0] & 0x0F), rnd[1], 0x80 | (rnd[2] & 0x3F)]) + rnd[3:]
    return uuid.UUID(bytes=raw)
