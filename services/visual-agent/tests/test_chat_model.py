from __future__ import annotations

import base64
import io
import json
import os
import shutil
import threading
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from PIL import Image

from monica_visual.chat_model import ChatError, ChatModel, ModelConfig, load_config, validate_request
from monica_visual.codex_backend import BackendError, DialogueReply
from monica_visual.dialogue_store import DialogueStore
from monica_visual.session_client import SessionClient
from monica_visual.session_service import SessionService, make_server


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.parent = (Path(__file__).resolve().parents[1] / "build" / "chat-tests").resolve()
        self.root = self.parent / uuid.uuid4().hex
        self.root.mkdir(parents=True)
        def cleanup():
            target = self.root.resolve()
            if target.parent != self.parent or len(target.name) != 32:
                raise RuntimeError("Invalid generated test cleanup path")
            shutil.rmtree(target)
        self.addCleanup(cleanup)
        self.store = DialogueStore(self.root)

    def image_url(self):
        data = io.BytesIO()
        Image.new("RGB", (50, 30), "red").save(data, format="PNG")
        return "data:image/png;base64," + base64.b64encode(data.getvalue()).decode("ascii")

    def request(self, text="latest"):
        return {"model": "test-vision", "messages": [{"role": "user", "content": text}]}

    def start_http(self, server):
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def close():
            server.shutdown()
            server.server_close()
            thread.join(2)
        self.addCleanup(close)
        return "http://127.0.0.1:" + str(server.server_address[1])

    def upstream(self, reply="answer", status=200):
        calls = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_POST(inner):
                calls.append({"path": inner.path, "authorization": inner.headers.get("Authorization"),
                              "body": json.loads(inner.rfile.read(int(inner.headers["Content-Length"])) )})
                value = {"choices": [{"message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6}}
                raw = json.dumps(value).encode()
                inner.send_response(status)
                inner.send_header("Content-Type", "application/json")
                inner.send_header("Content-Length", str(len(raw)))
                inner.end_headers()
                inner.wfile.write(raw)
        base = self.start_http(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        environment = patch.dict(os.environ, {"MONICA_TEST_API_KEY": "local-test-secret"})
        environment.start()
        self.addCleanup(environment.stop)
        config = ModelConfig(backend="openai_compatible", model="test-vision", base_url=base + "/v1",
                             api_key_env="MONICA_TEST_API_KEY", timeout=10)
        return ChatModel(config, self.store), calls

    def test_config_selection_and_missing_credentials(self):
        config = load_config(self.root)
        self.assertEqual(config.backend, "codex")
        self.assertEqual(load_config(self.root, timeout=23).timeout, 23)
        path = self.root / "remote.json"
        path.write_text(json.dumps({"backend": "openai_compatible", "model": "vision", "base_url": "https://example.com/v1",
                                   "api_key_env": "MONICA_MISSING_TEST_KEY"}), encoding="utf8")
        with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(ValueError, "environment"):
            ModelConfig.load(path)
        for base in ("http://example.com/v1", "https://secret@example.com/v1", "https://example.com/v1?api_key=secret"):
            with self.subTest(base=base), self.assertRaises(ValueError):
                ModelConfig(backend="openai_compatible", base_url=base).validate()

    def test_reject_unsupported_options_and_malformed_messages(self):
        for field, value in (("stream", True), ("temperature", 0), ("tools", []), ("max_tokens", 100),
                             ("response_format", {"type": "json_schema"}), ("model", "other")):
            with self.subTest(field=field), self.assertRaises(ChatError):
                validate_request({**self.request(), field: value}, "test-vision", self.store)
        for role in ("tool", None, [], {}):
            with self.subTest(role=role), self.assertRaises(ChatError):
                validate_request({"model": "test-vision", "messages": [{"role": role, "content": "x"}]}, "test-vision", self.store)

    def test_png_and_full_history_survive_request_normalization(self):
        messages = [{"role": "system", "content": "background"},
                    {"role": "user", "content": [{"type": "image_url", "image_url": {"url": self.image_url()}}]},
                    {"role": "assistant", "content": "red"}, {"role": "user", "content": "remember?"}]
        result = validate_request({"model": "test-vision", "messages": messages}, "test-vision", self.store)
        self.assertEqual(result["messages"][1]["content"][0]["image_url"]["url"], messages[1]["content"][0]["image_url"]["url"])
        self.assertEqual(len(result["messages"]), 4)
        messages[1]["content"][0]["image_url"]["url"] = "https://example.com/private.png"
        with self.assertRaisesRegex(ChatError, "inline PNG"):
            validate_request({"model": "test-vision", "messages": messages}, "test-vision", self.store)

    def test_codex_adapter_is_stateless_and_labels_prior_images(self):
        model = ChatModel(ModelConfig(model="test-vision"), self.store)
        calls = []
        class Codex:
            def reply(inner, **kwargs):
                calls.append(kwargs)
                self.assertTrue(kwargs["images"][0].is_file())
                return DialogueReply("ok", "diagnostic-only", {"input_tokens": 9, "output_tokens": 1})
        model.codex = Codex()
        request = self.request("recall previous image")
        request["messages"].insert(0, {"role": "user", "content": [{"type": "image_url", "image_url": {"url": self.image_url()}}]})
        for index in range(2):
            result = model.complete(request, work=self.root / "work", logs=self.root / str(index))
            self.assertIsNone(calls[index]["thread_id"])
            self.assertEqual(len(json.loads(calls[index]["text"])["messages"]), 2)
            self.assertIn("Attached image 1", calls[index]["text"])
            self.assertEqual(result.usage["total_tokens"], 10)

    def test_remote_wire_contract_and_auth(self):
        model, calls = self.upstream()
        request = self.request()
        request["messages"].insert(0, {"role": "system", "content": "background"})
        reply = model.complete(request, work=self.root / "work", logs=self.root / "logs")
        self.assertEqual(reply.text, "answer")
        self.assertEqual(calls[0]["path"], "/v1/chat/completions")
        self.assertEqual(calls[0]["authorization"], "Bearer local-test-secret")
        self.assertEqual(calls[0]["body"]["messages"], request["messages"])
        self.assertEqual(reply.envelope("test-vision")["choices"][0]["message"]["content"], "answer")

    def test_bad_json_reply_and_http_failure_are_not_silently_accepted(self):
        model, calls = self.upstream(reply="not JSON")
        with self.assertRaisesRegex(BackendError, "JSON object"):
            model.complete({**self.request(), "response_format": {"type": "json_object"}}, work=self.root / "work", logs=self.root / "logs")
        self.assertEqual(len(calls), 1)
        model, calls = self.upstream(status=429)
        with self.assertRaisesRegex(BackendError, "HTTP 429"):
            model.complete(self.request(), work=self.root / "work", logs=self.root / "logs2")
        self.assertEqual(len(calls), 1)

    def test_saved_session_can_switch_backend_with_history_and_png(self):
        session = self.store.create_session("original goal")
        turn = self.store.enqueue(session["id"], {"text": "first image", "images": [
            {"data_base64": self.image_url().split(",", 1)[1]}]})
        self.store.claim()
        self.store.complete(turn["turn_id"], "previous codex answer", "private-codex-thread", {})
        model, calls = self.upstream()
        service = SessionService(self.root, backend=model)
        service.start()
        self.addCleanup(service.close)
        base = self.start_http(make_server(service, port=0))
        client = SessionClient(base, service.token)
        result = client.wait(client.send(session["id"], "now use remote model")["turn_id"])
        self.assertEqual(result["status"], "completed")
        messages = calls[0]["body"]["messages"]
        self.assertEqual([m["role"] for m in messages], ["system", "user", "assistant", "user"])
        self.assertEqual(messages[0]["content"], "original goal")
        self.assertTrue(messages[1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,"))
        self.assertNotIn("private-codex-thread", json.dumps(calls[0]["body"]))

    def test_compatible_http_auth_errors_models_and_chat(self):
        model, calls = self.upstream()
        service = SessionService(self.root, backend=model)
        base = self.start_http(make_server(service, port=0))
        self.addCleanup(service.close)
        client = SessionClient(base, service.token)
        self.assertEqual(client.request("GET", "/v1/models")["data"][0]["id"], "test-vision")
        result = client.request("POST", "/v1/chat/completions", self.request())
        self.assertEqual(result["object"], "chat.completion")
        self.assertEqual(result["model"], "test-vision")
        self.assertEqual(result["choices"][0]["finish_reason"], "stop")
        with self.assertRaises(HTTPError) as failure:
            # Read the underlying structured error, bypassing the small legacy session client.
            from urllib.request import Request
            client.transport.open(Request(base + "/v1/chat/completions", data=b'{}', headers={"Content-Type": "application/json"}))
        error = json.loads(failure.exception.read())
        self.assertEqual(error["error"]["type"], "authentication_error")

    def test_official_sdk_against_loopback_with_mock_upstream(self):
        try:
            from openai import OpenAI
        except ImportError:
            self.skipTest("Install the optional api-test extra to verify the official SDK")
        model, calls = self.upstream()
        service = SessionService(self.root, backend=model)
        base = self.start_http(make_server(service, port=0))
        self.addCleanup(service.close)
        with OpenAI(base_url=base + "/v1", api_key=service.token, max_retries=0, timeout=5) as client:
            reply = client.chat.completions.create(model="test-vision", messages=self.request()["messages"], stream=False)
            self.assertEqual(reply.choices[0].message.content, "answer")
            self.assertEqual(reply.usage.total_tokens, 6)
            self.assertEqual(client.models.list().data[0].id, "test-vision")


if __name__ == "__main__":
    unittest.main()
