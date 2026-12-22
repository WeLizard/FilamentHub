"""Print files of a printer: a binary G-code to serve, and waiting for one to be read."""

from __future__ import annotations

import struct
import zlib
from collections.abc import Callable
from typing import Any

from filamenthub_edge.job_usage import JobFileUsage


def settled(usage: JobFileUsage, read: Callable[[], list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """The events of one reading, and of those after it until no file is on its way."""
    events = read()
    while usage.reading is not None:
        assert usage.reading.done(10), "the file did not arrive"
        events += read()
    return events


def bgcode(
    metadata: bytes, *, compressed: bool = False, thumbnail: int = 700_000, crc: bool = True
) -> bytes:
    """A Prusa binary G-code file, built block by block as libbgcode writes it."""

    def block(kind: int, data: bytes, parameters: bytes, *, pack: bool = False) -> bytes:
        head = struct.pack("<HHI", kind, int(pack), len(data))
        if pack:
            data = zlib.compress(data)
            head += struct.pack("<I", len(data))
        return head + parameters + data + (b"\0\0\0\0" if crc else b"")

    return (
        struct.pack("<4sIH", b"GCDE", 1, int(crc))
        + block(0, b"Producer=PrusaSlicer 2.9\n", b"\0\0")
        + block(3, metadata, b"\0\0", pack=compressed)
        + block(5, b"\x89PNG" * (thumbnail // 4), b"\0" * 6)
        + block(4, b"", b"\0\0")
        + block(1, b"\xff" * 5000, b"\0\0")
    )
