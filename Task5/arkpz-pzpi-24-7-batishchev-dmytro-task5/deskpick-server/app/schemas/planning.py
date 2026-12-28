"""Схеми бізнес-логіки: черга, планування, аналітика, пояснення."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from app.models.enums import OrderStatus
from app.schemas.tasks import TaskRead


class ScoreRead(BaseModel):
    """Складові оцінки пріоритету S = w1·P + w2·U + w3·A."""

    priority: float
    urgency: float
    age: float
    score: float
    slack_s: float | None


class QueueEntryRead(BaseModel):
    """Елемент черги замовлень."""

    position: int
    order_id: int
    external_ref: str | None
    priority: int
    deadline_at: datetime | None
    deadline_local: str | None
    status: OrderStatus
    stock_ok: bool
    missing: dict[int, int]
    components: ScoreRead


class PlanRequest(BaseModel):
    """Параметри планування: робот можна вказати явно, інакше його обирає планувальник."""

    robot_id: int | None = None


class PlanRead(BaseModel):
    """Результат планування замовлення."""

    order_id: int
    robot_id: int | None
    trips: int
    lower_bound_trips: int
    total_distance_mm: float
    total_duration_s: float
    baseline_travel_s: float
    optimized_travel_s: float
    travel_saving_pct: float
    display: dict[str, str | None]
    tasks: list[TaskRead]


class RobotUtilizationRead(BaseModel):
    """Завантаженість робота."""

    robot_id: int
    name: str
    busy_s: float
    utilization: float
    executions: int


class KpiRead(BaseModel):
    """Звіт KPI з машинними значеннями (СІ, UTC) та локалізованим поданням."""

    warehouse_id: int
    period_from: datetime
    period_to: datetime
    orders_completed: int
    orders_failed: int
    throughput_per_hour: float
    average_cycle_s: float | None
    on_time_rate: float | None
    executions_total: int
    error_rate: float | None
    picked_units: int
    picked_mass_g: float
    route_efficiency: float | None
    robots: list[RobotUtilizationRead]
    locale: str
    time_zone: str
    unit_system: str
    display: dict[str, str | None]


class AbcItemRead(BaseModel):
    """Рядок ABC-аналізу."""

    product_id: int
    sku: str
    name: str
    picked_units: int
    share: float
    cumulative_share: float
    abc_class: str


class SlottingRead(BaseModel):
    """Рекомендація розміщення."""

    product_id: int
    sku: str
    abc_class: str
    from_cell: str
    to_cell: str
    action: str
    saving_mm: float


class AbcReport(BaseModel):
    """Результат ABC-аналізу з рекомендаціями розміщення."""

    warehouse_id: int
    period_from: datetime
    period_to: datetime
    items: list[AbcItemRead]
    recommendations: list[SlottingRead]


class ExplanationRead(BaseModel):
    """Пояснення нестачі або невдалого комплектування."""

    text: str
    source: str
    model: str | None
    facts: dict[str, Any]


class LocaleInfo(BaseModel):
    """Параметри підтримуваної мови інтерфейсу."""

    code: str
    name: str
    direction: str
    date_example: str
    number_example: str
