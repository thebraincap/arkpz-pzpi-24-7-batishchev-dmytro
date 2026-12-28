"""Репозиторій роботозавдань і архіву їх виконання."""
from datetime import datetime, timezone
from math import dist

from sqlalchemy import func, select

from app.core.errors import AppError, ConflictError, NotFoundError
from app.models import Cell, Order, Robot, RobotTask, StockItem, TaskExecution, TaskStep, TrajectoryRecord, User
from app.models.enums import ExecutionResult, OrderStatus, RobotStatus, StepStatus, TaskStatus
from app.repositories.base import Repository
from app.schemas.tasks import ExecutionFinish, ExecutionReport, TrajectoryIn

PLANNABLE_ORDERS = frozenset({OrderStatus.NEW, OrderStatus.AWAITING_STOCK})
REASSIGNABLE = frozenset({TaskStatus.PENDING, TaskStatus.ASSIGNED})


def _utc_now() -> datetime:
    """Поточний час в UTC."""
    return datetime.now(timezone.utc)


def trajectory_metrics(trajectory: TrajectoryIn) -> tuple[float, float]:
    """Обчислює довжину шляху (сума евклідових відстаней між точками, мм) і тривалість (с)."""
    coordinates = [(p.x, p.y, p.z) for p in trajectory.points]
    length = sum(dist(a, b) for a, b in zip(coordinates, coordinates[1:]))
    duration = trajectory.points[-1].t - trajectory.points[0].t
    return round(length, 1), round(duration, 3)


class TaskRepository(Repository[RobotTask]):
    """Доступ до роботозавдань."""

    model = RobotTask
    entity_name = "Robot task"
    sortable_fields = {"created_at": RobotTask.created_at, "priority": RobotTask.priority,
                       "status": RobotTask.status}

    # ---------------------------------------------------------------- створення
    def create_for_order(self, order: Order, robot: Robot | None, author: User) -> RobotTask:
        """Створює завдання для замовлення: резервує товар у комірках і формує кроки відбору.

        Комірки для кожної позиції обираються жадібно – спочатку з найбільшим доступним
        залишком, щоб зменшити кількість кроків. Оптимізація порядку обходу комірок
        (маршрут) реалізується бізнес-логікою ЛР3.
        """
        if order.status not in PLANNABLE_ORDERS:
            raise AppError("order_not_plannable", status=order.status.value)
        task = RobotTask(warehouse_id=order.warehouse_id, order_id=order.id, priority=order.priority)
        sequence = 1
        for item in order.items:
            for cell_id, quantity in self._allocate(order.warehouse_id, item.product_id, item.quantity):
                task.steps.append(TaskStep(order_item_id=item.id, cell_id=cell_id,
                                           sequence_no=sequence, quantity=quantity))
                sequence += 1
        if robot is not None:
            self._assign(task, robot, author, manual=False)
        order.status = OrderStatus.QUEUED
        order.queued_at = _utc_now()
        return self.add(task)

    def _allocate(self, warehouse_id: int, product_id: int, required: int) -> list[tuple[int, int]]:
        """Резервує required одиниць товару в комірках складу; повертає пари (комірка, кількість)."""
        stocks = list(self.session.scalars(
            select(StockItem).join(Cell, Cell.id == StockItem.cell_id)
            .where(Cell.warehouse_id == warehouse_id, Cell.is_active.is_(True),
                   StockItem.product_id == product_id,
                   StockItem.quantity > StockItem.reserved_quantity)
            .order_by((StockItem.quantity - StockItem.reserved_quantity).desc(), Cell.code)
            .with_for_update()))
        available = sum(s.quantity - s.reserved_quantity for s in stocks)
        if available < required:
            self.session.rollback()
            raise AppError("insufficient_stock", product_id=product_id, required=required, available=available)
        allocation: list[tuple[int, int]] = []
        remaining = required
        for stock in stocks:
            take = min(remaining, stock.quantity - stock.reserved_quantity)
            stock.reserved_quantity += take
            allocation.append((stock.cell_id, take))
            remaining -= take
            if remaining == 0:
                break
        return allocation

    # ---------------------------------------------------------------- призначення
    def assign(self, task: RobotTask, robot: Robot, user: User) -> RobotTask:
        """Ручне перепризначення завдання роботу (з веб-клієнта)."""
        if task.status not in REASSIGNABLE:
            raise AppError("task_not_reassignable", status=task.status.value)
        self._assign(task, robot, user, manual=True)
        self.session.commit()
        self.session.refresh(task)
        return task

    @staticmethod
    def _assign(task: RobotTask, robot: Robot, user: User, manual: bool) -> None:
        """Перевіряє сумісність робота і призначає йому завдання."""
        if robot.warehouse_id != task.warehouse_id:
            raise AppError("warehouse_mismatch")
        if robot.emergency_stopped:
            raise AppError("robot_emergency_stopped")
        task.robot_id = robot.id
        task.status = TaskStatus.ASSIGNED
        task.assigned_manually = manual
        task.assigned_by_id = user.id

    def cancel(self, task: RobotTask, order: Order) -> RobotTask:
        """Скасовує невиконане завдання, знімає резерви та повертає замовлення в статус «new»."""
        if task.status not in REASSIGNABLE:
            raise AppError("task_not_reassignable", status=task.status.value)
        self._release_reservations(task)
        task.status = TaskStatus.CANCELLED
        order.status = OrderStatus.NEW
        order.queued_at = None
        self.session.commit()
        self.session.refresh(task)
        return task

    def cancel_active_for_order(self, order: Order) -> None:
        """Скасовує незавершене завдання замовлення (якщо є) і знімає резерви."""
        task = self.session.scalar(select(RobotTask).where(
            RobotTask.order_id == order.id, RobotTask.status.in_(REASSIGNABLE)))
        if task is not None:
            self._release_reservations(task)
            task.status = TaskStatus.CANCELLED

    def _release_reservations(self, task: RobotTask) -> None:
        """Знімає резерв товару, зроблений для кроків завдання."""
        for step in task.steps:
            stock = self.session.scalar(select(StockItem).where(StockItem.cell_id == step.cell_id))
            if stock is not None:
                stock.reserved_quantity = max(0, stock.reserved_quantity - step.quantity)

    # ---------------------------------------------------------------- виконання (IoT-клієнт)
    def next_for_robot(self, robot: Robot) -> RobotTask | None:
        """Повертає наступне призначене роботу завдання з найвищим пріоритетом.

        Якщо призначених завдань немає, робот забирає непризначене завдання свого складу
        (воно залишається непризначеним, коли під час планування робот був недоступний).
        """
        task = self.session.scalar(select(RobotTask).where(
            RobotTask.robot_id == robot.id, RobotTask.status == TaskStatus.ASSIGNED)
            .order_by(RobotTask.priority.desc(), RobotTask.id))
        if task is not None or robot.status not in (RobotStatus.IDLE, RobotStatus.BUSY):
            return task
        task = self.session.scalar(select(RobotTask).where(
            RobotTask.robot_id.is_(None), RobotTask.status == TaskStatus.PENDING,
            RobotTask.warehouse_id == robot.warehouse_id,
            func.coalesce(RobotTask.payload_g, 0) <= robot.max_payload_g)
            .order_by(RobotTask.priority.desc(), RobotTask.id).with_for_update(skip_locked=True))
        if task is not None:
            task.robot_id, task.status = robot.id, TaskStatus.ASSIGNED
            self.session.commit()
        return task

    def start(self, task: RobotTask, robot: Robot) -> TaskExecution:
        """Розпочинає виконання: створює архівний запис і переводить завдання в «in_progress»."""
        if task.robot_id != robot.id:
            raise AppError("task_not_for_robot")
        if task.status != TaskStatus.ASSIGNED:
            raise AppError("task_not_startable", status=task.status.value)
        if robot.emergency_stopped:
            raise AppError("robot_emergency_stopped")
        execution = TaskExecution(task_id=task.id, robot_id=robot.id)
        task.status = TaskStatus.IN_PROGRESS
        task.started_at = _utc_now()
        robot.status = RobotStatus.BUSY
        order = self.session.get(Order, task.order_id)
        order.status = OrderStatus.IN_PROGRESS
        self.session.add(execution)
        self.session.commit()
        self.session.refresh(execution)
        return execution

    def finish(self, execution: TaskExecution, robot: Robot, data: ExecutionFinish) -> TaskExecution:
        """Фіксує результат виконання, траєкторію, залишки та статуси завдання й замовлення."""
        if execution.robot_id != robot.id:
            raise AppError("task_not_for_robot")
        if execution.finished_at is not None:
            raise AppError("execution_already_finished")
        task = execution.task
        order = self.session.get(Order, task.order_id)
        execution.finished_at = task.finished_at = _utc_now()
        execution.result = data.result
        execution.picked_units = data.picked_units
        execution.error_code = data.error_code
        execution.details = data.details
        if data.trajectory is not None:
            length, duration = trajectory_metrics(data.trajectory)
            execution.trajectory = TrajectoryRecord(
                points=[p.model_dump() for p in data.trajectory.points],
                point_count=len(data.trajectory.points), length_mm=length, duration_s=duration)
        if data.result == ExecutionResult.SUCCESS:
            self._commit_picked_stock(task, order)
            task.status = TaskStatus.COMPLETED
            # Замовлення може виконуватися кількома рейсами: «picked» – лише після останнього.
            pending_trips = self.session.scalar(select(func.count(RobotTask.id)).where(
                RobotTask.order_id == order.id, RobotTask.id != task.id,
                RobotTask.status.not_in([TaskStatus.COMPLETED, TaskStatus.CANCELLED])))
            if pending_trips:
                order.status = OrderStatus.IN_PROGRESS
            else:
                order.status = OrderStatus.PICKED
                order.completed_at = execution.finished_at
        else:
            # Неповне чи невдале виконання: резерви знімаються, замовлення потребує розгляду.
            self._release_reservations(task)
            task.status, order.status = TaskStatus.FAILED, OrderStatus.FAILED
        if not robot.emergency_stopped:
            robot.status = RobotStatus.IDLE
        self.session.commit()
        self.session.refresh(execution)
        return execution

    def _commit_picked_stock(self, task: RobotTask, order: Order) -> None:
        """Списує відібраний товар із комірок і збільшує кількість відібраного в позиціях."""
        items = {item.id: item for item in order.items}
        for step in task.steps:
            stock = self.session.scalar(select(StockItem).where(StockItem.cell_id == step.cell_id))
            stock.quantity -= step.quantity
            stock.reserved_quantity -= step.quantity
            items[step.order_item_id].picked_quantity += step.quantity
            step.status = StepStatus.DONE
            step.attempts += 1

    # ---------------------------------------------------------------- архів і звіт
    def executions(self, *, task_id: int | None = None, robot_id: int | None = None,
                   result: ExecutionResult | None = None, limit: int = 50,
                   offset: int = 0) -> tuple[list[TaskExecution], int]:
        """Повертає архів виконань із фільтрами (найновіші першими)."""
        filters = []
        if task_id is not None:
            filters.append(TaskExecution.task_id == task_id)
        if robot_id is not None:
            filters.append(TaskExecution.robot_id == robot_id)
        if result is not None:
            filters.append(TaskExecution.result == result)
        total = self.session.scalar(select(func.count(TaskExecution.id)).where(*filters)) or 0
        query = (select(TaskExecution).where(*filters)
                 .order_by(TaskExecution.id.desc()).limit(limit).offset(offset))
        return list(self.session.scalars(query)), total

    def get_execution(self, execution_id: int) -> TaskExecution:
        """Повертає виконання за ідентифікатором."""
        execution = self.session.get(TaskExecution, execution_id)
        if execution is None:
            raise NotFoundError("Execution", execution_id)
        return execution

    def execution_report(self, warehouse_id: int, period_from: datetime | None,
                         period_to: datetime | None) -> ExecutionReport:
        """Формує звіт виконання: кількість за результатами, частку успіху, середню тривалість, шлях."""
        filters = [RobotTask.warehouse_id == warehouse_id, TaskExecution.finished_at.is_not(None)]
        if period_from is not None:
            filters.append(TaskExecution.finished_at >= period_from)
        if period_to is not None:
            filters.append(TaskExecution.finished_at < period_to)
        base = select(TaskExecution).join(RobotTask, RobotTask.id == TaskExecution.task_id).where(*filters)
        executions = list(self.session.scalars(base))
        by_result = {result.value: 0 for result in ExecutionResult}
        for execution in executions:
            by_result[execution.result.value] += 1
        durations = [(e.finished_at - e.started_at).total_seconds() for e in executions]
        total = len(executions)
        return ExecutionReport(
            warehouse_id=warehouse_id, period_from=period_from, period_to=period_to,
            executions_total=total, by_result=by_result,
            success_rate=round(by_result["success"] / total, 3) if total else 0.0,
            picked_units=sum(e.picked_units for e in executions),
            average_duration_s=round(sum(durations) / total, 2) if total else None,
            total_path_mm=round(sum(e.trajectory.length_mm for e in executions if e.trajectory), 1))

    def ensure_no_active_task(self, order: Order) -> None:
        """Перевіряє, що для замовлення немає незавершеного завдання."""
        active = self.session.scalar(select(RobotTask.id).where(
            RobotTask.order_id == order.id,
            RobotTask.status.in_([TaskStatus.PENDING, TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS])))
        if active is not None:
            raise ConflictError("already_exists", entity="Robot task", value=active)
