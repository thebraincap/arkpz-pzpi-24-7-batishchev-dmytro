"""Спільні фікстури: фіктивний сервер (у пам'яті), симулятор і контролер."""
import pytest

from deskpick_iot.config import Config
from deskpick_iot.controller import Controller
from deskpick_iot.hal.sim import Faults, SimulatedHardware
from deskpick_iot.net.client import DeviceApiError
from deskpick_iot.net.outbox import Outbox

CELL_PITCH = 70


def make_cells() -> list[dict]:
    """Сітка 4×6 з кроком 70 мм, як у демонстраційному складі."""
    cells, products = [], {1: ("LED", 5, 4), 5: ("SG90", 10, 6), 9: ("N20", 12, 3), 13: ("ESP32", 7, 0)}
    for row in range(4):
        for column in range(6):
            number = row * 6 + column
            sku, height, quantity = products.get(number, (None, None, 0))
            cells.append({"id": number + 1, "code": f"{'ABCD'[row]}{column + 1}",
                          "label_code": f"DP1-{'ABCD'[row]}{column + 1}",
                          "x_mm": 35 + column * CELL_PITCH, "y_mm": 35 + row * CELL_PITCH, "is_active": True,
                          "product_sku": sku, "unit_height_mm": height, "quantity": quantity})
    return cells


class FakeServer:
    """Імітація REST API пристрою: зберігає все, що надсилає клієнт."""

    def __init__(self) -> None:
        self.cell_data = make_cells()
        self.device = {"id": 1, "name": "Picker-1", "serial_number": "DP-0001", "workspace_x_mm": 450,
                       "workspace_y_mm": 350, "workspace_z_mm": 120, "max_speed_mm_s": 80,
                       "packing_x_mm": 0, "packing_y_mm": 300, "emergency_stopped": False}
        self.tasks: list[dict] = []
        self.calibrations: list[dict] = []
        self.telemetry_log: list[dict] = []
        self.events: list[dict] = []
        self.scans: list[dict] = []
        self.finished: list[dict] = []
        self.calibration_reports: list[tuple] = []
        self.offline = False

    def _check(self) -> None:
        if self.offline:
            raise DeviceApiError("ConnectError: offline")

    def me(self) -> dict:
        self._check()
        return dict(self.device)

    def cells(self) -> list[dict]:
        self._check()
        return [dict(c) for c in self.cell_data]

    def telemetry(self, payload: dict) -> dict:
        self._check()
        self.telemetry_log.append(payload)
        return payload

    def event(self, payload: dict) -> dict:
        self._check()
        self.events.append(payload)
        return payload

    def next_task(self) -> dict | None:
        self._check()
        return self.tasks.pop(0) if self.tasks else None

    def start_task(self, task_id: int) -> dict:
        return {"id": 100 + task_id, "task_id": task_id}

    def finish_execution(self, execution_id: int, payload: dict) -> dict:
        self.finished.append({"execution_id": execution_id, **payload})
        return payload

    def scan(self, code, task_id, distance_mm, jpeg) -> dict:
        self.scans.append({"code": code, "task_id": task_id})
        return {"matched": True}

    def next_calibration(self) -> dict | None:
        self._check()
        return self.calibrations.pop(0) if self.calibrations else None

    def report_calibration(self, run_id: int, status: str, result: dict | None = None) -> dict:
        self.calibration_reports.append((run_id, status, result))
        return {"id": run_id, "status": status}

    def close(self) -> None:
        pass


@pytest.fixture
def server() -> FakeServer:
    return FakeServer()


def make_task(task_id: int, steps: list[tuple[int, int]]) -> dict:
    """Завдання: список (id комірки, кількість)."""
    return {"id": task_id, "trip_no": 1, "trip_count": 1,
            "steps": [{"sequence_no": n, "cell_id": cell, "quantity": qty} for n, (cell, qty) in enumerate(steps, 1)]}


@pytest.fixture
def build(server, tmp_path):
    """Фабрика контролера з симулятором і заданими несправностями."""
    created = []

    def factory(faults: Faults | None = None, config: Config | None = None, scale_error: float = 0.0) -> Controller:
        config = config or Config()
        hw = config.hardware
        hardware = SimulatedHardware({"x": hw.steps_per_mm_x, "y": hw.steps_per_mm_y, "z": hw.steps_per_mm_z},
                                     z_safe_mm=hw.z_safe_mm, sensor_floor_distance_mm=hw.sensor_floor_distance_mm,
                                     scale_error=scale_error, faults=faults or Faults(), seed=11)
        controller = Controller(config, hardware, server, Outbox(tmp_path / f"outbox{len(created)}.db"),
                                log=lambda message: None)
        controller.sync_with_server()
        created.append(controller)
        return controller

    yield factory
    for controller in created:
        controller.outbox.close()
