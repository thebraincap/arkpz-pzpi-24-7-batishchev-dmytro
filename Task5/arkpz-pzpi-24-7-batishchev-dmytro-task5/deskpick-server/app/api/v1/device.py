"""Маршрути IoT-клієнта (Raspberry Pi маніпулятора). Автентифікація – заголовок X-Device-Key."""
from typing import Annotated

from fastapi import APIRouter, File, Form, Response, UploadFile, status

from app.api.deps import CurrentRobot, DbSession
from app.core.config import settings
from app.core.errors import NotFoundError
from app.core.storage import save_image
from app.models import CalibrationRun, Warehouse, RobotEvent, RobotTask, ScanRecord, TaskExecution, TelemetryRecord
from app.models.enums import ExecutionResult
from app.repositories.inspection import ScanRepository
from app.repositories.robots import RobotRepository
from app.repositories.tasks import TaskRepository
from app.repositories.warehouses import CellRepository
from app.schemas.inspection import ScanRead
from app.schemas.robot import (CalibrationRead, CalibrationReport, DeviceConfigRead, RobotEventCreate, RobotEventRead,
                               RobotRead, TelemetryCreate, TelemetryRead)
from app.schemas.warehouse import DeviceCellRead
from app.schemas.tasks import ExecutionDetail, ExecutionFinish, ExecutionRead, TaskRead
from app.services.explanations import failure_facts, rule_based_text

router = APIRouter(prefix="/device", tags=["Device (IoT)"])


@router.get("/me", response_model=DeviceConfigRead, summary="Конфігурація робота")
def device_config(robot: CurrentRobot, db: DbSession) -> DeviceConfigRead:
    """Повертає параметри робота (межі робочої зони, швидкість, вантажопідйомність) і пункт пакування."""
    warehouse = db.get(Warehouse, robot.warehouse_id)
    return DeviceConfigRead(**RobotRead.model_validate(robot).model_dump(),
                            packing_x_mm=warehouse.packing_x_mm, packing_y_mm=warehouse.packing_y_mm,
                            cell_pitch_mm=warehouse.cell_pitch_mm, warehouse_time_zone=warehouse.time_zone)


@router.get("/cells", response_model=list[DeviceCellRead], summary="Комірки складу робота")
def device_cells(robot: CurrentRobot, db: DbSession) -> list[DeviceCellRead]:
    """Повертає координати, QR-мітки комірок і параметри товару (висота одиниці – для перевірки
    кількості датчиком відстані, маса – для контролю вантажопідйомності)."""
    return [DeviceCellRead.from_cell(c) for c in CellRepository(db).list_for_warehouse(robot.warehouse_id)]


@router.post("/telemetry", response_model=TelemetryRead, status_code=status.HTTP_201_CREATED,
             summary="Надсилання телеметрії")
def post_telemetry(data: TelemetryCreate, robot: CurrentRobot, db: DbSession) -> TelemetryRecord:
    """Приймає стан, координати, відстань від датчика і температуру процесора."""
    return RobotRepository(db).save_telemetry(robot, data)


@router.post("/events", response_model=RobotEventRead, status_code=status.HTTP_201_CREATED,
             summary="Подія безпеки")
def post_event(data: RobotEventCreate, robot: CurrentRobot, db: DbSession) -> RobotEvent:
    """Фіксує апаратну зупинку, порушення зони, спрацювання кінцевого вимикача або відновлення."""
    return RobotRepository(db).save_event(robot, data)


@router.get("/tasks/next", response_model=TaskRead | None, summary="Наступне завдання")
def next_task(robot: CurrentRobot, db: DbSession, response: Response) -> RobotTask | None:
    """Повертає наступне призначене завдання або 204, якщо черга порожня."""
    task = TaskRepository(db).next_for_robot(robot)
    if task is None:
        response.status_code = status.HTTP_204_NO_CONTENT
    return task


@router.post("/tasks/{task_id}/start", response_model=ExecutionRead, status_code=status.HTTP_201_CREATED,
             summary="Початок виконання")
def start_task(task_id: int, robot: CurrentRobot, db: DbSession) -> TaskExecution:
    """Створює архівний запис виконання і переводить завдання в стан «in_progress»."""
    repo = TaskRepository(db)
    return repo.start(repo.get(task_id), robot)


@router.post("/executions/{execution_id}/finish", response_model=ExecutionDetail,
             summary="Завершення виконання")
def finish_execution(execution_id: int, data: ExecutionFinish, robot: CurrentRobot,
                     db: DbSession) -> TaskExecution:
    """Приймає результат і траєкторію руху; оновлює залишки, завдання та замовлення."""
    repo = TaskRepository(db)
    execution = repo.finish(repo.get_execution(execution_id), robot, data)
    if execution.result != ExecutionResult.SUCCESS:
        # Миттєве пояснення на правилах (без звернення до LLM, щоб не затримувати IoT-клієнт).
        execution.explanation = rule_based_text(failure_facts(db, execution), settings.default_locale)
        db.commit()
        db.refresh(execution)
    return execution


@router.post("/scans", response_model=ScanRead, status_code=status.HTTP_201_CREATED,
             summary="Сканування камерою")
def post_scan(robot: CurrentRobot, db: DbSession,
              code: Annotated[str, Form(min_length=1, max_length=60)],
              task_id: Annotated[int | None, Form()] = None,
              distance_mm: Annotated[float | None, Form(ge=0, le=5000)] = None,
              image: Annotated[UploadFile | None, File()] = None) -> ScanRecord:
    """Зберігає розпізнаний код мітки, відстань до об'єкта і кадр камери (необов'язково)."""
    image_path = save_image(image, "scans") if image is not None else None
    return ScanRepository(db).scan_by_robot(robot, code, task_id, distance_mm, image_path)


@router.get("/calibrations/next", response_model=CalibrationRead | None, summary="Запит на калібрування")
def next_calibration(robot: CurrentRobot, db: DbSession, response: Response) -> CalibrationRun | None:
    """Повертає найстаріший запит на калібрування або 204."""
    run = RobotRepository(db).next_calibration(robot)
    if run is None:
        response.status_code = status.HTTP_204_NO_CONTENT
    return run


@router.post("/calibrations/{run_id}", response_model=CalibrationRead, summary="Результат калібрування")
def report_calibration(run_id: int, data: CalibrationReport, robot: CurrentRobot,
                       db: DbSession) -> CalibrationRun:
    """Оновлює стан калібрування (running, completed або failed) і зберігає результати."""
    run = db.get(CalibrationRun, run_id)
    if run is None or run.robot_id != robot.id:
        raise NotFoundError("Calibration", run_id)
    return RobotRepository(db).report_calibration(run, data)
