"""Схеми сканувань, підтвердження комплектації та розбіжностей."""
from datetime import datetime

from pydantic import BaseModel, Field

from app.models.enums import DiscrepancyKind, DiscrepancyStatus, ScanSource
from app.schemas.common import ORMModel
from app.schemas.product import StockRead
from app.schemas.warehouse import CellRead


class ScanRead(ORMModel):
    """Збережене сканування."""

    id: int
    source: ScanSource
    robot_id: int | None
    user_id: int | None
    task_id: int | None
    cell_id: int | None
    scanned_code: str
    matched: bool
    distance_mm: float | None
    has_image: bool = False
    created_at: datetime


class ScannedLocation(BaseModel):
    """Відповідь на сканування мітки мобільним застосунком: комірка та її вміст."""

    scan_id: int
    cell: CellRead
    stock: StockRead | None


class PickConfirm(BaseModel):
    """Підтвердження фізичної комплектації позиції."""

    quantity: int = Field(ge=0, le=1000)


class OrderItemConfirmed(ORMModel):
    """Позиція після підтвердження."""

    id: int
    order_id: int
    product_id: int
    quantity: int
    picked_quantity: int
    confirmed_quantity: int | None
    confirmed_by_id: int | None
    confirmed_at: datetime | None


class DiscrepancyRead(ORMModel):
    """Розбіжність комплектації."""

    id: int
    order_item_id: int
    reported_by_id: int | None
    kind: DiscrepancyKind
    expected_quantity: int
    actual_quantity: int | None
    comment: str | None
    has_photo: bool = False
    status: DiscrepancyStatus
    resolution: str | None
    resolved_at: datetime | None
    created_at: datetime


class DiscrepancyResolve(BaseModel):
    """Закриття розбіжності менеджером."""

    resolution: str = Field(min_length=2, max_length=500)
