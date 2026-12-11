"""Local-only certificate authority and device pairing."""

import hashlib
import io
import ipaddress
import secrets
import socket
import time
from datetime import datetime, timedelta, timezone

import qrcode
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from .storage import protect, unprotect


def address():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("1.1.1.1", 443))
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def qr(value):
    buf = io.BytesIO()
    qrcode.make(value).save(buf, format="PNG")
    return buf.getvalue()


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def tls_files(root, ip):
    keyfile = root / "issuer.dpapi"
    ca_file = root / "BUPT-GYM.cer"
    now = datetime.now(timezone.utc)

    def builder(name, key):
        return (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
        )

    if keyfile.exists() and ca_file.exists():
        ca = x509.load_der_x509_certificate(ca_file.read_bytes())
        issuer = ser.load_pem_private_key(
            unprotect(keyfile.read_bytes()), password=None
        )
    else:
        issuer = ec.generate_private_key(ec.SECP256R1())
        name = "BUPT GYM " + secrets.token_hex(3)
        ca = (
            builder(name, issuer)
            .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
            .not_valid_after(now + timedelta(days=1825))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(
                x509.KeyUsage(
                    False, False, False, False, False, True, True, False, False
                ),
                critical=True,
            )
            .sign(issuer, hashes.SHA256())
        )
        keyfile.write_bytes(
            protect(
                issuer.private_bytes(
                    ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()
                )
            )
        )
        ca_file.write_bytes(ca.public_bytes(ser.Encoding.DER))
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (
        builder(ip, key)
        .issuer_name(ca.subject)
        .not_valid_after(now + timedelta(days=180))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.IPAddress(ipaddress.ip_address(ip)),
                    x509.DNSName("localhost"),
                    x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                ]
            ),
            False,
        )
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
        .add_extension(
            x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), False
        )
        .sign(issuer, hashes.SHA256())
    )
    password = secrets.token_urlsafe(32)
    cert_path = root / "server.pem"
    key_path = root / "server.key"
    cert_path.write_bytes(cert.public_bytes(ser.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            ser.Encoding.PEM,
            ser.PrivateFormat.PKCS8,
            ser.BestAvailableEncryption(password.encode()),
        )
    )
    return dict(
        ssl_certfile=str(cert_path),
        ssl_keyfile=str(key_path),
        ssl_keyfile_password=password,
    )


class Pairing:
    def __init__(self, db, ip):
        self.db = db
        self.ip = ip
        self.token = ""
        self.until = 0
        self.devices = db.items("device")
        self.url = f"https://{ip}:8433"
        self.public = f"http://{ip}:8434/BUPT-GYM.cer"

    def issue(self):
        self.token = secrets.token_urlsafe(32)
        self.until = time.time() + 300
        return dict(
            url=self.url,
            cert=self.public,
            expires=self.until,
            fingerprint=hashlib.sha256((self.db.root / "BUPT-GYM.cer").read_bytes())
            .hexdigest()
            .upper(),
        )

    def redeem(self, token, name):
        if (
            not self.token
            or self.until < time.time()
            or not secrets.compare_digest(token.encode(), self.token.encode())
        ):
            return None
        self.token = ""
        raw = secrets.token_urlsafe(32)
        key = digest(raw)
        device = dict(id=key, name=name, at=time.time(), until=time.time() + 30 * 86400)
        self.db.put("device", key, device)
        self.devices[key] = device
        return raw

    def allowed(self, raw):
        return self.devices.get(digest(raw), {}).get("until", 0) > time.time()

    def revoke(self, key):
        self.db.delete("device", key)
        self.devices.pop(key, None)
