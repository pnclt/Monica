from __future__ import annotations

import hashlib
import re


def notifications(raw: dict, groups: list[str], aliases: list[str]):
    if (raw.get("package") != "com.tencent.mm" or raw.get("event") != "notification_posted"
            or raw.get("is_group_summary") or not raw.get("content_included")):
        return []
    title = raw.get("conversation_title") or raw.get("title","")
    title = re.sub(r"\s*\(\d+条新消息\)$","",title).strip()
    if not title or title in {"微信","服务通知","微信团队","腾讯新闻","公众号"}:
        return []
    messages = raw.get("messages") or [{"text":raw.get("big_text") or raw.get("text", ""),
                                        "timestamp_ms":raw.get("notification_when_ms") or raw.get("posted_at_ms"),"sender":""}]
    result = []
    for message in messages:
        text = message.get("text","").strip()
        if not text or text in {"[图片]","[语音]","[视频]"}:
            continue
        mentioned = any(marker in text for marker in ("[有人@我]","[有人@你]","有人@了我")) or any(
            re.search(r"@"+re.escape(alias)+r"(?=$|\s|\u2005|[，,:：。!?！？])",text) for alias in aliases)
        sender = message.get("sender","")
        group = title in groups or raw.get("is_group_conversation",False) or mentioned
        body = re.sub(r"^\[\d+条\]\s*","",text)
        if group and not sender:
            prefix = re.match(r"^([^:：\n]{1,80})[:：]\s*(.*)$",body,re.DOTALL)
            if prefix:
                sender,body = prefix.groups()
        body = re.sub(r"^\[有人@(?:我|你)\]\s*","",body)
        timestamp = message.get("timestamp_ms") or raw.get("posted_at_ms")
        identity = hashlib.sha256(repr((raw.get("notification_key"),title,sender,text,timestamp)).encode("utf8")).hexdigest()
        result.append({"id":identity,"conversation":title,"sender":sender,"text":body,"is_group":group,
                       "mentioned":bool(mentioned),"notification_key":raw.get("notification_key"),
                       "received_at_ms":raw["received_at_ms"],"source":"notification"})
    return result
