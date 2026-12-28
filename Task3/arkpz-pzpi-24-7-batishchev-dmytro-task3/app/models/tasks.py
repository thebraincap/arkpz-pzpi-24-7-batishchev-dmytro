"""Моделі роботозавдань та архіву їх виконання (траєкторії, результати)."""
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import ExecutionResult, StepStatus, TaskStatus
from app.models.mixins import TimestampMixin
from app.models.types import enum_column


class RobotTask(TimestampMixin, Base):
    """Роботозавдання: рейс робота з упорядкованими кроками відбору для одного замовлення."""

    __tablename__ = "robot_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id", ondelete="RESTRICT"), index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    robot_id: Mapped[int | None] = mapped_column(ForeignKey("robots.id", ondelete="SET NULL"), index=True)
    status: Mapped[TaskStatus] = mapped_column(enum_column(TaskStatus), default=TaskStatus.PENDING, index=True)
    priority: Mapped[int] = mapped_column(Integer, default=3)
    assigned_manually: Mapped[bool] = mapped_column(Boolean, default=False)
    assigned_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    trip_no: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    trip_count: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    payload_g: Mapped[float | None] = mapped_column(Float)
    planned_distance_mm: Mapped[float | None] = mapped_column(Float)
    planned_duration_s: Mapped[float | None] = mapped_column(Float)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    steps: Mapped[list["TaskStep"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", order_by="TaskStep.sequence_no")
    executions: Mapped[list["TaskExecution"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", order_by="TaskExecution.id")


class TaskStep(Base):
    """Крок завдання: взяти quantity одиниць з комірки й покласти в зону пакування."""

    __tablename__ = "task_steps"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("robot_tasks.id", ondelete="CASCADE"), index=True)
    order_item_id: Mapped[int] = mapped_column(ForeignKey("order_items.id", ondelete="CASCADE"))
    cell_id: Mapped[int] = mapped_column(ForeignKey("cells.id", ondelete="RESTRICT"))
    sequence_no: Mapped[int] = mapped_column(Integer)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[StepStatus] = mapped_column(enum_column(StepStatus), default=StepStatus.PENDING)
    attempts: Mapped[int] = mapped_column(Integer, default=0)

    task: Mapped[RobotTask] = relationship(back_populates="steps")


class TaskExecution(Base):
    """Архівний запис одного виконання завдання роботом.

    Поле explanation заповнюватиметься LLM-поясненням причин нестачі або
    невдалого комплектування (бізнес-логіка ЛР3).
    """

    __tablename__ = "task_executions"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("robot_tasks.id", ondelete="CASCADE"), index=True)
    robot_id: Mapped[int | None] = mapped_column(ForeignKey("robots.id", ondelete="SET NULL"), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[ExecutionResult | None] = mapped_column(enum_column(ExecutionResult))
    picked_units: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(40))
    details: Mapped[dict | None] = mapped_column(JSON)
    explanation: Mapped[str | None] = mapped_column(Text)

    task: Mapped[RobotTask] = relationship(back_populates="executions")
    trajectory: Mapped["TrajectoryRecord | None"] = relationship(
        back_populates="execution", cascade="all, delete-orphan", uselist=False)


class TrajectoryRecord(Base):
    """Траєкторія руху маніпулятора під час виконання: послідовність точок (t, x, y, z)."""

    __tablename__ = "trajectories"

    id: Mapped[int] = mapped_column(primary_key=True)
    execution_id: Mapped[int] = mapped_column(
        ForeignKey("task_executions.id", ondelete="CASCADE"), unique=True)
    points: Mapped[list] = mapped_column(JSON)
    point_count: Mapped[int] = mapped_column(Integer)
    length_mm: Mapped[float] = mapped_column(Float)
    duration_s: Mapped[float] = mapped_column(Float)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    execution: Mapped[TaskExecution] = relationship(back_populates="trajectory")
