"""Конфігурація IoT-клієнта: значення за замовчуванням, перевірка, збереження та секрети.

Налаштування зберігаються у файлі JSON (config.json), а секрети – ключ пристрою та токен
локального API – в окремому файлі secrets.json з правами доступу 0600, щоб їх не можна було
випадково опублікувати разом із конфігурацією. Будь-який параметр можна перевизначити
змінною середовища DESKPICK_<СЕКЦІЯ>_<ПАРАМЕТР>.
"""
import json
import os
import secrets as token_generator
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


@dataclass
class ServerConfig:
    """Підключення до серверної частини."""

    url: str = "http://localhost:8000"
    ca_cert: str | None = None          # шлях до сертифіката ЦС для перевірки HTTPS сервера
    verify_tls: bool = True
    timeout_s: float = 10.0
    poll_interval_s: float = 2.0
    telemetry_interval_s: float = 5.0


@dataclass
class HardwareConfig:
    """Параметри механіки та приводів."""

    backend: str = "sim"                # sim – симулятор, rpi – Raspberry Pi з реальними приводами
    steps_per_mm_x: float = 80.0
    steps_per_mm_y: float = 80.0
    steps_per_mm_z: float = 400.0
    max_speed_mm_s: float = 100.0
    max_accel_mm_s2: float = 400.0
    z_safe_mm: float = 115.0           # висота безпечного переміщення над комірками
    grip_offset_mm: float = 2.0
    sensor_floor_distance_mm: float = 150.0   # відстань від датчика до дна комірки на висоті z_safe
    trajectory_dt_s: float = 0.1
    max_trajectory_points: int = 500


@dataclass
class SafetyConfig:
    """Параметри безпеки."""

    zone_margin_mm: float = 5.0
    keep_out_zones: list[list[list[float]]] = field(default_factory=list)  # [[x1,y1,z1],[x2,y2,z2]]
    intrusion_threshold_mm: float = 25.0
    intrusion_hysteresis_mm: float = 15.0
    intrusion_confirm_samples: int = 3
    max_cpu_temp_c: float = 80.0


@dataclass
class SensorConfig:
    """Фільтрація датчика відстані."""

    median_window: int = 5
    kalman_q: float = 0.5
    kalman_r: float = 9.0
    samples_per_measurement: int = 15


@dataclass
class PickingConfig:
    """Логіка відбору."""

    verify_count: bool = True
    min_confidence: float = 0.4
    max_grip_attempts: int = 3


@dataclass
class LocalApiConfig:
    """Локальний API налаштування (мобільний застосунок у локальній мережі, сервісний інженер)."""

    enabled: bool = True
    host: str = "127.0.0.1"
    port: int = 8443
    tls_cert: str | None = None
    tls_key: str | None = None


@dataclass
class UiConfig:
    """Мова повідомлень і одиниці вимірювання локального інтерфейсу."""

    language: str = "uk"
    units: str = "metric"


@dataclass
class Config:
    """Повна конфігурація IoT-клієнта."""

    server: ServerConfig = field(default_factory=ServerConfig)
    hardware: HardwareConfig = field(default_factory=HardwareConfig)
    safety: SafetyConfig = field(default_factory=SafetyConfig)
    sensor: SensorConfig = field(default_factory=SensorConfig)
    picking: PickingConfig = field(default_factory=PickingConfig)
    local_api: LocalApiConfig = field(default_factory=LocalApiConfig)
    ui: UiConfig = field(default_factory=UiConfig)


@dataclass
class Secrets:
    """Секрети пристрою (не зберігаються в config.json)."""

    device_key: str | None = None
    local_api_token: str = field(default_factory=lambda: token_generator.token_urlsafe(24))


class ConfigError(ValueError):
    """Помилки перевірки конфігурації (перелік повідомлень)."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


def validate(config: Config) -> list[str]:
    """Перевіряє допустимість значень; повертає список помилок."""
    errors: list[str] = []
    s, h, sf, sn, p, la, ui = (config.server, config.hardware, config.safety, config.sensor,
                               config.picking, config.local_api, config.ui)
    if not s.url.startswith(("http://", "https://")):
        errors.append("server.url must start with http:// or https://")
    if s.url.startswith("http://") and urlsplit(s.url).hostname not in ("localhost", "127.0.0.1", "::1"):
        errors.append("server.url: plain HTTP is allowed only for localhost, use HTTPS")
    if s.ca_cert and not Path(s.ca_cert).is_file():
        errors.append(f"server.ca_cert: file {s.ca_cert} not found")
    if not 1 <= s.timeout_s <= 120:
        errors.append("server.timeout_s must be in [1; 120]")
    if not 0.2 <= s.poll_interval_s <= 60 or not 1 <= s.telemetry_interval_s <= 300:
        errors.append("server polling intervals are out of range")
    if h.backend not in ("sim", "rpi"):
        errors.append("hardware.backend must be 'sim' or 'rpi'")
    for axis in "xyz":
        if not 1 <= getattr(h, f"steps_per_mm_{axis}") <= 10_000:
            errors.append(f"hardware.steps_per_mm_{axis} must be in [1; 10000]")
    if not 1 <= h.max_speed_mm_s <= 500 or not 10 <= h.max_accel_mm_s2 <= 5000:
        errors.append("hardware speed/acceleration are out of range")
    if not 0 < h.trajectory_dt_s <= 1 or not 10 <= h.max_trajectory_points <= 2000:
        errors.append("hardware trajectory sampling is out of range")
    if h.sensor_floor_distance_mm <= h.grip_offset_mm:
        errors.append("hardware.sensor_floor_distance_mm must exceed grip_offset_mm")
    for zone in sf.keep_out_zones:
        if len(zone) != 2 or any(len(corner) != 3 for corner in zone) or \
                any(zone[0][i] >= zone[1][i] for i in range(3)):
            errors.append("safety.keep_out_zones: each zone is [[xmin,ymin,zmin],[xmax,ymax,zmax]]")
    if sf.intrusion_threshold_mm <= 0 or sf.intrusion_hysteresis_mm < 0 or sf.intrusion_confirm_samples < 1:
        errors.append("safety intrusion parameters are invalid")
    if sn.median_window < 1 or sn.median_window % 2 == 0:
        errors.append("sensor.median_window must be a positive odd number")
    if sn.kalman_q < 0 or sn.kalman_r <= 0 or sn.samples_per_measurement < 1:
        errors.append("sensor Kalman parameters are invalid")
    if not 0 <= p.min_confidence <= 1 or not 1 <= p.max_grip_attempts <= 10:
        errors.append("picking parameters are out of range")
    if not 1 <= la.port <= 65535 or bool(la.tls_cert) != bool(la.tls_key):
        errors.append("local_api: port must be 1..65535, tls_cert and tls_key are set together")
    if ui.language not in ("uk", "en") or ui.units not in ("metric", "imperial"):
        errors.append("ui.language must be uk|en, ui.units metric|imperial")
    return errors


def _from_dict(cls: type, data: dict[str, Any], path: str = "") -> Any:
    """Створює вкладений dataclass зі словника, відхиляючи невідомі ключі."""
    known = {f.name: f for f in fields(cls)}
    unknown = set(data) - set(known)
    if unknown:
        raise ConfigError([f"unknown setting {path}{name}" for name in sorted(unknown)])
    values = {}
    for name, value in data.items():
        default = getattr(cls(), name)
        values[name] = _from_dict(type(default), value, f"{path}{name}.") if is_dataclass(default) else value
    return cls(**values)


def _coerce(raw: str, current: Any) -> Any:
    """Перетворює текстове значення (змінна середовища, CLI) на тип поточного параметра."""
    if isinstance(current, bool):
        if raw.lower() not in ("true", "false", "1", "0", "yes", "no"):
            raise ConfigError([f"'{raw}' is not a boolean"])
        return raw.lower() in ("true", "1", "yes")
    if isinstance(current, int):
        return int(raw)
    if isinstance(current, float):
        return float(raw.replace(",", "."))
    if isinstance(current, list):
        return json.loads(raw)
    return None if raw.lower() in ("", "null", "none") else raw


def set_value(config: Config, dotted: str, raw: Any) -> Config:
    """Змінює параметр за шляхом «секція.параметр» і перевіряє результат (повертає нову копію)."""
    section, _, name = dotted.partition(".")
    data = asdict(config)
    if section not in data or name not in data[section]:
        raise ConfigError([f"unknown setting {dotted}"])
    current = data[section][name]
    try:
        data[section][name] = _coerce(raw, current) if isinstance(raw, str) else raw
    except (ValueError, json.JSONDecodeError) as error:
        raise ConfigError([f"{dotted}: {error}"]) from error
    updated = _from_dict(Config, data)
    problems = validate(updated)
    if problems:
        raise ConfigError(problems)
    return updated


RESERVED_ENV = frozenset({"DESKPICK_DEVICE_KEY", "DESKPICK_HOME"})


def apply_env(config: Config, environ: Mapping[str, str]) -> Config:
    """Застосовує змінні DESKPICK_<СЕКЦІЯ>_<ПАРАМЕТР> (наприклад, DESKPICK_LOCAL_API_PORT=9443)."""
    sections = sorted((f.name for f in fields(Config)), key=len, reverse=True)  # local_api раніше за local
    for key, value in sorted(environ.items()):
        if not key.startswith("DESKPICK_") or key in RESERVED_ENV:
            continue
        rest = key[len("DESKPICK_"):].lower()
        section = next((name for name in sections if rest.startswith(name + "_")), None)
        if section is None:
            raise ConfigError([f"{key}: unknown settings section"])
        config = set_value(config, f"{section}.{rest[len(section) + 1:]}", value)
    return config


class ConfigStore:
    """Читання та атомарне збереження конфігурації і секретів у каталозі пристрою."""

    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory)
        self.config_path = self.directory / "config.json"
        self.secrets_path = self.directory / "secrets.json"

    def load(self) -> Config:
        """Завантажує конфігурацію (або значення за замовчуванням) і застосовує змінні середовища."""
        data = json.loads(self.config_path.read_text(encoding="utf-8")) if self.config_path.exists() else {}
        config = _from_dict(Config, data)
        config = apply_env(config, os.environ)
        problems = validate(config)
        if problems:
            raise ConfigError(problems)
        return config

    def save(self, config: Config) -> None:
        """Атомарно записує конфігурацію (через тимчасовий файл)."""
        self.directory.mkdir(parents=True, exist_ok=True)
        temporary = self.config_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(asdict(config), ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.config_path)

    def load_secrets(self) -> Secrets:
        """Завантажує секрети; за відсутності файлу створює його з новим токеном локального API."""
        if self.secrets_path.exists():
            return Secrets(**json.loads(self.secrets_path.read_text(encoding="utf-8")))
        secrets = Secrets(device_key=os.getenv("DESKPICK_DEVICE_KEY"))
        self.save_secrets(secrets)
        return secrets

    def save_secrets(self, secrets: Secrets) -> None:
        """Зберігає секрети з правами 0600 (лише власник)."""
        self.directory.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(self.secrets_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump(asdict(secrets), file, indent=2)
        os.chmod(self.secrets_path, 0o600)


def public_view(config: Config) -> dict[str, Any]:
    """Конфігурація для відображення (секретів у ній немає за побудовою)."""
    return asdict(config)
