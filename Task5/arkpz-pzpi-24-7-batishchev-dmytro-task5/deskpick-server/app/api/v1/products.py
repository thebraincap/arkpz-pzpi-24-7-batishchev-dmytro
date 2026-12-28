"""Маршрути товарів."""
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import CurrentUser, DbSession, Locale, ManagerUser, PageParams
from app.models import Product
from app.repositories.audit import write_audit
from app.repositories.products import ProductRepository
from app.schemas.common import Page
from app.schemas.product import ProductCreate, ProductRead, ProductUpdate

router = APIRouter(prefix="/products", tags=["Products"])


@router.post("", response_model=ProductRead, status_code=status.HTTP_201_CREATED, summary="Створення товару")
def create_product(data: ProductCreate, user: ManagerUser, db: DbSession) -> Product:
    """Додає товар з унікальним SKU, масою одиниці та допуском маси."""
    product = ProductRepository(db).create(data)
    write_audit(db, user, "create", "product", product.id)
    return product


@router.get("", response_model=Page[ProductRead], summary="Список товарів")
def list_products(user: CurrentUser, db: DbSession, locale: Locale, page: PageParams,
                  q: Annotated[str | None, Query(max_length=100, description="Пошук за SKU або назвою")] = None,
                  ) -> Page[ProductRead]:
    """Повертає товари з пошуком, пагінацією та сортуванням."""
    repo = ProductRepository(db, locale)
    items, total = repo.list(filters=repo.search_filter(q), sort=page.sort,
                             limit=page.limit, offset=page.offset)
    return Page(items=items, total=total, limit=page.limit, offset=page.offset)


@router.get("/{product_id}", response_model=ProductRead, summary="Товар")
def get_product(product_id: int, user: CurrentUser, db: DbSession) -> Product:
    """Повертає товар за ідентифікатором."""
    return ProductRepository(db).get(product_id)


@router.patch("/{product_id}", response_model=ProductRead, summary="Зміна товару")
def update_product(product_id: int, data: ProductUpdate, user: ManagerUser, db: DbSession) -> Product:
    """Змінює назву, масу, допуск або габарити товару."""
    repo = ProductRepository(db)
    product = repo.update(repo.get(product_id), data.model_dump(exclude_unset=True))
    write_audit(db, user, "update", "product", product_id)
    return product


@router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Видалення товару")
def delete_product(product_id: int, user: ManagerUser, db: DbSession) -> None:
    """Видаляє товар, якщо він не використовується."""
    repo = ProductRepository(db)
    repo.delete_product(repo.get(product_id))
    write_audit(db, user, "delete", "product", product_id)
