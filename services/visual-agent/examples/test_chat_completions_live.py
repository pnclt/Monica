"""Real official-SDK acceptance: full text/image history survives a service restart."""
from __future__ import annotations

import argparse
import base64
import json
import time
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageDraw
from monica_visual.session_cli import start_service
from monica_visual.session_client import SessionClient


def main():
    from openai import OpenAI

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=Path("artifacts/visual-agent/session-service"))
    parser.add_argument("--out", type=Path, default=Path("artifacts/visual-agent/chat-api-acceptance"))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (400, 220), "white")
    draw = ImageDraw.Draw(image)
    draw.ellipse((40, 50, 160, 170), fill="red")
    draw.rectangle((240, 50, 360, 170), fill="blue")
    path = args.out / "shapes.png"
    image.save(path)
    local = SessionClient.from_directory(args.state_dir)
    health = local.request("GET", "/health")
    messages = [{"role": "system", "content": "这是手机助手 API 验收。结合全部消息和图片回答，只对话，不执行工具。"},
                {"role": "user", "content": [{"type": "text", "text": "记住代号 MONICA-API-8621，并记住图片左右两侧的图形。只回复已记录。"},
                 {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")}}]}]
    report = {"sdk": "openai", "model": health["model"], "turns": [], "passed": False}
    def save():
        (args.out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    def call(response_format=None):
        started = time.monotonic()
        with OpenAI(base_url=local.base_url + "/v1", api_key=local.token, timeout=240, max_retries=0) as client:
            params = {"model": health["model"], "messages": messages, "stream": False}
            if response_format:
                params["response_format"] = response_format
            result = client.chat.completions.create(**params)
        text = result.choices[0].message.content
        messages.append({"role": "assistant", "content": text})
        report["turns"].append({"reply": text, "seconds": time.monotonic() - started,
                                "object": result.object, "usage": result.usage.model_dump() if result.usage else None})
        save()
        print(json.dumps(report["turns"][-1], ensure_ascii=True), flush=True)
        return text
    save()
    call()
    local.request("POST", "/admin/shutdown", {})
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            local.request("GET", "/health")
        except OSError:
            break
        time.sleep(.2)
    start_service(args.state_dir, urlsplit(local.base_url).port)
    local = SessionClient.from_directory(args.state_dir)
    assert local.request("GET", "/health")["boot_id"] != health["boot_id"]
    messages.append({"role": "user", "content": '之前的代号和图形是什么？只输出 JSON：{"code":"...","left":{"color":"red","shape":"circle"},"right":{"color":"blue","shape":"square"}}。'})
    text = call({"type": "json_object"})
    assert json.loads(text) == {"code": "MONICA-API-8621", "left": {"color": "red", "shape": "circle"},
                                "right": {"color": "blue", "shape": "square"}}
    report.update(passed=True, restart_tested=True, context_owner="caller_messages")
    save()
    print(json.dumps({"passed": True, "restart_tested": True}), flush=True)


if __name__ == "__main__":
    main()
