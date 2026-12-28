"""Перевірка відбору датчиком відстані.

Товар зберігається в комірці стосом. Датчик, закріплений на голівці маніпулятора на висоті
safe Z, вимірює відстань до верхньої одиниці. Висота стосу h = D₀ − d, де D₀ – відстань до дна
порожньої комірки; кількість одиниць n = h / hₒ, де hₒ – висота одиниці товару. Нецілу частину
відношення використано як міру довіри до оцінки.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class CountEstimate:
    """Оцінка кількості одиниць у комірці."""

    units: int
    stack_height_mm: float
    confidence: float


def estimate_units(distance_mm: float, floor_distance_mm: float, unit_height_mm: float) -> CountEstimate:
    """Оцінює кількість одиниць за відстанню до верху стосу.

    Довіра = 1 − 2·|n − round(n)|: 1 – вимір точно кратний висоті одиниці, 0 – рівно посередині.
    """
    if unit_height_mm <= 0:
        raise ValueError("unit height must be positive")
    height = max(0.0, floor_distance_mm - distance_mm)
    ratio = height / unit_height_mm
    units = round(ratio)
    return CountEstimate(units, round(height, 1), round(max(0.0, 1 - 2 * abs(ratio - units)), 3))


@dataclass(frozen=True)
class PickVerification:
    """Результат перевірки кроку відбору."""

    expected: int
    before: int
    after: int
    confidence: float

    @property
    def picked(self) -> int:
        """Фактично відібрана кількість за різницею оцінок."""
        return max(0, self.before - self.after)

    @property
    def ok(self) -> bool:
        """Відбір підтверджено."""
        return self.picked == self.expected


def verify_pick(before: CountEstimate, after: CountEstimate, expected: int) -> PickVerification:
    """Порівнює оцінки до й після відбору з очікуваною кількістю."""
    return PickVerification(expected, before.units, after.units, min(before.confidence, after.confidence))


def pick_height(z_safe_mm: float, distance_mm: float, grip_offset_mm: float, z_min: float = 0.0) -> float:
    """Висота, на яку опускається голівка: z_safe − (d − зазор), але не нижче z_min.

    Датчик і захоплювач закріплені на одній голівці, тому опускання на (d − зазор) підводить
    присоску до верхньої одиниці стосу із заданим зазором.
    """
    return round(max(z_min, z_safe_mm - (distance_mm - grip_offset_mm)), 2)
