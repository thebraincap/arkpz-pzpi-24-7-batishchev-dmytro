"""Локалізація повідомлень API (українська та англійська мови)."""
import json
from functools import lru_cache
from pathlib import Path

from app.core.config import settings

_LOCALES_DIR = Path(__file__).resolve().parent.parent / "locales"


@lru_cache
def _load_catalog(locale: str) -> dict[str, str]:
    """Завантажує каталог повідомлень для вказаної мови."""
    path = _LOCALES_DIR / f"{locale}.json"
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def resolve_locale(accept_language: str | None) -> str:
    """Визначає мову з заголовка Accept-Language з урахуванням вагових коефіцієнтів q."""
    if not accept_language:
        return settings.default_locale
    candidates: list[tuple[float, str]] = []
    for part in accept_language.split(","):
        pieces = part.strip().split(";")
        language = pieces[0].strip().lower().split("-")[0]
        weight = 1.0
        for param in pieces[1:]:
            name, _, value = param.strip().partition("=")
            if name == "q":
                try:
                    weight = float(value)
                except ValueError:
                    weight = 0.0
        candidates.append((weight, language))
    for _, language in sorted(candidates, key=lambda item: item[0], reverse=True):
        if language in settings.supported_locales:
            return language
    return settings.default_locale


def translate(key: str, locale: str, **params: object) -> str:
    """Повертає перекладене повідомлення з підставленими параметрами."""
    catalog = _load_catalog(locale)
    template = catalog.get(key) or _load_catalog(settings.default_locale).get(key, key)
    return template.format(**params)
