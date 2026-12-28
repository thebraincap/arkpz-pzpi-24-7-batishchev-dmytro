"""Резервне копіювання та відновлення бази даних у форматі стиснутого JSON.

Копія містить усі таблиці в порядку залежностей зовнішніх ключів, тому відновлення
виконується простим послідовним вставлянням. Цілісність файлу перевіряється SHA-256.
"""
import gzip
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import Date, DateTime, Table, insert, select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import Base
from app.core.errors import AppError, NotFoundError

BACKUP_FORMAT = "deskpick-backup"
BACKUP_VERSION = 1
NAME_PATTERN = re.compile(r"^deskpick-\d{8}T\d{6}Z(-[a-z0-9-]{1,30})?\.json\.gz$")


@dataclass
class BackupInfo:
    """Відомості про файл резервної копії."""

    name: str
    size_bytes: int
    created_at: datetime
    sha256: str


def _json_default(value: Any) -> Any:
    """Серіалізує типи, які не підтримує стандартний json."""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"unsupported type {type(value).__name__}")


def _restore_value(table: Table, column: str, value: Any) -> Any:
    """Повертає значенню тип колонки (дати з ISO 8601)."""
    if value is None:
        return None
    column_type = table.c[column].type
    if isinstance(column_type, DateTime) and isinstance(value, str):
        return datetime.fromisoformat(value)
    if isinstance(column_type, Date) and isinstance(value, str):
        return date.fromisoformat(value)
    return value


class BackupService:
    """Створення, перелік, перевірка та відновлення резервних копій."""

    def __init__(self, session: Session, directory: str | None = None) -> None:
        self.session = session
        self.directory = Path(directory or settings.backup_dir)
        self.directory.mkdir(parents=True, exist_ok=True)

    # ---------------------------------------------------------------- створення
    def dump(self) -> dict[str, Any]:
        """Зчитує всі таблиці в словник {таблиця: [рядки]}."""
        tables: dict[str, list[dict[str, Any]]] = {}
        for table in Base.metadata.sorted_tables:
            key = [c for c in table.primary_key.columns]
            rows = self.session.execute(select(table).order_by(*key)).mappings()
            tables[table.name] = [dict(row) for row in rows]
        revision = self.session.execute(text(
            "SELECT version_num FROM alembic_version")).scalar() if self._has_alembic() else None
        return {"format": BACKUP_FORMAT, "version": BACKUP_VERSION,
                "created_at": datetime.now(timezone.utc).isoformat(), "schema_revision": revision,
                "tables": tables}

    def _has_alembic(self) -> bool:
        """Перевіряє наявність таблиці версій Alembic."""
        return bool(self.session.execute(text("SELECT to_regclass('alembic_version')")).scalar())

    def create(self, label: str | None = None) -> BackupInfo:
        """Створює файл резервної копії та видаляє найстаріші понад ліміт."""
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        suffix = f"-{label}" if label else ""
        path = self.directory / f"deskpick-{stamp}{suffix}.json.gz"
        counter = 1
        while path.exists():
            counter += 1
            path = self.directory / f"deskpick-{stamp}{suffix}-{counter}.json.gz"
        payload = json.dumps(self.dump(), ensure_ascii=False, default=_json_default).encode("utf-8")
        path.write_bytes(gzip.compress(payload))
        return self.info(path.name)

    def rotate(self, keep: int) -> list[str]:
        """Залишає keep найновіших копій; повертає імена видалених файлів."""
        removed = []
        for info in self.list()[keep:]:
            (self.directory / info.name).unlink(missing_ok=True)
            removed.append(info.name)
        return removed

    # ---------------------------------------------------------------- читання
    def path(self, name: str) -> Path:
        """Повертає шлях до копії, перевіряючи ім'я (захист від обходу каталогів)."""
        if not NAME_PATTERN.match(name):
            raise AppError("invalid_backup", reason="name")
        path = self.directory / name
        if not path.is_file():
            raise NotFoundError("Backup", name)
        return path

    def info(self, name: str) -> BackupInfo:
        """Розмір, час створення та контрольна сума копії."""
        path = self.path(name)
        data = path.read_bytes()
        created = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        return BackupInfo(name, len(data), created, hashlib.sha256(data).hexdigest())

    def list(self) -> list[BackupInfo]:
        """Перелік копій (найновіші першими)."""
        names = sorted((p.name for p in self.directory.glob("deskpick-*.json.gz")
                        if NAME_PATTERN.match(p.name)), reverse=True)
        return [self.info(name) for name in names]

    def load(self, raw: bytes) -> dict[str, Any]:
        """Розпаковує та перевіряє структуру резервної копії."""
        try:
            data = json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)
        except (OSError, EOFError, ValueError) as error:
            raise AppError("invalid_backup", reason="format") from error
        if not isinstance(data, dict) or data.get("format") != BACKUP_FORMAT:
            raise AppError("invalid_backup", reason="signature")
        if data.get("version") != BACKUP_VERSION:
            raise AppError("invalid_backup", reason="version")
        known = {t.name for t in Base.metadata.sorted_tables}
        if not isinstance(data.get("tables"), dict) or set(data["tables"]) - known:
            raise AppError("invalid_backup", reason="tables")
        return data

    # ---------------------------------------------------------------- відновлення
    def restore(self, data: dict[str, Any]) -> dict[str, int]:
        """Повністю замінює дані БД вмістом копії в одній транзакції; повертає кількість рядків."""
        tables = Base.metadata.sorted_tables
        counts: dict[str, int] = {}
        try:
            names = ", ".join(f'"{t.name}"' for t in tables)
            self.session.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
            for table in tables:
                rows = [{column: _restore_value(table, column, value) for column, value in row.items()
                         if column in table.c}
                        for row in data["tables"].get(table.name, [])]
                if rows:
                    self.session.execute(insert(table), rows)
                counts[table.name] = len(rows)
                self._reset_sequence(table)
            self.session.commit()
        except Exception:
            # Будь-яка помилка – відкат усієї транзакції: дані залишаються в стані до відновлення.
            self.session.rollback()
            raise
        return counts

    def _reset_sequence(self, table: Table) -> None:
        """Синхронізує послідовність ідентифікаторів із максимальним значенням id."""
        if "id" not in table.c or not table.c.id.autoincrement:
            return
        self.session.execute(text(
            f"SELECT setval(pg_get_serial_sequence('{table.name}', 'id'), "
            f"COALESCE((SELECT MAX(id) FROM \"{table.name}\"), 1), "
            f"(SELECT MAX(id) FROM \"{table.name}\") IS NOT NULL)"))
