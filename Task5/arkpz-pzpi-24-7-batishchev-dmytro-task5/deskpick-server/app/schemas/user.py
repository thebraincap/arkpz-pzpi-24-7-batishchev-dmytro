"""Схеми користувачів."""
from datetime import datetime

from pydantic import EmailStr, Field, field_validator

from app.models.enums import UnitSystem, UserRole
from app.schemas.common import BaseModel, ORMModel, validate_time_zone


class UserRead(ORMModel):
    """Публічне представлення користувача (без хеша пароля)."""

    id: int
    email: EmailStr
    full_name: str
    role: UserRole
    locale: str
    time_zone: str
    unit_system: UnitSystem
    is_active: bool
    created_at: datetime


class ProfileUpdate(BaseModel):
    """Зміни, які користувач може внести у власний профіль."""

    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    locale: str | None = Field(default=None, pattern="^(uk|en)$")
    time_zone: str | None = None
    unit_system: UnitSystem | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)

    _check_tz = field_validator("time_zone")(validate_time_zone)


class UserAdminUpdate(ProfileUpdate):
    """Зміни, доступні адміністратору."""

    role: UserRole | None = None
    is_active: bool | None = None
