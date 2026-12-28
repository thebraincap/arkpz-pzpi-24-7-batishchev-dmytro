"""Системні налаштування: значення за замовчуванням, перевірка та збереження в БД."""
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from app.models import SystemSetting

SETTINGS_KEY = "system"


class SystemSettings(BaseModel):
    """Параметри бізнес-логіки, які адміністратор змінює без перезапуску сервера."""

    model_config = ConfigDict(extra="forbid")

    # Вагові коефіцієнти оцінки пріоритету S = w1·P + w2·U + w3·A (сума дорівнює 1).
    queue_weight_priority: float = Field(0.5, ge=0, le=1)
    queue_weight_urgency: float = Field(0.35, ge=0, le=1)
    queue_weight_age: float = Field(0.15, ge=0, le=1)
    urgency_tau_s: float = Field(1800, gt=0, description="Масштаб запасу часу τ, с")
    max_wait_s: float = Field(3600, gt=0, description="Час очікування, після якого A = 1, с")
    avg_step_s: float = Field(12, gt=0, description="Оцінка тривалості одного кроку відбору, с")
    pick_time_s: float = Field(4, ge=0, description="Час захоплення й опускання товару, с")
    z_travel_mm: float = Field(60, ge=0, description="Хід маніпулятора по осі Z на один відбір, мм")
    auto_assign: bool = True
    llm_enabled: bool = True
    llm_model: str = Field("claude-opus-5-6", max_length=60)
    telemetry_retention_days: int = Field(30, ge=1, le=3650)
    backup_keep: int = Field(10, ge=1, le=100)
    cert_warning_days: int = Field(30, ge=1, le=365)

    @model_validator(mode="after")
    def _weights_sum_to_one(self) -> "SystemSettings":
        total = self.queue_weight_priority + self.queue_weight_urgency + self.queue_weight_age
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"queue weights must sum to 1, got {total:.3f}")
        return self


def load_settings(session: Session) -> SystemSettings:
    """Повертає налаштування: збережені значення поверх значень за замовчуванням."""
    record = session.get(SystemSetting, SETTINGS_KEY)
    stored = record.value if record is not None else {}
    known = {key: value for key, value in stored.items() if key in SystemSettings.model_fields}
    return SystemSettings(**{**SystemSettings().model_dump(), **known})


def save_settings(session: Session, new_settings: SystemSettings) -> SystemSettings:
    """Зберігає налаштування в таблиці system_settings."""
    record = session.get(SystemSetting, SETTINGS_KEY)
    if record is None:
        session.add(SystemSetting(key=SETTINGS_KEY, value=new_settings.model_dump()))
    else:
        record.value = new_settings.model_dump()
    session.commit()
    return new_settings
