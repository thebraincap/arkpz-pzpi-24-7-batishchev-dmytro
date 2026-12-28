"""Хешування паролів (Argon2) та робота з JWT-токенами."""
import secrets
from datetime import datetime, timedelta, timezone
from hashlib import sha256

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError

from app.core.config import settings

_hasher = PasswordHasher()

ACCESS_TOKEN = "access"
REFRESH_TOKEN = "refresh"


def hash_password(password: str) -> str:
    """Повертає хеш пароля за алгоритмом Argon2id."""
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Перевіряє, чи відповідає пароль збереженому хешу."""
    try:
        return _hasher.verify(password_hash, password)
    except VerificationError:
        return False


def create_token(user_id: int, role: str, token_type: str) -> str:
    """Створює підписаний JWT-токен доступу або оновлення."""
    now = datetime.now(timezone.utc)
    lifetime = (timedelta(minutes=settings.access_token_minutes)
                if token_type == ACCESS_TOKEN
                else timedelta(days=settings.refresh_token_days))
    payload = {"sub": str(user_id), "role": role, "type": token_type,
               "iat": now, "exp": now + lifetime}
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_token(token: str, expected_type: str) -> dict | None:
    """Декодує токен; повертає None, якщо токен недійсний або іншого типу."""
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError:
        return None
    return payload if payload.get("type") == expected_type else None


def generate_device_key() -> str:
    """Генерує випадковий ключ пристрою (показується лише один раз)."""
    return secrets.token_urlsafe(32)


def hash_device_key(device_key: str) -> str:
    """Повертає SHA-256 від ключа пристрою для зберігання в БД."""
    return sha256(device_key.encode("utf-8")).hexdigest()
