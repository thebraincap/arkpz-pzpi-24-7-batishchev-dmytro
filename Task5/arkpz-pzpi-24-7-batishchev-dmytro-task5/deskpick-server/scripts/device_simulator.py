"""Імітатор IoT-клієнта (Raspberry Pi маніпулятора) для перевірки взаємодії з сервером.

Виконує один цикл: телеметрія → наступне завдання → сканування комірок → виконання
з записом траєкторії → звіт. Використання:
    python scripts/device_simulator.py <device_key> [http://localhost:8000] [--fail grip_failed]
Параметр --fail імітує невдале комплектування із зазначеним кодом помилки.
"""
import argparse

import httpx

PNG_STUB = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64  # умовний кадр камери


def build_trajectory(cells: list[dict], speed_mm_s: float, z_mm: float) -> list[dict]:
    """Будує спрощену траєкторію: для кожної комірки – підйом, переміщення, опускання."""
    points, t, x, y = [{"t": 0.0, "x": 0.0, "y": 0.0, "z": z_mm}], 0.0, 0.0, 0.0
    for cell in cells:
        distance = ((cell["x_mm"] - x) ** 2 + (cell["y_mm"] - y) ** 2) ** 0.5
        t += distance / speed_mm_s
        x, y = cell["x_mm"], cell["y_mm"]
        points.append({"t": round(t, 3), "x": x, "y": y, "z": z_mm})
        t += z_mm / speed_mm_s
        points.append({"t": round(t, 3), "x": x, "y": y, "z": 0.0})
        t += z_mm / speed_mm_s
        points.append({"t": round(t, 3), "x": x, "y": y, "z": z_mm})
    return points


def main(device_key: str, base_url: str, fail_code: str | None = None) -> None:
    """Виконує один робочий цикл імітатора."""
    with httpx.Client(base_url=f"{base_url}/api/v1", headers={"X-Device-Key": device_key}, timeout=10) as api:
        config = api.get("/device/me").raise_for_status().json()
        print(f"Робот {config['name']}: зона {config['workspace_x_mm']}×{config['workspace_y_mm']}×"
              f"{config['workspace_z_mm']} мм")
        api.post("/device/telemetry", json={"state": "idle", "x_mm": 0, "y_mm": 0, "z_mm": 100,
                                            "distance_mm": 400, "cpu_temperature_c": 47.5,
                                            "software_version": "0.3.0-sim"}).raise_for_status()
        response = api.get("/device/tasks/next")
        if response.status_code == 204:
            print("Черга порожня")
            return
        task = response.json()
        execution = api.post(f"/device/tasks/{task['id']}/start").raise_for_status().json()
        print(f"Виконання #{execution['id']} завдання #{task['id']} розпочато")

        warehouse_cells = {c["id"]: c for c in api.get("/device/cells").raise_for_status().json()}
        visited = [warehouse_cells[step["cell_id"]] for step in task["steps"]]
        for cell in visited:
            scan = api.post("/device/scans", data={"code": cell["label_code"], "task_id": str(task["id"]),
                                                   "distance_mm": "85"},
                            files={"image": ("frame.png", PNG_STUB, "image/png")}).raise_for_status().json()
            print(f"  Сканування {cell['label_code']}: збіг={scan['matched']}")
        points = build_trajectory(visited, config["max_speed_mm_s"], min(100.0, config["workspace_z_mm"]))
        units = sum(step["quantity"] for step in task["steps"])
        body = {"result": "success", "picked_units": units, "trajectory": {"points": points}}
        if fail_code:
            body.update(result="failed", picked_units=units // 2, error_code=fail_code,
                        details={"step": 1, "attempts": 3})
        result = api.post(f"/device/executions/{execution['id']}/finish", json=body).raise_for_status().json()
        trajectory = result["trajectory"]
        print(f"Завершено: {result['result']}, шлях {trajectory['length_mm']} мм, "
              f"{trajectory['duration_s']} с, точок {trajectory['point_count']}")
        if result.get("explanation"):
            print(f"Пояснення: {result['explanation']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Імітатор IoT-клієнта DeskPick")
    parser.add_argument("device_key")
    parser.add_argument("base_url", nargs="?", default="http://localhost:8000")
    parser.add_argument("--fail", metavar="ERROR_CODE", help="імітувати невдале виконання")
    args = parser.parse_args()
    main(args.device_key, args.base_url, args.fail)
