from __future__ import annotations

import json
import math
import time
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort


def read_image(path: Path):
    image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("Cannot decode screenshot")
    return image


class CpuOcr:
    """Reuse the existing PP-OCRv4 weights; bounded horizontal UI text, CPU only."""
    def __init__(self, assets: Path, threads=2):
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.det = ort.InferenceSession(str(assets / "det.onnx"), options, providers=["CPUExecutionProvider"])
        self.rec = ort.InferenceSession(str(assets / "rec.onnx"), options, providers=["CPUExecutionProvider"])
        self.keys = [""] + (assets / "keys.txt").read_text(encoding="utf8").splitlines() + [" "]

    def __call__(self, image, roi=None):
        started = time.perf_counter()
        x0, y0, x1, y1 = roi or (0, 0, image.shape[1], image.shape[0])
        source = image[y0:y1, x0:x1]
        height, width = source.shape[:2]
        scale = min(1., 960 / max(height, width))
        h, w = (max(32, round(value * scale / 32) * 32) for value in (height, width))
        resized = cv2.resize(source, (w, h)).astype(np.float32) / 255
        tensor = ((resized - np.array([.485, .456, .406], np.float32)) / np.array([.229, .224, .225], np.float32)).transpose(2, 0, 1)[None]
        probability = self.det.run(None, {self.det.get_inputs()[0].name: tensor})[0][0, 0]
        binary = (probability > .3).astype(np.uint8)
        contours, _ = cv2.findContours(binary, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        ph, pw = probability.shape
        boxes = []
        for contour in contours:
            (_, _), (rw, rh), _ = cv2.minAreaRect(contour)
            if min(rw, rh) < 3:
                continue
            x, y, bw, bh = cv2.boundingRect(contour)
            # Local contour masks avoid a full detector-sized allocation for every text line.
            mask = np.zeros((bh, bw), np.uint8)
            cv2.drawContours(mask, [contour - [x, y]], -1, 1, -1)
            if cv2.mean(probability[y:y + bh, x:x + bw], mask)[0] < .5:
                continue
            padding = cv2.contourArea(contour) * 1.5 / max(1, 2 * (rw + rh))
            bx0, by0 = max(0, math.floor((x-padding)*width/pw)), max(0, math.floor((y-padding)*height/ph))
            bx1, by1 = min(width, math.ceil((x+bw+padding)*width/pw)), min(height, math.ceil((y+bh+padding)*height/ph))
            if bx1 > bx0 and by1 > by0:
                boxes.append((bx0, by0, bx1, by1))
        detected = time.perf_counter()
        lines = []
        for x, y, right, bottom in sorted(boxes, key=lambda box: (box[1] // 12, box[0])):
            crop = source[y:bottom, x:right]
            rec_width = min(1280, max(1, math.ceil(48 * crop.shape[1] / crop.shape[0])))
            # Dynamic-width models accept narrower inputs; retain 320 minimum used by the phone baseline.
            target = max(320, rec_width)
            values = np.zeros((1, 3, 48, target), np.float32)
            values[0, :, :, :rec_width] = ((cv2.resize(crop, (rec_width, 48)).astype(np.float32) / 255 - .5) / .5).transpose(2, 0, 1)
            scores = self.rec.run(None, {self.rec.get_inputs()[0].name: values})[0][0]
            if scores.shape[1] != len(self.keys):
                raise ValueError("OCR dictionary does not match the recognition model")
            indexes = scores.argmax(axis=1)
            keep = (indexes != 0) & np.r_[True, indexes[1:] != indexes[:-1]]
            selected = indexes[keep]
            if selected.size:
                confidence = float(scores[np.arange(len(indexes))[keep], selected].mean())
                text = "".join(self.keys[i] for i in selected)
                if confidence >= .5 and text:
                    lines.append({"text": text, "confidence": confidence, "bounds": [x+x0, y+y0, right+x0, bottom+y0]})
        return {"lines": lines, "detect_ms": (detected-started)*1000, "total_ms": (time.perf_counter()-started)*1000}


class PageMatcher:
    """Scale by reference width; search toolbar vertically and validate relative geometry."""
    def __init__(self, data: Path, profiles: Path):
        cv2.setNumThreads(2)
        config = json.loads(profiles.read_text(encoding="utf8"))
        self.profiles = []
        self.cache = {}
        self.positions = {}
        for profile in config["profiles"]:
            source = read_image(data / profile["source"])
            gray = cv2.cvtColor(source, cv2.COLOR_BGR2GRAY)
            patches = []
            for item in profile["anchors"]:
                x0, y0, x1, y1 = item["crop"]
                patches.append((item["id"], gray[y0:y1, x0:x1].copy()))
            if profile["page"]=="wechat.chat":
                priority={"back":0,"more":1,"add":2,"voice":3,"emoji":4}
                patches.sort(key=lambda item:priority.get(item[0],9))
            self.profiles.append((profile["page"], gray.shape[1], patches))

    def classify(self, image):
        started = time.perf_counter()
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        height, width = gray.shape
        candidates = []
        for profile_index,(page, reference_width, patches) in enumerate(self.profiles):
            position_key=(profile_index,width,height)
            previous=self.positions.get(position_key,{})
            anchors = {}
            score = 1.
            for role, original in patches:
                # Layout search, independent of keyboard height or screenshot aspect ratio.
                if role == "back":
                    band = (0, .04, .15, .14)
                elif role in {"more", "search"} or (role == "add" and page == "wechat.home"):
                    band = (.75, .04, 1., .14)
                elif role == "wechat_tab":
                    band = (0, .85, .25, .98)
                elif role == "voice":
                    band = (0, .43, .15, .98)
                else:
                    band = (.75, .43, 1., .98)
                x0, y0, x1, y1 = [round(v*s) for v, s in zip(band, (width, height, width, height))]
                if page=="wechat.chat" and role=="add":
                    x0=round(width*.88)
                if page=="wechat.chat" and role in {"voice","emoji"} and anchors.get("add",{}).get("bounds"):
                    row=anchors["add"]["bounds"]
                    center=(row[1]+row[3])/2
                    margin=original.shape[0]*width/reference_width
                    y0,y1=max(y0,round(center-margin)),min(y1,round(center+margin))
                searches=[]
                hint=previous.get(role)
                if hint:
                    padding=max(4,round(width*.008))
                    area=(max(x0,hint[0]-padding),max(y0,hint[1]-padding),min(x1,hint[2]+padding),min(y1,hint[3]+padding))
                    if area[2]>area[0] and area[3]>area[1]:
                        searches.append(area)
                searches.append((x0,y0,x1,y1))
                best = (-1., None)
                # A small scale neighbourhood handles display-density/resampling differences.
                for sx0,sy0,sx1,sy1 in searches:
                    region=gray[sy0:sy1,sx0:sx1]
                    for factor in (1., .96, 1.04):
                        key = (id(original), width, factor)
                        if key not in self.cache:
                            scale = width/reference_width*factor
                            self.cache[key] = cv2.resize(original, (max(2, round(original.shape[1]*scale)), max(2, round(original.shape[0]*scale))))
                        patch = self.cache[key]
                        if patch.shape[0] > region.shape[0] or patch.shape[1] > region.shape[1]:
                            continue
                        _, value, _, location = cv2.minMaxLoc(cv2.matchTemplate(region, patch, cv2.TM_CCOEFF_NORMED))
                        if value > best[0]:
                            best = (value, [sx0+location[0], sy0+location[1], sx0+location[0]+patch.shape[1], sy0+location[1]+patch.shape[0]])
                        if value>=.85:
                            break
                    if best[0]>=.85:
                        break
                anchors[role] = {"score": best[0], "bounds": best[1]}
                score = min(score, best[0])
                # Required anchors are conjunctive; a definite miss cannot be rescued by later icons.
                if score<.6:
                    break
            if page == "wechat.chat" and score >= .85:
                centers = {key: ((value["bounds"][0]+value["bounds"][2])/2, (value["bounds"][1]+value["bounds"][3])/2) for key,value in anchors.items()}
                bottom = [centers[role] for role in ("voice", "emoji", "add")]
                if (not bottom[0][0] < bottom[1][0] < bottom[2][0]
                        or max(p[1] for p in bottom)-min(p[1] for p in bottom) > height*.025
                        or abs(centers["back"][1]-centers["more"][1]) > height*.02
                        or centers["back"][1] >= bottom[0][1]):
                    score = 0.
            if page == "wechat.home" and score >= .85:
                x0,y0,x1,y1 = anchors["wechat_tab"]["bounds"]
                patch = image[y0:y1,x0:x1].astype(np.int16)
                green = (patch[:,:,1]>100)&(patch[:,:,1]>patch[:,:,0]+30)&(patch[:,:,1]>patch[:,:,2]+30)
                if green.mean() < .03:
                    score=0.
            candidates.append({"page": page, "score": score, "anchors": anchors})
            if score>=.85:
                self.positions[position_key]={role:value["bounds"] for role,value in anchors.items()}
        matches = [c for c in candidates if c["score"] >= .85]
        result = max(matches, key=lambda item:item["score"]) if len(matches)==1 else {"page":"unknown", "anchors":{}}
        return {**result, "cv_ms": (time.perf_counter()-started)*1000, "candidates":candidates}
