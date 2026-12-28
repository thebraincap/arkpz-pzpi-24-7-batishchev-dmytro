"""Маршрути автентифікації та профілю користувача."""
from fastapi import APIRouter, status

from app.api.deps import CurrentUser, DbSession
from app.core.errors import AuthError
from app.core.security import ACCESS_TOKEN, REFRESH_TOKEN, create_token, decode_token, verify_password
from app.models import User
from app.repositories.audit import write_audit
from app.repositories.users import UserRepository
from app.schemas.auth import LoginRequest, RefreshRequest, RegisterRequest, TokenPair
from app.schemas.user import ProfileUpdate, UserRead

router = APIRouter(prefix="/auth", tags=["Auth"])


def _issue_tokens(user: User) -> TokenPair:
    """Видає нову пару токенів для користувача."""
    return TokenPair(access_token=create_token(user.id, user.role.value, ACCESS_TOKEN),
                     refresh_token=create_token(user.id, user.role.value, REFRESH_TOKEN))


@router.post("/register", response_model=UserRead, status_code=status.HTTP_201_CREATED,
             summary="Реєстрація користувача")
def register(data: RegisterRequest, db: DbSession) -> User:
    """Створює обліковий запис. Перший користувач системи отримує роль адміністратора."""
    user = UserRepository(db).create(**data.model_dump())
    write_audit(db, user, "register", "user", user.id)
    return user


@router.post("/login", response_model=TokenPair, summary="Вхід до системи")
def login(data: LoginRequest, db: DbSession) -> TokenPair:
    """Перевіряє облікові дані та повертає токени доступу й оновлення."""
    user = UserRepository(db).find_by_email(data.email)
    if user is None or not verify_password(data.password, user.password_hash):
        raise AuthError("invalid_credentials")
    if not user.is_active:
        raise AuthError("user_inactive")
    write_audit(db, user, "login", "user", user.id)
    return _issue_tokens(user)


@router.post("/refresh", response_model=TokenPair, summary="Оновлення токенів")
def refresh(data: RefreshRequest, db: DbSession) -> TokenPair:
    """Обмінює дійсний токен оновлення на нову пару токенів."""
    payload = decode_token(data.refresh_token, REFRESH_TOKEN)
    if payload is None:
        raise AuthError("invalid_token")
    user = db.get(User, int(payload["sub"]))
    if user is None or not user.is_active:
        raise AuthError("user_inactive")
    return _issue_tokens(user)


@router.get("/me", response_model=UserRead, summary="Власний профіль")
def read_profile(user: CurrentUser) -> User:
    """Повертає профіль поточного користувача."""
    return user


@router.patch("/me", response_model=UserRead, summary="Зміна власного профілю")
def update_profile(data: ProfileUpdate, user: CurrentUser, db: DbSession) -> User:
    """Змінює ім'я, мову, часовий пояс, систему одиниць або пароль."""
    changes = data.model_dump(exclude_unset=True)
    updated = UserRepository(db).update_user(user, changes)
    write_audit(db, user, "update_profile", "user", user.id, {"fields": sorted(changes)})
    return updated
