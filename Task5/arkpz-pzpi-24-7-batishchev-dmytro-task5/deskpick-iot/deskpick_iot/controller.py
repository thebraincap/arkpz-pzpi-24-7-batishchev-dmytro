"""Контролер IoT-клієнта: цикл роботи, виконання роботозавдань, калібрування, телеметрія.

Контролер поєднує бізнес-логіку (рух, безпека, фільтрація, перевірка відбору, калібрування)
з обладнанням (HAL) і сервером (REST-клієнт + локальний буфер). Усі рухи проходять через
метод move(), який перевіряє робочу зону, будує трапецієподібний профіль швидкості й під час
руху контролює аварійну кнопку, кінцеві вимикачі та появу сторонніх об'єктів.
"""
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from deskpick_iot import __version__
from deskpick_iot.config import Config, ConfigStore, set_value
from deskpick_iot.hal.base import Hardware
from deskpick_iot.i18n import length, t
from deskpick_iot.logic.calibration import assess, corrected_steps, least_squares
from deskpick_iot.logic.filters import DistancePipeline, MedianFilter, robust_mean
from deskpick_iot.logic.motion import Vector, downsample, path_length, plan_move, sample
from deskpick_iot.logic.picking import CountEstimate, estimate_units, pick_height, verify_pick
from deskpick_iot.logic.safety import (Box, IntrusionDetector, MotionRejected, SafetyMonitor, SafetyState,
                                       WorkZone)
from deskpick_iot.net.client import DeviceApiError, DeviceClient
from deskpick_iot.net.outbox import Outbox

SAFETY_EVENT = {SafetyState.INTRUSION: "zone_intrusion", SafetyState.EMERGENCY_STOP: "emergency_stop",
                SafetyState.LIMIT_SWITCH: "limit_switch"}


class SafetyStop(Exception):
    """Рух зупинено системою безпеки."""

    def __init__(self, state: SafetyState, position: Vector) -> None:
        super().__init__(state.value)
        self.state = state
        self.position = position

    @property
    def code(self) -> str:
        """Код події для сервера."""
        return SAFETY_EVENT[self.state]


class StepFailure(Exception):
    """Крок відбору не виконано (нестача, зрив захоплення, невідповідність мітки чи кількості)."""

    def __init__(self, code: str, details: dict | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.details = details or {}


@dataclass
class TaskReport:
    """Підсумок виконання роботозавдання (те, що надсилається на сервер)."""

    task_id: int
    execution_id: int
    result: str
    picked_units: int
    error_code: str | None
    steps: list[dict[str, Any]] = field(default_factory=list)
    trajectory: list[dict[str, float]] = field(default_factory=list)
    path_mm: float = 0.0
    duration_s: float = 0.0


class Controller:
    """Головна логіка IoT-клієнта."""

    def __init__(self, config: Config, hardware: Hardware, client: DeviceClient, outbox: Outbox,
                 store: ConfigStore | None = None, log: Callable[[str], None] = print) -> None:
        self.config = config
        self.hw = hardware
        self.client = client
        self.outbox = outbox
        self.store = store
        self.log = log
        self.lock = threading.RLock()
        self.safety = SafetyMonitor()
        self.position: Vector = (0.0, 0.0, config.hardware.z_safe_mm)
        self.status = "idle"
        self.device: dict[str, Any] = {}
        self.cells: dict[int, dict] = {}
        self.last_distance: float | None = None
        self.last_telemetry = -1e9
        self.trajectory: list[tuple[float, Vector]] = []
        self.trajectory_t0 = 0.0
        self.recording = False
        self.last_report: TaskReport | None = None
        self.zone = WorkZone((450.0, 350.0, 120.0), config.safety.zone_margin_mm)
        self._configure_filters()

    # ---------------------------------------------------------------- налаштування
    def _configure_filters(self) -> None:
        """Створює фільтри та детектор згідно з поточною конфігурацією."""
        s, sf = self.config.sensor, self.config.safety
        self.measure_filter = DistancePipeline(s.median_window, s.kalman_q, s.kalman_r)
        # Для безпеки важлива мала затримка: лише короткий медіанний фільтр (без інерційного Калмана).
        self.transit_filter = MedianFilter(3)
        self.intrusion = IntrusionDetector(sf.intrusion_threshold_mm, sf.intrusion_hysteresis_mm,
                                           sf.intrusion_confirm_samples)

    @property
    def language(self) -> str:
        return self.config.ui.language

    def apply_config(self, config: Config, persist: bool = True) -> None:
        """Застосовує нову конфігурацію без перезапуску (наприклад, з локального API)."""
        with self.lock:
            self.config = config
            self.hw.steps_per_mm.update(x=config.hardware.steps_per_mm_x, y=config.hardware.steps_per_mm_y,
                                        z=config.hardware.steps_per_mm_z)
            self._configure_filters()
            self._build_zone()
            if persist and self.store is not None:
                self.store.save(config)

    def sync_with_server(self) -> dict:
        """Отримує межі робочої зони, швидкість і пункт пакування з сервера та карту комірок."""
        self.device = self.client.me()
        if self.device.get("emergency_stopped") and self.safety.can_move:
            # Сервер пам'ятає незняту зупинку: до явного відновлення робот не рухається.
            self.safety.trip(SafetyState.EMERGENCY_STOP, "latched on server")
        self.cells = {c["id"]: c for c in self.client.cells()}
        self._build_zone()
        loader = getattr(self.hw, "load_cells", None)
        if loader is not None and not getattr(self.hw, "cells", None):
            loader(list(self.cells.values()))
        return self.device

    def _build_zone(self) -> None:
        """Формує дозволену зону з меж, отриманих від сервера, та заборонених областей конфігурації."""
        size = (float(self.device.get("workspace_x_mm", 450)), float(self.device.get("workspace_y_mm", 350)),
                float(self.device.get("workspace_z_mm", 120)))
        keep_out = [Box(tuple(z[0]), tuple(z[1])) for z in self.config.safety.keep_out_zones]
        self.zone = WorkZone(size, self.config.safety.zone_margin_mm, keep_out)

    @property
    def speed(self) -> float:
        """Робоча швидкість осі: менша з локального ліміту та ліміту, заданого на сервері."""
        return min(self.config.hardware.max_speed_mm_s, float(self.device.get("max_speed_mm_s", 1e9)))

    # ---------------------------------------------------------------- зв'язок
    def _send(self, kind: str, payload: dict) -> None:
        if kind == "telemetry":
            self.client.telemetry(payload)
        else:
            self.client.event(payload)

    def deliver(self, kind: str, payload: dict) -> None:
        """Надсилає повідомлення; за відсутності зв'язку кладе його в локальний буфер."""
        try:
            if len(self.outbox):
                sent = self.outbox.flush(self._send)
                self.log(t("outbox_flushed", self.language, count=sent))
            self._send(kind, payload)
        except DeviceApiError as error:
            if not error.retryable:
                raise
            self.outbox.put(kind, payload)
            self.log(t("buffered", self.language, error=error, count=len(self.outbox)))

    def telemetry_payload(self) -> dict:
        """Поточний стан для телеметрії."""
        temperature = self.hw.cpu_temperature_c()
        state = "error" if not self.safety.can_move else ("busy" if self.status == "busy" else "idle")
        return {"state": state, "x_mm": round(self.position[0], 2), "y_mm": round(self.position[1], 2),
                "z_mm": round(self.position[2], 2),
                "distance_mm": round(self.last_distance, 1) if self.last_distance is not None else None,
                "cpu_temperature_c": temperature, "software_version": __version__,
                "error_code": self.safety.state.value if not self.safety.can_move else None,
                "extra": {"outbox": len(self.outbox), "safety": self.safety.state.value}}

    def send_telemetry(self, force: bool = False) -> None:
        """Надсилає телеметрію з періодом telemetry_interval_s; контролює перегрів процесора."""
        now = time.monotonic()  # реальний час: модельний годинник симулятора стоїть, поки робот не рухається
        if not force and now - self.last_telemetry < self.config.server.telemetry_interval_s:
            return
        self.last_telemetry = now
        payload = self.telemetry_payload()
        temperature = payload["cpu_temperature_c"]
        if temperature is not None and temperature > self.config.safety.max_cpu_temp_c:
            self.log(t("cpu_hot", self.language, temp=temperature))
        self.deliver("telemetry", payload)

    def report_event(self, event_type: str, details: dict | None = None) -> None:
        """Надсилає подію безпеки (через буфер, якщо зв'язку немає)."""
        x, y, z = self.position
        self.deliver("event", {"event_type": event_type, "x_mm": round(x, 2), "y_mm": round(y, 2),
                               "z_mm": round(z, 2), "details": details})

    # ---------------------------------------------------------------- рух і датчики
    def _check_hardware(self) -> None:
        """Перевіряє аварійну кнопку та кінцеві вимикачі."""
        if self.hw.estop_pressed():
            self.safety.trip(SafetyState.EMERGENCY_STOP, "button")
        axis = self.hw.limit_triggered()
        if axis:
            self.safety.trip(SafetyState.LIMIT_SWITCH, axis)
        if not self.safety.can_move:
            raise SafetyStop(self.safety.state, self.position)

    def move(self, target: Vector, check_zone: bool = True) -> None:
        """Безпечне переміщення: перевірка зони, профіль швидкості, контроль під час руху.

        check_zone=False використовується лише для відходу від кінцевих вимикачів після виходу в нуль:
        точка «нуля» лежить за межею запасу зони, а відхід спрямований усередину зони.
        """
        with self.lock:
            self._check_hardware()
            if check_zone:
                self.zone.check_segment(self.position, target)
            hw = self.config.hardware
            move = plan_move(self.position, target, self.speed, hw.max_accel_mm_s2)
            transit = abs(self.position[2] - hw.z_safe_mm) < 1 and abs(target[2] - hw.z_safe_mm) < 1
            if transit:
                self.transit_filter = MedianFilter(3)
            start = self.hw.now()
            samples = sample(move, hw.trajectory_dt_s, start)
            previous_time = start
            for moment, point in samples[1:]:
                self.hw.move_to(point, max(0.0, moment - previous_time))
                previous_time = moment
                self.position = point
                if self.recording:
                    self.trajectory.append((self.hw.now() - self.trajectory_t0, point))
                if transit:
                    distance = self.transit_filter.update(self.hw.read_distance_mm())
                    self.last_distance = distance
                    if self.intrusion.update(distance):
                        self.safety.trip(SafetyState.INTRUSION, f"object at {distance:.0f} mm")
                self._check_hardware()

    def measure_distance(self) -> float:
        """Серія вимірів через медіанний фільтр і фільтр Калмана; результат – усічене середнє."""
        self.measure_filter.reset()
        values = [self.measure_filter.update(self.hw.read_distance_mm())
                  for _ in range(self.config.sensor.samples_per_measurement)]
        self.last_distance = robust_mean(values[len(values) // 3:])  # перші значення – перехідний процес
        return self.last_distance

    def count_units(self, cell: dict) -> CountEstimate | None:
        """Оцінює кількість одиниць у комірці під голівкою (якщо відома висота одиниці)."""
        height = cell.get("unit_height_mm")
        distance = self.measure_distance()
        if not height:
            return None
        return estimate_units(distance, self.config.hardware.sensor_floor_distance_mm, height)

    # ---------------------------------------------------------------- виконання завдання
    def execute_task(self, task: dict) -> TaskReport:
        """Виконує роботозавдання (рейс) і надсилає звіт із траєкторією на сервер."""
        hw = self.config.hardware
        steps = sorted(task["steps"], key=lambda s: s["sequence_no"])
        self.log(t("task_received", self.language, task=task["id"], trip=task.get("trip_no", 1),
                   trips=task.get("trip_count", 1), steps=len(steps)))
        if any(s["cell_id"] not in self.cells for s in steps):
            self.cells = {c["id"]: c for c in self.client.cells()}
        execution = self.client.start_task(task["id"])
        self.status, self.recording = "busy", True
        self.trajectory, self.trajectory_t0 = [(0.0, self.position)], self.hw.now()
        report = TaskReport(task["id"], execution["id"], "success", 0, None)
        packing = (float(self.device.get("packing_x_mm", 0)), float(self.device.get("packing_y_mm", 0)))
        packing_point = (max(packing[0], self.zone.allowed.min[0]), max(packing[1], self.zone.allowed.min[1]),
                         hw.z_safe_mm)
        try:
            for number, step in enumerate(steps, start=1):
                report.picked_units += self._execute_step(number, step, task["id"], report)
            self.move(packing_point)
            self.hw.unload_tray()
        except SafetyStop as stop:
            report.result, report.error_code = "aborted", stop.code
            self.log(t("safety_stop", self.language, reason=stop.code))
            self.report_event(stop.code, {"task_id": task["id"], "reason": self.safety.reason})
        except MotionRejected as rejected:
            report.result, report.error_code = "failed", "motion_rejected"
            self.log(t("motion_rejected", self.language, reason=rejected.reason))
            self.report_event("motion_rejected", {"reason": rejected.reason, "target": list(rejected.target)})
        except StepFailure as failure:
            report.result = "partial" if report.picked_units else "failed"
            report.error_code = failure.code
            report.steps.append({"error": failure.code, **failure.details})
            self.log(t("step_failed", self.language, code=failure.code,
                       details=", ".join(f"{k}={v}" for k, v in failure.details.items())))
            try:  # відібране вже лежить у лотку – доставляємо його до пакування
                self.move(packing_point)
                self.hw.unload_tray()
            except (SafetyStop, MotionRejected):
                report.result = "aborted"
        finally:
            self.recording = False
            self.status = "idle"
        self._finish(report)
        return report

    def _execute_step(self, number: int, step: dict, task_id: int, report: TaskReport) -> int:
        """Виконує крок відбору: мітка, підрахунок до, захоплення qty одиниць, підрахунок після."""
        hw, picking = self.config.hardware, self.config.picking
        cell = self.cells[step["cell_id"]]
        quantity = step["quantity"]
        self.log(t("step", self.language, n=number, cell=cell["code"], qty=quantity))
        above = (float(cell["x_mm"]), float(cell["y_mm"]), hw.z_safe_mm)
        self.move(above)

        frame = self.hw.capture()
        matched = frame.code == cell["label_code"]
        self.log(t("scan", self.language, code=frame.code or "—", result="OK" if matched else "✗"))
        try:
            self.client.scan(frame.code or "UNREADABLE", task_id, self.last_distance, frame.jpeg)
        except DeviceApiError as error:
            self.log(t("server_unreachable", self.language, error=error))
        if not matched:
            raise StepFailure("label_mismatch", {"cell": cell["code"], "read": frame.code})

        before = self.count_units(cell)
        if picking.verify_count and before is not None and before.confidence >= picking.min_confidence \
                and before.units < quantity:
            raise StepFailure("item_not_found", {"cell": cell["code"], "expected": quantity,
                                                 "detected": before.units})
        picked = 0
        for _ in range(quantity):
            z_pick = pick_height(hw.z_safe_mm, self.measure_distance(), hw.grip_offset_mm)
            self.move((above[0], above[1], z_pick))
            gripped = any(self.hw.grip() for _ in range(picking.max_grip_attempts))
            self.move(above)
            if not gripped:
                raise StepFailure("grip_failed", {"cell": cell["code"], "picked": picked})
            self.hw.drop_to_tray()
            picked += 1

        after = self.count_units(cell)
        entry: dict[str, Any] = {"step": number, "cell": cell["code"], "quantity": quantity, "picked": picked}
        if before is not None and after is not None:
            verification = verify_pick(before, after, quantity)
            self.log(t("count", self.language, before=before.units, after=after.units,
                       confidence=verification.confidence))
            entry.update(before=before.units, after=after.units, confidence=verification.confidence,
                         verified=verification.ok)
            if picking.verify_count and not verification.ok and verification.confidence >= picking.min_confidence:
                report.steps.append(entry)
                raise StepFailure("weight_mismatch", {"cell": cell["code"], "expected": quantity,
                                                      "detected": verification.picked})
        report.steps.append(entry)
        return picked

    def _finish(self, report: TaskReport) -> None:
        """Надсилає результат виконання з траєкторією (зменшеною до max_trajectory_points)."""
        points = downsample(self.trajectory, self.config.hardware.max_trajectory_points)
        report.trajectory = [{"t": round(moment, 3), "x": round(p[0], 2), "y": round(p[1], 2), "z": round(p[2], 2)}
                             for moment, p in points]
        report.path_mm = round(path_length([p for _, p in self.trajectory]), 1)
        report.duration_s = round(self.trajectory[-1][0], 2) if self.trajectory else 0.0
        payload = {"result": report.result, "picked_units": report.picked_units, "error_code": report.error_code,
                   "details": {"steps": report.steps, "software_version": __version__,
                               "safety": self.safety.state.value},
                   "trajectory": {"points": report.trajectory} if len(report.trajectory) >= 2 else None}
        self.client.finish_execution(report.execution_id, payload)
        self.last_report = report
        self.log(t("task_done", self.language, task=report.task_id, result=report.result,
                   units=report.picked_units, path=length(report.path_mm, self.config.ui.units, self.language),
                   duration=report.duration_s))

    # ---------------------------------------------------------------- калібрування
    def calibrate(self, run_id: int | None = None) -> dict:
        """Вихід у нуль, вимірювання еталонних міток камерою, МНК-оцінка масштабу осей X і Y."""
        self.log(t("calibration_started", self.language, run=run_id or "local"))
        if run_id is not None:
            self.client.report_calibration(run_id, "running")
        hw = self.config.hardware
        try:
            self.home()
            references = self._reference_cells()
            commanded = {"x": [], "y": []}
            measured = {"x": [], "y": []}
            for cell in references:
                self.move((float(cell["x_mm"]), float(cell["y_mm"]), hw.z_safe_mm))
                frame = self.hw.capture()
                if frame.code != cell["label_code"]:
                    continue
                for axis, offset, key in (("x", frame.offset_x_mm, "x_mm"), ("y", frame.offset_y_mm, "y_mm")):
                    commanded[axis].append(float(cell[key]))
                    measured[axis].append(float(cell[key]) - offset)   # фактична позиція голівки
            fits = {axis: least_squares(commanded[axis], measured[axis]) for axis in ("x", "y")}
        except (SafetyStop, MotionRejected, ValueError) as error:
            if run_id is not None:
                self.client.report_calibration(run_id, "failed", {"error": str(error)})
            raise
        quality = assess(fits)
        result: dict[str, Any] = {axis: {"scale": f.scale, "offset_mm": f.offset, "rms_mm": f.rms_mm,
                                         "samples": f.samples} for axis, f in fits.items()}
        result.update(accepted=quality.accepted, reason=quality.reason)
        if quality.accepted:
            config = self.config
            for axis, fit in fits.items():
                current = getattr(config.hardware, f"steps_per_mm_{axis}")
                config = set_value(config, f"hardware.steps_per_mm_{axis}", corrected_steps(current, fit))
            result["steps_per_mm"] = {"x": config.hardware.steps_per_mm_x, "y": config.hardware.steps_per_mm_y}
            self.apply_config(config)
        self.log(t("calibration_done", self.language, x=self.config.hardware.steps_per_mm_x,
                   y=self.config.hardware.steps_per_mm_y, rms=max(f.rms_mm for f in fits.values()),
                   verdict=t("accepted" if quality.accepted else "rejected", self.language)))
        if run_id is not None:
            self.client.report_calibration(run_id, "completed" if quality.accepted else "failed", result)
        return result

    def home(self) -> None:
        """Вихід у нуль за кінцевими вимикачами і підйом на безпечну висоту."""
        self.position = self.hw.home()
        low = self.zone.allowed.min
        target = (max(self.position[0], low[0]), max(self.position[1], low[1]), self.config.hardware.z_safe_mm)
        if target != self.position:
            self.move(target, check_zone=False)

    def _reference_cells(self) -> list[dict]:
        """Еталонні мітки: комірки, найбільш рознесені по осях (кути сітки та центр)."""
        cells = [c for c in self.cells.values() if c.get("is_active", True)]
        if len(cells) < 2:
            raise ValueError("at least two cells are needed for calibration")
        chosen = {min(cells, key=lambda c: c["x_mm"] + c["y_mm"])["id"],
                  max(cells, key=lambda c: c["x_mm"] + c["y_mm"])["id"],
                  min(cells, key=lambda c: c["x_mm"] - c["y_mm"])["id"],
                  max(cells, key=lambda c: c["x_mm"] - c["y_mm"])["id"]}
        ordered = sorted((self.cells[i] for i in chosen), key=lambda c: (c["y_mm"], c["x_mm"]))
        return ordered

    # ---------------------------------------------------------------- безпека
    def emergency_stop(self, reason: str = "local_api") -> None:
        """Програмна аварійна зупинка (з локального API)."""
        if self.safety.trip(SafetyState.EMERGENCY_STOP, reason):
            self.report_event("emergency_stop", {"source": reason})
            self.log(t("safety_stop", self.language, reason=reason))

    def resume(self) -> bool:
        """Відновлення після зупинки: лише якщо апаратну кнопку відпущено."""
        if not self.safety.resume(not self.hw.estop_pressed()):
            self.log(t("resume_refused", self.language))
            return False
        self.intrusion.active, self.intrusion.counter = False, 0
        self.report_event("resumed", None)
        self.log(t("resumed", self.language))
        return True

    # ---------------------------------------------------------------- цикл роботи
    def cycle(self) -> str:
        """Одна ітерація: телеметрія, калібрування за запитом, наступне завдання."""
        self.send_telemetry()
        if not self.safety.can_move:
            return "stopped"
        run = self.client.next_calibration()
        if run is not None:
            self.calibrate(run["id"])
            return "calibrated"
        task = self.client.next_task()
        if task is None:
            return "idle"
        self.execute_task(task)
        self.send_telemetry(force=True)
        return "task"

    def run_forever(self, stop: threading.Event) -> None:
        """Основний цикл до сигналу зупинки; збої мережі не завершують роботу."""
        online = True
        while not stop.is_set():
            try:
                outcome = self.cycle()
                if not online:
                    self.log(t("server_reachable", self.language))
                online = True
            except DeviceApiError as error:
                if online:  # повідомляємо лише про зміну стану зв'язку, а не кожні poll_interval_s
                    self.log(t("server_unreachable", self.language, error=error))
                online, outcome = False, "offline"
            if outcome in ("idle", "stopped", "offline"):
                stop.wait(self.config.server.poll_interval_s)
