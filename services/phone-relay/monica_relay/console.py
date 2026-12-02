"""Owner console routes; session cookies are separate from RSA phone/Agent auth."""
from __future__ import annotations
import asyncio
import hashlib
import io
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
import zipfile

from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from .core import RelayError, exact, fail, now_ms, sha, strict_json

CODEX_BOT_FILES=(
    'services/codex-bot/relay_bot.py',
    'services/codex-bot/monica_codex_bot.py',
    'services/codex-bot/README.md',
    'services/visual-agent/monica_visual/__init__.py',
    'services/visual-agent/monica_visual/codex_backend.py',
    'integrations/phone-executor/scripts/phone.py',
    'integrations/phone-executor/scripts/rsa_auth.py',
    'services/phone-relay/requirements.lock',
)


class Console:
    def __init__(self,relay,config):
        self.relay,self.store,self.config=relay,relay.product,config
        parsed=urlsplit(config["public_base_url"])
        if parsed.scheme not in {"http","https"} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)*",parsed.path.rstrip("/")):
            raise ValueError("Explicit public_base_url required")
        self.origin=parsed.scheme+"://"+parsed.netloc
        self.path=parsed.path.rstrip("/") or "/"
        self.secure=config.get("console_cookie_secure",parsed.scheme=="https")
        if type(self.secure) is not bool:raise ValueError("Cookie security must be configured as boolean")
        self.web=Path(config.get("web_dir",Path(__file__).with_name("web")))
        self.password_slots=asyncio.Semaphore(2)

    async def call(self,method,*args):return await self.relay.call(method,*args)

    def cookie(self,response,token=None):
        if token:response.set_cookie("monica_session",token,max_age=43200,httponly=True,secure=self.secure,samesite="strict",path=self.path)
        else:response.delete_cookie("monica_session",path=self.path,secure=self.secure,httponly=True,samesite="strict")
        return response

    def android(self):
        path=Path(self.config.get("consumer_apk_path","/unconfigured"))
        if not path.is_file():return {"available":False,"version":self.config.get("consumer_apk_version",""),"sha256":None,"size_bytes":0}
        with path.open("rb") as stream:value=hashlib.file_digest(stream,"sha256").hexdigest()
        return {"available":True,"version":self.config.get("consumer_apk_version",""),"sha256":value,"size_bytes":path.stat().st_size}

    async def endpoint(self,request,action):
        try:
            if action=="index":
                path=self.web/"index.html"
                if not path.is_file():fail(404,"not_found","Console assets unavailable")
                return Response(path.read_bytes(),media_type="text/html",headers={"Cache-Control":"no-store"})
            if action=="static":
                name=request.path_params["asset"]
                if name not in {"app.js","app.css"}:fail(404,"not_found","Asset not found")
                path=self.web/name
                if not path.is_file():fail(404,"not_found","Asset not found")
                return Response(path.read_bytes(),media_type="application/javascript" if name.endswith(".js") else "text/css")
            if action=="android_metadata":return JSONResponse(self.android())
            if action=="android":
                path=Path(self.config.get("consumer_apk_path","/unconfigured"))
                if not path.is_file():fail(404,"not_found","Android download not available yet")
                def chunks():
                    with path.open("rb") as stream:
                        while chunk:=stream.read(65536):yield chunk
                return StreamingResponse(chunks(),media_type="application/vnd.android.package-archive",headers={"Content-Disposition":"attachment; filename=monica.apk","Content-Length":str(path.stat().st_size)})
            if action=="bootstrap":
                return JSONResponse({"product_name":"Monica 手机执行器","version":"2.0","setup_required":await self.call(self.store.setup_required),
                    "public_base_url":self.store.base_url,"transport":"plaintext-development" if self.store.base_url.startswith("http:") else "https",
                    "server_key_id":self.store.keys.key_id,"android":await asyncio.to_thread(self.android)})
            mutation=request.method not in {"GET","HEAD"}
            if mutation and request.headers.get("origin")!=self.origin:fail(403,"invalid_origin","Request origin is not allowed")
            if action in {"setup","login"}:
                self.relay.limit(request,"console-login",8)
                data=await self.read_body(request)
                async with self.password_slots:token,shape=await self.call(getattr(self.store,action),data)
                return self.cookie(JSONResponse(shape),token)
            csrf=request.headers.get("x-monica-csrf","") if mutation else None
            user=await self.call(self.store.session,request.cookies.get("monica_session"),csrf)
            if action=="session":return JSONResponse({"user":{"username":user["display_username"]},"csrf_token":user["csrf_token"]})
            if action=="logout":
                exact(await self.read_body(request),{})
                for screen in list(self.relay.remote.sessions.values()):
                    if screen.user_id==user['user_id']:await self.relay.remote.close(screen,'Owner logged out')
                with self.store.db.connect() as c:c.execute("UPDATE console_sessions SET revoked=true WHERE session_hash=%s",(user["session_hash"],))
                return self.cookie(JSONResponse({"logged_out":True}))
            if action=="password":
                data=await self.read_body(request)
                async with self.password_slots:result=await self.call(self.store.password,user,data)
                return JSONResponse(result)
            if action=="devices":return JSONResponse(await self.call(self.store.devices,user))
            if action=='managed_agents':return JSONResponse(await self.call(self.relay.managed.list,user))
            if action in {'managed_create','managed_update'}:return JSONResponse(await self.call(self.relay.managed.save,user,await self.read_body(request),request.path_params.get('agent')),status_code=201 if action=='managed_create' else 200)
            if action=='managed_enabled':
                value=await self.read_body(request);exact(value,{'enabled'})
                return JSONResponse(await self.call(self.relay.managed.set_enabled,user,request.path_params['agent'],value['enabled']))
            if action=='agent_runs':return JSONResponse(await self.call(self.relay.managed.runs,user,request.query_params))
            if action=="remote_start":return JSONResponse(await self.relay.remote.start(user,request.path_params['device'],await self.read_body(request)),status_code=201)
            if action.startswith("remote_"):
                screen=await self.relay.remote.get(user,request.path_params['remote'])
                if action=="remote_status":return JSONResponse(self.relay.remote.shape(screen))
                if action=="remote_frame":
                    if not screen.jpeg or now_ms()-screen.frame_received_ms>2000:return Response(status_code=204,headers={'X-Monica-Stream-Status':screen.status})
                    headers={'X-Monica-'+key.replace('_','-').title():str(value) for key,value in screen.frame.items()}
                    headers['X-Monica-Frame-Seq']=str(screen.frame['seq'])
                    headers['X-Monica-Captured-At']=str(screen.frame['captured_at_ms'])
                    return Response(screen.jpeg,media_type='image/jpeg',headers=headers)
                if action=="remote_renew":
                    exact(await self.read_body(request),{})
                    return JSONResponse(await self.relay.remote.renew(screen))
                if action=="remote_close":
                    await self.relay.remote.close(screen)
                    return JSONResponse({'closed':True})
                if action=="remote_input":return JSONResponse(await self.relay.remote.input(screen,await self.read_body(request)),status_code=202)
            if action=="agents":return JSONResponse(await self.call(self.store.agents,user))
            if action=="agent_policy":return JSONResponse(await self.call(self.store.agent_policy,user,request.path_params['identity'],await self.read_body(request)))
            if action in {"device_invite","agent_invite"}:return JSONResponse(await self.call(self.store.invite,user,"device" if action=="device_invite" else "agent",await self.read_body(request)))
            if action=="revoke":
                exact(await self.read_body(request),{})
                result=await self.call(self.store.revoke,user,request.path_params["identity"])
                peer=self.relay.peers.get(result.pop("device_id"))
                if peer:await peer.socket.close(code=1008,reason="Owner revoked identity")
                return JSONResponse(result)
            if action=="pause":
                value=await self.read_body(request);exact(value,{"paused"})
                return JSONResponse(await self.call(self.store.pause,user,request.path_params["device"],value["paused"]))
            if action=="capture":
                exact(await self.read_body(request),{})
                return JSONResponse(await self.call(self.store.capture,user,request.path_params["device"]),status_code=202)
            if action=="command":return JSONResponse(await self.call(self.store.command,user,request.path_params["command"]))
            if action=="logs":return JSONResponse(await self.call(self.store.logs,user,request.query_params))
            if action=="artifact":
                path=await self.call(self.store.artifact,user,request.path_params["artifact"])
                return Response(await asyncio.to_thread(path.read_bytes),media_type="image/png",headers={"Cache-Control":"private, no-store"})
            if action=="skill":return Response(await asyncio.to_thread(self.skill_zip),media_type="application/zip",headers={"Content-Disposition":"attachment; filename=phone-executor-skill.zip","Cache-Control":"private, no-store"})
            if action=='codex_bot':return Response(await asyncio.to_thread(self.codex_bot_zip),media_type='application/zip',headers={'Content-Disposition':'attachment; filename=monica-codex-bot.zip','Cache-Control':'private, no-store'})
            fail(404,"not_found","Console route not found")
        except RelayError as error:
            return JSONResponse({"error":{"code":error.code,"message":error.message,"retryable":False}},status_code=error.status,headers={"Cache-Control":"no-store"})
        except Exception:
            return JSONResponse({"error":{"code":"console_unavailable","message":"Console request could not be completed","retryable":False}},status_code=503)

    async def read_body(self,request):
        from .app import body
        return strict_json(await body(request,262144))

    def skill_zip(self):
        root=Path(self.config.get("skill_package_dir","/unconfigured"))
        if not (root/"SKILL.md").is_file():fail(404,"not_found","Skill download unavailable")
        output=io.BytesIO()
        with zipfile.ZipFile(output,"w",compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(root.rglob("*")):
                if not path.is_file() or path.is_symlink():continue
                relative=path.relative_to(root);parts=relative.parts
                allowed=(len(parts)==1 and path.name in {"SKILL.md","README.md","requirements.txt","requirements.lock"}) or (parts[0] in {"scripts","references"} and path.suffix in {".py",".json",".md",".txt"} and not any(x.startswith(".") or x=="__pycache__" for x in parts))
                if allowed:archive.writestr("phone-executor/"+relative.as_posix(),path.read_bytes())
        return output.getvalue()

    def codex_bot_zip(self):
        root=Path(self.config.get('codex_bot_source_root',Path(__file__).resolve().parents[3])).resolve()
        output=io.BytesIO();total=0
        with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_DEFLATED) as archive:
            for name in CODEX_BOT_FILES:
                relative=Path(name);path=root/relative
                if any(root.joinpath(*relative.parts[:index]).is_symlink() for index in range(1,len(relative.parts)+1)) or not path.is_file():
                    fail(404,'not_found','Codex Bot download unavailable')
                size=path.stat().st_size;total+=size
                if size>2097152 or total>8388608:fail(503,'codex_bot_unavailable','Codex Bot package exceeds its bound')
                archive.writestr('monica-codex-bot/'+name,path.read_bytes())
        return output.getvalue()

    def routes(self):
        specs=[("/","index",["GET"]),("/static/{asset}","static",["GET"]),("/download/android","android",["GET"]),("/download/android/metadata","android_metadata",["GET"])]
        specs.extend([('/api/console/devices/{device}/remote-sessions','remote_start',['POST']),('/api/console/remote-sessions/{remote}','remote_status',['GET']),('/api/console/remote-sessions/{remote}','remote_close',['DELETE']),('/api/console/remote-sessions/{remote}/frame','remote_frame',['GET']),('/api/console/remote-sessions/{remote}/renew','remote_renew',['POST']),('/api/console/remote-sessions/{remote}/input','remote_input',['POST'])])
        specs.append(('/api/console/agents/{identity}/policy','agent_policy',['PUT']))
        specs.append(('/api/console/codex-bot.zip','codex_bot',['GET']))
        specs.extend([('/api/console/managed-agents','managed_agents',['GET']),('/api/console/managed-agents','managed_create',['POST']),('/api/console/managed-agents/{agent}','managed_update',['PUT']),('/api/console/managed-agents/{agent}/enabled','managed_enabled',['POST']),('/api/console/agent-runs','agent_runs',['GET'])])
        for path,name,methods in [("bootstrap","bootstrap",["GET"]),("setup","setup",["POST"]),("login","login",["POST"]),("session","session",["GET"]),("logout","logout",["POST"]),("password","password",["POST"]),("devices","devices",["GET"]),("device-invitations","device_invite",["POST"]),("agent-invitations","agent_invite",["POST"]),("agents","agents",["GET"]),("identities/{identity}/revoke","revoke",["POST"]),("devices/{device}/pause","pause",["POST"]),("devices/{device}/capture","capture",["POST"]),("commands/{command}","command",["GET"]),("logs","logs",["GET"]),("artifacts/{artifact}","artifact",["GET"]),("skill.zip","skill",["GET"])]:
            specs.append(("/api/console/"+path,name,methods))
        routes=[]
        for path,action,methods in specs:
            async def endpoint(request,_action=action):
                response=await self.endpoint(request,_action)
                response.headers["Cache-Control"]="no-store"
                response.headers["X-Content-Type-Options"]="nosniff"
                response.headers["Referrer-Policy"]="no-referrer"
                response.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob: data:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
                return response
            routes.append(Route(path,endpoint,methods=methods))
        return routes
