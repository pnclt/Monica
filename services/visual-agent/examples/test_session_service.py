"""Live three-turn text/image/context acceptance test using the local session API."""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageDraw
from monica_visual.session_cli import start_service
from monica_visual.session_client import SessionClient


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=Path("artifacts/visual-agent/session-service"))
    parser.add_argument("--out", type=Path, default=Path("artifacts/visual-agent/session-acceptance"))
    parser.add_argument("--restart", action="store_true", help="Also stop/restart this test service after turn 2")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    image_path = (args.out / "shapes.png").resolve()
    image = Image.new("RGB", (400, 220), "white")
    draw = ImageDraw.Draw(image)
    draw.ellipse((40, 50, 160, 170), fill=(255, 0, 0))
    draw.rectangle((240, 50, 360, 170), fill=(0, 0, 255))
    image.save(image_path)
    client = SessionClient.from_directory(args.state_dir)
    session = client.create("这是 Monica 会话接口验收。请结合本会话所有文字和图片回答。只对话，不使用工具。")
    report = {"session_id": session["id"], "turns": [], "restart_tested": args.restart}
    def save():
        (args.out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    def send(text, images=None):
        submitted = client.send(session["id"], text, images)
        started = time.monotonic()
        answer = client.wait(submitted["turn_id"])
        if answer["status"] != "completed":
            raise RuntimeError(answer["error"])
        report["turns"].append({"turn_id": answer["turn_id"], "reply": answer["reply"],
                                "seconds": time.monotonic() - started, "usage": answer["usage"]})
        save()
        print(json.dumps({"turn": len(report["turns"]), "reply": answer["reply"]}, ensure_ascii=True), flush=True)
        return answer["reply"]
    save()
    send("请记住这次测试代号是 MONICA-SESSION-4721。只回复已记录。")
    send("请记住图片左右两侧图形各自的颜色和形状，用一句话说明你看到了什么。", [image_path])
    before = client.request("GET", "/v1/sessions/" + session["id"])
    if args.restart:
        old_health = client.request("GET", "/health")
        client.request("POST", "/admin/shutdown", {})
        end = time.monotonic() + 10
        while time.monotonic() < end:
            try:
                client.request("GET", "/health")
            except OSError:
                break
            time.sleep(.2)
        port = urlsplit(client.base_url).port
        start_service(args.state_dir, port, "codex", 180)
        client = SessionClient.from_directory(args.state_dir)
        assert client.request("GET", "/health")["boot_id"] != old_health["boot_id"]
    answer = send('前面让你记住的测试代号，以及那张图片左右图形的颜色和形状分别是什么？只输出 JSON，格式为 {"code":"...","left":{"color":"red","shape":"circle"},"right":{"color":"blue","shape":"square"}}。不要工具或解释。')
    if answer.strip().startswith("```"):
        answer = "\n".join(answer.strip().splitlines()[1:-1])
    actual = json.loads(answer)
    expected = {"code": "MONICA-SESSION-4721", "left": {"color": "red", "shape": "circle"}, "right": {"color": "blue", "shape": "square"}}
    assert actual == expected, "Conversation/image context was not recalled correctly"
    after = client.request("GET", "/v1/sessions/" + session["id"])
    # Context now belongs to Monica, not a provider-specific native thread.
    assert before["messages"] == after["messages"][:4]
    assert len(after["messages"]) == 6
    assert after["messages"][2]["images"][0]["width"] == 400
    report.update(passed=True, context_owner="monica", message_count=6)
    save()
    print(json.dumps({"passed": True, "session_id": session["id"], "messages": 6, "restart_tested": args.restart}, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
