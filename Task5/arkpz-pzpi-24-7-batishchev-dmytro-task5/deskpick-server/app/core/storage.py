"""Збереження завантажених зображень (фото розбіжностей, кадри камери робота)."""
import uuid
from pathlib import Path

from fastapi import UploadFile

from app.core.config import settings
from app.core.errors import AppError

ALLOWED_TYPES = {"image/jpeg": ".jpg", "image/png": ".png"}
# Сигнатури файлів: перевіряємо вміст, а не лише заявлений тип.
SIGNATURES = {"image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG\r\n\x1a\n"}


def save_image(upload: UploadFile, category: str) -> str:
    """Перевіряє та зберігає зображення; повертає відносний шлях до файлу."""
    max_mb = settings.max_upload_bytes // (1024 * 1024)
    content_type = upload.content_type or ""
    if content_type not in ALLOWED_TYPES:
        raise AppError("invalid_image", max_mb=max_mb)
    data = upload.file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes or not data.startswith(SIGNATURES[content_type]):
        raise AppError("invalid_image", max_mb=max_mb)
    relative = Path(category) / f"{uuid.uuid4().hex}{ALLOWED_TYPES[content_type]}"
    target = Path(settings.media_dir) / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return relative.as_posix()


def resolve_media(relative: str | None) -> Path:
    """Повертає абсолютний шлях до збереженого файлу або генерує помилку."""
    if not relative:
        raise AppError("file_missing")
    path = (Path(settings.media_dir) / relative).resolve()
    if not path.is_file() or Path(settings.media_dir).resolve() not in path.parents:
        raise AppError("file_missing")
    return path
