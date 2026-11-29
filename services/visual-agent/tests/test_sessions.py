from __future__ import annotations

import base64
import io
import json
import shutil
import threading
import time
import unittest
import uuid
from pathlib import Path

from PIL import Image
from monica_visual.codex_backend import BackendError, CodexBackend, DialogueReply
from monica_visual.chat_model import ChatReply, ModelConfig
from monica_visual.dialogue_store import DialogueStore, SessionError
from monica_visual.session_client import SessionClient
from monica_visual.session_service import SessionService, make_server


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.parent = (Path(__file__).resolve().parents[1] / "build" / "session-tests").resolve()
        self.root = self.parent / uuid.uuid4().hex
        self.root.mkdir(parents=True)
        def cleanup():
            target = self.root.resolve()
            if target.parent != self.parent or len(target.name) != 32:
                raise RuntimeError("Invalid generated test cleanup path")
            shutil.rmtree(target)
        self.addCleanup(cleanup)

    def test_store_isolation_idempotency_and_busy(self):
        store = DialogueStore(self.root)
        a, b = store.create_session(), store.create_session()
        payload = {"request_id": "request-a", "text": "first"}
        turn = store.enqueue(a["id"], payload)
        self.assertEqual(turn, store.enqueue(a["id"], payload))
        with self.assertRaises(SessionError):
            store.enqueue(a["id"], {"request_id": "request-a", "text": "different"})
        with self.assertRaises(SessionError):
            store.enqueue(a["id"], {"text": "second"})
        self.assertEqual(store.session(b["id"])["messages"], [])
        job = store.claim()
        store.complete(job["id"], "answer", "backend-thread-a", {})
        self.assertEqual(store.session(a["id"])["thread_id"], "backend-thread-a")
        self.assertEqual(len(store.session(a["id"])["messages"]), 2)
        restored = DialogueStore(self.root)
        self.assertEqual(restored.session(a["id"])["messages"], store.session(a["id"])["messages"])

    def test_image_bytes_persist_and_invalid_input_rejected(self):
        store = DialogueStore(self.root)
        session = store.create_session()
        data = io.BytesIO()
        Image.new("RGB", (40, 30), "red").save(data, format="PNG")
        turn = store.enqueue(session["id"], {"text": "image", "images": [{"data_base64": base64.b64encode(data.getvalue()).decode()}]})
        metadata = turn["images"][0]
        self.assertEqual((metadata["width"], metadata["height"]), (40, 30))
        self.assertEqual((store.images / (metadata["sha256"] + ".png")).read_bytes(), data.getvalue())
        for payload in ({"text": ""}, {"text": "x", "images": [{"data_base64": "!!!"}]}, {"text": "x", "thread_id": "injected"}):
            with self.subTest(payload=payload), self.assertRaises(SessionError):
                store.enqueue(store.create_session()["id"], payload)

    def test_interrupted_turn_does_not_silently_replay(self):
        store = DialogueStore(self.root)
        session = store.create_session()
        turn = store.enqueue(session["id"], {"text": "may have reached backend"})
        store.claim()
        store.recover_interrupted()
        self.assertEqual(store.turn(turn["turn_id"])["status"], "failed")
        self.assertEqual(store.session(session["id"])["state"], "needs_recovery")
        with self.assertRaises(SessionError):
            store.enqueue(session["id"], {"text": "do not repeat uncertain turn"})

    def test_explicit_resume_command_and_event_validation(self):
        backend = CodexBackend()
        command = backend.command("explicit-thread", [self.root / "screen.png"])
        self.assertEqual(command[1:3], ["exec", "resume"])
        self.assertNotIn("--last", command)
        self.assertIn("features.shell_tool=false", command)
        self.assertEqual(command[-3:], ["--", "explicit-thread", "-"])
        events = [{"type": "thread.started", "thread_id": "thread-a"},
                  {"type": "item.completed", "item": {"type": "agent_message", "text": "reply"}},
                  {"type": "turn.completed", "usage": {"input_tokens": 2}}]
        raw = "\n".join(json.dumps(e) for e in events).encode()
        self.assertEqual(CodexBackend.parse_events(raw, "thread-a", 0).text, "reply")
        with self.assertRaises(BackendError):
            CodexBackend.parse_events(raw, "thread-b", 0)
        with self.assertRaises(BackendError):
            CodexBackend.parse_events(raw, "thread-a", 1)
        events.insert(1, {"type": "item.completed", "item": {"type": "command_execution"}})
        with self.assertRaises(BackendError):
            CodexBackend.parse_events("\n".join(json.dumps(e) for e in events).encode(), "thread-a", 0)

    def test_http_complete_sessions_and_auth_without_real_model(self):
        calls = []
        class Backend:
            config = ModelConfig()
            def complete(inner, payload, **arguments):
                calls.append(payload)
                return ChatReply("reply:" + payload["messages"][-1]["content"])
        service = SessionService(self.root, Backend())
        server = make_server(service, port=0)
        service.start()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def close():
            server.shutdown()
            server.server_close()
            service.close()
            thread.join(2)
        self.addCleanup(close)
        url = "http://127.0.0.1:" + str(server.server_address[1])
        client = SessionClient(url, service.token)
        with self.assertRaisesRegex(RuntimeError, "401"):
            SessionClient(url).create()
        session = client.create("test instructions")
        first = client.wait(client.send(session["id"], "one")["turn_id"], timeout=5)
        second = client.wait(client.send(session["id"], "two")["turn_id"], timeout=5)
        self.assertEqual(second["reply"], "reply:two")
        self.assertEqual(len(calls[0]["messages"]), 2)
        self.assertEqual(len(calls[1]["messages"]), 4)
        self.assertEqual(calls[0]["messages"][0], {"role": "system", "content": "test instructions"})
        history = client.request("GET", "/v1/sessions/" + session["id"])
        self.assertEqual([x["text"] for x in history["messages"]], ["one", "reply:one", "two", "reply:two"])
        self.assertEqual(first["status"], "completed")

    def test_client_rejects_nonloopback_or_userinfo_urls(self):
        for url in ("https://127.0.0.1:1234", "http://127.0.0.1:1234@outside.example", "http://example.com:1234", "http://127.0.0.1:1234/path"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                SessionClient(url)


if __name__ == "__main__":
    unittest.main()
