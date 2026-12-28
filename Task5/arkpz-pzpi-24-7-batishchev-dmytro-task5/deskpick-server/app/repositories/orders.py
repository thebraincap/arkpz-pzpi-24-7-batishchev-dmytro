"""Репозиторій замовлень."""
from sqlalchemy import select

from app.core.errors import AppError, NotFoundError
from app.models import Order, OrderItem, Product, User, Warehouse
from app.models.enums import OrderStatus
from app.repositories.base import Repository
from app.schemas.order import OrderCreate, OrderItemIn

# Статуси, у яких замовлення ще можна скасувати.
CANCELLABLE = frozenset({OrderStatus.NEW, OrderStatus.AWAITING_STOCK, OrderStatus.QUEUED})


class OrderRepository(Repository[Order]):
    """Доступ до даних замовлень."""

    model = Order
    entity_name = "Order"
    sortable_fields = {"created_at": Order.created_at, "priority": Order.priority,
                       "deadline_at": Order.deadline_at, "status": Order.status,
                       "priority_score": Order.priority_score}

    def create(self, data: OrderCreate, author: User) -> Order:
        """Створює замовлення у статусі «нове» після перевірки складу і товарів."""
        if self.session.get(Warehouse, data.warehouse_id) is None:
            raise NotFoundError("Warehouse", data.warehouse_id)
        order = Order(**data.model_dump(exclude={"items"}), created_by_id=author.id)
        order.items = self._build_items(data.items)
        return self.add(order)

    def update_order(self, order: Order, changes: dict) -> Order:
        """Змінює замовлення; дозволено лише для статусу «нове»."""
        self._ensure_editable(order)
        items = changes.pop("items", None)
        if items is not None:
            new_items = self._build_items([OrderItemIn(**item) for item in items])
            # Спочатку видаляємо старі позиції, щоб не порушити унікальність (order_id, product_id).
            order.items.clear()
            self.session.flush()
            order.items.extend(new_items)
        return self.update(order, changes)

    def cancel(self, order: Order) -> Order:
        """Скасовує замовлення, якщо воно ще не почало виконуватися."""
        if order.status not in CANCELLABLE:
            raise AppError("order_not_editable", status=order.status.value)
        return self.update(order, {"status": OrderStatus.CANCELLED})

    def delete_order(self, order: Order) -> None:
        """Видаляє нове або скасоване замовлення."""
        if order.status not in {OrderStatus.NEW, OrderStatus.CANCELLED}:
            raise AppError("order_not_editable", status=order.status.value)
        self.delete(order)

    def _build_items(self, items: list[OrderItemIn]) -> list[OrderItem]:
        """Перевіряє позиції (існування товару, відсутність дублікатів) і створює об'єкти."""
        if not items:
            raise AppError("order_empty")
        product_ids = [item.product_id for item in items]
        duplicates = {pid for pid in product_ids if product_ids.count(pid) > 1}
        if duplicates:
            raise AppError("duplicate_order_item", product_id=min(duplicates))
        existing = set(self.session.scalars(select(Product.id).where(Product.id.in_(product_ids))))
        missing = [pid for pid in product_ids if pid not in existing]
        if missing:
            raise NotFoundError("Product", missing[0])
        return [OrderItem(product_id=item.product_id, quantity=item.quantity) for item in items]

    @staticmethod
    def _ensure_editable(order: Order) -> None:
        """Генерує помилку, якщо замовлення вже не в статусі «нове»."""
        if order.status != OrderStatus.NEW:
            raise AppError("order_not_editable", status=order.status.value)
