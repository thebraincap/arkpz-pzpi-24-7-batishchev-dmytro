"""Заповнює запущений сервер демонстраційними даними через REST API.

Використання: python scripts/seed_demo.py [http://localhost:8000]
Облікові дані адміністратора можна задати змінними ADMIN_EMAIL і ADMIN_PASSWORD.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

import httpx

ADMIN = {"email": os.getenv("ADMIN_EMAIL", "admin@example.com"),
         "password": os.getenv("ADMIN_PASSWORD", "Admin12345!"), "full_name": "Адміністратор DeskPick"}
PRODUCTS = [
    # Залишок у комірці обмежено максимальною масою комірки (300 г).
    {"sku": "LED-5MM-RED", "name": "Світлодіод 5 мм червоний", "unit_weight_g": 0.4, "height_mm": 5},
    {"sku": "RES-10K", "name": "Резистор 10 кОм", "unit_weight_g": 0.3, "height_mm": 3},
    {"sku": "ESP32-DEVKIT", "name": "Плата ESP32 DevKit", "unit_weight_g": 9.5, "height_mm": 7},
    {"sku": "SG90", "name": "Сервопривід SG90", "unit_weight_g": 9.0, "height_mm": 10},
    {"sku": "MOTOR-N20", "name": "Мотор-редуктор N20", "unit_weight_g": 45.0, "height_mm": 12},
    {"sku": "LI-18650", "name": "Акумулятор 18650", "unit_weight_g": 46.5, "height_mm": 18},
]
# Замовлення: пріоритет, дедлайн (None – без дедлайну, "soon" – через 20 хв), позиції (товар, кількість).
ORDERS = [
    ("SHOP-1001", 4, "2027-01-15T18:00:00+02:00", [(0, 3), (5, 1), (2, 1), (1, 2)]),
    ("SHOP-1002", 2, None, [(1, 5), (3, 2)]),
    ("SHOP-1003", 3, "soon", [(4, 3), (5, 2), (2, 1)]),
    ("SHOP-1004", 5, None, [(3, 40)]),
]


def login_admin(client: httpx.Client) -> None:
    """Реєструє адміністратора (перший користувач системи) за потреби і входить від його імені."""
    client.post("/auth/register", json=ADMIN)
    tokens = client.post("/auth/login", json={"email": ADMIN["email"], "password": ADMIN["password"]})
    tokens.raise_for_status()
    client.headers["Authorization"] = f"Bearer {tokens.json()['access_token']}"


def main() -> None:
    """Створює адміністратора, склад, товари, залишки, робота, замовлення та планує перше замовлення черги."""
    base_url = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000") + "/api/v1"
    with httpx.Client(base_url=base_url, timeout=10) as client:
        login_admin(client)
        robot = seed(client, base_url)
        print(f"Робот #{robot['id']}, ключ пристрою (X-Device-Key): {robot['device_key']}")


def seed(client: httpx.Client, base_url: str) -> dict:
    """Створює демонстраційні дані від імені адміністратора; повертає зареєстрованого робота з ключем."""
    warehouse = client.post("/warehouses", json={
        "name": "Демо-макет", "grid_rows": 4, "grid_columns": 6, "cell_pitch_mm": 70,
        "packing_x_mm": 0, "packing_y_mm": 300, "default_max_weight_g": 300}).json()
    cells = client.get(f"/warehouses/{warehouse['id']}/cells").json()

    product_ids = []
    for index, data in enumerate(PRODUCTS):
        product = client.post("/products", json=data).json()
        product_ids.append(product["id"])
        # Товари розміщуються через дві комірки, щоб маршрут мав сенс для оптимізації.
        quantity = min(10, int(300 // data["unit_weight_g"]))
        client.put(f"/cells/{cells[index * 4 + 1]['id']}/stock",
                   json={"product_id": product["id"], "quantity": quantity}).raise_for_status()

    robot = client.post("/robots", json={"warehouse_id": warehouse["id"], "serial_number": "DP-0001",
                                         "name": "Picker-1"}).json()
    # Робот повідомляє про готовність – планувальник зможе призначати йому завдання.
    httpx.post(f"{base_url}/device/telemetry", headers={"X-Device-Key": robot["device_key"]},
               json={"state": "idle"}, timeout=10).raise_for_status()

    soon = (datetime.now(timezone.utc) + timedelta(minutes=20)).isoformat()
    for ref, priority, deadline, items in ORDERS:
        deadline = soon if deadline == "soon" else deadline
        client.post("/orders", json={
            "warehouse_id": warehouse["id"], "external_ref": ref, "priority": priority, "deadline_at": deadline,
            "items": [{"product_id": product_ids[i], "quantity": q} for i, q in items]}).raise_for_status()

    queue = client.get(f"/warehouses/{warehouse['id']}/queue").json()
    print(f"Склад #{warehouse['id']}: {len(cells)} комірок, товарів: {len(product_ids)}")
    print(f"Мітка комірки A2 для сканування: {cells[1]['label_code']}")
    print("Черга замовлень (S = w1·P + w2·U + w3·A):")
    for entry in queue:
        c = entry["components"]
        print(f"  {entry['position']}. #{entry['order_id']} {entry['external_ref']}: S={c['score']} "
              f"(P={c['priority']}, U={c['urgency']}, A={c['age']}), залишків достатньо: {entry['stock_ok']}")
    plan = client.post(f"/warehouses/{warehouse['id']}/plan-next").json()
    print(f"Сплановано замовлення #{plan['order_id']}: рейсів {plan['trips']} (нижня межа "
          f"{plan['lower_bound_trips']}), час переміщень {plan['optimized_travel_s']} с замість "
          f"{plan['baseline_travel_s']} с (−{plan['travel_saving_pct']} %), робот #{plan['robot_id']}")
    return robot


if __name__ == "__main__":
    main()
