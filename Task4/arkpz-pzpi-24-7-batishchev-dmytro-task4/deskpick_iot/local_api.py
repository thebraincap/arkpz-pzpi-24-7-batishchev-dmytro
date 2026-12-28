"""Локальний API налаштування IoT-клієнта (HTTPS у локальній мережі).

Використовується сервісним інженером і мобільним застосунком, коли телефон підключено до тієї
самої мережі, що й Raspberry Pi: перегляд стану, зміна налаштувань, програмна аварійна
зупинка та відновлення, локальний запуск калібрування, ручне переміщення (jog). Доступ
захищено токеном із secrets.json (заголовок X-Local-Token, порівняння зі сталою тривалістю),
шифрування – TLS із сертифікатом, виданим через адміністративну панель сервера.
"""
import hmac
import json
import ssl
import threading
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from deskpick_iot import __version__
from deskpick_iot.config import ConfigError, set_value
from deskpick_iot.controller import Controller, SafetyStop
from deskpick_iot.i18n import pick_language, t
from deskpick_iot.logic.safety import MotionRejected

MAX_BODY_BYTES = 16 * 1024


def make_handler(controller: Controller, token: str) -> type[BaseHTTPRequestHandler]:
    """Створює клас обробника запитів, пов'язаний із контролером."""

    class Handler(BaseHTTPRequestHandler):
        server_version = f"DeskPickIoT/{__version__}"

        # ------------------------------------------------------------ допоміжні
        def log_message(self, fmt: str, *args: Any) -> None:  # без засмічення консолі
            return

        @property
        def language(self) -> str:
            return pick_language(self.headers.get("Accept-Language"), controller.language)

        def reply(self, status: HTTPStatus, body: Any) -> None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def error(self, status: HTTPStatus, key: str, **params: Any) -> None:
            self.reply(status, {"error": {"code": key, "message": t(key, self.language, **params)}})

        def authorized(self) -> bool:
            supplied = self.headers.get("X-Local-Token", "")
            if hmac.compare_digest(supplied.encode(), token.encode()):
                return True
            self.error(HTTPStatus.UNAUTHORIZED, "unauthorized")
            return False

        def body(self) -> dict:
            size = int(self.headers.get("Content-Length") or 0)
            if size > MAX_BODY_BYTES:
                raise ValueError("body is too large")
            raw = self.rfile.read(size) if size else b"{}"
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON object expected")
            return data

        def status_body(self) -> dict:
            c = controller
            return {"version": __version__, "status": c.status, "safety": c.safety.state.value,
                    "safety_reason": c.safety.reason, "position_mm": [round(v, 2) for v in c.position],
                    "distance_mm": c.last_distance, "outbox": len(c.outbox),
                    "robot": {k: c.device.get(k) for k in ("id", "name", "serial_number")},
                    "last_task": asdict(c.last_report) | {"trajectory": len(c.last_report.trajectory)}
                    if c.last_report else None}

        # ------------------------------------------------------------ маршрути
        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/health":
                return self.reply(HTTPStatus.OK, {"status": "ok"})
            if not self.authorized():
                return None
            if self.path == "/status":
                return self.reply(HTTPStatus.OK, self.status_body())
            if self.path == "/config":
                return self.reply(HTTPStatus.OK, asdict(controller.config))
            return self.error(HTTPStatus.NOT_FOUND, "not_found")

        def do_PATCH(self) -> None:  # noqa: N802
            if not self.authorized():
                return None
            if self.path != "/config":
                return self.error(HTTPStatus.NOT_FOUND, "not_found")
            try:
                changes = self.body()
                config = controller.config
                for dotted, value in changes.items():
                    config = set_value(config, dotted, value)
            except ConfigError as error:
                return self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "invalid_request", details=error)
            except (ValueError, json.JSONDecodeError) as error:
                return self.error(HTTPStatus.BAD_REQUEST, "invalid_request", details=error)
            controller.apply_config(config)
            return self.reply(HTTPStatus.OK, {"message": t("config_saved", self.language), "config": asdict(config)})

        def do_POST(self) -> None:  # noqa: N802
            if not self.authorized():
                return None
            try:
                if self.path == "/estop":
                    controller.emergency_stop("local_api")
                    return self.reply(HTTPStatus.OK, self.status_body())
                if self.path == "/resume":
                    if not controller.resume():
                        return self.error(HTTPStatus.CONFLICT, "resume_refused")
                    return self.reply(HTTPStatus.OK, self.status_body())
                if self.path == "/calibrate":
                    return self.reply(HTTPStatus.OK, controller.calibrate())
                if self.path == "/move":
                    data = self.body()
                    target = (float(data["x"]), float(data["y"]), float(data.get("z", controller.position[2])))
                    controller.move(target)
                    return self.reply(HTTPStatus.OK, self.status_body())
            except MotionRejected as rejected:
                return self.error(HTTPStatus.CONFLICT, "motion_rejected", reason=rejected.reason)
            except SafetyStop as stop:
                return self.error(HTTPStatus.CONFLICT, "safety_stop", reason=stop.code)
            except (KeyError, ValueError, json.JSONDecodeError) as error:
                return self.error(HTTPStatus.BAD_REQUEST, "invalid_request", details=error)
            return self.error(HTTPStatus.NOT_FOUND, "not_found")

    return Handler


class LocalApiServer:
    """HTTP(S)-сервер локального API у фоновому потоці."""

    def __init__(self, controller: Controller, token: str, host: str, port: int,
                 tls_cert: str | None = None, tls_key: str | None = None) -> None:
        self.httpd = ThreadingHTTPServer((host, port), make_handler(controller, token))
        self.tls = bool(tls_cert)
        if tls_cert:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(tls_cert, tls_key)
            self.httpd.socket = context.wrap_socket(self.httpd.socket, server_side=True)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"{'https' if self.tls else 'http'}://{host}:{port}"

    def start(self) -> "LocalApiServer":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
