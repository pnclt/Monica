"""Same-origin, read-only localhost inspector. It never grants API write access."""
from __future__ import annotations

import json
import re
import secrets
import sqlite3
from http.cookies import SimpleCookie
from importlib.resources import files
from pathlib import Path
from urllib.parse import parse_qs,urlsplit

from .dialogue_store import SessionError


class Inspector:
    def __init__(self,service,assistant_root: Path | None = None):
        self.service=service
        self.cookie=secrets.token_urlsafe(32)
        self.assistant_root=assistant_root.resolve() if assistant_root else None

    def gate(self,handler,authenticated=True):
        expected="127.0.0.1:"+str(handler.server.server_address[1])
        origin=handler.headers.get("Origin")
        navigation=(not authenticated and handler.headers.get("Sec-Fetch-Mode")=="navigate"
                    and handler.headers.get("Sec-Fetch-Dest")=="document")
        if (handler.headers.get("Host")!=expected or (origin and origin!="http://"+expected)
                or (handler.headers.get("Sec-Fetch-Site") not in {None,"none","same-origin"} and not navigation)):
            raise SessionError("The inspector is available only through its own loopback origin",403)
        if authenticated:
            jar=SimpleCookie()
            try:
                jar.load(handler.headers.get("Cookie",""))
            except Exception:
                raise SessionError("Invalid viewer cookie",401) from None
            value=jar.get("monica_viewer")
            if value is None or not secrets.compare_digest(value.value.encode("utf8"),self.cookie.encode("utf8")):
                raise SessionError("Open the local inspector homepage first",401)

    @staticmethod
    def send(handler,data,mime,cookie=None):
        handler.send_response(200)
        handler.send_header("Content-Type",mime)
        handler.send_header("Content-Length",str(len(data)))
        handler.send_header("Cache-Control","no-store")
        handler.send_header("X-Content-Type-Options","nosniff")
        handler.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        if cookie:
            handler.send_header("Set-Cookie","monica_viewer="+cookie+"; Path=/ui; HttpOnly; SameSite=Strict; Max-Age=43200")
        handler.end_headers()
        handler.wfile.write(data)

    def handle(self,handler,method,path):
        if method!="GET":
            return False
        if path in {"/","/ui","/ui/"}:
            self.gate(handler,False)
            self.send(handler,files("monica_visual").joinpath("ui/index.html").read_bytes(),"text/html; charset=utf-8",self.cookie)
            return True
        static={"/ui/static/dashboard.css":("dashboard.css","text/css; charset=utf-8"),
                "/ui/static/dashboard.js":("dashboard.js","text/javascript; charset=utf-8")}
        if path in static:
            self.gate(handler,False)
            name,mime=static[path]
            self.send(handler,files("monica_visual").joinpath("ui/"+name).read_bytes(),mime)
            return True
        if not path.startswith("/ui/api/"):
            return False
        self.gate(handler)
        traces=self.service.traces
        if path=="/ui/api/calls":
            value=traces.listing()
            value["service"]={"backend":self.service.backend.config.backend,"model":self.service.backend.config.model,
                              "pid":__import__('os').getpid(),"boot_id":self.service.boot_id}
            handler._send(200,value)
            return True
        if re.fullmatch(r"/ui/api/calls/[a-f0-9]{32}",path):
            value=traces.get(path.rsplit("/",1)[1])
            if value is None:
                raise SessionError("Call not found",404)
            handler._send(200,value)
            return True
        if re.fullmatch(r"/ui/api/assets/[a-f0-9]{64}",path):
            asset=traces.assets/(path.rsplit("/",1)[1]+".png")
            if not asset.is_file():
                raise SessionError("Trace image not found",404)
            self.send(handler,asset.read_bytes(),"image/png")
            return True
        if path=="/ui/api/assistant":
            handler._send(200,self.assistant_snapshot())
            return True
        if re.fullmatch(r"/ui/api/tasks/[A-Za-z0-9_-]{1,200}",path):
            handler._send(200,self.task_detail(path.rsplit("/",1)[1]))
            return True
        raise SessionError("Inspector route not found",404)

    def assistant_connect(self):
        if self.assistant_root is None or not (self.assistant_root/"assistant.sqlite").is_file():
            return None
        db=sqlite3.connect(self.assistant_root/"assistant.sqlite",timeout=3)
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        return db

    def assistant_snapshot(self):
        db=self.assistant_connect()
        if db is None:
            return {"available":False,"incoming":[],"jobs":[],"occurrences":[]}
        try:
            incoming=[{**dict(row),"event":json.loads(row["event"])} for row in db.execute("SELECT * FROM incoming ORDER BY rowid DESC LIMIT 60")]
            jobs=[{**dict(row),"days":json.loads(row["days"])} for row in db.execute("SELECT * FROM jobs ORDER BY next_ms DESC LIMIT 60")]
            occurrences=[{**dict(row),"result":json.loads(row["result"]) if row["result"] else None} for row in db.execute("SELECT o.*,j.conversation,j.title FROM occurrences o JOIN jobs j ON j.id=o.job_id ORDER BY o.due_ms DESC LIMIT 60")]
            counts=dict(db.execute("SELECT status,count(*) FROM incoming GROUP BY status"))
            has_events=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='task_events'").fetchone()
            versions={row["task_id"]:row["version"] for row in db.execute("SELECT task_id,max(id) AS version FROM task_events GROUP BY task_id")} if has_events else {}
            for row in incoming+occurrences:
                row["trace_version"]=versions.get(row["id"],0)
        finally:
            db.close()
        from .assistant.cli import status
        return {"available":True,"runtime":status(self.assistant_root),"incoming":incoming,"jobs":jobs,
                "occurrences":occurrences,"counts":counts}

    def enrich(self,value):
        if isinstance(value,list):
            return [self.enrich(v) for v in value]
        if not isinstance(value,dict):
            return value
        result={key:self.enrich(item) for key,item in value.items()}
        if isinstance(value.get("frame"),str) and self.assistant_root:
            try:
                path=Path(value["frame"]).resolve()
                if path.is_relative_to(self.assistant_root/"frames") and path.suffix.lower()==".png" and path.is_file():
                    result["frame_asset"]=self.service.traces.asset(path.read_bytes())
            except (OSError,ValueError):
                pass
        return result

    def task_detail(self,identity):
        db=self.assistant_connect()
        if db is None:
            raise SessionError("Assistant data is not configured",404)
        try:
            row=db.execute("SELECT * FROM incoming WHERE id=?",(identity,)).fetchone()
            if row:
                task={**dict(row),"kind":"incoming","event":json.loads(row["event"])}
            else:
                row=db.execute("SELECT o.*,j.conversation,j.title FROM occurrences o JOIN jobs j ON j.id=o.job_id WHERE o.id=?",(identity,)).fetchone()
                if not row:
                    raise SessionError("Task not found",404)
                task={**dict(row),"kind":"scheduled","result":json.loads(row["result"]) if row["result"] else None}
            exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='task_events'").fetchone()
            events=[{**dict(row),"detail":json.loads(row["detail"])} for row in db.execute("SELECT * FROM task_events WHERE task_id=? ORDER BY id",(identity,))] if exists else []
        finally:
            db.close()
        return {"task":self.enrich(task),"events":self.enrich(events),"model_calls":self.service.traces.listing(task_id=identity)["calls"]}
