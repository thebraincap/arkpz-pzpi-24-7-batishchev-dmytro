"""Інтерфейс обладнання маніпулятора. Бізнес-логіка працює лише через цей інтерфейс."""
from abc import ABC, abstractmethod
from dataclasses import dataclass

from deskpick_iot.logic.motion import Vector


@dataclass(frozen=True)
class CameraFrame:
    """Результат обробки кадру камери: розпізнаний QR-код і зміщення мітки від центру кадру (мм)."""

    code: str | None
    offset_x_mm: float = 0.0
    offset_y_mm: float = 0.0
    jpeg: bytes | None = None


class Hardware(ABC):
    """Приводи, датчики та виконавчі механізми малого маніпулятора."""

    steps_per_mm: dict[str, float]

    @abstractmethod
    def move_to(self, target: Vector, duration_s: float) -> None:
        """Переміщує голівку в точку target за duration_s (короткий відрізок траєкторії)."""

    @abstractmethod
    def home(self) -> Vector:
        """Виходить у нуль за кінцевими вимикачами; повертає позицію після виходу."""

    @abstractmethod
    def read_distance_mm(self) -> float:
        """Сирий вимір датчика відстані, спрямованого вниз."""

    @abstractmethod
    def limit_triggered(self) -> str | None:
        """Назва осі, кінцевий вимикач якої спрацював під час руху, або None."""

    @abstractmethod
    def estop_pressed(self) -> bool:
        """Стан кнопки апаратної аварійної зупинки (розмикає живлення приводів апаратно)."""

    @abstractmethod
    def grip(self) -> bool:
        """Захоплює одиницю товару (вакуумна присоска); повертає True, якщо утримання підтверджено."""

    @abstractmethod
    def drop_to_tray(self) -> None:
        """Скидає утримувану одиницю в лоток на голівці."""

    @abstractmethod
    def unload_tray(self) -> None:
        """Висипає лоток у пункті пакування."""

    @abstractmethod
    def capture(self) -> CameraFrame:
        """Робить кадр і розпізнає QR-мітку."""

    @abstractmethod
    def cpu_temperature_c(self) -> float | None:
        """Температура процесора."""

    def now(self) -> float:
        """Поточний час обладнання, с (симулятор використовує модельний час)."""
        import time
        return time.monotonic()

    def close(self) -> None:
        """Звільняє ресурси (GPIO, камера)."""
