"""Інтернаціоналізація звітів: одиниці вимірювання, часові пояси, формат чисел і дат.

У БД усі величини зберігаються в СІ (г, мм), а час – в UTC. Перетворення виконується лише
під час формування відповіді відповідно до налаштувань користувача.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from babel.dates import format_datetime, format_timedelta
from babel.numbers import format_decimal

from app.models.enums import UnitSystem

GRAMS_PER_OUNCE = 28.349523125
MM_PER_INCH = 25.4
BABEL_LOCALES = {"uk": "uk_UA", "en": "en_US"}
TEXT_DIRECTION = {"uk": "ltr", "en": "ltr"}


def convert_mass(grams: float, units: UnitSystem) -> tuple[float, str]:
    """Переводить масу з грамів у кг/г (метрична система) або унції/фунти (імперська)."""
    if units == UnitSystem.IMPERIAL:
        ounces = grams / GRAMS_PER_OUNCE
        return (round(ounces / 16, 3), "lb") if ounces >= 16 else (round(ounces, 2), "oz")
    return (round(grams / 1000, 3), "kg") if grams >= 1000 else (round(grams, 1), "g")


def convert_length(millimetres: float, units: UnitSystem) -> tuple[float, str]:
    """Переводить довжину з мм у мм/м або дюйми/фути."""
    if units == UnitSystem.IMPERIAL:
        inches = millimetres / MM_PER_INCH
        return (round(inches / 12, 2), "ft") if inches >= 12 else (round(inches, 2), "in")
    return (round(millimetres / 1000, 3), "m") if millimetres >= 1000 else (round(millimetres, 1), "mm")


class Formatter:
    """Форматує значення для конкретної мови, часового поясу та системи одиниць."""

    def __init__(self, locale: str, time_zone: str, units: UnitSystem) -> None:
        self.locale = BABEL_LOCALES.get(locale, "en_US")
        self.language = locale
        self.zone = ZoneInfo(time_zone)
        self.units = units

    def number(self, value: float, digits: int = 2) -> str:
        """Число з роздільниками розрядів і десятковим знаком мови (1 234,5 / 1,234.5)."""
        return format_decimal(round(value, digits), locale=self.locale)

    def mass(self, grams: float) -> str:
        """Маса з одиницею вимірювання."""
        value, unit = convert_mass(grams, self.units)
        return f"{self.number(value, 3)} {unit}"

    def length(self, millimetres: float) -> str:
        """Довжина з одиницею вимірювання."""
        value, unit = convert_length(millimetres, self.units)
        return f"{self.number(value, 2)} {unit}"

    def datetime(self, moment: datetime | None) -> str | None:
        """Дата й час у локальному часовому поясі користувача."""
        if moment is None:
            return None
        return format_datetime(moment, format="medium", tzinfo=self.zone, locale=self.locale)

    def duration(self, seconds: float | None) -> str | None:
        """Тривалість у зрозумілому для людини вигляді («2 хвилини» / «2 minutes»)."""
        if seconds is None:
            return None
        return format_timedelta(timedelta(seconds=seconds), threshold=1.1, locale=self.locale)

    def percent(self, ratio: float | None) -> str | None:
        """Відсоток із десятковим знаком мови."""
        return None if ratio is None else f"{self.number(ratio * 100, 1)} %"
