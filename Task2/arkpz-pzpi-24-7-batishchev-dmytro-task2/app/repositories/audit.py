"""Запис дій користувачів у журнал аудиту."""
from sqlalchemy.orm import Session

from app.models import AuditLogEntry, User


def write_audit(session: Session, user: User | None, action: str, entity: str,
                entity_id: int | None = None, details: dict | None = None) -> None:
    """Додає запис у журнал аудиту та фіксує транзакцію."""
    session.add(AuditLogEntry(user_id=user.id if user else None, action=action, entity=entity,
                              entity_id=entity_id, details=details))
    session.commit()
