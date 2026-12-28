"""Тести сканувань місць зберігання, підтвердження комплектації та розбіжностей із фото."""
from tests.conftest import API

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def test_mobile_scan_returns_cell_and_stock(client, operator_headers, admin_headers, warehouse, stocked_order):
    label = f"DP{warehouse['id']}-A1"
    response = client.post(f"{API}/scans/location?code={label.lower()}", headers=operator_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["cell"]["code"] == "A1" and body["stock"]["quantity"] == 4
    unknown = client.post(f"{API}/scans/location?code=DP9-Z9", headers=operator_headers)
    assert unknown.status_code == 404
    scans = client.get(f"{API}/scans", headers=admin_headers).json()
    assert scans["total"] == 2 and [s["matched"] for s in scans["items"]] == [False, True]


def test_robot_camera_scan_with_image(client, admin_headers, warehouse, robot):
    device = {"X-Device-Key": robot["device_key"]}
    response = client.post(f"{API}/device/scans", headers=device,
                           data={"code": f"DP{warehouse['id']}-B2", "distance_mm": "85.5"},
                           files={"image": ("frame.png", PNG, "image/png")})
    assert response.status_code == 201
    scan = response.json()
    assert scan["matched"] is True and scan["has_image"] is True and scan["source"] == "robot_camera"
    image = client.get(f"{API}/scans/{scan['id']}/image", headers=admin_headers)
    assert image.status_code == 200 and image.content == PNG


def test_confirm_physical_picking(client, operator_headers, stocked_order):
    item_id = stocked_order["items"][0]["id"]
    response = client.post(f"{API}/order-items/{item_id}/confirm", headers=operator_headers, json={"quantity": 6})
    body = response.json()
    assert body["confirmed_quantity"] == 6 and body["confirmed_by_id"] and body["confirmed_at"]


def test_discrepancy_with_photo_and_resolution(client, operator_headers, admin_headers, stocked_order):
    item_id = stocked_order["items"][0]["id"]
    created = client.post(f"{API}/order-items/{item_id}/discrepancies", headers=operator_headers,
                          data={"kind": "quantity_mismatch", "actual_quantity": "5", "comment": "Не вистачає 1 шт."},
                          files={"photo": ("photo.png", PNG, "image/png")})
    assert created.status_code == 201
    discrepancy = created.json()
    assert discrepancy["expected_quantity"] == 6 and discrepancy["has_photo"] is True
    photo = client.get(f"{API}/discrepancies/{discrepancy['id']}/photo", headers=admin_headers)
    assert photo.content == PNG
    assert client.post(f"{API}/discrepancies/{discrepancy['id']}/resolve", headers=operator_headers,
                       json={"resolution": "ok"}).status_code == 403
    resolved = client.post(f"{API}/discrepancies/{discrepancy['id']}/resolve", headers=admin_headers,
                           json={"resolution": "Поповнено з резерву"}).json()
    assert resolved["status"] == "resolved"
    open_list = client.get(f"{API}/discrepancies?status=open", headers=admin_headers).json()
    assert open_list["total"] == 0


def test_upload_rejects_non_image(client, operator_headers, stocked_order):
    item_id = stocked_order["items"][0]["id"]
    response = client.post(f"{API}/order-items/{item_id}/discrepancies", headers=operator_headers,
                           data={"kind": "damaged"}, files={"photo": ("x.png", b"not an image", "image/png")})
    assert response.status_code == 400 and response.json()["error"]["code"] == "invalid_image"
