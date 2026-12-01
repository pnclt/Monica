"""Strict JWS envelopes using vetted RSA primitives; no legacy bearer conversion."""
from __future__ import annotations
import base64
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import time
import uuid

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from .core import canonical, exact, fail, strict_json

PROTOCOL = "monica.auth.v2"
HEX = re.compile(r"[a-f0-9]{64}")


@dataclass(frozen=True)
class TrustedCredential:
    identity_id: str


@dataclass(frozen=True)
class OwnerCredential:
    principal_id: str


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def b64(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def unb64(value, maximum=2097152):
    if not isinstance(value, str) or len(value) > maximum * 2 or not re.fullmatch(r"[A-Za-z0-9_-]*", value):
        fail(401, "invalid_signature", "Invalid signed encoding")
    try:
        raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    except Exception:
        fail(401, "invalid_signature", "Invalid signed encoding")
    if len(raw) > maximum or b64(raw) != value:
        fail(401, "invalid_signature", "Invalid signed encoding")
    return raw


def public_key(pem):
    if not isinstance(pem, str) or len(pem) > 8192 or "PRIVATE" in pem:
        fail(422, "invalid_key", "RSA public key required")
    if not re.fullmatch(r"-----BEGIN PUBLIC KEY-----\r?\n[A-Za-z0-9+/=\r\n]+-----END PUBLIC KEY-----",pem.strip()):
        fail(422,"invalid_key","SubjectPublicKeyInfo PEM required")
    try:
        key = serialization.load_pem_public_key(pem.encode("ascii"))
    except Exception:
        fail(422, "invalid_key", "Invalid RSA public key")
    if not isinstance(key, rsa.RSAPublicKey) or not 2048 <= key.key_size <= 4096 or key.public_numbers().e != 65537:
        fail(422, "invalid_key", "Unsupported RSA public key")
    return key


def fingerprint(key):
    return digest(key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo))


def pem(key):
    return key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode("ascii")


def sign(key, kind, kid, claims):
    head = b64(canonical({"alg": "RS256", "typ": kind, "kid": kid}).encode())
    payload = b64(canonical(claims).encode())
    signed = (head + "." + payload).encode("ascii")
    return head + "." + payload + "." + b64(key.sign(signed, padding.PKCS1v15(), hashes.SHA256()))


def peek(compact):
    if not isinstance(compact, str) or len(compact.encode()) > 2097152 or compact.count(".") != 2:
        fail(401, "invalid_signature", "Invalid signed envelope")
    a, b, _ = compact.split(".")
    header = strict_json(unb64(a, 4096), 4096)
    claims = strict_json(unb64(b, 1048576), 1048576)
    if not isinstance(header, dict) or not isinstance(claims, dict):
        fail(401, "invalid_signature", "Invalid signed envelope")
    return header, claims


def verify(compact, key, kind, kid, required, *, issuer, audience):
    header, claims = peek(compact)
    if header != {"alg": "RS256", "typ": kind, "kid": kid} or set(claims) != set(required):
        fail(401, "invalid_signature", "Signed envelope fields do not match")
    a, b, signature = compact.split(".")
    try:
        key.verify(unb64(signature, 1024), (a + "." + b).encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
    except Exception:
        fail(401, "invalid_signature", "Signature verification failed")
    now = int(time.time())
    if any(type(claims.get(k)) is not int for k in ("iat", "exp")) or not 0 < claims["exp"] - claims["iat"] <= 60 or claims["iat"] > now + 5 or claims["exp"] < now - 5:
        fail(401, "signature_expired", "Signed envelope time is invalid")
    if claims.get("iss") != issuer or claims.get("aud") != audience:
        fail(401, "invalid_signature", "Signed envelope audience or issuer mismatch")
    try:
        if str(uuid.UUID(claims["jti"])) != claims["jti"]:
            raise ValueError()
    except Exception:
        fail(401, "invalid_signature", "Signed envelope nonce is invalid")
    return claims


BASE = {"iss", "aud", "iat", "exp", "jti"}
REQUEST = BASE | {"sub", "htm", "htu", "body_sha256"}
REGISTER = BASE | {"sub", "body_sha256", "invitation_sha256"}
WS = BASE | {"channel_id", "data"}


class ProductKeys:
    def __init__(self, directory, *, initialize=False):
        directory = Path(directory)
        if initialize:
            directory.mkdir(parents=True, exist_ok=True)
            os.chmod(directory, 0o700)
        self.signing = self._load(directory / "signing-key.pem", initialize)
        self.encryption = self._load(directory / "enrollment-key.pem", initialize)
        if fingerprint(self.signing.public_key())==fingerprint(self.encryption.public_key()):
            raise ValueError("Signing and enrollment keys must be distinct")
        self.key_id = fingerprint(self.signing.public_key())

    @staticmethod
    def _load(path, initialize):
        if not path.exists() and initialize:
            key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
            raw = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as out:
                out.write(raw)
        key = serialization.load_pem_private_key(path.read_bytes(), password=None)
        if not isinstance(key, rsa.RSAPrivateKey) or key.key_size != 3072 or key.public_key().public_numbers().e != 65537:
            raise ValueError("Invalid private identity key")
        return key

    def claims(self, audience, **extra):
        now = int(time.time())
        return {"iss": self.key_id, "aud": audience, "iat": now, "exp": now + 60, "jti": str(uuid.uuid4()), **extra}

    def identity(self):
        profile = canonical({"server_key_id": self.key_id, "signing_public_key": pem(self.signing.public_key()),
                             "encryption_public_key": pem(self.encryption.public_key()), "server_time_ms": int(time.time()*1000)}).encode()
        return {"protocol": PROTOCOL, "profile_b64": b64(profile),
                "proof": sign(self.signing, "monica-bootstrap+jwt", self.key_id, self.claims("monica-bootstrap", body_sha256=digest(profile)))}

    def decrypt_invitation(self, ciphertext):
        try:
            raw = self.encryption.decrypt(ciphertext, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
            value = strict_json(raw, 1024)
            exact(value, {"token", "registration_sha256"})
            return value
        except Exception:
            fail(401, "invalid_invitation", "Invitation proof could not be verified")

    def response(self, audience, request_jti, status, data):
        return sign(self.signing, "monica-response+jwt", self.key_id,
                    self.claims(audience, request_jti=request_jti, status=status, body_sha256=digest(data)))

    def ws(self, identity, channel, data):
        return sign(self.signing, "monica-ws+jwt", self.key_id, self.claims(identity, channel_id=channel, data=data))


class ChannelReplay:
    def __init__(self):
        self.ids = {}

    def consume(self, claims):
        now = int(time.time())
        self.ids = {key: expiry for key, expiry in self.ids.items() if expiry >= now - 5}
        if claims["jti"] in self.ids:
            fail(401, "replay", "WebSocket frame was replayed")
        if len(self.ids) >= 4096:
            fail(429, "replay_capacity", "WebSocket replay protection is full")
        self.ids[claims["jti"]] = claims["exp"]
