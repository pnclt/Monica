from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from contextlib import contextmanager

from .device import WeChatDevice
from .notifications import notifications
from .planner import Planner
from .state import SHANGHAI, State
from .vision import CpuOcr, PageMatcher
from .foreground import foreground_events


class Assistant:
    def __init__(self,config,device=None,planner=None):
        self.config = config
        self.root = Path(config["state_dir"]).resolve()
        self.state = State(self.root,recover=True)
        self.device = device or WeChatDevice(config["device"],self.root/"frames",
            CpuOcr(Path(config["ocr_assets"])),PageMatcher(Path(config["template_data"]),Path(config["profiles"])),config.get("adb","adb"))
        self.planner = planner or Planner(Path(config["model_service_dir"]))
        self.stop = threading.Event()
        self.source_process = None
        self.last_foreground_check = 0

    def observe_foreground(self):
        if time.monotonic()-self.last_foreground_check<2:
            return
        self.last_foreground_check=time.monotonic()
        try:
            self.device.assert_foreground()
        except RuntimeError:
            return
        with self.device.lock:
            frame=self.device.observe()
            if frame["match"]["page"]!="wechat.chat":
                return
            target,group=self.device.title(frame)
            self.track_frame(frame,group,target)

    def track_frame(self,frame,group,target,seed=False):
        if "image" not in frame or frame["match"]["page"]!="wechat.chat":
            return
        previous=None if seed else self.state.meta("foreground:"+target)
        fingerprints,events=foreground_events(frame,group,target,previous,self.config.get("aliases",["Monica"]),int(time.time()*1000))
        self.state.meta("foreground:"+target,fingerprints)
        for event in events:
            self.state.ingest(event)

    def sync_notifications(self):
        cursor = self.state.meta("notification_cursor")
        if cursor is None:
            cursor = int(time.time()*1000)
            self.state.meta("notification_cursor",cursor)
        events = self.device.control("events_since",str(cursor))["events"]
        for raw in events:
            for event in notifications(raw,self.config.get("groups",[]),self.config.get("aliases",["Monica"])):
                if event["sender"] not in self.config.get("aliases",["Monica"]):
                    self.state.ingest(event)
            cursor = max(cursor,raw["received_at_ms"])
        self.state.meta("notification_cursor",cursor)

    def source(self):
        while not self.stop.is_set():
            try:
                self.sync_notifications()
                flags = subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0
                process = subprocess.Popen(self.device.prefix+["logcat","-v","raw","-T","1","MonicaNotify:I","*:S"],
                    stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=flags)
                self.source_process = process
                for line in iter(process.stdout.readline,b""):
                    if self.stop.is_set():
                        break
                    if b"notification_posted" in line or b"listener_connected" in line:
                        self.sync_notifications()
                if not self.stop.is_set():
                    logging.warning("Notification stream ended; reconnecting")
            except Exception:
                logging.exception("Notification stream failed; reconnecting")
            finally:
                process = self.source_process
                if process is not None and process.poll() is None:
                    process.terminate()
                self.source_process = None
            self.stop.wait(3)

    @contextmanager
    def task_scope(self,identity,detail):
        previous=getattr(self.device,"event_sink",None)
        self.device.event_sink=lambda stage,value:self.state.trace(identity,stage,value)
        self.state.trace(identity,"task_started",detail)
        try:
            yield
        except Exception as error:
            self.state.trace(identity,"task_failed",{"error":str(error)})
            raise
        finally:
            self.device.event_sink=previous

    def handle(self,event):
        with self.task_scope(event["id"],{"conversation":event["conversation"],"source":event["source"]}):
            return self._handle(event)

    def _handle(self,event):
        target = event["conversation"]
        if event.get("is_group") and not event["mentioned"]:
            self.state.finish(event["id"],"ignored")
            self.state.trace(event["id"],"task_ignored",{"reason":"group message without mention"})
            return {"ignored":"group message did not mention this assistant"}
        with self.device.lock:
            frame,group = self.device.ensure_chat(target,event.get("notification_key"))
            if group and not event["mentioned"]:
                self.state.finish(event["id"],"ignored")
                self.device.shell("input","keyevent","3")
                return {"ignored":"group message did not mention this assistant"}
            self.track_frame(frame,group,target,seed=True)
            self.state.append(target,"user",json.dumps({"sender":event["sender"],"message":event["text"],
                                                         "source":event["source"]},ensure_ascii=False))
            context = {"conversation":target,"is_group":group,"timezone":"Asia/Shanghai",
                       "development_status":self.config.get("development_status","integration_testing"),
                       "task_id":event["id"],"source":event["source"]}
            for _ in range(5):
                context["active_jobs"]=self.state.jobs(target)
                action = self.planner.next(self.state.history(target),context)
                self.state.trace(event["id"],"model_decision",action)
                self.state.append(target,"assistant",json.dumps(action,ensure_ascii=False))
                kind = action["action"]
                if kind=="reply":
                    if set(action)!={"action","text"} or not isinstance(action["text"],str) or not 1<=len(action["text"])<=4000:
                        raise ValueError("Invalid reply action")
                    result = self.device.send_text(target,action["text"])
                    if hasattr(self.device,"observe"):
                        self.track_frame(self.device.observe(),group,target)
                    self.state.finish(event["id"])
                    self.state.trace(event["id"],"task_completed",result)
                    self.device.shell("input","keyevent","3")
                    return result
                try:
                    self.state.trace(event["id"],"tool_started",action)
                    result = self.execute(action,target,group,event["id"])
                except (ValueError,KeyError) as error:
                    result = {"error":str(error)}
                self.state.append(target,"user",json.dumps({"tool_result":result},ensure_ascii=False))
                self.state.trace(event["id"],"tool_result",result)
            raise ValueError("Model exceeded the five-step action limit")

    def execute(self,action,target,group,source):
        kind = action["action"]
        if kind in {"schedule_chain","schedule_chain_once","chain"}:
            if not group:
                raise ValueError("接龙需要在目标群里发起；当前为私聊")
            fields = {"action","title","example"}|({"days","time"} if kind=="schedule_chain" else {"at"} if kind=="schedule_chain_once" else set())
            if set(action)!=fields:
                raise ValueError("接龙参数缺失或包含不支持字段")
            if any(not isinstance(action[key],str) or not 1<=len(action[key])<=1000 for key in ("title","example")):
                raise ValueError("接龙主题/格式不能为空或超过1000字符")
            if not any(character.isalnum() for character in action["title"]):
                raise ValueError("当前接龙主题需要包含可核验的文字或数字")
            if kind=="chain":
                return self.device.create_chain(target,action["title"],action["example"])
            identity = source+":"+hashlib.sha256(json.dumps(action,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            if kind=="schedule_chain_once":
                if not isinstance(action["at"],str):
                    raise ValueError("单次定时的at需要包含日期、时间及明确时区")
                job=self.state.schedule_once(target,datetime.fromisoformat(action["at"]),action["title"],action["example"],identity)
                return {"scheduled":True,"kind":"once","job_id":job["id"],"timezone":"Asia/Shanghai",
                        "execute_at":datetime.fromtimestamp(job["next_ms"]/1000,SHANGHAI).isoformat()}
            job = self.state.schedule(target,action["days"],action["time"],action["title"],action["example"],identity)
            return {"scheduled":True,"job_id":job["id"],"days":json.loads(job["days"]),"time":job["clock"],
                    "timezone":"Asia/Shanghai","next_at":datetime.fromtimestamp(job["next_ms"]/1000,SHANGHAI).isoformat()}
        if kind=="calendar":
            if set(action)!={"action","begin","end"}:
                raise ValueError("calendar requires begin and end dates")
            begin,end = (datetime.strptime(action[key],"%Y-%m-%d").replace(tzinfo=SHANGHAI) for key in ("begin","end"))
            if not 0<(end-begin).days<=31:
                raise ValueError("日历范围必须为1到31天")
            events = self.device.control("calendar",{"begin_ms":int(begin.timestamp()*1000),"end_ms":int(end.timestamp()*1000)})["calendar"]
            return {"phone_calendar_events":events,"begin":action["begin"],"end":action["end"],"timezone":"Asia/Shanghai"}
        if kind=="list_jobs" and set(action)=={"action"}:
            return {"jobs":self.state.jobs(target)}
        if kind=="cancel_job" and set(action)=={"action","job_id"}:
            return {"cancelled":self.state.cancel(target,action["job_id"])}
        raise ValueError("Unsupported assistant action or parameters")

    def tick(self,now=None):
        job = self.state.due(now)
        if not job:
            return None
        with self.task_scope(job["occurrence_id"],{"conversation":job["conversation"],"source":"once_timer" if job.get("kind")=="once" else "weekly_timer"}):
            return self.run_occurrence(job)

    def run_occurrence(self,job):
        try:
            if hasattr(self.device,"ensure_chat"):
                before,group=self.device.ensure_chat(job["conversation"])
                self.track_frame(before,group,job["conversation"],seed=True)
            result = self.device.create_chain(job["conversation"],job["title"],job["example"])
            if hasattr(self.device,"observe"):
                self.track_frame(self.device.observe(),True,job["conversation"])
            self.state.occurrence_result(job["occurrence_id"],"completed",result)
            self.state.trace(job["occurrence_id"],"task_completed",result)
            self.device.shell("input","keyevent","3")
            return result
        except Exception as error:
            # UI send failures may already have posted a card. Never retry an occurrence blindly.
            self.state.occurrence_result(job["occurrence_id"],"uncertain",{"error":str(error)})
            self.state.trace(job["occurrence_id"],"task_failed",{"error":str(error)})
            logging.exception("Scheduled chain occurrence needs inspection")
            return {"error":str(error)}

    def recover_task(self,event):
        recovery=self.device.recover_after_error()
        frame=getattr(self.device,"last_frame",None)
        if frame and frame.get("match",{}).get("page")=="wechat.chat":
            target,group=self.device.title(frame)
            if target==event["conversation"]:
                self.track_frame(frame,group,target)
        self.state.trace(event["id"],"recovery_result",recovery)
        return recovery

    def run(self):
        self.state.meta("stop_requested",False)
        self.state.meta("pid",os.getpid())
        source = threading.Thread(target=self.source,name="notification-stream",daemon=True)
        source.start()
        try:
            while not self.state.meta("stop_requested"):
                self.state.meta("heartbeat_ms",int(time.time()*1000))
                self.tick()
                event = self.state.claim()
                if event:
                    try:
                        self.handle(event)
                    except Exception as error:
                        frame=getattr(self.device,"last_frame",None)
                        detail=str(error)+("; frame="+str(frame["path"]) if frame else "")
                        self.state.finish(event["id"],"uncertain",detail)
                        logging.exception("Incoming assistant task needs inspection")
                        try:
                            if hasattr(self.device,"recover_after_error"):
                                self.recover_task(event)
                        except Exception:
                            logging.exception("Preserved draft after unsuccessful safe recovery")
                else:
                    try:
                        self.observe_foreground()
                    except Exception:
                        logging.exception("Foreground observation unavailable")
                    self.stop.wait(1)
        finally:
            self.stop.set()
            if self.source_process is not None and self.source_process.poll() is None:
                self.source_process.terminate()
            source.join(5)
            self.state.meta("stopped_at_ms",int(time.time()*1000))


def load_config(path: Path):
    value = json.loads(path.read_text(encoding="utf8"))
    for key in ("state_dir","device","ocr_assets","template_data","profiles","model_service_dir"):
        if not isinstance(value.get(key),str) or not value[key]:
            raise ValueError("Missing assistant config: "+key)
    return value
