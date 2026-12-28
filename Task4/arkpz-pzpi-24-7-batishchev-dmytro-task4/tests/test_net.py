"""Тести мережевої взаємодії: REST-клієнт пристрою (повтори, помилки) і локальний буфер."""
import json

import httpx
import pytest

from deskpick_iot.net.client import DeviceApiError, DeviceClient, backoff_delay
from deskpick_iot.net.outbox import Outbox


def client_with(handler, retries=2):
    sleeps = []
    client = DeviceClient("http://server", "KEY", retries=retries, sleep=sleeps.append,
                          transport=httpx.MockTransport(handler))
    return client, sleeps


def test_device_key_header_and_204():
    seen = {}

    def handler(request):
        seen["key"], seen["path"] = request.headers["X-Device-Key"], request.url.path
        return httpx.Response(204)

    client, _ = client_with(handler)
    assert client.next_task() is None
    assert seen == {"key": "KEY", "path": "/api/v1/device/tasks/next"}


def test_retries_on_503_then_succeeds():
    calls = iter([httpx.Response(503), httpx.Response(503), httpx.Response(200, json={"id": 1})])
    client, sleeps = client_with(lambda request: next(calls))
    assert client.me() == {"id": 1}
    assert len(sleeps) == 2


def test_client_error_is_not_retried():
    client, sleeps = client_with(lambda request: httpx.Response(
        401, json={"error": {"code": "invalid_device_key", "message": "bad key"}}))
    with pytest.raises(DeviceApiError) as error:
        client.me()
    assert error.value.status == 401 and error.value.code == "invalid_device_key"
    assert not error.value.retryable and sleeps == []


def test_connection_error_is_retryable():
    def handler(request):
        raise httpx.ConnectError("refused")

    client, sleeps = client_with(handler, retries=1)
    with pytest.raises(DeviceApiError) as error:
        client.telemetry({"state": "idle"})
    assert error.value.retryable and len(sleeps) == 1


def test_scan_sends_multipart_with_photo():
    captured = {}

    def handler(request):
        captured["type"] = request.headers["content-type"]
        captured["body"] = request.content
        return httpx.Response(200, json={"matched": True})

    client, _ = client_with(handler)
    client.scan("DP1-A2", 5, 101.5, b"\xff\xd8jpeg")
    assert captured["type"].startswith("multipart/form-data")
    assert b"DP1-A2" in captured["body"] and b"\xff\xd8jpeg" in captured["body"]


def test_backoff_grows_and_is_capped():
    delays = [backoff_delay(n) for n in range(12)]
    assert all(0 < d <= 30 for d in delays)
    assert max(delays[:2]) < 2 < max(delays[5:])


def test_outbox_fifo_and_stop_on_error(tmp_path):
    outbox = Outbox(tmp_path / "o.db")
    for n in range(3):
        outbox.put("telemetry", {"n": n})
    sent = []

    def send(kind, payload):
        if payload["n"] == 1:
            raise DeviceApiError("offline")
        sent.append(payload["n"])

    with pytest.raises(DeviceApiError):
        outbox.flush(send)
    assert sent == [0] and len(outbox) == 2
    assert outbox.flush(lambda kind, payload: sent.append(payload["n"])) == 2
    assert sent == [0, 1, 2] and len(outbox) == 0


def test_outbox_overflow_drops_telemetry_but_keeps_events(tmp_path):
    outbox = Outbox(tmp_path / "o.db", max_items=3)
    outbox.put("event", {"event_type": "emergency_stop"})
    for n in range(5):
        outbox.put("telemetry", {"n": n})
    kinds = []
    outbox.flush(lambda kind, payload: kinds.append((kind, json.dumps(payload))))
    assert kinds[0][0] == "event" and len(kinds) == 3
    assert '"n": 4' in kinds[-1][1]
