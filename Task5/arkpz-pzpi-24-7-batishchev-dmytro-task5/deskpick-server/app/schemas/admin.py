"""Схеми функцій адміністрування."""
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel


class BackupRead(BaseModel):
    """Файл резервної копії."""

    name: str
    size_bytes: int
    created_at: datetime
    sha256: str


class BackupCreate(BaseModel):
    """Параметри створення копії."""

    label: str | None = Field(None, pattern=r"^[a-z0-9-]{1,30}$")


class RestoreResult(BaseModel):
    """Результат відновлення."""

    restored_from: str
    safety_backup: str
    rows: dict[str, int]


class ImportResult(BaseModel):
    """Звіт імпорту."""

    created: int
    updated: int
    skipped: int
    dry_run: bool
    errors: list[dict[str, Any]]


class CertificateRead(ORMModel):
    """Сертифікат X.509 зі статусом строку дії."""

    id: int
    name: str
    purpose: str
    subject: str
    issuer: str
    serial_number: str
    fingerprint_sha256: str
    key_algorithm: str
    key_size: int | None
    subject_alt_names: list[str]
    not_before: datetime
    not_after: datetime
    created_at: datetime
    status: str = "valid"
    days_left: int = 0


CertificatePurpose = Literal["server", "client", "ca", "device"]


class AuditEntryRead(ORMModel):
    """Запис журналу аудиту."""

    id: int
    user_id: int | None
    action: str
    entity: str
    entity_id: int | None
    details: dict | None
    created_at: datetime


class SystemStatus(BaseModel):
    """Стан системи для адміністратора."""

    version: str
    database: str
    schema_revision: str | None
    database_size_bytes: int
    tables: dict[str, int]
    backups: int
    last_backup_at: datetime | None
    certificates_expiring: int
    llm_enabled: bool
    llm_configured: bool
    server_time_utc: datetime


class PurgeResult(BaseModel):
    """Результат очищення застарілих даних."""

    deleted_telemetry: int
    retention_days: int
