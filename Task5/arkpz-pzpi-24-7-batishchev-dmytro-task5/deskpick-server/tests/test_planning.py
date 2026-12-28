"""Тести планувальника: черга, рейси FFD, маршрут, вибір робота, аналітика, пояснення."""
from types import SimpleNamespace

from tests.conftest import API


def _stock(client, headers, cell_id, product_id, quantity):
    client.put(f"{API}/cells/{cell_id}/stock", headers=headers,
               json={"product_id": product_id, "quantity": quantity})


def _robot_online(client, robot):
    """Робот надсилає телеметрію «idle», щоб стати доступним для планувальника."""
    client.post(f"{API}/device/telemetry", headers={"X-Device-Key": robot["device_key"]},
                json={"state": "idle"})


def test_queue_orders_by_score(client, admin_headers, warehouse, product, stocked_order):
    low = client.post(f"{API}/orders", headers=admin_headers, json={
        "warehouse_id": warehouse["id"], "priority": 1,
        "items": [{"product_id": product["id"], "quantity": 1}]}).json()
    urgent = client.post(f"{API}/orders", headers=admin_headers, json={
        "warehouse_id": warehouse["id"], "priority": 3, "deadline_at": "2020-01-01T00:00:00Z",
        "items": [{"product_id": product["id"], "quantity": 1}]}).json()
    queue = client.get(f"{API}/warehouses/{warehouse['id']}/queue", headers=admin_headers).json()
    order_ids = [entry["order_id"] for entry in queue]
    assert order_ids.index(urgent["id"]) < order_ids.index(low["id"])
    assert queue[0]["components"]["urgency"] == 1.0
    assert queue[0]["deadline_local"] is not None


def test_queue_marks_shortage(client, admin_headers, warehouse, product, stocked_order):
    big = client.post(f"{API}/orders", headers=admin_headers, json={
        "warehouse_id": warehouse["id"], "priority": 5,
        "items": [{"product_id": product["id"], "quantity": 50}]}).json()
    queue = client.get(f"{API}/warehouses/{warehouse['id']}/queue", headers=admin_headers).json()
    entry = next(e for e in queue if e["order_id"] == big["id"])
    assert entry["stock_ok"] is False and entry["missing"] == {str(product["id"]): 43}
    assert queue[-1]["order_id"] == big["id"]  # замовлення з нестачею – у кінці черги


def test_plan_order_auto_assigns_and_optimizes(client, admin_headers, warehouse, stocked_order, robot):
    _robot_online(client, robot)
    response = client.post(f"{API}/orders/{stocked_order['id']}/plan", headers=admin_headers, json={})
    assert response.status_code == 201, response.text
    plan = response.json()
    assert plan["robot_id"] == robot["id"] and plan["trips"] == 1
    task = plan["tasks"][0]
    assert task["status"] == "assigned" and task["payload_g"] == 150
    assert sum(step["quantity"] for step in task["steps"]) == 6
    assert plan["optimized_travel_s"] <= plan["baseline_travel_s"]
    assert plan["display"]["total_distance"]
    order = client.get(f"{API}/orders/{stocked_order['id']}", headers=admin_headers).json()
    assert order["status"] == "queued"


def test_plan_splits_into_trips_by_payload(client, admin_headers, warehouse, robot):
    heavy = client.post(f"{API}/products", headers=admin_headers,
                        json={"sku": "MOTOR-N20", "name": "Мотор N20", "unit_weight_g": 80}).json()
    cells = client.get(f"{API}/warehouses/{warehouse['id']}/cells", headers=admin_headers).json()
    _stock(client, admin_headers, cells[5]["id"], heavy["id"], 5)
    order = client.post(f"{API}/orders", headers=admin_headers, json={
        "warehouse_id": warehouse["id"], "items": [{"product_id": heavy["id"], "quantity": 5}]}).json()
    plan = client.post(f"{API}/orders/{order['id']}/plan", headers=admin_headers,
                       json={"robot_id": robot["id"]}).json()
    assert plan["trips"] == 3 and plan["lower_bound_trips"] == 2
    assert [t["trip_no"] for t in plan["tasks"]] == [1, 2, 3]
    assert all(t["payload_g"] <= 200 for t in plan["tasks"])


def test_plan_rejects_item_heavier_than_payload(client, admin_headers, warehouse, robot):
    brick = client.post(f"{API}/products", headers=admin_headers,
                        json={"sku": "BRICK", "name": "Brick", "unit_weight_g": 500}).json()
    cells = client.get(f"{API}/warehouses/{warehouse['id']}/cells", headers=admin_headers).json()
    client.patch(f"{API}/cells/{cells[0]['id']}", headers=admin_headers, json={"max_weight_g": 2000})
    _stock(client, admin_headers, cells[0]["id"], brick["id"], 1)
    order = client.post(f"{API}/orders", headers=admin_headers, json={
        "warehouse_id": warehouse["id"], "items": [{"product_id": brick["id"], "quantity": 1}]}).json()
    response = client.post(f"{API}/orders/{order['id']}/plan", headers={**admin_headers, "Accept-Language": "en"},
                           json={"robot_id": robot["id"]})
    assert response.status_code == 400 and response.json()["error"]["code"] == "item_too_heavy"


def test_plan_with_shortage_sets_awaiting_stock(client, admin_headers, warehouse, product, stocked_order):
    order = client.post(f"{API}/orders", headers=admin_headers, json={
        "warehouse_id": warehouse["id"], "items": [{"product_id": product["id"], "quantity": 99}]}).json()
    response = client.post(f"{API}/orders/{order['id']}/plan", headers=admin_headers, json={})
    assert response.json()["error"]["code"] == "insufficient_stock"
    assert client.get(f"{API}/orders/{order['id']}", headers=admin_headers).json()["status"] == "awaiting_stock"


def test_plan_next_and_empty_queue(client, admin_headers, warehouse, stocked_order):
    first = client.post(f"{API}/warehouses/{warehouse['id']}/plan-next", headers=admin_headers)
    assert first.status_code == 200 and first.json()["order_id"] == stocked_order["id"]
    assert first.json()["robot_id"] is None  # роботів немає – завдання очікує призначення
    second = client.post(f"{API}/warehouses/{warehouse['id']}/plan-next", headers=admin_headers)
    assert second.status_code == 204


def test_operator_cannot_plan(client, operator_headers, stocked_order):
    response = client.post(f"{API}/orders/{stocked_order['id']}/plan", headers=operator_headers, json={})
    assert response.status_code == 403


def _execute(client, admin_headers, robot, stocked_order, result="success", error_code=None):
    _robot_online(client, robot)
    client.post(f"{API}/orders/{stocked_order['id']}/plan", headers=admin_headers, json={})
    device = {"X-Device-Key": robot["device_key"]}
    task = client.get(f"{API}/device/tasks/next", headers=device).json()
    execution = client.post(f"{API}/device/tasks/{task['id']}/start", headers=device).json()
    body = {"result": result, "picked_units": 6 if result == "success" else 2, "error_code": error_code,
            "trajectory": {"points": [{"t": 0, "x": 0, "y": 0, "z": 0}, {"t": 2, "x": 35, "y": 35, "z": 0},
                                      {"t": 4, "x": 105, "y": 35, "z": 0}, {"t": 6, "x": 0, "y": 0, "z": 0}]}}
    return client.post(f"{API}/device/executions/{execution['id']}/finish", headers=device, json=body).json()


def test_kpi_and_abc_after_execution(client, admin_headers, warehouse, robot, stocked_order, product):
    _execute(client, admin_headers, robot, stocked_order)
    kpi = client.get(f"{API}/warehouses/{warehouse['id']}/kpi?units=imperial&tz=America/New_York",
                     headers={**admin_headers, "Accept-Language": "en"}).json()
    assert kpi["orders_completed"] == 1 and kpi["executions_total"] == 1 and kpi["error_rate"] == 0
    assert kpi["picked_units"] == 6 and kpi["picked_mass_g"] == 150
    assert kpi["display"]["picked_mass"].endswith("oz") and kpi["unit_system"] == "imperial"
    assert kpi["robots"][0]["executions"] == 1
    abc = client.get(f"{API}/warehouses/{warehouse['id']}/abc-analysis", headers=admin_headers).json()
    assert abc["items"][0]["sku"] == product["sku"] and abc["items"][0]["abc_class"] == "A"


def test_failed_execution_gets_rule_based_explanation(client, admin_headers, robot, stocked_order):
    finished = _execute(client, admin_headers, robot, stocked_order, "failed", "grip_failed")
    assert "захоплювач" in finished["explanation"]
    explained = client.post(f"{API}/executions/{finished['id']}/explain",
                            headers={**admin_headers, "Accept-Language": "en"}).json()
    assert explained["source"] == "rules" and "gripper" in explained["text"]
    assert explained["facts"]["error_code"] == "grip_failed"


def test_shortage_explanation(client, admin_headers, warehouse, product, stocked_order):
    order = client.post(f"{API}/orders", headers=admin_headers, json={
        "warehouse_id": warehouse["id"], "items": [{"product_id": product["id"], "quantity": 10}]}).json()
    data = client.post(f"{API}/orders/{order['id']}/explain-shortage", headers=admin_headers).json()
    assert data["facts"]["items"][0]["missing"] == 3
    assert "бракує 3" in data["text"]


def test_llm_explainer_uses_claude_response_and_falls_back():
    from app.services.explanations import Explainer
    from app.services.settings import SystemSettings

    calls = []

    class FakeMessages:
        def create(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(stop_reason="end_turn",
                                   content=[SimpleNamespace(type="text", text="Причина: нестача в комірці A1.")])

    fake = SimpleNamespace(beta=SimpleNamespace(messages=FakeMessages()))
    facts = {"kind": "shortage", "order_id": 1, "order_status": "new", "priority": 3,
             "items": [{"sku": "X", "name": "X", "required": 5, "on_hand": 2, "reserved_by_other_orders": 0,
                        "available": 2, "missing": 3, "stock_in_inactive_cells": 0, "open_discrepancies": 0}]}
    result = Explainer(SystemSettings(), client_factory=lambda: fake, force_llm=True).explain(facts, "uk")
    assert result.source == "llm" and "A1" in result.text
    assert calls[0]["model"] == "claude-opus-5-6" and calls[0]["thinking"] == {"type": "adaptive"}

    class RefusingMessages:
        def create(self, **kwargs):
            return SimpleNamespace(stop_reason="refusal", content=[])

    refusing = SimpleNamespace(beta=SimpleNamespace(messages=RefusingMessages()))
    fallback = Explainer(SystemSettings(), client_factory=lambda: refusing, force_llm=True).explain(facts, "en")
    assert fallback.source == "rules" and "missing 3" in fallback.text


def test_meta_locales():
    from fastapi.testclient import TestClient
    from app.main import app
    data = TestClient(app).get(f"{API}/meta/locales").json()
    assert {d["code"] for d in data} == {"uk", "en"} and all(d["direction"] == "ltr" for d in data)


def test_order_picked_only_after_last_trip(client, admin_headers, warehouse, robot):
    heavy = client.post(f"{API}/products", headers=admin_headers,
                        json={"sku": "MOTOR-N20", "name": "Мотор N20", "unit_weight_g": 80}).json()
    cells = client.get(f"{API}/warehouses/{warehouse['id']}/cells", headers=admin_headers).json()
    _stock(client, admin_headers, cells[5]["id"], heavy["id"], 3)
    order = client.post(f"{API}/orders", headers=admin_headers, json={
        "warehouse_id": warehouse["id"], "items": [{"product_id": heavy["id"], "quantity": 3}]}).json()
    _robot_online(client, robot)
    assert client.post(f"{API}/orders/{order['id']}/plan", headers=admin_headers, json={}).json()["trips"] == 2
    device = {"X-Device-Key": robot["device_key"]}
    statuses = []
    for _ in range(2):
        task = client.get(f"{API}/device/tasks/next", headers=device).json()
        execution = client.post(f"{API}/device/tasks/{task['id']}/start", headers=device).json()
        client.post(f"{API}/device/executions/{execution['id']}/finish", headers=device,
                    json={"result": "success", "picked_units": sum(s["quantity"] for s in task["steps"])})
        statuses.append(client.get(f"{API}/orders/{order['id']}", headers=admin_headers).json()["status"])
    assert statuses == ["in_progress", "picked"]


def test_robot_claims_task_planned_while_it_was_unavailable(client, admin_headers, stocked_order, robot):
    """Після аварійної зупинки завдання лишається непризначеним; відновлений робот забирає його сам."""
    device = {"X-Device-Key": robot["device_key"]}
    client.post(f"{API}/device/events", headers=device, json={"event_type": "emergency_stop"})
    plan = client.post(f"{API}/orders/{stocked_order['id']}/plan", headers=admin_headers, json={}).json()
    assert plan["robot_id"] is None and plan["tasks"][0]["status"] == "pending"
    assert client.get(f"{API}/device/tasks/next", headers=device).status_code == 204   # ще зупинений
    client.post(f"{API}/device/events", headers=device, json={"event_type": "resumed"})
    claimed = client.get(f"{API}/device/tasks/next", headers=device)
    assert claimed.status_code == 200 and claimed.json()["id"] == plan["tasks"][0]["id"]
    assert claimed.json()["status"] == "assigned"
