"""Тести роботів, подій безпеки, калібрування та взаємодії з IoT-клієнтом."""
from tests.conftest import API


def test_register_robot_returns_device_key_once(client, admin_headers, warehouse, robot):
    assert len(robot["device_key"]) > 30 and robot["status"] == "offline"
    assert robot["workspace_x_mm"] == 450 and robot["emergency_stopped"] is False
    details = client.get(f"{API}/robots/{robot['id']}", headers=admin_headers).json()
    assert "device_key" not in details
    duplicate = client.post(f"{API}/robots", headers=admin_headers,
                            json={"warehouse_id": warehouse["id"], "serial_number": "DP-0001", "name": "X"})
    assert duplicate.status_code == 409


def test_device_sends_telemetry(client, admin_headers, robot):
    device = {"X-Device-Key": robot["device_key"]}
    sent = client.post(f"{API}/device/telemetry", headers=device,
                       json={"state": "idle", "x_mm": 0, "y_mm": 0, "z_mm": 80, "distance_mm": 412.5,
                             "cpu_temperature_c": 48.2, "software_version": "0.1.0"})
    assert sent.status_code == 201
    info = client.get(f"{API}/device/me", headers=device).json()
    assert info["packing_x_mm"] == 0 and info["cell_pitch_mm"] == 70
    assert info["status"] == "idle" and info["software_version"] == "0.1.0" and info["last_seen_at"]
    history = client.get(f"{API}/robots/{robot['id']}/telemetry", headers=admin_headers).json()
    assert len(history) == 1 and history[0]["distance_mm"] == 412.5


def test_device_key_is_checked_and_can_be_rotated(client, admin_headers, robot):
    assert client.get(f"{API}/device/me", headers={"X-Device-Key": "wrong"}).status_code == 401
    rotated = client.post(f"{API}/robots/{robot['id']}/rotate-key", headers=admin_headers).json()
    assert client.get(f"{API}/device/me", headers={"X-Device-Key": robot["device_key"]}).status_code == 401
    assert client.get(f"{API}/device/me", headers={"X-Device-Key": rotated["device_key"]}).status_code == 200


def test_emergency_stop_blocks_robot_until_resumed(client, admin_headers, robot):
    device = {"X-Device-Key": robot["device_key"]}
    client.post(f"{API}/device/events", headers=device, json={"event_type": "emergency_stop", "z_mm": 40})
    stopped = client.get(f"{API}/device/me", headers=device).json()
    assert stopped["emergency_stopped"] is True and stopped["status"] == "error"
    # Телеметрія не знімає апаратну зупинку.
    client.post(f"{API}/device/telemetry", headers=device, json={"state": "idle"})
    assert client.get(f"{API}/device/me", headers=device).json()["emergency_stopped"] is True
    client.post(f"{API}/device/events", headers=device, json={"event_type": "resumed"})
    assert client.get(f"{API}/device/me", headers=device).json()["status"] == "idle"
    events = client.get(f"{API}/robots/{robot['id']}/events", headers=admin_headers).json()
    assert [e["event_type"] for e in events] == ["resumed", "emergency_stop"]


def test_calibration_requested_from_mobile_and_reported_by_device(client, operator_headers, robot):
    device = {"X-Device-Key": robot["device_key"]}
    requested = client.post(f"{API}/robots/{robot['id']}/calibrations", headers=operator_headers)
    assert requested.status_code == 201 and requested.json()["status"] == "requested"
    assert client.post(f"{API}/robots/{robot['id']}/calibrations", headers=operator_headers).status_code == 409
    run = client.get(f"{API}/device/calibrations/next", headers=device).json()
    client.post(f"{API}/device/calibrations/{run['id']}", headers=device, json={"status": "running"})
    done = client.post(f"{API}/device/calibrations/{run['id']}", headers=device,
                       json={"status": "completed", "result": {"x_offset_mm": 0.4, "y_offset_mm": -0.2}})
    assert done.json()["status"] == "completed" and done.json()["finished_at"]
    assert client.get(f"{API}/device/calibrations/next", headers=device).status_code == 204


def test_robot_for_missing_warehouse(client, admin_headers):
    response = client.post(f"{API}/robots", headers=admin_headers,
                           json={"warehouse_id": 42, "serial_number": "DP-9", "name": "Ghost"})
    assert response.status_code == 404


def test_device_cells_include_product_data(client, admin_headers, robot, stocked_order, product):
    client.patch(f"{API}/products/{product['id']}", headers=admin_headers, json={"height_mm": 9})
    cells = client.get(f"{API}/device/cells", headers={"X-Device-Key": robot["device_key"]}).json()
    stocked = [c for c in cells if c["product_id"] is not None]
    assert [c["quantity"] for c in stocked] == [4, 3]
    assert stocked[0]["product_sku"] == product["sku"] and stocked[0]["unit_height_mm"] == 9
    assert cells[-1]["product_id"] is None and cells[-1]["quantity"] == 0
