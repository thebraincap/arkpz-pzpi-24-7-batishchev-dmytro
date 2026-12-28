"""Схеми товарів і залишків."""
from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel


class ProductBase(BaseModel):
    """Спільні поля товару. Маса в грамах, розміри в міліметрах (СІ)."""

    sku: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9\-_.]+$")
    name: str = Field(min_length=1, max_length=200)
    unit_weight_g: float = Field(gt=0, le=10000)
    weight_tolerance_pct: float = Field(default=5, ge=0, le=50)
    length_mm: int | None = Field(default=None, gt=0)
    width_mm: int | None = Field(default=None, gt=0)
    height_mm: int | None = Field(default=None, gt=0)


class ProductCreate(ProductBase):
    """Створення товару."""


class ProductUpdate(BaseModel):
    """Часткове оновлення товару."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    unit_weight_g: float | None = Field(default=None, gt=0, le=10000)
    weight_tolerance_pct: float | None = Field(default=None, ge=0, le=50)
    length_mm: int | None = Field(default=None, gt=0)
    width_mm: int | None = Field(default=None, gt=0)
    height_mm: int | None = Field(default=None, gt=0)


class ProductRead(ProductBase, ORMModel):
    """Представлення товару."""

    id: int
    created_at: datetime


class StockSet(BaseModel):
    """Розміщення товару в комірці або зміна кількості."""

    product_id: int
    quantity: int = Field(ge=0)


class StockRead(ORMModel):
    """Залишок у комірці."""

    id: int
    cell_id: int
    product_id: int
    quantity: int
    reserved_quantity: int
    updated_at: datetime


class StockSummary(BaseModel):
    """Сумарний залишок товару на складі."""

    product_id: int
    sku: str
    name: str
    quantity: int
    reserved_quantity: int
    available_quantity: int
    cells: list[str]
