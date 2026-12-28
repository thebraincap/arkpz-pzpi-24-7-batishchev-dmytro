"""Тести локального API налаштування (реальний HTTP-сервер на випадковому порту)."""
import httpx
import pytest

from deskpick_iot.config import ConfigStore
from deskpick_iot.local_api import LocalApiServer

TOKEN = "test-token-0123456789"


@pytest.fixture
def api(build, tmp_path):
    controller = build()
    controller.store = ConfigStore(tmp_path / "home")
    server = LocalApiServer(controller, TOKEN, "127.0.0.1", 0).start()
    with httpx.Client(base_url=server.url, headers={"X-Local-Token": TOKEN}, timeout=5) as client:
        yield client, controller
    server.stop()


def test_health_without_token(api):
    client, _ = api
    assert httpx.get(f"{client.base_url}/health").json() == {"status": "ok"}


def test_token_is_required(api):
    client, _ = api
    response = httpx.get(f"{client.base_url}/status", headers={"Accept-Language": "en"})
    assert response.status_code == 401
    assert response.json()["error"]["message"] == "The X-Local-Token header is required"


def test_status_and_config(api):
    client, _ = api
    status = client.get("/status").json()
    assert status["safety"] == "normal" and status["robot"]["name"] == "Picker-1"
    assert client.get("/config").json()["hardware"]["backend"] == "sim"
    assert "device_key" not in client.get("/config").text


def test_patch_config_applies_and_persists(api):
    client, controller = api
    response = client.patch("/config", json={"hardware.max_speed_mm_s": 60, "ui.language": "en"})
    assert response.status_code == 200 and response.json()["message"] == "Settings saved"
    assert controller.config.hardware.max_speed_mm_s == 60
    assert controller.store.load().ui.language == "en"


def test_patch_config_rejects_invalid(api):
    client, controller = api
    response = client.patch("/config", json={"sensor.median_window": 4})
    assert response.status_code == 422
    assert controller.config.sensor.median_window == 5


def test_estop_and_resume(api):
    client, controller = api
    assert client.post("/estop").json()["safety"] == "emergency_stop"
    assert client.post("/move", json={"x": 100, "y": 100}).status_code == 409
    assert client.post("/resume").json()["safety"] == "normal"


def test_jog_move_is_validated(api):
    client, controller = api
    assert client.post("/move", json={"x": 100, "y": 120}).json()["position_mm"][:2] == [100, 120]
    rejected = client.post("/move", json={"x": 900, "y": 120}, headers={"Accept-Language": "uk"})
    assert rejected.status_code == 409 and "Рух відхилено" in rejected.json()["error"]["message"]
    assert client.post("/move", json={"y": 1}).status_code == 400


def test_local_calibration(api):
    client, _ = api
    result = client.post("/calibrate").json()
    assert result["accepted"] and result["x"]["samples"] == 4


def test_local_api_over_tls(build, tmp_path):
    """HTTPS: самопідписаний сертифікат (у робочому режимі – виданий через адмін-панель сервера)."""
    x509 = pytest.importorskip("cryptography.x509")
    import datetime
    import ipaddress
    import ssl

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "deskpick-local")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now)
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                           critical=False)
            .sign(key, hashes.SHA256()))
    cert_path, key_path = tmp_path / "local.crt", tmp_path / "local.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    server = LocalApiServer(build(), TOKEN, "127.0.0.1", 0, str(cert_path), str(key_path)).start()
    try:
        assert server.url.startswith("https://")
        response = httpx.get(f"{server.url}/status", headers={"X-Local-Token": TOKEN}, verify=ssl.create_default_context(cafile=str(cert_path)))
        assert response.status_code == 200
        with pytest.raises(httpx.ConnectError):   # невідомий сертифікат відхиляється клієнтом
            httpx.get(f"{server.url}/health")
    finally:
        server.stop()


def test_cli_api_command_uses_saved_token(build, tmp_path, capsys):
    """Команда «api» звертається до локального API з токеном і параметрами ключ=значення."""
    from deskpick_iot.cli import main
    from deskpick_iot.config import Config, Secrets, set_value

    controller = build()
    server = LocalApiServer(controller, TOKEN, "127.0.0.1", 0).start()
    try:
        store = ConfigStore(tmp_path / "cli")
        store.save(set_value(Config(), "local_api.port", server.httpd.server_address[1]))
        store.save_secrets(Secrets(device_key="dk", local_api_token=TOKEN))
        assert main(["--home", str(store.directory), "api", "patch", "/config",
                     "hardware.max_speed_mm_s=60"]) == 0
        assert controller.config.hardware.max_speed_mm_s == 60
        assert main(["--home", str(store.directory), "api", "post", "/move", "x=900", "y=100"]) == 1
        assert "HTTP 409" in capsys.readouterr().out
    finally:
        server.stop()
