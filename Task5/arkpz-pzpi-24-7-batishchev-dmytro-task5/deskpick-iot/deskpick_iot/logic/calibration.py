"""Калібрування осей маніпулятора.

Після виходу в нуль за кінцевими вимикачами маніпулятор переміщується до еталонних точок
(QR-міток комірок з відомими координатами), а камера вимірює фактичне положення мітки.
Для кожної осі методом найменших квадратів знаходиться лінійна залежність
фактична = a · задана + b. Коефіцієнт a коригує кількість кроків на міліметр
(steps' = steps / a), b – зміщення нуля; якість оцінюється середньоквадратичним залишком.
"""
from dataclasses import dataclass
from math import sqrt


@dataclass(frozen=True)
class AxisFit:
    """Результат лінійної регресії для осі."""

    scale: float
    offset: float
    rms_mm: float
    samples: int


def least_squares(commanded: list[float], measured: list[float]) -> AxisFit:
    """Обчислює a і b для measured ≈ a·commanded + b.

    a = (nΣxy − ΣxΣy) / (nΣx² − (Σx)²),  b = (Σy − aΣx) / n.
    """
    n = len(commanded)
    if n != len(measured) or n < 2:
        raise ValueError("at least two pairs of points are required")
    sx, sy = sum(commanded), sum(measured)
    sxx = sum(x * x for x in commanded)
    sxy = sum(x * y for x, y in zip(commanded, measured))
    denominator = n * sxx - sx * sx
    if abs(denominator) < 1e-9:
        raise ValueError("reference points must differ")
    a = (n * sxy - sx * sy) / denominator
    b = (sy - a * sx) / n
    rms = sqrt(sum((y - (a * x + b)) ** 2 for x, y in zip(commanded, measured)) / n)
    return AxisFit(round(a, 6), round(b, 3), round(rms, 3), n)


def corrected_steps(steps_per_mm: float, fit: AxisFit) -> float:
    """Нова кількість кроків на мм: якщо вісь проходить a·L замість L, кроків треба в 1/a разів більше."""
    if fit.scale <= 0:
        raise ValueError("invalid scale")
    return round(steps_per_mm / fit.scale, 4)


@dataclass(frozen=True)
class CalibrationQuality:
    """Оцінка придатності результату калібрування."""

    accepted: bool
    reason: str | None


def assess(fits: dict[str, AxisFit], max_rms_mm: float = 0.5, max_scale_error: float = 0.05) -> CalibrationQuality:
    """Перевіряє, що залишки малі, а поправка масштабу правдоподібна (≤ 5 %)."""
    for axis, fit in fits.items():
        if fit.rms_mm > max_rms_mm:
            return CalibrationQuality(False, f"{axis}: rms {fit.rms_mm} mm > {max_rms_mm} mm")
        if abs(fit.scale - 1) > max_scale_error:
            return CalibrationQuality(False, f"{axis}: scale {fit.scale} out of range")
    return CalibrationQuality(True, None)
