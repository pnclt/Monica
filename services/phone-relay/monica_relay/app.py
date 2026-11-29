from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import defaultdict, deque

import psycopg
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from . import PROTOCOL
from .core import RelayError, canonical, exact, fail, now_ms, strict_json
from .db import Database, lease_json

LOG = logging.getLogger("monica_relay")


def bearer(headers):
    value = headers.get("authorization", "")
    if not value.startswith("Bearer ") or len(value) > 300 or "\n" in value or "\r" in value:
        fail(401, "unauthenticated", "Bearer authentication required")
    return value[7:]


async def body(request, limit=262144):
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > limit:
            fail(422, "invalid_request", "Request exceeds its size limit")
    return bytes(raw)


class Peer:
    def __init__(self, socket, token, hello):
        self.socket, self.token, self.hello = socket, token, hello
        self.device = hello["device_id"]
        self.generation = hello["connection_generation"]
        self.lock = asyncio.Lock()
        self.revoked = set()
        self.leases = {}
        self.cancelled = set()

    async def send(self, value):
        async with self.lock:
            await self.socket.send_text(canonical(value))


class Relay:
    def __init__(self, database, *, enforce_tls=True):
        self.db = database
        self.enforce_tls = enforce_tls
        self.peers = {}
        self.rate = defaultdict(deque)

    async def call(self, method, *args):
        return await asyncio.to_thread(method, *args)

    def transport(self, scope):
        if self.enforce_tls and scope["scheme"] not in {"https", "wss"}:
            fail(403, "tls_required", "TLS transport is required")
        if scope.get("query_string") and scope["path"] == "/v1/device/connect":
            fail(422, "invalid_request", "Device credentials must not be placed in URLs")

    def limit(self, request, action, maximum):
        address = request.client.host if request.client else "unknown"
        key = (action, address)
        times = self.rate[key]
        current = time.monotonic()
        while times and times[0] < current - 60:
            times.popleft()
        if len(times) >= maximum:
            fail(429, "rate_limited", "Authentication attempt limit exceeded")
        times.append(current)
        # The bound is per process; random remote addresses cannot grow it forever.
        if len(self.rate) > 4096:
            self.rate.clear()

    async def dispatch(self, request):
        try:
            self.transport(request.scope)
            endpoint = request.scope["endpoint"].__name__
            return await getattr(self, endpoint)(request)
        except RelayError as error:
            return JSONResponse({"error": {"code": error.code, "message": error.message, "retryable": False}}, status_code=error.status)
        except (psycopg.Error, OSError):
            LOG.error("Relay persistence/IO operation failed; details omitted")
            return JSONResponse({"error": {"code": "storage_unavailable", "message": "Relay persistence unavailable", "retryable": False}}, status_code=503)
        except Exception:
            LOG.error("Relay request failed; payload and credentials omitted")
            return JSONResponse({"error": {"code": "internal_error", "message": "Relay request failed", "retryable": False}}, status_code=500)

    async def health(self, request):
        return JSONResponse({"protocol": PROTOCOL, "status": "ok"})

    async def claim(self, request):
        self.limit(request, "enrollment", 15)
        return JSONResponse(await self.call(self.db.claim, strict_json(await body(request))))

    async def token(self, request):
        self.limit(request, "token", 30)
        return JSONResponse(await self.call(self.db.exchange, strict_json(await body(request))))

    async def devices(self, request):
        return JSONResponse(await self.call(self.db.devices, bearer(request.headers)))

    async def capabilities(self, request):
        return JSONResponse(await self.call(self.db.capabilities, bearer(request.headers), request.path_params["device"]))

    async def acquire(self, request):
        return JSONResponse(await self.call(self.db.acquire, bearer(request.headers), request.path_params["device"], strict_json(await body(request))), status_code=201)

    async def renew(self, request):
        lease = await self.call(self.db.renew, bearer(request.headers), request.path_params["device"], request.path_params["lease"], strict_json(await body(request)))
        peer = self.peers.get(request.path_params["device"])
        if peer:
            with contextlib.suppress(Exception):
                await peer.send({"type": "lease_updated", "protocol": PROTOCOL, "lease": lease})
        return JSONResponse(lease)

    async def release(self, request):
        result = await self.call(self.db.release, bearer(request.headers), request.path_params["device"], request.path_params["lease"])
        peer = self.peers.get(request.path_params["device"])
        if peer:
            with contextlib.suppress(Exception):
                await peer.send({"type": "lease_revoked", "protocol": PROTOCOL, "session_id": result["session_id"], "fence": result["fence"], "reason": "Lease released"})
        return JSONResponse(result)

    async def submit(self, request):
        return JSONResponse(await self.call(self.db.submit, bearer(request.headers), request.path_params["device"], strict_json(await body(request))), status_code=202)

    async def result(self, request):
        return JSONResponse(await self.call(self.db.get_command, bearer(request.headers), request.path_params["device"], request.path_params["command"]))

    async def cancel(self, request):
        exact(strict_json(await body(request)), {})
        result = await self.call(self.db.cancel, bearer(request.headers), request.path_params["device"], request.path_params["command"])
        peer = self.peers.get(request.path_params["device"])
        if peer:
            with contextlib.suppress(Exception):
                await peer.send({"type": "cancel", "protocol": PROTOCOL, "command_id": request.path_params["command"]})
        return JSONResponse(result)

    async def events(self, request):
        return JSONResponse(await self.call(self.db.events, bearer(request.headers), request.path_params["device"], request.query_params.get("after", "")))

    async def upload(self, request):
        token = bearer(request.headers)
        await self.call(self.db.authenticate, token, "device_access")
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "image/png":
            fail(422, "invalid_artifact", "PNG upload required")
        data = await body(request, 33554432)
        return JSONResponse(await self.call(self.db.put_artifact, token, request.headers.get("x-frame-id"), request.headers.get("x-frame-sha256"), request.headers.get("x-artifact-package"), data), status_code=201)

    async def download(self, request):
        path = await self.call(self.db.get_artifact, bearer(request.headers), request.path_params["device"], request.path_params["artifact"])
        # Intentionally no StaticFiles, FileResponse or Range parsing. Bound bytes and authenticated ownership.
        data = await asyncio.to_thread(path.read_bytes)
        return Response(data, media_type="image/png", headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})

    async def poll(self, peer):
        try:
            while True:
                d = await self.call(self.db.connection_live, peer.token, peer.generation)
                if d["last_seen_ms"] < now_ms() - 75000:
                    await peer.socket.close(code=1008, reason="Device heartbeat expired")
                    return
                for lease in await self.call(self.db.revoked_leases, peer.token, peer.generation):
                    key = (lease["lease_id"], lease["fence"])
                    if key not in peer.revoked:
                        await peer.send({"type": "lease_revoked", "protocol": PROTOCOL, "session_id": lease["lease_id"], "fence": lease["fence"], "reason": "Lease invalidated"})
                        peer.revoked.add(key)
                for message in await self.call(self.db.next_commands, peer.token, peer.generation):
                    await peer.send(message)
                await asyncio.sleep(.25)
        except (RelayError, psycopg.Error):
            with contextlib.suppress(Exception):
                await peer.socket.close(code=1008, reason="Device authorization or connection expired")
        except asyncio.CancelledError:
            raise
        except Exception:
            with contextlib.suppress(Exception):
                await peer.socket.close(code=1011, reason="Connection interrupted")

    async def socket(self, ws):
        peer = None
        task = None
        try:
            self.transport(ws.scope)
            token = bearer(ws.headers)
            actor, hello = await self.call(self.db.connect_device, token)
            await ws.accept()
            peer = Peer(ws, token, hello)
            old = self.peers.get(peer.device)
            self.peers[peer.device] = peer
            if old:
                with contextlib.suppress(Exception):
                    await old.socket.close(code=1008, reason="A newer device connection exists")
            await peer.send(hello)
            task = asyncio.create_task(self.poll(peer))
            while True:
                text = await asyncio.wait_for(ws.receive_text(), timeout=75)
                value = strict_json(text, 1048576)
                if not isinstance(value, dict):
                    fail(422, "invalid_request", "Expected WebSocket object")
                kind = value.get("type")
                if kind != "events" and len(text.encode()) > 262144:
                    fail(422, "invalid_request", "Control frame exceeds limit")
                if kind == "capabilities":
                    await self.call(self.db.set_capabilities, token, peer.generation, value)
                elif kind == "receipt":
                    await self.call(self.db.put_receipt, token, peer.generation, value)
                elif kind == "events":
                    await peer.send(await self.call(self.db.put_events, token, peer.generation, value))
                elif kind == "ping":
                    if not isinstance(value.get("nonce"), (str, int)):
                        fail(422, "invalid_request", "Invalid heartbeat")
                    await self.call(self.db.touch_connection, token, peer.generation)
                    await peer.send({"type": "pong", "nonce": value["nonce"], "server_time_ms": now_ms()})
                elif kind == "pong":
                    await self.call(self.db.touch_connection, token, peer.generation)
                else:
                    fail(422, "unsupported", "Unsupported device message")
        except RelayError as error:
            if ws.application_state.name == "CONNECTED":
                with contextlib.suppress(Exception):
                    await ws.close(code=1008, reason=error.code)
            else:
                with contextlib.suppress(Exception):
                    await ws.send_denial_response(JSONResponse({"error": {"code": error.code, "message": error.message, "retryable": False}}, status_code=error.status))
        except (WebSocketDisconnect, asyncio.TimeoutError):
            pass
        except Exception:
            LOG.error("Device connection failed; payload and credentials omitted")
            with contextlib.suppress(Exception):
                await ws.close(code=1011, reason="Device connection failed")
        finally:
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            if peer:
                if self.peers.get(peer.device) is peer:
                    self.peers.pop(peer.device, None)
                with contextlib.suppress(Exception):
                    await self.call(self.db.disconnect, peer.device, peer.generation)


def create_app(database_url, artifacts_dir, *, enforce_tls=True):
    from pathlib import Path
    db = Database(database_url, Path(artifacts_dir))
    relay = Relay(db, enforce_tls=enforce_tls)
    specs = [
        ("/health", "health", ["GET"]),
        ("/v1/enrollment/claim", "claim", ["POST"]),
        ("/v1/device/token", "token", ["POST"]),
        ("/v1/device/artifacts", "upload", ["POST"]),
        ("/v1/devices", "devices", ["GET"]),
        ("/v1/devices/{device}/capabilities", "capabilities", ["GET"]),
        ("/v1/devices/{device}/leases", "acquire", ["POST"]),
        ("/v1/devices/{device}/leases/{lease}/renew", "renew", ["POST"]),
        ("/v1/devices/{device}/leases/{lease}", "release", ["DELETE"]),
        ("/v1/devices/{device}/commands", "submit", ["POST"]),
        ("/v1/devices/{device}/commands/{command}", "result", ["GET"]),
        ("/v1/devices/{device}/commands/{command}/cancel", "cancel", ["POST"]),
        ("/v1/devices/{device}/events", "events", ["GET"]),
        ("/v1/devices/{device}/artifacts/{artifact}", "download", ["GET"]),
    ]
    routes = []
    for path, name, methods in specs:
        async def endpoint(request, _name=name):
            # Dispatch through a named wrapper without inspecting Host-derived URL paths.
            try:
                relay.transport(request.scope)
                return await getattr(relay, _name)(request)
            except RelayError as error:
                return JSONResponse({"error": {"code": error.code, "message": error.message, "retryable": False}}, status_code=error.status)
            except (psycopg.Error, OSError):
                LOG.error("Relay persistence/IO operation failed; details omitted")
                return JSONResponse({"error": {"code": "storage_unavailable", "message": "Relay persistence unavailable", "retryable": False}}, status_code=503)
            except Exception:
                LOG.error("Relay request failed; payload and credentials omitted")
                return JSONResponse({"error": {"code": "internal_error", "message": "Relay request failed", "retryable": False}}, status_code=500)
        routes.append(Route(path, endpoint, methods=methods, name=name))
    routes.append(WebSocketRoute("/v1/device/connect", relay.socket))

    @contextlib.asynccontextmanager
    async def lifespan(app):
        await asyncio.to_thread(db.migrate)
        yield
        for peer in list(relay.peers.values()):
            with contextlib.suppress(Exception):
                await peer.socket.close(code=1001, reason="Relay stopping")

    app = Starlette(routes=routes, lifespan=lifespan)
    app.state.relay = relay
    return app
