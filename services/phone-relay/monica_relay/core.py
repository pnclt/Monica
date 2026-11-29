from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
import uuid
import struct
import zlib
from pathlib import Path

from jsonschema import Draft202012Validator

from . import PROTOCOL

ROOT = Path(__file__).resolve().parents[3]
CONTRACT = ROOT / "contracts/phone-executor/v1"
COMMAND_SCHEMA = json.loads((CONTRACT / "command.schema.json").read_text(encoding="utf8"))
VALIDATOR = Draft202012Validator(COMMAND_SCHEMA)
NAMES = json.loads((CONTRACT / "protocol.json").read_text())["command_names"]
TERMINAL = {"executed", "failed", "expired", "cancelled", "unknown"}
STATES = {"accepted", "prepared", "dispatched", *TERMINAL}
CAPABILITIES = {"device.read", "events.read", "screen.read", "ui.control", "rules.manage"}
IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")
PACKAGE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)+$")


class RelayError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message
        super().__init__(code)


def fail(status, code, message):
    raise RelayError(status, code, message)


def now_ms():
    return time.time_ns() // 1_000_000


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha(value: bytes | str):
    return hashlib.sha256(value.encode() if isinstance(value, str) else value).hexdigest()


def strict_json(raw: bytes | str, limit=262144):
    if len(raw) > limit:
        fail(422, "invalid_request", "Request exceeds its size limit")

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate key")
            result[key] = value
        return result

    try:
        value = json.loads(raw, object_pairs_hook=pairs, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        canonical(value)
        return value
    except (ValueError, TypeError, UnicodeError, RecursionError):
        fail(422, "invalid_request", "Expected bounded finite JSON with unique keys")


def exact(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        fail(422, "invalid_request", "Unexpected or missing request fields")


def identifier(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        fail(422, "invalid_request", "Invalid identifier")
    return value


def uuid_text(value):
    try:
        if not isinstance(value, str) or str(uuid.UUID(value)) != value:
            raise ValueError()
        return value
    except (ValueError, TypeError, AttributeError):
        fail(422, "invalid_request", "Expected canonical UUID")


def capability(name):
    if name in {"capture", "observe"}:
        return "screen.read"
    if name.startswith("rules."):
        return "rules.manage"
    return "ui.control"


def validate_command(value, device_id):
    if len(canonical(value).encode()) > 262144 or not VALIDATOR.is_valid(value):
        fail(422, "invalid_command", "Command does not match the executor contract")
    if value["device_id"] != device_id:
        fail(422, "invalid_command", "Command device does not match route")
    uuid_text(value["command_id"])
    uuid_text(value["session_id"])
    start, end = value["issued_at_ms"], value["expires_at_ms"]
    if isinstance(start, bool) or isinstance(end, bool) or not 0 < end - start <= 120000:
        fail(422, "invalid_command", "Invalid command lifetime")
    if start > now_ms() + 30000:
        fail(422, "clock_skew", "Command issue time is in the future")
    return value


def secret(kind):
    return kind + "_" + secrets.token_urlsafe(32)


def token_digest(value):
    if not isinstance(value, str) or not 20 <= len(value) <= 256:
        fail(401, "unauthenticated", "Invalid credentials")
    return sha(value)


def safe_error(code, message):
    return {"code": code, "message": message, "retryable": False}


def png_dimensions(data):
    """Validate bounded PNG structure/CRCs without decompressing attacker-controlled image data."""
    if len(data)>33554432 or len(data)<45 or data[:8]!=b"\x89PNG\r\n\x1a\n":
        fail(422,"invalid_artifact","Expected bounded PNG")
    offset=8;count=0;width=height=None;saw_idat=False
    while offset<len(data):
        count+=1
        if count>65536 or len(data)-offset<12:fail(422,"invalid_artifact","Invalid PNG chunks")
        length=struct.unpack(">I",data[offset:offset+4])[0];kind=data[offset+4:offset+8]
        end=offset+12+length
        if end>len(data):fail(422,"invalid_artifact","Truncated PNG chunk")
        chunk=data[offset+8:offset+8+length]
        expected=struct.unpack(">I",data[offset+8+length:end])[0]
        if zlib.crc32(kind+chunk)&0xffffffff!=expected:fail(422,"invalid_artifact","PNG checksum mismatch")
        if count==1:
            if kind!=b"IHDR" or length!=13:fail(422,"invalid_artifact","PNG header missing")
            width,height,depth,color,compression,filtering,interlace=struct.unpack(">IIBBBBB",chunk)
            depths={0:{1,2,4,8,16},2:{8,16},3:{1,2,4,8},4:{8,16},6:{8,16}}
            if not 0<width<=16384 or not 0<height<=16384 or width*height>32000000 or depth not in depths.get(color,set()) or compression or filtering or interlace not in {0,1}:
                fail(422,"invalid_artifact","PNG header exceeds supported bounds")
        elif kind==b"IHDR":fail(422,"invalid_artifact","Duplicate PNG header")
        if kind==b"IDAT":saw_idat=True
        if kind==b"IEND":
            if length or end!=len(data) or not saw_idat:fail(422,"invalid_artifact","Invalid PNG end")
            return width,height
        offset=end
    fail(422,"invalid_artifact","PNG end missing")


def encode_cursor(key, account, principal, device, offset):
    raw = canonical([account, principal, device, offset]).encode()
    payload = base64.urlsafe_b64encode(raw).rstrip(b"=")
    signature = hmac.new(key.encode(), payload, hashlib.sha256).digest()
    return (payload + b"." + base64.urlsafe_b64encode(signature).rstrip(b"=")).decode()


def decode_cursor(key, cursor, account, principal, device):
    if not cursor:
        return 0
    try:
        payload, signature = cursor.encode().split(b".")
        actual = base64.urlsafe_b64decode(signature + b"=" * (-len(signature) % 4))
        if not hmac.compare_digest(actual, hmac.new(key.encode(), payload, hashlib.sha256).digest()):
            raise ValueError()
        value = json.loads(base64.urlsafe_b64decode(payload + b"=" * (-len(payload) % 4)))
        if value[:3] != [account, principal, device] or not isinstance(value[3], int) or value[3] < 0:
            raise ValueError()
        return value[3]
    except (ValueError, TypeError, IndexError, UnicodeError):
        fail(422, "invalid_cursor", "Cursor does not belong to this reader and device")
