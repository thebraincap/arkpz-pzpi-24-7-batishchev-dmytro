"""Тести товарів."""
from tests.conftest import API


def test_product_crud_and_search(client, admin_headers, product):
    client.post(f"{API}/products", headers=admin_headers,
                json={"sku": "CAP-100NF", "name": "Конденсатор 100 нФ", "unit_weight_g": 2})
    found = client.get(f"{API}/products?q=led", headers=admin_headers).json()
    assert found["total"] == 1 and found["items"][0]["sku"] == "LED-5MM-RED"
    updated = client.patch(f"{API}/products/{product['id']}", headers=admin_headers, json={"unit_weight_g": 30})
    assert updated.json()["unit_weight_g"] == 30
    assert client.delete(f"{API}/products/{product['id']}", headers=admin_headers).status_code == 204
    assert client.get(f"{API}/products/{product['id']}", headers=admin_headers).status_code == 404


def test_product_validation(client, admin_headers):
    response = client.post(f"{API}/products", headers=admin_headers,
                           json={"sku": "bad sku!", "name": "", "unit_weight_g": -1})
    assert response.status_code == 422
    fields = {detail["field"] for detail in response.json()["error"]["details"]}
    assert {"sku", "name", "unit_weight_g"} <= fields


def test_pagination(client, admin_headers):
    for index in range(5):
        client.post(f"{API}/products", headers=admin_headers,
                    json={"sku": f"P-{index}", "name": f"Product {index}", "unit_weight_g": 1})
    page = client.get(f"{API}/products?limit=2&offset=2&sort=-sku", headers=admin_headers).json()
    assert page["total"] == 5
    assert [item["sku"] for item in page["items"]] == ["P-2", "P-1"]


def test_not_found_is_localized(client, admin_headers):
    response = client.get(f"{API}/products/999", headers={**admin_headers, "Accept-Language": "en"})
    assert response.status_code == 404
    assert response.json()["error"]["message"] == "Product with id 999 was not found"
