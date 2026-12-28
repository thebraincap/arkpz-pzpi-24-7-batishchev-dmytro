"""Захист персональних даних (GDPR): експорт даних суб'єкта, анонімізація, строки зберігання."""
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import AuditLogEntry, Discrepancy, OrderItem, ScanRecord, TelemetryRecord, User
from app.services.data_exchange import _plain


def personal_data(session: Session, user: User) -> dict[str, Any]:
    """Збирає всі персональні дані користувача (право на доступ і перенесення, ст. 15, 20 GDPR)."""
    def rows(objects, fields):
        return [{f: _plain(getattr(o, f)) for f in fields} for o in objects]

    return {
        "profile": {f: _plain(getattr(user, f)) for f in
                    ("id", "email", "full_name", "role", "locale", "time_zone", "unit_system", "is_active",
                     "created_at", "updated_at")},
        "audit_log": rows(session.scalars(select(AuditLogEntry).where(AuditLogEntry.user_id == user.id)
                                          .order_by(AuditLogEntry.id)),
                          ("id", "action", "entity", "entity_id", "created_at")),
        "confirmations": rows(session.scalars(select(OrderItem).where(OrderItem.confirmed_by_id == user.id)),
                              ("id", "order_id", "confirmed_quantity", "confirmed_at")),
        "scans": rows(session.scalars(select(ScanRecord).where(ScanRecord.user_id == user.id)),
                      ("id", "scanned_code", "matched", "created_at")),
        "discrepancies": rows(session.scalars(select(Discrepancy).where(Discrepancy.reported_by_id == user.id)),
                              ("id", "order_item_id", "kind", "comment", "created_at")),
        "exported_at": datetime.now(timezone.utc).isoformat(),
    }


def anonymize_user(session: Session, user: User) -> User:
    """Анонімізує обліковий запис (право на забуття, ст. 17): ПІБ і e-mail замінюються, вхід блокується.

    Записи операцій зберігаються для цілісності обліку, але більше не ідентифікують особу.
    """
    user.email = f"deleted-user-{user.id}@anonymized.example.com"
    user.full_name = "Anonymized user"
    user.password_hash = "!"
    user.is_active = False
    session.query(Discrepancy).filter(Discrepancy.reported_by_id == user.id).update({"comment": None})
    session.commit()
    session.refresh(user)
    return user


def purge_telemetry(session: Session, retention_days: int) -> int:
    """Видаляє телеметрію, старшу за строк зберігання (принцип мінімізації даних)."""
    threshold = datetime.now(timezone.utc) - timedelta(days=retention_days)
    result = session.execute(delete(TelemetryRecord).where(TelemetryRecord.recorded_at < threshold))
    session.commit()
    return result.rowcount or 0
