"""Керування сертифікатами X.509: розбір PEM, контроль строку дії."""
import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from app.core.errors import AppError


@dataclass
class ParsedCertificate:
    """Атрибути сертифіката, що зберігаються в БД."""

    subject: str
    issuer: str
    serial_number: str
    fingerprint_sha256: str
    key_algorithm: str
    key_size: int | None
    subject_alt_names: list[str]
    not_before: datetime
    not_after: datetime
    pem: str


def parse_pem(raw: bytes) -> ParsedCertificate:
    """Розбирає PEM-сертифікат. Файли із закритим ключем відхиляються."""
    if b"PRIVATE KEY" in raw:
        raise AppError("private_key_rejected")
    try:
        certificate = x509.load_pem_x509_certificate(raw)
    except ValueError as error:
        raise AppError("invalid_certificate") from error
    public_key = certificate.public_key()
    if isinstance(public_key, rsa.RSAPublicKey):
        algorithm, size = "RSA", public_key.key_size
    elif isinstance(public_key, ec.EllipticCurvePublicKey):
        algorithm, size = f"EC {public_key.curve.name}", public_key.curve.key_size
    else:
        algorithm, size = type(public_key).__name__.replace("PublicKey", ""), None
    try:
        names = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        alt_names = [str(v) for v in names.get_values_for_type(x509.DNSName)] + \
                    [str(v) for v in names.get_values_for_type(x509.IPAddress)]
    except x509.ExtensionNotFound:
        alt_names = []
    der = certificate.public_bytes(serialization.Encoding.DER)
    return ParsedCertificate(
        subject=certificate.subject.rfc4514_string(), issuer=certificate.issuer.rfc4514_string(),
        serial_number=format(certificate.serial_number, "x"),
        fingerprint_sha256=hashlib.sha256(der).hexdigest(), key_algorithm=algorithm, key_size=size,
        subject_alt_names=alt_names, not_before=certificate.not_valid_before_utc,
        not_after=certificate.not_valid_after_utc,
        pem=certificate.public_bytes(serialization.Encoding.PEM).decode("ascii"))


def certificate_status(not_before: datetime, not_after: datetime, warning_days: int,
                       now: datetime | None = None) -> tuple[str, int]:
    """Повертає статус (not_yet_valid / valid / expiring / expired) і кількість днів до завершення."""
    now = now or datetime.now(timezone.utc)
    days_left = (not_after - now).days
    if now < not_before:
        return "not_yet_valid", days_left
    if now >= not_after:
        return "expired", days_left
    if days_left <= warning_days:
        return "expiring", days_left
    return "valid", days_left
