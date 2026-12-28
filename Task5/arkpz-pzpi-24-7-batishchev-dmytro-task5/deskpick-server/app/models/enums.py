"""Переліки (enum), що використовуються в моделях і схемах."""
from enum import StrEnum


class UserRole(StrEnum):
    """Ролі користувачів системи."""

    ADMIN = "admin"
    MANAGER = "manager"
    OPERATOR = "operator"


class UnitSystem(StrEnum):
    """Система одиниць вимірювання, яку обрав користувач."""

    METRIC = "metric"
    IMPERIAL = "imperial"


class RobotStatus(StrEnum):
    """Стан робота."""

    OFFLINE = "offline"
    IDLE = "idle"
    BUSY = "busy"
    ERROR = "error"
    MAINTENANCE = "maintenance"


class OrderStatus(StrEnum):
    """Життєвий цикл замовлення."""

    NEW = "new"
    AWAITING_STOCK = "awaiting_stock"
    QUEUED = "queued"
    IN_PROGRESS = "in_progress"
    PICKED = "picked"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TaskStatus(StrEnum):
    """Стан роботозавдання (рейсу робота)."""

    PENDING = "pending"
    ASSIGNED = "assigned"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StepStatus(StrEnum):
    """Стан окремого кроку відбору."""

    PENDING = "pending"
    DONE = "done"
    FAILED = "failed"


class ExecutionResult(StrEnum):
    """Результат виконання роботозавдання."""

    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"
    ABORTED = "aborted"


class ScanSource(StrEnum):
    """Джерело сканування: камера робота або мобільний застосунок."""

    ROBOT_CAMERA = "robot_camera"
    MOBILE = "mobile"


class RobotEventType(StrEnum):
    """Події безпеки та руху, про які повідомляє IoT-клієнт."""

    EMERGENCY_STOP = "emergency_stop"
    ZONE_INTRUSION = "zone_intrusion"
    LIMIT_SWITCH = "limit_switch"
    MOTION_REJECTED = "motion_rejected"
    RESUMED = "resumed"


class DiscrepancyKind(StrEnum):
    """Тип розбіжності, виявленої під час фізичної комплектації."""

    MISSING = "missing"
    WRONG_ITEM = "wrong_item"
    DAMAGED = "damaged"
    QUANTITY_MISMATCH = "quantity_mismatch"


class DiscrepancyStatus(StrEnum):
    """Стан розгляду розбіжності."""

    OPEN = "open"
    RESOLVED = "resolved"


class CalibrationStatus(StrEnum):
    """Стан запуску калібрування робота."""

    REQUESTED = "requested"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
