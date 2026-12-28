"""Тести роботозавдань, архіву виконань, траєкторій і звіту виконання."""
from tests.conftest import API

TRAJECTORY = {"points": [{"t": 0, "x": 0, "y": 0, "z": 0}, {"t": 1.5, "x": 30, "y": 40, "z": 0},
                         {"t": 3.0, "x": 30, "y": 40, "z": 120}]}


def _create_task(client, headers, order, robot=None):
    payload = {"order_id": order["id"], "robot_id": robot["id"] if robot else None}
    return client.post(f"{API}/robot-tasks", headers=headers, json=payload)


def test_task_reserves_stock_and_builds_steps(client, admin_headers, warehouse, stocked_order):
    response = _create_task(client, admin_headers, stocked_order)
    assert response.status_code == 201
    task = response.json()
    assert task["status"] == "pending"
    assert [(s["sequence_no"], s["quantity"]) for s in task["steps"]] == [(1, 4), (2, 2)]
    summary = client.get(f"{API}/warehouses/{warehouse['id']}/stock", headers=admin_headers).json()[0]
    assert summary["reserved_quantity"] == 6 and summary["available_quantity"] == 1
    order = client.get(f"{API}/orders/{stocked_order['id']}", headers=admin_headers).json()
    assert order["status"] == "queued"
    assert _create_task(client, admin_headers, stocked_order).status_code in (400, 409)


def test_insufficient_stock_is_rejected(client, admin_headers, warehouse, product):
    order = client.post(f"{API}/orders", headers=admin_headers, json={
        "warehouse_id": warehouse["id"], "items": [{"product_id": product["id"], "quantity": 5}]}).json()
    response = _create_task(client, admin_headers, order)
    assert response.status_code == 400 and response.json()["error"]["code"] == "insufficient_stock"


def test_manual_reassignment(client, admin_headers, warehouse, stocked_order, robot):
    second = client.post(f"{API}/robots", headers=admin_headers,
                         json={"warehouse_id": warehouse["id"], "serial_number": "DP-0002", "name": "Picker-2"}).json()
    task = _create_task(client, admin_headers, stocked_order, robot).json()
    assert task["status"] == "assigned" and task["assigned_manually"] is False
    moved = client.post(f"{API}/robot-tasks/{task['id']}/assign", headers=admin_headers,
                        json={"robot_id": second["id"]}).json()
    assert moved["robot_id"] == second["id"] and moved["assigned_manually"] is True
    other = client.post(f"{API}/warehouses", headers=admin_headers,
                        json={"name": "Other", "grid_rows": 1, "grid_columns": 1}).json()
    foreign = client.post(f"{API}/robots", headers=admin_headers,
                          json={"warehouse_id": other["id"], "serial_number": "DP-0003", "name": "X"}).json()
    rejected = client.post(f"{API}/robot-tasks/{task['id']}/assign", headers=admin_headers,
                           json={"robot_id": foreign["id"]})
    assert rejected.json()["error"]["code"] == "warehouse_mismatch"


def test_operator_cannot_reassign(client, admin_headers, operator_headers, stocked_order, robot):
    task = _create_task(client, admin_headers, stocked_order).json()
    response = client.post(f"{API}/robot-tasks/{task['id']}/assign", headers=operator_headers,
                           json={"robot_id": robot["id"]})
    assert response.status_code == 403


def test_device_executes_task_and_archive_is_saved(client, admin_headers, warehouse, stocked_order, robot):
    device = {"X-Device-Key": robot["device_key"]}
    task = _create_task(client, admin_headers, stocked_order, robot).json()
    assert client.get(f"{API}/device/tasks/next", headers=device).json()["id"] == task["id"]
    execution = client.post(f"{API}/device/tasks/{task['id']}/start", headers=device).json()
    finished = client.post(f"{API}/device/executions/{execution['id']}/finish", headers=device,
                           json={"result": "success", "picked_units": 6, "trajectory": TRAJECTORY}).json()
    assert finished["result"] == "success"
    assert finished["trajectory"]["length_mm"] == 170.0 and finished["trajectory"]["duration_s"] == 3.0
    order = client.get(f"{API}/orders/{stocked_order['id']}", headers=admin_headers).json()
    assert order["status"] == "picked" and order["items"][0]["picked_quantity"] == 6
    summary = client.get(f"{API}/warehouses/{warehouse['id']}/stock", headers=admin_headers).json()[0]
    assert summary["quantity"] == 1 and summary["reserved_quantity"] == 0
    archive = client.get(f"{API}/executions?robot_id={robot['id']}", headers=admin_headers).json()
    assert archive["total"] == 1
    report = client.get(f"{API}/warehouses/{warehouse['id']}/execution-report", headers=admin_headers).json()
    assert report["executions_total"] == 1 and report["success_rate"] == 1.0 and report["total_path_mm"] == 170.0
    assert client.get(f"{API}/device/tasks/next", headers=device).status_code == 204


def test_failed_execution_releases_reservations(client, admin_headers, warehouse, stocked_order, robot):
    device = {"X-Device-Key": robot["device_key"]}
    task = _create_task(client, admin_headers, stocked_order, robot).json()
    execution = client.post(f"{API}/device/tasks/{task['id']}/start", headers=device).json()
    client.post(f"{API}/device/executions/{execution['id']}/finish", headers=device,
                json={"result": "failed", "picked_units": 0, "error_code": "GRIP_EMPTY"})
    summary = client.get(f"{API}/warehouses/{warehouse['id']}/stock", headers=admin_headers).json()[0]
    assert summary["quantity"] == 7 and summary["reserved_quantity"] == 0
    assert client.get(f"{API}/robot-tasks/{task['id']}", headers=admin_headers).json()["status"] == "failed"
    again = client.post(f"{API}/device/executions/{execution['id']}/finish", headers=device,
                        json={"result": "success", "picked_units": 6})
    assert again.json()["error"]["code"] == "execution_already_finished"


def test_stopped_robot_cannot_start_and_bad_trajectory_rejected(client, admin_headers, stocked_order, robot):
    device = {"X-Device-Key": robot["device_key"]}
    task = _create_task(client, admin_headers, stocked_order, robot).json()
    client.post(f"{API}/device/events", headers=device, json={"event_type": "zone_intrusion"})
    blocked = client.post(f"{API}/device/tasks/{task['id']}/start", headers=device)
    assert blocked.json()["error"]["code"] == "robot_emergency_stopped"
    client.post(f"{API}/device/events", headers=device, json={"event_type": "resumed"})
    execution = client.post(f"{API}/device/tasks/{task['id']}/start", headers=device).json()
    bad = {"points": [{"t": 2, "x": 0, "y": 0, "z": 0}, {"t": 1, "x": 1, "y": 1, "z": 1}]}
    response = client.post(f"{API}/device/executions/{execution['id']}/finish", headers=device,
                           json={"result": "success", "picked_units": 6, "trajectory": bad})
    assert response.status_code == 422


def test_cancel_task_and_order(client, admin_headers, warehouse, stocked_order):
    task = _create_task(client, admin_headers, stocked_order).json()
    client.post(f"{API}/orders/{stocked_order['id']}/cancel", headers=admin_headers)
    assert client.get(f"{API}/robot-tasks/{task['id']}", headers=admin_headers).json()["status"] == "cancelled"
    summary = client.get(f"{API}/warehouses/{warehouse['id']}/stock", headers=admin_headers).json()[0]
    assert summary["reserved_quantity"] == 0
