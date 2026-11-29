"""Foreground-chat delta observation when WeChat suppresses system notifications."""
from __future__ import annotations

import hashlib
import re

import cv2
import numpy as np


def new_tail(previous,current):
    """Require an overlapping tail; opening/scrolling old history is not a new-message signal."""
    if previous is None or previous==current:
        return []
    if not previous:
        return current
    for count in range(min(len(previous),len(current)),0,-1):
        if previous[-count:]==current[:count]:
            return current[count:]
    return []


def incoming_bubbles(frame,group):
    image=frame["image"]
    height,width=image.shape[:2]
    match=frame["match"]
    toolbar=match.get("anchors",{}).get("add",{}).get("bounds")
    if not toolbar:
        return []
    bottom=toolbar[1]-10
    channels=image.astype(np.int16)
    gray=channels.mean(axis=2)
    mask=((channels.max(axis=2)-channels.min(axis=2)<12)&(gray>25)&(gray<95)).astype(np.uint8)
    mask[:int(height*.12)]=0
    mask[max(0,bottom):]=0
    mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((7,7),np.uint8))
    contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    lines=frame["ocr"]["lines"]
    rows=[]
    for contour in contours:
        x,y,w,h=cv2.boundingRect(contour)
        if not width*.1<x<width*.22 or w<width*.06 or h<height*.018 or h>height*.6:
            continue
        inside=sorted([line for line in lines if x<sum(line["bounds"][::2])/2<x+w
                       and y<sum(line["bounds"][1::2])/2<y+h],key=lambda line:(line["bounds"][1]//12,line["bounds"][0]))
        text="\n".join(line["text"] for line in inside if line["confidence"]>=.75)
        if not text:
            continue
        sender=""
        if group:
            names=[line for line in lines if width*.12<line["bounds"][0]<width*.7
                   and 0<=y-line["bounds"][3]<height*.06]
            if names:
                sender=max(names,key=lambda line:line["bounds"][3])["text"]
        rows.append((y,{"sender":sender,"text":text}))
    return [row for _,row in sorted(rows,key=lambda row:row[0])]


def foreground_events(frame,group,target,previous,aliases,now_ms):
    rows=incoming_bubbles(frame,group)
    fingerprints=[hashlib.sha256((row["sender"]+"\n"+row["text"]).encode("utf8")).hexdigest() for row in rows]
    added=new_tail(previous,fingerprints)
    events=[]
    for index in range(len(rows)-len(added),len(rows)):
        row=rows[index]
        mentioned=any(re.search(r"@"+re.escape(alias)+r"(?=$|\s|\u2005|[，,:：。!?！？])",row["text"]) for alias in aliases)
        if group and not mentioned:
            continue
        identity=hashlib.sha256(repr((target,fingerprints[index],now_ms,index)).encode()).hexdigest()
        events.append({"id":identity,"conversation":target,"sender":row["sender"],"text":row["text"],
                       "is_group":group,"mentioned":bool(mentioned),"received_at_ms":now_ms,"source":"foreground"})
    return fingerprints,events
