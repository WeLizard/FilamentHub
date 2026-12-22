"""The filament figures of a job, read from the file the printer keeps of it.

A text G-code is read to its end, because the slicer writes the job's total
there; it passes through in blocks and is never kept, so a file of a hundred
megabytes needs no room on Edge's own disk or in its memory. A binary G-code
(``.bgcode``, Prusa) names the total in the metadata at its start, and only that
part is read.

[bgcode] prusa3d/libbgcode, ``doc/specifications.md``: the file header, the
         block header and the order of the blocks. Checked against
         ``tests/data/mini_cube_b.bgcode`` of the same repository.
"""

from __future__ import annotations

import http.client
import struct
import time
import zlib
from collections.abc import Callable, Iterator, Mapping
from typing import Any

from ..errors import HttpRequestError, JobFileError
from ..http import JsonHttpClient
from ._job_gcode import _LENGTH_VECTOR_RE, _MAX_GCODE, _weights_from_gcode, gcode_length_profile

# How the amounts charged by these figures are named to the site.
ESTIMATE_SOURCE = "printer_job_file"
BLOCK_BYTES = 256 * 1024
MAX_LINE_BYTES = 1024 * 1024
# The largest file a printer hands out over a slow network, parsed on a small computer.
TRANSFER_SECONDS = 600.0
_BINARY_MAGIC = b"GCDE"
_MAX_BINARY_BLOCKS = 64
_MAX_METADATA_BYTES = 1024 * 1024
_PRINTER_METADATA, _PRINT_METADATA, _THUMBNAIL, _GCODE = 3, 4, 5, 1

UNREADABLE = "the print file names no filament length"
CUT_SHORT = "the printer broke off the print file"
MISSING = "the printer no longer has the print file"
REFUSED = "the printer does not give out the print file"
STOPPED = "Edge is stopping"


class _Download:
    """One file as it arrives, bounded in size and time."""

    def __init__(self, response: Any, stopping: Callable[[], bool]) -> None:
        self._response = response
        self._stopping = stopping
        self._deadline = time.monotonic() + TRANSFER_SECONDS
        declared = response.headers.get("Content-Length")
        self._declared = int(declared) if declared and declared.isdecimal() else None
        self._received = 0
        self._ahead = b""

    def block(self) -> bytes:
        """The next bytes of the file, or nothing at its end."""
        if self._ahead:
            data, self._ahead = self._ahead, b""
            return data
        if self._stopping():
            raise JobFileError(STOPPED)
        if time.monotonic() > self._deadline:
            raise JobFileError("the print file takes too long to arrive")
        # What has arrived: a slow printer must not hold off the checks above.
        data = bytes(self._response.read1(BLOCK_BYTES))
        self._received += len(data)
        if self._received > _MAX_GCODE:
            raise JobFileError("the print file is too large", final=True)
        if not data and self._declared is not None and self._received < self._declared:
            raise JobFileError(CUT_SHORT)
        return data

    def exactly(self, size: int) -> bytes:
        """``size`` bytes from the front of what is left."""
        if size <= 0:
            return b""
        data = bytearray()
        while len(data) < size:
            block = self.block()
            if not block:
                raise JobFileError(CUT_SHORT)
            data += block
        self._ahead = bytes(data[size:])
        return bytes(data[:size])

    def skip(self, size: int) -> None:
        while size > 0:
            step = min(size, BLOCK_BYTES)
            self.exactly(step)
            size -= step

    def starts_with(self, prefix: bytes) -> bool:
        while len(self._ahead) < len(prefix):
            ahead, self._ahead = self._ahead, b""
            block = self.block()
            self._ahead = ahead + block
            if not block:
                break
        return self._ahead.startswith(prefix)

    def lines(self) -> Iterator[bytes]:
        rest = b""
        while block := self.block():
            lines = (rest + block).split(b"\n")
            rest = lines.pop()
            if len(rest) > MAX_LINE_BYTES:
                raise JobFileError(UNREADABLE, final=True)
            yield from lines
        if rest:
            yield rest


def _binary_lengths(download: _Download) -> dict[str, Any] | None:
    """The figures of a binary G-code; it says how much, not at which layer."""
    _magic, _version, checksum = struct.unpack("<4sIH", download.exactly(10))
    if checksum not in {0, 1}:
        return None
    for _ in range(_MAX_BINARY_BLOCKS):
        kind, compression, size = struct.unpack("<HHI", download.exactly(8))
        if kind == _GCODE:
            return None
        if compression:
            (size,) = struct.unpack("<I", download.exactly(4))
        download.skip(6 if kind == _THUMBNAIL else 2)
        if kind in {_PRINTER_METADATA, _PRINT_METADATA} and compression in {0, 1}:
            if size > _MAX_METADATA_BYTES:
                return None
            data = download.exactly(size)
            if compression:
                data = zlib.decompressobj().decompress(data, _MAX_METADATA_BYTES)
            for line in data.splitlines():
                # The same summary the text G-code carries as a comment.
                totals = _weights_from_gcode(b";" + line, _LENGTH_VECTOR_RE)
                if totals is not None and len(totals) == 1:
                    total = round(next(iter(totals.values())), 1)
                    return {"lengths": [total], "switches": [0], "total_mm": total}
                if totals is not None:
                    # Several filaments, and nothing says where each one starts.
                    return None
        else:
            download.skip(size)
        download.skip(4 if checksum else 0)
    return None


def read_job_lengths(
    client: JsonHttpClient,
    path: str,
    *,
    headers: Mapping[str, str] | None = None,
    stopping: Callable[[], bool],
) -> dict[str, Any]:
    """The figures of the file at ``path``; HttpRequestError only for a refused login."""
    try:
        with client.stream(path, headers=headers) as response:
            download = _Download(response, stopping)
            if download.starts_with(_BINARY_MAGIC):
                lengths = _binary_lengths(download)
            else:
                lengths = gcode_length_profile(download.lines())
    except HttpRequestError as exc:
        if exc.status_code in {401, 403}:
            raise
        if exc.status_code in {404, 410}:
            raise JobFileError(MISSING, final=True) from exc
        # A Centauri Carbon answers 500 while it prints; nothing at all is a
        # printer that is busy, switched off or has no such file.
        raise JobFileError(REFUSED) from exc
    except (OSError, ValueError, zlib.error, http.client.HTTPException) as exc:
        raise JobFileError(CUT_SHORT) from exc
    if lengths is None:
        raise JobFileError(UNREADABLE, final=True)
    return {**lengths, "source": ESTIMATE_SOURCE}
