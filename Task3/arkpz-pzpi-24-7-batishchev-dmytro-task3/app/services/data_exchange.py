"""Експорт та імпорт даних у форматах JSON і CSV.

CSV записується в UTF-8 з BOM (коректно відкривається в Excel для кирилиці), дати – в ISO 8601
UTC, числа – з крапкою як десятковим роздільником (машинний формат, незалежний від мови).
"""
import csv
import io
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import AuditLogEntry, Cell, Order, Product, StockItem, TaskExecution

EXPORT_ENTITIES: dict[str, tuple[Any, list[str]]] = {
    "products": (Product, ["id", "sku", "name", "unit_weight_g", "weight_tolerance_pct",
                           "length_mm", "width_mm", "height_mm"]),
    "stock": (StockItem, ["id", "cell_id", "product_id", "quantity", "reserved_quantity"]),
    "cells": (Cell, ["id", "warehouse_id", "code", "label_code", "row", "column", "x_mm", "y_mm",
                     "max_weight_g", "capacity_units", "is_active"]),
    "orders": (Order, ["id", "warehouse_id", "external_ref", "priority", "deadline_at", "status",
                       "priority_score", "created_at", "queued_at", "completed_at"]),
    "executions": (TaskExecution, ["id", "task_id", "robot_id", "started_at", "finished_at", "result",
                                   "picked_units", "error_code"]),
    "audit": (AuditLogEntry, ["id", "user_id", "action", "entity", "entity_id", "created_at"]),
}
PRODUCT_FIELDS = ("sku", "name", "unit_weight_g", "weight_tolerance_pct", "length_mm", "width_mm", "height_mm")


def _plain(value: Any) -> Any:
    """Переводить значення у JSON/CSV-сумісний вигляд."""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, Enum):
        return value.value
    return value


def export_rows(session: Session, entity: str) -> tuple[list[str], list[dict[str, Any]]]:
    """Повертає заголовки та рядки сутності для експорту."""
    if entity not in EXPORT_ENTITIES:
        raise AppError("unsupported_entity", entity=entity, supported=", ".join(EXPORT_ENTITIES))
    model, columns = EXPORT_ENTITIES[entity]
    rows = [{c: _plain(getattr(obj, c)) for c in columns}
            for obj in session.scalars(select(model).order_by(model.id))]
    return columns, rows


def to_csv(columns: list[str], rows: Iterable[dict[str, Any]], delimiter: str = ",") -> bytes:
    """Формує CSV у кодуванні UTF-8 з BOM."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, delimiter=delimiter, lineterminator="\r\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8-sig")


def to_json(entity: str, rows: list[dict[str, Any]]) -> bytes:
    """Формує JSON-документ експорту."""
    return json.dumps({"entity": entity, "count": len(rows), "items": rows},
                      ensure_ascii=False, indent=2).encode("utf-8")


@dataclass
class ImportReport:
    """Результат імпорту: кількість створених/оновлених записів і помилки за рядками."""

    created: int = 0
    updated: int = 0
    skipped: int = 0
    dry_run: bool = False
    errors: list[dict[str, Any]] = field(default_factory=list)


def parse_records(raw: bytes, filename: str) -> list[dict[str, Any]]:
    """Розбирає CSV (кома або крапка з комою) чи JSON у список словників."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise AppError("invalid_import_file", reason="encoding (UTF-8 expected)") from error
    if filename.lower().endswith(".json") or text.lstrip().startswith(("[", "{")):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as error:
            raise AppError("invalid_import_file", reason=f"JSON: {error.msg}") from error
        items = data.get("items") if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise AppError("invalid_import_file", reason="JSON array expected")
        return items
    dialect = csv.Sniffer().sniff(text.splitlines()[0] if text else ",", delimiters=",;")
    return list(csv.DictReader(io.StringIO(text), dialect=dialect))


def _number(value: Any, kind: type, required: bool) -> Any:
    """Перетворює текст на число; дозволяє десяткову кому."""
    if value in (None, ""):
        if required:
            raise ValueError("value is required")
        return None
    try:
        number = Decimal(str(value).replace(",", ".").strip())
    except InvalidOperation as error:
        raise ValueError(f"'{value}' is not a number") from error
    if number <= 0:
        raise ValueError("value must be positive")
    return int(number) if kind is int else number


def import_products(session: Session, records: list[dict[str, Any]], dry_run: bool = False) -> ImportReport:
    """Імпортує товари з оновленням за SKU. Некоректні рядки пропускаються з описом помилки."""
    report = ImportReport(dry_run=dry_run)
    existing = {p.sku: p for p in session.scalars(select(Product))}
    seen: set[str] = set()
    for index, record in enumerate(records, start=2 if records and isinstance(records[0], dict) else 1):
        try:
            sku = str(record.get("sku") or "").strip()
            name = str(record.get("name") or "").strip()
            if not sku or len(sku) > 40:
                raise ValueError("sku is required (≤ 40 characters)")
            if not name or len(name) > 200:
                raise ValueError("name is required (≤ 200 characters)")
            if sku in seen:
                raise ValueError("duplicate sku in file")
            values = {"name": name,
                      "unit_weight_g": _number(record.get("unit_weight_g"), Decimal, True),
                      "weight_tolerance_pct": _number(record.get("weight_tolerance_pct"), Decimal, False) or Decimal(5),
                      "length_mm": _number(record.get("length_mm"), int, False),
                      "width_mm": _number(record.get("width_mm"), int, False),
                      "height_mm": _number(record.get("height_mm"), int, False)}
        except (ValueError, AttributeError) as error:
            report.errors.append({"row": index, "sku": record.get("sku") if isinstance(record, dict) else None,
                                  "message": str(error)})
            report.skipped += 1
            continue
        seen.add(sku)
        product = existing.get(sku)
        if product is None:
            report.created += 1
            if not dry_run:
                session.add(Product(sku=sku, **values))
        else:
            report.updated += 1
            if not dry_run:
                for key, value in values.items():
                    setattr(product, key, value)
    if dry_run:
        session.rollback()
    else:
        session.commit()
    return report
