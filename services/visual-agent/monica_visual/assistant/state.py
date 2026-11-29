from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
import time as clock_time
from contextlib import contextmanager
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")


def next_due(days, clock, after: datetime):
    local = after.astimezone(SHANGHAI)
    hour, minute = map(int,clock.split(":"))
    for offset in range(8):
        date = local.date()+timedelta(days=offset)
        candidate = datetime.combine(date,time(hour,minute),SHANGHAI)
        if date.weekday() in days and candidate>local:
            return candidate
    raise ValueError("No weekly occurrence")


class State:
    def __init__(self, root: Path, *, recover=False):
        self.root = root.resolve()
        self.root.mkdir(parents=True,exist_ok=True)
        self.path = self.root/"assistant.sqlite"
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS incoming(id TEXT PRIMARY KEY, event TEXT NOT NULL, status TEXT NOT NULL,
                    error TEXT, created_ms INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, conversation TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, conversation TEXT NOT NULL, days TEXT NOT NULL, clock TEXT NOT NULL,
                    title TEXT NOT NULL, example TEXT NOT NULL, enabled INTEGER NOT NULL, next_ms INTEGER NOT NULL, source TEXT UNIQUE);
                CREATE TABLE IF NOT EXISTS occurrences(id TEXT PRIMARY KEY, job_id TEXT NOT NULL, due_ms INTEGER NOT NULL,
                    status TEXT NOT NULL, result TEXT, UNIQUE(job_id,due_ms));
                CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS task_events(id INTEGER PRIMARY KEY,task_id TEXT NOT NULL,
                    at_ms INTEGER NOT NULL,stage TEXT NOT NULL,detail TEXT NOT NULL);
            """)
            columns={row[1] for row in db.execute("PRAGMA table_info(jobs)")}
            if "kind" not in columns:
                db.execute("ALTER TABLE jobs ADD COLUMN kind TEXT NOT NULL DEFAULT 'weekly'")
            if recover:
                db.execute("UPDATE incoming SET status='uncertain',error='process interrupted; inspect before replay' WHERE status='running'")
                db.execute("UPDATE occurrences SET status='uncertain' WHERE status='running'")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path,timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def meta(self,key,value=None):
        with self.connect() as db:
            if value is not None:
                db.execute("INSERT INTO meta VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(key,json.dumps(value,ensure_ascii=False)))
                return value
            row = db.execute("SELECT value FROM meta WHERE key=?",(key,)).fetchone()
            return json.loads(row[0]) if row else None

    def ingest(self,event):
        raw = json.dumps(event,sort_keys=True,ensure_ascii=False)
        identity = event["id"]
        with self.connect() as db:
            # A chat may produce both a notification and an on-screen delta. Deduplicate across sources only.
            recent=db.execute("SELECT event FROM incoming WHERE created_ms>=?",(event["received_at_ms"]-30000,)).fetchall()
            for row in recent:
                other=json.loads(row[0])
                if (other["source"]!=event["source"] and other["conversation"]==event["conversation"]
                        and "".join(other["text"].split())=="".join(event["text"].split())):
                    return False
            db.execute("INSERT OR IGNORE INTO incoming VALUES (?,?,'pending',NULL,?)",(identity,raw,event["received_at_ms"]))
            return db.execute("SELECT changes()").fetchone()[0] == 1

    def claim(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM incoming WHERE status='pending' ORDER BY created_ms,rowid LIMIT 1").fetchone()
            if not row:
                return None
            db.execute("UPDATE incoming SET status='running' WHERE id=?",(row["id"],))
            return json.loads(row["event"])

    def finish(self,identity,status="completed",error=None):
        with self.connect() as db:
            db.execute("UPDATE incoming SET status=?,error=? WHERE id=?",(status,error,identity))

    def append(self,conversation,role,content):
        with self.connect() as db:
            db.execute("INSERT INTO history(conversation,role,content) VALUES (?,?,?)",(conversation,role,content))

    def trace(self,identity,stage,detail=None):
        with self.connect() as db:
            db.execute("INSERT INTO task_events(task_id,at_ms,stage,detail) VALUES (?,?,?,?)",
                (identity,clock_time.time_ns()//1000000,stage,json.dumps(detail or {},ensure_ascii=False)))

    def history(self,conversation):
        with self.connect() as db:
            rows = db.execute("SELECT role,content FROM history WHERE conversation=? ORDER BY id",(conversation,)).fetchall()
            return [dict(row) for row in rows]

    def schedule(self,conversation,days,clock,title,example,source,now=None):
        if not isinstance(days,list) or not days or any(type(day)is not int or not 0<=day<=6 for day in days):
            raise ValueError("days must contain weekday integers 0=Monday through 6=Sunday")
        if not isinstance(clock,str) or not __import__('re').fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",clock):
            raise ValueError("time must be HH:MM in Asia/Shanghai")
        if any(not isinstance(v,str) or not 1<=len(v)<=1000 for v in (title,example)):
            raise ValueError("Chain title/example must contain 1 to 1000 characters")
        days = sorted(set(days))
        due = next_due(days,clock,now or datetime.now(SHANGHAI))
        identity = uuid.uuid4().hex
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO jobs (id,conversation,days,clock,title,example,enabled,next_ms,source,kind) VALUES (?,?,?,?,?,?,1,?,?,'weekly')",(identity,conversation,json.dumps(days),clock,title,example,int(due.timestamp()*1000),source))
            return dict(db.execute("SELECT * FROM jobs WHERE source=?",(source,)).fetchone())

    def schedule_once(self,conversation,at,title,example,source,now=None):
        if not isinstance(at,datetime) or at.tzinfo is None or at.utcoffset() is None:
            raise ValueError("One-time execution requires a date, time and explicit timezone")
        local=at.astimezone(SHANGHAI)
        if local <= (now or datetime.now(SHANGHAI)):
            raise ValueError("One-time execution must be in the future")
        if any(not isinstance(v,str) or not 1<=len(v)<=1000 for v in (title,example)):
            raise ValueError("Chain title/example must contain 1 to 1000 characters")
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO jobs (id,conversation,days,clock,title,example,enabled,next_ms,source,kind) VALUES (?,?,'[]',?,?,?,1,?,?,'once')",
                (uuid.uuid4().hex,conversation,local.strftime('%H:%M'),title,example,int(local.timestamp()*1000),source))
            return dict(db.execute("SELECT * FROM jobs WHERE source=?",(source,)).fetchone())

    def jobs(self,conversation):
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM jobs WHERE conversation=? AND enabled=1 ORDER BY next_ms",(conversation,))]

    def cancel(self,conversation,identity):
        with self.connect() as db:
            db.execute("UPDATE jobs SET enabled=0 WHERE conversation=? AND id=? AND enabled=1",(conversation,identity))
            return db.execute("SELECT changes()").fetchone()[0] == 1

    def due(self,now=None):
        now = now or datetime.now(SHANGHAI)
        epoch = int(now.timestamp()*1000)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE enabled=1 AND next_ms<=? ORDER BY next_ms LIMIT 1",(epoch,)).fetchone()
            if not row:
                return None
            job = dict(row)
            identity = hashlib.sha256((job["id"]+":"+str(job["next_ms"])).encode()).hexdigest()
            missed = epoch-job["next_ms"]>3600000
            db.execute("INSERT OR IGNORE INTO occurrences VALUES (?,?,?, ?,NULL)",(identity,job["id"],job["next_ms"],"missed" if missed else "running"))
            inserted = db.execute("SELECT changes()").fetchone()[0] == 1
            if job["kind"]=="once":
                db.execute("UPDATE jobs SET enabled=0 WHERE id=?",(job["id"],))
            else:
                next_time = next_due(json.loads(job["days"]),job["clock"],now)
                db.execute("UPDATE jobs SET next_ms=? WHERE id=?",(int(next_time.timestamp()*1000),job["id"]))
            if not inserted or missed:
                return None
            return {**job,"occurrence_id":identity}

    def occurrence_result(self,identity,status,result):
        with self.connect() as db:
            db.execute("UPDATE occurrences SET status=?,result=? WHERE id=?",(status,json.dumps(result,ensure_ascii=False),identity))
