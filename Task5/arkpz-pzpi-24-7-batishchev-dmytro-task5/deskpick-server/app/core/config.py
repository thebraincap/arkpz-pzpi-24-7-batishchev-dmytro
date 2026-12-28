"""Налаштування застосунку, що зчитуються зі змінних середовища."""
import os
from dataclasses import dataclass, field


def _env(name: str, default: str) -> str:
    """Повертає значення змінної середовища або значення за замовчуванням."""
    return os.getenv(name, default)


@dataclass(frozen=True)
class Settings:
    """Конфігурація серверної частини DeskPick."""

    app_name: str = "DeskPick API"
    api_prefix: str = "/api/v1"
    database_url: str = field(default_factory=lambda: _env(
        "DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/deskpick"))
    jwt_secret: str = field(default_factory=lambda: _env("JWT_SECRET", "dev-only-secret-change-me-in-production-0123456789"))
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = field(default_factory=lambda: int(_env("ACCESS_TOKEN_MINUTES", "30")))
    refresh_token_days: int = field(default_factory=lambda: int(_env("REFRESH_TOKEN_DAYS", "7")))
    default_locale: str = "uk"
    supported_locales: tuple[str, ...] = ("uk", "en")
    media_dir: str = field(default_factory=lambda: _env("MEDIA_DIR", "media"))
    backup_dir: str = field(default_factory=lambda: _env("BACKUP_DIR", "backups"))
    max_upload_bytes: int = field(default_factory=lambda: int(_env("MAX_UPLOAD_MB", "5")) * 1024 * 1024)
    cors_origins: tuple[str, ...] = field(default_factory=lambda: tuple(
        _env("CORS_ORIGINS", "http://localhost:3000").split(",")))


settings = Settings()
