"""Схеми автентифікації."""
from pydantic import BaseModel, EmailStr, Field, field_validator

from app.schemas.common import validate_time_zone


class RegisterRequest(BaseModel):
    """Дані для реєстрації нового користувача."""

    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=2, max_length=120)
    locale: str = Field(default="uk", pattern="^(uk|en)$")
    time_zone: str = Field(default="Europe/Kyiv", max_length=64)

    _check_tz = field_validator("time_zone")(validate_time_zone)


class LoginRequest(BaseModel):
    """Облікові дані для входу."""

    email: EmailStr
    password: str


class RefreshRequest(BaseModel):
    """Токен оновлення для отримання нової пари токенів."""

    refresh_token: str


class TokenPair(BaseModel):
    """Пара токенів доступу та оновлення."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
