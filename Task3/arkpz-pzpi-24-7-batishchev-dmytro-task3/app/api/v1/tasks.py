"""Маршрути роботозавдань, архіву виконань і звіту виконання (веб-клієнт)."""
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import CurrentUser, DbSession, ManagerUser, PageParams
from app.models import RobotTask, TaskExecution
from app.models.enums import ExecutionResult, TaskStatus
from app.repositories.audit import write_audit
from app.repositories.orders import OrderRepository
from app.repositories.robots import RobotRepository
from app.repositories.tasks import TaskRepository
from app.repositories.warehouses import WarehouseRepository
from app.schemas.common import Page
from app.schemas.tasks import ExecutionDetail, ExecutionRead, ExecutionReport, TaskAssign, TaskCreate, TaskRead

router = APIRouter(tags=["Robot tasks"])


@router.post("/robot-tasks", response_model=TaskRead, status_code=status.HTTP_201_CREATED,
             summary="Створення роботозавдання")
def create_task(data: TaskCreate, user: ManagerUser, db: DbSession) -> RobotTask:
    """Створює завдання для замовлення, резервує товар і (за потреби) призначає робота."""
    order = OrderRepository(db).get(data.order_id)
    robot = RobotRepository(db).get(data.robot_id) if data.robot_id is not None else None
    repo = TaskRepository(db)
    repo.ensure_no_active_task(order)
    task = repo.create_for_order(order, robot, user)
    write_audit(db, user, "create", "robot_task", task.id, {"order_id": order.id})
    return task


@router.get("/robot-tasks", response_model=Page[TaskRead], summary="Черга роботозавдань")
def list_tasks(user: CurrentUser, db: DbSession, page: PageParams,
               warehouse_id: Annotated[int | None, Query()] = None,
               robot_id: Annotated[int | None, Query()] = None,
               task_status: Annotated[TaskStatus | None, Query(alias="status")] = None) -> Page[TaskRead]:
    """Повертає завдання з фільтрами; за замовчуванням упорядковані за пріоритетом."""
    filters = []
    if warehouse_id is not None:
        filters.append(RobotTask.warehouse_id == warehouse_id)
    if robot_id is not None:
        filters.append(RobotTask.robot_id == robot_id)
    if task_status is not None:
        filters.append(RobotTask.status == task_status)
    items, total = TaskRepository(db).list(filters=filters, sort=page.sort or "-priority",
                                           limit=page.limit, offset=page.offset)
    return Page(items=items, total=total, limit=page.limit, offset=page.offset)


@router.get("/robot-tasks/{task_id}", response_model=TaskRead, summary="Роботозавдання")
def get_task(task_id: int, user: CurrentUser, db: DbSession) -> RobotTask:
    """Повертає завдання з кроками відбору."""
    return TaskRepository(db).get(task_id)


@router.post("/robot-tasks/{task_id}/assign", response_model=TaskRead, summary="Ручне перепризначення")
def assign_task(task_id: int, data: TaskAssign, user: ManagerUser, db: DbSession) -> RobotTask:
    """Призначає завдання іншому роботу того самого складу."""
    repo = TaskRepository(db)
    task = repo.get(task_id)
    previous = task.robot_id
    task = repo.assign(task, RobotRepository(db).get(data.robot_id), user)
    write_audit(db, user, "reassign", "robot_task", task_id, {"from": previous, "to": data.robot_id})
    return task


@router.post("/robot-tasks/{task_id}/cancel", response_model=TaskRead, summary="Скасування завдання")
def cancel_task(task_id: int, user: ManagerUser, db: DbSession) -> RobotTask:
    """Скасовує невиконане завдання і знімає резерви товару."""
    repo = TaskRepository(db)
    task = repo.get(task_id)
    task = repo.cancel(task, OrderRepository(db).get(task.order_id))
    write_audit(db, user, "cancel", "robot_task", task_id)
    return task


@router.get("/executions", response_model=Page[ExecutionRead], summary="Архів виконань")
def list_executions(user: CurrentUser, db: DbSession, page: PageParams,
                    task_id: Annotated[int | None, Query()] = None,
                    robot_id: Annotated[int | None, Query()] = None,
                    result: Annotated[ExecutionResult | None, Query()] = None) -> Page[ExecutionRead]:
    """Повертає архів виконань завдань (найновіші першими)."""
    items, total = TaskRepository(db).executions(task_id=task_id, robot_id=robot_id, result=result,
                                                 limit=page.limit, offset=page.offset)
    return Page(items=items, total=total, limit=page.limit, offset=page.offset)


@router.get("/executions/{execution_id}", response_model=ExecutionDetail, summary="Виконання з траєкторією")
def get_execution(execution_id: int, user: CurrentUser, db: DbSession) -> TaskExecution:
    """Повертає запис виконання разом із траєкторією руху маніпулятора."""
    return TaskRepository(db).get_execution(execution_id)


@router.get("/warehouses/{warehouse_id}/execution-report", response_model=ExecutionReport,
            summary="Звіт виконання")
def execution_report(warehouse_id: int, user: CurrentUser, db: DbSession,
                     period_from: Annotated[datetime | None, Query(alias="from")] = None,
                     period_to: Annotated[datetime | None, Query(alias="to")] = None) -> ExecutionReport:
    """Повертає кількість виконань за результатами, частку успіху, середню тривалість і довжину шляху."""
    WarehouseRepository(db).get(warehouse_id)
    return TaskRepository(db).execution_report(warehouse_id, period_from, period_to)
