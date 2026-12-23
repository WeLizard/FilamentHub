import struct
import zlib
from io import BytesIO

import pytest
from PIL import Image

from app.services.file_service import (
    MAX_BRAND_LOGO_EDGE,
    MAX_BRAND_LOGO_OUTPUT_BYTES,
    normalize_avatar_upload,
    normalize_brand_logo_upload,
    normalize_wiki_image_upload,
)


def test_brand_logo_is_resized_and_bounded_before_storage():
    source = BytesIO()
    Image.new("RGBA", (3000, 1200), (120, 40, 210, 180)).save(source, "PNG")

    normalized, extension = normalize_brand_logo_upload(source.getvalue(), ".png")

    assert extension == ".webp"
    assert len(normalized) <= MAX_BRAND_LOGO_OUTPUT_BYTES
    with Image.open(BytesIO(normalized)) as image:
        assert image.format == "WEBP"
        assert max(image.size) == MAX_BRAND_LOGO_EDGE
        assert image.width / image.height == pytest.approx(2.5, rel=0.01)


def _photo(image_format: str, **options) -> bytes:
    """Red on the left, blue on the right."""
    image = Image.new("RGB", (64, 32), "blue")
    image.paste("red", (0, 0, 32, 32))
    output = BytesIO()
    image.save(output, image_format, **options)
    return output.getvalue()


def _png_with(chunk_type: bytes, body: bytes) -> bytes:
    source = _photo("PNG")
    chunk = struct.pack(">I", len(body)) + chunk_type + body
    chunk += struct.pack(">I", zlib.crc32(chunk_type + body))
    return source[:33] + chunk + source[33:]


def _jpeg_with(blocks: list[bytes]) -> bytes:
    source = _photo("JPEG")
    segments = b"".join(
        b"\xff\xe1" + struct.pack(">H", 2 + len(block)) + block for block in blocks
    )
    return source[:2] + segments + source[2:]


def _greedy_exif(tags: int, size: int) -> bytes:
    """Many tags that all claim the same bytes: parsing it costs tags * size."""
    offset = 8 + 2 + 12 * tags + 4
    entries = b"".join(
        struct.pack(">HHLL", 1000 + index, 7, size, offset) for index in range(tags)
    )
    head = b"MM\x00*" + struct.pack(">LH", 8, tags)
    return head + entries + bytes(4) + bytes(size)


GREEDY = _greedy_exif(20_000, 900_000)
EXIF = b"Exif\x00\x00"


@pytest.mark.parametrize(
    ("content", "extension"),
    [
        (_png_with(b"eXIf", EXIF * 300_000), ".png"),
        (_png_with(b"eXIf", GREEDY), ".png"),
        (_png_with(b"zTXt", b"exif\0\0" + zlib.compress(EXIF * 100_000)), ".png"),
        (_jpeg_with([EXIF + b"\0"] * 150_000), ".jpg"),
        (
            _jpeg_with(
                [EXIF + GREEDY[start : start + 65_000] for start in range(0, len(GREEDY), 65_000)]
            ),
            ".jpg",
        ),
        (_photo("WEBP", exif=GREEDY), ".webp"),
    ],
    ids=["png-repeat", "png-greedy", "png-text", "jpeg-split", "jpeg-greedy", "webp-greedy"],
)
def test_photo_metadata_cannot_exhaust_the_server(monkeypatch, content: bytes, extension: str):
    """A 2 MB avatar once held a worker for minutes or asked for gigabytes."""

    def refuse(*_args, **_kwargs):
        raise AssertionError("Pillow must never parse the metadata of an upload")

    monkeypatch.setattr(Image.Exif, "load", refuse)

    normalized, _ = normalize_avatar_upload(content, extension)

    with Image.open(BytesIO(normalized)) as avatar:
        assert avatar.size == (256, 256)


@pytest.mark.parametrize(
    ("image_format", "extension"), [("JPEG", ".jpg"), ("PNG", ".png"), ("WEBP", ".webp")]
)
@pytest.mark.parametrize("orientation", range(1, 9))
def test_phone_photo_is_turned_the_way_it_was_taken(
    image_format: str, extension: str, orientation: int
):
    exif = Image.Exif()
    exif[0x010F] = "Phone maker"
    exif[0x0112] = orientation
    source = _photo(image_format, exif=exif.tobytes())

    normalized, width, height = normalize_wiki_image_upload(source, extension)

    assert (width, height) == ((64, 32) if orientation < 5 else (32, 64))
    red_edge = {1: "left", 2: "right", 3: "right", 4: "left"}.get(
        orientation, "top" if orientation in (5, 6) else "bottom"
    )
    probe = {
        "left": (4, height // 2),
        "right": (width - 5, height // 2),
        "top": (width // 2, 4),
        "bottom": (width // 2, height - 5),
    }[red_edge]
    with Image.open(BytesIO(normalized)) as image:
        red, _, blue = image.convert("RGB").getpixel(probe)
    assert red > 200 and blue < 60
