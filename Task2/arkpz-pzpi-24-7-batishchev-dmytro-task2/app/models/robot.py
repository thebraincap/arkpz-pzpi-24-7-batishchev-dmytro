"""Моделі робота-маніпулятора, його телеметрії, подій безпеки та калібрувань."""
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import CalibrationStatus, RobotEventType, RobotStatus
from app.models.mixins import TimestampMixin
from app.models.types import enum_column


class Robot(TimestampMixin, Base):
    """Малий маніпулятор на базі Raspberry Pi, закріплений за складом.

    Поля workspace_* задають дозволену робочу зону (межі допустимих рухів), яку
    IoT-клієнт перевіряє перед виконанням кожного переміщення.
    """

    __tablename__ = "robots"

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id", ondelete="RESTRICT"), index=True)
    serial_number: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    status: Mapped[RobotStatus] = mapped_column(enum_column(RobotStatus), default=RobotStatus.OFFLINE)
    max_payload_g: Mapped[int] = mapped_column(Integer, default=200)
    max_speed_mm_s: Mapped[int] = mapped_column(Integer, default=100)
    workspace_x_mm: Mapped[int] = mapped_column(Integer, default=450)
    workspace_y_mm: Mapped[int] = mapped_column(Integer, default=350)
    workspace_z_mm: Mapped[int] = mapped_column(Integer, default=120)
    emergency_stopped: Mapped[bool] = mapped_column(Boolean, default=False)
    software_version: Mapped[str | None] = mapped_column(String(20))
    device_key_hash: Mapped[str] = mapped_column(String(64))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    telemetry: Mapped[list["TelemetryRecord"]] = relationship(
        back_populates="robot", cascade="all, delete-orphan", passive_deletes=True)


class TelemetryRecord(Base):
    """Запис телеметрії, надісланий IoT-клієнтом."""

    __tablename__ = "telemetry_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    robot_id: Mapped[int] = mapped_column(ForeignKey("robots.id", ondelete="CASCADE"), index=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    state: Mapped[str] = mapped_column(String(20))
    x_mm: Mapped[float | None] = mapped_column(Float)
    y_mm: Mapped[float | None] = mapped_column(Float)
    z_mm: Mapped[float | None] = mapped_column(Float)
    distance_mm: Mapped[float | None] = mapped_column(Float)
    cpu_temperature_c: Mapped[float | None] = mapped_column(Float)
    error_code: Mapped[str | None] = mapped_column(String(40))
    extra: Mapped[dict | None] = mapped_column(JSON)

    robot: Mapped[Robot] = relationship(back_populates="telemetry")


class RobotEvent(Base):
    """Подія безпеки або руху: апаратна зупинка, порушення зони, кінцевий вимикач тощо."""

    __tablename__ = "robot_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    robot_id: Mapped[int] = mapped_column(ForeignKey("robots.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[RobotEventType] = mapped_column(enum_column(RobotEventType))
    x_mm: Mapped[float | None] = mapped_column(Float)
    y_mm: Mapped[float | None] = mapped_column(Float)
    z_mm: Mapped[float | None] = mapped_column(Float)
    details: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class CalibrationRun(TimestampMixin, Base):
    """Запуск калібрування робота (ініціюється з мобільного або веб-клієнта)."""

    __tablename__ = "calibration_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    robot_id: Mapped[int] = mapped_column(ForeignKey("robots.id", ondelete="CASCADE"), index=True)
    requested_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[CalibrationStatus] = mapped_column(
        enum_column(CalibrationStatus), default=CalibrationStatus.REQUESTED)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[dict | None] = mapped_column(JSON)
