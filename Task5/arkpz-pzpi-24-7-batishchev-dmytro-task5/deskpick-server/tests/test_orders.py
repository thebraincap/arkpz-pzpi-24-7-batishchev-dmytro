"""Тести замовлень."""
from tests.conftest import API


def _order(client, headers, warehouse, product, **extra):
    payload = {"warehouse_id": warehouse["id"], "external_ref": "SHOP-1001", "priority": 4,
               "deadline_at": "2027-01-15T18:00:00+02:00",
               "items": [{"product_id": product["id"], "quantity": 2}], **extra}
    return client.post(f"{API}/orders", headers=headers, json=payload)


def test_create_order_stores_deadline_in_utc(client, operator_headers, warehouse, product):
    response = _order(client, operator_headers, warehouse, product)
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "new" and len(body["items"]) == 1
    assert body["deadline_at"].startswith("2027-01-15T16:00:00")


def test_order_requires_timezone_and_existing_products(client, admin_headers, warehouse, product):
    naive = _order(client, admin_headers, warehouse, product, deadline_at="2027-01-15T18:00:00")
    assert naive.status_code == 422
    missing = _order(client, admin_headers, warehouse, product, items=[{"product_id": 999, "quantity": 1}])
    assert missing.status_code == 404
    duplicate = _order(client, admin_headers, warehouse, product,
                       items=[{"product_id": product["id"], "quantity": 1}] * 2)
    assert duplicate.json()["error"]["code"] == "duplicate_order_item"


def test_update_and_cancel_flow(client, admin_headers, warehouse, product):
    order = _order(client, admin_headers, warehouse, product).json()
    updated = client.patch(f"{API}/orders/{order['id']}", headers=admin_headers,
                           json={"priority": 5, "items": [{"product_id": product["id"], "quantity": 3}]})
    assert updated.json()["priority"] == 5 and updated.json()["items"][0]["quantity"] == 3
    cancelled = client.post(f"{API}/orders/{order['id']}/cancel", headers=admin_headers)
    assert cancelled.json()["status"] == "cancelled"
    again = client.patch(f"{API}/orders/{order['id']}", headers=admin_headers, json={"priority": 1})
    assert again.status_code == 400 and again.json()["error"]["code"] == "order_not_editable"


def test_filter_orders_by_status(client, admin_headers, warehouse, product):
    first = _order(client, admin_headers, warehouse, product).json()
    _order(client, admin_headers, warehouse, product, external_ref="SHOP-1002")
    client.post(f"{API}/orders/{first['id']}/cancel", headers=admin_headers)
    page = client.get(f"{API}/orders?status=new", headers=admin_headers).json()
    assert page["total"] == 1 and page["items"][0]["external_ref"] == "SHOP-1002"


def test_product_used_in_order_cannot_be_deleted(client, admin_headers, warehouse, product):
    _order(client, admin_headers, warehouse, product)
    response = client.delete(f"{API}/products/{product['id']}", headers=admin_headers)
    assert response.status_code == 409
