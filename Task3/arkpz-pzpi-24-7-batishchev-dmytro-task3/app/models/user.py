"""Модель користувача."""
from sqlalchemy import Boolean, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import UnitSystem, UserRole
from app.models.mixins import TimestampMixin
from app.models.types import enum_column


class User(TimestampMixin, Base):
    """Користувач системи (адміністратор, менеджер складу або оператор)."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(120))
    role: Mapped[UserRole] = mapped_column(
        enum_column(UserRole, 20),
        default=UserRole.OPERATOR)
    locale: Mapped[str] = mapped_column(String(5), default="uk")
    time_zone: Mapped[str] = mapped_column(String(64), default="Europe/Kyiv")
    unit_system: Mapped[UnitSystem] = mapped_column(
        enum_column(UnitSystem, 10),
        default=UnitSystem.METRIC)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
