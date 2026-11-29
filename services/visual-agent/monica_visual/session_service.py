"""Loopback HTTP API for complete, persistent text-and-image test sessions."""
from __future__ import annotations

import hmac
import json
import logging
import os
import re
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit,unquote

from .codex_backend import BackendError
from .chat_model import ChatError, ChatModel, ModelConfig, load_config
from .dialogue_store import DialogueStore, SessionError
from .call_traces import CallTraces
from .inspector import Inspector


class SessionService:
    def __init__(self, root: Path, backend=None, config: ModelConfig | None = None, assistant_root: Path | None = None):
        self.store = DialogueStore(root)
        self.backend = backend or ChatModel(config or ModelConfig(), self.store)
        self.token = self.store.token()
        self.traces=CallTraces(root)
        self.inspector=Inspector(self,assistant_root)
        self.boot_id = uuid.uuid4().hex
        self.stop_event = threading.Event()
        self.wake = threading.Event()
        self.accepting = True
        self.state_lock = threading.Lock()
        self.model_lock = threading.Lock()
        self.active_completions = 0
        self.store.recover_interrupted()
        self.worker = threading.Thread(target=self._work, name="monica-session-worker", daemon=True)

    def start(self):
        self.worker.start()

    def _work(self):
        while not self.stop_event.is_set():
            with self.state_lock:
                job = self.store.claim()
            if job is None:
                self.wake.wait(.25)
                self.wake.clear()
                continue
            trace=None
            try:
                request = {"model": self.backend.config.model, "messages": self.store.chat_messages(job["session_id"])}
                trace=self.traces.begin(kind="session",model=self.backend.config.model,backend=self.backend.config.backend,
                    request=request,identity=job["id"],context={"session_id":job["session_id"],"turn_id":job["id"]})
                trace.set_request(request)
                reply=self.infer(request,trace,work=self.store.root / "work" / job["session_id"],logs=self.store.root / "turns" / job["id"])
                trace.finish(reply.envelope(self.backend.config.model))
                self.store.complete(job["id"], reply.text, reply.thread_id, reply.usage)
            except BackendError as error:
                if trace:
                    trace.finish(response={"raw_model_reply":error.response_text} if error.response_text else None,error=str(error),http_status=502)
                self.store.fail(job["id"], str(error), uncertain=error.uncertain, thread_id=error.thread_id)
            except SessionError as error:
                if trace:
                    trace.finish(error=str(error),http_status=error.status)
                self.store.fail(job["id"], str(error), uncertain=False)
            except Exception:
                logging.exception("Unexpected session backend failure")
                if trace:
                    trace.finish(error="Unexpected backend failure",http_status=500)
                self.store.fail(job["id"], "Unexpected backend failure; inspect local service logs", uncertain=True)

    def enqueue(self, session_id: str, payload: dict):
        with self.state_lock:
            if not self.accepting:
                raise SessionError("Service is shutting down", 503)
            result = self.store.enqueue(session_id, payload)
            if result["status"]=="queued" and not self.traces.exists(result["turn_id"]):
                trace=self.traces.begin(kind="session",model=self.backend.config.model,backend=self.backend.config.backend,
                    request={"model":self.backend.config.model,"messages":self.store.chat_messages(session_id)},
                    identity=result["turn_id"],context={"session_id":session_id,"turn_id":result["turn_id"]},status="queued")
                trace.event("queued",{"session_id":session_id},"queued")
            self.wake.set()
            return result

    def request_shutdown(self):
        with self.state_lock:
            if self.store.busy() or self.active_completions:
                raise SessionError("Wait for queued or running turns before stopping the service", 409)
            self.accepting = False

    def infer(self,request,trace,*,work,logs):
        trace.event("waiting_for_model",{},"waiting")
        with self.model_lock:
            trace.event("calling_backend",{"backend":self.backend.config.backend,"model":self.backend.config.model},"running")
            result=self.backend.complete(request,work=work,logs=logs)
        trace.event("reply_received",{"characters":len(result.text),"usage":result.usage})
        return result

    def complete_chat(self, payload: dict, context=None):
        trace=self.traces.begin(kind="chat_completion",model=self.backend.config.model,backend=self.backend.config.backend,
                                request=payload,context=context)
        trace.event("received",{})
        registered=False
        try:
            request = self.backend.prepare(payload)
            trace.event("validated",{"message_count":len(request["messages"])})
            with self.state_lock:
                if not self.accepting:
                    raise ChatError("Service is shutting down", 503)
                self.active_completions += 1
                registered=True
            result=self.infer(request,trace,work=self.store.root / "work" / "completions" / trace.id,
                              logs=self.store.root / "completions" / trace.id)
            response=result.envelope(self.backend.config.model)
            response["id"]="chatcmpl-"+trace.id
            trace.finish(response)
            return response
        except BackendError as error:
            trace.finish(response={"raw_model_reply":error.response_text} if error.response_text else None,error=str(error),http_status=502)
            raise ChatError(str(error), 502) from error
        except SessionError as error:
            trace.finish(error=str(error),http_status=error.status)
            raise
        except Exception:
            trace.finish(error="Internal service error; inspect local logs",http_status=500)
            raise
        finally:
            if registered:
                with self.state_lock:
                    self.active_completions -= 1

    def close(self):
        self.stop_event.set()
        self.wake.set()
        if self.worker.is_alive():
            self.worker.join(timeout=5)


def make_server(service: SessionService, host: str = "127.0.0.1", port: int = 8765):
    if host != "127.0.0.1":
        raise SessionError("This test service only binds to 127.0.0.1")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            # Do not log prompts, image content, or Authorization headers.
            pass

        def _send(self, status: int, value: dict):
            data = json.dumps(value, ensure_ascii=False).encode("utf8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.end_headers()
            self.wfile.write(data)

        def _authorized(self):
            actual = self.headers.get("Authorization", "").encode("utf8")
            expected = ("Bearer " + service.token).encode("utf8")
            if not hmac.compare_digest(actual, expected):
                raise SessionError("Unauthorized", 401)

        def _body(self):
            if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
                raise SessionError("Use Content-Type: application/json", 415)
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError as error:
                raise SessionError("Invalid Content-Length") from error
            if not 0 < size <= 16 * 1024 * 1024:
                raise SessionError("JSON body must be between 1 byte and 16 MiB", 413)
            def invalid(value):
                raise ValueError("Non-finite JSON")
            def unique(pairs):
                result = {}
                for key, value in pairs:
                    if key in result:
                        raise ValueError("Duplicate key")
                    result[key] = value
                return result
            try:
                result = json.loads(self.rfile.read(size).decode("utf8"), parse_constant=invalid, object_pairs_hook=unique)
            except (ValueError, UnicodeError) as error:
                raise SessionError("Invalid UTF-8 JSON") from error
            if not isinstance(result, dict):
                raise SessionError("Expected a JSON object")
            return result

        def _dispatch(self, method: str):
            path = urlsplit(self.path).path
            if service.inspector.handle(self,method,path):
                return
            if method == "GET" and path == "/health":
                return self._send(200, {"service": "monica-session-test", "api_version": 1,
                    "backend": service.backend.config.backend, "model": service.backend.config.model,
                    "inference": "existing_codex_login" if service.backend.config.backend == "codex" else "configured_chat_completions",
                    "pid": os.getpid(), "boot_id": service.boot_id})
            self._authorized()
            if method == "GET" and path == "/v1/models":
                return self._send(200, {"object": "list", "data": [{"id": service.backend.config.model,
                    "object": "model", "created": 0, "owned_by": "monica"}]})
            if method == "POST" and path == "/v1/chat/completions":
                context={"task_id":self.headers.get("X-Monica-Task-ID"),
                         "conversation":unquote(self.headers.get("X-Monica-Conversation","")),
                         "source":self.headers.get("X-Monica-Source")}
                return self._send(200, service.complete_chat(self._body(),context))
            parts = path.strip("/").split("/")
            if method == "POST" and path == "/v1/sessions":
                payload = self._body()
                if set(payload) - {"instructions"}:
                    raise SessionError("Unsupported session fields")
                return self._send(201, service.store.create_session(**payload))
            if len(parts) == 3 and parts[:2] == ["v1", "sessions"] and method == "GET":
                return self._send(200, service.store.session(parts[2]))
            if len(parts) == 4 and parts[:2] == ["v1", "sessions"] and parts[3] == "messages" and method == "POST":
                return self._send(202, service.enqueue(parts[2], self._body()))
            if len(parts) == 3 and parts[:2] == ["v1", "turns"] and method == "GET":
                return self._send(200, service.store.turn(parts[2]))
            if len(parts) == 3 and parts[:2] == ["v1", "images"] and method == "GET":
                if not re.fullmatch("[a-f0-9]{64}", parts[2]):
                    raise SessionError("Image not found", 404)
                image = service.store.images / (parts[2] + ".png")
                if not image.is_file():
                    raise SessionError("Image not found", 404)
                data = image.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if method == "POST" and path == "/admin/shutdown":
                self._body()
                service.request_shutdown()
                self._send(200, {"status": "stopping"})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            raise SessionError("Route not found", 404)

        def _handle(self, method):
            try:
                self._dispatch(method)
            except SessionError as error:
                self._error(error.status, str(error), getattr(error, "param", None))
            except Exception:
                logging.exception("Session HTTP request failed")
                self._error(500, "Internal service error; inspect local logs")

        def _error(self, status, message, param=None):
            if urlsplit(self.path).path.startswith(("/v1/chat/", "/v1/models")):
                kind = "authentication_error" if status == 401 else "server_error" if status >= 500 else "invalid_request_error"
                return self._send(status, {"error": {"message": message, "type": kind, "param": param, "code": None}})
            return self._send(status, {"error": message})

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

    return ThreadingHTTPServer((host, port), Handler)


def serve(root: Path, port: int = 8765, codex: str | None = None, timeout: float | None = None, config_path: Path | None = None):
    assistant_root=None
    assistant_config=Path("artifacts/assistant/config.json")
    if assistant_config.is_file():
        assistant_value=json.loads(assistant_config.read_text(encoding="utf8"))
        if isinstance(assistant_value.get("state_dir"),str):
            assistant_root=Path(assistant_value["state_dir"])
    service = SessionService(root, config=load_config(root, config_path, codex, timeout),assistant_root=assistant_root)
    server = make_server(service, port=port)
    info = {"pid": os.getpid(), "base_url": "http://127.0.0.1:" + str(server.server_address[1]),
            "boot_id": service.boot_id, "token_file": str(service.store.root / "access.token"),
            "state_dir": str(service.store.root), "backend": service.backend.config.backend, "model": service.backend.config.model}
    (service.store.root / "service.json").write_text(json.dumps(info, indent=2), encoding="utf8")
    service.start()
    print(json.dumps(info), flush=True)
    try:
        server.serve_forever(poll_interval=.2)
    finally:
        server.server_close()
        service.close()
