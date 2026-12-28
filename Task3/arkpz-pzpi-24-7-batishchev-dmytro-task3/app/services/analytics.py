"""Аналітика складу: ключові показники ефективності (KPI) та ABC-аналіз із рекомендаціями розміщення."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import mean

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Cell, Order, OrderItem, Product, Robot, RobotTask, StockItem, TaskExecution, TaskStep, Warehouse
from app.models.enums import ExecutionResult, OrderStatus, StepStatus
from app.services.planner import utc_now

ABC_THRESHOLDS = (0.80, 0.95)


@dataclass
class RobotUtilization:
    """Завантаженість робота за період."""

    robot_id: int
    name: str
    busy_s: float
    utilization: float
    executions: int


@dataclass
class KpiReport:
    """Ключові показники ефективності складу за період."""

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
    robots: list[RobotUtilization]


@dataclass
class AbcItem:
    """Результат ABC-аналізу для товару."""

    product_id: int
    sku: str
    name: str
    picked_units: int
    share: float
    cumulative_share: float
    abc_class: str


@dataclass
class SlottingRecommendation:
    """Рекомендація перенесення товару ближче до пункту пакування."""

    product_id: int
    sku: str
    abc_class: str
    from_cell: str
    to_cell: str
    action: str
    saving_mm: float


def classify(cumulative_share: float, first: bool = False) -> str:
    """Відносить товар до класу A/B/C за накопиченою часткою (найпопулярніший товар – завжди A)."""
    if first or cumulative_share <= ABC_THRESHOLDS[0] + 1e-9:
        return "A"
    if cumulative_share <= ABC_THRESHOLDS[1] + 1e-9:
        return "B"
    return "C"


def abc_classes(demand: dict[int, int]) -> list[tuple[int, int, float, float, str]]:
    """Сортує товари за попитом і обчислює частку, накопичену частку та клас.

    Товар належить до класу A, якщо накопичена частка з його урахуванням ≤ 80 %,
    до класу B – ≤ 95 %, інакше – до класу C (правило Парето).
    """
    total = sum(demand.values())
    ranked = sorted(demand.items(), key=lambda pair: (-pair[1], pair[0]))
    result, cumulative = [], 0.0
    for position, (product_id, units) in enumerate(ranked):
        share = units / total if total else 0.0
        cumulative += share
        abc_class = classify(cumulative, first=position == 0) if units > 0 else "C"
        result.append((product_id, units, round(share, 4), round(cumulative, 4), abc_class))
    return result


class AnalyticsService:
    """Обчислює KPI та ABC-аналіз за даними архіву виконань."""

    def __init__(self, session: Session) -> None:
        self.session = session

    @staticmethod
    def period(period_from: datetime | None, period_to: datetime | None) -> tuple[datetime, datetime]:
        """Нормалізує період: за замовчуванням – останні 7 діб."""
        end = period_to or utc_now()
        return period_from or end - timedelta(days=7), end

    def kpi(self, warehouse: Warehouse, period_from: datetime | None, period_to: datetime | None) -> KpiReport:
        """Розраховує пропускну здатність, тривалість циклу, частку помилок, завантаженість роботів."""
        start, end = self.period(period_from, period_to)
        hours = max((end - start).total_seconds() / 3600, 1e-9)
        completed = list(self.session.scalars(select(Order).where(
            Order.warehouse_id == warehouse.id, Order.status == OrderStatus.PICKED,
            Order.completed_at >= start, Order.completed_at < end)))
        failed = self.session.scalar(select(func.count(Order.id)).where(
            Order.warehouse_id == warehouse.id, Order.status == OrderStatus.FAILED,
            Order.updated_at >= start, Order.updated_at < end)) or 0
        cycles = [(o.completed_at - o.created_at).total_seconds() for o in completed]
        with_deadline = [o for o in completed if o.deadline_at is not None]
        on_time = sum(1 for o in with_deadline if o.completed_at <= o.deadline_at)

        executions = list(self.session.scalars(
            select(TaskExecution).join(RobotTask, RobotTask.id == TaskExecution.task_id).where(
                RobotTask.warehouse_id == warehouse.id, TaskExecution.finished_at >= start,
                TaskExecution.finished_at < end)))
        errors = sum(1 for e in executions if e.result != ExecutionResult.SUCCESS)
        planned = [(e.task.planned_distance_mm, e.trajectory.length_mm) for e in executions
                   if e.trajectory is not None and e.task.planned_distance_mm]
        picked_mass = self.session.scalar(
            select(func.coalesce(func.sum(TaskStep.quantity * Product.unit_weight_g), 0))
            .join(OrderItem, OrderItem.id == TaskStep.order_item_id)
            .join(Product, Product.id == OrderItem.product_id)
            .join(RobotTask, RobotTask.id == TaskStep.task_id)
            .where(RobotTask.warehouse_id == warehouse.id, TaskStep.status == StepStatus.DONE,
                   RobotTask.finished_at >= start, RobotTask.finished_at < end))

        busy: dict[int, list[float]] = defaultdict(list)
        for execution in executions:
            if execution.robot_id is not None:
                busy[execution.robot_id].append((execution.finished_at - execution.started_at).total_seconds())
        period_s = (end - start).total_seconds()
        robots = [RobotUtilization(r.id, r.name, round(sum(busy[r.id]), 1),
                                   round(min(1.0, sum(busy[r.id]) / period_s), 4), len(busy[r.id]))
                  for r in self.session.scalars(select(Robot).where(Robot.warehouse_id == warehouse.id)
                                                .order_by(Robot.id))]
        return KpiReport(
            period_from=start, period_to=end, orders_completed=len(completed), orders_failed=failed,
            throughput_per_hour=round(len(completed) / hours, 3),
            average_cycle_s=round(mean(cycles), 1) if cycles else None,
            on_time_rate=round(on_time / len(with_deadline), 4) if with_deadline else None,
            executions_total=len(executions),
            error_rate=round(errors / len(executions), 4) if executions else None,
            picked_units=sum(e.picked_units for e in executions),
            picked_mass_g=round(float(picked_mass or 0), 1),
            route_efficiency=round(sum(p for p, _ in planned) / sum(a for _, a in planned), 4) if planned else None,
            robots=robots)

    def demand(self, warehouse_id: int, start: datetime, end: datetime) -> dict[int, int]:
        """Кількість відібраних одиниць кожного товару за період (успішні кроки)."""
        rows = self.session.execute(
            select(OrderItem.product_id, func.sum(TaskStep.quantity))
            .join(TaskStep, TaskStep.order_item_id == OrderItem.id)
            .join(RobotTask, RobotTask.id == TaskStep.task_id)
            .where(RobotTask.warehouse_id == warehouse_id, TaskStep.status == StepStatus.DONE,
                   RobotTask.finished_at >= start, RobotTask.finished_at < end)
            .group_by(OrderItem.product_id))
        demand: dict[int, int] = {product_id: int(units) for product_id, units in rows}
        # Товари, що зберігаються на складі, але не мали попиту, також потрапляють до аналізу (клас C).
        for product_id in self.session.scalars(select(StockItem.product_id).join(Cell).where(
                Cell.warehouse_id == warehouse_id)):
            demand.setdefault(product_id, 0)
        return dict(demand)

    def abc(self, warehouse: Warehouse, period_from: datetime | None,
            period_to: datetime | None) -> tuple[list[AbcItem], list[SlottingRecommendation]]:
        """Виконує ABC-аналіз попиту та формує рекомендації щодо розміщення товарів."""
        start, end = self.period(period_from, period_to)
        ranked = abc_classes(self.demand(warehouse.id, start, end))
        products = {p.id: p for p in self.session.scalars(select(Product))}
        items = [AbcItem(pid, products[pid].sku, products[pid].name, units, share, cumulative, cls)
                 for pid, units, share, cumulative, cls in ranked]
        return items, self.slotting(warehouse, items)

    def slotting(self, warehouse: Warehouse, items: list[AbcItem]) -> list[SlottingRecommendation]:
        """Пропонує перемістити товари класу A у найближчі до пункту пакування комірки.

        Відстань – метрика Чебишова від пункту пакування. Для товару класу A, найближча комірка
        якого далі за «ідеальну», пропонується вільна ближча комірка або обмін із товаром класу C.
        """
        def distance(cell: Cell) -> float:
            return max(abs(cell.x_mm - warehouse.packing_x_mm), abs(cell.y_mm - warehouse.packing_y_mm))

        cells = sorted(self.session.scalars(select(Cell).where(
            Cell.warehouse_id == warehouse.id, Cell.is_active.is_(True))), key=lambda c: (distance(c), c.code))
        stock = {s.cell_id: s.product_id for s in self.session.scalars(
            select(StockItem).join(Cell).where(Cell.warehouse_id == warehouse.id))}
        classes = {item.product_id: item for item in items}
        product_cells: dict[int, list[Cell]] = defaultdict(list)
        for cell in cells:
            if cell.id in stock:
                product_cells[stock[cell.id]].append(cell)
        recommendations: list[SlottingRecommendation] = []
        used: set[int] = set()
        for rank, item in enumerate(i for i in items if i.abc_class == "A"):
            own = product_cells.get(item.product_id)
            if not own or rank >= len(cells):
                continue
            current = own[0]
            ideal = cells[rank]
            if distance(current) <= distance(ideal) + warehouse.cell_pitch_mm / 2:
                continue
            for candidate in cells:
                if distance(candidate) >= distance(current) or candidate.id in used:
                    continue
                occupant = stock.get(candidate.id)
                if occupant is None:
                    action = "move"
                elif classes.get(occupant) and classes[occupant].abc_class == "C":
                    action = "swap"
                else:
                    continue
                used.add(candidate.id)
                recommendations.append(SlottingRecommendation(
                    item.product_id, item.sku, item.abc_class, current.code, candidate.code, action,
                    round(distance(current) - distance(candidate), 1)))
                break
        return recommendations
