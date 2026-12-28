"""Схеми складів і комірок."""
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import ORMModel, validate_time_zone


class WarehouseBase(BaseModel):
    """Спільні поля складу."""

    name: str = Field(min_length=2, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    time_zone: str = Field(default="Europe/Kyiv", max_length=64)
    cell_pitch_mm: int = Field(default=70, gt=0, le=500)
    packing_x_mm: int = Field(default=0, ge=0)
    packing_y_mm: int = Field(default=0, ge=0)

    _check_tz = field_validator("time_zone")(validate_time_zone)


class WarehouseCreate(WarehouseBase):
    """Створення складу; сітка комірок генерується автоматично."""

    grid_rows: int = Field(gt=0, le=26)
    grid_columns: int = Field(gt=0, le=50)
    default_max_weight_g: int = Field(default=1000, gt=0)
    default_capacity_units: int = Field(default=10, gt=0)


class WarehouseUpdate(BaseModel):
    """Часткове оновлення складу (розмір сітки не змінюється)."""

    name: str | None = Field(default=None, min_length=2, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    time_zone: str | None = Field(default=None, max_length=64)
    packing_x_mm: int | None = Field(default=None, ge=0)
    packing_y_mm: int | None = Field(default=None, ge=0)

    _check_tz = field_validator("time_zone")(validate_time_zone)


class WarehouseRead(WarehouseBase, ORMModel):
    """Представлення складу."""

    id: int
    grid_rows: int
    grid_columns: int
    created_at: datetime


class CellUpdate(BaseModel):
    """Зміна параметрів комірки."""

    max_weight_g: int | None = Field(default=None, gt=0)
    capacity_units: int | None = Field(default=None, gt=0)
    is_active: bool | None = None


class CellRead(ORMModel):
    """Представлення комірки."""

    id: int
    warehouse_id: int
    code: str
    label_code: str
    row: int
    column: int
    x_mm: int
    y_mm: int
    max_weight_g: int
    capacity_units: int
    is_active: bool


class DeviceCellRead(CellRead):
    """Комірка для IoT-клієнта: координати, мітка та параметри товару для перевірки відбору."""

    product_id: int | None = None
    product_sku: str | None = None
    unit_height_mm: int | None = None
    unit_weight_g: float | None = None
    quantity: int = 0

    @classmethod
    def from_cell(cls, cell) -> "DeviceCellRead":
        """Доповнює комірку даними про товар, що в ній зберігається."""
        data = CellRead.model_validate(cell).model_dump()
        stock = cell.stock
        if stock is not None:
            data.update(product_id=stock.product_id, product_sku=stock.product.sku,
                        unit_height_mm=stock.product.height_mm,
                        unit_weight_g=float(stock.product.unit_weight_g), quantity=stock.quantity)
        return cls(**data)
