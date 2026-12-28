"""Локалізація повідомлень IoT-клієнта та форматування величин (метрична/імперська система)."""
import json
from functools import lru_cache
from pathlib import Path

LOCALES_DIR = Path(__file__).parent / "locales"
MM_PER_INCH = 25.4


@lru_cache(maxsize=4)
def _catalog(language: str) -> dict[str, str]:
    """Завантажує каталог повідомлень (UTF-8)."""
    path = LOCALES_DIR / f"{language}.json"
    if not path.exists():
        path = LOCALES_DIR / "en.json"
    return json.loads(path.read_text(encoding="utf-8"))


def t(key: str, language: str = "uk", **params: object) -> str:
    """Повертає перекладене повідомлення з параметрами."""
    template = _catalog(language).get(key) or _catalog("en").get(key, key)
    return template.format(**params)


def pick_language(accept_language: str | None, default: str = "uk") -> str:
    """Обирає мову із заголовка Accept-Language (підтримуються uk та en)."""
    if not accept_language:
        return default
    for part in accept_language.split(","):
        code = part.split(";")[0].strip().lower()[:2]
        if code in ("uk", "en"):
            return code
    return default


def length(mm: float, units: str, language: str = "uk") -> str:
    """Довжина в мм або дюймах з десятковим роздільником мови."""
    value, unit = (mm / MM_PER_INCH, "in") if units == "imperial" else (mm, "мм" if language == "uk" else "mm")
    text = f"{value:.1f}"
    return f"{text.replace('.', ',') if language == 'uk' else text} {unit}"


def temperature(celsius: float, units: str) -> str:
    """Температура в °C або °F."""
    return f"{celsius * 9 / 5 + 32:.1f} °F" if units == "imperial" else f"{celsius:.1f} °C"
