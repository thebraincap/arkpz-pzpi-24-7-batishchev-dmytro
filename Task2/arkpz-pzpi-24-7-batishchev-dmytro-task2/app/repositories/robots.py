"""Репозиторій роботів, телеметрії, подій безпеки та калібрувань."""
from datetime import datetime, timezone

from sqlalchemy import select

from app.core.errors import AppError, ConflictError
from app.core.security import generate_device_key, hash_device_key
from app.models import CalibrationRun, Robot, RobotEvent, TelemetryRecord, User
from app.models.enums import CalibrationStatus, RobotEventType, RobotStatus
from app.repositories.base import Repository
from app.schemas.robot import CalibrationReport, RobotCreate, RobotEventCreate, TelemetryCreate

# Події, після яких робот має зупинитися до явного відновлення.
STOPPING_EVENTS = frozenset({RobotEventType.EMERGENCY_STOP, RobotEventType.ZONE_INTRUSION,
                             RobotEventType.LIMIT_SWITCH})
FINAL_CALIBRATION = frozenset({CalibrationStatus.COMPLETED, CalibrationStatus.FAILED})


def _utc_now() -> datetime:
    """Поточний час в UTC."""
    return datetime.now(timezone.utc)


class RobotRepository(Repository[Robot]):
    """Доступ до даних роботів."""

    model = Robot
    entity_name = "Robot"
    sortable_fields = {"name": Robot.name, "serial_number": Robot.serial_number,
                       "status": Robot.status, "last_seen_at": Robot.last_seen_at}
    text_fields = frozenset({"name"})

    def register(self, data: RobotCreate) -> tuple[Robot, str]:
        """Реєструє робота і повертає його разом із відкритим ключем пристрою."""
        self.ensure_unique(Robot.serial_number, data.serial_number)
        device_key = generate_device_key()
        robot = Robot(**data.model_dump(), device_key_hash=hash_device_key(device_key))
        return self.add(robot), device_key

    def find_by_device_key(self, device_key: str) -> Robot | None:
        """Знаходить робота за ключем пристрою (порівнюються хеші)."""
        return self.session.scalar(select(Robot).where(Robot.device_key_hash == hash_device_key(device_key)))

    def rotate_device_key(self, robot: Robot) -> str:
        """Генерує новий ключ пристрою; старий одразу стає недійсним."""
        device_key = generate_device_key()
        self.update(robot, {"device_key_hash": hash_device_key(device_key)})
        return device_key

    # ---------------------------------------------------------------- телеметрія
    def save_telemetry(self, robot: Robot, data: TelemetryCreate) -> TelemetryRecord:
        """Зберігає телеметрію та оновлює стан робота і час останнього зв'язку."""
        record = TelemetryRecord(robot_id=robot.id, **data.model_dump(exclude={"software_version"}))
        if not robot.emergency_stopped:
            robot.status = RobotStatus(data.state)
        robot.last_seen_at = _utc_now()
        if data.software_version:
            robot.software_version = data.software_version
        return self.add(record)

    def telemetry(self, robot_id: int, limit: int) -> list[TelemetryRecord]:
        """Повертає останні записи телеметрії робота (найновіші першими)."""
        query = (select(TelemetryRecord).where(TelemetryRecord.robot_id == robot_id)
                 .order_by(TelemetryRecord.recorded_at.desc(), TelemetryRecord.id.desc()).limit(limit))
        return list(self.session.scalars(query))

    # ---------------------------------------------------------------- події безпеки
    def save_event(self, robot: Robot, data: RobotEventCreate) -> RobotEvent:
        """Зберігає подію; апаратна зупинка блокує робота до події «resumed»."""
        event = RobotEvent(robot_id=robot.id, **data.model_dump())
        if data.event_type in STOPPING_EVENTS:
            robot.emergency_stopped = True
            robot.status = RobotStatus.ERROR
        elif data.event_type == RobotEventType.RESUMED:
            robot.emergency_stopped = False
            robot.status = RobotStatus.IDLE
        robot.last_seen_at = _utc_now()
        return self.add(event)

    def events(self, robot_id: int, limit: int) -> list[RobotEvent]:
        """Повертає останні події робота."""
        query = (select(RobotEvent).where(RobotEvent.robot_id == robot_id)
                 .order_by(RobotEvent.created_at.desc(), RobotEvent.id.desc()).limit(limit))
        return list(self.session.scalars(query))

    # ---------------------------------------------------------------- калібрування
    def request_calibration(self, robot: Robot, user: User) -> CalibrationRun:
        """Створює запит на калібрування; одночасно може бути лише один активний."""
        active = self.session.scalar(select(CalibrationRun.id).where(
            CalibrationRun.robot_id == robot.id, CalibrationRun.status.not_in(FINAL_CALIBRATION)))
        if active is not None:
            raise ConflictError("already_exists", entity="Calibration", value=active)
        run = CalibrationRun(robot_id=robot.id, requested_by_id=user.id)
        self.session.add(run)
        self.session.commit()
        self.session.refresh(run)
        return run

    def calibrations(self, robot_id: int) -> list[CalibrationRun]:
        """Повертає історію калібрувань робота (найновіші першими)."""
        query = (select(CalibrationRun).where(CalibrationRun.robot_id == robot_id)
                 .order_by(CalibrationRun.id.desc()))
        return list(self.session.scalars(query))

    def next_calibration(self, robot: Robot) -> CalibrationRun | None:
        """Повертає найстаріший запит на калібрування для робота."""
        return self.session.scalar(select(CalibrationRun).where(
            CalibrationRun.robot_id == robot.id, CalibrationRun.status == CalibrationStatus.REQUESTED)
            .order_by(CalibrationRun.id))

    def report_calibration(self, run: CalibrationRun, data: CalibrationReport) -> CalibrationRun:
        """Оновлює стан калібрування за звітом IoT-клієнта."""
        if run.status in FINAL_CALIBRATION:
            raise AppError("calibration_not_active")
        run.status = data.status
        if data.status == CalibrationStatus.RUNNING:
            run.started_at = _utc_now()
        else:
            run.started_at = run.started_at or _utc_now()
            run.finished_at = _utc_now()
            run.result = data.result
        self.session.commit()
        self.session.refresh(run)
        return run
