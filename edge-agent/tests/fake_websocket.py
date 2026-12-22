"""The printer's side of a WebSocket, for the fake printers of these tests."""

from __future__ import annotations

import base64
import hashlib
import json
import socket
import struct
from typing import Any

_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def receive_exactly(sock: socket.socket, length: int) -> bytes:
    data = b""
    while len(data) < length:
        chunk = sock.recv(length - len(data))
        if not chunk:
            raise ConnectionError("closed")
        data += chunk
    return data


def accept(sock: socket.socket) -> str:
    """Answer the client's opening request; return the path it asked for."""
    head = b""
    while b"\r\n\r\n" not in head:
        head += receive_exactly(sock, 1)
    lines = head.decode("latin-1").split("\r\n")
    key = next(
        line.split(":", 1)[1].strip()
        for line in lines
        if line.lower().startswith("sec-websocket-key")
    )
    digest = base64.b64encode(hashlib.sha1((key + _GUID).encode()).digest()).decode()
    sock.sendall(
        (
            "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Accept: {digest}\r\n\r\n"
        ).encode()
    )
    return lines[0].split(" ")[1]


def send_message(sock: socket.socket, message: dict[str, Any]) -> None:
    payload = json.dumps(message).encode("utf-8")
    length = len(payload)
    if length < 126:
        header = bytes([0x81, length])
    elif length < 65536:
        header = bytes([0x81, 126]) + struct.pack("!H", length)
    else:
        header = bytes([0x81, 127]) + struct.pack("!Q", length)
    sock.sendall(header + payload)


def receive_text(sock: socket.socket) -> bytes | None:
    """The client's next text frame, or None once it says goodbye."""
    first, second = receive_exactly(sock, 2)
    length = second & 0x7F
    if length == 126:
        length = struct.unpack("!H", receive_exactly(sock, 2))[0]
    assert second & 0x80, "a client frame is masked"
    mask = receive_exactly(sock, 4)
    payload = bytes(b ^ mask[i % 4] for i, b in enumerate(receive_exactly(sock, length)))
    if first & 0x0F == 0x8:
        return None
    assert first & 0x0F == 0x1, "a printer reads text frames only"
    return payload
