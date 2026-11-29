"""Small local client; its transport never uses an external HTTP proxy."""
from __future__ import annotations

import base64
import json
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from urllib.parse import urlsplit


class SessionClient:
    def __init__(self, base_url: str, token: str = ""):
        parsed = urlsplit(base_url)
        if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port
                or parsed.username is not None or parsed.password is not None or parsed.path not in {"", "/"}
                or parsed.query or parsed.fragment):
            raise ValueError("Expected a loopback service URL")
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.transport = build_opener(ProxyHandler({}))

    @classmethod
    def from_directory(cls, directory: Path):
        info = json.loads((directory / "service.json").read_text(encoding="utf8"))
        return cls(info["base_url"], (directory / "access.token").read_text(encoding="ascii").strip())

    def request(self, method: str, path: str, body: dict | None = None, *, timeout: float = 15, headers: dict | None = None):
        data = json.dumps(body, ensure_ascii=False).encode("utf8") if body is not None else None
        request = Request(self.base_url + path, data=data, method=method,
                          headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json",**(headers or {})})
        try:
            with self.transport.open(request, timeout=timeout) as response:
                return json.load(response)
        except HTTPError as error:
            payload = json.loads(error.read().decode("utf8"))
            raise RuntimeError("HTTP {}: {}".format(error.code, payload.get("error"))) from error

    def create(self, instructions: str | None = None):
        return self.request("POST", "/v1/sessions", {} if instructions is None else {"instructions": instructions})

    def send(self, session_id: str, text: str, images: list[Path] | None = None, request_id: str | None = None):
        body = {"request_id": request_id or uuid.uuid4().hex, "text": text,
                "images": [{"data_base64": base64.b64encode(path.read_bytes()).decode("ascii")} for path in images or []]}
        return self.request("POST", "/v1/sessions/" + session_id + "/messages", body)

    def wait(self, turn_id: str, timeout: float = 200):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            turn = self.request("GET", "/v1/turns/" + turn_id)
            if turn["status"] in {"completed", "failed"}:
                return turn
            time.sleep(.25)
        raise TimeoutError("Turn still pending; continue polling its turn_id rather than submitting again")
