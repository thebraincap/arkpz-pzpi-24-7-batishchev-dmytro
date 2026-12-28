"""Тести контролера на симуляторі: виконання завдань, безпека, калібрування, офлайн-режим."""
import pytest

from deskpick_iot.config import Config, set_value
from deskpick_iot.controller import SafetyStop
from deskpick_iot.hal.sim import Faults
from deskpick_iot.logic.safety import MotionRejected, SafetyState
from tests.conftest import make_task


def test_successful_task_reports_trajectory_and_counts(build, server):
    controller = build()
    report = controller.execute_task(make_task(1, [(2, 2), (6, 1)]))
    assert report.result == "success" and report.picked_units == 3 and report.error_code is None
    finished = server.finished[-1]
    points = finished["trajectory"]["points"]
    assert 2 <= len(points) <= controller.config.hardware.max_trajectory_points
    assert all(a["t"] <= b["t"] for a, b in zip(points, points[1:]))
    steps = finished["details"]["steps"]
    assert [s["before"] - s["after"] for s in steps] == [2, 1] and all(s["verified"] for s in steps)
    assert [s["code"] for s in server.scans] == ["DP1-A2", "DP1-A6"]
    assert controller.hw.unloaded_units == 3


def test_motion_stays_within_speed_limit(build):
    controller = build()
    controller.recording, controller.trajectory_t0 = True, controller.hw.now()
    controller.trajectory = [(0.0, controller.position)]
    controller.move((385.0, 245.0, 115.0))
    limit = controller.speed
    for (t1, a), (t2, b) in zip(controller.trajectory, controller.trajectory[1:]):
        if t2 > t1:
            assert max(abs(b[i] - a[i]) for i in range(3)) / (t2 - t1) <= limit * 1.001


def test_shortage_detected_by_distance_sensor(build, server):
    controller = build(Faults(missing_units=99))
    report = controller.execute_task(make_task(2, [(6, 2)]))
    assert report.result == "failed" and report.error_code == "item_not_found"
    assert server.finished[-1]["details"]["steps"][-1]["detected"] == 0


def test_empty_cell_from_server_data(build):
    controller = build()
    assert controller.execute_task(make_task(3, [(14, 1)])).error_code in ("item_not_found", "grip_failed")


def test_grip_failure_after_partial_pick(build):
    controller = build(Faults(grip_fail=True))
    report = controller.execute_task(make_task(4, [(2, 1)]))
    assert report.result == "failed" and report.error_code == "grip_failed"
    assert controller.config.picking.max_grip_attempts == 3


def test_emergency_stop_aborts_and_blocks_until_release(build, server):
    controller = build(Faults(estop_at_s=2.0))
    report = controller.execute_task(make_task(5, [(6, 1), (10, 1)]))
    assert report.result == "aborted" and report.error_code == "emergency_stop"
    assert server.events[-1]["event_type"] == "emergency_stop"
    assert controller.cycle() == "stopped"
    assert not controller.resume()          # кнопку ще не відпущено
    controller.hw.release_estop()
    assert controller.resume() and server.events[-1]["event_type"] == "resumed"


def test_intrusion_during_transit_stops_robot(build, server):
    controller = build(Faults(intrusion_at_s=0.5))
    report = controller.execute_task(make_task(6, [(10, 1)]))
    assert report.result == "aborted" and report.error_code == "zone_intrusion"
    assert controller.safety.state == SafetyState.INTRUSION
    assert controller.resume()              # аварійна кнопка не натиснута – відновлення дозволено


def test_keep_out_zone_rejects_motion(build):
    config = set_value(Config(), "safety.keep_out_zones", "[[[150,0,0],[300,350,120]]]")
    controller = build(config=config)
    with pytest.raises(MotionRejected):
        controller.move((385.0, 35.0, 115.0))
    report = controller.execute_task(make_task(7, [(6, 1)]))
    assert report.result == "failed" and report.error_code == "motion_rejected"


def test_move_outside_workspace_rejected(build):
    controller = build()
    with pytest.raises(MotionRejected):
        controller.move((500.0, 10.0, 100.0))


def test_server_latched_stop_blocks_work(build, server):
    server.device["emergency_stopped"] = True
    controller = build()
    assert not controller.safety.can_move
    with pytest.raises(SafetyStop):
        controller.move((100.0, 100.0, 115.0))


def test_calibration_recovers_true_steps(build, server):
    controller = build(scale_error=0.02)
    server.calibrations.append({"id": 9})
    assert controller.cycle() == "calibrated"
    assert controller.config.hardware.steps_per_mm_x == pytest.approx(80 * 1.02, rel=1e-3)
    assert controller.hw.steps_per_mm["y"] == pytest.approx(80 * 1.02, rel=1e-3)
    statuses = [status for _, status, _ in server.calibration_reports]
    assert statuses == ["running", "completed"]
    # Після калібрування позиціонування точне: камера бачить мітку без зміщення.
    controller.move((385.0, 245.0, 115.0))
    frame = controller.hw.capture()
    assert abs(frame.offset_x_mm) < 0.5 and abs(frame.offset_y_mm) < 0.5


def test_offline_telemetry_is_buffered_and_flushed(build, server):
    controller = build()
    server.offline = True
    controller.send_telemetry(force=True)
    controller.report_event("emergency_stop", {"source": "test"})
    assert len(controller.outbox) == 2 and server.telemetry_log == []
    server.offline = False
    controller.send_telemetry(force=True)
    assert len(controller.outbox) == 0
    assert len(server.telemetry_log) == 2 and server.events[0]["event_type"] == "emergency_stop"


def test_cycle_executes_queued_task(build, server):
    controller = build()
    server.tasks.append(make_task(8, [(2, 1)]))
    assert controller.cycle() == "task"
    assert controller.cycle() == "idle"
    assert server.finished[-1]["result"] == "success"


def test_home_lifts_head_to_safe_height(build, monkeypatch):
    controller = build()
    monkeypatch.setattr(controller.hw, "home", lambda: (0.0, 0.0, 0.0))   # як на Raspberry Pi: Z у нулі
    controller.home()
    margin = controller.config.safety.zone_margin_mm
    assert controller.position == (margin, margin, controller.config.hardware.z_safe_mm)
    controller.move((100.0, 100.0, 115.0))     # далі – звичайні перевірені рухи


def test_periodic_telemetry_uses_wall_clock(build, server, monkeypatch):
    """Телеметрія надсилається з періодом telemetry_interval_s навіть тоді, коли робот стоїть."""
    controller = build()
    clock = [1000.0]
    monkeypatch.setattr("deskpick_iot.controller.time.monotonic", lambda: clock[0])
    controller.send_telemetry()
    controller.send_telemetry()                      # інтервал ще не минув
    clock[0] += controller.config.server.telemetry_interval_s
    controller.send_telemetry()
    assert len(server.telemetry_log) == 2


def test_run_loop_survives_outage_and_logs_state_changes(build, server):
    """Цикл роботи не завершується без зв'язку і повідомляє лише про зміну стану."""
    import threading

    controller = build()
    messages = []
    controller.log = messages.append
    controller.config = set_value(controller.config, "server.poll_interval_s", "0.2")
    server.offline = True
    stop = threading.Event()
    worker = threading.Thread(target=controller.run_forever, args=(stop,))
    worker.start()
    threading.Event().wait(0.7)
    server.offline = False
    threading.Event().wait(0.5)
    stop.set()
    worker.join(2)
    unreachable = [m for m in messages if m.startswith("Сервер недоступний: ") and "буфері" not in m]
    assert len(unreachable) == 1 and "Зв'язок із сервером відновлено" in messages
