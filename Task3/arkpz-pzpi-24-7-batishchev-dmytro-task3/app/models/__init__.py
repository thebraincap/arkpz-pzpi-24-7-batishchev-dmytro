"""Реєстрація всіх ORM-моделей (потрібна для Alembic і створення схеми)."""
from app.models.inspection import Discrepancy, ScanRecord
from app.models.order import Order, OrderItem
from app.models.product import Product, StockItem
from app.models.robot import CalibrationRun, Robot, RobotEvent, TelemetryRecord
from app.models.system import AuditLogEntry, Certificate, SystemSetting
from app.models.tasks import RobotTask, TaskExecution, TaskStep, TrajectoryRecord
from app.models.user import User
from app.models.warehouse import Cell, Warehouse

__all__ = ["AuditLogEntry", "CalibrationRun", "Cell", "Certificate", "Discrepancy", "Order", "OrderItem", "Product",
           "Robot", "RobotEvent", "RobotTask", "ScanRecord", "StockItem", "SystemSetting", "TaskExecution",
           "TaskStep", "TelemetryRecord", "TrajectoryRecord", "User", "Warehouse"]
