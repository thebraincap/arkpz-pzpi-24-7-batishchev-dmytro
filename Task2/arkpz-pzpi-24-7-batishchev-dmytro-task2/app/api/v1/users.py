"""Керування користувачами (лише для адміністратора)."""
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import AdminUser, DbSession, Locale, PageParams
from app.core.errors import AppError
from app.models import User
from app.models.enums import UserRole
from app.repositories.audit import write_audit
from app.repositories.users import UserRepository
from app.schemas.common import Page
from app.schemas.user import UserAdminUpdate, UserRead

router = APIRouter(prefix="/users", tags=["Users"])


@router.get("", response_model=Page[UserRead], summary="Список користувачів")
def list_users(admin: AdminUser, db: DbSession, locale: Locale, page: PageParams,
               role: Annotated[UserRole | None, Query()] = None) -> Page[UserRead]:
    """Повертає користувачів з фільтром за роллю, пагінацією та сортуванням."""
    filters = [User.role == role] if role else []
    items, total = UserRepository(db, locale).list(filters=filters, sort=page.sort,
                                                   limit=page.limit, offset=page.offset)
    return Page(items=items, total=total, limit=page.limit, offset=page.offset)


@router.get("/{user_id}", response_model=UserRead, summary="Користувач за ідентифікатором")
def get_user(user_id: int, admin: AdminUser, db: DbSession) -> User:
    """Повертає користувача."""
    return UserRepository(db).get(user_id)


@router.patch("/{user_id}", response_model=UserRead, summary="Зміна користувача")
def update_user(user_id: int, data: UserAdminUpdate, admin: AdminUser, db: DbSession) -> User:
    """Змінює роль, стан активності або інші дані користувача."""
    repo = UserRepository(db)
    changes = data.model_dump(exclude_unset=True)
    user = repo.update_user(repo.get(user_id), changes)
    write_audit(db, admin, "update", "user", user_id, {"fields": sorted(changes)})
    return user


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Видалення користувача")
def delete_user(user_id: int, admin: AdminUser, db: DbSession) -> None:
    """Видаляє обліковий запис і персональні дані користувача (право на забуття, GDPR)."""
    if user_id == admin.id:
        raise AppError("cannot_delete_self")
    repo = UserRepository(db)
    repo.delete(repo.get(user_id))
    write_audit(db, admin, "delete", "user", user_id)
