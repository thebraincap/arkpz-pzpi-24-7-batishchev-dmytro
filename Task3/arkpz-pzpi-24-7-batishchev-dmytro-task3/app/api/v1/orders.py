"""Маршрути замовлень."""
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import CurrentUser, DbSession, Locale, ManagerUser, PageParams
from app.models import Order
from app.models.enums import OrderStatus
from app.repositories.audit import write_audit
from app.repositories.orders import OrderRepository
from app.repositories.tasks import TaskRepository
from app.schemas.common import Page
from app.schemas.order import OrderCreate, OrderRead, OrderUpdate

router = APIRouter(prefix="/orders", tags=["Orders"])


@router.post("", response_model=OrderRead, status_code=status.HTTP_201_CREATED, summary="Створення замовлення")
def create_order(data: OrderCreate, user: CurrentUser, db: DbSession) -> Order:
    """Створює замовлення зі списком позицій у статусі «new»."""
    order = OrderRepository(db).create(data, user)
    write_audit(db, user, "create", "order", order.id)
    return order


@router.get("", response_model=Page[OrderRead], summary="Список замовлень")
def list_orders(user: CurrentUser, db: DbSession, locale: Locale, page: PageParams,
                warehouse_id: Annotated[int | None, Query()] = None,
                order_status: Annotated[OrderStatus | None, Query(alias="status")] = None) -> Page[OrderRead]:
    """Повертає замовлення з фільтрами за складом і статусом."""
    filters = []
    if warehouse_id:
        filters.append(Order.warehouse_id == warehouse_id)
    if order_status:
        filters.append(Order.status == order_status)
    items, total = OrderRepository(db, locale).list(filters=filters, sort=page.sort,
                                                    limit=page.limit, offset=page.offset)
    return Page(items=items, total=total, limit=page.limit, offset=page.offset)


@router.get("/{order_id}", response_model=OrderRead, summary="Замовлення")
def get_order(order_id: int, user: CurrentUser, db: DbSession) -> Order:
    """Повертає замовлення разом із позиціями."""
    return OrderRepository(db).get(order_id)


@router.patch("/{order_id}", response_model=OrderRead, summary="Зміна замовлення")
def update_order(order_id: int, data: OrderUpdate, user: CurrentUser, db: DbSession) -> Order:
    """Змінює пріоритет, термін або позиції нового замовлення."""
    repo = OrderRepository(db)
    order = repo.update_order(repo.get(order_id), data.model_dump(exclude_unset=True))
    write_audit(db, user, "update", "order", order_id)
    return order


@router.post("/{order_id}/cancel", response_model=OrderRead, summary="Скасування замовлення")
def cancel_order(order_id: int, user: CurrentUser, db: DbSession) -> Order:
    """Скасовує замовлення, яке ще не почало виконуватися."""
    repo = OrderRepository(db)
    order = repo.get(order_id)
    TaskRepository(db).cancel_active_for_order(order)
    order = repo.cancel(order)
    write_audit(db, user, "cancel", "order", order_id)
    return order


@router.delete("/{order_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Видалення замовлення")
def delete_order(order_id: int, user: ManagerUser, db: DbSession) -> None:
    """Видаляє нове або скасоване замовлення."""
    repo = OrderRepository(db)
    repo.delete_order(repo.get(order_id))
    write_audit(db, user, "delete", "order", order_id)
