"""Планувальник резервних копій розгорнутої системи DeskPick.

Раз на BACKUP_INTERVAL_HOURS годин входить як адміністратор і викликає POST /admin/backups з
міткою «scheduled». Кількість збережених копій обмежує сам сервер (налаштування backup_keep), тож
каталог копій не росте безкінечно. Перша копія створюється через BACKUP_FIRST_DELAY_MIN хвилин після
старту. Збої (сервер перезапускається, мережа) не зупиняють планувальник: спроба повторюється через
5 хвилин.

Змінні середовища: API_URL, ADMIN_EMAIL, ADMIN_PASSWORD, BACKUP_INTERVAL_HOURS, BACKUP_FIRST_DELAY_MIN.
"""
import os
import time
from datetime import datetime, timezone

import httpx

API_URL = os.getenv("API_URL", "http://api:8000").rstrip("/") + "/api/v1"
INTERVAL_S = float(os.getenv("BACKUP_INTERVAL_HOURS", "24")) * 3600
FIRST_DELAY_S = float(os.getenv("BACKUP_FIRST_DELAY_MIN", "10")) * 60
RETRY_S = 300


def log(message: str) -> None:
    print(f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} UTC  {message}", flush=True)


def make_backup() -> dict:
    """Створює одну резервну копію від імені адміністратора."""
    with httpx.Client(base_url=API_URL, timeout=120) as client:
        tokens = client.post("/auth/login", json={"email": os.getenv("ADMIN_EMAIL", "admin@example.com"),
                                                  "password": os.getenv("ADMIN_PASSWORD", "Admin12345!")})
        tokens.raise_for_status()
        client.headers["Authorization"] = f"Bearer {tokens.json()['access_token']}"
        response = client.post("/admin/backups", json={"label": "scheduled"})
        response.raise_for_status()
        return response.json()


def main() -> None:
    log(f"планувальник запущено: кожні {INTERVAL_S / 3600:g} год, перша копія через {FIRST_DELAY_S / 60:g} хв")
    time.sleep(FIRST_DELAY_S)
    while True:
        try:
            info = make_backup()
            log(f"копія {info['name']} ({info['size_bytes']} Б, SHA-256 {info['sha256'][:16]}…)")
            delay = INTERVAL_S
        except (httpx.HTTPError, KeyError, ValueError) as error:
            log(f"не вдалося створити копію: {error}; повтор через {RETRY_S // 60} хв")
            delay = RETRY_S
        time.sleep(delay)


if __name__ == "__main__":
    main()
