"""Оптимізація маршруту обходу комірок у рейсі.

Приводи осей X і Y маніпулятора працюють одночасно, тому час переходу між точками
визначається метрикою Чебишова: t(a, b) = max(|Δx|, |Δy|) / v. Маршрут – замкнений цикл
«пункт пакування → комірки → пункт пакування» (задача комівояжера). Початковий розв'язок
будується методом найближчого сусіда, далі покращується локальним пошуком 2-opt.
"""
from collections.abc import Sequence
from dataclasses import dataclass
from math import hypot

Point = tuple[float, float]


def travel_time_s(a: Point, b: Point, speed_mm_s: float) -> float:
    """Час переходу між точками за метрикою Чебишова."""
    return max(abs(a[0] - b[0]), abs(a[1] - b[1])) / speed_mm_s


def route_time_s(start: Point, points: Sequence[Point], order: Sequence[int], speed_mm_s: float) -> float:
    """Час проходження замкненого маршруту start → points[order] → start."""
    path = [start, *(points[i] for i in order), start]
    return sum(travel_time_s(a, b, speed_mm_s) for a, b in zip(path, path[1:]))


def route_length_mm(start: Point, points: Sequence[Point], order: Sequence[int]) -> float:
    """Евклідова довжина замкненого маршруту в площині XY."""
    path = [start, *(points[i] for i in order), start]
    return sum(hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(path, path[1:]))


def nearest_neighbour(start: Point, points: Sequence[Point], speed_mm_s: float) -> list[int]:
    """Будує маршрут, щоразу переходячи до найближчої невідвіданої точки."""
    unvisited = set(range(len(points)))
    order: list[int] = []
    current = start
    while unvisited:
        nearest = min(unvisited, key=lambda i: (travel_time_s(current, points[i], speed_mm_s), i))
        order.append(nearest)
        unvisited.remove(nearest)
        current = points[nearest]
    return order


def two_opt(start: Point, points: Sequence[Point], order: list[int], speed_mm_s: float,
            max_rounds: int = 50) -> list[int]:
    """Покращує маршрут перестановками 2-opt (розворот відрізка), поки є виграш."""
    best = list(order)
    best_time = route_time_s(start, points, best, speed_mm_s)
    for _ in range(max_rounds):
        improved = False
        for i in range(len(best) - 1):
            for j in range(i + 1, len(best)):
                candidate = best[:i] + best[i:j + 1][::-1] + best[j + 1:]
                candidate_time = route_time_s(start, points, candidate, speed_mm_s)
                if candidate_time + 1e-9 < best_time:
                    best, best_time, improved = candidate, candidate_time, True
        if not improved:
            break
    return best


@dataclass(frozen=True)
class RoutePlan:
    """Результат оптимізації маршруту."""

    order: list[int]
    travel_time_s: float
    length_mm: float
    baseline_time_s: float


def optimize_route(start: Point, points: Sequence[Point], speed_mm_s: float) -> RoutePlan:
    """Повертає оптимізований порядок обходу та показники порівняно з вихідним порядком."""
    baseline = list(range(len(points)))
    order = two_opt(start, points, nearest_neighbour(start, points, speed_mm_s), speed_mm_s)
    return RoutePlan(order=order,
                     travel_time_s=round(route_time_s(start, points, order, speed_mm_s), 3),
                     length_mm=round(route_length_mm(start, points, order), 1),
                     baseline_time_s=round(route_time_s(start, points, baseline, speed_mm_s), 3))
