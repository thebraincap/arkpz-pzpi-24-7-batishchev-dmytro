"""Маршрути адміністрування: налаштування, резервні копії, експорт/імпорт, сертифікати, аудит, GDPR."""
import json
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Query, Response, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import ValidationError
from sqlalchemy import func, select, text

from app.api.deps import AdminUser, CurrentUser, DbSession, PageParams
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.database import Base
from app.models import AuditLogEntry, Certificate, User
from app.repositories.audit import write_audit
from app.schemas.admin import (AuditEntryRead, BackupCreate, BackupRead, CertificatePurpose, CertificateRead,
                               ImportResult, PurgeResult, RestoreResult, SystemStatus)
from app.schemas.common import Page
from app.schemas.user import UserRead
from app.services.backup import BackupService
from app.services.certificates import certificate_status, parse_pem
from app.services.data_exchange import (EXPORT_ENTITIES, export_rows, import_products, parse_records, to_csv,
                                        to_json)
from app.services.explanations import llm_available
from app.services.privacy import anonymize_user, personal_data, purge_telemetry
from app.services.settings import SystemSettings, load_settings, save_settings

APP_VERSION = "0.3.0"
MAX_IMPORT_BYTES = 2 * 1024 * 1024

router = APIRouter(prefix="/admin", tags=["Administration"])
privacy_router = APIRouter(tags=["Privacy (GDPR)"])


async def _read_upload(file: UploadFile, limit: int = MAX_IMPORT_BYTES) -> bytes:
    """Зчитує завантажений файл з обмеженням розміру."""
    raw = await file.read(limit + 1)
    if not raw:
        raise AppError("file_missing")
    if len(raw) > limit:
        raise AppError("invalid_import_file", reason=f"file is larger than {limit // 1024} KB")
    return raw


# ---------------------------------------------------------------- налаштування
@router.get("/settings", response_model=SystemSettings, summary="Системні налаштування")
def get_settings(user: AdminUser, db: DbSession) -> SystemSettings:
    """Повертає поточні параметри бізнес-логіки (ваги черги, час кроку, LLM, строки зберігання)."""
    return load_settings(db)


@router.put("/settings", response_model=SystemSettings, summary="Зміна налаштувань")
def put_settings(data: SystemSettings, user: AdminUser, db: DbSession) -> SystemSettings:
    """Зберігає налаштування; сума вагових коефіцієнтів черги повинна дорівнювати 1."""
    previous = load_settings(db).model_dump()
    saved = save_settings(db, data)
    changed = {k: [previous[k], v] for k, v in saved.model_dump().items() if previous[k] != v}
    write_audit(db, user, "update", "settings", None, changed)
    return saved


@router.get("/settings/export", summary="Експорт налаштувань (JSON)")
def export_settings(user: AdminUser, db: DbSession) -> Response:
    """Повертає налаштування як файл JSON для перенесення на інший сервер."""
    body = json.dumps({"format": "deskpick-settings", "version": 1,
                       "settings": load_settings(db).model_dump()}, ensure_ascii=False, indent=2)
    return Response(body.encode("utf-8"), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="deskpick-settings.json"'})


@router.post("/settings/import", response_model=SystemSettings, summary="Імпорт налаштувань (JSON)")
async def import_settings(user: AdminUser, db: DbSession, file: Annotated[UploadFile, File()]) -> SystemSettings:
    """Перевіряє та застосовує налаштування з файлу, створеного експортом."""
    raw = await _read_upload(file)
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
        new_settings = SystemSettings(**payload.get("settings", payload))
    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError, TypeError, ValidationError) as error:
        raise AppError("invalid_import_file", reason=str(error).splitlines()[0]) from error
    saved = save_settings(db, new_settings)
    write_audit(db, user, "import", "settings", None, {"file": file.filename})
    return saved


# ---------------------------------------------------------------- резервні копії
@router.post("/backups", response_model=BackupRead, status_code=status.HTTP_201_CREATED,
             summary="Створення резервної копії")
def create_backup(data: BackupCreate, user: AdminUser, db: DbSession) -> BackupRead:
    """Зберігає всі таблиці у стиснутий JSON і видаляє найстаріші копії понад ліміт."""
    service = BackupService(db)
    info = service.create(data.label)
    service.rotate(load_settings(db).backup_keep)
    write_audit(db, user, "backup", "database", None, {"name": info.name, "sha256": info.sha256})
    return BackupRead(**info.__dict__)


@router.get("/backups", response_model=list[BackupRead], summary="Перелік резервних копій")
def list_backups(user: AdminUser, db: DbSession) -> list[BackupRead]:
    """Повертає копії (найновіші першими) з розміром і контрольною сумою SHA-256."""
    return [BackupRead(**i.__dict__) for i in BackupService(db).list()]


@router.get("/backups/{name}", summary="Завантаження резервної копії")
def download_backup(name: str, user: AdminUser, db: DbSession) -> FileResponse:
    """Віддає файл копії для зберігання поза сервером."""
    path = BackupService(db).path(name)
    write_audit(db, user, "download", "backup", None, {"name": name})
    return FileResponse(path, media_type="application/gzip", filename=name)


@router.delete("/backups/{name}", status_code=status.HTTP_204_NO_CONTENT, summary="Видалення копії")
def delete_backup(name: str, user: AdminUser, db: DbSession) -> None:
    """Видаляє файл резервної копії."""
    BackupService(db).path(name).unlink()
    write_audit(db, user, "delete", "backup", None, {"name": name})


def _restore(db, user: User, raw: bytes, source: str) -> RestoreResult:
    """Спільна логіка відновлення: перевірка, страхувальна копія, заміна даних."""
    service = BackupService(db)
    data = service.load(raw)
    safety = service.create("pre-restore")
    rows = service.restore(data)
    actor = db.get(User, user.id)
    write_audit(db, actor, "restore", "database", None, {"source": source, "safety_backup": safety.name})
    return RestoreResult(restored_from=source, safety_backup=safety.name, rows=rows)


@router.post("/backups/{name}/restore", response_model=RestoreResult, summary="Відновлення з копії")
def restore_backup(name: str, user: AdminUser, db: DbSession,
                   confirm: Annotated[bool, Query(description="Підтвердження заміни всіх даних")] = False
                   ) -> RestoreResult:
    """Замінює всі дані вмістом копії. Перед цим автоматично створюється страхувальна копія."""
    if not confirm:
        raise AppError("restore_not_confirmed")
    return _restore(db, user, BackupService(db).path(name).read_bytes(), name)


@router.post("/backups/upload-restore", response_model=RestoreResult, summary="Відновлення з файлу")
async def upload_restore(user: AdminUser, db: DbSession, file: Annotated[UploadFile, File()],
                         confirm: Annotated[bool, Form()] = False) -> RestoreResult:
    """Відновлює дані з файлу копії, завантаженого з комп'ютера адміністратора."""
    if not confirm:
        raise AppError("restore_not_confirmed")
    raw = await _read_upload(file, limit=100 * 1024 * 1024)
    return _restore(db, user, raw, file.filename or "upload")


# ---------------------------------------------------------------- експорт / імпорт даних
@router.get("/export/{entity}", summary="Експорт даних (JSON/CSV)")
def export_data(entity: str, user: AdminUser, db: DbSession,
                fmt: Annotated[Literal["json", "csv"], Query(alias="format")] = "json",
                delimiter: Annotated[Literal[",", ";"], Query()] = ",") -> Response:
    """Вивантажує сутність (products, stock, cells, orders, executions, audit) у JSON або CSV (UTF-8)."""
    columns, rows = export_rows(db, entity)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    if fmt == "csv":
        body, media = to_csv(columns, rows, delimiter), "text/csv; charset=utf-8"
    else:
        body, media = to_json(entity, rows), "application/json"
    write_audit(db, user, "export", entity, None, {"format": fmt, "rows": len(rows)})
    return Response(body, media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="deskpick-{entity}-{stamp}.{fmt}"'})


@router.get("/export", summary="Перелік сутностей для експорту")
def export_entities(user: AdminUser) -> dict[str, list[str]]:
    """Повертає сутності, доступні для експорту, та їх поля."""
    return {name: columns for name, (_, columns) in EXPORT_ENTITIES.items()}


@router.post("/import/products", response_model=ImportResult, summary="Імпорт товарів (CSV/JSON)")
async def import_products_file(user: AdminUser, db: DbSession, file: Annotated[UploadFile, File()],
                               dry_run: Annotated[bool, Form()] = False) -> ImportResult:
    """Створює або оновлює товари за SKU; помилкові рядки пропускаються з описом причини."""
    records = parse_records(await _read_upload(file), file.filename or "")
    report = import_products(db, records, dry_run)
    if not dry_run:
        write_audit(db, user, "import", "products", None,
                    {"created": report.created, "updated": report.updated, "skipped": report.skipped})
    return ImportResult(**report.__dict__)


# ---------------------------------------------------------------- сертифікати
def _certificate_read(certificate: Certificate, warning_days: int) -> CertificateRead:
    """Доповнює сертифікат обчисленим статусом строку дії."""
    state, days_left = certificate_status(certificate.not_before, certificate.not_after, warning_days)
    return CertificateRead.model_validate(certificate).model_copy(update={"status": state, "days_left": days_left})


@router.post("/certificates", response_model=CertificateRead, status_code=status.HTTP_201_CREATED,
             summary="Завантаження сертифіката")
async def upload_certificate(user: AdminUser, db: DbSession, file: Annotated[UploadFile, File()],
                             name: Annotated[str, Form(min_length=2, max_length=100)],
                             purpose: Annotated[CertificatePurpose, Form()] = "server") -> CertificateRead:
    """Приймає PEM-сертифікат (без закритого ключа), перевіряє його та зберігає атрибути."""
    parsed = parse_pem(await _read_upload(file, limit=64 * 1024))
    if db.scalar(select(Certificate.id).where(Certificate.name == name)) is not None:
        raise ConflictError("already_exists", entity="Certificate", value=name)
    if db.scalar(select(Certificate.id).where(Certificate.fingerprint_sha256 == parsed.fingerprint_sha256)):
        raise ConflictError("already_exists", entity="Certificate", value=parsed.fingerprint_sha256[:16])
    certificate = Certificate(name=name, purpose=purpose, uploaded_by_id=user.id, **parsed.__dict__)
    db.add(certificate)
    db.commit()
    db.refresh(certificate)
    write_audit(db, user, "upload", "certificate", certificate.id, {"subject": parsed.subject})
    return _certificate_read(certificate, load_settings(db).cert_warning_days)


@router.get("/certificates", response_model=list[CertificateRead], summary="Перелік сертифікатів")
def list_certificates(user: AdminUser, db: DbSession) -> list[CertificateRead]:
    """Повертає сертифікати, впорядковані за датою завершення дії (спочатку ті, що спливають)."""
    warning = load_settings(db).cert_warning_days
    return [_certificate_read(c, warning) for c in db.scalars(select(Certificate).order_by(Certificate.not_after))]


@router.get("/certificates/{certificate_id}/pem", summary="Завантаження PEM")
def download_certificate(certificate_id: int, user: AdminUser, db: DbSession) -> Response:
    """Віддає сертифікат у форматі PEM (наприклад, для встановлення на Raspberry Pi)."""
    certificate = db.get(Certificate, certificate_id)
    if certificate is None:
        raise NotFoundError("Certificate", certificate_id)
    return Response(certificate.pem, media_type="application/x-pem-file",
                    headers={"Content-Disposition": f'attachment; filename="{certificate.name}.pem"'})


@router.delete("/certificates/{certificate_id}", status_code=status.HTTP_204_NO_CONTENT,
               summary="Видалення сертифіката")
def delete_certificate(certificate_id: int, user: AdminUser, db: DbSession) -> None:
    """Видаляє сертифікат зі сховища."""
    certificate = db.get(Certificate, certificate_id)
    if certificate is None:
        raise NotFoundError("Certificate", certificate_id)
    db.delete(certificate)
    db.commit()
    write_audit(db, user, "delete", "certificate", certificate_id)


# ---------------------------------------------------------------- аудит і стан системи
@router.get("/audit-log", response_model=Page[AuditEntryRead], summary="Журнал аудиту")
def audit_log(user: AdminUser, db: DbSession, page: PageParams,
              user_id: Annotated[int | None, Query()] = None,
              action: Annotated[str | None, Query(max_length=40)] = None,
              entity: Annotated[str | None, Query(max_length=40)] = None,
              period_from: Annotated[datetime | None, Query(alias="from")] = None,
              period_to: Annotated[datetime | None, Query(alias="to")] = None) -> Page[AuditEntryRead]:
    """Повертає дії користувачів із фільтрами (найновіші першими)."""
    filters = []
    if user_id is not None:
        filters.append(AuditLogEntry.user_id == user_id)
    if action:
        filters.append(AuditLogEntry.action == action)
    if entity:
        filters.append(AuditLogEntry.entity == entity)
    if period_from is not None:
        filters.append(AuditLogEntry.created_at >= period_from)
    if period_to is not None:
        filters.append(AuditLogEntry.created_at < period_to)
    total = db.scalar(select(func.count(AuditLogEntry.id)).where(*filters)) or 0
    items = db.scalars(select(AuditLogEntry).where(*filters).order_by(AuditLogEntry.id.desc())
                       .limit(page.limit).offset(page.offset))
    return Page(items=list(items), total=total, limit=page.limit, offset=page.offset)


@router.get("/system/status", response_model=SystemStatus, summary="Стан системи")
def system_status(user: AdminUser, db: DbSession) -> SystemStatus:
    """Версія, розмір БД, кількість записів у таблицях, копії, сертифікати, стан LLM."""
    config = load_settings(db)
    tables = {t.name: db.scalar(select(func.count()).select_from(t)) or 0 for t in Base.metadata.sorted_tables}
    revision = db.execute(text("SELECT version_num FROM alembic_version")).scalar() \
        if db.execute(text("SELECT to_regclass('alembic_version')")).scalar() else None
    backups = BackupService(db).list()
    expiring = sum(1 for c in db.scalars(select(Certificate))
                   if certificate_status(c.not_before, c.not_after, config.cert_warning_days)[0] != "valid")
    return SystemStatus(
        version=APP_VERSION, database=db.execute(text("SELECT version()")).scalar().split(",")[0],
        schema_revision=revision,
        database_size_bytes=db.execute(text("SELECT pg_database_size(current_database())")).scalar(),
        tables=tables, backups=len(backups), last_backup_at=backups[0].created_at if backups else None,
        certificates_expiring=expiring, llm_enabled=config.llm_enabled, llm_configured=llm_available(config),
        server_time_utc=datetime.now(timezone.utc))


@router.post("/maintenance/purge-telemetry", response_model=PurgeResult, summary="Очищення телеметрії")
def purge(user: AdminUser, db: DbSession) -> PurgeResult:
    """Видаляє телеметрію, старшу за строк зберігання з налаштувань (мінімізація даних)."""
    retention = load_settings(db).telemetry_retention_days
    deleted = purge_telemetry(db, retention)
    write_audit(db, user, "purge", "telemetry", None, {"deleted": deleted, "retention_days": retention})
    return PurgeResult(deleted_telemetry=deleted, retention_days=retention)


# ---------------------------------------------------------------- GDPR
@privacy_router.get("/users/me/personal-data", summary="Експорт власних персональних даних")
def my_personal_data(user: CurrentUser, db: DbSession) -> Response:
    """Повертає всі дані, пов'язані з користувачем, у машиночитному JSON (ст. 15, 20 GDPR)."""
    body = json.dumps(personal_data(db, user), ensure_ascii=False, indent=2)
    write_audit(db, user, "export", "personal_data", user.id)
    return Response(body.encode("utf-8"), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="my-personal-data.json"'})


@router.post("/users/{user_id}/anonymize", response_model=UserRead, summary="Анонімізація користувача")
def anonymize(user_id: int, user: AdminUser, db: DbSession) -> User:
    """Замінює персональні дані користувача знеособленими значеннями та блокує вхід (ст. 17 GDPR)."""
    if user_id == user.id:
        raise AppError("cannot_delete_self")
    target = db.get(User, user_id)
    if target is None:
        raise NotFoundError("User", user_id)
    result = anonymize_user(db, target)
    write_audit(db, user, "anonymize", "user", user_id)
    return result
