"""Prepare display copies and resolve them without network or image decoding."""

import hashlib
import json
import math
import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import time

from PIL import Image, ImageChops

from app.services import file_service
from app.services.file_service import (
    MAX_BRAND_LOGO_EDGE,
    MAX_BRAND_LOGO_OUTPUT_BYTES,
    MAX_BRAND_LOGO_SOURCE_PIXELS,
    _load_validated_raster_image,
)

PRIVATE_LOGO_DIR = 'brand_logo_internal'
PUBLIC_LOGO_PREFIX = '/uploads/brand_logos/'
LOCAL_LOGO_PREFIXES = (PUBLIC_LOGO_PREFIX, '/uploads/brands/')
LIGHT_BACKGROUND = '#f6f7f8'
DARK_BACKGROUND = '#202329'
VERSION = 'v3'
# A logo saved as JPEG or with a soft edge has a card whose corners differ by a
# few levels; within this distance they are still one canvas colour.
CANVAS_TOLERANCE = 12
# A source whose every pixel is at least this opaque has no see-through parts,
# so a uniform card around the artwork is its own background, not padding.
CANVAS_MIN_ALPHA = 192
DISPLAY_FILE = re.compile(rf'presentation-{VERSION}-[0-9a-f]{{64}}\.webp\Z')


@dataclass(frozen=True)
class PreparedLogo:
    webp: bytes
    background: str


@dataclass(frozen=True)
class LogoDisplay:
    url: str
    background: str


def _trim(image: Image.Image) -> Image.Image:
    alpha = image.getchannel('A')
    if alpha.getextrema()[0] < 255:
        bounds = alpha.getbbox()
        if bounds is None:
            raise ValueError('The logo is entirely transparent')
        if bounds != (0, 0, image.width, image.height):
            return image.crop(bounds)

    # Crop only rectangular, uniform exterior bands. Preserve every original
    # pixel within the rectangle, including matching white details.
    border = _uniform_corners(image)
    if border is None or border[3] < 255 - CANVAS_TOLERANCE:
        return image
    difference = ImageChops.difference(image, Image.new('RGBA', image.size, border)).split()
    strongest = difference[0]
    for band in difference[1:]:
        strongest = ImageChops.lighter(strongest, band)
    bounds = strongest.point(lambda value: 255 if value > CANVAS_TOLERANCE else 0).getbbox()
    if bounds is None:
        return image
    left, top, right, bottom = bounds
    if max(left, top, image.width - right, image.height - bottom) < 2:
        return image
    return image.crop(bounds)


def _uniform_corners(image: Image.Image):
    """The canvas colour when all four corners share it, up to compression noise."""
    corners = [image.getpixel(point) for point in (
        (0, 0), (0, image.height - 1), (image.width - 1, 0), (image.width - 1, image.height - 1),
    )]
    first = corners[0]
    if any(max(abs(a - b) for a, b in zip(corner, first, strict=False)) > CANVAS_TOLERANCE for corner in corners):
        return None
    return tuple(round(sum(channel) / len(corners)) for channel in zip(*corners, strict=False))


def _linear(channel: int) -> float:
    value = channel / 255
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def _background(image: Image.Image, *, solid_source: bool) -> str:
    sample = image.copy()
    sample.thumbnail((64, 64), Image.Resampling.BOX)
    # Preserve the built-in canvas when the image fills its rectangle, also a
    # slightly translucent card. A source with see-through parts (padding
    # around a badge, cut-out lettering) has no canvas of its own.
    edge = _uniform_corners(sample)
    if edge is not None and solid_source and edge[3] >= CANVAS_MIN_ALPHA:
        r, g, b, _ = edge
        return f'#{r:02x}{g:02x}{b:02x}'
    luminances = sorted(
        0.2126 * _linear(r) + 0.7152 * _linear(g) + 0.0722 * _linear(b)
        for r, g, b, a in sample.get_flattened_data()
        if a >= 96
    )
    if not luminances:
        return LIGHT_BACKGROUND
    count = len(luminances) - 1
    mid = luminances[count // 2]
    dark_contrast = (luminances[math.floor(count * 0.2)] + 0.05) / 0.067
    light_contrast = 0.972 / (luminances[math.floor(count * 0.8)] + 0.05)
    return DARK_BACKGROUND if dark_contrast > light_contrast or mid > 0.75 else LIGHT_BACKGROUND


def prepare_logo(content: bytes, extension: str) -> PreparedLogo:
    image = _load_validated_raster_image(
        content, extension, pixel_budget=MAX_BRAND_LOGO_SOURCE_PIXELS,
        context='Rejected invalid logo source',
    ).convert('RGBA')
    trimmed = _trim(image)
    # A cropped opaque image's exterior pixels belong to the artwork. Use the
    # verified original canvas color instead of matching those newly cut edges.
    solid_source = image.getchannel('A').getextrema()[0] >= CANVAS_MIN_ALPHA
    canvas = _uniform_corners(image)
    # Only a source without see-through parts: a plate with cut-out lettering
    # would hide the letters on a background of its own colour.
    if trimmed.size != image.size and canvas and solid_source:
        r, g, b, _ = canvas
        background = f'#{r:02x}{g:02x}{b:02x}'
    else:
        background = _background(trimmed, solid_source=solid_source)
    trimmed.thumbnail((MAX_BRAND_LOGO_EDGE, MAX_BRAND_LOGO_EDGE), Image.Resampling.LANCZOS)
    for quality in (None, 88, 76):
        output = BytesIO()
        if quality is None:
            trimmed.save(output, 'WEBP', lossless=True, method=4)
        else:
            trimmed.save(output, 'WEBP', quality=quality, method=4)
        if output.tell() <= MAX_BRAND_LOGO_OUTPUT_BYTES:
            return PreparedLogo(output.getvalue(), background)
    raise ValueError('Prepared logo exceeds the output byte budget')


def local_logo_path(source_url: str, root: Path) -> Path | None:
    for prefix in LOCAL_LOGO_PREFIXES:
        if not source_url.startswith(prefix):
            continue
        filename = source_url.removeprefix(prefix)
        parts = filename.split('/')
        if any(part in ('', '.', '..') or not re.fullmatch(r'[A-Za-z0-9_.-]+', part) for part in parts):
            return None
        if not re.search(r'\.(?:png|jpe?g|bmp|webp|svg)\Z', parts[-1], re.IGNORECASE):
            return None
        directory = (root / prefix.removeprefix('/uploads/').rstrip('/')).resolve()
        path = (directory / filename).resolve()
        return path if path.is_relative_to(directory) else None
    return None


def source_key(source_url: str, root: Path) -> str | None:
    if len(source_url) > 4096:
        return None
    identity = [VERSION, source_url]
    if source_url.startswith('/uploads/'):
        path = local_logo_path(source_url, root)
        try:
            if path is None or not path.is_file():
                return None
            stat = path.stat()
            identity.extend([str(stat.st_size), str(stat.st_mtime_ns), str(stat.st_ino)])
        except OSError:
            return None
    return hashlib.sha256('\0'.join(identity).encode()).hexdigest()


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        temporary_path = Path(temporary.name)
        try:
            temporary.write(data)
        except BaseException:
            temporary.close()
            temporary_path.unlink(missing_ok=True)
            raise
    try:
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _record(root: Path, key: str) -> dict:
    try:
        path = root / PRIVATE_LOGO_DIR / 'sources' / f'{key}.json'
        with path.open('rb') as stream:
            parsed = json.loads(stream.read(4096))
        return parsed if isinstance(parsed, dict) else {}
    except (OSError, ValueError):
        return {}


def retry_after(root: Path, key: str) -> float:
    value = _record(root, key).get('next_check')
    return value if isinstance(value, (float, int)) else 0


def retained_logo_path(source_url: str, root: Path) -> Path:
    source_id = hashlib.sha256(source_url.encode()).hexdigest()
    return root / PRIVATE_LOGO_DIR / 'originals' / f'{source_id}.original'


def defer_source(root: Path, key: str, delay: float) -> None:
    record = _record(root, key)
    record['next_check'] = time() + delay
    atomic_write(root / PRIVATE_LOGO_DIR / 'sources' / f'{key}.json', json.dumps(record).encode())


def save_logo_display(
    source_url: str, prepared: PreparedLogo, *, root: Path | None = None,
    expected_key: str | None = None, ttl: float = 86_400, original: bytes | None = None,
) -> LogoDisplay | None:
    root = root if root is not None else file_service.get_upload_root_dir()
    key = source_key(source_url, root)
    if key is None or (expected_key is not None and key != expected_key):
        return None
    checksum = hashlib.sha256(prepared.webp).hexdigest()
    filename = f'presentation-{VERSION}-{checksum}.webp'
    path = root / 'brand_logos' / filename
    if not path.is_file():
        atomic_write(path, prepared.webp)
    if original is not None:
        atomic_write(retained_logo_path(source_url, root), original)
    record = {'file': filename, 'background': prepared.background, 'next_check': time() + ttl}
    atomic_write(root / PRIVATE_LOGO_DIR / 'sources' / f'{key}.json', json.dumps(record).encode())
    return LogoDisplay(PUBLIC_LOGO_PREFIX + filename, prepared.background)


def read_logo_display(source_url: str | None, *, root: Path | None = None) -> LogoDisplay | None:
    if not source_url:
        return None
    root = root if root is not None else file_service.get_upload_root_dir()
    key = source_key(source_url, root)
    if key is None:
        return None
    record = _record(root, key)
    filename = record.get('file')
    background = record.get('background')
    if not isinstance(filename, str) or not DISPLAY_FILE.fullmatch(filename):
        return None
    if not isinstance(background, str) or not re.fullmatch(r'#[\da-f]{6}', background):
        return None
    if not (root / 'brand_logos' / filename).is_file():
        return None
    return LogoDisplay(PUBLIC_LOGO_PREFIX + filename, background)
