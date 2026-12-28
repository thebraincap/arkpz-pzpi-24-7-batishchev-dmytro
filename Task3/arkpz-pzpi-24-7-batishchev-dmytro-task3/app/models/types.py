"""Допоміжні типи колонок."""
from enum import StrEnum

from sqlalchemy import Enum


def enum_column(enum_cls: type[StrEnum], length: int = 20) -> Enum:
    """Перелік, що зберігається як рядок (значення enum) з обмеженням довжини."""
    return Enum(enum_cls, native_enum=False, length=length,
                values_callable=lambda members: [member.value for member in members])
