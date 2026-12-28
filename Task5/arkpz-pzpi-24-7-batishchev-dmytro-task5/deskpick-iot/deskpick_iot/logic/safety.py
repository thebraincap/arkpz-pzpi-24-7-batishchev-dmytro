"""Безпека руху: дозволена робоча зона, заборонені області, виявлення сторонніх об'єктів.

Дозволена зона – прямокутний паралелепіпед [m; W − m] × [m; H − m] × [0; Z − m], де m – запас
від механічних упорів. Додатково адміністратор задає заборонені області (наприклад, місце
оператора). Оскільки дозволена зона опукла, відрізок у ній лежить, якщо в ній лежать обидва
кінці; перетин відрізка із забороненою областю перевіряється методом «плит» (slab method).
"""
from dataclasses import dataclass
from enum import Enum

from deskpick_iot.logic.motion import Vector


@dataclass(frozen=True)
class Box:
    """Вирівняний за осями паралелепіпед."""

    min: Vector
    max: Vector

    def contains(self, p: Vector, eps: float = 1e-9) -> bool:
        """Чи лежить точка всередині (включно з межею)."""
        return all(lo - eps <= v <= hi + eps for v, lo, hi in zip(p, self.min, self.max))

    def intersects_segment(self, a: Vector, b: Vector) -> bool:
        """Перетин відрізка [a, b] з паралелепіпедом (метод плит)."""
        t_enter, t_exit = 0.0, 1.0
        for i in range(3):
            d = b[i] - a[i]
            if abs(d) < 1e-12:
                if not self.min[i] <= a[i] <= self.max[i]:
                    return False
                continue
            t1, t2 = (self.min[i] - a[i]) / d, (self.max[i] - a[i]) / d
            t_enter, t_exit = max(t_enter, min(t1, t2)), min(t_exit, max(t1, t2))
            if t_enter > t_exit:
                return False
        return True


class MotionRejected(Exception):
    """Рух відхилено перевіркою безпеки."""

    def __init__(self, reason: str, target: Vector) -> None:
        super().__init__(reason)
        self.reason = reason
        self.target = target


class WorkZone:
    """Перевірка цільових точок і відрізків руху."""

    def __init__(self, size: Vector, margin: float = 5.0, keep_out: list[Box] | None = None) -> None:
        self.allowed = Box((margin, margin, 0.0), (size[0] - margin, size[1] - margin, size[2] - margin))
        self.keep_out = keep_out or []

    def check_segment(self, a: Vector, b: Vector) -> None:
        """Генерує MotionRejected, якщо відрізок виходить за зону чи перетинає заборонену область."""
        if not self.allowed.contains(b):
            raise MotionRejected("outside_workspace", b)
        for index, box in enumerate(self.keep_out):
            if box.intersects_segment(a, b):
                raise MotionRejected(f"keep_out_{index}", b)


class SafetyState(str, Enum):
    """Стан системи безпеки."""

    NORMAL = "normal"
    INTRUSION = "intrusion"
    EMERGENCY_STOP = "emergency_stop"
    LIMIT_SWITCH = "limit_switch"


class IntrusionDetector:
    """Виявлення об'єкта в зоні руху за відфільтрованою відстанню з гістерезисом і підтвердженням.

    Тривога вмикається, коли відстань менша за поріг протягом n послідовних вимірів, і
    вимикається лише після перевищення порогу на величину гістерезису (без «брязкоту»).
    """

    def __init__(self, threshold_mm: float, hysteresis_mm: float = 15.0, confirm_samples: int = 3) -> None:
        self.threshold = threshold_mm
        self.hysteresis = hysteresis_mm
        self.confirm = confirm_samples
        self.counter = 0
        self.active = False

    def update(self, distance_mm: float) -> bool:
        """Обробляє вимір; повертає True, якщо тривога активна."""
        if self.active:
            if distance_mm > self.threshold + self.hysteresis:
                self.active, self.counter = False, 0
            return self.active
        self.counter = self.counter + 1 if distance_mm < self.threshold else 0
        if self.counter >= self.confirm:
            self.active = True
        return self.active


class SafetyMonitor:
    """Скінченний автомат безпеки: будь-яке спрацювання зупиняє рух до явного відновлення."""

    def __init__(self) -> None:
        self.state = SafetyState.NORMAL
        self.reason: str | None = None

    @property
    def can_move(self) -> bool:
        """Рух дозволено лише в нормальному стані."""
        return self.state == SafetyState.NORMAL

    def trip(self, state: SafetyState, reason: str) -> bool:
        """Переводить у стан зупинки; повертає True, якщо це нове спрацювання."""
        if self.state != SafetyState.NORMAL:
            return False
        self.state, self.reason = state, reason
        return True

    def resume(self, hardware_estop_released: bool) -> bool:
        """Відновлення можливе лише після фізичного відпускання кнопки аварійної зупинки."""
        if not hardware_estop_released:
            return False
        self.state, self.reason = SafetyState.NORMAL, None
        return True
