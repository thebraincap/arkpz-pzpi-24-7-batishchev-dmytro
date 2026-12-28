"""Пояснення нестачі товару та невдалого комплектування.

Спочатку з БД збираються структуровані факти (кількості, коди помилок, події робота,
розбіжності). Далі текст формує мовна модель Claude (Anthropic API), якщо її ввімкнено
та задано ключ; інакше – або в разі будь-якої помилки API – детермінований генератор на правилах.
Модель отримує лише технічні факти без персональних даних користувачів.
"""
import json
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import anthropic
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (Cell, Discrepancy, Order, OrderItem, Product, RobotEvent, StockItem, TaskExecution,
                        TelemetryRecord)
from app.models.enums import DiscrepancyStatus
from app.services.settings import SystemSettings

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "You are the diagnostics assistant of DeskPick, a warehouse system where a small desktop "
    "robot arm (Raspberry Pi, camera, distance sensor, limit switches) picks parts from grid cells. "
    "You receive JSON facts about a stock shortage or a failed picking execution. Explain to a "
    "warehouse manager, in 3-5 short sentences, the most likely cause and one or two concrete next "
    "steps. Use only the given facts; if they are insufficient, say what should be checked. "
    "Do not use Markdown headings or lists. Answer in the language requested in the facts.")

LANGUAGE_NAMES = {"uk": "Ukrainian", "en": "English"}

# Підказки для кодів помилок IoT-клієнта (використовуються генератором на правилах).
ERROR_HINTS = {
    "uk": {
        "grip_failed": "захоплювач не втримав товар – перевірте вакуумну присоску/губки та масу товару",
        "item_not_found": "датчик відстані робота не виявив потрібної кількості товару в комірці – можлива фактична нестача або неправильне розміщення",
        "weight_mismatch": "маса відібраного не відповідає очікуваній – можливий інший товар або неповна кількість",
        "zone_intrusion": "датчик відстані зафіксував сторонній об'єкт у робочій зоні – рух зупинено з міркувань безпеки",
        "emergency_stop": "спрацювала апаратна аварійна зупинка",
        "limit_switch": "спрацював кінцевий вимикач – можлива втрата калібрування осей",
        "motion_rejected": "контролер відхилив рух за межі дозволеної зони – перевірте координати комірок і калібрування",
        "timeout": "перевищено час очікування виконання кроку",
    },
    "en": {
        "grip_failed": "the gripper lost the item – check the suction cup/jaws and the item weight",
        "item_not_found": "the robot's distance sensor did not detect the required quantity in the cell – a physical shortage or misplacement is likely",
        "weight_mismatch": "the picked weight differs from the expected one – a wrong item or partial quantity is possible",
        "zone_intrusion": "the distance sensor detected an object in the work zone – motion was stopped for safety",
        "emergency_stop": "the hardware emergency stop was triggered",
        "limit_switch": "a limit switch was triggered – axis calibration may be lost",
        "motion_rejected": "the controller rejected a move outside the allowed zone – check cell coordinates and calibration",
        "timeout": "a picking step timed out",
    },
}


@dataclass
class Explanation:
    """Текст пояснення та його джерело (llm або rules)."""

    text: str
    source: str
    model: str | None
    facts: dict[str, Any]


# ---------------------------------------------------------------- збирання фактів
def shortage_facts(session: Session, order: Order) -> dict[str, Any]:
    """Факти про нестачу: потрібна кількість, залишок, резерв іншими замовленнями, відкриті розбіжності."""
    lines = []
    for item in order.items:
        product = session.get(Product, item.product_id)
        on_hand, reserved = session.execute(
            select(func.coalesce(func.sum(StockItem.quantity), 0), func.coalesce(func.sum(StockItem.reserved_quantity), 0))
            .join(Cell, Cell.id == StockItem.cell_id)
            .where(Cell.warehouse_id == order.warehouse_id, Cell.is_active.is_(True),
                   StockItem.product_id == item.product_id)).one()
        inactive = session.scalar(select(func.coalesce(func.sum(StockItem.quantity), 0))
                                  .join(Cell, Cell.id == StockItem.cell_id)
                                  .where(Cell.warehouse_id == order.warehouse_id, Cell.is_active.is_(False),
                                         StockItem.product_id == item.product_id))
        open_discrepancies = session.scalar(
            select(func.count(Discrepancy.id)).join(OrderItem, OrderItem.id == Discrepancy.order_item_id)
            .where(OrderItem.product_id == item.product_id, Discrepancy.status == DiscrepancyStatus.OPEN))
        available = int(on_hand) - int(reserved)
        lines.append({"sku": product.sku, "name": product.name, "required": item.quantity,
                      "on_hand": int(on_hand), "reserved_by_other_orders": int(reserved),
                      "available": available, "missing": max(0, item.quantity - available),
                      "stock_in_inactive_cells": int(inactive or 0),
                      "open_discrepancies": int(open_discrepancies or 0)})
    return {"kind": "shortage", "order_id": order.id, "order_status": order.status.value,
            "priority": order.priority, "items": lines}


def failure_facts(session: Session, execution: TaskExecution) -> dict[str, Any]:
    """Факти про невдале виконання: результат, код помилки, кроки, події робота й телеметрія у вікні виконання."""
    task = execution.task
    window = [RobotEvent.robot_id == execution.robot_id, RobotEvent.created_at >= execution.started_at]
    telemetry_window = [TelemetryRecord.robot_id == execution.robot_id,
                        TelemetryRecord.recorded_at >= execution.started_at,
                        TelemetryRecord.error_code.is_not(None)]
    if execution.finished_at is not None:
        window.append(RobotEvent.created_at <= execution.finished_at)
        telemetry_window.append(TelemetryRecord.recorded_at <= execution.finished_at)
    events = [{"type": e.event_type.value, "details": e.details}
              for e in session.scalars(select(RobotEvent).where(*window).order_by(RobotEvent.id).limit(20))]
    telemetry_errors = sorted({t.error_code for t in session.scalars(select(TelemetryRecord).where(*telemetry_window))})
    discrepancies = [{"kind": d.kind.value, "expected": d.expected_quantity, "actual": d.actual_quantity}
                     for d in session.scalars(select(Discrepancy).join(OrderItem)
                                              .where(OrderItem.order_id == task.order_id))]
    planned_units = sum(step.quantity for step in task.steps)
    return {"kind": "failure", "execution_id": execution.id, "task_id": task.id,
            "result": execution.result.value if execution.result else None,
            "error_code": execution.error_code, "device_details": execution.details,
            "planned_units": planned_units, "picked_units": execution.picked_units,
            "steps": len(task.steps), "trip": f"{task.trip_no}/{task.trip_count}",
            "robot_events": events, "telemetry_error_codes": telemetry_errors,
            "discrepancies": discrepancies}


# ---------------------------------------------------------------- генератор на правилах
def rule_based_text(facts: dict[str, Any], locale: str) -> str:
    """Формує пояснення за фіксованими правилами (резервний варіант без LLM)."""
    uk = locale == "uk"
    if facts["kind"] == "shortage":
        parts = []
        for line in facts["items"]:
            if line["missing"] <= 0:
                continue
            if uk:
                text = (f"{line['sku']}: потрібно {line['required']}, доступно {line['available']} "
                        f"(на складі {line['on_hand']}, зарезервовано іншими замовленнями "
                        f"{line['reserved_by_other_orders']}), бракує {line['missing']}.")
                if line["stock_in_inactive_cells"]:
                    text += f" {line['stock_in_inactive_cells']} шт. лежать у вимкнених комірках – активуйте їх."
                if line["open_discrepancies"]:
                    text += " Є відкриті розбіжності за цим товаром – залишок може бути завищеним."
            else:
                text = (f"{line['sku']}: required {line['required']}, available {line['available']} "
                        f"(on hand {line['on_hand']}, reserved by other orders "
                        f"{line['reserved_by_other_orders']}), missing {line['missing']}.")
                if line["stock_in_inactive_cells"]:
                    text += f" {line['stock_in_inactive_cells']} pcs are in disabled cells – enable them."
                if line["open_discrepancies"]:
                    text += " There are open discrepancies for this item – recorded stock may be too high."
            parts.append(text)
        if not parts:
            return ("Нестачі немає: усіх товарів достатньо для комплектування." if uk
                    else "No shortage: all items are available for picking.")
        tail = (" Поповніть комірки або зменште кількість у замовленні." if uk
                else " Replenish the cells or reduce the ordered quantity.")
        return " ".join(parts) + tail

    hints = ERROR_HINTS["uk" if uk else "en"]
    codes = [facts.get("error_code"), *(e["type"] for e in facts["robot_events"]), *facts["telemetry_error_codes"]]
    reasons = list(dict.fromkeys(hints[c] for c in codes if c in hints))
    summary = (f"Виконання {facts['execution_id']} завершилося з результатом «{facts['result']}»: "
               f"відібрано {facts['picked_units']} з {facts['planned_units']} од."
               if uk else
               f"Execution {facts['execution_id']} finished with result '{facts['result']}': "
               f"picked {facts['picked_units']} of {facts['planned_units']} units.")
    if reasons:
        summary += (" Імовірна причина: " if uk else " Likely cause: ") + "; ".join(reasons) + "."
    else:
        summary += (" Код помилки не розпізнано – перегляньте траєкторію та фото розбіжностей."
                    if uk else " The error code is not recognised – review the trajectory and discrepancy photos.")
    if facts["discrepancies"]:
        summary += (f" Оператор зафіксував розбіжностей: {len(facts['discrepancies'])}."
                    if uk else f" The operator reported {len(facts['discrepancies'])} discrepancies.")
    return summary


# ---------------------------------------------------------------- LLM
def llm_available(config: SystemSettings) -> bool:
    """LLM використовується, якщо її ввімкнено в налаштуваннях і задано облікові дані API."""
    return config.llm_enabled and bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))


class Explainer:
    """Формує пояснення за допомогою Claude з резервним генератором на правилах."""

    def __init__(self, config: SystemSettings,
                 client_factory: Callable[[], Any] | None = None, force_llm: bool = False) -> None:
        self.config = config
        self.client_factory = client_factory or (lambda: anthropic.Anthropic(timeout=30.0, max_retries=1))
        self.use_llm = force_llm or llm_available(config)

    def explain(self, facts: dict[str, Any], locale: str) -> Explanation:
        """Повертає пояснення; будь-яка помилка LLM призводить до резервного тексту."""
        if self.use_llm:
            try:
                text = self._ask_claude(facts, locale)
                if text:
                    return Explanation(text, "llm", self.config.llm_model, facts)
            except anthropic.APIConnectionError as error:
                logger.warning("LLM недоступна (з'єднання): %s", error)
            except anthropic.RateLimitError as error:
                logger.warning("LLM: перевищено ліміт запитів: %s", error)
            except anthropic.APIStatusError as error:
                logger.warning("LLM повернула помилку %s: %s", error.status_code, error.message)
        return Explanation(rule_based_text(facts, locale), "rules", None, facts)

    def _ask_claude(self, facts: dict[str, Any], locale: str) -> str | None:
        """Надсилає факти моделі Claude і повертає текст відповіді (None – якщо відмова чи обрив)."""
        client = self.client_factory()
        payload = {**facts, "answer_language": LANGUAGE_NAMES.get(locale, "English")}
        response = client.beta.messages.create(
            model=self.config.llm_model,
            max_tokens=4000,
            system=SYSTEM_PROMPT,
            thinking={"type": "adaptive"},
            output_config={"effort": "low"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": json.dumps(payload, ensure_ascii=False, default=str)}],
        )
        if response.stop_reason not in ("end_turn", "max_tokens"):
            logger.info("LLM: stop_reason=%s, використовується резервний текст", response.stop_reason)
            return None
        text = "".join(block.text for block in response.content if block.type == "text").strip()
        return text or None
