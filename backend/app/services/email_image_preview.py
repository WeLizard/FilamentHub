"""Decode one mailed picture in a process of its own.

Anyone can mail a picture to the inbox, and some formats let a small file ask
the decoder for gigabytes. A capped child dies instead of the site's worker.
"""

import subprocess
import sys
from io import BytesIO

from PIL import Image, UnidentifiedImageError

FORMATS = ["PNG", "JPEG", "GIF", "WEBP", "BMP", "TIFF", "AVIF", "ICO", "JPEG2000"]
MAX_PIXELS = 40_000_000
MAX_PREVIEW_EDGE = 1600
MAX_CHILD_MEMORY_BYTES = 512 * 1024 * 1024
CHILD_DEADLINE_SECONDS = 15


def decode_preview(content: bytes) -> bytes | None:
    """Return a browser-compatible thumbnail, or None for anything unreadable."""
    try:
        with Image.open(BytesIO(content), formats=FORMATS) as image:
            if image.width * image.height > MAX_PIXELS:
                return None
            image.thumbnail((MAX_PREVIEW_EDGE, MAX_PREVIEW_EDGE))
            output = BytesIO()
            image.convert("RGBA").save(output, format="PNG")
            return output.getvalue()
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        SyntaxError,
        MemoryError,
        Image.DecompressionBombError,
    ):
        return None


def decode_preview_in_child(content: bytes) -> bytes | None:
    """Blocking: call it from a worker thread."""
    try:
        child = subprocess.run(
            [sys.executable, "-I", __file__],
            input=content,
            capture_output=True,
            timeout=CHILD_DEADLINE_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None
    return child.stdout if child.returncode == 0 and child.stdout else None


def _main() -> int:
    content = sys.stdin.buffer.read()
    if sys.platform != "win32":
        import resource

        resource.setrlimit(
            resource.RLIMIT_DATA, (MAX_CHILD_MEMORY_BYTES, MAX_CHILD_MEMORY_BYTES)
        )
    preview = decode_preview(content)
    if preview is None:
        return 1
    sys.stdout.buffer.write(preview)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
