"""One portable OpenAI SDK caller: configure URL, key and model with environment variables."""
from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path


def main():
    from openai import OpenAI

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--text", default="请记住当前测试目标是微信页面学习。只回复已记录。")
    parser.add_argument("--image", type=Path)
    parser.add_argument("--history", type=Path, default=Path("artifacts/visual-agent/sdk-history.json"))
    args = parser.parse_args()
    base_url = os.environ.get("MONICA_BASE_URL", "http://127.0.0.1:8765/v1")
    if base_url.rstrip("/") == "http://127.0.0.1:8765/v1":
        key = Path("artifacts/visual-agent/session-service/access.token").read_text(encoding="ascii").strip()
    else:
        key = os.environ["MONICA_API_KEY"]
    model = os.environ.get("MONICA_MODEL", "monica-test")
    messages = json.loads(args.history.read_text(encoding="utf8")) if args.history.exists() else [
        {"role": "system", "content": "你是手机助手测试后端，请结合完整对话和截图回答。"}]
    content = args.text
    if args.image:
        content = [{"type": "text", "text": args.text}, {"type": "image_url", "image_url": {
            "url": "data:image/png;base64," + base64.b64encode(args.image.read_bytes()).decode("ascii")}}]
    messages.append({"role": "user", "content": content})
    client = OpenAI(base_url=base_url, api_key=key, timeout=240, max_retries=0)
    result = client.chat.completions.create(model=model, messages=messages, stream=False)
    reply = result.choices[0].message.content
    if not isinstance(reply, str):
        raise RuntimeError("The selected model did not return text")
    messages.append({"role": "assistant", "content": reply})
    args.history.parent.mkdir(parents=True, exist_ok=True)
    args.history.write_text(json.dumps(messages, ensure_ascii=False, indent=2), encoding="utf8")
    print(reply)


if __name__ == "__main__":
    main()
