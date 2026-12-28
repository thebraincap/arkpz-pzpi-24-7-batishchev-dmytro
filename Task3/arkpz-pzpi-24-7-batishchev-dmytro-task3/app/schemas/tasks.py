"""Схеми роботозавдань, виконань і траєкторій."""
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.models.enums import ExecutionResult, StepStatus, TaskStatus
from app.schemas.common import ORMModel


class TaskCreate(BaseModel):
    """Створення роботозавдання для замовлення (робот може бути призначений одразу)."""

    order_id: int
    robot_id: int | None = None


class TaskAssign(BaseModel):
    """Ручне перепризначення завдання іншому роботу."""

    robot_id: int


class TaskStepRead(ORMModel):
    """Крок завдання."""

    id: int
    order_item_id: int
    cell_id: int
    sequence_no: int
    quantity: int
    status: StepStatus
    attempts: int


class TaskRead(ORMModel):
    """Роботозавдання з кроками."""

    id: int
    warehouse_id: int
    order_id: int
    robot_id: int | None
    status: TaskStatus
    priority: int
    assigned_manually: bool
    assigned_by_id: int | None
    trip_no: int
    trip_count: int
    payload_g: float | None
    planned_distance_mm: float | None
    planned_duration_s: float | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    steps: list[TaskStepRead]


class TrajectoryPoint(BaseModel):
    """Точка траєкторії: час від початку виконання (с) і координати (мм)."""

    t: float = Field(ge=0)
    x: float
    y: float
    z: float


class TrajectoryIn(BaseModel):
    """Траєкторія, записана IoT-клієнтом."""

    points: list[TrajectoryPoint] = Field(min_length=2, max_length=20_000)

    @field_validator("points")
    @classmethod
    def _time_is_monotonic(cls, points: list[TrajectoryPoint]) -> list[TrajectoryPoint]:
        """Час точок має неспадати, інакше траєкторія пошкоджена."""
        if any(later.t < earlier.t for earlier, later in zip(points, points[1:])):
            raise ValueError("trajectory timestamps must be non-decreasing")
        return points


class ExecutionFinish(BaseModel):
    """Звіт IoT-клієнта про завершення виконання завдання."""

    result: ExecutionResult
    picked_units: int = Field(ge=0)
    error_code: str | None = Field(default=None, max_length=40)
    details: dict | None = None
    trajectory: TrajectoryIn | None = None


class TrajectoryRead(ORMModel):
    """Збережена траєкторія."""

    point_count: int
    length_mm: float
    duration_s: float
    points: list[dict]


class ExecutionRead(ORMModel):
    """Архівний запис виконання."""

    id: int
    task_id: int
    robot_id: int | None
    started_at: datetime
    finished_at: datetime | None
    result: ExecutionResult | None
    picked_units: int
    error_code: str | None
    details: dict | None
    explanation: str | None


class ExecutionDetail(ExecutionRead):
    """Виконання разом із траєкторією."""

    trajectory: TrajectoryRead | None


class ExecutionReport(BaseModel):
    """Зведений звіт виконання за період."""

    warehouse_id: int
    period_from: datetime | None
    period_to: datetime | None
    executions_total: int
    by_result: dict[str, int]
    success_rate: float
    picked_units: int
    average_duration_s: float | None
    total_path_mm: float
