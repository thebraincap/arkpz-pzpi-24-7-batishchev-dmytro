"""Спільні схеми: пагінація та базова конфігурація."""
from typing import Generic, TypeVar
from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict

T = TypeVar("T")


class ORMModel(BaseModel):
    """Базова схема відповіді, що читає дані з атрибутів ORM-об'єкта."""

    model_config = ConfigDict(from_attributes=True)


class Page(BaseModel, Generic[T]):
    """Сторінка результатів зі загальною кількістю записів."""

    items: list[T]
    total: int
    limit: int
    offset: int


def validate_time_zone(value: str | None) -> str | None:
    """Перевіряє, що часовий пояс є коректним ідентифікатором IANA (наприклад, Europe/Kyiv)."""
    if value is not None and value not in available_timezones():
        raise ValueError("unknown IANA time zone")
    return value
