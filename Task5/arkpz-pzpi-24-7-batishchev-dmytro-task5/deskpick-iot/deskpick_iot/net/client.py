"""REST-клієнт пристрою до серверної частини DeskPick.

Протокол – HTTPS (TLS 1.2+) з перевіркою сертифіката сервера (системні ЦС або власний
сертифікат ЦС з адміністративної панелі сервера). Пристрій автентифікується ключем у
заголовку X-Device-Key. Повторні спроби під час збоїв мережі виконуються з експоненційною
затримкою та випадковим розкидом (jitter), щоб пристрої не перевантажили сервер одночасно.
"""
import random
import ssl
import time
from collections.abc import Callable
from typing import Any

import httpx

from deskpick_iot import __version__

RETRYABLE_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})


class DeviceApiError(Exception):
    """Помилка взаємодії з сервером."""

    def __init__(self, message: str, status: int | None = None, code: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code

    @property
    def retryable(self) -> bool:
        """Чи має сенс повторити запит пізніше (мережа, перевантаження, збій сервера)."""
        return self.status is None or self.status in RETRYABLE_STATUS


def backoff_delay(attempt: int, base_s: float = 0.5, cap_s: float = 30.0, rng: random.Random | None = None) -> float:
    """Затримка перед спробою attempt (0, 1, 2…): min(cap, base·2^attempt) · U(0,5; 1)."""
    rng = rng or random.Random()
    return min(cap_s, base_s * 2 ** attempt) * (0.5 + rng.random() / 2)


class DeviceClient:
    """Обгортка над REST API пристрою (/api/v1/device/...)."""

    def __init__(self, base_url: str, device_key: str, *, verify: bool | ssl.SSLContext = True, timeout_s: float = 10.0,
                 retries: int = 2, sleep: Callable[[float], None] = time.sleep,
                 transport: httpx.BaseTransport | None = None) -> None:
        self.http = httpx.Client(
            base_url=base_url.rstrip("/") + "/api/v1/device", verify=verify, timeout=timeout_s,
            headers={"X-Device-Key": device_key, "User-Agent": f"deskpick-iot/{__version__}"},
            transport=transport)
        self.retries = retries
        self.sleep = sleep

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        """Виконує запит із повторами; 204 → None; помилки сервера → DeviceApiError."""
        attempt = 0
        while True:
            try:
                response = self.http.request(method, path, **kwargs)
            except httpx.TransportError as error:  # з'єднання, DNS, TLS, тайм-аут
                failure = DeviceApiError(f"{type(error).__name__}: {error}")
            else:
                if response.status_code == 204:
                    return None
                if response.is_success:
                    return response.json()
                try:
                    body = response.json().get("error", {})
                except ValueError:
                    body = {}
                failure = DeviceApiError(body.get("message", response.text[:200]), response.status_code,
                                         body.get("code"))
            if not failure.retryable or attempt >= self.retries:
                raise failure
            self.sleep(backoff_delay(attempt))
            attempt += 1

    # ---------------------------------------------------------------- кінцеві точки
    def me(self) -> dict:
        return self._request("GET", "/me")

    def cells(self) -> list[dict]:
        return self._request("GET", "/cells")

    def telemetry(self, payload: dict) -> dict:
        return self._request("POST", "/telemetry", json=payload)

    def event(self, payload: dict) -> dict:
        return self._request("POST", "/events", json=payload)

    def next_task(self) -> dict | None:
        return self._request("GET", "/tasks/next")

    def start_task(self, task_id: int) -> dict:
        return self._request("POST", f"/tasks/{task_id}/start")

    def finish_execution(self, execution_id: int, payload: dict) -> dict:
        return self._request("POST", f"/executions/{execution_id}/finish", json=payload)

    def scan(self, code: str, task_id: int | None, distance_mm: float | None, jpeg: bytes | None) -> dict:
        data = {"code": code}
        if task_id is not None:
            data["task_id"] = str(task_id)
        if distance_mm is not None:
            data["distance_mm"] = f"{distance_mm:.1f}"
        files = {"image": ("frame.jpg", jpeg, "image/jpeg")} if jpeg else None
        return self._request("POST", "/scans", data=data, files=files)

    def next_calibration(self) -> dict | None:
        return self._request("GET", "/calibrations/next")

    def report_calibration(self, run_id: int, status: str, result: dict | None = None) -> dict:
        return self._request("POST", f"/calibrations/{run_id}", json={"status": status, "result": result})

    def close(self) -> None:
        self.http.close()
