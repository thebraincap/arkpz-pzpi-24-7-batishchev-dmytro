"""Створює власний центр сертифікації (CA) і TLS-сертифікат сервера для розгортання DeskPick.

Використання: python scripts/gen_certs.py <каталог> [ім'я або IP …]

* ca.crt / ca.key – центр сертифікації (10 років); ca.crt імпортують у довірені сертифікати
  браузера та вказують IoT-клієнту (server.ca_cert);
* server.crt / server.key – сертифікат nginx і локального API робота (397 днів – межа браузерів);
  власником server.key можна зробити користувача служби робота змінною CERT_KEY_UID.

Скрипт ідемпотентний: наявний CA зберігається, а сертифікат сервера перевипускається лише тоді,
коли він не охоплює потрібні імена або спливає менш ніж за 30 днів. Додаткові імена й IP-адреси
(наприклад, IP комп'ютера для робота в локальній мережі) задаються аргументами або змінною
DESKPICK_HOSTNAMES через кому.
"""
import ipaddress
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

DEFAULT_NAMES = ("localhost", "proxy", "robot", "deskpick.local", "127.0.0.1")
SERVER_DAYS, CA_DAYS, RENEW_BEFORE_DAYS = 397, 3650, 30


def _write_key(path: Path, key: ec.EllipticCurvePrivateKey) -> None:
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    try:
        path.chmod(0o640)
    except OSError:  # спільні каталоги Windows (Docker Desktop) не підтримують права POSIX
        pass


def _give_key_to_service(path: Path) -> None:
    """Передає ключ сервера користувачу служби (CERT_KEY_UID), щоб його читав локальний API робота."""
    uid = os.getenv("CERT_KEY_UID")
    if not uid:
        return
    try:
        os.chown(path, int(uid), -1)
    except OSError as error:  # спільні каталоги Windows не підтримують власників POSIX – це не помилка
        print(f"не вдалося змінити власника {path}: {error}")


def _san(names: list[str]) -> x509.SubjectAlternativeName:
    entries: list[x509.GeneralName] = []
    for name in names:
        try:
            entries.append(x509.IPAddress(ipaddress.ip_address(name)))
        except ValueError:
            entries.append(x509.DNSName(name))
    return x509.SubjectAlternativeName(entries)


def load_or_create_ca(directory: Path) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
    """Завантажує CA або створює новий."""
    cert_path, key_path = directory / "ca.crt", directory / "ca.key"
    if cert_path.exists() and key_path.exists():
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
        return cert, key  # type: ignore[return-value]
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "DeskPick"),
                      x509.NameAttribute(NameOID.COMMON_NAME, "DeskPick Local CA")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=CA_DAYS))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                         crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256()))
    _write_key(key_path, key)
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    print(f"створено центр сертифікації {cert_path}")
    return cert, key


def server_cert_is_valid(path: Path, names: list[str], ca: x509.Certificate) -> bool:
    """Чи підходить наявний сертифікат: виданий цим CA, охоплює всі імена і не спливає найближчим часом."""
    if not path.exists():
        return False
    cert = x509.load_pem_x509_certificate(path.read_bytes())
    if cert.issuer != ca.subject:
        return False
    if cert.not_valid_after_utc - datetime.now(timezone.utc) < timedelta(days=RENEW_BEFORE_DAYS):
        return False
    present = {str(v) for v in cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
               .get_values_for_type(x509.DNSName)}
    present |= {str(v) for v in cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
                .get_values_for_type(x509.IPAddress)}
    return set(names) <= present


def issue_server_cert(directory: Path, names: list[str]) -> bool:
    """Випускає сертифікат сервера за потреби; повертає True, якщо створено новий."""
    ca_cert, ca_key = load_or_create_ca(directory)
    cert_path = directory / "server.crt"
    if server_cert_is_valid(cert_path, names, ca_cert):
        print(f"сертифікат {cert_path} чинний, імена: {', '.join(names)}")
        return False
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "DeskPick"),
                                     x509.NameAttribute(NameOID.COMMON_NAME, names[0])]))
            .issuer_name(ca_cert.subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=SERVER_DAYS))
            .add_extension(_san(names), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    _write_key(directory / "server.key", key)
    _give_key_to_service(directory / "server.key")
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    print(f"випущено сертифікат {cert_path} до {cert.not_valid_after_utc:%Y-%m-%d}, імена: {', '.join(names)}")
    return True


def requested_names(extra: list[str]) -> list[str]:
    """Імена за замовчуванням + аргументи + DESKPICK_HOSTNAMES (без повторів, порядок збережено)."""
    from_env = [n.strip() for n in os.getenv("DESKPICK_HOSTNAMES", "").split(",") if n.strip()]
    return list(dict.fromkeys([*DEFAULT_NAMES, *extra, *from_env]))


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    directory = Path(sys.argv[1])
    directory.mkdir(parents=True, exist_ok=True)
    issue_server_cert(directory, requested_names(sys.argv[2:]))


if __name__ == "__main__":
    main()
