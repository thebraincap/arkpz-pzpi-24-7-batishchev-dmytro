"""Схеми роботів, телеметрії, подій безпеки та калібрувань."""
from datetime import datetime

from pydantic import BaseModel, Field

from app.models.enums import CalibrationStatus, RobotEventType, RobotStatus
from app.schemas.common import ORMModel


class RobotCreate(BaseModel):
    """Реєстрація робота на складі. Межі робочої зони задаються в міліметрах."""

    warehouse_id: int
    serial_number: str = Field(min_length=3, max_length=40)
    name: str = Field(min_length=1, max_length=100)
    max_payload_g: int = Field(default=200, gt=0, le=5000)
    max_speed_mm_s: int = Field(default=100, gt=0, le=1000)
    workspace_x_mm: int = Field(default=450, gt=0, le=2000)
    workspace_y_mm: int = Field(default=350, gt=0, le=2000)
    workspace_z_mm: int = Field(default=120, gt=0, le=1000)


class RobotUpdate(BaseModel):
    """Зміна параметрів робота."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    status: RobotStatus | None = None
    max_payload_g: int | None = Field(default=None, gt=0, le=5000)
    max_speed_mm_s: int | None = Field(default=None, gt=0, le=1000)
    workspace_x_mm: int | None = Field(default=None, gt=0, le=2000)
    workspace_y_mm: int | None = Field(default=None, gt=0, le=2000)
    workspace_z_mm: int | None = Field(default=None, gt=0, le=1000)


class RobotRead(ORMModel):
    """Представлення робота."""

    id: int
    warehouse_id: int
    serial_number: str
    name: str
    status: RobotStatus
    max_payload_g: int
    max_speed_mm_s: int
    workspace_x_mm: int
    workspace_y_mm: int
    workspace_z_mm: int
    emergency_stopped: bool
    software_version: str | None
    last_seen_at: datetime | None
    created_at: datetime


class RobotRegistered(RobotRead):
    """Відповідь на реєстрацію: ключ пристрою показується лише один раз."""

    device_key: str


class DeviceConfigRead(RobotRead):
    """Конфігурація для IoT-клієнта: параметри робота та геометрія його складу."""

    packing_x_mm: int
    packing_y_mm: int
    cell_pitch_mm: int
    warehouse_time_zone: str


class TelemetryCreate(BaseModel):
    """Повідомлення телеметрії від IoT-клієнта (Raspberry Pi)."""

    state: RobotStatus
    x_mm: float | None = None
    y_mm: float | None = None
    z_mm: float | None = None
    distance_mm: float | None = Field(default=None, ge=0, le=5000)
    cpu_temperature_c: float | None = Field(default=None, ge=-40, le=125)
    error_code: str | None = Field(default=None, max_length=40)
    software_version: str | None = Field(default=None, max_length=20)
    extra: dict | None = None


class TelemetryRead(ORMModel):
    """Збережений запис телеметрії."""

    id: int
    robot_id: int
    recorded_at: datetime
    state: str
    x_mm: float | None
    y_mm: float | None
    z_mm: float | None
    distance_mm: float | None
    cpu_temperature_c: float | None
    error_code: str | None


class RobotEventCreate(BaseModel):
    """Подія безпеки або руху від IoT-клієнта."""

    event_type: RobotEventType
    x_mm: float | None = None
    y_mm: float | None = None
    z_mm: float | None = None
    details: dict | None = None


class RobotEventRead(ORMModel):
    """Збережена подія робота."""

    id: int
    robot_id: int
    event_type: RobotEventType
    x_mm: float | None
    y_mm: float | None
    z_mm: float | None
    details: dict | None
    created_at: datetime


class CalibrationRead(ORMModel):
    """Запуск калібрування."""

    id: int
    robot_id: int
    requested_by_id: int | None
    status: CalibrationStatus
    started_at: datetime | None
    finished_at: datetime | None
    result: dict | None
    created_at: datetime


class CalibrationReport(BaseModel):
    """Результат калібрування, який надсилає IoT-клієнт."""

    status: CalibrationStatus
    result: dict | None = None
