"""Залежності FastAPI: сесія БД, мова запиту, поточний користувач і перевірка ролей."""
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Header, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import AuthError, PermissionDeniedError
from app.core.i18n import resolve_locale
from app.core.security import ACCESS_TOKEN, decode_token
from app.models import Robot, User
from app.models.enums import UserRole
from app.repositories.robots import RobotRepository

_bearer = HTTPBearer(auto_error=False)

DbSession = Annotated[Session, Depends(get_db)]


def get_locale(accept_language: Annotated[str | None, Header()] = None) -> str:
    """Повертає мову відповіді з заголовка Accept-Language."""
    return resolve_locale(accept_language)


Locale = Annotated[str, Depends(get_locale)]


def get_current_user(db: DbSession,
                     credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]) -> User:
    """Повертає автентифікованого користувача за токеном доступу Bearer."""
    if credentials is None:
        raise AuthError("not_authenticated")
    payload = decode_token(credentials.credentials, ACCESS_TOKEN)
    if payload is None:
        raise AuthError("invalid_token")
    user = db.get(User, int(payload["sub"]))
    if user is None or not user.is_active:
        raise AuthError("user_inactive")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*roles: UserRole) -> Callable[[User], User]:
    """Створює залежність, яка пропускає лише користувачів із зазначеними ролями."""

    def checker(user: CurrentUser) -> User:
        if user.role not in roles:
            raise PermissionDeniedError()
        return user

    return checker


AdminUser = Annotated[User, Depends(require_roles(UserRole.ADMIN))]
ManagerUser = Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.MANAGER))]


def get_current_robot(db: DbSession, x_device_key: Annotated[str | None, Header()] = None) -> Robot:
    """Автентифікує IoT-клієнт за ключем пристрою з заголовка X-Device-Key."""
    if not x_device_key:
        raise AuthError("invalid_device_key")
    robot = RobotRepository(db).find_by_device_key(x_device_key)
    if robot is None:
        raise AuthError("invalid_device_key")
    return robot


CurrentRobot = Annotated[Robot, Depends(get_current_robot)]


class Pagination:
    """Параметри пагінації та сортування списків."""

    def __init__(self, limit: Annotated[int, Query(ge=1, le=200)] = 50,
                 offset: Annotated[int, Query(ge=0)] = 0,
                 sort: Annotated[str | None, Query(max_length=40,
                                                   description="Поле сортування; «-» – за спаданням")] = None):
        self.limit = limit
        self.offset = offset
        self.sort = sort


PageParams = Annotated[Pagination, Depends()]
