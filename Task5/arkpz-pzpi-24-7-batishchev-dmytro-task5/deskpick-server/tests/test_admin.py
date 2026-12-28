"""Тести функцій адміністрування: налаштування, резервні копії, експорт/імпорт, сертифікати, аудит, GDPR."""
import gzip
import json
from datetime import datetime, timedelta, timezone

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from tests.conftest import API


def _self_signed_pem(days: int = 365, common_name: str = "deskpick.local") -> tuple[bytes, bytes]:
    """Генерує самопідписаний сертифікат і закритий ключ (PEM)."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = datetime.now(timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                   .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
                   .not_valid_after(now + timedelta(days=days))
                   .add_extension(x509.SubjectAlternativeName([x509.DNSName(common_name)]), critical=False)
                   .sign(key, hashes.SHA256()))
    key_pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
    return certificate.public_bytes(serialization.Encoding.PEM), key_pem


def test_settings_roundtrip_and_validation(client, admin_headers):
    settings = client.get(f"{API}/admin/settings", headers=admin_headers).json()
    assert settings["queue_weight_priority"] == 0.5
    settings.update(queue_weight_priority=0.6, queue_weight_urgency=0.3, queue_weight_age=0.1)
    assert client.put(f"{API}/admin/settings", headers=admin_headers, json=settings).status_code == 200
    settings["queue_weight_age"] = 0.5
    bad = client.put(f"{API}/admin/settings", headers=admin_headers, json=settings)
    assert bad.status_code == 422
    exported = client.get(f"{API}/admin/settings/export", headers=admin_headers)
    assert json.loads(exported.content)["settings"]["queue_weight_priority"] == 0.6
    imported = client.post(f"{API}/admin/settings/import", headers=admin_headers,
                           files={"file": ("s.json", exported.content, "application/json")})
    assert imported.status_code == 200
    audit = client.get(f"{API}/admin/audit-log?entity=settings", headers=admin_headers).json()
    assert audit["total"] == 2 and audit["items"][1]["details"]["queue_weight_priority"] == [0.5, 0.6]


def test_admin_endpoints_forbidden_for_operator(client, operator_headers):
    for path in ("/admin/settings", "/admin/backups", "/admin/audit-log", "/admin/system/status"):
        assert client.get(f"{API}{path}", headers=operator_headers).status_code == 403


def test_backup_and_restore(client, admin_headers, product):
    backup = client.post(f"{API}/admin/backups", headers=admin_headers, json={"label": "test"})
    assert backup.status_code == 201
    name = backup.json()["name"]
    client.delete(f"{API}/products/{product['id']}", headers=admin_headers)
    assert client.get(f"{API}/products", headers=admin_headers).json()["total"] == 0
    refused = client.post(f"{API}/admin/backups/{name}/restore", headers=admin_headers)
    assert refused.status_code == 400 and refused.json()["error"]["code"] == "restore_not_confirmed"
    restored = client.post(f"{API}/admin/backups/{name}/restore?confirm=true", headers=admin_headers)
    assert restored.status_code == 200, restored.text
    assert restored.json()["rows"]["products"] == 1
    products = client.get(f"{API}/products", headers=admin_headers).json()["items"]
    assert products[0]["sku"] == product["sku"]
    # Послідовність id відновлено: новий товар отримує наступний ідентифікатор.
    new = client.post(f"{API}/products", headers=admin_headers,
                      json={"sku": "NEW-1", "name": "New", "unit_weight_g": 1}).json()
    assert new["id"] == product["id"] + 1
    names = [b["name"] for b in client.get(f"{API}/admin/backups", headers=admin_headers).json()]
    assert name in names and any("pre-restore" in n for n in names)
    download = client.get(f"{API}/admin/backups/{name}", headers=admin_headers)
    assert json.loads(gzip.decompress(download.content))["format"] == "deskpick-backup"


def test_backup_name_traversal_and_invalid_upload(client, admin_headers):
    response = client.get(f"{API}/admin/backups/..%2F..%2Fetc%2Fpasswd", headers=admin_headers)
    assert response.status_code in (400, 404)
    bad = client.post(f"{API}/admin/backups/upload-restore", headers=admin_headers,
                      files={"file": ("x.json", b'{"format": "other"}', "application/json")},
                      data={"confirm": "true"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_backup"


def test_export_csv_utf8_and_json(client, admin_headers, product):
    csv_response = client.get(f"{API}/admin/export/products?format=csv&delimiter=;", headers=admin_headers)
    assert csv_response.content.startswith(b"\xef\xbb\xbf")  # BOM UTF-8
    text = csv_response.content.decode("utf-8-sig")
    assert text.splitlines()[0].startswith("id;sku;name") and "Світлодіод" in text
    data = client.get(f"{API}/admin/export/orders", headers=admin_headers).json()
    assert data["entity"] == "orders" and data["count"] == 0
    assert client.get(f"{API}/admin/export/secrets", headers=admin_headers).status_code == 400


def test_import_products_with_errors_and_dry_run(client, admin_headers, product):
    csv_text = ("sku;name;unit_weight_g\n"
                f"{product['sku']};Світлодіод оновлений;24,5\n"
                "RES-10K;Резистор 10 кОм;0,3\n"
                "BAD;Без маси;\n").encode("utf-8")
    dry = client.post(f"{API}/admin/import/products", headers=admin_headers,
                      files={"file": ("p.csv", csv_text, "text/csv")}, data={"dry_run": "true"}).json()
    assert dry == {"created": 1, "updated": 1, "skipped": 1, "dry_run": True,
                   "errors": [{"row": 4, "sku": "BAD", "message": "value is required"}]}
    assert client.get(f"{API}/products", headers=admin_headers).json()["total"] == 1
    real = client.post(f"{API}/admin/import/products", headers=admin_headers,
                       files={"file": ("p.csv", csv_text, "text/csv")}).json()
    assert real["created"] == 1
    items = client.get(f"{API}/products?sort=sku", headers=admin_headers).json()["items"]
    assert [p["sku"] for p in items] == ["LED-5MM-RED", "RES-10K"] and float(items[0]["unit_weight_g"]) == 24.5


def test_certificates(client, admin_headers):
    cert_pem, key_pem = _self_signed_pem(days=10)
    uploaded = client.post(f"{API}/admin/certificates", headers=admin_headers,
                           files={"file": ("server.pem", cert_pem)}, data={"name": "api-tls", "purpose": "server"})
    assert uploaded.status_code == 201, uploaded.text
    body = uploaded.json()
    assert body["status"] == "expiring" and body["key_algorithm"] == "EC secp256r1"
    assert body["subject_alt_names"] == ["deskpick.local"] and "pem" not in body
    duplicate = client.post(f"{API}/admin/certificates", headers=admin_headers,
                            files={"file": ("server.pem", cert_pem)}, data={"name": "copy"})
    assert duplicate.status_code == 409
    rejected = client.post(f"{API}/admin/certificates", headers=admin_headers,
                           files={"file": ("bundle.pem", cert_pem + key_pem)}, data={"name": "bundle"})
    assert rejected.json()["error"]["code"] == "private_key_rejected"
    garbage = client.post(f"{API}/admin/certificates", headers=admin_headers,
                          files={"file": ("x.pem", b"not a cert")}, data={"name": "garbage"})
    assert garbage.json()["error"]["code"] == "invalid_certificate"
    pem = client.get(f"{API}/admin/certificates/{body['id']}/pem", headers=admin_headers)
    assert pem.text.startswith("-----BEGIN CERTIFICATE-----")
    status = client.get(f"{API}/admin/system/status", headers=admin_headers).json()
    assert status["certificates_expiring"] == 1 and status["tables"]["certificates"] == 1
    assert client.delete(f"{API}/admin/certificates/{body['id']}", headers=admin_headers).status_code == 204


def test_personal_data_export_and_anonymize(client, admin_headers, operator_headers):
    data = client.get(f"{API}/users/me/personal-data", headers=operator_headers).json()
    assert data["profile"]["email"] == "operator@example.com"
    users = client.get(f"{API}/users", headers=admin_headers).json()["items"]
    operator = next(u for u in users if u["email"] == "operator@example.com")
    anonymized = client.post(f"{API}/admin/users/{operator['id']}/anonymize", headers=admin_headers).json()
    assert anonymized["is_active"] is False and "operator" not in anonymized["email"]
    login = client.post(f"{API}/auth/login", json={"email": "operator@example.com", "password": "Secret123!"})
    assert login.status_code == 401
    me = client.get(f"{API}/users", headers=admin_headers).json()["items"][0]
    assert client.post(f"{API}/admin/users/{me['id']}/anonymize", headers=admin_headers).status_code == 400


def test_purge_telemetry(client, admin_headers, robot):
    client.post(f"{API}/device/telemetry", headers={"X-Device-Key": robot["device_key"]}, json={"state": "idle"})
    result = client.post(f"{API}/admin/maintenance/purge-telemetry", headers=admin_headers).json()
    assert result == {"deleted_telemetry": 0, "retention_days": 30}
