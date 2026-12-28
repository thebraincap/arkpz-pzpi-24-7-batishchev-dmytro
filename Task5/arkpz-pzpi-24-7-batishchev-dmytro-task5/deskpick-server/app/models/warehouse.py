"""Моделі складу та комірок зберігання."""
from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.mixins import TimestampMixin


class Warehouse(TimestampMixin, Base):
    """Склад (макет) у вигляді прямокутної сітки комірок."""

    __tablename__ = "warehouses"
    __table_args__ = (
        CheckConstraint("grid_rows > 0 AND grid_columns > 0", name="ck_warehouse_grid_positive"),
        CheckConstraint("cell_pitch_mm > 0", name="ck_warehouse_pitch_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str | None] = mapped_column(String(500))
    time_zone: Mapped[str] = mapped_column(String(64), default="Europe/Kyiv")
    grid_rows: Mapped[int] = mapped_column(Integer)
    grid_columns: Mapped[int] = mapped_column(Integer)
    cell_pitch_mm: Mapped[int] = mapped_column(Integer, default=70)
    packing_x_mm: Mapped[int] = mapped_column(Integer, default=0)
    packing_y_mm: Mapped[int] = mapped_column(Integer, default=0)

    cells: Mapped[list["Cell"]] = relationship(
        back_populates="warehouse", cascade="all, delete-orphan", order_by="Cell.row, Cell.column")


class Cell(TimestampMixin, Base):
    """Комірка зберігання з фізичними координатами центру."""

    __tablename__ = "cells"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "row", "column", name="uq_cell_position"),
        UniqueConstraint("warehouse_id", "code", name="uq_cell_code"),
        CheckConstraint("max_weight_g > 0 AND capacity_units > 0", name="ck_cell_limits_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(10))
    # Вміст QR-мітки місця зберігання, яку сканує мобільний застосунок або камера робота.
    label_code: Mapped[str] = mapped_column(String(40), unique=True)
    row: Mapped[int] = mapped_column(Integer)
    column: Mapped[int] = mapped_column(Integer)
    x_mm: Mapped[int] = mapped_column(Integer)
    y_mm: Mapped[int] = mapped_column(Integer)
    max_weight_g: Mapped[int] = mapped_column(Integer, default=1000)
    capacity_units: Mapped[int] = mapped_column(Integer, default=10)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    warehouse: Mapped[Warehouse] = relationship(back_populates="cells")
    stock: Mapped["StockItem | None"] = relationship(back_populates="cell", uselist=False)
