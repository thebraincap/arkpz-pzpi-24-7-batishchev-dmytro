"""Заповнює запущений сервер демонстраційними даними через REST API.

Використання: python scripts/seed_demo.py [http://localhost:8000]
"""
import sys

import httpx

BASE_URL = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000") + "/api/v1"
ADMIN = {"email": "admin@example.com", "password": "Admin12345!", "full_name": "Адміністратор DeskPick"}
PRODUCTS = [
    {"sku": "LED-5MM-RED", "name": "Світлодіод 5 мм червоний", "unit_weight_g": 0.4},
    {"sku": "RES-10K", "name": "Резистор 10 кОм", "unit_weight_g": 0.3},
    {"sku": "ESP32-DEVKIT", "name": "Плата ESP32 DevKit", "unit_weight_g": 9.5},
    {"sku": "SG90", "name": "Сервопривід SG90", "unit_weight_g": 9.0},
]


def main() -> None:
    """Створює адміністратора, склад, товари, залишки, робота, замовлення та роботозавдання."""
    with httpx.Client(base_url=BASE_URL, timeout=10) as client:
        client.post("/auth/register", json=ADMIN)
        tokens = client.post("/auth/login", json={"email": ADMIN["email"], "password": ADMIN["password"]})
        tokens.raise_for_status()
        client.headers["Authorization"] = f"Bearer {tokens.json()['access_token']}"

        warehouse = client.post("/warehouses", json={
            "name": "Демо-макет", "grid_rows": 4, "grid_columns": 6, "cell_pitch_mm": 70,
            "packing_x_mm": 0, "packing_y_mm": 300, "default_max_weight_g": 300}).json()
        cells = client.get(f"/warehouses/{warehouse['id']}/cells").json()

        product_ids = []
        for index, data in enumerate(PRODUCTS):
            product = client.post("/products", json=data).json()
            product_ids.append(product["id"])
            client.put(f"/cells/{cells[index * 3]['id']}/stock", json={"product_id": product["id"], "quantity": 10})

        robot = client.post("/robots", json={"warehouse_id": warehouse["id"], "serial_number": "DP-0001",
                                             "name": "Picker-1"}).json()
        order = client.post("/orders", json={
            "warehouse_id": warehouse["id"], "external_ref": "SHOP-1001", "priority": 4,
            "deadline_at": "2027-01-15T18:00:00+02:00",
            "items": [{"product_id": product_ids[0], "quantity": 3}, {"product_id": product_ids[2], "quantity": 1}]}).json()

        task = client.post("/robot-tasks", json={"order_id": order["id"], "robot_id": robot["id"]}).json()

        print(f"Склад #{warehouse['id']}: {len(cells)} комірок")
        print(f"Товарів: {len(product_ids)}, замовлення #{order['id']} у статусі {order['status']}")
        print(f"Мітка комірки A1 для сканування: {cells[0]['label_code']}")
        print(f"Роботозавдання #{task['id']}: {len(task['steps'])} кроків, статус {task['status']}")
        print(f"Робот #{robot['id']}, ключ пристрою (X-Device-Key): {robot['device_key']}")


if __name__ == "__main__":
    main()
