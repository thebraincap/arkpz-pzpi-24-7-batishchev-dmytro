"""Схеми замовлень."""
from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from app.models.enums import OrderStatus
from app.schemas.common import ORMModel


class OrderItemIn(BaseModel):
    """Позиція замовлення у запиті."""

    product_id: int
    quantity: int = Field(gt=0, le=1000)


class OrderCreate(BaseModel):
    """Створення замовлення."""

    warehouse_id: int
    external_ref: str | None = Field(default=None, max_length=60)
    customer_name: str | None = Field(default=None, max_length=120)
    priority: int = Field(default=3, ge=1, le=5)
    deadline_at: datetime | None = None
    items: list[OrderItemIn] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def _deadline_has_timezone(self) -> "OrderCreate":
        """Термін виконання має містити часовий пояс, щоб його можна було привести до UTC."""
        if self.deadline_at is not None and self.deadline_at.tzinfo is None:
            raise ValueError("deadline_at must include a time zone offset")
        return self


class OrderUpdate(BaseModel):
    """Зміна замовлення (дозволена лише в статусі «нове»)."""

    customer_name: str | None = Field(default=None, max_length=120)
    priority: int | None = Field(default=None, ge=1, le=5)
    deadline_at: datetime | None = None
    items: list[OrderItemIn] | None = Field(default=None, min_length=1, max_length=100)


class OrderItemRead(ORMModel):
    """Позиція замовлення у відповіді."""

    id: int
    product_id: int
    quantity: int
    picked_quantity: int


class OrderRead(ORMModel):
    """Представлення замовлення."""

    id: int
    warehouse_id: int
    external_ref: str | None
    customer_name: str | None
    priority: int
    deadline_at: datetime | None
    status: OrderStatus
    priority_score: float | None
    created_by_id: int | None
    created_at: datetime
    queued_at: datetime | None
    completed_at: datetime | None
    items: list[OrderItemRead]
