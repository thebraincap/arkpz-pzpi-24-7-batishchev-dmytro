"""Моделі сканувань місць зберігання та розбіжностей комплектації."""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import DiscrepancyKind, DiscrepancyStatus, ScanSource
from app.models.mixins import TimestampMixin
from app.models.types import enum_column


class ScanRecord(Base):
    """Сканування мітки комірки камерою робота або мобільним застосунком."""

    __tablename__ = "scans"

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[ScanSource] = mapped_column(enum_column(ScanSource))
    robot_id: Mapped[int | None] = mapped_column(ForeignKey("robots.id", ondelete="SET NULL"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    task_id: Mapped[int | None] = mapped_column(ForeignKey("robot_tasks.id", ondelete="SET NULL"))
    cell_id: Mapped[int | None] = mapped_column(ForeignKey("cells.id", ondelete="SET NULL"), index=True)
    scanned_code: Mapped[str] = mapped_column(String(60))
    matched: Mapped[bool] = mapped_column(Boolean)
    distance_mm: Mapped[float | None] = mapped_column(Float)
    image_path: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)

    @property
    def has_image(self) -> bool:
        """Чи збережено зображення для цього сканування."""
        return self.image_path is not None


class Discrepancy(TimestampMixin, Base):
    """Розбіжність, зафіксована під час підтвердження фізичної комплектації (з фото)."""

    __tablename__ = "discrepancies"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_item_id: Mapped[int] = mapped_column(ForeignKey("order_items.id", ondelete="CASCADE"), index=True)
    reported_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    kind: Mapped[DiscrepancyKind] = mapped_column(enum_column(DiscrepancyKind))
    expected_quantity: Mapped[int] = mapped_column(Integer)
    actual_quantity: Mapped[int | None] = mapped_column(Integer)
    comment: Mapped[str | None] = mapped_column(String(500))
    photo_path: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[DiscrepancyStatus] = mapped_column(
        enum_column(DiscrepancyStatus), default=DiscrepancyStatus.OPEN, index=True)
    resolution: Mapped[str | None] = mapped_column(String(500))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def has_photo(self) -> bool:
        """Чи додано фото розбіжності."""
        return self.photo_path is not None
