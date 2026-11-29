from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path


DEFAULT_CONFIG = Path("artifacts/assistant/config.json")


def add_commands(commands):
    for command in ("assistant-run","assistant-start","assistant-stop","assistant-status"):
        parser = commands.add_parser(command,help="Notification-triggered WeChat assistant: "+command)
        parser.add_argument("--config",type=Path,default=DEFAULT_CONFIG)


def status(root):
    path = root/"assistant.sqlite"
    if not path.exists():
        return {"status":"not_started"}
    db = sqlite3.connect(path)
    try:
        meta = {key:json.loads(value) for key,value in db.execute("SELECT key,value FROM meta")}
        counts = dict(db.execute("SELECT status,count(*) FROM incoming GROUP BY status"))
        jobs = db.execute("SELECT count(*) FROM jobs WHERE enabled=1").fetchone()[0]
    finally:
        db.close()
    alive = False
    pid = meta.get("pid")
    if pid:
        if os.name=="nt":
            import ctypes
            handle=ctypes.windll.kernel32.OpenProcess(0x1000,False,pid)
            if handle:
                code=ctypes.c_ulong()
                alive=bool(ctypes.windll.kernel32.GetExitCodeProcess(handle,ctypes.byref(code))) and code.value==259
                ctypes.windll.kernel32.CloseHandle(handle)
        else:
            try:
                os.kill(pid,0)
                alive=True
            except OSError:
                pass
    return {"status":("stopping" if meta.get("stop_requested") else "running") if alive else "stopped","pid":pid,"heartbeat_ms":meta.get("heartbeat_ms"),
            "incoming":counts,"enabled_jobs":jobs}


def execute(args):
    from .runtime import Assistant,load_config
    config_path=args.config.resolve()
    config=load_config(config_path)
    root=Path(config["state_dir"]).resolve()
    root.mkdir(parents=True,exist_ok=True)
    if args.command=="assistant-status":
        return status(root)
    if args.command=="assistant-stop":
        db=sqlite3.connect(root/"assistant.sqlite")
        try:
            db.execute("INSERT INTO meta VALUES ('stop_requested','true') ON CONFLICT(key) DO UPDATE SET value='true'")
            db.commit()
        finally:
            db.close()
        return {"status":"stop_requested"}
    if args.command=="assistant-start":
        existing=status(root)
        deadline=time.monotonic()+20
        while existing["status"]=="stopping" and time.monotonic()<deadline:
            time.sleep(.2)
            existing=status(root)
        if existing["status"]=="stopping":
            raise RuntimeError("Existing assistant is still draining its current task; inspect before starting another process")
        if existing["status"]=="running":
            return existing
        flags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0
        with (root/"stdout.log").open("ab") as out,(root/"stderr.log").open("ab") as err:
            process=subprocess.Popen([sys.executable,"-m","monica_visual","assistant-run","--config",str(config_path)],
                stdin=subprocess.DEVNULL,stdout=out,stderr=err,creationflags=flags,start_new_session=os.name!="nt")
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            if process.poll() is not None:
                raise RuntimeError("Assistant process exited; inspect "+str(root/"stderr.log"))
            current=status(root)
            if current["status"]=="running" and time.time()*1000-current.get("heartbeat_ms",0)<5000:
                return current
            time.sleep(.2)
        raise RuntimeError("Assistant startup not confirmed; inspect local logs before retrying")
    if args.command=="assistant-run":
        import logging
        logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
        # Hold an OS lock before constructing State, so a second process cannot reset running tasks.
        with (root/"runtime.lock").open("a+b") as lock:
            lock.seek(0)
            if os.name=="nt":
                import msvcrt
                if not lock.read(1):
                    lock.write(b"0");lock.flush()
                lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            Assistant(config).run()
        return {"status":"stopped"}
    raise ValueError("Unknown assistant command")
