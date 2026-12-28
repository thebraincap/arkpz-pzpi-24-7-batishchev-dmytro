"""Планування руху декартового маніпулятора (осі X, Y, Z з кроковими двигунами).

Для кожного прямолінійного переміщення будується трапецієподібний профіль швидкості
(розгін з прискоренням a, рух зі сталою швидкістю v, гальмування). Обмеження задано для
кожної осі окремо, тому швидкість і прискорення вздовж траєкторії масштабуються так, щоб
жодна вісь не перевищила свого ліміту: тривалість визначає найдовша за проєкцією вісь
(узгоджено з метрикою Чебишова, яку використовує планувальник сервера).
"""
from dataclasses import dataclass
from math import hypot, sqrt

Vector = tuple[float, float, float]


@dataclass(frozen=True)
class Profile:
    """Трапецієподібний (або трикутний) профіль швидкості на відрізку довжиною distance."""

    distance: float
    v_peak: float
    accel: float
    t_accel: float
    t_cruise: float

    @property
    def duration(self) -> float:
        """Повна тривалість руху."""
        return 2 * self.t_accel + self.t_cruise

    def position(self, t: float) -> float:
        """Пройдений шлях s(t) на момент t."""
        t = min(max(t, 0.0), self.duration)
        d_accel = 0.5 * self.accel * self.t_accel ** 2
        if t <= self.t_accel:
            return 0.5 * self.accel * t * t
        if t <= self.t_accel + self.t_cruise:
            return d_accel + self.v_peak * (t - self.t_accel)
        remaining = self.duration - t
        return self.distance - 0.5 * self.accel * remaining * remaining


def trapezoid(distance: float, v_max: float, accel: float) -> Profile:
    """Будує профіль: трапеція, якщо D ≥ v²/a, інакше трикутник з v_peak = √(D·a)."""
    if distance < 0 or v_max <= 0 or accel <= 0:
        raise ValueError("distance ≥ 0, v_max > 0 and accel > 0 are required")
    if distance == 0:
        return Profile(0.0, 0.0, accel, 0.0, 0.0)
    if distance >= v_max ** 2 / accel:
        t_accel = v_max / accel
        cruise = (distance - v_max ** 2 / accel) / v_max
        return Profile(distance, v_max, accel, t_accel, cruise)
    v_peak = sqrt(distance * accel)
    return Profile(distance, v_peak, accel, v_peak / accel, 0.0)


@dataclass(frozen=True)
class Move:
    """Прямолінійне переміщення з початкової в кінцеву точку з профілем уздовж шляху."""

    start: Vector
    end: Vector
    profile: Profile

    @property
    def length(self) -> float:
        """Довжина шляху."""
        return self.profile.distance

    def point(self, t: float) -> Vector:
        """Координати на момент t від початку руху."""
        if self.length == 0:
            return self.end
        k = self.profile.position(t) / self.length
        return tuple(a + (b - a) * k for a, b in zip(self.start, self.end))  # type: ignore[return-value]


def plan_move(start: Vector, end: Vector, v_axis: float, a_axis: float) -> Move:
    """Планує синхронний рух усіх осей із покомпонентними обмеженнями швидкості та прискорення.

    Масштаб k = L / max|Δi| перетворює ліміти осей на ліміти вздовж шляху: v = v_axis·k, a = a_axis·k.
    """
    delta = [b - a for a, b in zip(start, end)]
    length = sqrt(sum(d * d for d in delta))
    dominant = max(abs(d) for d in delta)
    if dominant == 0:
        return Move(start, end, trapezoid(0.0, v_axis, a_axis))
    scale = length / dominant
    return Move(start, end, trapezoid(length, v_axis * scale, a_axis * scale))


def sample(move: Move, dt: float, t0: float = 0.0) -> list[tuple[float, Vector]]:
    """Дискретизує рух з кроком dt; повертає пари (абсолютний час, точка), включно з кінцем."""
    if dt <= 0:
        raise ValueError("dt must be positive")
    duration = move.profile.duration
    count = max(1, int(duration / dt))
    points = [(t0 + i * dt, move.point(i * dt)) for i in range(count)]
    points.append((t0 + duration, move.end))
    return points


class StepQuantizer:
    """Перетворює координати в кроки двигуна без накопичення похибки округлення.

    Дробова частина кроків зберігається між рухами (принцип алгоритму Брезенхема), тому
    після будь-якої кількості переміщень відхилення від заданої позиції не перевищує ½ кроку.
    """

    def __init__(self, steps_per_mm: float) -> None:
        if steps_per_mm <= 0:
            raise ValueError("steps_per_mm must be positive")
        self.steps_per_mm = steps_per_mm
        self.position_steps = 0
        self.remainder = 0.0

    def steps_for(self, delta_mm: float) -> int:
        """Кількість кроків (зі знаком) для переміщення на delta_mm."""
        exact = delta_mm * self.steps_per_mm + self.remainder
        steps = round(exact)
        self.remainder = exact - steps
        self.position_steps += steps
        return steps

    @property
    def position_mm(self) -> float:
        """Поточна позиція осі за лічильником кроків."""
        return self.position_steps / self.steps_per_mm


def path_length(points: list[Vector]) -> float:
    """Довжина ламаної в просторі."""
    return sum(sqrt(sum((b - a) ** 2 for a, b in zip(p, q))) for p, q in zip(points, points[1:]))


def downsample(points: list[tuple[float, Vector]], max_points: int) -> list[tuple[float, Vector]]:
    """Зменшує кількість точок траєкторії для передачі на сервер, зберігаючи першу й останню."""
    if len(points) <= max_points:
        return points
    step = (len(points) - 1) / (max_points - 1)
    return [points[round(i * step)] for i in range(max_points)]


def planar_distance(a: Vector, b: Vector) -> float:
    """Відстань у площині XY."""
    return hypot(b[0] - a[0], b[1] - a[1])
