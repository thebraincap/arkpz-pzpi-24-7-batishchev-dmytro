"""Планує наступне замовлення черги (для демонстрації роботи IoT-клієнта).

Використання:
    python scripts/plan_next.py                 # спланувати наступне замовлення з черги
    python scripts/plan_next.py --new           # спочатку створити невелике демо-замовлення
    python scripts/plan_next.py --url http://localhost:8000
"""
import argparse
import os

import httpx

ADMIN = {"email": os.getenv("ADMIN_EMAIL", "admin@example.com"), "password": os.getenv("ADMIN_PASSWORD", "Admin12345!")}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--new", action="store_true", help="створити демо-замовлення перед плануванням")
    args = parser.parse_args()
    with httpx.Client(base_url=args.url + "/api/v1", timeout=10) as client:
        tokens = client.post("/auth/login", json=ADMIN)
        tokens.raise_for_status()
        client.headers["Authorization"] = f"Bearer {tokens.json()['access_token']}"
        warehouse = client.get("/warehouses").json()["items"][0]
        if args.new:
            products = client.get("/products", params={"limit": 100}).json()["items"]
            orders = client.get("/orders", params={"limit": 1}).json()["total"]
            k = orders % len(products)
            items = [{"product_id": products[k]["id"], "quantity": 1},
                     {"product_id": products[(k + 3) % len(products)]["id"], "quantity": 2}]
            order = client.post("/orders", json={"warehouse_id": warehouse["id"], "priority": 5,
                                                 "external_ref": f"DEMO-{orders + 1}", "items": items})
            order.raise_for_status()
            print(f"Створено замовлення {order.json()['external_ref']}: "
                  + ", ".join(f"{products[i]['sku']}×{q}" for i, q in ((k, 1), ((k + 3) % len(products), 2))))
        response = client.post(f"/warehouses/{warehouse['id']}/plan-next")
        if response.status_code == 204:
            print("Немає замовлень, які можна спланувати (черга порожня або бракує залишків)")
            return
        if response.status_code >= 400:
            print("Не вдалося спланувати:", response.json())
            return
        plan = response.json()
        print(f"Сплановано замовлення #{plan['order_id']}: рейсів {plan['trips']}, "
              f"час переміщень {plan['optimized_travel_s']} с замість {plan['baseline_travel_s']} с")


if __name__ == "__main__":
    main()
