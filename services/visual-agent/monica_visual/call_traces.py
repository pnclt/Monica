"""Persistent public-stage call inspection; never stores authentication headers or hidden reasoning."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from PIL import Image


class CallTraces:
    def __init__(self, root: Path):
        self.root=root.resolve()
        self.assets=self.root/"trace-assets"
        self.assets.mkdir(parents=True,exist_ok=True)
        self.database=self.root/"calls.sqlite"
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS calls (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, model TEXT NOT NULL, backend TEXT NOT NULL,
                    task_id TEXT, context TEXT NOT NULL, status TEXT NOT NULL, created_ms INTEGER NOT NULL,
                    updated_ms INTEGER NOT NULL, elapsed_ms REAL, request TEXT NOT NULL,
                    response TEXT, error TEXT, http_status INTEGER, preview TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS call_events (
                    seq INTEGER PRIMARY KEY, call_id TEXT NOT NULL, at_ms INTEGER NOT NULL,
                    elapsed_ms REAL NOT NULL, stage TEXT NOT NULL, detail TEXT NOT NULL);
            """)
            db.execute("UPDATE calls SET status='interrupted',error='Service stopped before a terminal result was recorded',updated_ms=? WHERE status IN ('received','waiting','running')",(self.now(),))

    @staticmethod
    def now():
        return time.time_ns()//1000000

    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.database,timeout=10)
        db.row_factory=sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def asset(self,data: bytes):
        if len(data)>8*1024*1024:
            raise ValueError("Image exceeds trace attachment limit")
        with Image.open(io.BytesIO(data)) as source:
            if source.format!="PNG" or source.width*source.height>32000000:
                raise ValueError("Invalid trace PNG")
            width,height=source.size
            source.verify()
        digest=hashlib.sha256(data).hexdigest()
        path=self.assets/(digest+".png")
        if not path.exists():
            # Content-addressed immutable bytes; independent calls can safely converge on one asset.
            temporary=self.assets/(".writing-"+uuid.uuid4().hex)
            try:
                temporary.write_bytes(data)
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
        return {"url":"/ui/api/assets/"+digest,"sha256":digest,"width":width,"height":height,"bytes":len(data)}

    def clean(self,value,depth=0):
        if depth>20:
            return "[nesting limit]"
        if isinstance(value,dict):
            if isinstance(value.get("url"),str) and value["url"].startswith("data:image/"):
                try:
                    prefix,data=value["url"].split(",",1)
                    if prefix!="data:image/png;base64":
                        raise ValueError()
                    return {**self.asset(base64.b64decode(data,validate=True)),"detail":value.get("detail","auto")}
                except (ValueError,OSError,Image.DecompressionBombError):
                    return {"url":None,"error":"Invalid inline image"}
            return {key:("[redacted]" if str(key).lower() in {"api_key","authorization","access_token","password","client_secret"}
                         else self.clean(item,depth+1)) for key,item in value.items()}
        if isinstance(value,list):
            return [self.clean(item,depth+1) for item in value[:250]]
        return value

    def exists(self,identity):
        with self.connect() as db:
            return db.execute("SELECT 1 FROM calls WHERE id=?",(identity,)).fetchone() is not None

    def begin(self,*,kind,model,backend,request,context=None,identity=None,status="received"):
        identity=identity or uuid.uuid4().hex
        cleaned=self.clean(request)
        preview=""
        messages=cleaned.get("messages",[]) if isinstance(cleaned,dict) else []
        for message in reversed(messages if isinstance(messages,list) else []):
            if isinstance(message,dict) and message.get("role")=="user":
                content=message.get("content","")
                preview=content if isinstance(content,str) else " ".join(str(p.get("text","")) for p in content if isinstance(p,dict)) if isinstance(content,list) else ""
                break
        context={key:str(value)[:300] for key,value in (context or {}).items() if key in {"task_id","conversation","session_id","turn_id","source"} and value is not None}
        now=self.now()
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO calls VALUES (?,?,?,?,?,?,?,?,?,NULL,?,NULL,NULL,NULL,?)",
                (identity,kind,str(model),backend,context.get("task_id"),json.dumps(context,ensure_ascii=False),status,now,now,json.dumps(cleaned,ensure_ascii=False),preview[:200]))
            created=db.execute("SELECT created_ms FROM calls WHERE id=?",(identity,)).fetchone()[0]
        call=TracedCall(self,identity,created)
        return call

    def listing(self,limit=100,task_id=None):
        with self.connect() as db:
            fields="id,kind,model,backend,context,status,created_ms,updated_ms,elapsed_ms,error,http_status,preview"
            if task_id is None:
                rows=db.execute("SELECT "+fields+" FROM calls ORDER BY created_ms DESC,rowid DESC LIMIT ?",(limit,)).fetchall()
            else:
                rows=db.execute("SELECT "+fields+" FROM calls WHERE task_id=? ORDER BY created_ms DESC,rowid DESC LIMIT ?",(task_id,limit)).fetchall()
            counts=dict(db.execute("SELECT status,count(*) FROM calls GROUP BY status"))
        return {"calls":[{**dict(row),"context":json.loads(row["context"])} for row in rows],"counts":counts}

    def get(self,identity):
        with self.connect() as db:
            row=db.execute("SELECT * FROM calls WHERE id=?",(identity,)).fetchone()
            if not row:
                return None
            events=db.execute("SELECT at_ms,elapsed_ms,stage,detail FROM call_events WHERE call_id=? ORDER BY seq",(identity,)).fetchall()
        result=dict(row)
        for key in ("request","response","context"):
            result[key]=json.loads(result[key]) if result[key] is not None else None
        result["events"]=[{**dict(event),"detail":json.loads(event["detail"])} for event in events]
        return result


class TracedCall:
    def __init__(self,store,identity,created_ms):
        self.store,self.id=store,identity
        self.started=time.perf_counter()-max(0,(store.now()-created_ms)/1000)

    def event(self,stage,detail=None,status=None):
        now=self.store.now()
        elapsed=(time.perf_counter()-self.started)*1000
        with self.store.connect() as db:
            db.execute("INSERT INTO call_events(call_id,at_ms,elapsed_ms,stage,detail) VALUES (?,?,?,?,?)",
                (self.id,now,elapsed,stage,json.dumps(self.store.clean(detail or {}),ensure_ascii=False)))
            if status:
                db.execute("UPDATE calls SET status=?,updated_ms=?,elapsed_ms=? WHERE id=?",(status,now,elapsed,self.id))
            else:
                db.execute("UPDATE calls SET updated_ms=?,elapsed_ms=? WHERE id=?",(now,elapsed,self.id))

    def set_request(self,request):
        with self.store.connect() as db:
            db.execute("UPDATE calls SET request=? WHERE id=?",(json.dumps(self.store.clean(request),ensure_ascii=False),self.id))

    def finish(self,response=None,error=None,http_status=200):
        status="failed" if error else "completed"
        now=self.store.now()
        elapsed=(time.perf_counter()-self.started)*1000
        detail={"http_status":http_status,**({"error":str(error)} if error else {})}
        cleaned=json.dumps(self.store.clean(response),ensure_ascii=False) if response is not None else None
        with self.store.connect() as db:
            db.execute("UPDATE calls SET status=?,updated_ms=?,elapsed_ms=?,response=?,error=?,http_status=? WHERE id=?",
                (status,now,elapsed,cleaned,str(error) if error else None,http_status,self.id))
            db.execute("INSERT INTO call_events(call_id,at_ms,elapsed_ms,stage,detail) VALUES (?,?,?,?,?)",
                (self.id,now,elapsed,status,json.dumps(detail,ensure_ascii=False)))
