"""Оцінка пріоритету замовлень у черзі.

S = w1·P + w2·U + w3·A, де
  P = (priority − 1) / 4                                 – нормований пріоритет (1…5 → 0…1);
  U = 1 / (1 + max(0, T_deadline − T_now − T_exec) / τ)  – терміновість (1, якщо запасу часу немає);
  A = min(1, T_wait / T_max)                              – «старіння», що запобігає голодуванню.
"""
from dataclasses import dataclass
from datetime import datetime

from app.services.settings import SystemSettings


@dataclass(frozen=True)
class ScoreBreakdown:
    """Складові оцінки пріоритету замовлення."""

    priority: float
    urgency: float
    age: float
    score: float
    slack_s: float | None


def priority_component(priority: int) -> float:
    """Нормує пріоритет 1…5 у діапазон 0…1."""
    return (min(max(priority, 1), 5) - 1) / 4


def urgency_component(deadline: datetime | None, now: datetime, execution_s: float,
                      tau_s: float) -> tuple[float, float | None]:
    """Повертає терміновість U і запас часу (с). Без дедлайну U = 0."""
    if deadline is None:
        return 0.0, None
    slack = (deadline - now).total_seconds() - execution_s
    return 1.0 / (1.0 + max(0.0, slack) / tau_s), slack


def age_component(created_at: datetime, now: datetime, max_wait_s: float) -> float:
    """Повертає нормований час очікування A = min(1, T_wait / T_max)."""
    waited = max(0.0, (now - created_at).total_seconds())
    return min(1.0, waited / max_wait_s)


def score_order(priority: int, deadline: datetime | None, created_at: datetime, now: datetime,
                execution_s: float, config: SystemSettings) -> ScoreBreakdown:
    """Обчислює інтегральну оцінку S та її складові."""
    p = priority_component(priority)
    u, slack = urgency_component(deadline, now, execution_s, config.urgency_tau_s)
    a = age_component(created_at, now, config.max_wait_s)
    score = (config.queue_weight_priority * p + config.queue_weight_urgency * u
             + config.queue_weight_age * a)
    return ScoreBreakdown(round(p, 4), round(u, 4), round(a, 4), round(score, 4),
                          round(slack, 1) if slack is not None else None)
