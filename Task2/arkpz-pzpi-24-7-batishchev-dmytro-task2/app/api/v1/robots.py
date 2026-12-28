"""Маршрути керування роботами (веб- і мобільний клієнти)."""
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import CurrentUser, DbSession, Locale, ManagerUser, PageParams
from app.models import CalibrationRun, Robot, RobotEvent, TelemetryRecord
from app.repositories.audit import write_audit
from app.repositories.robots import RobotRepository
from app.repositories.warehouses import WarehouseRepository
from app.schemas.common import Page
from app.schemas.robot import (CalibrationRead, RobotCreate, RobotEventRead, RobotRead, RobotRegistered,
                               RobotUpdate, TelemetryRead)

router = APIRouter(tags=["Robots"])


@router.post("/robots", response_model=RobotRegistered, status_code=status.HTTP_201_CREATED,
             summary="Реєстрація робота")
def register_robot(data: RobotCreate, user: ManagerUser, db: DbSession) -> RobotRegistered:
    """Реєструє робота й повертає ключ пристрою, який потрібно записати в налаштування IoT-клієнта."""
    WarehouseRepository(db).get(data.warehouse_id)
    robot, device_key = RobotRepository(db).register(data)
    write_audit(db, user, "create", "robot", robot.id)
    return RobotRegistered(**RobotRead.model_validate(robot).model_dump(), device_key=device_key)


@router.get("/robots", response_model=Page[RobotRead], summary="Список роботів")
def list_robots(user: CurrentUser, db: DbSession, locale: Locale, page: PageParams,
                warehouse_id: Annotated[int | None, Query()] = None) -> Page[RobotRead]:
    """Повертає роботів, за потреби лише одного складу."""
    filters = [Robot.warehouse_id == warehouse_id] if warehouse_id else []
    items, total = RobotRepository(db, locale).list(filters=filters, sort=page.sort,
                                                    limit=page.limit, offset=page.offset)
    return Page(items=items, total=total, limit=page.limit, offset=page.offset)


@router.get("/robots/{robot_id}", response_model=RobotRead, summary="Робот")
def get_robot(robot_id: int, user: CurrentUser, db: DbSession) -> Robot:
    """Повертає робота за ідентифікатором."""
    return RobotRepository(db).get(robot_id)


@router.patch("/robots/{robot_id}", response_model=RobotRead, summary="Зміна параметрів робота")
def update_robot(robot_id: int, data: RobotUpdate, user: ManagerUser, db: DbSession) -> Robot:
    """Змінює назву, стан, вантажопідйомність, швидкість або межі робочої зони."""
    repo = RobotRepository(db)
    robot = repo.update(repo.get(robot_id), data.model_dump(exclude_unset=True))
    write_audit(db, user, "update", "robot", robot_id)
    return robot


@router.post("/robots/{robot_id}/rotate-key", response_model=RobotRegistered, summary="Новий ключ пристрою")
def rotate_robot_key(robot_id: int, user: ManagerUser, db: DbSession) -> RobotRegistered:
    """Перевипускає ключ пристрою (наприклад, у разі компрометації)."""
    repo = RobotRepository(db)
    robot = repo.get(robot_id)
    device_key = repo.rotate_device_key(robot)
    write_audit(db, user, "rotate_key", "robot", robot_id)
    return RobotRegistered(**RobotRead.model_validate(robot).model_dump(), device_key=device_key)


@router.delete("/robots/{robot_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Видалення робота")
def delete_robot(robot_id: int, user: ManagerUser, db: DbSession) -> None:
    """Видаляє робота разом із його телеметрією."""
    repo = RobotRepository(db)
    repo.delete(repo.get(robot_id))
    write_audit(db, user, "delete", "robot", robot_id)


@router.get("/robots/{robot_id}/telemetry", response_model=list[TelemetryRead], summary="Телеметрія робота")
def list_telemetry(robot_id: int, user: CurrentUser, db: DbSession,
                   limit: Annotated[int, Query(ge=1, le=500)] = 50) -> list[TelemetryRecord]:
    """Повертає останні записи телеметрії."""
    repo = RobotRepository(db)
    repo.get(robot_id)
    return repo.telemetry(robot_id, limit)


@router.get("/robots/{robot_id}/events", response_model=list[RobotEventRead], summary="Події безпеки робота")
def list_events(robot_id: int, user: CurrentUser, db: DbSession,
                limit: Annotated[int, Query(ge=1, le=500)] = 50) -> list[RobotEvent]:
    """Повертає апаратні зупинки, порушення зони та інші події робота."""
    repo = RobotRepository(db)
    repo.get(robot_id)
    return repo.events(robot_id, limit)


@router.post("/robots/{robot_id}/calibrations", response_model=CalibrationRead,
             status_code=status.HTTP_201_CREATED, summary="Запуск калібрування")
def request_calibration(robot_id: int, user: CurrentUser, db: DbSession) -> CalibrationRun:
    """Ставить запит на калібрування; робот виконає його локально і надішле результат."""
    repo = RobotRepository(db)
    run = repo.request_calibration(repo.get(robot_id), user)
    write_audit(db, user, "request_calibration", "robot", robot_id)
    return run


@router.get("/robots/{robot_id}/calibrations", response_model=list[CalibrationRead],
            summary="Історія калібрувань")
def list_calibrations(robot_id: int, user: CurrentUser, db: DbSession) -> list[CalibrationRun]:
    """Повертає всі запуски калібрування робота."""
    repo = RobotRepository(db)
    repo.get(robot_id)
    return repo.calibrations(robot_id)
