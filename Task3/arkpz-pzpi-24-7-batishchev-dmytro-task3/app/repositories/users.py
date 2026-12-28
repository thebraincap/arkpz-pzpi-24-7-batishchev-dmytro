"""Репозиторій користувачів."""
from sqlalchemy import func, select

from app.core.security import hash_password
from app.models import User
from app.models.enums import UserRole
from app.repositories.base import Repository


class UserRepository(Repository[User]):
    """Доступ до даних користувачів."""

    model = User
    entity_name = "User"
    sortable_fields = {"email": User.email, "full_name": User.full_name,
                       "role": User.role, "created_at": User.created_at}
    text_fields = frozenset({"email", "full_name"})

    def find_by_email(self, email: str) -> User | None:
        """Шукає користувача за електронною адресою без урахування регістру."""
        return self.session.scalar(select(User).where(func.lower(User.email) == email.lower()))

    def create(self, *, email: str, password: str, full_name: str, locale: str,
               time_zone: str) -> User:
        """Створює користувача. Перший зареєстрований користувач стає адміністратором."""
        self.ensure_unique(func.lower(User.email), email.lower())
        is_first = self.session.scalar(select(func.count(User.id))) == 0
        user = User(email=email.lower(), password_hash=hash_password(password), full_name=full_name,
                    locale=locale, time_zone=time_zone,
                    role=UserRole.ADMIN if is_first else UserRole.OPERATOR)
        return self.add(user)

    def update_user(self, user: User, changes: dict) -> User:
        """Оновлює користувача; новий пароль хешується перед збереженням."""
        password = changes.pop("password", None)
        if password:
            changes["password_hash"] = hash_password(password)
        return self.update(user, changes)
