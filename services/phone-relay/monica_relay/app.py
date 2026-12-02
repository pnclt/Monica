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
    def __init__(self, socket, token, hello, *, keys=None,identity=None,channel=None):
        self.socket, self.token, self.hello = socket, token, hello
        self.device = hello["device_id"]
        self.generation = hello["connection_generation"]
        self.lock = asyncio.Lock()
        self.revoked = set()
        self.leases = {}
        self.cancelled = set()
        self.keys,self.identity,self.channel=keys,identity,channel
        self.server_paused=hello.get("control_paused",False)

    async def send(self, value):
        async with self.lock:
            await self.socket.send_text(self.keys.ws(self.identity,self.channel,value) if self.keys else canonical(value))


class Relay:
    def __init__(self, database, *, enforce_tls=True,product=None):
        self.db = database
        self.enforce_tls = enforce_tls
        self.peers = {}
        self.rate = defaultdict(deque)
        self.product=product
        self.remote=None
        self.managed=None
        self.model_jobs=None

    def credential(self,request):
        if self.product:
            credential=request.scope.get("monica_credential")
            if credential is None:fail(401,"unauthenticated","Signed RSA authentication required")
            return credential
        return bearer(request.headers)

    def application_path(self,scope):
        raw=scope.get("raw_path",scope["path"].encode()).decode("ascii")
        query=scope.get("query_string",b"").decode("ascii")
        return raw+("?"+query if query else "")

    def rsa_header(self,headers):
        value=headers.get("authorization","")
        if not value.startswith("MonicaRSA ") or len(value)>32768:fail(401,"unauthenticated","Signed RSA authentication required")
        return value[10:]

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
        return JSONResponse(await self.call(self.db.devices, self.credential(request)))

    async def capabilities(self, request):
        return JSONResponse(await self.call(self.db.capabilities, self.credential(request), request.path_params["device"]))

    async def agent_profile(self,request):
        if not self.product:fail(404,'not_found','Product profile unavailable')
        return JSONResponse(await self.call(self.product.profile,self.credential(request)))

    async def bot_next(self,request):
        if not self.model_jobs:fail(404,'not_found','Product Bot interface unavailable')
        return JSONResponse(await self.call(self.model_jobs.next,self.credential(request),strict_json(await body(request))))

    async def bot_result(self,request):
        if not self.model_jobs:fail(404,'not_found','Product Bot interface unavailable')
        return JSONResponse(await self.call(self.model_jobs.result,self.credential(request),request.path_params['job'],strict_json(await body(request))))

    async def bot_status(self,request):
        if not self.model_jobs:fail(404,'not_found','Product Bot interface unavailable')
        return JSONResponse(await self.call(self.model_jobs.status,self.credential(request)))

    async def acquire(self, request):
        return JSONResponse(await self.call(self.db.acquire, self.credential(request), request.path_params["device"], strict_json(await body(request))), status_code=201)

    async def renew(self, request):
        lease = await self.call(self.db.renew, self.credential(request), request.path_params["device"], request.path_params["lease"], strict_json(await body(request)))
        peer = self.peers.get(request.path_params["device"])
        if peer:
            with contextlib.suppress(Exception):
                await peer.send({"type": "lease_updated", "protocol": PROTOCOL, "lease": lease})
        return JSONResponse(lease)

    async def release(self, request):
        result = await self.call(self.db.release, self.credential(request), request.path_params["device"], request.path_params["lease"])
        peer = self.peers.get(request.path_params["device"])
        if peer:
            with contextlib.suppress(Exception):
                await peer.send({"type": "lease_revoked", "protocol": PROTOCOL, "session_id": result["session_id"], "fence": result["fence"], "reason": "Lease released"})
        return JSONResponse(result)

    async def submit(self, request):
        return JSONResponse(await self.call(self.db.submit, self.credential(request), request.path_params["device"], strict_json(await body(request))), status_code=202)

    async def result(self, request):
        return JSONResponse(await self.call(self.db.get_command, self.credential(request), request.path_params["device"], request.path_params["command"]))

    async def cancel(self, request):
        exact(strict_json(await body(request)), {})
        result = await self.call(self.db.cancel, self.credential(request), request.path_params["device"], request.path_params["command"])
        peer = self.peers.get(request.path_params["device"])
        if peer:
            with contextlib.suppress(Exception):
                await peer.send({"type": "cancel", "protocol": PROTOCOL, "command_id": request.path_params["command"]})
        return JSONResponse(result)

    async def events(self, request):
        return JSONResponse(await self.call(self.db.events, self.credential(request), request.path_params["device"], request.query_params.get("after", "")))

    async def upload(self, request):
        token = self.credential(request)
        await self.call(self.db.authenticate, token, "device_access")
        if self.product:
            fields={"frame_id","frame_sha256","package"}
            if set(request.query_params)!=fields or any(len(request.query_params.getlist(key))!=1 for key in fields):
                fail(422,"invalid_request","Signed artifact query metadata required")
            if any(key in request.headers for key in ("x-frame-id","x-frame-sha256","x-artifact-package")):
                fail(422,"invalid_request","Unsigned artifact metadata headers are not accepted")
            frame,expected,package=(request.query_params[key] for key in ("frame_id","frame_sha256","package"))
        else:
            frame,expected,package=(request.headers.get(key) for key in ("x-frame-id","x-frame-sha256","x-artifact-package"))
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "image/png":
            fail(422, "invalid_artifact", "PNG upload required")
        data = await body(request, 33554432)
        return JSONResponse(await self.call(self.db.put_artifact, token, frame, expected, package, data), status_code=201)

    async def download(self, request):
        path = await self.call(self.db.get_artifact, self.credential(request), request.path_params["device"], request.path_params["artifact"])
        # Intentionally no StaticFiles, FileResponse or Range parsing. Bound bytes and authenticated ownership.
        data = await asyncio.to_thread(path.read_bytes)
        return Response(data, media_type="image/png", headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})

    async def poll(self, peer):
        try:
            while True:
                d = await self.call(self.db.connection_live, peer.token, peer.generation)
                if peer.keys and d["control_paused"]!=peer.server_paused:
                    peer.server_paused=d["control_paused"]
                    await peer.send({"type":"control_policy","protocol":PROTOCOL,"control_paused":peer.server_paused})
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
        verified={};identity=None;claims=None
        try:
            self.transport(ws.scope)
            if self.product:
                token,identity,claims=await self.call(self.product.authenticate,self.rsa_header(ws.headers),"GET",self.application_path(ws.scope),b"",lambda aud,jti:verified.update(aud=aud,jti=jti))
            else:token = bearer(ws.headers)
            actor, hello = await self.call(self.db.connect_device, token)
            if self.product:
                live=await self.call(self.db.connection_live,token,hello["connection_generation"])
                hello["control_paused"]=live["control_paused"]
            headers=[]
            if self.product:headers=[(b"x-monica-response",self.product.keys.response(identity["identity_id"],claims["jti"],101,b"").encode())]
            await ws.accept(headers=headers)
            peer = Peer(ws, token, hello,keys=self.product.keys if self.product else None,identity=identity["identity_id"] if identity else None,channel=claims["jti"] if claims else None)
            if self.product:
                from .auth_v2 import ChannelReplay
                replay=ChannelReplay()
            old = self.peers.get(peer.device)
            self.peers[peer.device] = peer
            if old:
                with contextlib.suppress(Exception):
                    await old.socket.close(code=1008, reason="A newer device connection exists")
            await peer.send(hello)
            task = asyncio.create_task(self.poll(peer))
            while True:
                text = await asyncio.wait_for(ws.receive_text(), timeout=75)
                if self.product:
                    from .auth_v2 import verify,public_key,WS
                    signed=verify(text,public_key(identity["public_key"]),"monica-ws+jwt",identity["identity_id"],WS,issuer=identity["identity_id"],audience=self.product.keys.key_id)
                    if signed["channel_id"]!=peer.channel:fail(401,"invalid_signature","Wrong WebSocket channel")
                    replay.consume(signed);value=signed["data"]
                    if len(canonical(value).encode())>1048576:fail(422,"invalid_request","Decoded WebSocket message too large")
                else:value = strict_json(text, 1048576)
                if not isinstance(value, dict):
                    fail(422, "invalid_request", "Expected WebSocket object")
                kind = value.get("type")
                if kind not in {"events","screen_frame"} and len(canonical(value).encode()) > 262144:
                    fail(422, "invalid_request", "Control frame exceeds limit")
                if kind == "capabilities":
                    await self.call(self.db.set_capabilities, token, peer.generation, value)
                elif kind == "receipt":
                    await self.call(self.db.put_receipt, token, peer.generation, value)
                elif kind == "events":
                    await peer.send(await self.call(self.db.put_events, token, peer.generation, value))
                elif kind in {"screen_frame","screen_status"} and self.product and self.remote:
                    await self.remote.receive(peer,value)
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
                    response=JSONResponse({"error": {"code": error.code, "message": error.message, "retryable": False}},status_code=error.status)
                    if self.product and verified:response.headers["X-Monica-Response"]=self.product.keys.response(verified["aud"],verified["jti"],response.status_code,response.body)
                    await ws.send_denial_response(response)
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
                if self.remote:
                    for screen in list(self.remote.sessions.values()):
                        if screen.device==peer.device and screen.generation==peer.generation:
                            with contextlib.suppress(Exception):await self.remote.close(screen,"Phone disconnected")


def create_app(database_url, artifacts_dir, *, enforce_tls=True, product_config=None):
    from pathlib import Path
    db = Database(database_url, Path(artifacts_dir))
    product=None
    if product_config and product_config.get("product_mode"):
        from .auth_v2 import ProductKeys
        from .product_db import ProductStore
        product=ProductStore(db,ProductKeys(product_config["product_private_dir"]),product_config["public_base_url"].rstrip("/"))
    relay = Relay(db, enforce_tls=enforce_tls,product=product)
    if product:
        from .remote import RemoteScreens
        relay.remote=RemoteScreens(relay)
        from .model_jobs import ModelJobs
        relay.model_jobs=ModelJobs(relay,product_config)
        from .managed_agents import ManagedAgents
        relay.managed=ManagedAgents(relay,product_config)
    specs = [
        ("/health", "health", ["GET"]),
        ("/v1/enrollment/claim", "claim", ["POST"]),
        ("/v1/device/token", "token", ["POST"]),
        ("/v1/device/artifacts", "upload", ["POST"]),
        ("/v1/devices", "devices", ["GET"]),
        ("/v2/agent/profile", "agent_profile", ["GET"]),
        ('/v2/agent/bot/next','bot_next',['POST']),
        ('/v2/agent/bot/status','bot_status',['GET']),
        ('/v2/agent/bot/jobs/{job}/result','bot_result',['POST']),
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
            verified={}
            try:
                relay.transport(request.scope)
                if product and _name!="health":
                    if _name in {"claim","token"}:fail(403,"legacy_disabled","Legacy credentials are disabled in product mode")
                    raw=await body(request,33554432);request._body=raw
                    token,_,_=await relay.call(product.authenticate,relay.rsa_header(request.headers),request.method,relay.application_path(request.scope),raw,lambda aud,jti:verified.update(aud=aud,jti=jti))
                    request.scope["monica_credential"]=token
                response=await getattr(relay, _name)(request)
            except RelayError as error:
                response=JSONResponse({"error": {"code": error.code, "message": error.message, "retryable": False}}, status_code=error.status)
            except (psycopg.Error, OSError):
                LOG.error("Relay persistence/IO operation failed; details omitted")
                response=JSONResponse({"error": {"code": "storage_unavailable", "message": "Relay persistence unavailable", "retryable": False}}, status_code=503)
            except Exception:
                LOG.error("Relay request failed; payload and credentials omitted")
                response=JSONResponse({"error": {"code": "internal_error", "message": "Relay request failed", "retryable": False}}, status_code=500)
            if product and verified:response.headers["X-Monica-Response"]=product.keys.response(verified["aud"],verified["jti"],response.status_code,response.body)
            return response
        routes.append(Route(path, endpoint, methods=methods, name=name))
    routes.append(WebSocketRoute("/v1/device/connect", relay.socket))
    if product:
        async def identity(request):return JSONResponse(product.keys.identity(),headers={"Cache-Control":"no-store"})
        async def register(request):
            verified={}
            try:
                relay.limit(request,"rsa-register",15)
                result=await relay.call(product.register,strict_json(await body(request,32768)),lambda aud,jti:verified.update(aud=aud,jti=jti))
                response=JSONResponse(result)
            except RelayError as error:response=JSONResponse({"error":{"code":error.code,"message":error.message,"retryable":False}},status_code=error.status)
            except Exception:response=JSONResponse({"error":{"code":"registration_failed","message":"Registration could not be completed","retryable":False}},status_code=503)
            if verified:response.headers["X-Monica-Response"]=product.keys.response(verified["aud"],verified["jti"],response.status_code,response.body)
            return response
        routes.extend([Route("/v2/identity",identity,methods=["GET"]),Route("/v2/register",register,methods=["POST"])])
        from .console import Console
        routes.extend(Console(relay,product_config).routes())

    @contextlib.asynccontextmanager
    async def lifespan(app):
        await asyncio.to_thread(db.migrate)
        if relay.managed:relay.managed.start()
        yield
        if relay.managed:await relay.managed.stop()
        if relay.remote:
            for screen in list(relay.remote.sessions.values()):
                with contextlib.suppress(Exception):await relay.remote.close(screen,'Relay shutting down')
        for peer in list(relay.peers.values()):
            with contextlib.suppress(Exception):
                await peer.socket.close(code=1001, reason="Relay stopping")

    app = Starlette(routes=routes, lifespan=lifespan)
    app.state.relay = relay
    return app
