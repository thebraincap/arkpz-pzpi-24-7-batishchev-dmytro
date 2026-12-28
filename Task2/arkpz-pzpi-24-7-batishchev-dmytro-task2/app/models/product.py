"""Моделі товару (SKU) та залишку в комірці."""
from sqlalchemy import CheckConstraint, ForeignKey, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.mixins import TimestampMixin


class Product(TimestampMixin, Base):
    """Товар; маса однієї одиниці використовується для контролю відбору."""

    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("unit_weight_g > 0", name="ck_product_weight_positive"),
        CheckConstraint("weight_tolerance_pct >= 0 AND weight_tolerance_pct <= 50",
                        name="ck_product_tolerance_range"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    unit_weight_g: Mapped[float] = mapped_column(Numeric(8, 2))
    weight_tolerance_pct: Mapped[float] = mapped_column(Numeric(4, 1), default=5)
    length_mm: Mapped[int | None] = mapped_column(Integer)
    width_mm: Mapped[int | None] = mapped_column(Integer)
    height_mm: Mapped[int | None] = mapped_column(Integer)


class StockItem(TimestampMixin, Base):
    """Залишок товару в комірці. Одна комірка містить лише один SKU."""

    __tablename__ = "stock_items"
    __table_args__ = (
        CheckConstraint("quantity >= 0", name="ck_stock_quantity_non_negative"),
        CheckConstraint("reserved_quantity >= 0 AND reserved_quantity <= quantity",
                        name="ck_stock_reserved_range"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    cell_id: Mapped[int] = mapped_column(ForeignKey("cells.id", ondelete="CASCADE"), unique=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"), index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=0)
    reserved_quantity: Mapped[int] = mapped_column(Integer, default=0)

    cell: Mapped["Cell"] = relationship(back_populates="stock")
    product: Mapped[Product] = relationship()
