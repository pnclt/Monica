"""Persistent independent conversations, image attachments, and serialized turns."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import secrets
import sqlite3
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image
from .contracts import ID, MAX_PIXELS, canonical


class SessionError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


class DialogueStore:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.images = self.root / "images"
        self.images.mkdir(exist_ok=True)
        self.database = self.root / "sessions.sqlite"
        with self.connect() as db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY, instructions TEXT NOT NULL, thread_id TEXT,
                state TEXT NOT NULL, created_at TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS turns (
                id TEXT PRIMARY KEY, session_id TEXT NOT NULL, request_id TEXT NOT NULL,
                fingerprint TEXT NOT NULL, status TEXT NOT NULL, text TEXT NOT NULL,
                images TEXT NOT NULL, reply TEXT, usage TEXT, error TEXT,
                created_at TEXT NOT NULL, completed_at TEXT, UNIQUE(session_id, request_id));
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def token(self) -> str:
        path = self.root / "access.token"
        try:
            with path.open("x", encoding="ascii") as out:
                out.write(secrets.token_urlsafe(32))
        except FileExistsError:
            pass
        token = path.read_text(encoding="ascii").strip()
        if len(token) < 32:
            raise SessionError("Invalid local service access token")
        return token

    def recover_interrupted(self):
        with self.connect() as db:
            db.execute("UPDATE sessions SET state='needs_recovery' WHERE id IN (SELECT session_id FROM turns WHERE status='running')")
            db.execute("UPDATE turns SET status='failed',error='service interrupted; outcome uncertain',completed_at=? WHERE status='running'", (timestamp(),))

    def create_session(self, instructions: str = "你是 Monica 的手机助手测试后端，请结合完整对话上下文和截图回答。") -> dict:
        if not isinstance(instructions, str) or not 1 <= len(instructions) <= 16000:
            raise SessionError("instructions must contain 1 to 16000 characters")
        session_id, created_at = uuid.uuid4().hex, timestamp()
        with self.connect() as db:
            db.execute("INSERT INTO sessions VALUES (?,?,NULL,'ready',?)", (session_id, instructions, created_at))
        return self.session(session_id)

    def session(self, session_id: str) -> dict:
        with self.connect() as db:
            session = db.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
            if not session:
                raise SessionError("Session not found", 404)
            rows = db.execute("SELECT * FROM turns WHERE session_id=? ORDER BY rowid", (session_id,)).fetchall()
        result = dict(session)
        result["backend"] = "configured_model"
        messages = []
        for row in rows:
            messages.append({"role": "user", "text": row["text"], "images": json.loads(row["images"]),
                             "turn_id": row["id"], "status": row["status"]})
            if row["reply"] is not None:
                messages.append({"role": "assistant", "text": row["reply"], "turn_id": row["id"]})
        result["messages"] = messages
        return result

    def chat_messages(self, session_id: str) -> list[dict]:
        """Rebuild portable context from local history, independent of provider thread IDs."""
        session = self.session(session_id)
        messages = [{"role": "system", "content": session["instructions"]}]
        for item in session["messages"]:
            if item.get("status") == "failed":
                continue
            if item["role"] == "assistant":
                messages.append({"role": "assistant", "content": item["text"]})
            elif item["images"]:
                parts = [{"type": "text", "text": item["text"]}] if item["text"] else []
                for image in item["images"]:
                    data = (self.images / (image["sha256"] + ".png")).read_bytes()
                    if hashlib.sha256(data).hexdigest() != image["sha256"]:
                        raise SessionError("Stored image is corrupted", 500)
                    parts.append({"type": "image_url", "image_url": {
                        "url": "data:image/png;base64," + base64.b64encode(data).decode("ascii")}})
                messages.append({"role": "user", "content": parts})
            else:
                messages.append({"role": "user", "content": item["text"]})
        return messages

    def decode_images(self, values: list) -> tuple[list[dict], dict[str, bytes]]:
        if not isinstance(values, list) or len(values) > 3:
            raise SessionError("images must contain at most 3 PNG attachments")
        metadata, blobs = [], {}
        for value in values:
            if not isinstance(value, dict) or set(value) != {"data_base64"} or not isinstance(value["data_base64"], str):
                raise SessionError("Each image requires only data_base64")
            try:
                data = base64.b64decode(value["data_base64"], validate=True)
                if not 0 < len(data) <= 8 * 1024 * 1024:
                    raise SessionError("Each PNG must be at most 8 MiB")
                with Image.open(io.BytesIO(data)) as image:
                    if image.format != "PNG" or image.width * image.height > MAX_PIXELS:
                        raise SessionError("Expected a bounded PNG image")
                    width, height = image.size
                    image.verify()
            except (ValueError, OSError, Image.DecompressionBombError) as error:
                raise SessionError("Invalid PNG attachment") from error
            digest = hashlib.sha256(data).hexdigest()
            blobs[digest] = data
            metadata.append({"sha256": digest, "width": width, "height": height,
                             "url": "/v1/images/" + digest})
        return metadata, blobs

    def enqueue(self, session_id: str, payload: dict) -> dict:
        if not isinstance(payload, dict) or set(payload) - {"request_id", "text", "images"}:
            raise SessionError("Unsupported message fields")
        request_id, text = payload.get("request_id", uuid.uuid4().hex), payload.get("text", "")
        if not isinstance(request_id, str) or not ID.fullmatch(request_id):
            raise SessionError("Invalid request_id")
        if not isinstance(text, str) or len(text) > 64000:
            raise SessionError("text must be at most 64000 characters")
        images, blobs = self.decode_images(payload.get("images", []))
        if not text.strip() and not images:
            raise SessionError("A message requires text or an image")
        fingerprint = hashlib.sha256(canonical({"text": text, "images": images}).encode()).hexdigest()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            session = db.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
            if not session:
                raise SessionError("Session not found", 404)
            existing = db.execute("SELECT * FROM turns WHERE session_id=? AND request_id=?", (session_id, request_id)).fetchone()
            if existing:
                if existing["fingerprint"] != fingerprint:
                    raise SessionError("request_id was already used with different content", 409)
                return self._turn_dict(existing)
            if session["state"] != "ready":
                raise SessionError("Session needs recovery; preserve its history and create a new session", 409)
            if db.execute("SELECT 1 FROM turns WHERE session_id=? AND status IN ('queued','running')", (session_id,)).fetchone():
                raise SessionError("Wait for the current session turn to finish", 409)
            for digest, data in blobs.items():
                target = self.images / (digest + ".png")
                if not target.exists():
                    descriptor, name = tempfile.mkstemp(dir=self.images, prefix=".writing-")
                    try:
                        with os.fdopen(descriptor, "wb") as out:
                            out.write(data)
                        os.replace(name, target)
                    finally:
                        Path(name).unlink(missing_ok=True)
                elif hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                    raise SessionError("Stored image is corrupted", 500)
            turn_id = uuid.uuid4().hex
            db.execute("INSERT INTO turns (id,session_id,request_id,fingerprint,status,text,images,created_at) VALUES (?,?,?,?,'queued',?,?,?)",
                       (turn_id, session_id, request_id, fingerprint, text, canonical(images), timestamp()))
            row = db.execute("SELECT * FROM turns WHERE id=?", (turn_id,)).fetchone()
            return self._turn_dict(row)

    @staticmethod
    def _turn_dict(row) -> dict:
        return {"turn_id": row["id"], "session_id": row["session_id"], "request_id": row["request_id"],
                "status": row["status"], "text": row["text"], "images": json.loads(row["images"]),
                "reply": row["reply"], "usage": json.loads(row["usage"]) if row["usage"] else None,
                "error": row["error"], "poll_url": "/v1/turns/" + row["id"]}

    def turn(self, turn_id: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT * FROM turns WHERE id=?", (turn_id,)).fetchone()
        if not row:
            raise SessionError("Turn not found", 404)
        return self._turn_dict(row)

    def claim(self) -> dict | None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT t.*,s.thread_id,s.instructions FROM turns t JOIN sessions s ON s.id=t.session_id WHERE t.status='queued' ORDER BY t.rowid LIMIT 1").fetchone()
            if not row:
                return None
            db.execute("UPDATE turns SET status='running' WHERE id=?", (row["id"],))
            return dict(row)

    def complete(self, turn_id: str, text: str, thread_id: str | None, usage: dict | None):
        with self.connect() as db:
            row = db.execute("SELECT session_id FROM turns WHERE id=? AND status='running'", (turn_id,)).fetchone()
            if not row:
                raise SessionError("Turn is not running", 409)
            db.execute("UPDATE sessions SET thread_id=? WHERE id=?", (thread_id, row["session_id"]))
            db.execute("UPDATE turns SET status='completed',reply=?,usage=?,completed_at=? WHERE id=?", (text, canonical(usage), timestamp(), turn_id))

    def fail(self, turn_id: str, message: str, *, uncertain: bool, thread_id: str | None = None):
        with self.connect() as db:
            row = db.execute("SELECT session_id FROM turns WHERE id=?", (turn_id,)).fetchone()
            db.execute("UPDATE turns SET status='failed',error=?,completed_at=? WHERE id=?", (message, timestamp(), turn_id))
            if uncertain:
                db.execute("UPDATE sessions SET state='needs_recovery',thread_id=COALESCE(?,thread_id) WHERE id=?", (thread_id, row["session_id"]))

    def busy(self) -> bool:
        with self.connect() as db:
            return db.execute("SELECT 1 FROM turns WHERE status IN ('queued','running') LIMIT 1").fetchone() is not None
