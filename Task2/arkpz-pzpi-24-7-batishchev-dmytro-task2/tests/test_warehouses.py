"""Тести складів, комірок і залишків."""
from tests.conftest import API


def test_warehouse_creation_generates_cell_grid(client, admin_headers, warehouse):
    cells = client.get(f"{API}/warehouses/{warehouse['id']}/cells", headers=admin_headers).json()
    assert len(cells) == 12
    first, last = cells[0], cells[-1]
    assert (first["code"], first["x_mm"], first["y_mm"]) == ("A1", 35, 35)
    assert (last["code"], last["x_mm"], last["y_mm"]) == ("C4", 245, 175)
    assert first["label_code"] == f"DP{warehouse['id']}-A1"


def test_warehouse_name_must_be_unique(client, admin_headers, warehouse):
    response = client.post(f"{API}/warehouses", headers=admin_headers,
                           json={"name": "Demo", "grid_rows": 1, "grid_columns": 1})
    assert response.status_code == 409


def test_warehouse_rejects_unknown_time_zone(client, admin_headers):
    response = client.post(f"{API}/warehouses", headers=admin_headers,
                           json={"name": "W", "grid_rows": 1, "grid_columns": 1, "time_zone": "Nowhere"})
    assert response.status_code == 422


def test_warehouses_sorted_with_ukrainian_collation(client, admin_headers):
    for name in ("Ялта", "Євпаторія", "Житомир", "Гадяч", "Ґорґани"):
        client.post(f"{API}/warehouses", headers=admin_headers, json={"name": name, "grid_rows": 1, "grid_columns": 1})
    response = client.get(f"{API}/warehouses?sort=name", headers={**admin_headers, "Accept-Language": "uk"})
    names = [w["name"] for w in response.json()["items"]]
    assert names == ["Гадяч", "Ґорґани", "Євпаторія", "Житомир", "Ялта"]


def test_put_stock_and_summary(client, admin_headers, warehouse, product):
    cells = client.get(f"{API}/warehouses/{warehouse['id']}/cells", headers=admin_headers).json()
    for cell in cells[:2]:
        response = client.put(f"{API}/cells/{cell['id']}/stock", headers=admin_headers,
                              json={"product_id": product["id"], "quantity": 4})
        assert response.status_code == 200
    summary = client.get(f"{API}/warehouses/{warehouse['id']}/stock", headers=admin_headers).json()
    assert summary == [{"product_id": product["id"], "sku": "LED-5MM-RED", "name": product["name"],
                        "quantity": 8, "reserved_quantity": 0, "available_quantity": 8, "cells": ["A1", "A2"]}]
    free = client.get(f"{API}/warehouses/{warehouse['id']}/cells?only_free=true", headers=admin_headers).json()
    assert len(free) == 10


def test_stock_respects_cell_capacity_and_weight(client, admin_headers, warehouse, product):
    cell = client.get(f"{API}/warehouses/{warehouse['id']}/cells", headers=admin_headers).json()[0]
    over_capacity = client.put(f"{API}/cells/{cell['id']}/stock", headers=admin_headers,
                               json={"product_id": product["id"], "quantity": 11})
    assert over_capacity.status_code == 400
    assert over_capacity.json()["error"]["code"] == "cell_capacity_exceeded"
    client.patch(f"{API}/cells/{cell['id']}", headers=admin_headers, json={"max_weight_g": 50})
    too_heavy = client.put(f"{API}/cells/{cell['id']}/stock", headers=admin_headers,
                           json={"product_id": product["id"], "quantity": 3})
    assert too_heavy.json()["error"]["code"] == "cell_weight_exceeded"


def test_cell_holds_single_sku(client, admin_headers, warehouse, product):
    other = client.post(f"{API}/products", headers=admin_headers,
                        json={"sku": "RES-10K", "name": "Резистор 10 кОм", "unit_weight_g": 1}).json()
    cell = client.get(f"{API}/warehouses/{warehouse['id']}/cells", headers=admin_headers).json()[0]
    client.put(f"{API}/cells/{cell['id']}/stock", headers=admin_headers,
               json={"product_id": product["id"], "quantity": 2})
    conflict = client.put(f"{API}/cells/{cell['id']}/stock", headers=admin_headers,
                          json={"product_id": other["id"], "quantity": 2})
    assert conflict.status_code == 409


def test_warehouse_with_stock_cannot_be_deleted(client, admin_headers, warehouse, product):
    cell = client.get(f"{API}/warehouses/{warehouse['id']}/cells", headers=admin_headers).json()[0]
    client.put(f"{API}/cells/{cell['id']}/stock", headers=admin_headers,
               json={"product_id": product["id"], "quantity": 1})
    assert client.delete(f"{API}/warehouses/{warehouse['id']}", headers=admin_headers).status_code == 409
    client.delete(f"{API}/cells/{cell['id']}/stock", headers=admin_headers)
    assert client.delete(f"{API}/warehouses/{warehouse['id']}", headers=admin_headers).status_code == 204
