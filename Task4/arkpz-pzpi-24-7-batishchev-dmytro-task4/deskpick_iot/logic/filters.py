"""Цифрова фільтрація показів датчика відстані.

Ультразвукові та лазерні (ToF) датчики дають шум і поодинокі викиди (відбиття, засвітка).
Ланцюжок обробки: медіанний фільтр прибирає викиди, далі одновимірний фільтр Калмана
згладжує шум, не вносячи великої затримки.
"""
from collections import deque
from statistics import median


class MedianFilter:
    """Ковзна медіана по вікну з n останніх значень (непарне n)."""

    def __init__(self, window: int = 5) -> None:
        if window < 1 or window % 2 == 0:
            raise ValueError("window must be a positive odd number")
        self.values: deque[float] = deque(maxlen=window)

    def update(self, value: float) -> float:
        """Додає вимір і повертає медіану вікна."""
        self.values.append(value)
        return float(median(self.values))


class ExponentialFilter:
    """Експоненційне ковзне середнє: y_k = α·x_k + (1 − α)·y_{k−1}."""

    def __init__(self, alpha: float = 0.4) -> None:
        if not 0 < alpha <= 1:
            raise ValueError("alpha must be in (0, 1]")
        self.alpha = alpha
        self.value: float | None = None

    def update(self, value: float) -> float:
        """Оновлює та повертає згладжене значення."""
        self.value = value if self.value is None else self.alpha * value + (1 - self.alpha) * self.value
        return self.value


class Kalman1D:
    """Фільтр Калмана для сталої величини з шумом процесу q і шумом вимірювання r.

    Прогноз:   P = P + q
    Корекція:  K = P / (P + r);  x = x + K·(z − x);  P = (1 − K)·P
    """

    def __init__(self, q: float = 0.5, r: float = 9.0) -> None:
        if q < 0 or r <= 0:
            raise ValueError("q must be ≥ 0 and r > 0")
        self.q, self.r = q, r
        self.x: float | None = None
        self.p = 1.0

    def update(self, z: float) -> float:
        """Обробляє вимір z і повертає оцінку."""
        if self.x is None:
            self.x, self.p = z, self.r
            return z
        self.p += self.q
        gain = self.p / (self.p + self.r)
        self.x += gain * (z - self.x)
        self.p *= 1 - gain
        return self.x

    def reset(self) -> None:
        """Скидає стан (наприклад, після переміщення до іншої комірки)."""
        self.x, self.p = None, 1.0


class DistancePipeline:
    """Медіанний фільтр + фільтр Калмана для потоку вимірів відстані."""

    def __init__(self, window: int = 5, q: float = 0.5, r: float = 9.0) -> None:
        self.median = MedianFilter(window)
        self.kalman = Kalman1D(q, r)

    def update(self, raw_mm: float) -> float:
        """Повертає відфільтровану відстань."""
        return self.kalman.update(self.median.update(raw_mm))

    def reset(self) -> None:
        """Скидає обидва фільтри."""
        self.median.values.clear()
        self.kalman.reset()


def robust_mean(samples: list[float], trim: float = 0.2) -> float:
    """Усічене середнє: відкидає частку trim найменших і найбільших значень."""
    if not samples:
        raise ValueError("no samples")
    ordered = sorted(samples)
    cut = int(len(ordered) * trim)
    kept = ordered[cut:len(ordered) - cut] or ordered
    return sum(kept) / len(kept)
