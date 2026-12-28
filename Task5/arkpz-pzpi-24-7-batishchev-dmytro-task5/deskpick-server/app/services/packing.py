"""Розбиття відбору на рейси за вантажопідйомністю робота (First Fit Decreasing).

Задача – варіант одновимірної задачі пакування в контейнери: «предмети» – рядки відбору
(товар × комірка) масою m·q, «контейнер» – рейс із місткістю, що дорівнює max_payload_g.
Рядок, який не вміщується цілком, ділиться поштучно між рейсами. FFD гарантує не більше
11/9·OPT + 6/9 рейсів; нижня межа – ⌈Σm / C⌉.
"""
from collections.abc import Hashable, Sequence
from dataclasses import dataclass, field
from math import ceil, floor


class ItemTooHeavyError(ValueError):
    """Одиниця товару важча за вантажопідйомність робота."""

    def __init__(self, key: Hashable, unit_weight_g: float, capacity_g: float) -> None:
        super().__init__(f"unit {key} weighs {unit_weight_g} g > capacity {capacity_g} g")
        self.key = key
        self.unit_weight_g = unit_weight_g
        self.capacity_g = capacity_g


@dataclass(frozen=True)
class PickLine:
    """Рядок відбору: ключ (наприклад, (позиція, комірка)), маса одиниці та кількість."""

    key: Hashable
    unit_weight_g: float
    quantity: int

    @property
    def weight_g(self) -> float:
        """Загальна маса рядка."""
        return self.unit_weight_g * self.quantity


@dataclass
class Trip:
    """Рейс робота: рядки відбору та сумарна маса."""

    capacity_g: float
    lines: list[tuple[Hashable, int]] = field(default_factory=list)
    load_g: float = 0.0

    @property
    def free_g(self) -> float:
        """Вільна вантажопідйомність."""
        return self.capacity_g - self.load_g

    def add(self, key: Hashable, unit_weight_g: float, quantity: int) -> None:
        """Додає до рейсу quantity одиниць рядка."""
        self.lines.append((key, quantity))
        self.load_g = round(self.load_g + unit_weight_g * quantity, 3)


def lower_bound(lines: Sequence[PickLine], capacity_g: float) -> int:
    """Нижня межа кількості рейсів ⌈Σm / C⌉."""
    total = sum(line.weight_g for line in lines)
    return ceil(round(total / capacity_g, 9)) if total > 0 else 0


def first_fit_decreasing(lines: Sequence[PickLine], capacity_g: float) -> list[Trip]:
    """Розподіляє рядки відбору між рейсами методом First Fit Decreasing із поштучним діленням."""
    if capacity_g <= 0:
        raise ValueError("capacity must be positive")
    trips: list[Trip] = []
    # Сортування за спаданням маси рядка – ключова евристика FFD.
    for line in sorted(lines, key=lambda item: item.weight_g, reverse=True):
        if line.unit_weight_g > capacity_g:
            raise ItemTooHeavyError(line.key, line.unit_weight_g, capacity_g)
        remaining = line.quantity
        while remaining > 0:
            # First Fit: перший рейс, у який уміщується хоча б одна одиниця.
            trip = next((t for t in trips if t.free_g + 1e-9 >= line.unit_weight_g), None)
            if trip is None:
                trip = Trip(capacity_g)
                trips.append(trip)
            fits = min(remaining, floor((trip.free_g + 1e-9) / line.unit_weight_g))
            trip.add(line.key, line.unit_weight_g, fits)
            remaining -= fits
    return trips
