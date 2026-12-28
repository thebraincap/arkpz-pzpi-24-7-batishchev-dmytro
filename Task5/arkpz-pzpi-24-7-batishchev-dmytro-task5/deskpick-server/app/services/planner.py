"""Планувальник: черга замовлень, розбиття на рейси, маршрут і вибір робота."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import Cell, Order, Product, Robot, RobotTask, StockItem, TaskStep, User, Warehouse
from app.models.enums import OrderStatus, RobotStatus, TaskStatus
from app.repositories.tasks import PLANNABLE_ORDERS, TaskRepository
from app.services.packing import ItemTooHeavyError, PickLine, first_fit_decreasing, lower_bound
from app.services.routing import optimize_route
from app.services.scoring import ScoreBreakdown, score_order
from app.services.settings import SystemSettings, load_settings

AVAILABLE_ROBOT_STATUSES = frozenset({RobotStatus.IDLE, RobotStatus.BUSY})
ACTIVE_TASK_STATUSES = (TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS)
DEFAULT_PAYLOAD_G = 200
DEFAULT_SPEED_MM_S = 100


def utc_now() -> datetime:
    """Поточний час в UTC."""
    return datetime.now(timezone.utc)


@dataclass
class QueueEntry:
    """Елемент черги: замовлення, оцінка та ознака достатності залишків."""

    order: Order
    breakdown: ScoreBreakdown
    stock_ok: bool
    missing: dict[int, int] = field(default_factory=dict)


@dataclass
class PlanResult:
    """Результат планування замовлення."""

    order: Order
    tasks: list[RobotTask]
    robot: Robot | None
    lower_bound_trips: int
    total_distance_mm: float
    total_duration_s: float
    baseline_travel_s: float
    optimized_travel_s: float


class PlanningService:
    """Реалізує бізнес-логіку планувальника складу."""

    def __init__(self, session: Session, config: SystemSettings | None = None) -> None:
        self.session = session
        self.config = config or load_settings(session)
        self.tasks = TaskRepository(session)

    # ---------------------------------------------------------------- черга
    def estimate_execution_s(self, order: Order) -> float:
        """Груба оцінка тривалості виконання до планування: кількість позицій × середній крок."""
        return len(order.items) * self.config.avg_step_s

    def available_stock(self, warehouse_id: int) -> dict[int, int]:
        """Повертає доступний (незарезервований) залишок кожного товару на складі."""
        rows = self.session.execute(
            select(StockItem.product_id, func.sum(StockItem.quantity - StockItem.reserved_quantity))
            .join(Cell, Cell.id == StockItem.cell_id)
            .where(Cell.warehouse_id == warehouse_id, Cell.is_active.is_(True))
            .group_by(StockItem.product_id))
        return {product_id: int(available) for product_id, available in rows}

    def queue(self, warehouse_id: int, now: datetime | None = None) -> list[QueueEntry]:
        """Формує впорядковану чергу незапланованих замовлень складу та оновлює їх оцінки."""
        now = now or utc_now()
        orders = list(self.session.scalars(select(Order).where(
            Order.warehouse_id == warehouse_id, Order.status.in_(PLANNABLE_ORDERS))))
        stock = self.available_stock(warehouse_id)
        entries: list[QueueEntry] = []
        for order in orders:
            breakdown = score_order(order.priority, order.deadline_at, order.created_at, now,
                                    self.estimate_execution_s(order), self.config)
            order.priority_score = breakdown.score
            missing = {item.product_id: item.quantity - stock.get(item.product_id, 0)
                       for item in order.items if item.quantity > stock.get(item.product_id, 0)}
            entries.append(QueueEntry(order, breakdown, not missing, missing))
        self.session.commit()
        # Спершу замовлення, які можна виконати; далі за оцінкою S; при рівності – старші.
        entries.sort(key=lambda e: (not e.stock_ok, -e.breakdown.score, e.order.created_at, e.order.id))
        return entries

    # ---------------------------------------------------------------- вибір робота
    def robot_load_s(self, robot: Robot) -> float:
        """Сумарна запланована тривалість активних завдань робота."""
        return float(self.session.scalar(select(func.coalesce(func.sum(RobotTask.planned_duration_s), 0.0))
                                         .where(RobotTask.robot_id == robot.id,
                                                RobotTask.status.in_(ACTIVE_TASK_STATUSES))) or 0.0)

    def select_robot(self, warehouse_id: int, min_payload_g: float) -> Robot | None:
        """Обирає доступного робота з найменшим навантаженням (вільні – першими)."""
        robots = self.session.scalars(select(Robot).where(
            Robot.warehouse_id == warehouse_id, Robot.emergency_stopped.is_(False),
            Robot.status.in_(AVAILABLE_ROBOT_STATUSES), Robot.max_payload_g >= min_payload_g))
        candidates = [(self.robot_load_s(r), r.status != RobotStatus.IDLE, r.id, r) for r in robots]
        return min(candidates, key=lambda c: c[:3])[3] if candidates else None

    # ---------------------------------------------------------------- планування
    def plan_order(self, order: Order, author: User, robot: Robot | None = None) -> PlanResult:
        """Резервує товар, ділить відбір на рейси (FFD), оптимізує маршрути та призначає робота."""
        if order.status not in PLANNABLE_ORDERS:
            raise AppError("order_not_plannable", status=order.status.value)
        self.tasks.ensure_no_active_task(order)
        warehouse = self.session.get(Warehouse, order.warehouse_id)
        products = {p.id: p for p in self.session.scalars(
            select(Product).where(Product.id.in_([i.product_id for i in order.items])))}
        heaviest = max(float(products[i.product_id].unit_weight_g) for i in order.items)

        if robot is None and self.config.auto_assign:
            robot = self.select_robot(order.warehouse_id, heaviest)
        capacity = robot.max_payload_g if robot else DEFAULT_PAYLOAD_G
        speed = robot.max_speed_mm_s if robot else DEFAULT_SPEED_MM_S

        lines = self._allocate_lines(order, products)
        try:
            trips = first_fit_decreasing(lines, capacity)
        except ItemTooHeavyError as error:
            self.session.rollback()
            raise AppError("item_too_heavy", weight=error.unit_weight_g, capacity=error.capacity_g) from error

        cells = {c.id: c for c in self.session.scalars(
            select(Cell).where(Cell.id.in_({cell_id for (_, cell_id) in (l.key for l in lines)})))}
        start = (float(warehouse.packing_x_mm), float(warehouse.packing_y_mm))
        created: list[RobotTask] = []
        baseline_total = optimized_total = 0.0
        for number, trip in enumerate(trips, start=1):
            # Однакові комірки в рейсі об'єднуються в одну точку маршруту.
            per_cell: dict[int, list[tuple[int, int]]] = defaultdict(list)
            for (item_id, cell_id), quantity in trip.lines:
                per_cell[cell_id].append((item_id, quantity))
            # Базовий порядок (для порівняння) – порядок позицій у замовленні.
            cell_ids = sorted(per_cell, key=lambda c: (min(item for item, _ in per_cell[c]), c))
            points = [(float(cells[c].x_mm), float(cells[c].y_mm)) for c in cell_ids]
            route = optimize_route(start, points, speed)
            picks = sum(len(per_cell[c]) for c in cell_ids)
            duration = route.travel_time_s + picks * (self.config.pick_time_s
                                                      + 2 * self.config.z_travel_mm / speed)
            task = RobotTask(warehouse_id=order.warehouse_id, order_id=order.id, priority=order.priority,
                             trip_no=number, trip_count=len(trips), payload_g=trip.load_g,
                             planned_distance_mm=round(route.length_mm + picks * 2 * self.config.z_travel_mm, 1),
                             planned_duration_s=round(duration, 2))
            sequence = 1
            for index in route.order:
                for item_id, quantity in per_cell[cell_ids[index]]:
                    task.steps.append(TaskStep(order_item_id=item_id, cell_id=cell_ids[index],
                                               sequence_no=sequence, quantity=quantity))
                    sequence += 1
            if robot is not None:
                TaskRepository._assign(task, robot, author, manual=False)
            self.session.add(task)
            created.append(task)
            baseline_total += route.baseline_time_s
            optimized_total += route.travel_time_s

        order.status = OrderStatus.QUEUED
        order.queued_at = utc_now()
        order.priority_score = score_order(order.priority, order.deadline_at, order.created_at, order.queued_at,
                                           sum(t.planned_duration_s for t in created), self.config).score
        self.session.commit()
        for task in created:
            self.session.refresh(task)
        return PlanResult(order=order, tasks=created, robot=robot,
                          lower_bound_trips=lower_bound(lines, capacity),
                          total_distance_mm=round(sum(t.planned_distance_mm for t in created), 1),
                          total_duration_s=round(sum(t.planned_duration_s for t in created), 2),
                          baseline_travel_s=round(baseline_total, 3),
                          optimized_travel_s=round(optimized_total, 3))

    def _allocate_lines(self, order: Order, products: dict[int, Product]) -> list[PickLine]:
        """Резервує залишки для позицій; за нестачі переводить замовлення в «awaiting_stock»."""
        lines: list[PickLine] = []
        try:
            for item in order.items:
                weight = float(products[item.product_id].unit_weight_g)
                for cell_id, quantity in self.tasks._allocate(order.warehouse_id, item.product_id, item.quantity):
                    lines.append(PickLine((item.id, cell_id), weight, quantity))
        except AppError as error:
            if error.code == "insufficient_stock":
                order = self.session.merge(order)
                order.status = OrderStatus.AWAITING_STOCK
                self.session.commit()
            raise
        return lines

    def plan_next(self, warehouse_id: int, author: User) -> PlanResult | None:
        """Планує замовлення з вершини черги, для якого достатньо залишків."""
        for entry in self.queue(warehouse_id):
            if entry.stock_ok:
                return self.plan_order(entry.order, author)
        return None
