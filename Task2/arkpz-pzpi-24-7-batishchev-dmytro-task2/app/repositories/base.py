"""Узагальнений репозиторій з типовими CRUD-операціями над ORM-моделями."""
from collections.abc import Sequence
from typing import Any, Generic, TypeVar

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.core.database import Base
from app.core.errors import ConflictError, NotFoundError

ModelT = TypeVar("ModelT", bound=Base)

# ICU-колації PostgreSQL для сортування текстових значень за правилами мови.
COLLATIONS = {"uk": "uk-UA-x-icu", "en": "en-US-x-icu"}


class Repository(Generic[ModelT]):
    """Базовий репозиторій. Підкласи задають модель, назву сутності та поля сортування."""

    model: type[ModelT]
    entity_name: str = "Record"
    sortable_fields: dict[str, ColumnElement] = {}
    text_fields: frozenset[str] = frozenset()

    def __init__(self, session: Session, locale: str = "uk") -> None:
        self.session = session
        self.locale = locale

    # ---------------------------------------------------------------- читання
    def get(self, entity_id: int) -> ModelT:
        """Повертає сутність за ідентифікатором або генерує NotFoundError."""
        instance = self.session.get(self.model, entity_id)
        if instance is None:
            raise NotFoundError(self.entity_name, entity_id)
        return instance

    def list(self, *, filters: Sequence[ColumnElement[bool]] = (), sort: str | None = None,
             limit: int = 50, offset: int = 0) -> tuple[list[ModelT], int]:
        """Повертає сторінку записів та їх загальну кількість."""
        query: Select = select(self.model).where(*filters)
        total = self.session.scalar(select(func.count()).select_from(query.subquery())) or 0
        query = self._apply_sort(query, sort).limit(limit).offset(offset)
        return list(self.session.scalars(query).unique()), total

    def _apply_sort(self, query: Select, sort: str | None) -> Select:
        """Додає сортування; префікс «-» означає спадання. Текст сортується з урахуванням мови."""
        if not sort:
            return query.order_by(self.model.id)
        descending = sort.startswith("-")
        field_name = sort.lstrip("-")
        column = self.sortable_fields.get(field_name)
        if column is None:
            return query.order_by(self.model.id)
        if field_name in self.text_fields:
            column = column.collate(COLLATIONS.get(self.locale, COLLATIONS["en"]))
        return query.order_by(column.desc() if descending else column.asc(), self.model.id)

    # ---------------------------------------------------------------- запис
    def add(self, instance: ModelT) -> ModelT:
        """Додає новий об'єкт і фіксує транзакцію."""
        self.session.add(instance)
        self.session.commit()
        self.session.refresh(instance)
        return instance

    def update(self, instance: ModelT, changes: dict[str, Any]) -> ModelT:
        """Застосовує часткові зміни (лише передані поля) і фіксує транзакцію."""
        for name, value in changes.items():
            setattr(instance, name, value)
        self.session.commit()
        self.session.refresh(instance)
        return instance

    def delete(self, instance: ModelT) -> None:
        """Видаляє об'єкт і фіксує транзакцію."""
        self.session.delete(instance)
        self.session.commit()

    def ensure_unique(self, column: ColumnElement, value: object, exclude_id: int | None = None) -> None:
        """Перевіряє унікальність значення до вставки, щоб повернути зрозуміле повідомлення."""
        query = select(self.model.id).where(column == value)
        if exclude_id is not None:
            query = query.where(self.model.id != exclude_id)
        if self.session.scalar(query) is not None:
            raise ConflictError("already_exists", entity=self.entity_name, value=value)
