"""Початкове налаштування розгорнутої системи DeskPick (запускається один раз після старту API).

Кроки (усі ідемпотентні – повторний запуск нічого не ламає):
1) дочекатися готовності API;
2) зареєструвати адміністратора з облікових даних .env (перший користувач стає адміністратором);
3) за DEMO_DATA=1 і порожньої бази створити демонстраційний склад, товари, замовлення і робота;
4) знайти або зареєструвати робота ROBOT_SERIAL і видати йому ключ пристрою;
5) записати конфігурацію та секрети IoT-клієнта в його каталог даних (ROBOT_HOME);
6) зареєструвати TLS-сертифікати розгортання в адміністративному реєстрі сертифікатів.

Змінні середовища: API_URL, ADMIN_EMAIL, ADMIN_PASSWORD, DEMO_DATA, ROBOT_SERIAL, ROBOT_NAME,
ROBOT_HOME, ROBOT_SERVER_URL, ROBOT_UID, CERTS_DIR.
"""
import json
import os
import secrets
import sys
import time
from pathlib import Path

import httpx

from seed_demo import login_admin, seed

API_URL = os.getenv("API_URL", "http://api:8000").rstrip("/")
BASE_URL = API_URL + "/api/v1"
CERTS_DIR = Path(os.getenv("CERTS_DIR", "/certs"))
ROBOT_HOME = Path(os.getenv("ROBOT_HOME", "/robot"))
ROBOT_SERIAL = os.getenv("ROBOT_SERIAL", "DP-0001")


def wait_for_api(timeout_s: float = 180) -> None:
    """Очікує відповіді /health (API застосовує міграції під час запуску)."""
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            if httpx.get(API_URL + "/health", timeout=3).status_code == 200:
                print(f"[ok] API доступний: {API_URL}")
                return
        except httpx.TransportError:
            pass
        if time.monotonic() > deadline:
            raise SystemExit(f"API не відповідає протягом {timeout_s:.0f} с")
        time.sleep(2)


def find_robot(client: httpx.Client) -> dict | None:
    """Шукає робота за серійним номером."""
    robots = client.get("/robots", params={"limit": 100}).json()["items"]
    return next((r for r in robots if r["serial_number"] == ROBOT_SERIAL), None)


def ensure_robot(client: httpx.Client) -> tuple[dict, str | None]:
    """Повертає робота і, якщо робота щойно створено, його ключ пристрою."""
    warehouses = client.get("/warehouses").json()["items"]
    if not warehouses and os.getenv("DEMO_DATA", "1") == "1":
        robot = seed(client, BASE_URL)
        print("[ok] створено демонстраційні дані: склад 4×6, 6 товарів, 4 замовлення, робот")
        return robot, robot["device_key"]
    robot = find_robot(client)
    if robot is not None:
        print(f"[ok] робот {robot['serial_number']} (#{robot['id']}) уже зареєстрований")
        return robot, None
    if not warehouses:
        warehouses = [client.post("/warehouses", json={
            "name": "Склад", "grid_rows": 4, "grid_columns": 6, "cell_pitch_mm": 70,
            "packing_x_mm": 0, "packing_y_mm": 300, "default_max_weight_g": 300}).raise_for_status().json()]
    robot = client.post("/robots", json={"warehouse_id": warehouses[0]["id"], "serial_number": ROBOT_SERIAL,
                                         "name": os.getenv("ROBOT_NAME", "Picker-1")}).raise_for_status().json()
    print(f"[ok] зареєстровано робота {ROBOT_SERIAL} (#{robot['id']})")
    return robot, robot["device_key"]


def device_key_works(key: str) -> bool:
    """Перевіряє ключ пристрою запитом GET /device/me."""
    return httpx.get(BASE_URL + "/device/me", headers={"X-Device-Key": key}, timeout=5).status_code == 200


def write_robot_files(device_key: str) -> None:
    """Записує config.json (лише якщо його ще немає) і secrets.json (зберігаючи токен локального API)."""
    ROBOT_HOME.mkdir(parents=True, exist_ok=True)
    config_path, secrets_path = ROBOT_HOME / "config.json", ROBOT_HOME / "secrets.json"
    if not config_path.exists():
        config = {
            "server": {"url": os.getenv("ROBOT_SERVER_URL", "https://proxy"), "ca_cert": "/certs/ca.crt"},
            "hardware": {"backend": "sim"},
            "local_api": {"enabled": True, "host": "0.0.0.0", "port": 8443,
                          "tls_cert": "/certs/server.crt", "tls_key": "/certs/server.key"},
        }
        config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[ok] конфігурація робота: {config_path}")
    old = json.loads(secrets_path.read_text(encoding="utf-8")) if secrets_path.exists() else {}
    data = {"device_key": device_key, "local_api_token": old.get("local_api_token") or secrets.token_urlsafe(24)}
    secrets_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    secrets_path.chmod(0o600)
    uid = os.getenv("ROBOT_UID")
    if uid:
        for path in (ROBOT_HOME, config_path, secrets_path):
            os.chown(path, int(uid), int(uid))
    print(f"[ok] секрети робота: {secrets_path} (0600)")


def register_certificates(client: httpx.Client) -> None:
    """Реєструє CA і сертифікат nginx у реєстрі сертифікатів (контроль строку дії в адмін-панелі)."""
    for name, filename, purpose in (("deskpick-local-ca", "ca.crt", "ca"), ("nginx-tls", "server.crt", "server")):
        path = CERTS_DIR / filename
        if not path.exists():
            continue
        response = client.post("/admin/certificates", data={"name": name, "purpose": purpose},
                               files={"file": (filename, path.read_bytes(), "application/x-pem-file")})
        if response.status_code == 201:
            print(f"[ok] сертифікат {filename} зареєстровано як «{name}», дійсний до {response.json()['not_after'][:10]}")
        elif response.status_code == 409:
            print(f"[ok] сертифікат {filename} уже зареєстровано")
        else:
            print(f"[!] не вдалося зареєструвати {filename}: {response.status_code} {response.text[:200]}")


def main() -> None:
    wait_for_api()
    with httpx.Client(base_url=BASE_URL, timeout=30) as client:
        login_admin(client)
        print(f"[ok] адміністратор: {os.getenv('ADMIN_EMAIL', 'admin@example.com')}")
        robot, new_key = ensure_robot(client)
        secrets_path = ROBOT_HOME / "secrets.json"
        current = json.loads(secrets_path.read_text(encoding="utf-8")).get("device_key") \
            if secrets_path.exists() else None
        if new_key:
            write_robot_files(new_key)
        elif current and device_key_works(current):
            print("[ok] ключ пристрою робота чинний")
        else:
            key = client.post(f"/robots/{robot['id']}/rotate-key").raise_for_status().json()["device_key"]
            print("[ok] роботу видано новий ключ пристрою")
            write_robot_files(key)
        register_certificates(client)
    print("Початкове налаштування завершено.")


if __name__ == "__main__":
    try:
        main()
    except httpx.HTTPStatusError as error:
        sys.exit(f"Помилка API: {error.response.status_code} {error.response.text[:300]}")
