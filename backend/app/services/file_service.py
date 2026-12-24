"""Validation and normalization helpers for uploaded files."""

import base64
import json
import logging
import re
import shutil
import uuid
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from fastapi import HTTPException, UploadFile, status
from PIL import Image, UnidentifiedImageError
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.errors import (
    ERR_FILE_CONTENT_MISMATCH,
    ERR_FILE_EXT_NOT_ALLOWED,
    ERR_FILE_SAVE_FAILED,
    ERR_FILE_SIZE_EXCEEDED,
    ERR_INVALID_FILE_PATH,
    ERR_MAX_FILES_EXCEEDED,
    raise_error,
)

if TYPE_CHECKING:
    from app.services.brand_logo_assets import PreparedLogo

logger = logging.getLogger(__name__)

IMAGE_FORMATS_BY_EXTENSION = {
    ".png": "PNG",
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".bmp": "BMP",
    ".webp": "WEBP",
}
MAX_AVATAR_SOURCE_PIXELS = 25_000_000
MAX_BRAND_LOGO_SOURCE_PIXELS = 25_000_000
MAX_BRAND_LOGO_EDGE = 1024
MAX_BRAND_LOGO_OUTPUT_BYTES = 512 * 1024
MAX_BRAND_LOGO_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_WIKI_IMAGE_SOURCE_PIXELS = 25_000_000
MAX_WIKI_IMAGE_EDGE = 2400
MAX_WIKI_IMAGE_OUTPUT_BYTES = 2 * 1024 * 1024
AVATAR_ALLOWED_EXTENSIONS = frozenset(IMAGE_FORMATS_BY_EXTENSION)
BRAND_LOGO_ALLOWED_EXTENSIONS = frozenset(IMAGE_FORMATS_BY_EXTENSION)
WIKI_IMAGE_ALLOWED_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp"})
EXIF_MARKER = b"Exif\x00\x00"
EXIF_ORIENTATION_TAG = 0x0112
XMP_ORIENTATION = re.compile(rb'tiff:Orientation(?:="|>)([1-8])')
TRANSPOSE_BY_ORIENTATION = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}


def _exif_orientation(block: bytes) -> int | None:
    """Read the orientation tag out of a photo's Exif block and nothing else.

    Pillow parses the whole block: repeated markers cost it quadratic time, and
    tags that all point at the same bytes make a 400 KB file take 600 MB.
    """
    start = len(EXIF_MARKER) if block.startswith(EXIF_MARKER) else 0
    order: Literal["little", "big"] | None = {b"II*\x00": "little", b"MM\x00*": "big"}.get(
        block[start : start + 4]
    )
    if order is None:
        return None

    def number(position: int, size: int) -> int:
        return int.from_bytes(block[position : position + size], order)

    directory = start + number(start + 4, 4)
    for index in range(number(directory, 2)):
        entry = directory + 2 + 12 * index
        if entry + 12 > len(block):
            return None
        if number(entry, 2) == EXIF_ORIENTATION_TAG:
            return number(entry + 8, 2)
    return None


def _upright(image: Image.Image, exif: bytes | None) -> Image.Image:
    """Return a copy turned the way the camera was held."""
    if exif is None:
        embedded = image.info.get("exif")
        exif = embedded if isinstance(embedded, bytes) else b""
    orientation = _exif_orientation(exif)
    if orientation is None and isinstance(
        profile := image.info.get("Raw profile type exif"), str
    ):
        orientation = _exif_orientation(bytes.fromhex("".join(profile.split("\n")[3:])))
    if orientation is None:
        xmp = image.info.get("xmp") or image.info.get("XML:com.adobe.xmp") or b""
        if isinstance(xmp, str):
            xmp = xmp.encode("utf-8", "ignore")
        match = XMP_ORIENTATION.search(xmp) if isinstance(xmp, bytes) else None
        orientation = int(match[1]) if match else 1
    method = TRANSPOSE_BY_ORIENTATION.get(orientation)
    return image.copy() if method is None else image.transpose(method)


def _load_validated_raster_image(
    content: bytes,
    file_ext: str,
    *,
    pixel_budget: int,
    context: str,
    reject_animation: bool = False,
) -> Image.Image:
    """Load and validate a raster image before normalization.

    Fails closed on:
    - content/extension mismatch
    - oversized pixel dimensions
    - malformed or truncated image data

    CPU-bound: call it from a worker thread, never from the event loop.
    """
    expected_format = IMAGE_FORMATS_BY_EXTENSION.get(file_ext)
    if expected_format is None:
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_FILE_CONTENT_MISMATCH, {"ext": file_ext})

    exif: bytes | None = None
    if expected_format == "JPEG" and (marker := content.find(EXIF_MARKER)) >= 0:
        # Pillow parses Exif while it opens a JPEG, so blank the markers first.
        exif = content[marker:]
        content = content.replace(EXIF_MARKER, bytes(len(EXIF_MARKER)))

    try:
        # Restrict decoder selection to the format implied by the allow-listed
        # extension. The format check below still fails closed if the payload
        # and extension disagree.
        with Image.open(BytesIO(content), formats=[expected_format]) as image:
            if image.format != expected_format:
                raise_error(
                    status.HTTP_400_BAD_REQUEST, ERR_FILE_CONTENT_MISMATCH, {"ext": file_ext}
                )
            if image.width <= 0 or image.height <= 0:
                raise_error(
                    status.HTTP_400_BAD_REQUEST, ERR_FILE_CONTENT_MISMATCH, {"ext": file_ext}
                )
            if image.width * image.height > pixel_budget:
                raise_error(
                    status.HTTP_400_BAD_REQUEST,
                    ERR_FILE_SIZE_EXCEEDED,
                    {"size_mb": "pixel budget", "max_mb": f"{pixel_budget} pixels"},
                )

            if reject_animation and int(getattr(image, "n_frames", 1)) != 1:
                from app.core.errors import ERR_WIKI_MEDIA_ANIMATED_NOT_ALLOWED

                raise_error(
                    status.HTTP_400_BAD_REQUEST,
                    ERR_WIKI_MEDIA_ANIMATED_NOT_ALLOWED,
                )

            image.load()
            return _upright(image, exif)
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        OSError,
        SyntaxError,
        ValueError,
    ) as exc:
        logger.warning("%s: %s", context, exc)
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_FILE_CONTENT_MISMATCH, {"ext": file_ext})


def get_upload_root_dir() -> Path:
    """Canonical uploads root directory mounted by FastAPI StaticFiles."""
    return Path(__file__).resolve().parents[2] / settings.UPLOAD_DIR


def get_legacy_app_upload_root_dir() -> Path:
    """Legacy uploads root accidentally used by some endpoints."""
    return Path(__file__).resolve().parents[1] / settings.UPLOAD_DIR


def ensure_upload_dir_compatibility() -> None:
    """
    Copy files from the legacy app-local uploads directory into the canonical uploads
    directory if they are missing there.

    This keeps already uploaded files accessible after path fixes without deleting
    anything from the legacy location.
    """
    canonical_dir = get_upload_root_dir()
    canonical_dir.mkdir(parents=True, exist_ok=True)

    legacy_dir = get_legacy_app_upload_root_dir()
    if not legacy_dir.exists():
        return

    try:
        if canonical_dir.resolve() == legacy_dir.resolve():
            return
    except OSError:
        return

    copied_files = 0

    for source_path in legacy_dir.rglob("*"):
        if not source_path.is_file():
            continue

        relative_path = source_path.relative_to(legacy_dir)
        destination_path = canonical_dir / relative_path
        if destination_path.exists():
            continue

        destination_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_path, destination_path)
        copied_files += 1

    if copied_files > 0:
        logger.info(
            "Copied %s legacy upload files from %s to %s",
            copied_files,
            legacy_dir,
            canonical_dir,
        )


def normalize_brand_logo_upload(content: bytes, file_ext: str) -> tuple[bytes, str]:
    """
    Convert raster brand logos to WebP before saving them.

    Raster uploads are validated by actual image format and pixel budget, then
    normalized to WebP. Active formats such as SVG are not accepted here.
    """
    image = _load_validated_raster_image(
        content,
        file_ext,
        pixel_budget=MAX_BRAND_LOGO_SOURCE_PIXELS,
        context="Rejected invalid brand logo upload",
    )
    has_alpha = "A" in image.getbands() or "transparency" in image.info
    converted = image.convert("RGBA" if has_alpha else "RGB")
    if max(converted.size) > MAX_BRAND_LOGO_EDGE:
        converted.thumbnail(
            (MAX_BRAND_LOGO_EDGE, MAX_BRAND_LOGO_EDGE),
            Image.Resampling.LANCZOS,
        )

    encoded = b""
    for quality in (88, 82, 76, 70):
        output = BytesIO()
        converted.save(
            output,
            "WEBP",
            quality=quality,
            method=6,
            exif=b"",
            xmp=b"",
            icc_profile=None,
        )
        encoded = output.getvalue()
        if len(encoded) <= MAX_BRAND_LOGO_OUTPUT_BYTES:
            return encoded, ".webp"

    raise_error(
        status.HTTP_400_BAD_REQUEST,
        ERR_FILE_SIZE_EXCEEDED,
        {
            "size_mb": f"{len(encoded) / (1024 * 1024):.2f}",
            "max_mb": f"{MAX_BRAND_LOGO_OUTPUT_BYTES / (1024 * 1024):.1f}",
        },
    )


async def prepare_brand_logo_upload(file: UploadFile) -> tuple[bytes, str, "PreparedLogo", bytes]:
    """Validate a source without publishing it before the permission recheck."""
    allowed_ext = BRAND_LOGO_ALLOWED_EXTENSIONS
    file_ext = Path(file.filename or "").suffix.lower()
    if file_ext not in allowed_ext:
        raise_error(
            status.HTTP_400_BAD_REQUEST,
            ERR_FILE_EXT_NOT_ALLOWED,
            {"ext": file_ext, "allowed": ", ".join(sorted(allowed_ext))},
        )

    content = await file.read(MAX_BRAND_LOGO_UPLOAD_BYTES + 1)
    return await prepare_brand_logo_bytes(content, file_ext)


async def prepare_brand_logo_bytes(content: bytes, file_ext: str) -> tuple[bytes, str, "PreparedLogo", bytes]:
    """Validate and prepare logo bytes in the isolated image process.

    Returns the stored copy, its extension, the display copy and the original.
    """
    if len(content) > MAX_BRAND_LOGO_UPLOAD_BYTES:
        raise_error(
            status.HTTP_400_BAD_REQUEST,
            ERR_FILE_SIZE_EXCEEDED,
            {"size_mb": f"{len(content) / (1024 * 1024):.2f}", "max_mb": "2"},
        )
    from app.services.brand_logo_assets import PreparedLogo
    from app.services.brand_logo_process import UPLOAD_LOCK_WAIT, LogoProcessingBusy, run_logo_child

    try:
        result = await run_logo_child(
            {'upload': base64.b64encode(content).decode(), 'extension': file_ext},
            get_upload_root_dir(), lock_wait=UPLOAD_LOCK_WAIT,
        )
    except (TimeoutError, LogoProcessingBusy, OSError, ValueError):
        raise_error(status.HTTP_503_SERVICE_UNAVAILABLE, ERR_FILE_SAVE_FAILED)
    if 'error' in result:
        raise HTTPException(status_code=result['status'], detail=result['error'])
    return (
        base64.b64decode(result['normalized'], validate=True), result['extension'],
        PreparedLogo(base64.b64decode(result['webp'], validate=True), result['background']), content,
    )


def _prepare_brand_logo(content: bytes, file_ext: str) -> tuple[bytes, str, "PreparedLogo"]:
    from app.services.brand_logo_assets import prepare_logo

    normalized, stored_ext = normalize_brand_logo_upload(content, file_ext)
    try:
        prepared = prepare_logo(content, file_ext)
    except ValueError:
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_FILE_CONTENT_MISMATCH, {"ext": file_ext})
    return normalized, stored_ext, prepared


def persist_brand_logo(brand_id: int, upload: tuple[bytes, str, "PreparedLogo", bytes]) -> str:
    """Store the compatible source URL and its prepared presentation copy."""
    from app.services.brand_logo_assets import atomic_write, save_logo_display

    content, stored_ext, prepared, original = upload
    root = get_upload_root_dir()
    logo_dir = root / "brand_logos"
    file_name = f"{brand_id}_{uuid.uuid4().hex[:8]}{stored_ext}"
    file_path = (logo_dir / file_name).resolve()

    if file_path.parent != logo_dir.resolve():
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_INVALID_FILE_PATH)

    source_url = f"/uploads/brand_logos/{file_name}"
    atomic_write(file_path, content)
    save_logo_display(source_url, prepared, root=root, original=original)
    return source_url


async def save_brand_logo(file: UploadFile, brand_id: int) -> str:
    upload = await prepare_brand_logo_upload(file)
    return await run_in_threadpool(persist_brand_logo, brand_id, upload)


def normalize_avatar_upload(content: bytes, file_ext: str, size: int = 256) -> tuple[bytes, str]:
    """Center-crop to a square, resize and convert a user avatar to WebP.

    Keeps avatars small and fast to load. Raster uploads are validated by actual
    image format and pixel budget before normalization. Any mismatch is rejected.
    """
    image = _load_validated_raster_image(
        content,
        file_ext,
        pixel_budget=MAX_AVATAR_SOURCE_PIXELS,
        context="Rejected invalid avatar upload",
    )
    has_alpha = "A" in image.getbands() or (image.mode == "P" and "transparency" in image.info)
    converted = image.convert("RGBA" if has_alpha else "RGB")
    width, height = converted.size
    side = min(width, height)
    left = (width - side) // 2
    top = (height - side) // 2
    square = converted.crop((left, top, left + side, top + side))
    resized = square.resize((size, size), Image.LANCZOS)

    output = BytesIO()
    resized.save(output, "WEBP", quality=82, method=6)
    return output.getvalue(), ".webp"


def normalize_wiki_image_upload(
    content: bytes,
    file_ext: str,
) -> tuple[bytes, int, int]:
    """Decode an untrusted raster image and rebuild it as a static WebP.

    Only newly encoded pixels leave this function. Original filenames, EXIF,
    XMP, ICC profiles and any bytes appended to the source are discarded.
    """

    image = _load_validated_raster_image(
        content,
        file_ext,
        pixel_budget=MAX_WIKI_IMAGE_SOURCE_PIXELS,
        context="Rejected invalid Wiki image upload",
        reject_animation=True,
    )
    has_alpha = "A" in image.getbands() or (image.mode == "P" and "transparency" in image.info)
    normalized = image.convert("RGBA" if has_alpha else "RGB")
    if max(normalized.size) > MAX_WIKI_IMAGE_EDGE:
        normalized.thumbnail(
            (MAX_WIKI_IMAGE_EDGE, MAX_WIKI_IMAGE_EDGE),
            Image.Resampling.LANCZOS,
        )

    encoded = b""
    for quality in (84, 78, 72, 66):
        output = BytesIO()
        normalized.save(
            output,
            "WEBP",
            quality=quality,
            method=6,
            exif=b"",
            xmp=b"",
            icc_profile=None,
        )
        encoded = output.getvalue()
        if len(encoded) <= MAX_WIKI_IMAGE_OUTPUT_BYTES:
            return encoded, normalized.width, normalized.height

    raise_error(
        status.HTTP_400_BAD_REQUEST,
        ERR_FILE_SIZE_EXCEEDED,
        {
            "size_mb": f"{len(encoded) / (1024 * 1024):.2f}",
            "max_mb": f"{MAX_WIKI_IMAGE_OUTPUT_BYTES / (1024 * 1024):.0f}",
        },
    )


def get_allowed_extensions() -> list[str]:
    """Получить список разрешенных расширений файлов."""
    return settings.ALLOWED_PROOF_FILE_EXTENSIONS


def validate_file(file: UploadFile) -> None:
    """Валидация загружаемого файла."""
    if not file.filename:
        raise_error(
            status.HTTP_400_BAD_REQUEST,
            ERR_FILE_EXT_NOT_ALLOWED,
            {"ext": "", "allowed": ", ".join(get_allowed_extensions())},
        )

    file_ext = Path(file.filename).suffix.lower()
    if file_ext not in get_allowed_extensions():
        raise_error(
            status.HTTP_400_BAD_REQUEST,
            ERR_FILE_EXT_NOT_ALLOWED,
            {"ext": file_ext, "allowed": ", ".join(get_allowed_extensions())},
        )


# Magic-byte signatures per allowed extension. A missing key means the extension
# has no reliable container signature and is accepted on extension alone.
_FILE_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    ".pdf": (b"%PDF-",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".docx": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),  # ZIP container
    ".doc": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),  # OLE2 compound file
}


def validate_file_signature(file_ext: str, content: bytes) -> None:
    """Проверить, что содержимое файла соответствует расширению (magic bytes)."""
    signatures = _FILE_SIGNATURES.get(file_ext.lower())
    if not signatures:
        return
    if not any(content.startswith(sig) for sig in signatures):
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_FILE_CONTENT_MISMATCH, {"ext": file_ext})


async def save_proof_file(
    file: UploadFile,
    request_id: int,
    user_id: int,
    request_type: str = "brand",  # "brand" или "printer"
    existing_files: list[dict[str, str]] | None = None,  # Существующие файлы для проверки лимита
) -> dict[str, str]:
    """
    Сохранить файл подтверждающего документа для заявки на бренд или принтер.

    Args:
        file: Файл для загрузки
        request_id: ID заявки
        user_id: ID пользователя
        request_type: Тип заявки ("brand" или "printer")
        existing_files: Список существующих файлов для проверки лимита

    Returns:
        Путь к сохраненному файлу относительно корня проекта
    """
    validate_file(file)

    # Получаем оригинальное имя файла
    original_filename = file.filename or "unknown"

    # Проверяем количество файлов
    if existing_files is not None and len(existing_files) >= settings.MAX_FILES_PER_REQUEST:
        raise_error(
            status.HTTP_400_BAD_REQUEST,
            ERR_MAX_FILES_EXCEEDED,
            {"max": settings.MAX_FILES_PER_REQUEST},
        )

    # Читаем содержимое файла
    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    file_content = await file.read(max_bytes + 1)

    # Проверяем размер файла
    if len(file_content) > max_bytes:
        size_mb = (file.size or len(file_content)) / (1024 * 1024)
        raise_error(
            status.HTTP_400_BAD_REQUEST,
            ERR_FILE_SIZE_EXCEEDED,
            {"size_mb": f"{size_mb:.2f}", "max_mb": str(settings.MAX_UPLOAD_SIZE_MB)},
        )

    # Проверяем сигнатуру: расширение должно соответствовать реальному содержимому
    validate_file_signature(Path(original_filename).suffix.lower(), file_content)

    # Определяем директорию в зависимости от типа заявки
    if request_type == "printer":
        folder = "printer_requests"
    else:
        folder = "brand_requests"

    # Создаем директорию для заявки
    # Определяем базовую директорию: из app/services/ поднимаемся на 2 уровня вверх (к backend/)
    base_upload_dir = get_upload_root_dir()
    upload_dir = base_upload_dir / folder / str(request_id)
    upload_dir.mkdir(parents=True, exist_ok=True)

    # Генерируем уникальное имя файла
    file_ext = Path(file.filename).suffix.lower()
    file_name = f"{uuid.uuid4().hex}{file_ext}"
    file_path = (upload_dir / file_name).resolve()

    # Path traversal protection: убеждаемся, что файл остаётся внутри upload_dir
    if not str(file_path).startswith(str(upload_dir.resolve())):
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_INVALID_FILE_PATH)

    # Сохраняем файл (используем уже прочитанное содержимое)
    with open(file_path, "wb") as f:
        f.write(file_content)

    # Проверяем, что файл действительно сохранился
    if not file_path.exists() or file_path.stat().st_size == 0:
        raise_error(status.HTTP_500_INTERNAL_SERVER_ERROR, ERR_FILE_SAVE_FAILED)

    # Возвращаем объект с путем и оригинальным именем
    relative_path = f"{folder}/{request_id}/{file_name}"
    return {
        "path": relative_path,
        "name": original_filename,
    }


def parse_proof_files(proof_files_str: str | None) -> list[dict[str, str]]:
    """
    Парсить JSON строку с файлами.
    Поддерживает как старый формат (массив строк) так и новый (массив объектов).
    Убирает дубликаты по пути файла.
    """
    if not proof_files_str:
        return []
    try:
        parsed = json.loads(proof_files_str)
        # Если это массив строк (старый формат), конвертируем в объекты
        if isinstance(parsed, list):
            result = []
            seen_paths = set()  # Для отслеживания уже добавленных путей
            for item in parsed:
                if isinstance(item, str):
                    # Старый формат: строка с путем
                    if item not in seen_paths:
                        seen_paths.add(item)
                        result.append({"path": item, "name": item.split("/")[-1]})
                elif isinstance(item, dict) and "path" in item:
                    # Новый формат: объект с путем и именем
                    path = item["path"]
                    if path not in seen_paths:
                        seen_paths.add(path)
                        result.append({"path": path, "name": item.get("name", path.split("/")[-1])})
            return result
        return []
    except (json.JSONDecodeError, TypeError):
        return []


def serialize_proof_files(proof_files: list[dict[str, str]] | None) -> str | None:
    """Сериализовать список файлов (объектов с path и name) в JSON строку."""
    if not proof_files:
        return None
    return json.dumps(proof_files)


async def delete_proof_file(file_path: str) -> None:
    """Удалить файл подтверждающего документа."""
    # file_path может быть в формате "brand_requests/123/file.pdf" или объектом
    if isinstance(file_path, dict):
        file_path = file_path.get("path", "")

    # Используем абсолютный путь относительно корня проекта
    base_upload_dir = get_upload_root_dir()
    full_path = (base_upload_dir / file_path).resolve()

    # Path traversal protection
    if not str(full_path).startswith(str(base_upload_dir.resolve())):
        return

    if full_path.exists():
        full_path.unlink()

        # Удаляем пустые директории
        parent_dir = full_path.parent
        if parent_dir.exists() and not any(parent_dir.iterdir()):
            parent_dir.rmdir()


async def delete_proof_files(proof_files_str: str | None) -> None:
    """Удалить все файлы подтверждающих документов заявки."""
    files = parse_proof_files(proof_files_str)
    for file_info in files:
        await delete_proof_file(file_info.get("path", ""))


async def cleanup_old_files(
    cutoff_date: datetime | None = None,
    request_type: str | None = None,  # "brand", "printer" или None (оба)
) -> dict[str, int]:
    """
    Очистить старые файлы из директории uploads.

    Args:
        cutoff_date: Дата, до которой удалять файлы (по умолчанию: CLEANUP_FILES_AFTER_DAYS дней назад)
        request_type: Тип заявки для очистки ("brand", "printer" или None для обоих)

    Returns:
        Словарь с количеством удаленных файлов и освобожденным местом
    """
    if cutoff_date is None:
        cutoff_date = datetime.now() - timedelta(days=settings.CLEANUP_FILES_AFTER_DAYS)

    base_upload_dir = get_upload_root_dir()
    if not base_upload_dir.exists():
        return {"files_deleted": 0, "space_freed_mb": 0}

    folders_to_clean = []
    if request_type is None:
        folders_to_clean = ["brand_requests", "printer_requests"]
    elif request_type in ["brand", "printer"]:
        folders_to_clean = [f"{request_type}_requests"]

    files_deleted = 0
    space_freed_bytes = 0

    for folder_name in folders_to_clean:
        folder_path = base_upload_dir / folder_name
        if not folder_path.exists():
            continue

        # Проходим по всем поддиректориям (request_id)
        for request_dir in folder_path.iterdir():
            if not request_dir.is_dir():
                continue

            # Проходим по всем файлам в директории заявки
            for file_path in request_dir.iterdir():
                if not file_path.is_file():
                    continue

                # Проверяем дату модификации файла
                file_mtime = datetime.fromtimestamp(file_path.stat().st_mtime)
                if file_mtime < cutoff_date:
                    file_size = file_path.stat().st_size
                    file_path.unlink()
                    files_deleted += 1
                    space_freed_bytes += file_size

                    # Удаляем пустые директории
                    if not any(request_dir.iterdir()):
                        request_dir.rmdir()

    space_freed_mb = round(space_freed_bytes / (1024 * 1024), 2)
    return {
        "files_deleted": files_deleted,
        "space_freed_mb": space_freed_mb,
    }
