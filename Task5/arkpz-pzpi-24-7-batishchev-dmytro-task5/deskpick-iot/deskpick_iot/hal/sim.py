"""Симулятор маніпулятора для розробки й демонстрації без обладнання.

Модель відтворює: похибку масштабу осей (реальна кількість кроків на мм відрізняється від
налаштованої), шум і викиди датчика відстані, стоси товару в комірках, камеру з QR-мітками,
а також несправності, які задаються для перевірки бізнес-логіки: зрив захоплення, сторонній
об'єкт у зоні, натискання аварійної кнопки, фактична нестача товару в комірці.
"""
import random
from dataclasses import dataclass, field

from deskpick_iot.hal.base import CameraFrame, Hardware
from deskpick_iot.logic.motion import Vector

CELL_HALF_SIZE_MM = 30.0
CAMERA_TOLERANCE_MM = 15.0   # поле зору камери навколо центру комірки


@dataclass
class SimCell:
    """Комірка у моделі світу."""

    label: str
    x: float
    y: float
    units: int
    unit_height_mm: float


@dataclass
class Faults:
    """Несправності, що імітуються."""

    grip_fail: bool = False
    intrusion_at_s: float | None = None      # модельний час появи об'єкта (рука) під голівкою під час руху
    intrusion_samples: int = 10              # скільки вимірів у русі об'єкт залишається під датчиком
    estop_at_s: float | None = None
    missing_units: int = 0                   # скільки одиниць фактично бракує в першій непорожній комірці
    extra: dict = field(default_factory=dict)


class SimulatedHardware(Hardware):
    """Програмна модель маніпулятора з модельним часом."""

    def __init__(self, steps_per_mm: dict[str, float], z_safe_mm: float = 115.0,
                 sensor_floor_distance_mm: float = 150.0, scale_error: float = 0.015,
                 noise_mm: float = 1.2, outlier_rate: float = 0.03, seed: int | None = 7,
                 faults: Faults | None = None, true_steps_per_mm: dict[str, float] | None = None) -> None:
        self.steps_per_mm = dict(steps_per_mm)
        # «Справжня» механіка: на (1 + scale_error) кроків на мм більше, ніж заводське значення
        # (80 кроків/мм для X і Y). Калібрування має знайти саме ці значення.
        self.true_steps_per_mm = true_steps_per_mm or {
            "x": 80.0 * (1 + scale_error), "y": 80.0 * (1 + scale_error), "z": steps_per_mm["z"]}
        self.z_safe = z_safe_mm
        self.floor_distance = sensor_floor_distance_mm
        self.noise = noise_mm
        self.outlier_rate = outlier_rate
        self.random = random.Random(seed)
        self.faults = faults or Faults()
        self.cells: list[SimCell] = []
        self.commanded: Vector = (0.0, 0.0, z_safe_mm)   # голівка припаркована на безпечній висоті
        self.clock = 0.0
        self.moving = False
        self.holding = False
        self.tray_units = 0
        self.unloaded_units = 0
        self.estop_latched = False

    # ---------------------------------------------------------------- світ
    def load_cells(self, cells: list[dict]) -> None:
        """Будує модель складу за даними сервера (координати, кількість, висота одиниці)."""
        self.cells = [SimCell(c["label_code"], c["x_mm"], c["y_mm"], c.get("quantity", 0),
                              c.get("unit_height_mm") or 10) for c in cells]

    @property
    def actual(self) -> Vector:
        """Фактична позиція: задана × (налаштовані кроки / справжні кроки)."""
        return tuple(v * self.steps_per_mm[a] / self.true_steps_per_mm[a]
                     for v, a in zip(self.commanded, "xyz"))  # type: ignore[return-value]

    def _cell_under_head(self) -> SimCell | None:
        x, y, _ = self.actual
        return next((c for c in self.cells
                     if abs(c.x - x) <= CELL_HALF_SIZE_MM and abs(c.y - y) <= CELL_HALF_SIZE_MM), None)

    # ---------------------------------------------------------------- HAL
    def now(self) -> float:
        return self.clock

    def move_to(self, target: Vector, duration_s: float) -> None:
        if self.estop_pressed():
            return
        # Сторонній об'єкт моделюється лише під час переміщень на безпечній висоті.
        self.moving = abs(self.commanded[2] - self.z_safe) < 1 and abs(target[2] - self.z_safe) < 1
        self.commanded = target
        self.clock += duration_s

    def home(self) -> Vector:
        self.clock += 3.0
        self.commanded = (0.0, 0.0, self.z_safe)
        return self.commanded

    def read_distance_mm(self) -> float:
        self.clock += 0.01
        moving, self.moving = self.moving, False
        intrusion = self.faults.intrusion_at_s
        if moving and intrusion is not None and self.clock >= intrusion and self.faults.intrusion_samples > 0:
            self.faults.intrusion_samples -= 1
            return 12.0 + self.random.gauss(0, self.noise)
        cell = self._cell_under_head()
        stack = cell.units * cell.unit_height_mm if cell else 0.0
        true_distance = self.floor_distance + (self.actual[2] - self.z_safe) - stack
        if self.random.random() < self.outlier_rate:
            return true_distance + self.random.choice((-1, 1)) * self.random.uniform(40, 80)
        return max(0.0, true_distance + self.random.gauss(0, self.noise))

    def limit_triggered(self) -> str | None:
        for value, axis in zip(self.actual, "xyz"):
            if value < -1.0:
                return axis
        return None

    def estop_pressed(self) -> bool:
        at = self.faults.estop_at_s
        if at is not None and self.clock >= at and not self.estop_latched:
            self.estop_latched = True
        return self.estop_latched

    def release_estop(self) -> None:
        """Імітація відпускання кнопки аварійної зупинки оператором."""
        self.estop_latched = False
        self.faults.estop_at_s = None

    def grip(self) -> bool:
        self.clock += 0.6
        cell = self._cell_under_head()
        if self.faults.grip_fail or cell is None or cell.units == 0:
            return False
        cell.units -= 1
        self.holding = True
        return True

    def drop_to_tray(self) -> None:
        self.clock += 0.3
        if self.holding:
            self.tray_units += 1
            self.holding = False

    def unload_tray(self) -> None:
        self.clock += 1.0
        self.unloaded_units += self.tray_units
        self.tray_units = 0

    def capture(self) -> CameraFrame:
        cell = self._cell_under_head()
        if self.faults.missing_units and cell is not None and cell.units > 0:
            # Несправність «нестача»: у першій відсканованій комірці фактично менше одиниць, ніж в обліку.
            cell.units = max(0, cell.units - self.faults.missing_units)
            self.faults.missing_units = 0
        self.clock += 0.15
        x, y, _ = self.actual
        cell = self._cell_under_head()
        if cell is None or abs(cell.x - x) > CAMERA_TOLERANCE_MM or abs(cell.y - y) > CAMERA_TOLERANCE_MM:
            return CameraFrame(None)
        return CameraFrame(cell.label, round(cell.x - x + self.random.gauss(0, 0.05), 3),
                           round(cell.y - y + self.random.gauss(0, 0.05), 3))

    def cpu_temperature_c(self) -> float | None:
        return round(46.0 + self.random.uniform(-1.5, 1.5), 1)
