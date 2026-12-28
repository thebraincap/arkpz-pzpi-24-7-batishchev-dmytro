"""Перевірка розгорнутої системи DeskPick за головними функціями з Vision & Scope (MF-1…MF-10).

Звертається до системи так само, як зовнішні клієнти: через nginx (HTTPS з перевіркою сертифіката
власного CA) і до локального API робота (HTTPS + X-Local-Token). Створює невелике тестове
замовлення, планує його та чекає, поки робот виконає рейс.

Використання (у мережі розгортання): python scripts/verify_deployment.py
Змінні: PUBLIC_URL (https://proxy), ROBOT_URL (https://robot:8443), CA_CERT (/certs/ca.crt),
ROBOT_HOME (/robot), ADMIN_EMAIL, ADMIN_PASSWORD.
"""
import json
import os
import socket
import ssl
import sys
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import httpx

PUBLIC_URL = os.getenv("PUBLIC_URL", "https://proxy").rstrip("/")
ROBOT_URL = os.getenv("ROBOT_URL", "https://robot:8443").rstrip("/")
CA_CERT = os.getenv("CA_CERT", "/certs/ca.crt")
ROBOT_HOME = Path(os.getenv("ROBOT_HOME", "/robot"))
TLS: ssl.SSLContext  # створюється в main(): довіряємо лише власному CA розгортання

results: list[tuple[str, bool, str]] = []


def check(feature: str, title: str) -> Callable:
    """Декоратор: виконує перевірку, фіксує результат і не зупиняє решту перевірок у разі збою."""
    def wrap(func: Callable) -> Callable:
        def run(*args):
            try:
                detail = func(*args) or ""
                results.append((f"{feature} {title}", True, str(detail)))
                return True
            except Exception as error:  # noqa: BLE001 – звіт має містити будь-яку причину збою
                results.append((f"{feature} {title}", False, f"{type(error).__name__}: {error}"))
                return False
        return run
    return wrap


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


# ---------------------------------------------------------------------- інфраструктура
@check("INF", "HTTPS, TLS 1.3, перевірка сертифіката CA")
def tls_version() -> str:
    host = urlsplit(PUBLIC_URL).hostname
    with socket.create_connection((host, 443), timeout=5) as raw, TLS.wrap_socket(raw, server_hostname=host) as tls:
        version, cipher = tls.version(), tls.cipher()[0]
    expect(version == "TLSv1.3", f"очікувався TLSv1.3, отримано {version}")
    return f"{version}, {cipher}"


@check("INF", "HTTP перенаправляється на HTTPS, заголовки безпеки")
def redirect_and_headers() -> str:
    plain = httpx.get(PUBLIC_URL.replace("https://", "http://") + "/health", follow_redirects=False, timeout=5)
    expect(plain.status_code == 301 and plain.headers["location"].startswith("https://"), "немає 301 → https")
    secure = httpx.get(PUBLIC_URL + "/health", verify=TLS, timeout=5)
    expect(secure.json() == {"status": "ok"}, "health")
    hsts = secure.headers.get("strict-transport-security", "")
    expect("max-age" in hsts and secure.headers.get("x-content-type-options") == "nosniff", "заголовки")
    return f"301 → {plain.headers['location']}; HSTS: {hsts}"


@check("INF", "Swagger UI та OpenAPI доступні через проксі")
def docs() -> str:
    spec = httpx.get(PUBLIC_URL + "/openapi.json", verify=TLS, timeout=10).json()
    expect(httpx.get(PUBLIC_URL + "/docs", verify=TLS, timeout=10).status_code == 200, "docs")
    return f"{spec['info']['title']} {spec['info']['version']}, {sum(len(v) for v in spec['paths'].values())} операцій"


# ---------------------------------------------------------------------- бізнес-логіка
class Context:
    """Стан між перевірками (клієнт адміністратора, створені об'єкти)."""

    client: httpx.Client
    warehouse: dict
    robot: dict
    order: dict
    execution: dict
    robot_client: httpx.Client


ctx = Context()


@check("SEC", "Автентифікація: вхід адміністратора, відмова з неправильним паролем")
def login() -> str:
    ctx.client = httpx.Client(base_url=PUBLIC_URL + "/api/v1", verify=TLS, timeout=30)
    email = os.getenv("ADMIN_EMAIL", "admin@example.com")
    bad = ctx.client.post("/auth/login", json={"email": email, "password": "wrong-password"})
    expect(bad.status_code == 401, f"неправильний пароль → {bad.status_code}")
    tokens = ctx.client.post("/auth/login", json={"email": email,
                                                  "password": os.getenv("ADMIN_PASSWORD", "Admin12345!")})
    tokens.raise_for_status()
    ctx.client.headers["Authorization"] = f"Bearer {tokens.json()['access_token']}"
    return "JWT отримано, неправильний пароль → 401"


@check("MF-1", "Склад: комірки з координатами та залишками")
def warehouse() -> str:
    ctx.warehouse = ctx.client.get("/warehouses").json()["items"][0]
    cells = ctx.client.get(f"/warehouses/{ctx.warehouse['id']}/cells").json()
    products = ctx.client.get("/products", params={"limit": 100}).json()
    expect(len(cells) > 0 and products["total"] > 0, "немає комірок або товарів")
    return f"«{ctx.warehouse['name']}»: {len(cells)} комірок, {products['total']} товарів"


@check("MF-2", "Замовлення: створення")
def create_order() -> str:
    products = ctx.client.get("/products", params={"limit": 100}).json()["items"]
    light = min(products, key=lambda p: p["unit_weight_g"])
    ctx.order = ctx.client.post("/orders", json={
        "warehouse_id": ctx.warehouse["id"], "external_ref": f"SMOKE-{int(time.time())}", "priority": 5,
        "items": [{"product_id": light["id"], "quantity": 1}]}).raise_for_status().json()
    return f"{ctx.order['external_ref']}: {light['sku']} × 1, статус {ctx.order['status']}"


@check("MF-3", "Інтелектуальна черга: оцінка S = w1·P + w2·U + w3·A")
def queue() -> str:
    entries = ctx.client.get(f"/warehouses/{ctx.warehouse['id']}/queue").json()
    mine = next(e for e in entries if e["order_id"] == ctx.order["id"])
    return f"замовлення на позиції {mine['position']} з {len(entries)}, S = {mine['components']['score']}"


@check("MF-4", "Планування: рейси (FFD), маршрут (NN + 2-opt), вибір робота")
def plan() -> str:
    result = ctx.client.post(f"/orders/{ctx.order['id']}/plan", json={}).raise_for_status().json()
    expect(result["robot_id"] is not None, "робота не призначено (чи працює контейнер robot?)")
    ctx.robot = ctx.client.get(f"/robots/{result['robot_id']}").json()
    return f"рейсів {result['trips']}, робот «{ctx.robot['name']}», час переміщень {result['optimized_travel_s']} с"


@check("MF-5", "Взаємодія з роботом: IoT-клієнт отримав і виконав завдання")
def execution() -> str:
    task = ctx.client.get("/robot-tasks", params={"limit": 100}).json()["items"]
    task_id = next(t["id"] for t in task if t["order_id"] == ctx.order["id"])
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        items = ctx.client.get("/executions", params={"task_id": task_id}).json()["items"]
        if items and items[0]["result"] is not None:
            ctx.execution = ctx.client.get(f"/executions/{items[0]['id']}").json()
            expect(ctx.execution["result"] == "success", f"результат {ctx.execution['result']}")
            return f"виконання #{ctx.execution['id']}: {ctx.execution['result']}, {ctx.execution['picked_units']} од."
        time.sleep(2)
    raise TimeoutError("робот не завершив завдання за 120 с")


@check("MF-5", "Телеметрія робота надходить")
def telemetry() -> str:
    records = ctx.client.get(f"/robots/{ctx.robot['id']}/telemetry", params={"limit": 1}).json()
    expect(records, "телеметрії немає")
    last, robot = records[0], ctx.client.get(f"/robots/{ctx.robot['id']}").json()
    return (f"стан {last['state']}, CPU {last.get('cpu_temperature_c')} °C, ПЗ робота {robot['software_version']}, "
            f"останній зв'язок {robot['last_seen_at'][11:19]} UTC")


@check("MF-6", "Контроль якості: сканування мітки, перевірка кількості датчиком")
def quality() -> str:
    steps = ctx.execution["details"]["steps"]
    expect(all(s.get("verified") for s in steps), "кількість не підтверджено")
    scans = ctx.client.get("/scans", params={"limit": 5}).json()
    count = scans["total"] if isinstance(scans, dict) else len(scans)
    return f"кроків підтверджено: {len(steps)}; записів сканування в архіві: {count}"


@check("MF-10", "Архів: траєкторія виконання, звіт і пояснення")
def archive() -> str:
    trajectory = ctx.execution["trajectory"]
    expect(trajectory and trajectory["point_count"] >= 2, "немає траєкторії")
    explanation = ctx.client.post(f"/executions/{ctx.execution['id']}/explain").json()
    return f"траєкторія: {trajectory['point_count']} точок, {trajectory['length_mm']} мм; пояснення: {explanation['source']}"


@check("MF-7", "Аналітика: KPI та ABC-аналіз")
def analytics() -> str:
    kpi = ctx.client.get(f"/warehouses/{ctx.warehouse['id']}/kpi").json()
    abc = ctx.client.get(f"/warehouses/{ctx.warehouse['id']}/abc-analysis").json()
    return f"виконань {kpi['executions_total']}, відібрано {kpi['picked_units']} од., ABC: {len(abc['items'])} товарів"


@check("MF-9", "Локалізація: uk/en, метрична/імперська система, часовий пояс")
def localization() -> str:
    path = f"/warehouses/{ctx.warehouse['id']}/kpi"
    uk = ctx.client.get(path, headers={"Accept-Language": "uk"}).json()["display"]
    en = ctx.client.get(path, params={"units": "imperial", "tz": "America/New_York"},
                        headers={"Accept-Language": "en"}).json()["display"]
    expect(uk["picked_mass"] != en["picked_mass"], "одиниці не перетворено")
    return f"uk: {uk['picked_mass']}, {uk['period_to']} | en: {en['picked_mass']}, {en['period_to']}"


@check("MF-8", "Адміністрування: налаштування, резервна копія, експорт")
def administration() -> str:
    ctx.client.get("/admin/settings").raise_for_status()
    backup = ctx.client.post("/admin/backups", json={"label": "smoke"}).raise_for_status().json()
    export = ctx.client.get("/admin/export/products", params={"format": "csv"})
    export.raise_for_status()
    return f"копія {backup['name']} ({backup['size_bytes']} Б); експорт товарів CSV: {len(export.text.splitlines()) - 1} рядків"


@check("MF-8", "Сертифікати розгортання в реєстрі, журнал аудиту, стан системи")
def certificates() -> str:
    certs = ctx.client.get("/admin/certificates").json()
    expect(any(c["name"] == "nginx-tls" for c in certs), "сертифікат nginx не зареєстровано")
    audit = ctx.client.get("/admin/audit-log", params={"limit": 1}).json()
    status = ctx.client.get("/admin/system/status").json()
    return (f"сертифікатів {len(certs)} ({', '.join(c['name'] + ': ' + c['status'] for c in certs)}); "
            f"записів аудиту {audit['total']}; версія {status.get('version')}")


# ---------------------------------------------------------------------- налаштування IoT-клієнта
@check("IoT", "Локальний API робота: HTTPS, токен, стан")
def robot_api() -> str:
    token = json.loads((ROBOT_HOME / "secrets.json").read_text(encoding="utf-8"))["local_api_token"]
    ctx.robot_client = httpx.Client(base_url=ROBOT_URL, verify=TLS, timeout=30,
                                    headers={"X-Local-Token": token})
    expect(httpx.get(ROBOT_URL + "/status", verify=TLS, timeout=5).status_code == 401, "доступ без токена")
    status = ctx.robot_client.get("/status").json()
    return f"без токена → 401; ПЗ {status['version']}, безпека {status['safety']}, буфер {status['outbox']}"


@check("IoT", "Зміна налаштувань робота з перевіркою значень")
def robot_config() -> str:
    invalid = ctx.robot_client.patch("/config", json={"sensor.median_window": 4})
    expect(invalid.status_code == 422, f"некоректне значення → {invalid.status_code}")
    speed = ctx.robot_client.get("/config").json()["hardware"]["max_speed_mm_s"]
    changed = ctx.robot_client.patch("/config", json={"hardware.max_speed_mm_s": 90}).json()
    ctx.robot_client.patch("/config", json={"hardware.max_speed_mm_s": speed})
    return f"некоректне → 422; швидкість {speed} → {changed['config']['hardware']['max_speed_mm_s']} → {speed}"


def main() -> int:
    global TLS
    TLS = ssl.create_default_context(cafile=CA_CERT)
    for step in (tls_version, redirect_and_headers, docs, login, warehouse, create_order, queue, plan,
                 execution, telemetry, quality, archive, analytics, localization, administration,
                 certificates, robot_api, robot_config):
        step()
    width = max(len(name) for name, _, _ in results)
    for name, ok, detail in results:
        print(f"{'✓' if ok else '✗'} {name.ljust(width)}  {detail}")
    failed = sum(1 for _, ok, _ in results if not ok)
    print(f"\nПеревірок: {len(results)}, успішно: {len(results) - failed}, помилок: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
