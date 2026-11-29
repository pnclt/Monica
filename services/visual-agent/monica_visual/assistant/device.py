from __future__ import annotations

import hashlib
import json
import re
import shlex
import subprocess
import threading
import time
import uuid
import unicodedata
from pathlib import Path

import cv2
import numpy as np

from .vision import CpuOcr, PageMatcher


class DeviceError(RuntimeError):
    pass


class StaleFrame(DeviceError):
    pass


def normalized(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC",text))


def content_key(text):
    return "".join(character for character in normalized(text) if character.isalnum())


def sent_message_visible(frame,text):
    from difflib import SequenceMatcher
    image=frame["image"].astype(np.int16)
    green=((image[:,:,1]>80)&(image[:,:,1]>image[:,:,0]+20)&(image[:,:,1]>image[:,:,2]+20)).astype(np.uint8)
    green[:round(frame["height"]*.12)]=0
    green=cv2.morphologyEx(green,cv2.MORPH_CLOSE,np.ones((9,9),np.uint8))
    contours,_=cv2.findContours(green,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    expected=normalized(text)
    for contour in contours:
        x,y,w,h=cv2.boundingRect(contour)
        if w<frame["width"]*.07 or h<frame["height"]*.018 or x+w<frame["width"]*.78:
            continue
        lines=sorted([line for line in frame["ocr"]["lines"] if x<sum(line["bounds"][::2])/2<x+w
                      and y<sum(line["bounds"][1::2])/2<y+h],key=lambda line:(line["bounds"][1]//12,line["bounds"][0]))
        actual="".join(normalized(line["text"]) for line in lines)
        if actual==expected or (len(expected)>=12 and SequenceMatcher(None,expected,actual).ratio()>=.94):
            return True
    return False


class WeChatDevice:
    def __init__(self, serial: str, root: Path, ocr: CpuOcr, matcher: PageMatcher, adb="adb"):
        self.serial, self.root, self.ocr, self.matcher = serial, root.resolve(), ocr, matcher
        self.prefix = [adb, "-s", serial]
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.ocr_cache = {}
        self.pending_draft = None
        self.last_frame = None
        self.event_sink = None

    def emit(self,stage,detail):
        if self.event_sink:
            self.event_sink(stage,detail)

    def run(self, *arguments, timeout=30):
        result = subprocess.run(self.prefix + list(arguments), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        if result.returncode:
            raise DeviceError(result.stderr.decode("utf8", "replace")[:1000])
        return result.stdout

    def shell(self, *arguments):
        return self.run("shell", " ".join(shlex.quote(str(a)) for a in arguments)).decode("utf8", "replace")

    def control(self, method, argument=None):
        arguments = ["content", "call", "--uri", "content://com.monica.notificationlogger.control", "--method", method]
        if argument is not None:
            arguments += ["--arg", argument if isinstance(argument, str) else json.dumps(argument, ensure_ascii=False)]
        raw = self.shell(*arguments)
        match = re.search(r"result=(\{.*\})\}\]", raw, re.DOTALL)
        if not match:
            raise DeviceError("Malformed phone control response: " + raw[:300])
        result = json.loads(match.group(1))
        if not result.get("ok"):
            raise DeviceError(result.get("error", "Phone control failed"))
        return result

    def screenshot(self):
        raw = self.run("exec-out", "screencap", "-p")
        image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise DeviceError("Invalid screenshot")
        identity = uuid.uuid4().hex
        path = self.root / (identity + ".png")
        path.write_bytes(raw)
        frame={"id": identity, "path": path, "sha256": hashlib.sha256(raw).hexdigest(), "image": image,
               "width": image.shape[1], "height": image.shape[0], "captured_at": time.monotonic()}
        self.last_frame=frame
        return frame

    def capture(self):
        # Wait for visible stability rather than treating one fixed delay as navigation success.
        previous = self.screenshot()
        for _ in range(8):
            time.sleep(.14)
            current = self.screenshot()
            a, b = previous["image"], current["image"]
            if a.shape == b.shape and np.abs(a[120:-40].astype(np.int16)-b[120:-40].astype(np.int16)).mean() < .8:
                return current
            previous = current
        raise DeviceError("Page did not stabilize")

    def observe(self, full=True):
        frame = self.capture()
        image = frame["image"]
        frame["match"] = self.matcher.classify(image)
        roi = (0, round(frame["height"]*.05), frame["width"], round(frame["height"]*.12)) if not full else (0,120,frame["width"],frame["height"]-50)
        key = (roi, hashlib.sha256(image[roi[1]:roi[3],roi[0]:roi[2]].tobytes()).hexdigest())
        cached=key in self.ocr_cache
        if not cached:
            if len(self.ocr_cache) >= 12:
                self.ocr_cache.clear()
            self.ocr_cache[key] = self.ocr(image, roi)
        frame["ocr"] = self.ocr_cache[key]
        self.emit("observed",{"page":frame["match"]["page"],"frame":str(frame["path"]),"cv_ms":frame["match"]["cv_ms"],
                              "ocr_cache_hit":cached,"ocr_last_inference_ms":frame["ocr"]["total_ms"],"text":frame["ocr"]["lines"]})
        return frame

    def assert_foreground(self):
        current = self.shell("dumpsys", "activity", "activities")
        resumed = [line for line in current.splitlines() if "ResumedActivity" in line or "Resumed:" in line]
        if not any("com.tencent.mm/" in line for line in resumed):
            raise DeviceError("WeChat is not in the foreground")

    def tap(self, frame, bounds):
        self.assert_foreground()
        if any("退出接龙后此次编辑将不再保存" in normalized(line["text"]) for line in frame.get("ocr",{}).get("lines",[])):
            raise DeviceError("Blocking draft dialog; refusing to click a dimmed background target")
        if time.monotonic()-frame["captured_at"] > 15:
            raise StaleFrame("Stale frame; observe again")
        x0,y0,x1,y1 = map(int,bounds)
        if not 0<=x0<x1<=frame["width"] or not 0<=y0<y1<=frame["height"]:
            raise DeviceError("Target bounds are outside the captured screen")
        current = self.screenshot()
        if current["image"].shape != frame["image"].shape:
            raise StaleFrame("Screen geometry changed")
        a, b = frame["image"][y0:y1,x0:x1], current["image"][y0:y1,x0:x1]
        if np.abs(a.astype(np.int16)-b.astype(np.int16)).mean() > 8:
            raise StaleFrame("Target changed after recognition")
        self.emit("tap_requested",{"bounds":[x0,y0,x1,y1],"frame":str(frame["path"])})
        self.shell("input", "tap", (x0+x1)//2, (y0+y1)//2)
        self.emit("tap_injected",{"bounds":[x0,y0,x1,y1]})

    def navigation_tap(self,frame,bounds):
        try:
            self.tap(frame,bounds)
            return True
        except StaleFrame:
            self.emit("target_changed",{"bounds":list(bounds)})
            return False  # No input was injected; the navigation loop must observe again.

    def find(self, frame, text, *, contains=False, lower=None):
        matches = [item for item in frame["ocr"]["lines"]
                   if (normalized(text) in normalized(item["text"]) if contains else normalized(item["text"]) == normalized(text))
                   and (lower is None or item["bounds"][1] >= frame["height"]*lower)]
        if len(matches) != 1:
            raise DeviceError("Expected one visible target {!r}, found {}".format(text,len(matches)))
        return matches[0]["bounds"]

    def title(self, frame):
        center=frame["height"]*.082
        for candidate in frame.get("match",{}).get("candidates",[]):
            anchors=candidate.get("anchors",{})
            if candidate["page"]=="wechat.chat" and all(anchors.get(role,{}).get("score",0)>=.85 for role in ("back","more")):
                center=sum(sum(anchors[role]["bounds"][1::2])/2 for role in ("back","more"))/2
                break
        tolerance=max(18,frame["width"]*.035)
        lines = [line for line in frame["ocr"]["lines"] if center-tolerance < sum(line["bounds"][1::2])/2 < center+tolerance
                 and .15*frame["width"] < sum(line["bounds"][::2])/2 < .85*frame["width"]]
        if len(lines) != 1:
            raise DeviceError("Cannot uniquely read the conversation title")
        raw = normalized(lines[0]["text"])
        return re.sub(r"\(\d+\)$", "", raw), bool(re.search(r"\(\d+\)$",raw))

    def ensure_chat(self, target, notification_key=None):
        with self.lock:
            if notification_key:
                try:
                    self.control("notification_open", notification_key)
                    time.sleep(.3)
                except DeviceError:
                    pass  # A cleared notification can still be resolved by the visible home/search flow.
            self.shell("am", "start", "-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER", "-n", "com.tencent.mm/.ui.LauncherUI")
            for _ in range(5):
                frame = self.observe()
                try:
                    title, group = self.title(frame)
                    if title == normalized(target) and frame["match"]["page"] == "wechat.chat":
                        return frame, group
                except DeviceError:
                    pass
                if frame["match"]["page"] == "wechat.home":
                    visible = [line for line in frame["ocr"]["lines"] if normalized(line["text"]) == normalized(target)]
                    if len(visible)==1:
                        self.navigation_tap(frame, visible[0]["bounds"])
                        continue
                    search = frame["match"]["anchors"].get("search")
                    if not search:
                        raise DeviceError("Home search anchor is missing")
                    if not self.navigation_tap(frame,search["bounds"]):
                        continue
                    self.capture()
                    self.input_text(target,replace=True)
                    frame = self.observe()
                    # Exclude the search editor and select a unique contact/group result only.
                    web_headings=[line["bounds"][1] for line in frame["ocr"]["lines"] if "搜索网络结果" in normalized(line["text"])]
                    cutoff=min(web_headings) if web_headings else frame["height"]
                    result = [line for line in frame["ocr"]["lines"] if normalized(line["text"]) == normalized(target)
                              and frame["height"]*.15 < line["bounds"][1] < cutoff]
                    if len(result)!=1:
                        raise DeviceError("Conversation search is missing or ambiguous")
                    self.navigation_tap(frame,result[0]["bounds"])
                    continue
                self.shell("input", "keyevent", "4")
            raise DeviceError("Could not open and verify the requested conversation")

    def input_text(self, text, replace=False, expected_previous=None):
        with self.lock:
            previous = self.shell("settings", "get", "secure", "default_input_method").strip()
            helper = "com.monica.notificationlogger/.AssistantInputService"
            try:
                self.shell("ime", "set", helper)
                deadline = time.monotonic()+5
                while True:
                    try:
                        status = self.control("input")["input"]
                        break
                    except DeviceError:
                        if time.monotonic()>=deadline:
                            raise
                        time.sleep(.15)
                if status["text"] and not replace:
                    raise DeviceError("Existing editor draft preserved; refusing to overwrite")
                if expected_previous is not None and normalized(status["text"])!=normalized(expected_previous):
                    raise DeviceError("Editor no longer contains the known assistant draft; refusing to replace")
                result = self.control("input", {"text": text, "replace": replace})["input"]
                readback = self.control("input")["input"]["text"]
                if normalized(readback) != normalized(text):
                    raise DeviceError("Unicode editor readback differs from intended text")
                self.emit("input_verified",{"text":text,"characters":len(text),"package":"com.tencent.mm"})
                return result
            finally:
                if previous and previous != "null" and previous != helper:
                    self.shell("ime", "set", previous)
                    self.emit("input_method_restored",{"input_method":previous})

    def send_text(self, target, text, notification_key=None):
        with self.lock:
            frame,_ = self.ensure_chat(target,notification_key)
            # Anchor row follows keyboard/expanded panel movement. The middle is the chat editor.
            row = frame["match"]["anchors"]["emoji"]["bounds"]
            self.tap(frame,[round(frame["width"]*.2),row[1],round(frame["width"]*.7),row[3]])
            self.input_text(text)
            self.pending_draft={"target":target,"text":text,"send_attempted":False}
            frame = self.observe()
            if self.title(frame)[0] != normalized(target):
                raise DeviceError("Conversation changed before send")
            send = self.find(frame,"发送",lower=.35)
            # Once tapped, uncertainty must be inspected rather than blindly retried.
            self.pending_draft["send_attempted"]=True
            try:
                self.tap(frame,send)
            except StaleFrame:
                self.pending_draft["send_attempted"]=False
                raise
            after = self.observe()
            if not sent_message_visible(after,text) or any(normalized(line["text"])=="发送" and line["bounds"][1]>after["height"]*.35 for line in after["ocr"]["lines"]):
                raise DeviceError("Message send was attempted but delivery is unverified")
            self.pending_draft=None
            return {"sent":True,"conversation":target,"frame":str(after["path"])}

    def recover_after_error(self):
        with self.lock:
            draft=self.pending_draft
            if draft and not draft["send_attempted"]:
                frame=self.observe()
                if self.title(frame)[0]!=normalized(draft["target"]):
                    raise DeviceError("Known draft is no longer in the expected conversation")
                self.input_text("",replace=True,expected_previous=draft["text"])
                self.pending_draft=None
            # Retain the now-visible chat before returning home, including arrivals during a failed turn.
            frame=self.observe()
            self.shell("input","keyevent","3")
            return {"returned_home":True,"draft_cleared":bool(draft and not draft["send_attempted"]),"frame":str(frame["path"])}

    def create_chain(self, target, title, example="姓名 + 人数"):
        with self.lock:
            frame,group = self.ensure_chat(target)
            if not group:
                raise DeviceError("Native signup chains require a verified group conversation")
            self.tap(frame,frame["match"]["anchors"]["add"]["bounds"])
            frame = self.observe()
            try:
                chain = self.find(frame,"接龙",lower=.4)
            except DeviceError:
                self.shell("input","swipe",round(frame["width"]*.85),round(frame["height"]*.77),round(frame["width"]*.15),round(frame["height"]*.77),350)
                frame = self.observe()
                chain = self.find(frame,"接龙",lower=.4)
            self.tap(frame,chain)
            frame = self.observe()
            self.find(frame,"接龙结果")
            # WeChat opens the chain description editor with the caret following '#接龙'.
            self.input_text("#接龙\n"+title,replace=True)
            frame = self.observe()
            box = self.find(frame,"可填写接龙格式")
            self.tap(frame,box)
            self.input_text(example)
            frame = self.observe()
            self.find(frame,"接龙结果")
            if not content_key(title) or content_key(title)[:12] not in "".join(content_key(line["text"]) for line in frame["ocr"]["lines"]):
                raise DeviceError("Chain description could not be verified")
            self.tap(frame,self.find(frame,"发送"))
            after = self.observe()
            output = "".join(content_key(line["text"]) for line in after["ocr"]["lines"])
            if self.title(after)[0] != normalized(target) or "参与接龙" not in output or content_key(title)[:12] not in output:
                raise DeviceError("Chain send was attempted but native card is unverified")
            return {"sent":True,"native_chain":True,"conversation":target,"frame":str(after["path"])}
