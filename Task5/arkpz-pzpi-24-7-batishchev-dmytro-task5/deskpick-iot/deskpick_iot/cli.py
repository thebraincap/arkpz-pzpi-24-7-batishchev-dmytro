"""Командний рядок IoT-клієнта: ініціалізація, налаштування, самоперевірка, калібрування, робота.

Приклади:
    python -m deskpick_iot init --server http://localhost:8000 --device-key <X-Device-Key>
    python -m deskpick_iot config show
    python -m deskpick_iot config set hardware.max_speed_mm_s 80
    python -m deskpick_iot selftest
    python -m deskpick_iot calibrate
    python -m deskpick_iot resume                     # зняти аварійну зупинку (кнопку відпущено)
    python -m deskpick_iot run --once                 # одне завдання й вихід
    python -m deskpick_iot run --once --fault grip    # імітація несправності (лише симулятор)
    python -m deskpick_iot run                        # постійна робота + локальний API
    python -m deskpick_iot api get /status            # запит до локального API (в іншому терміналі)
    python -m deskpick_iot api patch /config hardware.max_speed_mm_s=60
"""
import argparse
import json
import os
import signal
import ssl
import sys
import threading
from dataclasses import asdict
from pathlib import Path

import httpx

from deskpick_iot import __version__
from deskpick_iot.config import ConfigError, ConfigStore, set_value
from deskpick_iot.controller import Controller
from deskpick_iot.hal import create_hardware
from deskpick_iot.hal.sim import Faults
from deskpick_iot.i18n import t
from deskpick_iot.local_api import LocalApiServer
from deskpick_iot.net.client import DeviceApiError, DeviceClient
from deskpick_iot.net.outbox import Outbox

FAULTS = ("grip", "intrusion", "estop", "missing")


def home_dir(value: str | None) -> Path:
    """Каталог даних пристрою: --home, DESKPICK_HOME або ~/.deskpick-iot."""
    return Path(value or os.getenv("DESKPICK_HOME") or Path.home() / ".deskpick-iot")


def build(home: Path, faults: list[str] | None = None) -> tuple[Controller, ConfigStore]:
    """Створює контролер з усіма залежностями згідно з конфігурацією."""
    store = ConfigStore(home)
    config = store.load()
    secrets = store.load_secrets()
    if not secrets.device_key:
        raise SystemExit("device key is not set: run 'init --device-key ...' first")
    hw = config.hardware
    options = {"steps_per_mm": {"x": hw.steps_per_mm_x, "y": hw.steps_per_mm_y, "z": hw.steps_per_mm_z}}
    if hw.backend == "sim":
        selected = set(faults or [])
        options.update(z_safe_mm=hw.z_safe_mm, sensor_floor_distance_mm=hw.sensor_floor_distance_mm,
                       faults=Faults(grip_fail="grip" in selected,
                                     intrusion_at_s=4.0 if "intrusion" in selected else None,
                                     estop_at_s=3.0 if "estop" in selected else None,
                                     missing_units=99 if "missing" in selected else 0))
        # Похибку масштабу «справжньої» механіки симулятора можна змінити у файлі sim.json.
        sim_file = home / "sim.json"
        options["scale_error"] = float(json.loads(sim_file.read_text())["scale_error"]) if sim_file.exists() else 0.015
    elif faults:
        raise SystemExit("--fault is available only with hardware.backend = sim")
    # Власний центр сертифікації (наприклад, для сервера в локальній мережі) або системні сертифікати.
    verify: bool | ssl.SSLContext = (ssl.create_default_context(cafile=config.server.ca_cert)
                                     if config.server.ca_cert else config.server.verify_tls)
    client = DeviceClient(config.server.url, secrets.device_key, verify=verify, timeout_s=config.server.timeout_s)
    controller = Controller(config, create_hardware(hw.backend, **options), client,
                            Outbox(home / "outbox.sqlite3"), store)
    return controller, store


def cmd_init(args: argparse.Namespace) -> int:
    home = home_dir(args.home)
    store = ConfigStore(home)
    config = store.load()
    try:
        if args.server:
            config = set_value(config, "server.url", args.server)
        if args.backend:
            config = set_value(config, "hardware.backend", args.backend)
        if args.language:
            config = set_value(config, "ui.language", args.language)
    except ConfigError as error:
        print("\n".join(error.errors), file=sys.stderr)
        return 2
    store.save(config)
    secrets = store.load_secrets()
    if args.device_key:
        secrets.device_key = args.device_key
    store.save_secrets(secrets)
    print(f"config:  {store.config_path}\nsecrets: {store.secrets_path} (0600)")
    print(f"local API token: {secrets.local_api_token}")
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    store = ConfigStore(home_dir(args.home))
    try:
        config = store.load()
        if args.action == "set":
            config = set_value(config, args.key, args.value)
            store.save(config)
            print(t("config_saved", config.ui.language))
        elif args.action == "validate":
            print("OK")
        else:
            print(json.dumps(asdict(config), ensure_ascii=False, indent=2))
    except ConfigError as error:
        print("\n".join(error.errors), file=sys.stderr)
        return 2
    return 0


def cmd_selftest(args: argparse.Namespace) -> int:
    controller, _ = build(home_dir(args.home))
    ok = True
    try:
        device = controller.sync_with_server()
        print(f"[OK] server: robot #{device['id']} {device['name']}, workspace "
              f"{device['workspace_x_mm']}×{device['workspace_y_mm']}×{device['workspace_z_mm']} mm, "
              f"cells: {len(controller.cells)}")
    except DeviceApiError as error:
        print(f"[FAIL] server: {error}")
        ok = False
    distance = controller.measure_distance()
    print(f"[OK] distance sensor: {distance:.1f} mm (filtered)")
    print(f"[{'FAIL' if controller.hw.estop_pressed() else 'OK'}] emergency stop released")
    temperature = controller.hw.cpu_temperature_c()
    print(f"[OK] CPU temperature: {temperature} °C")
    print(f"[OK] outbox: {len(controller.outbox)} pending message(s)")
    return 0 if ok else 1


def cmd_calibrate(args: argparse.Namespace) -> int:
    controller, _ = build(home_dir(args.home))
    controller.sync_with_server()
    print(json.dumps(controller.calibrate(), ensure_ascii=False, indent=2))
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    controller, _ = build(home_dir(args.home))
    controller.sync_with_server()
    return 0 if controller.resume() else 1


def parse_assignments(items: list[str]) -> dict:
    """Аргументи «ключ=значення» → JSON-об'єкт (значення розбирається як JSON, інакше – рядок)."""
    body = {}
    for item in items:
        key, sep, raw = item.partition("=")
        if not sep or not key:
            raise SystemExit(f"expected key=value, got '{item}'")
        try:
            body[key] = json.loads(raw)
        except json.JSONDecodeError:
            body[key] = raw
    return body


def cmd_api(args: argparse.Namespace) -> int:
    """Звернення до локального API цього пристрою з токеном із secrets.json."""
    store = ConfigStore(home_dir(args.home))
    config, secrets = store.load(), store.load_secrets()
    api = config.local_api
    scheme = "https" if api.tls_cert else "http"
    # Сертифікат локального API перевіряється CA сервера (якщо задано) або ним самим (самопідписаний).
    cafile = config.server.ca_cert or api.tls_cert
    verify: bool | ssl.SSLContext = ssl.create_default_context(cafile=cafile) if api.tls_cert else True
    host = "127.0.0.1" if api.host in ("0.0.0.0", "::", "") else api.host  # адреса «усі інтерфейси»
    path = args.path if args.path.startswith("/") else "/" + args.path
    body = parse_assignments(args.params)
    response = httpx.request(args.method.upper(), f"{scheme}://{host}:{api.port}{path}",
                             json=body if args.method != "get" else None, verify=verify, timeout=60,
                             headers={"X-Local-Token": secrets.local_api_token, "Accept-Language": config.ui.language})
    print(f"HTTP {response.status_code}")
    try:
        print(json.dumps(response.json(), ensure_ascii=False, indent=2))
    except ValueError:
        print(response.text)
    return 0 if response.is_success else 1


def cmd_run(args: argparse.Namespace) -> int:
    home = home_dir(args.home)
    controller, store = build(home, args.fault)
    config = controller.config
    controller.sync_with_server()
    if config.hardware.backend == "rpi" and controller.safety.can_move:
        controller.home()   # на реальному обладнанні положення після ввімкнення невідоме
    controller.log(t("started", config.ui.language, name=controller.device.get("name"), url=config.server.url,
                     backend=config.hardware.backend))
    api = None
    if config.local_api.enabled and not args.once:
        secrets = store.load_secrets()
        api = LocalApiServer(controller, secrets.local_api_token, config.local_api.host, config.local_api.port,
                             config.local_api.tls_cert, config.local_api.tls_key).start()
        controller.log(f"local API: {api.url}")
    try:
        if args.once:
            controller.send_telemetry(force=True)
            outcome = controller.cycle()
            if outcome == "idle":
                controller.log(t("queue_empty", config.ui.language))
            elif outcome == "stopped":
                controller.log(t("stopped_hint", config.ui.language, reason=controller.safety.reason))
                return 4
            return 0 if controller.last_report is None or controller.last_report.result == "success" else 3
        stop = threading.Event()
        signal.signal(signal.SIGINT, lambda *_: stop.set())
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        controller.run_forever(stop)
        return 0
    finally:
        if api:
            api.stop()
        controller.hw.close()
        controller.client.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="deskpick_iot", description="DeskPick IoT client " + __version__)
    parser.add_argument("--home", help="каталог конфігурації (за замовчуванням ~/.deskpick-iot)")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="створити конфігурацію і зберегти ключ пристрою")
    init.add_argument("--server")
    init.add_argument("--device-key")
    init.add_argument("--backend", choices=("sim", "rpi"))
    init.add_argument("--language", choices=("uk", "en"))
    config = sub.add_parser("config", help="перегляд і зміна налаштувань")
    config.add_argument("action", choices=("show", "set", "validate"))
    config.add_argument("key", nargs="?")
    config.add_argument("value", nargs="?")
    sub.add_parser("selftest", help="перевірка зв'язку, датчиків і кнопки зупинки")
    sub.add_parser("calibrate", help="локальне калібрування осей")
    sub.add_parser("resume", help="відновити роботу після аварійної зупинки")
    api = sub.add_parser("api", help="запит до локального API (робочий цикл має бути запущено)")
    api.add_argument("method", choices=("get", "post", "patch"))
    api.add_argument("path", help="/status, /config, /estop, /resume, /move, /calibrate")
    api.add_argument("params", nargs="*", help="параметри ключ=значення, напр. x=100 y=120")
    run = sub.add_parser("run", help="робочий цикл")
    run.add_argument("--once", action="store_true", help="виконати один цикл і завершитися")
    run.add_argument("--fault", action="append", choices=FAULTS, help="імітувати несправність (симулятор)")
    args = parser.parse_args(argv)
    if args.command == "config" and args.action == "set" and (args.key is None or args.value is None):
        parser.error("config set requires KEY and VALUE")
    handlers = {"init": cmd_init, "config": cmd_config, "selftest": cmd_selftest,
                "calibrate": cmd_calibrate, "resume": cmd_resume, "api": cmd_api, "run": cmd_run}
    return handlers[args.command](args)


def main_entry() -> None:
    """Точка входу команди deskpick-iot (після pip install)."""
    sys.exit(main())
